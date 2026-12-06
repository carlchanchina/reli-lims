// 「客户确认」和履约中心共用同一个 Test Request 列表。这里只补来源列和无来源标识，
// 不用手写按钮或假字段伪造连接：真正的连接来自 DocType Link（表单 Connections）。
const NO_SOURCE_PILL = '<span class="indicator-pill orange">无来源</span>';
const EMPTY_SOURCE = '<span class="text-muted">—</span>';

function source_cell(value, other) {
    // formatter(value, df, doc)；value 为空但有另一侧来源时只留占位，不误报「无来源」。
    if (value) return frappe.utils.escape_html(String(value));
    return other ? EMPTY_SOURCE : '';
}

frappe.listview_settings["Test Request"] = {
    add_fields: ["quotation", "sales_order", "customer", "docstatus"],
    formatters: {
        quotation(value, df, doc) {
            // 两列都空才算无来源；标签只挂在第一列，避免一行两个标签。
            if (!value && !(doc && doc.sales_order)) return NO_SOURCE_PILL;
            return source_cell(value, doc && doc.sales_order);
        },
        sales_order(value, df, doc) {
            return source_cell(value, doc && doc.quotation);
        },
    },
};
