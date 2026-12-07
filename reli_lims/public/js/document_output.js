/* Shared by native Quotation, Test Request and Test Report forms.

   文档生成归 wekona_documents（reli-lims#52）：模板、映射与 PDF/Word 渲染都在文档中心，
   这里只负责入口、并发校验与结果回显，不在本仓渲染任何格式。 */
if (!frappe.reli_document_output_registered) {
    frappe.reli_document_output_registered = true;
    const format_labels = () => ({pdf: __('PDF'), docx: __('Word')});
    for (const doctype of ['Quotation', 'Test Request', 'Test Report']) {
        frappe.ui.form.on(doctype, {
            refresh(frm) {
                if (frm.is_new() || !(frm.perm || []).some(row => row.read && row.print)) return;
                frm.add_custom_button(__('生成文档'), async () => {
                    if (frm.is_dirty()) {
                        frappe.msgprint(__('请先保存单据，再生成文档。'));
                        return;
                    }
                    const sourceName = frm.doc.name;
                    const sourceModified = frm.doc.modified;
                    let templates;
                    try {
                        const response = await frappe.call({
                            method: 'wekona_documents.studio.api.list_source_templates',
                            args: {source_doctype: doctype}
                        });
                        templates = response.message || [];
                    } catch (error) {
                        // 文档中心不可用或接口未部署时，必须给出可读提示而不是静默失败。
                        frappe.msgprint(__('读取文档模板失败，请稍后重试或联系管理员。'));
                        return;
                    }
                    if (!templates.length) {
                        frappe.msgprint(__('该单据还没有可用的文档模板，请先在文档中心配置模板与数据映射。'));
                        return;
                    }
                    if (frm.doc.name !== sourceName) return;
                    const labels = format_labels();
                    const selected = () => templates.find(t => t.name === dialog.get_value('template'));
                    const dialog = new frappe.ui.Dialog({
                        title: __('生成文档'),
                        fields: [
                            {fieldname: 'template', label: __('模板'), fieldtype: 'Select', reqd: 1,
                                options: templates.map(t => ({label: t.title, value: t.name})),
                                default: templates[0].name,
                                onchange() {
                                    const template = selected();
                                    if (!template) return;
                                    dialog.set_df_property('output_format', 'options',
                                        template.formats.map(value => ({value, label: labels[value]})));
                                    dialog.set_value('output_format', template.default_format);
                                }},
                            {fieldname: 'output_format', label: __('格式'), fieldtype: 'Select', reqd: 1,
                                options: templates[0].formats.map(value => ({value, label: labels[value]})),
                                default: templates[0].default_format}
                        ],
                        primary_action_label: __('生成'),
                        async primary_action(values) {
                            // 生成前后都校验：WD 用 expected_modified 拒绝并发过期数据。
                            if (frm.is_dirty() || frm.doc.name !== sourceName) {
                                frappe.msgprint(__('单据已发生变化，请保存后重新生成文档。'));
                                return;
                            }
                            dialog.disable_primary_action();
                            try {
                                const result = await frappe.call({
                                    method: 'wekona_documents.studio.api.generate_blocks',
                                    type: 'POST',
                                    freeze: true,
                                    freeze_message: __('正在生成文档…'),
                                    args: {template: values.template, source_doctype: doctype,
                                        source_name: sourceName, expected_modified: sourceModified,
                                        output_format: values.output_format}
                                });
                                const output = result.message;
                                if (!output) return;
                                dialog.hide();
                                const href = output.file_url || output.drive_route;
                                const name = output.file_name || output.generation;
                                frappe.msgprint({title: __('文档已生成'), message: href
                                    ? `<a href="${frappe.utils.escape_html(href)}" target="_blank" rel="noopener">` +
                                      `${frappe.utils.escape_html(name)}</a>`
                                    : frappe.utils.escape_html(name)});
                            } finally {
                                dialog.enable_primary_action();
                            }
                        }
                    });
                    dialog.show();
                }, __('文档'));
                // 最近一次生成的文档：查 reli_lims 自己的统一入口（#72）。
                // 产出实际写在 suite 的 DS Generation，旧接口查 Generated Document 恒空，
                // 且无该 DocType 读权限时抛 PermissionError 弹红色错误——这里一律降级成灰色提示。
                frm.add_custom_button(__('最近生成文档'), async () => {
                    let latest = {};
                    try {
                        const response = await frappe.call({
                            method: 'reli_lims.latest_output.latest',
                            args: {source_doctype: doctype, source_name: frm.doc.name}
                        });
                        latest = (response && response.message) || {};
                    } catch (error) {
                        // 「没权限看产出」与「还没生成」对使用者是同一件事：不报错。
                        latest = {};
                    }
                    const href = latest.file_url || latest.drive_route;
                    if (!latest.generation && !href) {
                        frappe.msgprint({title: __('最近生成文档'),
                            message: __('还没有可查看的生成文档。'), indicator: 'gray'});
                        return;
                    }
                    const label = latest.title || latest.file_name || latest.generation;
                    frappe.msgprint({title: __('最近生成文档'), indicator: 'gray',
                        message: href
                            ? `<a href="${frappe.utils.escape_html(href)}" target="_blank" rel="noopener">` +
                              `${frappe.utils.escape_html(label)}</a>`
                            : frappe.utils.escape_html(label)});
                }, __('文档'));
            }
        });
    }
}
