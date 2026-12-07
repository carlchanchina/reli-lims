"""把销售订单上的旧生成状态值迁到三态（reli-lims#89）。"""
import frappe

LEGACY = {"待生成": "未生成", "无需委托": "未生成", "生成失败": "需人工处理"}


def execute():
    for old, new in LEGACY.items():
        frappe.db.sql(
            "update `tabSales Order` set custom_reli_generation_status=%s "
            "where custom_reli_generation_status=%s",
            (new, old),
        )
