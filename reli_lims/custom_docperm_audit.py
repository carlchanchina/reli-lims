"""Custom DocPerm 覆盖体检（Issue #74）。

Frappe 的 ``Custom DocPerm`` 是**整体覆盖**语义：某 DocType 只要存在一条
Custom DocPerm，原生 ``DocPerm`` 的其余角色就全部失效（见
``docs/PERMISSION_MATRIX.md`` 第 3 节与 ``reli_lims/quotation_permissions.py``）。
DEV 上已有 9 个 DocType 中招：Drive 系列与 Writer 系列只剩 NTBLN Suite User，
Generated Document 只剩 CNAS Parse Bridge。

本模块提供一个可重复运行的只读体检：

- :func:`audit_custom_docperms`：遍历所有存在 Custom DocPerm 的 DocType，
  比较原生 DocPerm 角色集，输出丢失清单（不写库）。
- :func:`run_audit`：体检 + 只对本应用（``reli_lims``）拥有的 DocType 自动回填，
  其它 app 的 DocType 只报告不回填；任何异常都不向外抛出，不阻断 migrate。
- :func:`run_custom_docperm_audit`：白名单入口，DEV 上手动跑体检用。

体检本身只读，回填走 :func:`backfill_owned_doctypes`，逐条 insert Custom DocPerm
并清理受影响 DocType 的缓存。
"""

import frappe

from reli_lims.quotation_permissions import PERM_FLAGS

OWN_APP = "reli_lims"


def _permlevel(row):
    try:
        return int(row.get("permlevel") or 0)
    except (TypeError, ValueError):
        return 0


def _role_keys(rows):
    return {(row.get("role"), _permlevel(row)) for row in rows if row.get("role")}


def _custom_rows(doctype):
    return frappe.get_all(
        "Custom DocPerm",
        filters={"parent": doctype},
        fields=["name", "role", "permlevel"] + list(PERM_FLAGS),
        limit_page_length=0,
    ) or []


def _standard_rows(doctype):
    return frappe.get_all(
        "DocPerm",
        filters={"parent": doctype, "parenttype": "DocType"},
        fields=["role", "permlevel", "if_owner"] + list(PERM_FLAGS),
        limit_page_length=0,
    ) or []


def _doctypes_with_custom_perms():
    rows = frappe.get_all(
        "Custom DocPerm",
        fields=["parent"],
        limit_page_length=0,
    ) or []
    doctypes = []
    for row in rows:
        doctype = row.get("parent")
        if doctype and doctype not in doctypes:
            doctypes.append(doctype)
    return doctypes


def _owner_app(doctype):
    """DocType 归属的 app；取不到时返回 None，按"非本应用"处理（只报告）。"""
    try:
        module = getattr(frappe.get_meta(doctype), "module", None)
        if not module:
            return None
        # Module Def 的 name 与 module_name 在不同版本下可能不同，两种都试。
        for filters in ({"module_name": module}, {"name": module}):
            app = frappe.db.get_value("Module Def", filters, "app_name")
            if app:
                return app
    except Exception:
        return None
    return None


def _collect(doctypes=None):
    records = []
    for doctype in doctypes or _doctypes_with_custom_perms():
        custom_rows = _custom_rows(doctype)
        standard_rows = _standard_rows(doctype)
        present = _role_keys(custom_rows)
        missing_rows = [
            row for row in standard_rows
            if (row.get("role"), _permlevel(row)) not in present
        ]
        records.append(
            {
                "doctype": doctype,
                "owner_app": _owner_app(doctype),
                "custom_rows": custom_rows,
                "standard_rows": standard_rows,
                "missing_rows": missing_rows,
            }
        )
    return records


def _insert_custom_docperm(doctype, row):
    doc = frappe.get_doc(
        {
            "doctype": "Custom DocPerm",
            "parent": doctype,
            "role": row.get("role"),
            "permlevel": _permlevel(row),
            "if_owner": int(row.get("if_owner") or 0),
            **{flag: int(row.get(flag) or 0) for flag in PERM_FLAGS},
        }
    )
    doc.insert(ignore_permissions=True)
    return getattr(doc, "name", None)


def audit_custom_docperms(doctypes=None):
    """只读体检，返回可直接做 JSON 输出的丢失角色清单。"""
    report = []
    for record in _collect(doctypes):
        missing = record["missing_rows"]
        report.append(
            {
                "doctype": record["doctype"],
                "owner_app": record["owner_app"],
                "custom_roles": sorted(
                    {row.get("role") for row in record["custom_rows"] if row.get("role")}
                ),
                "missing_roles": sorted(
                    {(row.get("role"), _permlevel(row)) for row in missing}
                ),
                "missing_count": len(missing),
                "fixable": record["owner_app"] == OWN_APP,
            }
        )
    return report


def backfill_owned_doctypes(records=None):
    """只给本应用拥有的 DocType 回填丢失的原生 DocPerm 行，幂等。"""
    records = records if records is not None else _collect()
    fixed = []
    for record in records:
        if record["owner_app"] != OWN_APP or not record["missing_rows"]:
            continue
        created = []
        for row in record["missing_rows"]:
            created.append(_insert_custom_docperm(record["doctype"], row))
        frappe.clear_cache(doctype=record["doctype"])
        fixed.append({"doctype": record["doctype"], "created": created})
    return fixed


def _log_warnings(records):
    logger = None
    try:
        logger = frappe.logger("reli_lims")
    except Exception:
        logger = None
    if logger is None:
        return
    for record in records:
        if not record["missing_rows"]:
            continue
        roles = ", ".join(
            sorted({f"{row.get('role')}@{_permlevel(row)}" for row in record["missing_rows"]})
        )
        logger.warning(
            "Custom DocPerm 覆盖：%s（归属 %s）丢失原生角色 %s",
            record["doctype"],
            record["owner_app"] or "unknown",
            roles,
        )


def run_audit(backfill=True):
    """体检 + 可选回填；永不抛出，保证 migrate 不被阻断。"""
    result = {
        "ok": True,
        "audited": 0,
        "missing_doctypes": [],
        "backfilled": [],
        "entries": [],
        "error": None,
    }
    try:
        records = _collect()
    except Exception as exc:  # pragma: no cover - 防御性：体检失败不能阻断 migrate
        result["ok"] = False
        result["error"] = str(exc)
        try:
            frappe.logger("reli_lims").warning("Custom DocPerm 体检失败：%s", exc)
        except Exception:
            pass
        return result

    result["audited"] = len(records)
    result["missing_doctypes"] = [
        record["doctype"] for record in records if record["missing_rows"]
    ]
    result["entries"] = [
        {
            "doctype": record["doctype"],
            "owner_app": record["owner_app"],
            "missing_roles": sorted(
                {(row.get("role"), _permlevel(row)) for row in record["missing_rows"]}
            ),
        }
        for record in records
        if record["missing_rows"]
    ]

    _log_warnings(records)

    if backfill:
        try:
            result["backfilled"] = backfill_owned_doctypes(records)
        except Exception as exc:  # 回填失败也只记录，不改状态
            result["ok"] = False
            result["error"] = str(exc)
            try:
                frappe.logger("reli_lims").warning("Custom DocPerm 回填失败：%s", exc)
            except Exception:
                pass
    return result


@frappe.whitelist()
def run_custom_docperm_audit(backfill=1):
    """DEV 手动入口：``bench execute reli_lims.custom_docperm_audit.run_custom_docperm_audit``。"""
    try:
        do_backfill = bool(int(backfill))
    except (TypeError, ValueError):
        do_backfill = bool(backfill)
    return run_audit(backfill=do_backfill)
