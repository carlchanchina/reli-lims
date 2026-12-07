frappe.listview_settings["Test Request"] = {
	onload(listview) {
		// 列表顶部常驻唯一的新建入口：不受当前筛选影响，一键打开空白委托表单。
		if (!frappe.model.can_create("Test Request")) return;
		listview.page.set_primary_action(__("新建委托申请单"), () => frappe.new_doc("Test Request"));
	},
};
