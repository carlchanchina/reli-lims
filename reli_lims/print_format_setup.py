"""本仓自带的委托单打印格式：出 PDF 不依赖 wekona_documents 的模板配置。"""
import frappe
from frappe import _

PRINT_FORMAT_NAME = "检测委托单"
PRINT_FORMAT_DOCTYPE = "Test Request"


def render_html():
    """Jinja 模板：只用 Test Request 自有字段，一张纸写完委托事实。"""
    return """
<div class="reli-request-print">
  <style>
    .reli-request-print { font-size: 12px; color: #222; }
    .reli-request-print h2 { font-size: 20px; margin: 0 0 4px; }
    .reli-request-print .meta { color: #666; margin-bottom: 12px; }
    .reli-request-print table { width: 100%; border-collapse: collapse; margin-bottom: 12px; }
    .reli-request-print th, .reli-request-print td {
      border: 1px solid #ccc; padding: 4px 6px; text-align: left; vertical-align: top;
    }
    .reli-request-print th { background: #f4f5f6; font-weight: 600; }
    .reli-request-print h4 { margin: 14px 0 6px; font-size: 13px; }
  </style>
  <h2>{{ _("检测委托单") }}</h2>
  <p class="meta">{{ doc.name }}{% if doc.title %} · {{ doc.title }}{% endif %}</p>

  <table>
    <tr><th>{{ _("委托单位") }}</th><td>{{ doc.customer_display_name or doc.customer or "" }}</td>
        <th>{{ _("委托日期") }}</th><td>{{ frappe.format_date(doc.request_date) }}</td></tr>
    <tr><th>{{ _("联系人") }}</th><td>{{ doc.contact_person or "" }}</td>
        <th>{{ _("联系电话") }}</th><td>{{ doc.contact_phone or "" }}</td></tr>
    <tr><th>{{ _("要求完成日期") }}</th><td>{{ frappe.format_date(doc.delivery_date) }}</td>
        <th>{{ _("状态") }}</th><td>{{ _(doc.business_stage or "") }}</td></tr>
  </table>

  <h4>{{ _("委托样品") }}</h4>
  <table>
    <tr><th>#</th><th>{{ _("样品编号") }}</th><th>{{ _("产品名称") }}</th>
        <th>{{ _("型号") }}</th><th>{{ _("数量") }}</th></tr>
    {% for row in doc.samples %}
    <tr><td>{{ loop.index }}</td><td>{{ row.sample_code or "" }}</td>
        <td>{{ row.product_name or "" }}</td><td>{{ row.model or "" }}</td>
        <td>{{ row.quantity }}</td></tr>
    {% endfor %}
  </table>

  <h4>{{ _("检测项目") }}</h4>
  <table>
    <tr><th>#</th><th>{{ _("项目编号") }}</th><th>{{ _("检测项目") }}</th>
        <th>{{ _("检测依据") }}</th><th>{{ _("试验条件") }}</th></tr>
    {% for row in doc.items %}
    <tr><td>{{ loop.index }}</td><td>{{ row.item_code or "" }}</td>
        <td>{{ row.test_project or row.test_method or "" }}</td>
        <td>{{ row.standard or "" }}</td><td>{{ row.test_condition or "" }}</td></tr>
    {% endfor %}
  </table>

  <h4>{{ _("客户要求") }}</h4>
  <table>
    <tr><th>{{ _("结果判定") }}</th><td>{{ _(doc.result_judgment or "") }}{% if doc.judgment_basis %}
        （{{ doc.judgment_basis }}）{% endif %}</td>
        <th>{{ _("分包") }}</th><td>{{ _(doc.subcontract_consent or "") }}</td></tr>
    <tr><th>{{ _("样品处置") }}</th><td>{{ _(doc.sample_return or "") }}</td>
        <th>{{ _("报告要求") }}</th><td>{{ doc.report_requirements or "" }}</td></tr>
  </table>

  {% if doc.confirmed_by %}
  <p>{{ _("确认人") }}：{{ doc.confirmed_by }} · {{ frappe.format_date(doc.confirmed_on) }}</p>
  {% endif %}
</div>
""".strip()


def ensure_test_request_print_format():
    """幂等：确保本仓自带的打印格式存在，并设为 Test Request 的默认打印格式。"""
    html = render_html()
    existing = frappe.db.exists("Print Format", PRINT_FORMAT_NAME)
    if existing:
        doc = frappe.get_doc("Print Format", PRINT_FORMAT_NAME)
        changed = False
        for field, value in (("html", html), ("doc_type", PRINT_FORMAT_DOCTYPE),
                             ("print_format_type", "Jinja"), ("module", "Reli LIMS")):
            if doc.get(field) != value:
                doc.set(field, value)
                changed = True
        if changed:
            doc.save(ignore_permissions=True)
    else:
        frappe.get_doc({
            "doctype": "Print Format",
            "name": PRINT_FORMAT_NAME,
            "doc_type": PRINT_FORMAT_DOCTYPE,
            "module": "Reli LIMS",
            "print_format_type": "Jinja",
            "html": html,
        }).insert(ignore_permissions=True)
    # DocType 的默认打印格式：没有配置时用原生默认渲染，这里显式指向本仓格式。
    if frappe.db.get_value("DocType", PRINT_FORMAT_DOCTYPE, "default_print_format") != PRINT_FORMAT_NAME:
        frappe.db.set_value("DocType", PRINT_FORMAT_DOCTYPE, "default_print_format",
                            PRINT_FORMAT_NAME, update_modified=False)
    frappe.clear_cache(doctype=PRINT_FORMAT_DOCTYPE)
    return PRINT_FORMAT_NAME


def after_migrate():
    try:
        ensure_test_request_print_format()
    except Exception:
        frappe.log_error(message=frappe.get_traceback(),
                         title="reli_lims: 委托单打印格式安装失败")
