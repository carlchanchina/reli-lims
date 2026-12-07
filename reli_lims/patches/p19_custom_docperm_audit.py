"""P19: Custom DocPerm 覆盖体检（Issue #74）。

每次 migrate 跑一次只读体检：清点「存在 Custom DocPerm 后丢失原生角色」的 DocType，
并对本应用（reli_lims）拥有的 DocType 自动回填丢失的原生 DocPerm 行。
其它 app 的 DocType（suite / wekona_documents 等）只报告不回填，归属仓另处理。

体检失败只记日志，不阻断 migrate。
"""

import frappe


def execute():
    from reli_lims.custom_docperm_audit import run_audit

    result = run_audit(backfill=True)
    logger = frappe.logger("reli_lims")
    if not result.get("ok"):
        logger.warning("P19 Custom DocPerm 体检未完成：%s", result.get("error"))
        return result

    logger.info(
        "P19 Custom DocPerm 体检：检查 %s 个 DocType，%s 个存在覆盖，回填 %s 个",
        result["audited"],
        len(result["missing_doctypes"]),
        len(result["backfilled"]),
    )
    for entry in result["entries"]:
        logger.warning(
            "P19 覆盖报告：%s（归属 %s）丢失 %s",
            entry["doctype"],
            entry["owner_app"] or "unknown",
            ", ".join(f"{role}@{level}" for role, level in entry["missing_roles"]),
        )
    return result
