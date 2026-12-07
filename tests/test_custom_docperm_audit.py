"""离线契约测试：Custom DocPerm 覆盖体检（Issue #74）。

覆盖的不变量：
1. 体检只读：遍历所有存在 Custom DocPerm 的 DocType，输出丢失的原生角色；
2. 归属本应用（reli_lims）的 DocType 才自动回填，其它 app 只报告；
3. 回填幂等：重复执行不重复插入；
4. 体检/回填出错不抛出，直接返回 ok=False，不阻断 migrate；
5. DEV 基线 9 个 DocType（Drive 7 个 + Writer 2 个）与 Generated Document 的
   已知丢失清单可作为测试期望。
"""
import importlib
import sys
import types
import unittest


DRIVE_DOCTYPES = [
    "Drive Settings",
    "Drive Favourite",
    "Drive Notification",
    "Drive Permission",
    "Drive Entity Log",
    "Drive Entity Activity Log",
    "Writer Template",
    "Writer Version",
]


class _FakeDoc:
    def __init__(self, store, values):
        self._store = store
        self._values = dict(values)

    def insert(self, ignore_permissions=False):
        self._store.append(dict(self._values))
        return self


def _perm(role, permlevel=0, **flags):
    row = {
        "role": role,
        "permlevel": permlevel,
        "if_owner": 0,
        "select": 1,
        "read": 1,
        "write": 1,
        "create": 0,
        "delete": 0,
        "submit": 0,
        "cancel": 0,
        "amend": 0,
        "report": 0,
        "export": 0,
        "import": 0,
        "share": 0,
        "print": 0,
        "email": 0,
    }
    row.update(flags)
    return row


class CustomDocPermAuditTests(unittest.TestCase):
    def setUp(self):
        # doctype -> (owner app, 原生角色, 已有 Custom 角色)
        self.doctypes = {}
        self.custom = []
        self.standard = []
        self.cache_cleared = []
        self.logged = []
        self.raise_on_get_all = False

        f = types.ModuleType("frappe")
        f.get_all = self._get_all
        f.get_meta = lambda doctype: types.SimpleNamespace(
            module=self.doctypes.get(doctype, (None,))[0]
        )
        f.db = types.SimpleNamespace(get_value=self._get_value)
        f.get_doc = lambda values: _FakeDoc(self.custom, values)
        f.clear_cache = lambda doctype=None: self.cache_cleared.append(doctype)
        f.logger = lambda name=None: types.SimpleNamespace(
            info=lambda *a, **k: None,
            warning=lambda msg, *a, **k: self.logged.append(msg),
        )
        f.whitelist = lambda *a, **k: (lambda fn: fn)
        self.fake = f

        self._saved = sys.modules.get("frappe")
        sys.modules["frappe"] = f
        sys.modules.pop("reli_lims.custom_docperm_audit", None)
        sys.modules.pop("reli_lims.quotation_permissions", None)
        self.module = importlib.import_module("reli_lims.custom_docperm_audit")

    def tearDown(self):
        sys.modules.pop("reli_lims.custom_docperm_audit", None)
        sys.modules.pop("reli_lims.quotation_permissions", None)
        if self._saved is not None:
            sys.modules["frappe"] = self._saved
        else:
            sys.modules.pop("frappe", None)

    # ---- 夹具 -------------------------------------------------------------
    def add(self, doctype, app, native_roles, custom_roles=()):
        self.doctypes[doctype] = (app,)
        for role in native_roles:
            self.standard.append(dict(_perm(role), parent=doctype, parenttype="DocType"))
        for role in custom_roles:
            self.custom.append({"name": f"cdp-{doctype}-{role}", "parent": doctype,
                                "role": role, "permlevel": 0, **{k: v for k, v in
                                _perm(role).items() if k not in ("role", "permlevel", "if_owner")}})

    def _seed_dev_baseline(self):
        for doctype in DRIVE_DOCTYPES:
            self.add(doctype, "frappe", ["NTBLN Suite User", "Suite User", "System Manager"],
                     custom_roles=["NTBLN Suite User"])
        self.add("Generated Document", "wekona_documents",
                 ["CNAS Parse Bridge", "System Manager"], custom_roles=["CNAS Parse Bridge"])

    def _get_value(self, doctype, filters, field=None, *args, **kwargs):
        if doctype != "Module Def":
            return None
        name = filters.get("module_name") if isinstance(filters, dict) else filters
        # 本仓模块名就是 app 名；其它模块一律视为外部 app（只报告）
        return "reli_lims" if name == "reli_lims" else None

    def _get_all(self, doctype, filters=None, fields=None, limit_page_length=None, **kwargs):
        if self.raise_on_get_all:
            raise RuntimeError("boom")
        filters = filters or {}
        if doctype == "Custom DocPerm":
            rows = self.custom
            if "parent" in filters:
                rows = [row for row in rows if row.get("parent") == filters["parent"]]
        elif doctype == "DocPerm":
            rows = [row for row in self.standard
                    if row.get("parenttype") == filters.get("parenttype", "DocType")
                    and row.get("parent") == filters.get("parent")]
            if "parent" not in filters:
                rows = self.standard
        else:
            rows = []
        wanted = [name for name in (fields or []) if name != "*"]
        if not wanted:
            return [dict(row) for row in rows]
        return [{key: row.get(key) for key in wanted if key in row} for row in rows]

    # ---- 用例 -------------------------------------------------------------
    def test_dev_baseline_reports_nine_overridden_doctypes(self):
        self._seed_dev_baseline()
        report = self.module.audit_custom_docperms()

        self.assertEqual(len(report), 9)
        by_doctype = {entry["doctype"]: entry for entry in report}
        for doctype in DRIVE_DOCTYPES:
            entry = by_doctype[doctype]
            self.assertEqual(entry["missing_roles"],
                             [("Suite User", 0), ("System Manager", 0)])
            self.assertFalse(entry["fixable"])
        generated = by_doctype["Generated Document"]
        self.assertEqual(generated["missing_roles"], [("System Manager", 0)])
        self.assertFalse(generated["fixable"])
        # 只读：体检不写任何 Custom DocPerm
        self.assertEqual(len(self.custom), 9)

    def test_backfills_only_owned_doctype_and_is_idempotent(self):
        self.add("Test Request", "reli_lims", ["Lab Manager", "System Manager"],
                 custom_roles=["Lab Manager"])
        self.add("Writer Template", "frappe", ["Suite User", "System Manager"],
                 custom_roles=["System Manager"])

        first = self.module.run_audit(backfill=True)
        self.assertTrue(first["ok"])
        self.assertEqual([item["doctype"] for item in first["backfilled"]], ["Test Request"])
        self.assertEqual(len(first["backfilled"][0]["created"]), 1)
        rows = [row for row in self.custom if row.get("parent") == "Test Request"]
        self.assertEqual({row["role"] for row in rows}, {"Lab Manager", "System Manager"})
        # 外部 app 不回填
        writer = [row for row in self.custom if row.get("parent") == "Writer Template"]
        self.assertEqual({row["role"] for row in writer}, {"System Manager"})
        self.assertEqual([row for row in self.custom if row.get("parent") == "Test Request"
                          and row["role"] == "System Manager"][0]["read"], 1)
        self.assertIn("Test Request", self.cache_cleared)

        before = len(self.custom)
        second = self.module.run_audit(backfill=True)
        self.assertEqual(second["backfilled"], [])
        self.assertEqual(len(self.custom), before)

    def test_missing_but_not_fixable_doctype_is_only_reported(self):
        self.add("Generated Document", "wekona_documents",
                 ["CNAS Parse Bridge", "System Manager"], custom_roles=["CNAS Parse Bridge"])
        result = self.module.run_audit(backfill=True)

        self.assertTrue(result["ok"])
        self.assertEqual(result["missing_doctypes"], ["Generated Document"])
        self.assertEqual(result["backfilled"], [])
        self.assertEqual(len(self.custom), 1)

    def test_audit_failure_does_not_raise(self):
        self.raise_on_get_all = True
        result = self.module.run_audit(backfill=True)
        self.assertFalse(result["ok"])
        self.assertIn("boom", result["error"])

    def test_whitelisted_entry_returns_serialisable_report(self):
        self.add("Generated Document", "wekona_documents",
                 ["CNAS Parse Bridge", "System Manager"], custom_roles=["CNAS Parse Bridge"])
        result = self.module.run_custom_docperm_audit(backfill=0)
        self.assertTrue(result["ok"])
        entry = result["entries"][0]
        self.assertEqual(entry["doctype"], "Generated Document")
        self.assertEqual(entry["missing_roles"], [("System Manager", 0)])


if __name__ == "__main__":
    unittest.main()
