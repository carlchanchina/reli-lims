/* 官方表单外观：业务单据的工具栏只保留原生按钮 + 两个自定义入口。

   - 次要动作统一进 ⋯ 菜单（扉页官方菜单），不占工具栏。
   - suite 的 Document Studio 会给报价单/销售订单等单据再挂一个「生成 PDF」一级按钮
     和一个「高级文档生成」(Document Studio 分组)：前者与原生打印重复，后者属于本仓
     业务不需要的文档中心入口，在全部 refresh 处理器跑完后摘掉，不修改 suite 源码。
   - reli_lims 在 suite 之前加载，所以移除必须延后一拍。 */

(() => {
    window.reli_lims = window.reli_lims || {};
    reli_lims.form_actions = reli_lims.form_actions || {};
    // 次要动作入口：有 page 时进 ⋯ 菜单；无 page 的场景（离线桩）退回一级按钮，测试仍可点击。
    reli_lims.form_actions.menu = (frm, label, action) => {
        if (frm.page && typeof frm.page.add_menu_item === 'function') {
            frm.page.add_menu_item(label, action);
            return;
        }
        frm.add_custom_button(label, action);
    };

    for (const doctype of ['Quotation', 'Sales Order', 'Test Request', 'Test Report']) {
        frappe.ui.form.on(doctype, {
            refresh(frm) {
                setTimeout(() => {
                    frm.remove_custom_button(__('生成 PDF'));
                    frm.remove_custom_button(__('高级文档生成'), __('Document Studio'));
                }, 0);
            }
        });
    }
})();
