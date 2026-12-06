"""Document binding contracts.

Rendering (PDF/Word/Excel) moved to ``wekona_documents`` in reli-lims#52, so these tests
need no Frappe site and no office-format libraries: they cover the data binding that
stays here plus the guard that no renderer creeps back in.
"""
import importlib
import json
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]

FRAPPE = ModuleType('frappe')
setattr(FRAPPE, 'parse_json',
        lambda value: json.loads(value) if isinstance(value, str) else value)
setattr(FRAPPE, '_dict', dict)
setattr(FRAPPE, 'get_doc', Mock())
setattr(FRAPPE, 'db', SimpleNamespace(get_value=Mock(return_value=None)))
setattr(FRAPPE, 'whitelist', lambda *args, **kwargs: (lambda fn: fn))
setattr(FRAPPE, 'throw', Mock(side_effect=Exception('throw')))
setattr(FRAPPE, 'ValidationError', type('ValidationError', (Exception,), {}))
setattr(FRAPPE, 'PermissionError', PermissionError)
setattr(FRAPPE, 'has_permission', Mock(return_value=True))
setattr(FRAPPE, 'get_all', Mock(return_value=[]))

_PREVIOUS_FRAPPE = None
_IMPORTED = set()


def setUpModule():
    """Whole-module stub: mapping resolves helpers such as capability_quotation at call time."""
    global _PREVIOUS_FRAPPE, _IMPORTED
    _PREVIOUS_FRAPPE = sys.modules.get('frappe')
    _IMPORTED = {name for name in sys.modules if name.startswith('reli_lims')}
    sys.modules['frappe'] = FRAPPE


def tearDownModule():
    """Drop modules bound to the stub so site tests in the same process re-import cleanly."""
    for name in [name for name in sys.modules
                 if name.startswith('reli_lims') and name not in _IMPORTED]:
        sys.modules.pop(name, None)
    if _PREVIOUS_FRAPPE is None:
        sys.modules.pop('frappe', None)
    else:
        sys.modules['frappe'] = _PREVIOUS_FRAPPE


def binding(module):
    """Import a binding module against the stub Frappe (the layer is pure data shaping)."""
    sys.modules.pop(module, None)
    return importlib.import_module(module)


class ColumnTests(unittest.TestCase):
    def test_three_lab_documents_have_columns(self):
        registry = binding('reli_lims.document_binding.registry')
        for doctype in ('Quotation', 'Test Request', 'Test Report'):
            spec = registry.get_columns(doctype)
            self.assertTrue(spec.columns)
            self.assertTrue(spec.title)
        with self.assertRaises(ValueError):
            registry.get_columns('Customer')


class MappingTests(unittest.TestCase):
    def test_quotation_mapping_uses_native_totals_and_empty_fields(self):
        quotation = binding('reli_lims.document_binding.mapping.quotation')
        ctx = quotation.build_context(dict(name='Q-中文', customer_name='示例客户', currency='CNY',
            grand_total=99, items=[dict(item_name='振动', qty=2, rate=60, amount=90)]))
        self.assertEqual(ctx['rows'][0][-1], '90')
        self.assertIn(['价税合计', '99 CNY'], ctx['fields'])
        self.assertNotIn('None', str(ctx))

    def test_capability_quote_print_prefers_chinese_name_and_saved_conditions(self):
        quotation = binding('reli_lims.document_binding.mapping.quotation')
        ctx = quotation.build_context(dict(items=[dict(item_code='RELI-SVC-123', item_name='疲劳载荷试验',
            custom_reli_capability='CAP-1', description='<p>保持时间（分钟）：15</p>')]))
        self.assertEqual(ctx['rows'][0][1], '疲劳载荷试验\n保持时间（分钟）：15')
        self.assertNotIn('RELI-SVC-123', str(ctx))

    def test_request_and_report_mapping_keep_samples_and_results(self):
        commission = binding('reli_lims.document_binding.mapping.commission')
        report_module = binding('reli_lims.document_binding.mapping.test_report')
        ctx = commission.build_context(dict(name='WT-1',
            samples=[dict(sample_code='S1', product_name='样品', quantity=2)],
            items=[dict(test_method='低温', standard='A', applicable_sample_codes='S1')]))
        self.assertIn('S1', str(ctx))
        self.assertIn('低温', str(ctx))
        report = report_module.build_context(dict(name='R-1', status='Draft'), dict(items=[
            dict(test_method='低温', standard='A', result='PASS', conclusion='符合要求')]))
        self.assertIn('草稿', report['notice'])
        self.assertIn('符合要求', str(report['rows']))
        self.assertNotIn('notes', report)  # internal notes are not customer deliverables


class PermissionTests(unittest.TestCase):
    def setUp(self):
        self.sources = binding('reli_lims.document_binding.sources')
        FRAPPE.get_doc.reset_mock(side_effect=True)

    def test_source_document_requires_read_print_and_export_for_spreadsheets(self):
        doc = Mock()
        FRAPPE.get_doc.return_value = doc
        self.sources.source_document('Test Request', 'WT-1')
        doc.check_permission.assert_any_call('read')
        doc.check_permission.assert_any_call('print')
        doc.apply_fieldlevel_read_permissions.assert_called_once()
        doc.check_permission.reset_mock()
        self.sources.source_document('Test Request', 'WT-1', 'xlsx')
        doc.check_permission.assert_any_call('export')

    def test_link_labels_are_loaded_with_read_permission(self):
        doc = Mock()
        doc.as_dict.return_value = dict(items=[dict(test_method='M-1', standard='S-1')])
        method = Mock()
        method.as_dict.return_value = dict(method_name='低温试验')
        standard = Mock()
        standard.as_dict.return_value = dict(full_name='GB/T 示例标准')
        FRAPPE.get_doc.side_effect = [method, standard]
        ctx = self.sources.label_items(doc.as_dict())
        self.assertIn('低温试验', str(ctx['items']))
        self.assertIn('GB/T 示例标准', str(ctx['items']))
        method.check_permission.assert_called_with('read')
        standard.check_permission.assert_called_with('read')

    def test_denied_link_aborts_the_binding(self):
        doc = Mock()
        doc.as_dict.return_value = dict(items=[dict(test_method='M-1')])
        denied = Mock()
        denied.check_permission.side_effect = PermissionError('denied')
        FRAPPE.get_doc.side_effect = [denied]
        with self.assertRaises(PermissionError):
            self.sources.label_items(doc.as_dict())


class BoundaryTests(unittest.TestCase):
    """Rendering belongs to wekona_documents; this app must not grow it back."""

    def test_no_office_renderer_imports_in_the_app(self):
        offenders = []
        for path in (ROOT / 'reli_lims').rglob('*.py'):
            if '__pycache__' in path.parts:
                continue
            text = path.read_text(encoding='utf-8', errors='ignore')
            for needle in ('from docx', 'import docx', 'openpyxl', 'reportlab'):
                if needle in text:
                    offenders.append(f'{path.relative_to(ROOT)}: {needle}')
        self.assertEqual(offenders, [])

    def test_dependencies_and_package_are_gone(self):
        pyproject = (ROOT / 'pyproject.toml').read_text(encoding='utf-8')
        self.assertNotIn('python-docx', pyproject)
        self.assertNotIn('openpyxl', pyproject)
        self.assertFalse((ROOT / 'reli_lims' / 'document_output').exists())


if __name__ == '__main__':
    unittest.main()
