"""Unit tests for CapabilitySource historical preview guard (config-gated, no site hardcoding)."""

import importlib
import json
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class _Throw(Exception):
    pass


def _load_capability_source():
    frappe = types.ModuleType("frappe")
    frappe._ = lambda msg: msg
    frappe.conf = {}
    frappe.flags = types.SimpleNamespace(in_cnas_dev_import=False)
    frappe.local = types.SimpleNamespace(site="production-site")

    def throw(msg, exc=None):
        raise (exc or _Throw)(msg)

    frappe.throw = throw

    model_pkg = types.ModuleType("frappe.model")
    doc_mod = types.ModuleType("frappe.model.document")

    class FakeDocument:
        def __init__(self, **values):
            self.__dict__.update(values)

        def get(self, key, default=None):
            return self.__dict__.get(key, default)

        def get_doc_before_save(self):
            return None

    doc_mod.Document = FakeDocument

    saved = {}
    injected = {
        "frappe": frappe,
        "frappe.model": model_pkg,
        "frappe.model.document": doc_mod,
    }
    for name, mod in injected.items():
        saved[name] = sys.modules.get(name)
        sys.modules[name] = mod

    sys.modules.pop("reli_lims.reli_lims.doctype.capability_source.capability_source", None)
    mod = importlib.import_module("reli_lims.reli_lims.doctype.capability_source.capability_source")
    return mod, frappe, saved


class CapabilitySourceGuardTest(unittest.TestCase):
    def setUp(self):
        self.mod, self.frappe, self.saved = _load_capability_source()
        self.valid_json = json.dumps({"items": [{"test_method": "盐雾", "standard_code": "GB/T 2423.17"}]})

    def tearDown(self):
        sys.modules.pop("reli_lims.reli_lims.doctype.capability_source.capability_source", None)
        for name, old in self.saved.items():
            if old is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old

    def _source(self, review_status="Approved"):
        return self.mod.CapabilitySource(
            documents_review_status=review_status,
            structured_json=self.valid_json,
            issue_date="2026-01-01",
            expiry_date="2027-01-01",
        )

    def test_approved_source_always_passes_regardless_of_site_name(self):
        self._source("Approved").validate()

    def test_historical_preview_is_rejected_without_explicit_config_flag(self):
        self.frappe.local.site = "carl"
        self.frappe.conf = {"developer_mode": 1}
        self.frappe.flags.in_cnas_dev_import = True
        with self.assertRaises(_Throw):
            self._source("Historical Preview").validate()

    def test_historical_preview_is_rejected_when_developer_mode_is_off(self):
        self.frappe.conf = {"developer_mode": 0, "reli_lims_allow_historical_preview_import": 1}
        self.frappe.flags.in_cnas_dev_import = True
        with self.assertRaises(_Throw):
            self._source("Historical Preview").validate()

    def test_historical_preview_allowed_only_with_dev_mode_config_and_import_flag(self):
        self.frappe.local.site = "any-dev-site.localhost"
        self.frappe.conf = {"developer_mode": 1, "reli_lims_allow_historical_preview_import": 1}
        self.frappe.flags.in_cnas_dev_import = True
        self._source("Historical Preview").validate()


if __name__ == "__main__":
    unittest.main()
