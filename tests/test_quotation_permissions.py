"""离线契约测试：Lab Manager 的 Quotation 权限补充（Issue #64）。

核心不变量：
1. 第一次写 Custom DocPerm 之前必须先镜像原生 DocPerm，否则 Frappe 的整体覆盖
   语义会让 Sales User / Sales Manager / Maintenance 一起失去报价权限；
2. 幂等——重复执行不新增行；
3. 已有自定义权限时不重复镜像，只补 Lab Manager；
4. Lab Manager 拿到 read/write/submit/print/export/share，但拿不到
   delete / cancel / amend。
"""
import importlib
import sys
import types
import unittest


class _FakeDoc:
    def __init__(self, store, values):
        self._store = store
        self._values = dict(values)
        self.name = None

    def insert(self, ignore_permissions=False):
        self.name = f"cdp-{len(self._store) + 1}"
        self._store.append(dict(self._values, name=self.name))
        return self


class QuotationPermissionTests(unittest.TestCase):
    def setUp(self):
        self.custom = []
        self.standard = [
            {
                "role": "Sales User", "permlevel": 0, "if_owner": 0,
                "select": 1, "read": 1, "write": 1, "create": 1, "delete": 0,
                "submit": 1, "cancel": 0, "amend": 0, "report": 1, "export": 1,
                "import": 0, "share": 1, "print": 1, "email": 1,
            },
            {
                "role": "Sales Manager", "permlevel": 0, "if_owner": 0,
                "select": 1, "read": 1, "write": 1, "create": 1, "delete": 1,
                "submit": 1, "cancel": 1, "amend": 1, "report": 1, "export": 1,
                "import": 0, "share": 1, "print": 1, "email": 1,
            },
        ]
        self.cache_cleared = []

        f = types.ModuleType("frappe")
        f.db = types.SimpleNamespace(
            exists=lambda doctype, name=None: doctype in ("DocType", "Role"),
        )
        f.get_all = self._get_all
        f.get_doc = lambda values: _FakeDoc(self.custom, values)
        f.clear_cache = lambda doctype=None: self.cache_cleared.append(doctype)
        f.logger = lambda name=None: types.SimpleNamespace(
            info=lambda *a, **k: None, warning=lambda *a, **k: None
        )
        f.has_permission = lambda doctype, ptype=None, user=None: True
        self.fake = f

        self._saved = sys.modules.get("frappe")
        sys.modules["frappe"] = f
        sys.modules.pop("reli_lims.quotation_permissions", None)
        self.module = importlib.import_module("reli_lims.quotation_permissions")

    def tearDown(self):
        sys.modules.pop("reli_lims.quotation_permissions", None)
        if self._saved is not None:
            sys.modules["frappe"] = self._saved
        else:
            sys.modules.pop("frappe", None)

    def _get_all(self, doctype, filters=None, fields=None, **kwargs):
        if doctype == "Custom DocPerm":
            rows = list(self.custom)
        elif doctype == "DocPerm":
            rows = [row for row in self.standard if (filters or {}).get("parenttype") == "DocType"]
        else:
            rows = []
        wanted = [name for name in (fields or []) if name != "*"]
        if not wanted:
            return rows
        return [{key: row.get(key) for key in wanted if key in row} for row in rows]

    def _role_rows(self, role):
        return [row for row in self.custom if row.get("role") == role]

    def test_first_run_mirrors_native_perms_before_granting(self):
        result = self.module.ensure_quotation_permissions()

        self.assertEqual(result["status"], "created")
        self.assertEqual(result["mirrored"], 2)
        # 原生角色被保留（整体覆盖语义下的关键保护）
        sales = self._role_rows("Sales User")
        self.assertEqual(len(sales), 1)
        self.assertEqual(sales[0]["read"], 1)
        self.assertEqual(sales[0]["write"], 1)
        self.assertEqual(len(self._role_rows("Sales Manager")), 1)
        # Lab Manager 只多一条，且没有 delete/cancel/amend
        lab = self._role_rows("Lab Manager")
        self.assertEqual(len(lab), 1)
        self.assertEqual(lab[0]["parent"], "Quotation")
        self.assertEqual(lab[0]["permlevel"], 0)
        for flag in ("read", "write", "create", "submit", "report", "export", "print", "email", "share"):
            self.assertEqual(lab[0][flag], 1, flag)
        for flag in ("delete", "cancel", "amend", "import"):
            self.assertEqual(lab[0][flag], 0, flag)
        self.assertIn("Quotation", self.cache_cleared)

    def test_second_run_is_noop(self):
        self.module.ensure_quotation_permissions()
        before = len(self.custom)
        result = self.module.ensure_quotation_permissions()

        self.assertEqual(result["status"], "unchanged")
        self.assertEqual(result["created"], 0)
        self.assertEqual(len(self.custom), before)
        self.assertEqual(len(self._role_rows("Lab Manager")), 1)

    def test_existing_custom_perms_skip_backfill_for_that_role(self):
        # 运维/手工已写入 Sales Manager 的自定义行：该角色不被原生值覆盖
        self.custom.append({"name": "cdp-x", "parent": "Quotation", "role": "Sales Manager", "permlevel": 0})
        result = self.module.ensure_quotation_permissions()

        self.assertEqual(result["status"], "created")
        self.assertEqual(result["mirrored"], 1)  # 只补 Sales User
        self.assertEqual(len(self._role_rows("Sales Manager")), 1)
        self.assertEqual(len(self._role_rows("Sales User")), 1)
        self.assertEqual(len(self._role_rows("Lab Manager")), 1)

    def test_dev_regression_only_lab_manager_row_backfills_native_roles(self):
        # DEV 现场：Custom DocPerm 只有一条 Lab Manager，Sales/Maintenance 已失权
        self.custom.append({
            "name": "cdp-dev", "parent": "Quotation", "role": "Lab Manager", "permlevel": 0,
            "read": 1, "write": 1,
        })
        result = self.module.ensure_quotation_permissions()

        self.assertEqual(result["status"], "backfilled")
        self.assertEqual(result["mirrored"], 2)
        self.assertEqual(result["created"], 0)
        self.assertEqual(len(self._role_rows("Lab Manager")), 1)
        self.assertEqual(len(self._role_rows("Sales User")), 1)
        self.assertEqual(len(self._role_rows("Sales Manager")), 1)
        self.assertIn("Quotation", self.cache_cleared)

    def test_skips_when_quotation_or_role_missing(self):
        self.fake.db.exists = lambda doctype, name=None: doctype == "DocType" and name != "Role"
        result = self.module.ensure_quotation_permissions()
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(self.custom, [])


if __name__ == "__main__":
    unittest.main()
