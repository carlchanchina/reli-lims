"""Test Standard -> 文档系统已审核解读版本的只读指针。

边界（docs/ai-document-system/04-storage-boundaries.md §2「结构化抽取」）：
结构化解读的唯一事实源是 wekona_documents 的 Approved Version(Structured)，LIMS 只允许
存 (a) 业务字段、(b) 引用指针。所以本模块只做三件事：

1. 校验指针要么全空、要么三项齐全（document / version / hash），半截指针比没有更危险；
2. 校验 hash 形态（sha256 十六进制），挡住手填 `v2` `latest` 这类值；
3. 提供受控写入入口 `attach_reference()` / `detach_reference()`，供 Bridge/文档系统回写，
   且在指针变化时留日志；表单侧手改会被 `validate_reference` 拒绝（read_only 只是界面属性，
   挡不住 `frappe.client.set_value`，所以真正的闸门在 validate 里）。

严禁在此模块复制结构化 JSON 正文——那会造成第二份权威副本。

服务账号：`attach_reference()` 由文档系统 Bridge 以受限服务账号（非 Administrator）调用，
权限检查沿用 `doc.check_permission("write")`，不要改成 ignore_permissions。
"""
import re

# 契约是 approved_payload_hash = sha256，只收 64 位；32 位（MD5）会让“摘要不变”的承诺失效。
# 校验大小写不敏感（部分工具输出大写），normalize() 统一小写入库。
HASH_RE = re.compile(r"^[0-9a-fA-F]{64}$")
REFERENCE_FIELDS = ("interpretation_document", "interpretation_version", "interpretation_hash")
# 只有受控写入入口能改指针；Desk 手改会被 validate 拦下。
WRITE_FLAG = "reli_interpretation_reference_write"


def reference_errors(values):
    """纯函数校验：values 可以是 dict 或任意对象，返回错误文案列表。"""
    def get(name):
        value = values.get(name) if isinstance(values, dict) else getattr(values, name, None)
        return str(value or "").strip()

    document, version, digest = (get(name) for name in REFERENCE_FIELDS)
    filled = [name for name, value in zip(REFERENCE_FIELDS, (document, version, digest)) if value]
    if not filled:
        return []
    if len(filled) != len(REFERENCE_FIELDS):
        missing = [name for name in REFERENCE_FIELDS if name not in filled]
        return [f"标准解读引用必须三项齐全，缺少：{', '.join(missing)}。"]

    errors = []
    if not HASH_RE.match(digest.lower()):
        errors.append("解读内容摘要必须是 64 位十六进制 sha256（大小写不敏感，入库统一小写）。")
    if any(ch.isspace() for ch in document + version + digest):
        errors.append("标准解读引用字段不允许包含空白字符。")
    return errors


def normalize(values):
    """把 dict 形式的引用值原地规整（去空白、hash 转小写），返回新 dict。"""
    out = dict(values)
    for name in REFERENCE_FIELDS:
        out[name] = str(out.get(name) or "").strip()
    if out["interpretation_hash"]:
        out["interpretation_hash"] = out["interpretation_hash"].lower()
    return out


def validate_reference(doc):
    """给 Test Standard 的 validate 调用：不合规直接抛错（Frappe 侧会转成红条）。"""
    errors = reference_errors(doc)
    if errors:
        import frappe

        frappe.throw("；".join(errors))

    import frappe

    if frappe.flags.get(WRITE_FLAG):
        return
    previous = doc.get_doc_before_save() if hasattr(doc, "get_doc_before_save") else None
    if previous is None:
        # 新建文档没有「旧值」可比，所以单独拦一道：create 时自带指针同样是绕过 attach_reference，
        # 有 create 权限的人可以 frappe.client.insert 一份伪造的 version + 64 位 hash。
        dirty = [name for name in REFERENCE_FIELDS if doc.get(name)]
        if dirty:
            frappe.throw(
                "新建 Test Standard 时不能自带标准解读引用，必须先建标准再由文档系统回写："
                + "、".join(dirty)
            )
        return
    changed = [
        name for name in REFERENCE_FIELDS
        if (previous.get(name) or "") != (doc.get(name) or "")
    ]
    if changed:
        frappe.throw(
            "标准解读引用只能由文档系统回写（attach_reference），不能手工修改："
            + "、".join(changed)
        )


def attach_reference(standard, document_id, approved_version_name, approved_payload_hash):
    """唯一写入入口：把文档系统的已审核版本指针挂到 Test Standard。

    只跑在服务端（Bridge / 文档系统回调，进程内调用；不是 whitelisted 方法，
    外部 HTTP 直接调不到）。调用方需具备 Test Standard 写权限；指针变化写 Comment
    便于追溯，不复制任何正文内容。

    两个已知待办（本 PR 未做，需与文档系统一起定）：
    1. **Document Relation**：`docs/ai-document-system/04-storage-boundaries.md` §4 要求
       writeback 生成 Document Relation，这里只写 Comment。若 Bridge 侧也没有补，这条
       指针写回就不入审计链——落 PR #35/file cabinet 时统一补，不要各自实现一套。
    2. **权限粒度**：`check_permission("write")` 要求整张 Test Standard 的写权限
       （默认只有 Lab Manager 有），所谓「受限服务账号」实际能改标准正文。要真正受限，
       得把三个指针字段设 permlevel 1 并单独授权 Bridge 角色，属 DocType 权限设计改动。
    """
    import frappe

    # for_update：Bridge 可能并发回调同一份标准，不加锁会变成后写覆盖先写。
    doc = frappe.get_doc("Test Standard", standard, for_update=True)
    doc.check_permission("write")
    values = normalize({
        "interpretation_document": document_id,
        "interpretation_version": approved_version_name,
        "interpretation_hash": approved_payload_hash,
    })
    errors = reference_errors(values)
    if errors:
        frappe.throw("；".join(errors))
    if not any(values[name] for name in REFERENCE_FIELDS):
        # 三项全空在 reference_errors 里是合法的，但那是「解绑」不是「挂载」：
        # 允许 attach 传空会绕过 detach 的语义（还留一条空版本 Comment）。
        frappe.throw("attach_reference 不接受空指针；要清空请调用 detach_reference。")

    before = {name: doc.get(name) for name in REFERENCE_FIELDS}
    if before == values:
        return values
    for name in REFERENCE_FIELDS:
        doc.set(name, values[name])
    # 先留痕再保存：同一事务里 Comment 先入队，避免「指针已改但 Comment 写失败」的裸变更。
    doc.add_comment(
        "Info",
        f'标准解读版本引用更新：{values["interpretation_version"]} / '
        f'{values["interpretation_hash"][:12]}',
    )
    frappe.flags[WRITE_FLAG] = True
    try:
        doc.save()
    finally:
        frappe.flags.pop(WRITE_FLAG, None)
    return values


def detach_reference(standard):
    """清空指针（标准换版或解读作废时用，同样只能走服务端）。"""
    import frappe

    # 与 attach_reference 一样取行锁：否则 detach 可能读到旧指针再保存，
    # 把并发 attach 刚挂上的已审核版本静默覆盖掉（lost update），
    # 而指针是外部审核结果的唯一引用，覆盖后 LIMS 会指向错误版本。
    doc = frappe.get_doc("Test Standard", standard, for_update=True)
    doc.check_permission("write")
    if not any(doc.get(name) for name in REFERENCE_FIELDS):
        return
    previous_version = doc.get("interpretation_version")
    doc.add_comment("Info", f"标准解读引用已解绑（原版本 {previous_version}）")
    for name in REFERENCE_FIELDS:
        doc.set(name, "")
    frappe.flags[WRITE_FLAG] = True
    try:
        doc.save()
    finally:
        frappe.flags.pop(WRITE_FLAG, None)
