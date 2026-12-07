"""Lab Manager access to ERPNext ``Quotation`` (Issue #64).

Frappe 的 ``Custom DocPerm`` 是**整体覆盖**语义：只要某个 DocType 出现一条
Custom DocPerm，该 DocType 的原生 ``DocPerm`` 角色集就不再参与 ``get_valid_perms``
（见 ``docs/PERMISSION_MATRIX.md`` 第 3 节的实测结论）。所以这里不能简单地
"给 Lab Manager 加一条 read"，必须在第一次写入前把现有原生权限完整镜像下来，
再追加 Lab Manager，否则 Sales User / Sales Manager / Maintenance 会同时失去报价权限。

模块对外只暴露一个幂等入口 :func:`ensure_quotation_permissions`，
由 ``reli_lims.patches.p18_lab_manager_quotation_permissions`` 在 migrate 时调用。
重复执行只会补缺失的行，不会重复创建，也不会覆盖运维后来追加的自定义权限。
"""

import frappe

QUOTATION = "Quotation"
LAB_MANAGER = "Lab Manager"

# Custom DocPerm / DocPerm 的权限位；完整复制，避免镜像后功能退化。
PERM_FLAGS = (
    "select",
    "read",
    "write",
    "create",
    "delete",
    "submit",
    "cancel",
    "amend",
    "report",
    "export",
    "import",
    "share",
    "print",
    "email",
)

# Lab Manager 在报价单上需要的权限：能看、能改、能提交、能打印/导出/分享，
# 但不给 delete / cancel / amend —— 报价单的作废与修订仍归商务角色。
LAB_MANAGER_GRANTS = {
    "select": 1,
    "read": 1,
    "write": 1,
    "create": 1,
    "submit": 1,
    "report": 1,
    "export": 1,
    "print": 1,
    "email": 1,
    "share": 1,
    "delete": 0,
    "cancel": 0,
    "amend": 0,
    "import": 0,
}

_PERMLEVEL = 0


def _custom_rows(doctype):
    return frappe.get_all(
        "Custom DocPerm",
        filters={"parent": doctype},
        fields=["name", "role", "permlevel"],
    )


def _standard_rows(doctype):
    return frappe.get_all(
        "DocPerm",
        filters={"parent": doctype, "parenttype": "DocType"},
        fields=["role", "permlevel", "if_owner"] + list(PERM_FLAGS),
    )


def _insert_custom_docperm(doctype, role, permlevel, grants, if_owner=0):
    doc = frappe.get_doc(
        {
            "doctype": "Custom DocPerm",
            "parent": doctype,
            "role": role,
            "permlevel": permlevel,
            "if_owner": if_owner,
            **{flag: int(grants.get(flag) or 0) for flag in PERM_FLAGS},
        }
    )
    doc.insert(ignore_permissions=True)
    return doc.name


def _mirror_missing_standard_perms(doctype, rows):
    """把缺失的原生 DocPerm 复制成 Custom DocPerm。

    只要某个角色在 Custom DocPerm 里已存在同 permlevel 的行，就认为它已被
    显式管理（可能被运维收紧），不再用原生值覆盖回去。缺的行才补。
    """
    present = {(row.get("role"), row.get("permlevel") or 0) for row in rows}
    mirrored = 0
    for row in _standard_rows(doctype):
        key = (row["role"], row.get("permlevel") or 0)
        if key in present:
            continue
        _insert_custom_docperm(
            doctype,
            row["role"],
            row.get("permlevel") or 0,
            {flag: row.get(flag) for flag in PERM_FLAGS},
            if_owner=row.get("if_owner") or 0,
        )
        present.add(key)
        mirrored += 1
    return mirrored


def ensure_quotation_permissions():
    """幂等地保证 Lab Manager 能读写报价单，且不损失原生角色权限。

    返回 ``{"status", "doctype", "mirrored", "created", "existing"}``。
    """
    if not frappe.db.exists("DocType", QUOTATION):
        return {"status": "skipped", "doctype": QUOTATION, "reason": "doctype-missing"}

    if not frappe.db.exists("Role", LAB_MANAGER):
        return {"status": "skipped", "doctype": QUOTATION, "reason": "role-missing"}

    rows = _custom_rows(QUOTATION)
    # 每次执行都补齐「原生角色里有、Custom DocPerm 里没有」的行：
    # 只要写过一条 Custom DocPerm，Frappe 就整体忽略原生 DocPerm，
    # 缺的角色会直接失去报价权限（DEV 曾出现过 Custom DocPerm 只有 Lab Manager、
    # Sales User / Sales Manager / Maintenance 全部失权的状态）。
    mirrored = _mirror_missing_standard_perms(QUOTATION, rows)
    if mirrored:
        rows = _custom_rows(QUOTATION)

    existing = [
        row for row in rows
        if row.get("role") == LAB_MANAGER and (row.get("permlevel") or 0) == _PERMLEVEL
    ]
    if existing:
        if mirrored:
            frappe.clear_cache(doctype=QUOTATION)
        return {
            "status": "backfilled" if mirrored else "unchanged",
            "doctype": QUOTATION,
            "mirrored": mirrored,
            "created": 0,
            "existing": len(existing),
        }

    _insert_custom_docperm(QUOTATION, LAB_MANAGER, _PERMLEVEL, LAB_MANAGER_GRANTS)
    frappe.clear_cache(doctype=QUOTATION)
    return {
        "status": "created",
        "doctype": QUOTATION,
        "mirrored": mirrored,
        "created": 1,
        "existing": 0,
    }


def has_lab_manager_quotation_access(user):
    """给验收脚本/test 用：该用户此刻能否读写报价单。"""
    return {
        "read": bool(frappe.has_permission(QUOTATION, "read", user=user)),
        "write": bool(frappe.has_permission(QUOTATION, "write", user=user)),
    }
