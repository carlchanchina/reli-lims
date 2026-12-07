"""Issue #86：委托单 PDF 走本仓 print format，不依赖外部模板。"""
import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class PrintFormatSetupTest(unittest.TestCase):
    def test_template_covers_request_documents(self):
        html = (ROOT / 'reli_lims/print_format_setup.py').read_text(encoding='utf-8')
        for token in ('doc.samples', 'doc.items', 'doc.customer', 'doc.result_judgment'):
            with self.subTest(token=token):
                self.assertIn(token, html)
        for removed in ('report_copies', 'report_language', 'fixture_required', 'photos'):
            with self.subTest(removed=removed):
                self.assertNotIn(removed, html)

    def test_installer_is_idempotent_and_scoped(self):
        source = (ROOT / 'reli_lims/print_format_setup.py').read_text(encoding='utf-8')
        tree = ast.parse(source)
        funcs = {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
        self.assertIn('ensure_test_request_print_format', funcs)
        self.assertIn('PRINT_FORMAT_NAME', source)
        self.assertIn('"Test Request"', source)
        # 幂等：先 exists 再 update，不能每次 migrate 都插一条。
        self.assertIn('frappe.db.exists("Print Format"', source.replace("'", '"'))

    def test_after_migrate_registers_print_format(self):
        hooks = (ROOT / 'reli_lims/hooks.py').read_text(encoding='utf-8')
        self.assertIn('print_format_setup.after_migrate', hooks)
        patch = ROOT / 'reli_lims/patches/p20_test_request_print_format.py'
        self.assertTrue(patch.exists())

    def test_no_external_document_button_for_request(self):
        js = (ROOT / 'reli_lims/public/js/official_toolbar.js').read_text(encoding='utf-8')
        self.assertIn('生成 PDF', js)
        deleted = ROOT / 'reli_lims/public/js/document_output.js'
        self.assertFalse(deleted.exists(), '外部文档按钮脚本应已移除')


if __name__ == '__main__':
    unittest.main()
