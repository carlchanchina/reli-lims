// 「客户确认」和履约中心共用同一个 Test Request 列表。这里只补来源列和无来源标识，
// 不用手写按钮或假字段伪造连接：真正的连接来自 DocType Link（表单 Connections）。
const NO_SOURCE_PILL = '<span class="indicator-pill orange">无来源</span>';
const EMPTY_SOURCE = '<span class="text-muted">—</span>';

function source_link(value, df) {
    // 与 Frappe 列表对 Link 字段的默认渲染一致：保留可点击的来源过滤。
    const escaped = frappe.utils.escape_html(String(value));
    return `<a class="filterable ellipsis" data-filter="${df.fieldname},=,${escaped}">${escaped}</a>`;
}

frappe.listview_settings["Test Request"] = {
    add_fields: ["quotation", "sales_order", "customer", "docstatus"],
    formatters: {
        quotation(value, df, doc) {
            if (value) return source_link(value, df);
            // 两列都空才算无来源；标签只挂在第一列，避免一行两个标签。
            if (doc && doc.sales_order) return EMPTY_SOURCE;
            return NO_SOURCE_PILL;
        },
        sales_order(value, df, doc) {
            if (value) return source_link(value, df);
            return doc && doc.quotation ? EMPTY_SOURCE : '';
        },
    },
};
