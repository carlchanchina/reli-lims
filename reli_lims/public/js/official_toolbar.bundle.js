/* 官方表单外观：业务单据的工具栏只保留原生按钮 + 两个自定义入口。

   - 次要动作统一进 ⋯ 菜单（扉页官方菜单），不占工具栏。
   - suite 的 Document Studio 会给报价单/销售订单等单据再挂一个「生成 PDF」一级按钮
     和一个「文档工作台」分组（内含「高级文档生成」）：前者与原生打印重复，后者属于
     本仓业务不需要的文档中心入口，在全部 refresh 处理器跑完后摘掉，不改 suite 源码。
   - reli_lims 在 suite 之前加载，suite 可能晚一拍才挂按钮，这里用常驻轻量扫描兜底，
     不依赖表单 refresh 事件的触发顺序。 */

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

    const REMOVE_LABELS = ['生成 PDF'];
    const REMOVE_GROUPS = ['文档工作台', 'Document Studio', '高级文档生成'];

    // 直接扫页面上的工具栏，不关心是谁挂的、什么时候挂的。
    const sweep = () => {
        document.querySelectorAll('.page-head .custom-actions').forEach(($area) => {
            $area.querySelectorAll('.inner-group-button[data-label]').forEach((group) => {
                const label = decodeURIComponent(group.getAttribute('data-label') || '');
                if (REMOVE_GROUPS.includes(label)) group.remove();
            });
            $area.querySelectorAll('.inner-button, .inner-group-button').forEach((item) => {
                const text = (item.textContent || '').trim();
                if (REMOVE_LABELS.includes(text) || REMOVE_GROUPS.includes(text)) item.remove();
            });
            // 直接挂在 custom-actions 下的裸按钮（suite 的「生成 PDF」就是这种）
            $area.querySelectorAll('button').forEach((btn) => {
                const text = (btn.textContent || '').trim();
                if (REMOVE_LABELS.includes(text)) btn.remove();
            });
        });
    };

    sweep();
    setInterval(sweep, 800);

    try {
        for (const doctype of ['Quotation', 'Sales Order', 'Test Request', 'Test Report']) {
            frappe.ui.form.on(doctype, {
                refresh(frm) {
                    sweep();
                    if (typeof frm.remove_custom_button === 'function') {
                        REMOVE_LABELS.forEach((label) => {
                            try {
                                frm.remove_custom_button(__(label));
                            } catch (e) { /* 按钮已不存在 */ }
                        });
                    }
                }
            });
        }
    } catch (e) {
        // 工具栏清理不依赖表单事件，注册失败也不影响外观
    }
})();
