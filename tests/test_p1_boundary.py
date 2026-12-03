"""Boundary contract tests for P1-B (reli_lims <-> wekona_documents decoupling)."""

import ast
import importlib
import inspect
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

WEKONA_DOCUMENTS_DOCTYPES = {
    "Incoming Document",
    "Document Processing Run",
    "Document Extraction",
    "Document Approved Version",
    "Document Template",
    "Document Schema",
    "Document AI Provider",
}


class HooksAndImportBoundaryTest(unittest.TestCase):
    def test_hooks_owns_no_wekona_documents_permission_hooks_and_declares_mapping_app(self):
        hooks = importlib.import_module("reli_lims.hooks")
        self.assertIn("reli_lims", getattr(hooks, "wekona_documents_mapping_apps", []))
        for hook_name in ("has_permission", "permission_query_conditions"):
            mapping = getattr(hooks, hook_name, {})
            overlap = WEKONA_DOCUMENTS_DOCTYPES.intersection(mapping)
            self.assertEqual(
                overlap,
                set(),
                f"reli_lims/hooks.py must not register {hook_name} on Wekona Documents DocTypes: {overlap}",
            )

    def test_reli_lims_only_imports_intake_contract_from_wekona_documents(self):
        violations = []
        for path in sorted((ROOT / "reli_lims").rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("wekona_documents"):
                    names = [alias.name for alias in node.names]
                    allowed = (
                        node.module == "wekona_documents.services.intake_contract"
                        or (node.module == "wekona_documents.services" and names == ["intake_contract"])
                    )
                    if not allowed:
                        violations.append(f"{path.relative_to(ROOT)}:{node.lineno}: from {node.module} import {names}")
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.startswith("wekona_documents") and alias.name != "wekona_documents.services.intake_contract":
                            violations.append(f"{path.relative_to(ROOT)}:{node.lineno}: import {alias.name}")
        self.assertEqual(violations, [])


class IntakeContractDelegationTest(unittest.TestCase):
    def test_synchronize_creates_capability_source_with_version_and_hash_from_contract(self):
        from tests.test_four_repo_closure import Row, module

        inserted = []
        raw_json = json.dumps({"certificate_no": "L11464", "items": [{"source_row": 1, "page": 2}]})

        with module("portal_capabilities") as (api, frappe):
            frappe.db.get_value.return_value = None

            def fake_get_doc(data):
                doc = Row(data, name="CAPSRC-00001")
                doc.insert = Mock(side_effect=lambda **kw: inserted.append(doc) or doc)
                return doc

            frappe.get_doc = fake_get_doc

            contract = ModuleType("wekona_documents.services.intake_contract")
            contract.sync_document_state = Mock(return_value={
                "state": "approved",
                "error_code": None,
                "approved_version": {
                    "name": "DAV-00009",
                    "document": "WD-IN-00001",
                    "version": "2",
                    "payload_hash": "b" * 64,
                    "structured_json": raw_json,
                    "payload": json.loads(raw_json),
                    "source_file": "/private/files/cnas.pdf",
                },
            })
            pkg = ModuleType("wekona_documents")
            services = ModuleType("wekona_documents.services")
            services.intake_contract = contract

            request = Row(
                document="WD-IN-00001",
                parse_run="RUN-2",
                previous_request=None,
                content_hash="a" * 64,
                laboratory="LAB-1",
                status="reviewing",
                source=None,
                error_code=None,
                revision=1,
                save=Mock(),
            )
            with patch.dict(sys.modules, {
                "wekona_documents": pkg,
                "wekona_documents.services": services,
                "wekona_documents.services.intake_contract": contract,
            }):
                api._synchronize(request)

            self.assertEqual(request.status, "approved")
            self.assertEqual(request.source, "CAPSRC-00001")
            self.assertEqual(len(inserted), 1)
            self.assertEqual(inserted[0]["approved_version_name"], "DAV-00009")
            self.assertEqual(inserted[0]["approved_payload_hash"], "b" * 64)
            self.assertEqual(inserted[0]["documents_source_id"], "WD-IN-00001:2")

    def test_source_version_verified_delegates_to_intake_contract_with_hash(self):
        from tests.test_four_repo_closure import Row, module

        with module("capability_eligibility") as (api, _):
            contract = ModuleType("wekona_documents.services.intake_contract")
            contract.verify_approved_version = Mock(return_value=True)
            pkg = ModuleType("wekona_documents")
            services = ModuleType("wekona_documents.services")
            services.intake_contract = contract

            source = Row(
                documents_source_id="WD-IN-00001:2",
                documents_version="2",
                approved_payload_hash="b" * 64,
                source_file_url="/private/files/cnas.pdf",
                structured_json='{"items":[]}',
            )
            with patch.dict(sys.modules, {
                "wekona_documents": pkg,
                "wekona_documents.services": services,
                "wekona_documents.services.intake_contract": contract,
            }):
                self.assertTrue(api.source_version_verified(source))

            contract.verify_approved_version.assert_called_once_with(
                document_name="WD-IN-00001",
                version="2",
                source_file_url="/private/files/cnas.pdf",
                expected_payload_hash="b" * 64,
                expected_structured_json='{"items":[]}',
            )

    def test_integration_setup_cleans_legacy_perms_and_backfills_provenance(self):
        from tests.test_four_repo_closure import module

        with module("integration_setup") as (api, frappe):
            deleted = []
            cleared = []
            set_values = []
            remaining = {"Incoming Document": ["PERM-Incoming Document"]}
            frappe.conf.update({
                "wekona_documents_scoped_clients": {
                    "bridge@example.invalid": {
                        "source_apps": ["reli_lims"],
                        "templates": [],
                        "ai_providers": [],
                        "schemas": [],
                    },
                },
            })

            frappe.db.exists = Mock(return_value=True)
            frappe.db.table_exists = Mock(return_value=True)
            frappe.db.has_column = Mock(return_value=True)
            frappe.clear_cache = lambda doctype=None: cleared.append(doctype)
            frappe.delete_doc = lambda dt, name, **kw: (
                deleted.append((dt, name)), remaining.pop("Incoming Document", None)
            )
            frappe.db.set_value = lambda dt, name, vals, **kw: set_values.append((dt, name, vals))

            def fake_get_all(doctype, filters=None, fields=None, pluck=None):
                if doctype == "Custom DocPerm":
                    return remaining.get(filters["parent"], [])
                if doctype == "Capability Upload":
                    return ["WD-IN-00001"]
                if doctype == "Capability Source":
                    return [{
                        "name": "CAPSRC-00001",
                        "documents_source_id": "WD-IN-00001:1",
                        "documents_version": "1",
                        "approved_version_name": None,
                        "approved_payload_hash": None,
                    }]
                return []

            def fake_get_value(doctype, name_or_filters, fields=None, as_dict=False):
                if doctype == "Incoming Document":
                    return {"source_app": "", "service_client_user": ""}
                if doctype == "Document Approved Version":
                    return {"name": "DAV-00001", "payload_hash": "c" * 64}
                return None

            frappe.get_all = fake_get_all
            frappe.db.get_value = fake_get_value

            with patch("importlib.util.find_spec", return_value=object()):
                api.cleanup_legacy_documents_permissions()
            api.backfill_documents_provenance()
            api.backfill_capability_source_versions()

            self.assertEqual(deleted, [("Custom DocPerm", "PERM-Incoming Document")])
            self.assertIn("Incoming Document", cleared)
            self.assertIn(
                ("Incoming Document", "WD-IN-00001", {"source_app": "reli_lims", "service_client_user": "bridge@example.invalid"}),
                set_values,
            )
            self.assertIn(
                ("Capability Source", "CAPSRC-00001", {"approved_version_name": "DAV-00001", "approved_payload_hash": "c" * 64}),
                set_values,
            )

    def test_cleanup_defers_when_scope_not_ready(self):
        from tests.test_four_repo_closure import module

        with module("integration_setup") as (api, frappe):
            deleted = []
            frappe.db.exists = Mock(return_value=True)
            frappe.delete_doc = lambda dt, name, **kw: deleted.append((dt, name))
            frappe.get_all = lambda doctype, **kw: ["PERM-Incoming Document"]

            # No wekona_documents_scoped_clients entry for the bridge user: the patch
            # must keep the legacy grants and let migrate continue (no throw).
            frappe.conf.pop("wekona_documents_scoped_clients", None)
            with patch("importlib.util.find_spec", return_value=object()):
                result = api.cleanup_legacy_documents_permissions()

            self.assertEqual(result["status"], "deferred")
            self.assertTrue(result["gaps"])
            self.assertEqual(deleted, [])

    def test_cleanup_is_noop_without_legacy_permissions(self):
        from tests.test_four_repo_closure import module

        with module("integration_setup") as (api, frappe):
            deleted = []
            frappe.delete_doc = lambda dt, name, **kw: deleted.append((dt, name))
            frappe.get_all = lambda doctype, **kw: []
            frappe.conf.pop("wekona_documents_scoped_clients", None)

            # Nothing to clean: the readiness gate must not even be consulted, so a
            # fresh site never fails migrate because wekona_documents' role is created
            # later in its own after_migrate.
            result = api.cleanup_legacy_documents_permissions()

            self.assertEqual(result["status"], "nothing_to_clean")
            self.assertEqual(deleted, [])

    def test_scope_gaps_require_template_and_ai_provider_allowlists(self):
        from tests.test_four_repo_closure import module

        with module("integration_setup") as (api, frappe):
            frappe.db.exists = Mock(return_value=True)
            frappe.conf.update({
                "reli_lims_cnas_extraction_profile": "PROFILE-1",
                "reli_lims_cnas_ai_provider": "PROVIDER-1",
                "wekona_documents_scoped_clients": {
                    "bridge@example.invalid": {
                        "source_apps": ["reli_lims"],
                        "templates": [],
                        "ai_providers": [],
                        "schemas": [],
                    },
                },
            })
            with patch("importlib.util.find_spec", return_value=object()):
                gaps = api.documents_scope_gaps()

            self.assertTrue(any("templates" in gap for gap in gaps))
            self.assertTrue(any("ai_providers" in gap for gap in gaps))

    def test_after_migrate_never_deletes_cross_app_permissions(self):
        from tests.test_four_repo_closure import module

        with module("integration_setup") as (api, _):
            self.assertNotIn(
                "cleanup_legacy_documents_permissions(",
                inspect.getsource(api.after_migrate),
                "cross-app permission cleanup must stay in the one-shot patch, not after_migrate",
            )

    def test_legacy_documents_permission_patch_is_registered_once(self):
        patches = (ROOT / "reli_lims" / "patches.txt").read_text(encoding="utf-8")
        target = "reli_lims.patches.p1b_legacy_documents_permissions"
        self.assertEqual(patches.splitlines().count(target), 1)
        patch_source = (ROOT / "reli_lims" / "patches" / "p1b_legacy_documents_permissions.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("post_model_sync", patches)
        self.assertIn("cleanup_legacy_documents_permissions(", patch_source)


if __name__ == "__main__":
    unittest.main()
