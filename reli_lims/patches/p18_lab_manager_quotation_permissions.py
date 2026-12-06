"""P18: 给 Lab Manager 授予 ERPNext ``Quotation`` 的读写权限（Issue #64）。

幂等：重复 migrate 不会重复创建 Custom DocPerm；也不会覆盖运维追加的自定义权限。
第一次写入前会把原生 DocPerm 完整镜像下来，因为 Frappe 的 Custom DocPerm 是整体
覆盖语义（详见 ``reli_lims/quotation_permissions.py`` 头部注释与
``docs/PERMISSION_MATRIX.md`` 第 3 节）。

不修改 erpnext/frappe 的 doctype permissions，只写本应用的 Custom DocPerm。
"""
import frappe

from reli_lims.quotation_permissions import ensure_quotation_permissions


def execute():
    result = ensure_quotation_permissions()
    if result["status"] == "created":
        frappe.logger("reli_lims").info(
            "P18 granted Lab Manager read/write on Quotation (mirrored %s native DocPerm(s))",
            result["mirrored"],
        )
    elif result["status"] == "backfilled":
        frappe.logger("reli_lims").info(
            "P18 restored %s native Quotation DocPerm(s) missing from Custom DocPerm; "
            "Lab Manager grant already present",
            result["mirrored"],
        )
    elif result["status"] == "unchanged":
        frappe.logger("reli_lims").info("P18 Lab Manager Quotation permission already present; no-op")
    else:
        frappe.logger("reli_lims").warning(
            "P18 skipped: %s (%s)", result["status"], result.get("reason")
        )

    if result.get("mirrored") or result.get("created"):
        # Custom DocPerm 关系到全站权限，写后立即提交，避免外层异常把授权回滚。
        frappe.db.commit()
