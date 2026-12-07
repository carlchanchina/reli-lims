"""doctype_js 重复注册守卫的离线测试（reli-lims#73）。

用临时目录里的假 app 复现 `Quotation: public/js/document_studio.js` 被两个 app
同时注册的情形；本仓自身的 hooks 也参与回归，确保没有内部重复。
"""

import runpy
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from reli_lims import doctype_js_guard  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _app(root, hooks_source, name="app"):
    app_dir = Path(root) / name
    app_dir.mkdir(parents=True)
    (app_dir / "hooks.py").write_text(hooks_source, encoding="utf-8")
    return str(app_dir)


class DoctypeJsGuardTests(unittest.TestCase):
    def test_reli_lims_registers_one_generation_entry_per_form(self):
        """静态断言：本仓每张表单只有一套生成入口，且只调 wekona_documents 的生成接口。"""
        source = (ROOT / "reli_lims/public/js/document_output.js").read_text(encoding="utf-8")

        self.assertEqual(source.count("add_custom_button(__('生成文档')"), 1)
        self.assertNotIn("高级文档生成", source)
        self.assertNotIn("生成 PDF", source)
        generation_calls = [
            line.strip() for line in source.splitlines()
            if "generate_blocks" in line and "method" in line or "generate_blocks'" in line
        ]
        self.assertTrue(generation_calls)
        for line in generation_calls:
            self.assertIn("wekona_documents.studio.api.generate_blocks", line)

    def test_same_script_on_same_doctype_from_two_apps_is_a_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            one = _app(Path(tmp) / "one", (
                "doctype_js = {'Quotation': 'public/js/document_studio.js'}\n"), "one")
            two = _app(Path(tmp) / "two", (
                "doctype_js = {'Quotation': 'public/js/document_studio.js'}\n"), "two")

            messages = doctype_js_guard.conflicts([one, two])

        self.assertEqual(len(messages), 1)
        self.assertIn("Quotation", messages[0])
        self.assertIn("document_studio.js", messages[0])

    def test_assets_prefix_and_list_form_are_normalized(self):
        with tempfile.TemporaryDirectory() as tmp:
            one = _app(Path(tmp) / "one", (
                "doctype_js = {'Test Request': ['js/document_studio.js', 'js/other.js']}\n"), "one")
            two = _app(Path(tmp) / "two", (
                "doctype_js = {'Test Request': '/assets/two/js/document_studio.js'}\n"), "two")

            messages = doctype_js_guard.conflicts([one, two])

        self.assertEqual(len(messages), 1)
        self.assertIn("document_studio.js", messages[0])

    def test_distinct_scripts_and_doctypes_do_not_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            one = _app(Path(tmp) / "one", (
                "doctype_js = {'Quotation': 'public/js/a.js', 'Test Report': 'public/js/c.js'}\n"), "one")
            two = _app(Path(tmp) / "two", (
                "doctype_js = {'Quotation': 'public/js/b.js'}\n"), "two")

            self.assertEqual(doctype_js_guard.conflicts([one, two]), [])

    def test_missing_hooks_file_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty = Path(tmp) / "empty"
            empty.mkdir()
            self.assertEqual(doctype_js_guard.conflicts([str(empty)]), [])

    def test_reli_lims_itself_registers_each_script_once_per_doctype(self):
        hooks = runpy.run_path(str(ROOT / "reli_lims/hooks.py"))

        for doctype, value in hooks["doctype_js"].items():
            scripts = [value] if isinstance(value, str) else list(value)
            self.assertEqual(len(scripts), len(set(scripts)),
                             f"{doctype} 注册了重复的脚本: {scripts}")

    def test_repository_siblings_do_not_double_register_studio_scripts(self):
        """兄弟仓已 checkout 时才检查真实冲突；CI 上没有这些目录就跳过。"""
        candidates = [
            ROOT.parent / "wekona_documents/wekona_documents",
            ROOT.parent / "frappe-suite/suite",
            ROOT.parent / "suite/suite",
        ]
        roots = [str(path) for path in candidates if (path / "hooks.py").exists()]
        if not roots:
            self.skipTest("本机没有兄弟仓 checkout")

        found = doctype_js_guard.conflicts([str(ROOT / "reli_lims")] + roots)
        self.assertEqual(found, [], f"存在跨 app 重复注册：{found}")


if __name__ == "__main__":
    unittest.main()
