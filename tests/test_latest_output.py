"""latest_output 的离线契约测试（最小假 frappe）。

覆盖 Issue #72 的四条分支：只有 DS Generation、只有 Generated Document、
两者都无、没有读权限；再补源单据无权限、单据不存在、DocType 未安装、
查询自身报错这几条「不许变成 500」的路径。
"""

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_previous_frappe = None
latest_output = None


def _match(row, filters):
    for key, expected in filters.items():
        actual = row.get(key)
        if isinstance(expected, list) and len(expected) == 2 and expected[0] == "in":
            if actual not in expected[1]:
                return False
        elif actual != expected:
            return False
    return True


def _install_fake_frappe():
    fake = types.ModuleType("frappe")
    fake.__version__ = "15.0.0"
    fake.whitelist = lambda *args, **kwargs: (lambda func: func)
    fake.PermissionError = type("PermissionError", (Exception,), {})
    fake.DoesNotExistError = type("DoesNotExistError", (Exception,), {})
    fake.flags = {}

    state = {"tables": {}, "doctypes": set(), "records": set(),
             "allowed": set(), "boom": set()}

    class _DB:
        @staticmethod
        def exists(doctype, name=None):
            if doctype == "DocType":
                return name in state["doctypes"]
            return (doctype, name) in state["records"]

    fake.db = _DB

    def has_permission(doctype, ptype="read", doc=None):
        # (doctype) 或 (doctype, doc) 两种粒度都允许表里单独禁掉
        return (doctype, "read") in state["allowed"] and \
            (doc is None or (doctype, doc, "read") in state["allowed"])

    fake.has_permission = has_permission

    def get_all(doctype, filters=None, fields=None, order_by=None, limit=None):
        if doctype in state["boom"]:
            raise RuntimeError(f"{doctype} unavailable")
        rows = [dict(row, doctype=doctype) for row in state["tables"].get(doctype, [])
                if _match(row, filters or {})]
        rows.sort(key=lambda row: str(row.get("creation") or ""), reverse=True)
        if limit:
            rows = rows[:limit]
        return rows

    fake.get_all = get_all
    sys.modules["frappe"] = fake
    return fake, state


def setUpModule():
    global latest_output, _previous_frappe, _state
    _previous_frappe = sys.modules.get("frappe")
    _fake, _state = _install_fake_frappe()
    import reli_lims.latest_output as module
    latest_output = module


def tearDownModule():
    if _previous_frappe is not None:
        sys.modules["frappe"] = _previous_frappe
    else:
        sys.modules.pop("frappe", None)


def _permit(doctype, *docs):
    _state["allowed"].add((doctype, "read"))
    for doc in docs:
        _state["allowed"].add((doctype, doc, "read"))


def _reset():
    _state["tables"].clear()
    _state["doctypes"].clear()
    _state["records"].clear()
    _state["allowed"].clear()
    _state["boom"].clear()


class LatestOutputTests(unittest.TestCase):
    def setUp(self):
        _reset()

    def _source(self, doctype="Quotation", name="SAL-QTN-2026-00058"):
        _state["doctypes"].update({"DS Generation", "Generated Document"})
        _state["records"].add((doctype, name))
        _permit(doctype, name)
        return doctype, name

    def test_ds_generation_is_returned_when_it_is_the_only_store(self):
        doctype, name = self._source()
        _permit("DS Generation")
        _state["tables"]["DS Generation"] = [{
            "name": "DSG-0001", "title": "检测报价单", "output_file": "DRV-0001",
            "output_type": "PDF", "creation": "2026-12-05 10:00:00",
            "source_doctype": doctype, "source_name": name, "state": "ready"}]

        result = latest_output.latest(doctype, name)

        self.assertEqual(result["source"], "DS Generation")
        self.assertEqual(result["generation"], "DSG-0001")
        self.assertEqual(result["drive_route"], "/drive/f/DRV-0001")
        self.assertEqual(result["when"], "2026-12-05 10:00:00")

    def test_generated_document_is_the_fallback_store(self):
        doctype, name = self._source()
        _permit("Generated Document")
        _state["tables"]["Generated Document"] = [{
            "name": "GEN-0001", "title": "解析产出", "output_file": "/files/a.pdf",
            "output_type": "PDF", "creation": "2026-12-04 09:00:00",
            "source_doctype": doctype, "source_name": name, "status": "Generated"}]

        result = latest_output.latest(doctype, name)

        self.assertEqual(result["source"], "Generated Document")
        self.assertEqual(result["file_url"], "/files/a.pdf")

    def test_newest_of_two_stores_wins(self):
        doctype, name = self._source()
        _permit("DS Generation")
        _permit("Generated Document")
        _state["tables"]["DS Generation"] = [{
            "name": "DSG-OLD", "title": "旧", "output_file": "", "output_type": "PDF",
            "creation": "2026-12-01 08:00:00", "source_doctype": doctype,
            "source_name": name, "state": "ready"}]
        _state["tables"]["Generated Document"] = [{
            "name": "GEN-NEW", "title": "新", "output_file": "/files/b.pdf",
            "output_type": "PDF", "creation": "2026-12-06 08:00:00",
            "source_doctype": doctype, "source_name": name, "status": "Generated"}]

        self.assertEqual(latest_output.latest(doctype, name)["generation"], "GEN-NEW")

    def test_unfinished_rows_are_ignored(self):
        doctype, name = self._source()
        _permit("DS Generation")
        _permit("Generated Document")
        _state["tables"]["DS Generation"] = [{
            "name": "DSG-DRAFT", "title": "草稿", "output_file": "", "output_type": "PDF",
            "creation": "2026-12-06 08:00:00", "source_doctype": doctype,
            "source_name": name, "state": "draft"}]
        _state["tables"]["Generated Document"] = [{
            "name": "GEN-FAILED", "title": "失败", "output_file": "",
            "output_type": "PDF", "creation": "2026-12-06 09:00:00",
            "source_doctype": doctype, "source_name": name, "status": "Failed"}]

        self.assertEqual(latest_output.latest(doctype, name), {})

    def test_nothing_generated_returns_empty(self):
        doctype, name = self._source()
        _permit("DS Generation")
        _permit("Generated Document")

        self.assertEqual(latest_output.latest(doctype, name), {})

    def test_missing_read_permission_returns_empty_instead_of_raising(self):
        doctype, name = self._source()
        _permit("DS Generation")
        _state["tables"]["DS Generation"] = [{
            "name": "DSG-0001", "title": "检测报价单", "output_file": "",
            "output_type": "PDF", "creation": "2026-12-05 10:00:00",
            "source_doctype": doctype, "source_name": name, "state": "ready"}]

        # 没有 Generated Document 读权限：不抛 PermissionError，也不泄漏它的内容
        result = latest_output.latest(doctype, name)

        self.assertEqual(result["source"], "DS Generation")
        self.assertEqual(result["generation"], "DSG-0001")

    def test_no_generated_document_permission_alone_still_returns_ds_row(self):
        doctype, name = self._source()
        _permit("DS Generation")
        _permit("Generated Document")
        _state["allowed"].discard(("Generated Document", "read"))
        _state["tables"]["DS Generation"] = [{
            "name": "DSG-0001", "title": "检测报价单", "output_file": "DRV-1",
            "output_type": "PDF", "creation": "2026-12-05 10:00:00",
            "source_doctype": doctype, "source_name": name, "state": "ready"}]
        _state["tables"]["Generated Document"] = [{
            "name": "GEN-0001", "title": "解析产出", "output_file": "/files/a.pdf",
            "output_type": "PDF", "creation": "2026-12-06 09:00:00",
            "source_doctype": doctype, "source_name": name, "status": "Generated"}]

        self.assertEqual(latest_output.latest(doctype, name)["source"], "DS Generation")

    def test_source_document_without_permission_returns_empty(self):
        doctype, name = self._source()
        _state["allowed"].discard((doctype, name, "read"))
        _permit("DS Generation")

        self.assertEqual(latest_output.latest(doctype, name), {})

    def test_unknown_doctype_or_blank_name_returns_empty(self):
        self.assertEqual(latest_output.latest("Sales Order", "SO-0001"), {})
        self.assertEqual(latest_output.latest("Quotation", ""), {})
        self.assertEqual(latest_output.latest(None, None), {})

    def test_missing_document_returns_empty(self):
        _state["doctypes"].update({"DS Generation", "Generated Document"})
        _permit("Quotation")
        _permit("DS Generation")

        self.assertEqual(latest_output.latest("Quotation", "SAL-QTN-00058"), {})

    def test_uninstalled_stores_do_not_raise(self):
        doctype, name = self._source()
        _state["doctypes"].clear()

        self.assertEqual(latest_output.latest(doctype, name), {})

    def test_query_failure_falls_back_instead_of_raising(self):
        doctype, name = self._source()
        _permit("DS Generation")
        _permit("Generated Document")
        _state["boom"].add("DS Generation")
        _state["tables"]["Generated Document"] = [{
            "name": "GEN-0001", "title": "解析产出", "output_file": "/files/a.pdf",
            "output_type": "PDF", "creation": "2026-12-06 09:00:00",
            "source_doctype": doctype, "source_name": name, "status": "Generated"}]

        self.assertEqual(latest_output.latest(doctype, name)["generation"], "GEN-0001")

    def test_test_report_and_test_request_are_supported_sources(self):
        for doctype in ("Test Request", "Test Report"):
            _reset()
            self._source(doctype, "TXN-0001")
            _permit("DS Generation")
            _state["tables"]["DS Generation"] = [{
                "name": "DSG-9", "title": "报告", "output_file": "", "output_type": "PDF",
                "creation": "2026-12-05 10:00:00", "source_doctype": doctype,
                "source_name": "TXN-0001", "state": "ready"}]
            self.assertEqual(latest_output.latest(doctype, "TXN-0001")["generation"], "DSG-9")
