"""Test Request 的来源/履约连接：标准 DocType Link、列表来源列与上游索引字段。

离线约束：这里不依赖已安装的 Frappe，只读仓库里的 DocType / Workspace JSON，
并用最小 frappe 替身验证 `request_links` 的写回规则。
"""
import importlib
import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
REQUEST = ROOT / 'reli_lims/reli_lims/doctype/test_request/test_request.json'
FULFILLMENT = (ROOT / 'reli_lims/reli_lims/workspace/testing_fulfillment_center'
               '/testing_fulfillment_center.json')
COMMERCIAL = (ROOT / 'reli_lims/reli_lims/workspace/commercial_intake_center'
              '/commercial_intake_center.json')
DOWNSTREAM = ('Sample', 'Test Program', 'Test Report')


def doctype(name):
    return json.loads((ROOT / 'reli_lims/reli_lims/doctype' / name.lower().replace(' ', '_')
                       / f'{name.lower().replace(" ", "_")}.json').read_text(encoding='utf-8'))


class Request(dict):
    """Minimal stand-in for a Frappe document:字段既能 .get 又能 .name。"""

    def __init__(self, **values):
        super().__init__(name='REQ-00001', **values)
        self.name = self['name']


class SchemaTest(unittest.TestCase):
    def setUp(self):
        self.schema = json.loads(REQUEST.read_text(encoding='utf-8'))
        self.links = self.schema['links']

    def test_links_cover_sources_and_fulfilment(self):
        pairs = {(row['link_doctype'], row['link_fieldname']) for row in self.links}
        self.assertEqual(pairs, {('Quotation', 'custom_reli_test_request'),
                                 ('Sales Order', 'custom_reli_test_request'),
                                 ('Sample', 'test_request'),
                                 ('Test Program', 'test_request'),
                                 ('Test Report', 'test_request')})
        self.assertEqual(len(self.links), 5)
        groups = {row['group'] for row in self.links}
        self.assertEqual(groups, {'上游来源', '履约执行'})
        # Connections 需要 DocType Link 自己的子表身份，不能漏 parent 字段声明错误。
        for row in self.links:
            self.assertNotIn('url', row)
            self.assertFalse(row.get('hidden'))
            self.assertFalse(row.get('is_child_table'))

    def test_downstream_link_fields_exist_and_point_back(self):
        """link_fieldname 必须是下游 DocType 上真实存在的 Link → Test Request 字段。"""
        for row in self.links:
            if row['link_doctype'] not in DOWNSTREAM:
                continue
            with self.subTest(doctype=row['link_doctype']):
                fields = {field['fieldname']: field for field in doctype(row['link_doctype'])['fields']}
                field = fields[row['link_fieldname']]
                self.assertEqual(field['fieldtype'], 'Link')
                self.assertEqual(field['options'], 'Test Request')

    def test_upstream_field_is_the_shared_index(self):
        patcher, module = _import_request_links()
        self.addCleanup(_restore, patcher)
        field = module.source_field()
        self.assertEqual(field['fieldname'], module.SOURCE_FIELD)
        self.assertEqual(field['fieldtype'], 'Link')
        self.assertEqual(field['options'], 'Test Request')
        self.assertTrue(field['read_only'])
        self.assertTrue(field['allow_on_submit'])
        for row in self.links:
            if row['link_doctype'] in DOWNSTREAM:
                continue
            self.assertEqual(row['link_fieldname'], module.SOURCE_FIELD)

    def test_request_list_shows_source_columns(self):
        fields = {field['fieldname']: field for field in self.schema['fields']}
        for name in ('quotation', 'sales_order', 'customer'):
            with self.subTest(field=name):
                self.assertTrue(fields[name].get('in_list_view'))

    def test_fulfilment_shortcut_excludes_unconfirmed_requests(self):
        definition = json.loads(FULFILLMENT.read_text(encoding='utf-8'))
        rows = {row['label']: row for row in definition['shortcuts']}
        self.assertEqual(json.loads(rows['检测委托单']['stats_filter']), {'docstatus': 1})
        self.assertEqual(rows['检测委托单']['link_to'], 'Test Request')
        self.assertEqual(rows['检测委托单']['doc_view'], 'List')
        # 客户确认入口保持原样，继续用同样一个列表而不是新硬编码 URL。
        commercial = json.loads(COMMERCIAL.read_text(encoding='utf-8'))
        confirm = {row['label']: row for row in commercial['shortcuts']}['客户确认']
        self.assertEqual(confirm['type'], 'DocType')
        self.assertEqual(confirm['link_to'], 'Test Request')
        self.assertEqual(json.loads(confirm['stats_filter']),
                         {'customer_confirmation_state': 'Awaiting Customer Confirmation',
                          'docstatus': 0})


class IndexTest(unittest.TestCase):
    def setUp(self):
        self.linked = {}
        self.writes = []
        self.columns = {'Quotation', 'Sales Order'}

        def has_column(doctype, column):
            return doctype in self.columns

        def get_value(doctype, name, field, *args, **kwargs):
            return self.linked.get((doctype, name))

        def set_value(doctype, name, field, value, **kwargs):
            self.writes.append((doctype, name, value))
            self.linked[(doctype, name)] = value

        self.frappe = types.ModuleType('frappe')
        self.frappe.db = types.SimpleNamespace(has_column=has_column, get_value=get_value,
                                           set_value=set_value, sql=lambda *a, **k: None)
        self.frappe.clear_cache = lambda: None
        self.patcher = patch.dict(sys.modules, {'frappe': self.frappe})
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        sys.modules.pop('reli_lims.request_links', None)
        self.module = importlib.import_module('reli_lims.request_links')
        self.addCleanup(sys.modules.pop, 'reli_lims.request_links', None)

    def request(self, **values):
        return Request(**values)

    def test_free_source_documents_get_the_index(self):
        self.module.sync_sources(self.request(quotation='QT-1', sales_order='SO-1'))
        self.assertEqual(self.writes, [('Quotation', 'QT-1', 'REQ-00001'),
                                       ('Sales Order', 'SO-1', 'REQ-00001')])

    def test_existing_index_of_another_request_is_never_stolen(self):
        self.linked[('Sales Order', 'SO-1')] = 'REQ-00000'
        self.module.sync_sources(self.request(quotation='QT-1', sales_order='SO-1'))
        self.assertEqual(self.writes, [('Quotation', 'QT-1', 'REQ-00001')])
        self.assertEqual(self.linked[('Sales Order', 'SO-1')], 'REQ-00000')

    def test_source_less_draft_writes_nothing(self):
        self.module.sync_sources(self.request())
        self.assertEqual(self.writes, [])

    def test_missing_index_column_is_skipped_before_migrate(self):
        self.columns = set()
        self.module.sync_sources(self.request(quotation='QT-1'))
        self.assertEqual(self.writes, [])

    def test_changing_the_source_clears_the_stale_index(self):
        previous = self.request(quotation='QT-OLD')
        self.linked[('Quotation', 'QT-OLD')] = 'REQ-00001'
        self.module.sync_sources(self.request(quotation='QT-NEW'), previous)
        self.assertEqual(self.writes, [('Quotation', 'QT-OLD', None),
                                       ('Quotation', 'QT-NEW', 'REQ-00001')])

    def test_stale_index_owned_by_another_request_is_left_alone(self):
        previous = self.request(quotation='QT-OLD')
        self.linked[('Quotation', 'QT-OLD')] = 'REQ-00009'
        self.module.sync_sources(self.request(quotation='QT-NEW'), previous)
        self.assertEqual(self.writes, [('Quotation', 'QT-NEW', 'REQ-00001')])
        self.assertEqual(self.linked[('Quotation', 'QT-OLD')], 'REQ-00009')


def _import_request_links():
    stub = types.ModuleType('frappe')
    stub.db = types.SimpleNamespace(sql=lambda *a, **k: None, has_column=lambda *a: False)
    stub.clear_cache = lambda: None
    patcher = patch.dict(sys.modules, {'frappe': stub})
    patcher.start()
    sys.modules.pop('reli_lims.request_links', None)
    module = importlib.import_module('reli_lims.request_links')
    return (patcher, module)


def _restore(patcher):
    patcher.stop()
    sys.modules.pop('reli_lims.request_links', None)


if __name__ == '__main__':
    unittest.main()
