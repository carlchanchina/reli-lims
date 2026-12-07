"""安装本仓自带的委托单打印格式（reli-lims#86）。"""
import frappe


def execute():
    from reli_lims.print_format_setup import ensure_test_request_print_format
    try:
        ensure_test_request_print_format()
    except Exception:
        # 打印格式装不上不能阻断 migrate，页面会退回原生默认打印。
        frappe.log_error(message=frappe.get_traceback(),
                         title="reli_lims: p20 委托单打印格式安装失败")
