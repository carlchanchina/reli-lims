"""工作台/侧栏/列表可读性契约（reli-lims#75）。

覆盖四件事：
1. 商务中心卡片必须同时有 客户 / 地址 / 报价单 / 销售订单，且新增的「报价单」
   会被补进老站点（幂等、不覆盖管理员新增的行）。
2. 能力页快捷方式文案与页面标题一致（「能力查询」）。
3. 客户确认状态进 Test Request 列表列，不再出现「筛了状态却看不到状态」。
4. 隐藏的历史工作区不再与 RELI LIMS V2 争 sequence 1。
"""

import json
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_fake_frappe = None
_previous_frappe = None
navigation = None


def _install_fake_frappe():
    fake = types.ModuleType("frappe")
    fake.__version__ = "15.0.0"
    fake.whitelist = lambda *args, **kwargs: (lambda func: func)
    fake.db = types.SimpleNamespace()
    fake._state = {"workspaces": {}, "exists": set(), "set_values": []}

    def exists(doctype, name=None):
        return (doctype, name) in fake._state["exists"]

    fake.db.exists = exists

    def get_value(doctype, name, fields, as_dict=False):
        row = fake._state["workspaces"].get(name, {})
        return {field: row.get(field) for field in fields}

    fake.db.get_value = get_value

    def get_all(doctype, filters=None, fields=None, limit_page_length=0):
        return [dict({field: row.get(field) for field in (fields or row.keys())},
                     name=name, module="Reli LIMS")
                for name, row in fake._state["workspaces"].items()]

    fake.db.get_all = get_all
    fake.get_all = get_all

    def set_value(doctype, name, values, **kwargs):
        fake._state["set_values"].append((name, dict(values)))
        fake._state["workspaces"].setdefault(name, {}).update(values)

    fake.db.set_value = set_value
    fake.throw = lambda message: (_ for _ in ()).throw(RuntimeError(message))
    fake.as_json = json.dumps
    sys.modules["frappe"] = fake
    return fake


def setUpModule():
    global _fake_frappe, _previous_frappe, navigation
    _previous_frappe = sys.modules.get("frappe")
    _fake_frappe = _install_fake_frappe()
    from reli_lims import workbench_navigation as module
    navigation = module


def tearDownModule():
    if _previous_frappe is not None:
        sys.modules["frappe"] = _previous_frappe
    else:
        sys.modules.pop("frappe", None)


def _workspace(name):
    folder = name.lower().replace(" ", "_").replace("·", "")
    return json.loads((ROOT / "reli_lims/reli_lims/workspace" / folder / f"{folder}.json").read_text())


class CommercialCenterCardTests(unittest.TestCase):
    def test_commercial_card_links_cover_customer_address_quotation_and_order(self):
        workspace = _workspace("commercial_intake_center")
        links = [row for row in workspace["links"] if row.get("type") == "Link"]
        self.assertEqual([row["link_to"] for row in links],
                         ["Customer", "Address", "Quotation", "Sales Order"])
        self.assertEqual([row["label"] for row in links],
                         ["客户", "地址", "报价单", "销售订单"])

    def test_new_canonical_link_is_merged_into_existing_site_links(self):
        canonical = _workspace("commercial_intake_center")["links"]
        site_rows = [{"type": "Card Break", "label": "客户"},
                     {"type": "Link", "link_type": "DocType", "link_to": "Customer", "label": "客户"},
                     {"type": "Link", "link_type": "DocType", "link_to": "Address", "label": "地址"},
                     {"type": "Link", "link_type": "DocType", "link_to": "Sales Order", "label": "销售订单"}]

        merged = navigation.merge_canonical_links(site_rows, canonical)

        self.assertEqual([row.get("link_to") for row in merged if row.get("type") == "Link"],
                         ["Customer", "Address", "Quotation", "Sales Order"])
        self.assertEqual(merged, navigation.merge_canonical_links(merged, canonical),
                         "补齐必须幂等")

    def test_admin_added_rows_are_kept(self):
        canonical = _workspace("commercial_intake_center")["links"]
        site_rows = list(canonical) + [
            {"type": "Link", "link_type": "DocType", "link_to": "Lead", "label": "线索"}]

        merged = navigation.merge_canonical_links(site_rows, canonical)

        self.assertIn({"type": "Link", "link_type": "DocType", "link_to": "Lead", "label": "线索"}, merged)


class CapabilityShortcutTests(unittest.TestCase):
    def test_shortcut_label_matches_page_title(self):
        workspace = _workspace("laboratory_capability_center")
        labels = [row["label"] for row in workspace["shortcuts"]]
        self.assertIn("能力查询", labels)
        self.assertNotIn("能力审核台", labels)
        content = json.loads(workspace["content"])
        shortcut_names = {block.get("data", {}).get("shortcut_name")
                          for block in content if block.get("type") == "shortcut"}
        self.assertIn("能力查询", shortcut_names)

        page = json.loads((ROOT / "reli_lims/reli_lims/page/reli_capability_hub/reli_capability_hub.json").read_text())
        self.assertEqual(page["title"], "能力查询")


class ConfirmationStateColumnTests(unittest.TestCase):
    def test_confirmation_state_is_visible_in_the_request_list(self):
        from reli_lims.request_confirmation_setup import FIELDS

        field = next(row for row in FIELDS if row["fieldname"] == "customer_confirmation_state")
        self.assertEqual(field["label"], "客户确认状态")
        self.assertEqual(field["in_list_view"], 1)
        self.assertEqual(field["read_only"], 1)

    def test_schema_check_flags_a_field_missing_from_the_list(self):
        """已有站点若字段不在列表列，verify 必须报出来，而不是静默通过。"""
        from reli_lims import request_confirmation_setup as setup

        fake = _fake_frappe
        field = {"fieldtype": "Select", "options": "Draft", "read_only": 1,
                 "default": "Draft", "no_copy": 0, "reqd": 0, "in_list_view": 0}
        meta = types.SimpleNamespace(get_field=lambda name: dict(field))
        fake.get_meta = lambda doctype: meta

        errors = setup._check_fields("Test Request", setup.FIELDS, existing_only=False)

        self.assertTrue(any("customer_confirmation_state" in error and "in_list_view" in error
                            for error in errors), errors)


class HiddenLegacyWorkspaceTests(unittest.TestCase):
    def _seed(self):
        state = _fake_frappe._state
        state["workspaces"] = {
            name: {"label": label, "title": label, "sequence_id": sequence,
                   "is_hidden": 0, "public": 1}
            for name, label, sequence in navigation.CENTER_WORKSPACES
        }
        state["workspaces"]["Testing Center"] = {
            "label": "工作台首页", "title": "工作台首页", "sequence_id": 1,
            "is_hidden": 1, "public": 1}
        state["exists"] = {("Workspace", name) for name in state["workspaces"]}
        state["set_values"] = []

    def test_centers_use_numbered_chinese_labels_in_order(self):
        self.assertEqual([row[1] for row in navigation.CENTER_WORKSPACES],
                         ["RELI LIMS V2", "1 · 商务中心", "2 · 能力中心", "3 · 履约中心"])
        self.assertEqual([row[2] for row in navigation.CENTER_WORKSPACES], [1.0, 2.0, 3.0, 4.0])

    def test_hidden_duplicate_is_pushed_out_of_the_sidebar_order(self):
        self._seed()

        navigation.enforce_workspaces()

        hidden = dict(_fake_frappe._state["workspaces"]["Testing Center"])
        self.assertEqual(hidden["is_hidden"], 1)
        self.assertEqual(float(hidden["sequence_id"]), 99)

    def test_only_the_duplicate_entry_is_rewritten(self):
        self._seed()

        navigation.enforce_workspaces()

        rewritten = [name for name, _ in _fake_frappe._state["set_values"]]
        self.assertEqual(rewritten, ["Testing Center"],
                         "四个中心本来已经收敛，不该被重复写库")


if __name__ == "__main__":
    unittest.main()
