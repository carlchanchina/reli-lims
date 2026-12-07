"""Test Request 的来源/履约连接：标准 DocType Link、列表来源列与上游索引字段。

离线约束：这里不依赖已安装的 Frappe，只读仓库里的 DocType / Workspace JSON，
并用最小 frappe 替身验证 `request_links` 的写回、回指与悬挂修复。
"""
import importlib
import json
import re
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


def _import_request_links(frappe_stub):
    patcher = patch.dict(sys.modules, {'frappe': frappe_stub})
    patcher.start()
    sys.modules.pop('reli_lims.request_links', None)
    return patcher, importlib.import_module('reli_lims.request_links')


def _restore(patcher):
    patcher.stop()
    sys.modules.pop('reli_lims.request_links', None)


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
        self.assertEqual({row['group'] for row in self.links}, {'上游来源', '履约执行'})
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
                # 连接查询每次开表单都要跑，字段必须可走索引。
                self.assertTrue(field.get('search_index') or field.get('unique'))

    def test_upstream_field_is_the_shared_index(self):
        patcher, module = _import_request_links(types.ModuleType('frappe'))
        self.addCleanup(_restore, patcher)
        field = module.source_field()
        self.assertEqual(field['fieldname'], module.SOURCE_FIELD)
        self.assertEqual(field['fieldtype'], 'Link')
        self.assertEqual(field['options'], 'Test Request')
        # 只是导航索引：不给商务角色暴露死链，也要能被 DocType Link 查询命中。
        self.assertTrue(field['read_only'])
        self.assertTrue(field['allow_on_submit'])
        self.assertTrue(field['hidden'])
        self.assertTrue(field['search_index'])
        for row in self.links:
            if row['link_doctype'] in DOWNSTREAM:
                continue
            self.assertEqual(row['link_fieldname'], module.SOURCE_FIELD)

    def test_request_list_shows_source_columns(self):
        fields = {field['fieldname']: field for field in self.schema['fields']}
        for name in ('quotation', 'sales_order', 'customer'):
            with self.subTest(field=name):
                self.assertTrue(fields[name].get('in_list_view'))
        for name in ('quotation', 'sales_order'):
            with self.subTest(field=name):
                # first_request() / after_migrate() 都按这两列过滤，必须能走索引。
                self.assertTrue(fields[name].get('search_index'))

    def test_source_saves_restore_the_index(self):
        """草稿走 validate，已提交单据的保存走 update_after_submit，两处都要挂上。"""
        hooks = importlib.import_module('reli_lims.hooks')
        handler = 'reli_lims.request_links.preserve_index'
        for doctype_name in ('Quotation', 'Sales Order'):
            with self.subTest(doctype=doctype_name):
                validate = hooks.doc_events[doctype_name]['validate']
                handlers = [validate] if isinstance(validate, str) else validate
                # 必须是最后一个：后面的 handler 若写这个字段，还原就被覆盖了。
                self.assertEqual(handlers[-1], handler)
                after = hooks.doc_events[doctype_name]['before_update_after_submit']
                after = [after] if isinstance(after, str) else after
                self.assertEqual(after[-1], handler)

    def test_index_is_reconciled_daily(self):
        """绕过保存钩子的写入（db.set_value、导入、裸 SQL）最多一天修回来。"""
        hooks = importlib.import_module('reli_lims.hooks')
        self.assertIn('reli_lims.request_links.reconcile', hooks.scheduler_events['daily'])

    def test_fulfilment_shortcut_excludes_unconfirmed_requests(self):
        definition = json.loads(FULFILLMENT.read_text(encoding='utf-8'))
        rows = {row['label']: row for row in definition['shortcuts']}
        self.assertEqual(json.loads(rows['检测委托单']['stats_filter']), {'docstatus': 1})
        self.assertEqual(rows['检测委托单']['link_to'], 'Test Request')
        self.assertEqual(rows['检测委托单']['doc_view'], 'List')
        # 同一工作区里无法过滤的 DocType Link 必须改名成「全部委托单」，不留同名双入口。
        cards = {row['label']: row for row in definition['links'] if row.get('link_to') == 'Test Request'}
        self.assertEqual(set(cards), {'全部委托单'})
        self.assertNotIn('stats_filter', cards['全部委托单'])

    def test_customer_confirmation_entry_stays_a_filtered_list(self):
        commercial = json.loads(COMMERCIAL.read_text(encoding='utf-8'))
        confirm = {row['label']: row for row in commercial['shortcuts']}['客户确认']
        self.assertEqual(confirm['type'], 'DocType')
        self.assertEqual(confirm['link_to'], 'Test Request')
        self.assertEqual(json.loads(confirm['stats_filter']),
                         {'customer_confirmation_state': 'Awaiting Customer Confirmation',
                          'docstatus': 0})

    def test_every_other_entry_point_means_confirmed_requests(self):
        """凡是通向委托单列表的入口，都必须显式过滤 docstatus=1。

        #87 之后首页只留「中心入口」，条目统一由侧栏承担；这里改成对每个
        表面做通配检查：出现的 test-request 链接只能带 docstatus=1，避免
        将来有人把未过滤的入口加回首页或侧栏。
        """
        home = (ROOT / 'reli_lims/templates/workbench/home.html').read_text(encoding='utf-8')
        block = json.loads((ROOT / 'reli_lims/fixtures/custom_html_block.json')
                           .read_text(encoding='utf-8'))[0]['html']
        sidebar_path = ROOT / 'reli_lims/reli_lims/sidebar/reli_lims/reli_lims.json'
        sidebar = json.loads(sidebar_path.read_text(encoding='utf-8'))
        for name, source in (('home.html', home), ('custom html block', block),
                             ('sidebar', sidebar_path.read_text(encoding='utf-8'))):
            with self.subTest(source=name):
                for href in re.findall(r'/desk/reli-lims/test-request[^"\s]*', source):
                    if 'customer_confirmation_state=' in href:
                        # 待客户确认的入口本来就该是 docstatus=0，由下面的断言单独管。
                        continue
                    self.assertIn('docstatus=1', href, f'{name} 出现未过滤的委托单入口：{href}')
        entry = {row['label']: row for row in sidebar['items']}['检测委托单']
        self.assertEqual(entry['link_type'], 'URL')
        self.assertEqual(entry['url'], '/desk/reli-lims/test-request?docstatus=1')
        confirmation = {row['label']: row for row in sidebar['items']}['客户确认委托']
        self.assertEqual(confirmation['url'],
                         '/desk/reli-lims/test-request'
                         '?customer_confirmation_state=Awaiting%20Customer%20Confirmation')


class FakeDb:
    """模拟 `update ... where ifnull(field,'')=%s` 的比较写入。"""

    def __init__(self, requests, sources,
                 columns=('Quotation', 'Sales Order', 'Sales Order Item')):
        self.requests = requests
        self.sources = sources
        self.columns = set(columns)
        self.updates = []
        self.released_items = []

    def has_column(self, doctype, column):
        return doctype in self.columns

    def get_value(self, doctype, name, field, *args, **kwargs):
        return self.sources.get((doctype, name))

    def sql(self, query, params=None, **kwargs):
        if 'tabSales Order Item' in query:
            self.released_items.append(params)
            return []
        if query.lstrip().startswith('update'):
            value, name, expected = params
            doctype = 'Quotation' if 'tabQuotation' in query else 'Sales Order'
            self.updates.append((doctype, name, value, expected))
            if (self.sources.get((doctype, name)) or '') == expected:
                self.sources[(doctype, name)] = value
            return []
        # 悬挂索引巡检：返回指向已不存在委托的行
        names = {row['name'] for row in self.requests}
        doctype = 'Quotation' if 'tabQuotation' in query else 'Sales Order'
        return [{'name': name, 'custom_reli_test_request': value}
                for (source_doctype, name), value in self.sources.items()
                if source_doctype == doctype and value and value not in names]


class Request(dict):
    """最小 Frappe 文档替身：字段既能 .get 又能 .name。"""

    def __init__(self, values):
        super().__init__(values)
        self.name = values['name']


class StubCase(unittest.TestCase):
    """共用最小 frappe 替身；子类各自定义行为断言。"""

    def setUp(self):
        self.requests = []
        self.sources = {}
        self.frappe = types.ModuleType('frappe')
        self.db = FakeDb(self.requests, self.sources)
        self.frappe.db = self.db
        self.frappe.get_all = self._get_all
        self.clears = []
        self.frappe.clear_cache = lambda: self.clears.append(1)
        self.patcher = patch.dict(sys.modules, {'frappe': self.frappe})
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        sys.modules.pop('reli_lims.request_links', None)
        self.module = importlib.import_module('reli_lims.request_links')
        self.addCleanup(sys.modules.pop, 'reli_lims.request_links', None)

    def _get_all(self, doctype, filters=None, fields=None, order_by=None, pluck=None,
                 limit=None, limit_page_length=None, **kwargs):
        filters = filters or {}
        rows = []
        for row in self.requests:
            matched = True
            for field, condition in filters.items():
                value = row.get(field)
                if isinstance(condition, tuple):
                    operator, operand = condition
                    if operator == '!=' and value == operand:
                        matched = False
                    if operator == 'is' and operand == 'set' and not value:
                        matched = False
                elif value != condition:
                    matched = False
            if matched:
                rows.append(row)
        rows.sort(key=lambda row: row.get('creation', ''))
        names = [row.get(pluck) for row in rows] if pluck else rows
        return names[:limit] if limit else names

    def request(self, name='REQ-00001', **values):
        doc = dict(name=name, creation=values.pop('creation', '2026-12-01'), **values)
        self.requests.append(doc)
        return Request(doc)

    def forget(self, name):
        self.requests.remove(next(row for row in self.requests if row['name'] == name))


class Source:
    """上游商务单据替身：只暴露 validate 钩子会用到的 get/set/doctype/name。"""

    def __init__(self, doctype, name, value=None):
        self.doctype = doctype
        self.name = name
        self.values = {'custom_reli_test_request': value}
        self.sets = []

    def get(self, fieldname, default=None):
        return self.values.get(fieldname, default)

    def set(self, fieldname, value):
        self.values[fieldname] = value
        self.sets.append((fieldname, value))


class IndexTest(StubCase):
    def test_free_source_documents_get_the_index(self):
        self.module.sync_sources(self.request(quotation='QT-1', sales_order='SO-1'))
        self.assertEqual(self.sources, {('Quotation', 'QT-1'): 'REQ-00001',
                                       ('Sales Order', 'SO-1'): 'REQ-00001'})

    def test_existing_index_of_another_request_is_never_stolen(self):
        self.sources[('Sales Order', 'SO-1')] = 'REQ-00000'
        self.module.sync_sources(self.request(quotation='QT-1', sales_order='SO-1'))
        self.assertEqual(self.sources[('Sales Order', 'SO-1')], 'REQ-00000')
        self.assertEqual(self.sources[('Quotation', 'QT-1')], 'REQ-00001')
        # 抢占只靠写入条件挡住，不是先读后写。
        self.assertIn(('Sales Order', 'SO-1', 'REQ-00001', ''), self.db.updates)

    def test_source_less_draft_writes_nothing(self):
        self.module.sync_sources(self.request())
        self.assertEqual(self.db.updates, [])

    def test_missing_index_column_is_skipped_before_migrate(self):
        self.db.columns = set()
        self.module.sync_sources(self.request(quotation='QT-1'))
        self.assertEqual(self.db.updates, [])

    def test_changing_the_source_hands_the_old_index_to_the_next_request(self):
        first = self.request(quotation='QT-OLD')
        self.module.sync_sources(first)
        sibling = self.request(name='REQ-00002', quotation='QT-OLD', creation='2026-12-02')
        self.module.sync_sources(Request(dict(self.requests[0], quotation='QT-NEW')),
                                  previous=first)
        self.assertEqual(self.sources[('Quotation', 'QT-OLD')], sibling.name)
        self.assertEqual(self.sources[('Quotation', 'QT-NEW')], 'REQ-00001')

    def test_stale_index_without_surviving_request_is_cleared(self):
        first = self.request(quotation='QT-OLD')
        self.module.sync_sources(first)
        self.module.sync_sources(Request(dict(self.requests[0], quotation='QT-NEW')),
                                 previous=first)
        self.assertIsNone(self.sources[('Quotation', 'QT-OLD')])

    def test_stale_index_owned_by_another_request_is_left_alone(self):
        first = self.request(quotation='QT-OLD')
        self.sources[('Quotation', 'QT-OLD')] = 'REQ-00009'
        self.module.sync_sources(Request(dict(self.requests[0], quotation='QT-NEW')),
                                 previous=first)
        self.assertEqual(self.sources[('Quotation', 'QT-OLD')], 'REQ-00009')

    def test_releasing_a_deleted_draft_repoints_to_a_surviving_request(self):
        first = self.request(quotation='QT-1')
        survivor = self.request(name='REQ-00002', quotation='QT-1', creation='2026-12-02')
        self.module.sync_sources(first)
        self.module.release_sources(first)
        self.assertEqual(self.sources[('Quotation', 'QT-1')], survivor.name)

    def test_releasing_the_last_request_clears_the_index(self):
        first = self.request(quotation='QT-1')
        self.module.sync_sources(first)
        self.module.release_sources(first)
        self.assertIsNone(self.sources[('Quotation', 'QT-1')])

    def test_release_also_clears_the_generated_order_item_pointer(self):
        """销售订单行的 custom_reli_request 同样会挡住删除，必须一起交还。"""
        first = self.request(sales_order='SO-1')
        self.module.release_sources(first)
        self.assertEqual(self.db.released_items, ['REQ-00001'])

    def test_release_leaves_an_index_owned_by_another_request(self):
        first = self.request(quotation='QT-1')
        self.sources[('Quotation', 'QT-1')] = 'REQ-00009'
        self.module.release_sources(first)
        self.assertEqual(self.sources[('Quotation', 'QT-1')], 'REQ-00009')

    def test_after_migrate_backfills_first_request_and_repairs_dangling_values(self):
        self.request(name='REQ-00002', quotation='QT-1', creation='2026-12-02')
        self.request(name='REQ-00001', quotation='QT-1', creation='2026-12-01')
        self.sources[('Sales Order', 'SO-9')] = 'REQ-DELETED'
        self.module.after_migrate()
        self.assertEqual(self.sources[('Quotation', 'QT-1')], 'REQ-00001')
        self.assertIsNone(self.sources[('Sales Order', 'SO-9')])
        self.assertEqual(self.clears, [1])

    def test_daily_reconcile_repairs_without_clearing_the_site_cache(self):
        self.request(name='REQ-00001', quotation='QT-1')
        self.sources[('Quotation', 'QT-1')] = None  # 被 db.set_value 抹掉
        self.module.reconcile()
        self.assertEqual(self.sources[('Quotation', 'QT-1')], 'REQ-00001')
        self.assertEqual(self.clears, [])

    def test_daily_reconcile_skips_sources_that_are_already_indexed(self):
        """每天跑的东西不能对已经正确的行发空 UPDATE。"""
        self.request(name='REQ-00001', quotation='QT-1')
        self.sources[('Quotation', 'QT-1')] = 'REQ-00001'
        self.module.reconcile()
        self.assertEqual(self.db.updates, [])


class PreserveIndexTest(StubCase):
    """普通表单保存不得覆盖上游索引：只有 request_links 的裸 SQL 能改它。"""

    def test_stale_form_value_is_replaced_by_the_stored_index(self):
        self.sources[('Quotation', 'QT-1')] = 'REQ-00001'
        doc = Source('Quotation', 'QT-1')  # 打开表单时索引还是空的
        self.module.preserve_index(doc, 'validate')
        self.assertEqual(doc.get(self.module.SOURCE_FIELD), 'REQ-00001')

    def test_a_stale_form_cannot_steal_the_index(self):
        self.sources[('Sales Order', 'SO-1')] = 'REQ-00001'
        doc = Source('Sales Order', 'SO-1', 'REQ-00099')
        self.module.preserve_index(doc)
        self.assertEqual(doc.get(self.module.SOURCE_FIELD), 'REQ-00001')

    def test_a_matching_value_is_not_rewritten(self):
        self.sources[('Quotation', 'QT-1')] = 'REQ-00001'
        doc = Source('Quotation', 'QT-1', 'REQ-00001')
        self.module.preserve_index(doc)
        self.assertEqual(doc.sets, [])

    def test_a_new_source_document_cannot_carry_an_index(self):
        doc = Source('Quotation', 'QT-NEW', 'REQ-00001')
        self.module.preserve_index(doc)
        self.assertIsNone(doc.get(self.module.SOURCE_FIELD))

    def test_missing_index_column_leaves_the_doc_alone(self):
        self.db.columns = set()
        doc = Source('Quotation', 'QT-1', 'REQ-00001')
        self.module.preserve_index(doc)
        self.assertEqual(doc.sets, [])


if __name__ == '__main__':
    unittest.main()
