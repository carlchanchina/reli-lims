from datetime import date
import json
from pathlib import Path
import re
from types import SimpleNamespace
import unittest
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
COMMERCIAL_WORKSPACE = (ROOT / 'reli_lims/reli_lims/workspace'
                        / 'commercial_intake_center/commercial_intake_center.json')


class TestCrmNavigation(unittest.TestCase):
    def test_routes_are_site_relative_and_encoded(self):
        from reli_lims.crm_navigation import doc_route, list_route
        self.assertEqual(list_route('CRM Deal'), '/crm/deals')
        self.assertEqual(list_route('Opportunity'), '/crm/deals')
        self.assertEqual(list_route('CRM Lead'), '/crm/leads')
        self.assertEqual(list_route('CRM Organization'), '/crm/organizations')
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
        for row in rows.values():
            self.assertEqual(row['type'], 'URL')
            self.assertNotIn('link_to', row)
            self.assertNotIn('doc_view', row)
        shortcut_labels = {row['label'] for row in definition['shortcuts']}
        card_labels = {row['label'] for row in definition['links'] if row['type'] == 'Card Break'}
        self.assertEqual(shortcut_labels, {'返回 RELI LIMS V2', '客户与询价', '报价单',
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
