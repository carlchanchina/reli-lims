"""官方工具栏守卫（reli-lims#81）。

业务表单的工具栏只保留 ERPNext 原生按钮，外加最多两个本仓自定义入口：
「来源单据」和「选择检测项目」。其余动作必须走 ⋯ 菜单（`page.add_menu_item`），
不允许在工具栏一级平铺；文档生成、生成 PDF、高级文档生成这类重复/无用入口
不得由本仓或 suite 留在工具栏上。
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JS_DIR = ROOT / "reli_lims" / "public" / "js"
TEST_REQUEST_JS = ROOT / "reli_lims" / "reli_lims" / "doctype" / "test_request" / "test_request.js"

# 允许留在工具栏一级的按钮：来源单据 + 选择检测项目。
TOOLBAR_ALLOWED = {
    "sales_order_testing.js": ["选择检测服务", "来源报价"],
    "capability_quotation.js": ["选择检测服务"],
    "capability_request.js": ["选择检测能力"],
}

# 必须进 ⋯ 菜单的动作（文件 → 文案）。
MENU_REQUIRED = {
    "sales_order_testing.js": ["重试生成检测委托"],
    "quotation_acceptance.js": ["在 CRM 中打开", "记录客户接受"],
    "capability_request.js": ["从报价导入项目"],
    "test_request.js": ["请求客户确认", "分享私有附件给客户", "发送客户填写链接",
                        "查看客户链接", "撤销客户链接", "实验室审核", "登记收样", "生成实验计划"],
}

FORBIDDEN_IN_TOOLBAR = ["生成文档", "最近生成文档", "生成 PDF", "高级文档生成"]


def _js_files():
    files = {path.name: path for path in JS_DIR.glob("*.js")}
    files["test_request.js"] = TEST_REQUEST_JS
    return files


def _toolbar_labels(source):
    """收集 `frm.add_custom_button(` 的字面量文案；动态 label 变量记为 `<dynamic>`。"""
    labels = []
    for match in re.finditer(r"frm\.add_custom_button\(\s*([^\n]*)", source):
        head = match.group(1)
        if head.startswith("label,"):
            continue  # reli_menu 的离线回退分支，不是真正的工具栏按钮
        literal = re.match(r"__\(\s*[\"']([^\"']+)[\"']", head)
        labels.append(literal.group(1) if literal else "<dynamic>")
    return labels


class OfficialToolbarTest(unittest.TestCase):
    def test_toolbar_keeps_only_source_and_item_entry(self):
        files = _js_files()
        for filename, allowed in TOOLBAR_ALLOWED.items():
            labels = _toolbar_labels(files[filename].read_text(encoding="utf-8"))
            for label in labels:
                self.assertTrue(
                    label in allowed or label == "<dynamic>",
                    f"{filename} 的工具栏多了「{label}」，应进 ⋯ 菜单",
                )
        # Test Request 只留一个来源入口（动态 label = source.label）。
        tr_labels = _toolbar_labels(TEST_REQUEST_JS.read_text(encoding="utf-8"))
        self.assertEqual(sorted(tr_labels), ["<dynamic>"])

    def test_secondary_actions_live_in_the_menu(self):
        sources = {
            filename: (TEST_REQUEST_JS if filename == "test_request.js"
                       else JS_DIR / filename).read_text(encoding="utf-8")
            for filename in MENU_REQUIRED
        }
        for filename, labels in MENU_REQUIRED.items():
            for label in labels:
                pattern = re.compile(
                    r"(?:reli_menu\(frm|reli_lims\.form_actions\.menu\(frm),\s*__\([\"']" + re.escape(label)
                )
                self.assertRegex(sources[filename], pattern,
                                 f"{filename} 的「{label}」没有进 ⋯ 菜单")

    def test_no_document_generation_buttons_on_forms(self):
        for name, path in _js_files().items():
            if name in ("official_toolbar.js", "official_toolbar.bundle.js"):
                continue
            source = path.read_text(encoding="utf-8")
            for label in FORBIDDEN_IN_TOOLBAR:
                self.assertNotIn(label, source, f"{name} 不应再出现「{label}」")
        self.assertFalse((JS_DIR / "document_output.js").exists())

    def test_suite_duplicate_buttons_are_removed_after_refresh(self):
        source = (JS_DIR / "official_toolbar.js").read_text(encoding="utf-8")
        for doctype in ["Quotation", "Sales Order", "Test Request", "Test Report"]:
            self.assertIn(doctype, source)
        self.assertIn("REMOVE_LABELS = ['生成 PDF']", source)
        self.assertIn("'文档工作台'", source)
        # suite 在本仓之后加载，移除必须延后并重试。
        import runpy
        hooks = runpy.run_path(str(ROOT / "reli_lims" / "hooks.py"))
        self.assertIn("official_toolbar.bundle.js", hooks["app_include_js"])
        self.assertIn("setInterval(sweep", source)
        self.assertIn("sweep();\n    setInterval", source)

    def test_suite_latest_output_is_overridden_quietly(self):
        """suite 的「最近生成文档」区块改走本仓只读入口，避免无权限时弹红色错误。"""
        import runpy
        hooks = runpy.run_path(str(ROOT / "reli_lims" / "hooks.py"))
        overrides = hooks["override_whitelisted_methods"]
        for method in ("suite.document_studio.api.latest_output",
                       "wekona_documents.studio.api.latest_output"):
            self.assertEqual(overrides.get(method), "reli_lims.latest_output.latest")

    def test_secondary_actions_are_never_grouped_in_the_toolbar(self):
        """分组下拉也算工具栏装饰，这里要求次要动作只在 menu helper 里出现。"""
        for name, path in _js_files().items():
            if name == "official_toolbar.js":
                continue
            source = path.read_text(encoding="utf-8")
            for match in re.finditer(r"frm\.add_custom_button\((.+?)\)\s*[,;)]", source, re.S):
                self.assertNotRegex(match.group(1), r"\},?\s*__\(",
                                    f"{name} 仍有带分组参数的一级按钮")


if __name__ == "__main__":
    unittest.main()
