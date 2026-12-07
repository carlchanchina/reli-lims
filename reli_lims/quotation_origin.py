"""One-hop quotation party + fulfillable testing lines (reli-lims#88).

A Customer quotation exposes ``party_name``; a CRM quotation exposes a deal whose
``erpnext_customer`` is already set by wekona_china when the quote was created.
No CRM Organization / China Enterprise Link joins remain.
"""
import frappe
from frappe import _
from frappe.utils import flt

CRM_DEAL = "CRM Deal"
TESTING = "检测服务"
MISSING_CUSTOMER = _("该报价来自 CRM 商机，但商机还没有关联 ERPNext 客户。"
                     "请先在客户工作台关联工商主档并建立客户，再生成委托。")


def quotation_customer(name, throw=False):
    quote = frappe.db.get_value("Quotation", name, ["quotation_to", "party_name"], as_dict=True)
    if not quote:
        return None
    if quote.quotation_to == "Customer":
        return quote.party_name
    if quote.quotation_to != CRM_DEAL:
        return None
    customer = frappe.db.get_value(CRM_DEAL, quote.party_name, "erpnext_customer")
    if not customer and throw:
        frappe.throw(MISSING_CUSTOMER)
    return customer or None


def deal_customers(deals):
    deals = [name for name in set(filter(None, deals)) if name]
    if not deals:
        return {}
    rows = frappe.get_all(CRM_DEAL, filters={"name": ["in", deals]},
                          fields=["name", "erpnext_customer"])
    return {row.name: row.erpnext_customer for row in rows if row.erpnext_customer}


def deal_names_for_customer(customer):
    return sorted(frappe.get_all(CRM_DEAL, filters={"erpnext_customer": customer}, pluck="name")) if customer else []


def quotation_customer_map(rows):
    resolved = deal_customers([row.party_name for row in rows if row.quotation_to == CRM_DEAL])
    return {row.name: row.party_name if row.quotation_to == "Customer" else resolved.get(row.party_name)
            for row in rows}


def ordered_quantity(quotation_item):
    return flt(frappe.db.sql("""select coalesce(sum(i.qty), 0) from `tabSales Order Item` i
        join `tabSales Order` so on so.name = i.parent
        where i.quotation_item = %s and so.docstatus < 2""", (quotation_item,))[0][0])


def remaining_quantity(row, exclude_request=None):
    return max(flt(row.qty) - ordered_quantity(row.name), 0)


def is_testing_line(row):
    return row.get("custom_reli_business_type") == TESTING and bool(row.get("custom_reli_capability"))


def fulfillable_lines(quotation, exclude_request=None):
    rows = frappe.db.sql("""select name, idx, item_code, item_name, qty, rate,
        custom_reli_business_type, custom_reli_capability, custom_reli_configuration,
        custom_reli_test_project from `tabQuotation Item` where parent = %s
        order by idx asc limit 500""", (quotation,), as_dict=True)
    result = []
    for row in rows:
        if is_testing_line(row) and row.get("custom_reli_configuration"):
            remaining = remaining_quantity(row, exclude_request)
            if remaining > 0:
                result.append(dict(row, remaining_qty=remaining))
    return result
