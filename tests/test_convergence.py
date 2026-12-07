from datetime import date
import importlib
import json
from pathlib import Path
import re
import sys
import types
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from reli_lims.request_scope import validate_scope, receipt_data


class TestConvergence(unittest.TestCase):
    def test_minimal_request_has_no_invoice_or_report_copies_requirement(self):
        validate_scope(dict(request_date='2026-10-22', delivery_date='2026-10-23',
            samples=[dict(sample_code='S1', product_name='设备', quantity=1)],
            items=[dict(item_code='T1', test_method='M1', standard='A')],
            sample_assignments=[dict(item_code='T1', sample_code='S1')]))

    def test_receipt_keeps_serial_number(self):
        values = receipt_data(dict(product_name='设备', quantity=1, serial_no='SN-1'),
            dict(quantity=1, received_date='2026-10-22', received_by='Administrator'))
        self.assertEqual(values.get('serial_no'), 'SN-1')

    def test_business_stage_follows_all_samples_and_all_programs(self):
        from reli_lims.progress import business_stage
        self.assertEqual(business_stage(0, 2, 0, [], []), '待确认')
        self.assertEqual(business_stage(1, 2, 1, [], []), '待收样')
        self.assertEqual(business_stage(1, 2, 2, [], []), '已收样')
        self.assertEqual(business_stage(1, 2, 2, ['Pending'], []), '待试验')
        self.assertEqual(business_stage(1, 2, 2, ['Reviewed', 'Running'], []), '试验中')
        self.assertEqual(business_stage(1, 2, 2, ['Reviewed'], []), '待报告')
        self.assertEqual(business_stage(1, 2, 2, ['Reviewed'], ['Review']), '报告审核')
        self.assertEqual(business_stage(1, 2, 2, ['Reviewed'], ['Issued']), '已完成')
        self.assertEqual(business_stage(1, 2, 2, ['Pending'], ['Issued']), '待试验')

    def test_overdue_excludes_completed_and_cancelled_requests(self):
        from reli_lims.progress import overdue
        self.assertTrue(overdue('待收样', '2026-10-21', date(2026,10,22)))
        self.assertFalse(overdue('已完成', '2026-10-21', date(2026,10,22)))
        self.assertFalse(overdue('待收样', '2026-10-21', date(2026,10,22), docstatus=2))


ROOT = Path(__file__).resolve().parents[1]
REQUEST_SCHEMA = (ROOT / 'reli_lims/reli_lims/doctype/test_request/test_request.json')
# Issue #83 验收标准：单页三块 = 委托信息 / 样品 / 检测项目，系统信息折叠在最后。
FIRST_SCREEN_SECTIONS = ('sec_request', 'sec_samples', 'sec_tests')
DELETED_FIELDS = ('photos', 'payer_same_as_customer', 'payer_customer', 'report_same_as_customer',
                  'report_company', 'report_address', 'report_language', 'report_copies',
                  'report_format', 'test_purpose', 'fixture_required', 'fixture_provider',
                  'test_flow_notes', 'method_choice_consent', 'customer_confirmation_notes',
                  'engineering_review_notes', 'applicant_address')
# 与委托事实无关的派生/同步字段：必须只读且不占首屏布局。
DERIVED_SYSTEM_FIELDS = ('project', 'confirmed_by', 'confirmed_on', 'business_stage',
                         'sample_summary', 'test_summary', 'overdue_status', 'order_difference')
SYSTEM_SECTION = 'sec_system'
LAYOUT_TYPES = {'Section Break', 'Column Break', 'Tab Break', 'HTML'}


class TestRequestFormLayout(unittest.TestCase):
    """委托单回归"一张纸"：三个业务分区、无 Tab、字段总数 < 40。"""

    def setUp(self):
        self.schema = json.loads(REQUEST_SCHEMA.read_text(encoding='utf-8'))
        self.fields = {f['fieldname']: f for f in self.schema['fields']}
        self.order = self.schema['field_order']

    def test_form_has_no_tabs(self):
        self.assertEqual([f['fieldname'] for f in self.schema['fields']
                          if f['fieldtype'] == 'Tab Break'], [])

    def test_business_sections_are_the_expected_three(self):
        sections = [f['fieldname'] for f in self.schema['fields']
                    if f['fieldtype'] == 'Section Break']
        self.assertEqual(sections, ['sec_request', 'sec_samples', 'sec_tests', SYSTEM_SECTION])

    def test_first_screen_keeps_three_business_sections(self):
        system_at = self.order.index(SYSTEM_SECTION)
        for name in FIRST_SCREEN_SECTIONS:
            with self.subTest(section=name):
                self.assertEqual(self.fields[name]['fieldtype'], 'Section Break')
                self.assertLess(self.order.index(name), system_at)

    def test_visible_field_count_on_first_screen_is_bounded(self):
        system_at = self.order.index(SYSTEM_SECTION)
        visible = [name for name in self.order[:system_at]
                   if self.fields[name]['fieldtype'] not in LAYOUT_TYPES
                   and not self.fields[name].get('hidden')]
        self.assertLessEqual(len(visible), 15, f'首屏字段数 {len(visible)} 超过 15')
        self.assertEqual(set(visible), {'title', 'request_date', 'delivery_date', 'customer',
                                        'contact_person', 'contact_phone', 'contact_email',
                                        'samples', 'items',
                                        'result_judgment', 'judgment_basis', 'subcontract_consent',
                                        'sample_return', 'sample_handling_notes', 'report_requirements'})

    def test_system_section_is_collapsed_and_after_business_sections(self):
        system = self.fields[SYSTEM_SECTION]
        self.assertEqual(system.get('collapsible'), 1)
        self.assertEqual(system.get('collapsed'), 1, '系统信息分区必须默认折叠')
        self.assertEqual(self.order[-1], 'order_difference')
        self.assertGreaterEqual(self.order.index(SYSTEM_SECTION), self.order.index('sample_assignments'))

    def test_derived_fields_are_read_only_and_outside_first_screen(self):
        system_at = self.order.index(SYSTEM_SECTION)
        for name in DERIVED_SYSTEM_FIELDS:
            with self.subTest(field=name):
                self.assertEqual(self.fields[name].get('read_only'), 1)
                self.assertGreater(self.order.index(name), system_at)

    def test_source_documents_are_read_only_provenance(self):
        for name in ('quotation', 'sales_order'):
            with self.subTest(field=name):
                self.assertEqual(self.fields[name].get('read_only'), 1)
                self.assertGreater(self.order.index(name), self.order.index(SYSTEM_SECTION))
        self.assertEqual(len(self.schema['links']), 5)

    def test_deleted_fields_are_gone_and_hidden_keep_reason(self):
        for name in DELETED_FIELDS:
            with self.subTest(field=name):
                self.assertNotIn(name, self.fields)
                self.assertNotIn(name, self.order)
        self.assertTrue(self.fields['company'].get('hidden'), 'company 保留但隐藏')
        self.assertTrue(self.fields['sample_assignments'].get('hidden'),
                        'sample_assignments 保留：检测项目行的「选择适用样品」与选择能力流程共用')

    def test_field_total_below_forty(self):
        self.assertLess(len(self.schema['fields']), 40)
        self.assertEqual(len(self.order), len(self.schema['fields']))
        self.assertEqual(set(self.order), set(self.fields))


class TestCenterHeadersStayNative(unittest.TestCase):
    def test_center_workspaces_have_no_back_shortcut_or_own_heading(self):
        for center in ('commercial_intake_center', 'laboratory_capability_center',
                       'testing_fulfillment_center'):
            definition = json.loads((ROOT / 'reli_lims/reli_lims/workspace' / center
                                     / f'{center}.json').read_text(encoding='utf-8'))
            with self.subTest(center=center):
                labels = [row.get('label') for row in definition['shortcuts']]
                self.assertNotIn('返回 RELI LIMS V2', labels)
                blocks = json.loads(definition['content'])
                self.assertFalse([b for b in blocks if b.get('type') == 'header' and 'h4' in str(b.get('data', {}).get('text', ''))])
                self.assertFalse([b for b in blocks if b.get('type') == 'shortcut'
                                  and b.get('data', {}).get('shortcut_name') == '返回 RELI LIMS V2'])

    def test_home_and_custom_block_have_no_duplicate_quick_links(self):
        home = (ROOT / 'reli_lims/templates/workbench/home.html').read_text(encoding='utf-8')
        block = json.loads((ROOT / 'reli_lims/fixtures/custom_html_block.json').read_text(encoding='utf-8'))[0]['html']
        for name, source in (('home.html', home), ('custom html block', block)):
            with self.subTest(source=name):
                self.assertNotIn('常用入口', source)
                self.assertIn('center-grid', source)


COMMERCIAL_WORKSPACE = (ROOT / 'reli_lims/reli_lims/workspace'
                        / 'commercial_intake_center/commercial_intake_center.json')


class TestCrmNavigation(unittest.TestCase):
    def test_routes_are_site_relative_and_encoded(self):
        from reli_lims.crm_navigation import doc_route, list_route
        self.assertEqual(list_route('CRM Deal'), '/crm/deals')
        self.assertEqual(list_route('Opportunity'), '/crm/deals')
        self.assertEqual(list_route('CRM Lead'), '/crm/leads')
        self.assertEqual(list_route('CRM Organization'), '/crm/organizations')
        self.assertEqual(doc_route('CRM Organization', '示例企业'),
                         '/crm/organizations/%E7%A4%BA%E4%BE%8B%E4%BC%81%E4%B8%9A')
        self.assertEqual(list_route('Contact'), '/crm/contacts')
        self.assertEqual(doc_route('CRM Deal', 'D-001'), '/crm/deals/D-001')
        self.assertEqual(doc_route('CRM Deal', '商机 / A'), '/crm/deals/%E5%95%86%E6%9C%BA%20%2F%20A')
        for route in (list_route('CRM Deal'), doc_route('CRM Deal', 'D-001')):
            self.assertTrue(route.startswith('/crm/'))
            self.assertNotIn('://', route)
        with self.assertRaises(ValueError):
            list_route('Customer')
        with self.assertRaises(ValueError):
            doc_route('CRM Deal', '')

    def test_workspace_fixture_uses_only_supported_link_fields(self):
        from reli_lims.crm_navigation import convert_workspace, desk_crm_targets
        definition = json.loads(COMMERCIAL_WORKSPACE.read_text(encoding='utf-8'))
        self.assertEqual(desk_crm_targets(definition), [])
        self.assertEqual(convert_workspace(definition), definition)
        # Workspace Link has no url field and its link_type cannot be URL.
        self.assertTrue(definition['links'])
        for row in definition['links']:
            with self.subTest(link=row.get('label')):
                self.assertIn(row.get('link_type'), (None, 'DocType', 'Page', 'Report'))
                self.assertNotIn('url', row)
        expected = {'打开 CRM': '/crm/deals'}
        rows = {row['label']: row for row in definition['shortcuts']
                if row.get('url', '').startswith('/crm/')}
        self.assertEqual({label: row['url'] for label, row in rows.items()}, expected)
        # 上面用 dict 汇总会吞掉同名重复项，CRM 入口必须单独按列表校验唯一性
        crm_labels = [row['label'] for row in definition['shortcuts']
                      if row.get('url', '').startswith('/crm/')]
        self.assertEqual(crm_labels, ['打开 CRM'], "商务接单中心只允许一条 CRM 入口")
        for row in rows.values():
            self.assertEqual(row['type'], 'URL')
            self.assertNotIn('link_to', row)
            self.assertNotIn('doc_view', row)
            self.assertNotIn('crm-customer-360', row['url'])
        shortcut_labels = {row['label'] for row in definition['shortcuts']}
        card_labels = {row['label'] for row in definition['links'] if row['type'] == 'Card Break'}
        self.assertEqual(shortcut_labels, {'客户', '报价单',
                                           '客户确认', '销售订单', '打开 CRM'})
        used = set()
        for block in json.loads(definition['content']):
            with self.subTest(block=block['id']):
                if block['type'] == 'shortcut':
                    self.assertIn(block['data']['shortcut_name'], shortcut_labels)
                    used.add(block['data']['shortcut_name'])
                if block['type'] == 'card':
                    self.assertIn(block['data']['card_name'], card_labels)
        # 每个快捷方式都要在 content 里有对应 block，不留孤儿行。
        self.assertEqual(used, shortcut_labels)

    def test_legacy_fifteen_row_workspace_collapses_to_six(self):
        from reli_lims.crm_navigation import merge_crm_shortcuts
        definition = json.loads(COMMERCIAL_WORKSPACE.read_text(encoding='utf-8'))
        canonical = {
            row['label']: row for row in definition['shortcuts']
            if row.get('url', '').startswith('/crm/')
        }
        # 真实历史脏数据：10 条基础 + 5 条重复的 /crm 入口（旧版 after_migrate 留下）
        legacy = [
            {'type': 'URL', 'label': '返回 RELI LIMS V2', 'url': '/desk/reli-lims/reli-lims-v2'},
            {'type': 'DocType', 'label': '客户与询价', 'link_to': 'Customer', 'doc_view': 'List'},
            {'type': 'URL', 'label': '询价跟进', 'url': '/crm/deals'},
            {'type': 'DocType', 'label': '报价单', 'link_to': 'Quotation', 'doc_view': 'List'},
            {'type': 'DocType', 'label': '客户确认', 'link_to': 'Test Request', 'doc_view': 'List'},
            {'type': 'DocType', 'label': '销售订单', 'link_to': 'Sales Order', 'doc_view': 'List'},
            {'type': 'URL', 'label': '客户组织', 'url': '/crm/organizations'},
            {'type': 'URL', 'label': '联系人', 'url': '/crm/contacts'},
            {'type': 'URL', 'label': '线索', 'url': '/crm/leads'},
            {'type': 'URL', 'label': '商机', 'url': '/crm/deals'},
            {'type': 'URL', 'label': '询价跟进', 'url': '/crm/deals'},
            {'type': 'URL', 'label': '客户组织', 'url': '/crm/organizations'},
            {'type': 'URL', 'label': '联系人', 'url': '/crm/contacts'},
            {'type': 'URL', 'label': '线索', 'url': '/crm/leads'},
            {'type': 'URL', 'label': '商机', 'url': '/crm/deals'},
        ]
        merged = merge_crm_shortcuts(legacy, canonical)
        self.assertEqual(len(merged), 6)
        self.assertEqual([row['label'] for row in merged if str(row.get('url', '')).startswith('/crm/')],
                         ['打开 CRM'])
        self.assertEqual({row['label'] for row in merged},
                         {'返回 RELI LIMS V2', '客户与询价', '报价单', '客户确认', '销售订单', '打开 CRM'})
        # 幂等：再跑一次结果不变，也不会把 15 行重新长出来
        self.assertEqual(merge_crm_shortcuts(merged, canonical), merged)

    def test_conversion_is_copying_and_idempotent(self):
        from reli_lims.crm_navigation import convert_workspace, desk_crm_targets
        source = {
            'links': [
                {'type': 'Card Break', 'label': 'CRM 客户关系'},
                {'type': 'Link', 'link_type': 'DocType', 'link_to': 'CRM Deal', 'label': '商机'},
                {'type': 'Card Break', 'label': '客户'},
                {'type': 'Link', 'link_type': 'DocType', 'link_to': 'Customer', 'label': '客户'},
            ],
            'shortcuts': [{'type': 'DocType', 'link_to': 'CRM Lead', 'label': '线索', 'color': 'Blue'}],
        }
        converted = convert_workspace(source)
        self.assertEqual(desk_crm_targets(source), ['links:商机:CRM Deal', 'shortcuts:线索:CRM Lead'])
        self.assertEqual(source['links'][1]['link_to'], 'CRM Deal')
        self.assertEqual([row['label'] for row in converted['links'] if row['type'] == 'Card Break'], ['客户'])
        self.assertEqual([row['link_to'] for row in converted['links'] if row['type'] == 'Link'], ['Customer'])
        self.assertEqual(converted['shortcuts'][0]['url'], '/crm/leads')
        self.assertEqual(converted['shortcuts'][0]['color'], 'Blue')
        self.assertEqual(convert_workspace(converted), converted)

    def test_merge_shortcuts_replaces_without_duplicating(self):
        from reli_lims.crm_navigation import merge_crm_shortcuts
        canonical = {
            '商机': {'type': 'URL', 'label': '商机', 'url': '/crm/deals'},
            '线索': {'type': 'URL', 'label': '线索', 'url': '/crm/leads'},
        }
        # already-converted rows plus a duplicate left by an earlier migrate
        current = [
            {'type': 'URL', 'label': '商机', 'url': '/crm/deals'},
            {'type': 'DocType', 'label': '报价单'},
            {'type': 'URL', 'label': '商机', 'url': '/crm/deals'},
        ]
        merged = merge_crm_shortcuts(current, canonical)
        self.assertEqual([row['label'] for row in merged], ['商机', '报价单', '线索'])
        self.assertEqual(merged[0]['url'], '/crm/deals')
        # repeated runs stay stable
        self.assertEqual(merge_crm_shortcuts(merged, canonical), merged)
        # a Desk DocType entry is replaced in place, not appended
        desk = [{'type': 'DocType', 'link_to': 'CRM Deal', 'label': '商机', 'color': 'Blue'}]
        replaced = merge_crm_shortcuts(desk, canonical)
        self.assertEqual([row['label'] for row in replaced], ['商机', '线索'])
        self.assertEqual(replaced[0]['url'], '/crm/deals')
        self.assertNotIn('link_to', replaced[0])

    def test_missing_canonical_shortcut_block_is_appended_once(self):
        from reli_lims.crm_navigation import add_missing_shortcut_blocks
        # 站点历史 content 里没有「打开 CRM」区块，prune 只会删不会补
        legacy = json.dumps([{'id': 'commercial-s0', 'type': 'shortcut',
                              'data': {'shortcut_name': '客户与询价', 'col': 4}}])
        labels = {'客户与询价', '报价单', '打开 CRM'}
        content = add_missing_shortcut_blocks(legacy, labels)
        names = [block['data']['shortcut_name'] for block in json.loads(content)
                 if block['type'] == 'shortcut']
        self.assertEqual(names, ['客户与询价', '打开 CRM', '报价单'])
        # 幂等：再跑一次不会重复追加
        self.assertEqual(add_missing_shortcut_blocks(content, labels), content)

    def test_bootinfo_exposes_routes_without_framework(self):
        from reli_lims.crm_navigation import BOOTINFO_FIELD, extend_bootinfo
        bootinfo = SimpleNamespace()
        extend_bootinfo(bootinfo)
        self.assertEqual(getattr(bootinfo, BOOTINFO_FIELD)['deals'], '/crm/deals')
        self.assertEqual(getattr(bootinfo, BOOTINFO_FIELD)['organizations'], '/crm/organizations')
        hooks = (ROOT / 'reli_lims/hooks.py').read_text(encoding='utf-8')
        self.assertIn('extend_bootinfo = "reli_lims.crm_navigation.extend_bootinfo"', hooks)

    def test_styles_are_scoped_to_reli_pages_and_use_theme_tokens(self):
        styles = [
            (ROOT / 'reli_lims/templates/workbench/home.css').read_text(encoding='utf-8'),
            json.loads((ROOT / 'reli_lims/fixtures/custom_html_block.json').read_text(encoding='utf-8'))[0]['style'],
        ]
        for css in styles:
            with self.subTest(length=len(css)):
                self.assertIsNone(re.search(r'#[0-9a-fA-F]{3,8}\b', css), 'hard-coded colour in workbench CSS')
                self.assertNotIn('linear-gradient', css)
                selectors = [match.strip() for match in re.findall(r'([^{}]+)\{', css)]
                self.assertTrue(selectors)
                for selector in selectors:
                    with self.subTest(selector=selector):
                        self.assertTrue(
                            selector.startswith('.reli-home') or selector.startswith('@media'),
                            selector,
                        )
                self.assertIn('var(--primary-color', css)
                self.assertIn('var(--card-bg)', css)

    def test_navigation_sources_have_no_hardcoded_domain(self):
        js = (ROOT / 'reli_lims/public/js/quotation_acceptance.js').read_text(encoding='utf-8')
        self.assertIn('在 CRM 中打开', js)
        self.assertIn('frappe.boot?.reli_crm_routes', js)
        self.assertIn('encodeURIComponent(frm.doc.party_name)', js)
        for source in (js, COMMERCIAL_WORKSPACE.read_text(encoding='utf-8')):
            self.assertNotIn('http://', source)
            self.assertNotIn('https://', source)

    def test_sources_have_no_bare_customer_360_route(self):
        """禁止工作台/前端脚本回流裸 /crm-customer-360 入口。

        只扫会承载 URL 的前端与工作台定义；说明性文字（注释、文档）不算入口。
        """
        offenders = []
        for path in sorted((ROOT / 'reli_lims').rglob('*')):
            if not path.is_file() or path.suffix not in ('.js', '.json', '.html'):
                continue
            if 'crm-customer-360' in path.read_text(encoding='utf-8', errors='ignore'):
                offenders.append(str(path.relative_to(ROOT)))
        self.assertEqual(offenders, [])


class TestCommercialPickerScope(unittest.TestCase):
    """商业选择器必须锁定公司（报价/订单还须锁定客户），不跨公司跨客户取值。

    实验室角色不持有 Customer / Quotation / Sales Order 的 DocPerm，选择器是
    唯一数据出口；一旦 filters 缺失就放行，等于把其它公司的客户与单据暴露出去。
    """

    def setUp(self):
        self.defaults = {'user': None, 'global': None}
        self.companies = ['Company A']
        self.customers = [['CUST-A', '客户甲']]
        self.orders = []
        self.quotations = []
        self.deals = {}
        # None = 不对 Company 设限；否则只有列出的公司通过 User Permission。
        self.allowed_companies = None

        frappe_stub = types.ModuleType('frappe')
        frappe_stub._ = lambda message: message
        frappe_stub.PermissionError = PermissionError
        frappe_stub.parse_json = json.loads

        def throw(message, exc=None):
            raise (exc or ValueError)(message)

        frappe_stub.throw = throw
        frappe_stub.whitelist = lambda *args, **kwargs: (lambda fn: fn)
        frappe_stub.session = SimpleNamespace(user='lab.engineer@example.com')
        frappe_stub.get_roles = lambda user=None: ['Lab Engineer']
        frappe_stub.defaults = SimpleNamespace(
            get_user_default=lambda key: self.defaults['user'] if key == 'Company' else None,
            get_global_default=lambda key: self.defaults['global'] if key == 'company' else None,
        )
        frappe_stub.get_list = Mock(side_effect=lambda *a, **k: list(self.companies))
        frappe_stub.get_all = Mock(side_effect=self._get_all)
        frappe_stub.db = SimpleNamespace(
            sql=Mock(side_effect=self._sql),
            has_column=Mock(side_effect=lambda doctype, column: True),
            exists=Mock(return_value=False),
            get_value=Mock(return_value=None),
        )
        origin_stub = types.ModuleType('reli_lims.quotation_origin')
        origin_stub.CRM_DEAL = 'CRM Deal'
        origin_stub.deal_names_for_customer = lambda customer: list(self.deals.get(customer, []))
        origin_stub.fulfillable_exists_sql = lambda alias: f'fulfillable({alias})'
        origin_stub.quotation_customer_map = lambda rows: {row.name: row.party_name for row in rows}

        self.frappe = frappe_stub
        self.patcher = patch.dict(sys.modules, {'frappe': frappe_stub,
                                               'reli_lims.quotation_origin': origin_stub})
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        package = sys.modules.get('reli_lims')
        self.original_module = getattr(package, 'commercial_access', None)
        sys.modules.pop('reli_lims.commercial_access', None)
        self.addCleanup(self._restore_module, package)
        self.api = importlib.import_module('reli_lims.commercial_access')
        # 只替换“读 User Permission 的结果”，门禁逻辑本身保持真实实现。
        self.api._allowed_companies = Mock(side_effect=self._allowed_companies)

    def _restore_module(self, package):
        """把包属性与 sys.modules 一起还原，避免假 frappe 模块泄漏给后续测试。"""
        sys.modules.pop('reli_lims.commercial_access', None)
        if package is None:
            return
        if self.original_module is not None:
            setattr(package, 'commercial_access', self.original_module)
        elif hasattr(package, 'commercial_access'):
            delattr(package, 'commercial_access')

    def _allowed_companies(self, doctype=None, user=None):
        """镜像 Frappe 原生语义：返回 None 表示未设置 Company 级 User Permission。"""
        return self.allowed_companies

    def _sql(self, query, params=None, **kwargs):
        if 'tabCustomer' in query:
            return [SimpleNamespace(name=name, customer_name=label)
                    for name, label in self.customers]
        return list(self.quotations)

    def _get_all(self, doctype, **kwargs):
        if doctype == 'Sales Order':
            return [SimpleNamespace(**row) for row in self.orders]
        return []

    def pick_customer(self, filters):
        return self.api.customer_query('Customer', '华', 'name', 0, 20, filters)

    def pick_quotation(self, filters, txt=None):
        return self.api.quotation_query('Quotation', txt, 'name', 0, 20, filters)

    def pick_order(self, filters):
        return self.api.sales_order_query('Sales Order', 'SO', 'name', 0, 20, filters)

    # ------------------------------------------------------------ 公司与写入门禁

    def test_explicit_company_requires_user_permission(self):
        """表单显式传入的公司必须在 Company 级 User Permission 内。"""
        self.allowed_companies = ['Company A']
        with self.assertRaises(PermissionError):
            self.pick_customer({'company': 'Company B'})
        self.frappe.db.sql.assert_not_called()
        # applicable_for 必须按被检查单据判断，不能按 "Company"
        self.api._allowed_companies.assert_called_with('Test Request')

    def test_default_company_branch_does_not_gate_on_user_permission(self):
        """默认/唯一公司分支保持原行为，不额外门禁。

        注意：这里只模拟 ``resolve_company`` 的解析顺序。真实 Frappe 的
        ``get_user_default`` / ``get_global_default`` 本身已过 User Permission
        过滤，桩返回无序公司值不代表线上语义。
        """
        self.allowed_companies = ['Company A']
        self.defaults['user'] = 'Company B'
        rows = self.pick_customer({'company': None})
        self.assertEqual(rows, [['CUST-A', '客户甲']])
        self.assertEqual(self.frappe.db.sql.call_args.args[1]['company'], 'Company B')

    def test_administrator_bypasses_company_gate(self):
        self.frappe.session.user = 'Administrator'
        self.allowed_companies = ['Company A']
        self.pick_customer({'company': 'Company B'})

    def test_company_gate_uses_frappe_user_permission_api(self):
        """门禁必须走 get_user_permissions + get_allowed_docs_for_doctype。

        Frappe 16 的 ``has_user_permission(doc, user)`` 接收单据对象，按
        ``(doctype, docname)`` 传会永远返回 True，等于没有门禁（交叉审查已拦下）。
        """
        source = (ROOT / 'reli_lims/commercial_access.py').read_text(encoding='utf-8')
        self.assertIn('get_allowed_docs_for_doctype', source)
        self.assertNotIn('frappe.permissions.has_user_permission(', source)

    def test_order_picker_rejects_unauthorized_company(self):
        self.allowed_companies = ['Company A']
        with self.assertRaises(PermissionError):
            self.pick_order({'customer': 'CUST-A', 'company': 'Company B'})
        self.frappe.get_all.assert_not_called()

    # ------------------------------------------------------------ 客户选择器

    def test_customer_picker_projects_only_name_and_customer_name(self):
        rows = self.pick_customer({'company': 'Company A'})
        query, params = self.frappe.db.sql.call_args.args[:2]
        self.assertIn('select c.name, c.customer_name', query)
        self.assertIn('c.name like %(txt)s', query)
        self.assertEqual(rows, [['CUST-A', '客户甲']])

    def test_customer_picker_bounds_by_company_restriction(self):
        """按 ERPNext 16 的 restrict_to_companies + allowed_companies 收敛。"""
        self.pick_customer({'company': 'Company A'})
        query, params = self.frappe.db.sql.call_args.args[:2]
        self.assertIn('ifnull(c.restrict_to_companies, 0) = 0', query)
        self.assertIn("cr.parenttype = 'Customer'", query)
        self.assertIn("cr.parentfield = 'allowed_companies'", query)
        self.assertIn('cr.company = %(company)s', query)
        self.assertNotIn('c.company', query, 'Customer 没有 company 列')
        self.assertEqual(params['company'], 'Company A')

    def test_customer_picker_without_company_omits_company_param(self):
        self.companies = ['Company A', 'Company B']
        self.pick_customer({'company': None})
        query, params = self.frappe.db.sql.call_args.args[:2]
        self.assertIn('ifnull(c.restrict_to_companies, 0) = 0', query)
        self.assertNotIn('cr.company = %(company)s', query)
        self.assertNotIn('company', params)

    def test_customer_picker_on_legacy_schema_skips_company_restriction(self):
        """没有 restrict_to_companies 列的旧版本不做公司收敛，但也不能报错。"""
        self.frappe.db.has_column = Mock(return_value=False)
        rows = self.pick_customer({'company': 'Company A'})
        query, _params = self.frappe.db.sql.call_args.args[:2]
        self.assertNotIn('restrict_to_companies', query)
        self.assertEqual(rows, [['CUST-A', '客户甲']])

    # ------------------------------------------------------------ 报价 / 销售订单

    def test_quotation_picker_needs_explicit_customer_and_company(self):
        self.assertEqual(self.pick_quotation({'company': 'Company A'}), [])
        self.frappe.db.sql.assert_not_called()
        self.companies = ['Company A', 'Company B']
        self.assertEqual(self.pick_quotation({'customer': 'CUST-A'}), [])
        self.frappe.db.sql.assert_not_called()

    def test_quotation_picker_falls_back_to_default_company(self):
        self.defaults['user'] = 'Company A'
        self.pick_quotation({'customer': 'CUST-A'})
        self.assertEqual(self.frappe.db.sql.call_args.args[1]['company'], 'Company A')
        self.frappe.db.sql.reset_mock()
        self.defaults['user'] = None
        self.defaults['global'] = 'Only Co'
        self.companies = ['Only Co']
        self.pick_quotation({'customer': 'CUST-A', 'company': None})
        self.assertEqual(self.frappe.db.sql.call_args.args[1]['company'], 'Only Co')

    def test_quotation_picker_survives_missing_company_read_permission(self):
        self.frappe.get_list = Mock(side_effect=self.frappe.PermissionError('nope'))
        self.assertEqual(self.pick_quotation({'customer': 'CUST-A'}), [])
        self.frappe.db.sql.assert_not_called()

    def test_quotation_sql_is_bounded_to_customer_company_and_submitted(self):
        self.quotations = [SimpleNamespace(name='Q-1', transaction_date='2026-12-01',
                                          quotation_to='Customer', party_name='CUST-A')]
        rows = self.pick_quotation({'customer': 'CUST-A', 'company': 'Company A'})
        query, params = self.frappe.db.sql.call_args.args[:2]
        self.assertIn('q.docstatus = 1', query)
        self.assertIn('q.company = %(company)s', query)
        self.assertIn('q.party_name = %(customer)s', query)
        self.assertEqual(params['company'], 'Company A')
        self.assertEqual(params['customer'], 'CUST-A')
        self.assertEqual(rows, [['Q-1', 'Q-1｜2026-12-01｜CUST-A']])

    def test_quotation_sql_only_accepts_deals_of_the_same_customer(self):
        self.deals = {'CUST-A': ['DEAL-1']}
        self.pick_quotation({'customer': 'CUST-A', 'company': 'Company A'})
        query, params = self.frappe.db.sql.call_args.args[:2]
        self.assertIn("q.quotation_to = 'CRM Deal'", query)
        self.assertIn('q.party_name in %(deals)s', query)
        self.assertNotIn('DEAL-2', query)
        self.assertEqual(params['deals'], ('DEAL-1',))

    def test_order_picker_is_bounded_to_customer_company_and_submitted(self):
        self.orders = [{'name': 'SO-1', 'transaction_date': '2026-12-02', 'customer': 'CUST-A'}]
        rows = self.pick_order({'customer': 'CUST-A', 'company': 'Company A'})
        kwargs = self.frappe.get_all.call_args.kwargs
        self.assertEqual(kwargs['filters'],
                         {'docstatus': 1, 'customer': 'CUST-A', 'company': 'Company A'})
        self.assertEqual(kwargs['fields'], ['name', 'transaction_date', 'customer'])
        self.assertEqual(rows, [['SO-1', 'SO-1｜2026-12-02｜CUST-A']])
        self.frappe.get_all.reset_mock()
        self.assertEqual(self.pick_order({'company': 'Company A'}), [])
        self.frappe.get_all.assert_not_called()

    def test_pickers_refuse_non_lab_users(self):
        self.frappe.get_roles = lambda user=None: ['Sales User']
        for call in (lambda: self.pick_customer({'company': 'Company A'}),
                     lambda: self.pick_quotation({'customer': 'CUST-A', 'company': 'Company A'}),
                     lambda: self.pick_order({'customer': 'CUST-A', 'company': 'Company A'})):
            with self.assertRaises(PermissionError):
                call()
        self.frappe.get_all.assert_not_called()
        self.frappe.db.sql.assert_not_called()
