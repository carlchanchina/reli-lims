"""Test Standard -> 文档系统已审核解读版本的只读指针。

边界（docs/ai-document-system/04-storage-boundaries.md §2「结构化抽取」）：
结构化解读的唯一事实源是 wekona_documents 的 Approved Version(Structured)，LIMS 只允许
存 (a) 业务字段、(b) 引用指针。所以本模块只做三件事：

1. 校验指针要么全空、要么三项齐全（document / version / hash），半截指针比没有更危险；
2. 校验 hash 形态（sha256 十六进制），挡住手填 `v2` `latest` 这类值；
3. 提供唯一写入入口 `attach_reference()`，供 Bridge/文档系统回写，且在指针变化时留日志。

严禁在此模块复制结构化 JSON 正文——那会造成第二份权威副本。
"""
import re

HASH_RE = re.compile(r"^[0-9a-f]{32,64}$")
REFERENCE_FIELDS = ("interpretation_document", "interpretation_version", "interpretation_hash")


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
        errors.append("解读内容摘要必须是 sha256 十六进制（32-64 位小写十六进制字符串）。")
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


def attach_reference(standard, document_id, approved_version_name, approved_payload_hash):
    """唯一写入入口：把文档系统的已审核版本指针挂到 Test Standard。

    只跑在服务端（Bridge / 文档系统回调）。调用方需具备 Test Standard 写权限；
    指针变化写 Comment 便于追溯，不复制任何正文内容。
    """
    import frappe

    doc = frappe.get_doc("Test Standard", standard)
    doc.check_permission("write")
    values = normalize({
        "interpretation_document": document_id,
        "interpretation_version": approved_version_name,
        "interpretation_hash": approved_payload_hash,
    })
    errors = reference_errors(values)
    if errors:
        frappe.throw("；".join(errors))

    before = {name: doc.get(name) for name in REFERENCE_FIELDS}
    if before == values:
        return values
    for name in REFERENCE_FIELDS:
        doc.set(name, values[name])
    doc.save()
    doc.add_comment("Info", f'标准解读版本引用更新：{values["interpretation_version"]} / '
                           f'{values["interpretation_hash"][:12]}')
    return values
