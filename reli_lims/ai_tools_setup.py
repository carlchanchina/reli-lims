"""AI 服务账号的权限落地（#37）。

设计取向：
- **默认只读**：角色只拿白名单 DocType 的 read DocPerm，`desk_access = 0`（不进 Desk）。
- **仅白名单 Draft 写入**：写能力不在 DocPerm 里，而由 ``ai_tools.create_or_update_test_program_draft``
  以受限字段集合完成；给它 Test Program 的 write 权限会让 `frappe.client.set_value` 也能改状态，
  等于把状态门禁绕开。
- 不引入 Frappe Workflow，也不改既有角色（Lab Manager / Engineer / Reviewer）的权限。

`after_migrate()` 幂等：角色已存在、权限已存在时只做一次对齐，不重复插入。
"""
import frappe

from .ai_tools import AI_ROLE

# 只读白名单。Test Report 只读但不给写：AI 不能签发报告（#37 的「不做」）。
READ_DOCTYPES = (
    "Test Request",
    "Test Program",
    "Test Standard",
    "Laboratory Capability",
    "Laboratory Profile",
    "Sample",
    "Test Report",
    "Asset",
)

ROLE_DESCRIPTION = "检测大纲 AI 助手受限服务账号：默认只读，仅经 Tool API 写入 Draft 检测方案草稿"


def ensure_role():
    """角色不存在才建；返回是否新建。"""
    if frappe.db.exists("Role", AI_ROLE):
        return False
    frappe.get_doc({
        "doctype": "Role",
        "role_name": AI_ROLE,
        "desk_access": 0,
        "description": ROLE_DESCRIPTION,
    }).insert(ignore_permissions=True)
    return True


def ensure_read_permissions():
    """补 read DocPerm。

    `add_permission` 本身是幂等的，但它在某些 frappe 版本上签名不同；参数一律走关键字，
    失败就让 after_migrate 报错而不是静默跳过——权限没配上，AI 账号连只读都做不到，
    这种「部署成功但账号不可用」比迁移失败更难查。
    """
    from frappe.permissions import add_permission

    granted = []
    for doctype in READ_DOCTYPES:
        if not frappe.db.exists("DocType", doctype):
            # ERPNext 未安装时 Asset / Sample 之类不存在，不该让 migrate 崩掉。
            continue
        add_permission(doctype, AI_ROLE, permlevel=0, ptype="read")
        granted.append(doctype)
    return granted


def after_migrate():
    created = ensure_role()
    granted = ensure_read_permissions()
    frappe.clear_cache()
    return {"role_created": created, "read_granted": granted}
