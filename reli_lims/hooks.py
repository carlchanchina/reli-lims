app_name = "reli_lims"
app_title = "检测工作台"
app_publisher = "ReliLab"
app_description = "Lean laboratory execution module for ERPNext/Frappe"
app_email = ""
app_license = "MIT"

required_apps = ["erpnext"]

fixtures = [
    {"dt": "Role", "filters": [["name", "in", ["Lab Manager", "Lab Engineer", "Lab Reviewer", "Mercur Integration", "Laboratory Directory Reader"]]]},
    {"dt": "Custom HTML Block", "filters": [["name", "in", ["Reli Four Centers"]]]},
]

app_logo_url = "/assets/reli_lims/images/reli-lims.svg"

# Real user route of the "RELI LIMS V2" Workspace: /desk/<module>/<workspace>,
# both slugged. The value is pinned to reli_lims.routes.command_center_route()
# by tests/test_workspace_navigation.py so it cannot drift from the Workspace
# definition; hooks.py stays import-free because offline tests run it via runpy.
app_home = "/desk/reli-lims/reli-lims-v2"

# FCRM routes are shared by the Workspace definition and the Quotation form.
extend_bootinfo = "reli_lims.crm_navigation.extend_bootinfo"

app_include_js = ["business_relations.bundle.js", "official_toolbar.bundle.js"]
app_include_css = ["workbench.bundle.css"]

add_to_apps_screen = [
    {
        "name": app_name,
        "title": app_title,
        "logo": app_logo_url,
        "route": app_home,
        "has_permission": "reli_lims.permissions.has_app_permission",
    }
]

# Server-derived business stages keep the native Kanban in sync.
doc_events = {
    dt: {event: "reli_lims.progress.update_progress" for event in
         ("on_update", "on_submit", "on_cancel", "after_delete")}
    for dt in ("Test Request", "Sample", "Test Program", "Test Report")
}
after_migrate = ["reli_lims.setup_v1.after_migrate"]

scheduler_events = {"daily": ["reli_lims.progress.refresh_all"]}

# 官方表单外观：业务表单只保留两个自定义按钮（来源单据、选择检测项目），
# 其余动作收进 ⋯ 菜单；同时摘掉 suite 重复挂的「生成 PDF / 高级文档生成」。
doctype_js = {dt: 'public/js/official_toolbar.js'
              for dt in ('Quotation', 'Sales Order', 'Test Request', 'Test Report')}

# Sprint4: native private attachment changes invalidate technical confirmation.
doc_events['File'] = {event: 'reli_lims.request_confirmation.file_changed' for event in ('after_insert','on_update','after_delete')}
after_migrate.append('reli_lims.request_confirmation_setup.after_migrate')
doc_events['File']['validate'] = 'reli_lims.request_confirmation.validate_file_visibility'

after_migrate.append("reli_lims.capability_quotation.after_migrate")
after_migrate.append("reli_lims.capability_catalog.after_migrate")
after_migrate.append("reli_lims.patches.p161_legacy_dictionary_cleanup.after_migrate")
# Custom DocPerm 覆盖体检（#74）：migrate 时清点并回填本应用 DocType 丢失的原生角色。
after_migrate.append("reli_lims.patches.p19_custom_docperm_audit.execute")
after_migrate.append("reli_lims.workbench_navigation.after_migrate")
after_migrate.append("reli_lims.ui_terms.after_migrate")
after_migrate.append("reli_lims.print_format_setup.after_migrate")
doctype_js["Quotation"] = ["public/js/official_toolbar.js", "public/js/capability_quotation.js"]
doc_events["Quotation"] = {"validate": "reli_lims.capability_quotation.validate"}
doctype_js["Test Request"] = ["public/js/official_toolbar.js", "public/js/capability_request.js"]
doc_events["Test Request"]["validate"] = "reli_lims.capability_request.validate"
doctype_js["Item"] = "public/js/item_relations.js"
jinja = {"methods": ["reli_lims.execution_records.print_context"]}

# 客户共同填写：复用原生 Web Form + Web Form Request，不引入新的表单系统。
after_migrate.append("reli_lims.customer_share_setup.after_migrate")
override_whitelisted_methods = {
    "frappe.website.doctype.web_form.web_form.accept": "reli_lims.customer_share.accept",
    # suite 的「最近生成文档」区块在无 Generated Document 读权限时抛 PermissionError，
    # 表单上会弹红色「权限错误」。改用本仓只读入口：读不到就返回空，不改 suite 源码。
    "suite.document_studio.api.latest_output": "reli_lims.latest_output.latest",
    "wekona_documents.studio.api.latest_output": "reli_lims.latest_output.latest",
}
doc_events["Test Request"]["on_trash"] = "reli_lims.customer_share.prevent_linked_trash"

# P4 extends ERPNext commercial documents and Asset without replacing their models.
after_migrate.append("reli_lims.p4_setup.after_migrate")
# 检测大纲 AI 助手的受限账号：只读 DocPerm + 仅经 Tool API 写 Draft（#37）。
after_migrate.append("reli_lims.ai_tools_setup.after_migrate")
# 委托单 ↔ 上游报价/销售订单的标准 DocType Link 索引（只填空值，不改业务数据）。
after_migrate.append("reli_lims.request_links.after_migrate")
# 索引是派生缓存：每日对账把绕过保存钩子的写（db.set_value、导入、裸 SQL）修回来。
scheduler_events["daily"].append("reli_lims.request_links.reconcile")
doc_events["Item"] = {"validate": "reli_lims.sales_order_testing.validate_item"}
doc_events["Quotation"]["validate"] = ["reli_lims.sales_order_testing.validate_lines", "reli_lims.capability_quotation.validate"]
doc_events["Sales Order"] = {
    "before_validate": "reli_lims.sales_order_testing.inherit_quotation_terms",
    "validate": "reli_lims.sales_order_testing.validate_lines",
    "on_submit": "reli_lims.sales_order_testing.on_submit",
    "on_update_after_submit": "reli_lims.sales_order_testing.changed",
    "before_cancel": "reli_lims.sales_order_testing.before_cancel",
    "on_cancel": "reli_lims.sales_order_testing.changed",
}
# 上游索引字段只由 request_links 的裸 SQL 维护：普通表单保存会把打开时读到的旧值
# 原样写回，抹掉已有连接。草稿走 validate，已提交单据的保存走 update_after_submit
# （Frappe 跳过了 validate 但仍写整行），两条路径都要把它还原成库里的值。
# 一律追加而不是赋值，避免盖掉其它 app 注册的同事件钩子。
for _source in ("Quotation", "Sales Order"):
    _events = doc_events.setdefault(_source, {})
    for _event in ("validate", "before_update_after_submit"):
        _handlers = _events.get(_event)
        _handlers = [] if _handlers is None else (
            [_handlers] if isinstance(_handlers, str) else list(_handlers))
        _events[_event] = _handlers + ["reli_lims.request_links.preserve_index"]
doc_events["Test Request"]["validate"] = ["reli_lims.capability_request.validate", "reli_lims.sales_order_testing.validate_request_source"]
doc_events["Asset"] = {"validate": "reli_lims.equipment.validate_asset"}
doc_events["Test Program"]["validate"] = "reli_lims.equipment.validate_execution"
doctype_js["Sales Order"] = ["public/js/official_toolbar.js", "public/js/sales_order_testing.js"]
doctype_js["Asset"] = "public/js/laboratory_equipment.js"

doctype_js["Quotation"].append("public/js/quotation_acceptance.js")

jinja["methods"].append("reli_lims.document_binding.mapping.quotation.customer_quotation_context")

for dt in ("Sales Invoice", "Delivery Note"):
    doc_events[dt] = {event: "reli_lims.sales_order_testing.commercial_return_changed" for event in ("on_submit", "on_cancel")}
scheduler_events["daily"].append("reli_lims.sales_order_testing.reconcile_orders")

# Declare reli_lims business DocTypes as eligible targets for Wekona Documents mapping.
wekona_documents_mapping_apps = ["reli_lims"]

# Four-repo closure: append-only qualification evidence and laboratory isolation.
# Wekona Documents owns permissions for its own DocTypes via scoped_access.
permission_query_conditions = {
    "Laboratory Capability": "reli_lims.integration_access.capability_query",
    "Capability Source": "reli_lims.integration_access.source_query",
    "Laboratory Profile": "reli_lims.integration_access.profile_query",
    "Item": "reli_lims.integration_access.item_query",
}
has_permission = {
    "Laboratory Capability": "reli_lims.integration_access.capability_permission",
    "Capability Source": "reli_lims.integration_access.source_permission",
    "Capability Upload": "reli_lims.integration_access.upload_permission",
    "Laboratory Profile": "reli_lims.integration_access.profile_permission",
    "Item": "reli_lims.integration_access.item_permission",
}
for dt in ("Laboratory Capability", "Test Standard", "Laboratory Profile", "Capability Source", "Test Item Catalog"):
    doc_events.setdefault(dt, {})["on_update"] = "reli_lims.capability_eligibility.changed"
scheduler_events.setdefault("hourly", []).append("reli_lims.capability_eligibility.refresh_all")

# Dedicated role DocPerms are narrowed by the document hooks above.
after_migrate.append("reli_lims.integration_setup.after_migrate")
