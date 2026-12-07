/* 官方表单外观：业务单据的工具栏只保留原生按钮 + 两个自定义入口。

   - 次要动作统一进 ⋯ 菜单（扉页官方菜单），不占工具栏。
   - suite 的 Document Studio 会给报价单/销售订单等单据再挂一个「生成 PDF」一级按钮
     和一个「文档工作台」分组（内含「高级文档生成」）：前者与原生打印重复，后者属于
     本仓业务不需要的文档中心入口，在全部 refresh 处理器跑完后摘掉，不改 suite 源码。
   - reli_lims 在 suite 之前加载，suite 可能晚一拍才挂按钮，所以按时间点重试并短暂
     监听工具栏变化，直到这几个按钮不再出现。 */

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
    const tries = [0, 300, 1000, 2500, 5000, 8000, 12000];

    const toolbar = (frm) => {
        // v16 里工具栏可能挂在路由 page 上、不在表单 wrapper 内，两处都找一遍
        const scopes = [];
        if (frm.page && frm.page.wrapper) scopes.push(frm.page.wrapper);
        scopes.push(document);
        for (const scope of scopes) {
            const found = scope.querySelector('.page-head .custom-actions');
            if (found) return found;
        }
        return null;
    };

    const strip = (frm) => {
        if (!frm) return;
        const $area = toolbar(frm);
        // 先用 DOM 兜底摘掉按钮/分组，避免不同 app 版本分组名不一致
        if ($area) {
            $area.querySelectorAll('.inner-group-button[data-label]').forEach((group) => {
                const label = decodeURIComponent(group.getAttribute('data-label') || '');
                if (REMOVE_GROUPS.includes(label)) group.remove();
            });
            $area.querySelectorAll('.inner-button, .inner-group-button').forEach((item) => {
                const text = (item.textContent || '').trim();
                if (REMOVE_LABELS.includes(text) || REMOVE_GROUPS.includes(text)) item.remove();
            });
        }
        // 再同步 frappe 内部的按钮登记表；单个失败不能影响整体清理
        if (typeof frm.remove_custom_button === 'function') {
            REMOVE_LABELS.forEach((label) => {
                try {
                    frm.remove_custom_button(__(label));
                } catch (e) { /* 按钮已不存在 */ }
            });
        }
    };

    const watch = (frm) => {
        const $area = toolbar(frm);
        if (!$area || typeof MutationObserver !== 'function') return;
        const observer = new MutationObserver(() => strip(frm));
        observer.observe($area, { childList: true, subtree: true });
        // suite 的分组按钮可能随异步 chunk 更晚挂上，持续盯 15 秒再收手。
        const timer = setInterval(() => strip(frm), 500);
        setTimeout(() => {
            observer.disconnect();
            clearInterval(timer);
        }, 15000);
    };

    for (const doctype of ['Quotation', 'Sales Order', 'Test Request', 'Test Report']) {
        frappe.ui.form.on(doctype, {
            refresh(frm) {
                tries.forEach((delay) => setTimeout(() => strip(frm), delay));
                setTimeout(() => watch(frm), 0);
            }
        });
    }
})();
