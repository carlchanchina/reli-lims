"""Offline invariants for the Test Item Catalog rename (Issue #53).

These tests deliberately live in ``tests/`` (outside the acceptance grep scope),
so they can hold the old display name as literal while asserting that it is gone
from ``reli_lims/`` and ``docs/``.
"""

import json
from pathlib import Path
import unittest

from reli_lims.catalog_rename import (
    META_REFERENCES,
    NEW_DOCTYPES,
    RENAMES,
    conflicts,
    pending_renames,
)

ROOT = Path(__file__).resolve().parents[1]
OLD_NAME = "Test Project"
NEW_NAME = "Test Item Catalog"
TEXT_SUFFIXES = {
    ".py", ".js", ".json", ".md", ".csv", ".html", ".txt", ".toml",
    ".log", ".yaml", ".yml", ".cfg", ".ini", ".sh",
}
SCANNED_DIRS = ("reli_lims", "docs")

# The 5 standard Link fields whose *fieldname* is part of the integration
# contract and must not change; only their ``options`` move.
LINK_FIELDS = (
    "test_method/test_method.json",
    "test_program_item/test_program_item.json",
    "test_request_item/test_request_item.json",
    "laboratory_capability/laboratory_capability.json",
    "laboratory_equipment_scope/laboratory_equipment_scope.json",
)
DOCTYPE_DIR = ROOT / "reli_lims/reli_lims/doctype"


class TestRenamePlan(unittest.TestCase):
    def test_old_names_are_derived_and_parent_comes_first(self):
        self.assertEqual(len(RENAMES), 3)
        self.assertEqual(RENAMES[0][1], NEW_NAME)
        self.assertEqual(RENAMES[0][0], OLD_NAME)
        self.assertEqual(
            [new for _old, new in RENAMES],
            list(NEW_DOCTYPES),
        )
        # Parent must be first so its child-table parenttype values are fixed
        # before the child tables themselves are renamed.
        self.assertTrue(all(new.startswith(NEW_NAME) for new in NEW_DOCTYPES))

    def test_upgrading_site_renames_all_three(self):
        exists = lambda name: name in (OLD_NAME, "Test Project Object", "Test Project Standard")
        self.assertEqual(
            pending_renames(exists),
            [
                (OLD_NAME, NEW_NAME),
                ("Test Project Object", "Test Item Catalog Object"),
                ("Test Project Standard", "Test Item Catalog Standard"),
            ],
        )
        self.assertEqual(conflicts(exists), [])

    def test_fresh_or_migrated_site_is_a_noop(self):
        fresh = lambda name: name in NEW_DOCTYPES
        self.assertEqual(pending_renames(fresh), [])
        self.assertEqual(conflicts(fresh), [])

    def test_partial_run_renames_only_what_is_left(self):
        exists = lambda name: name in (NEW_NAME, "Test Project Object")
        self.assertEqual(
            pending_renames(exists),
            [("Test Project Object", "Test Item Catalog Object")],
        )

    def test_conflicting_site_is_reported_not_guessed(self):
        exists = lambda name: name in (OLD_NAME, NEW_NAME)
        self.assertEqual(conflicts(exists), [(OLD_NAME, NEW_NAME)])
        self.assertEqual(pending_renames(exists), [])

    def test_metadata_sweep_covers_the_main_holders(self):
        pairs = set(META_REFERENCES)
        for table, column in (
            ("DocType Link", "link_doctype"),
            ("Workspace Link", "link_to"),
            ("Report", "ref_doctype"),
            ("Print Format", "doc_type"),
            ("Notification", "document_type"),
            ("Number Card", "document_type"),
            ("Dashboard Chart", "document_type"),
        ):
            self.assertIn((table, column), pairs)


class TestNoStaleDisplayName(unittest.TestCase):
    def test_no_old_display_name_in_code_or_docs(self):
        hits = []
        for directory in SCANNED_DIRS:
            base = ROOT / directory
            for path in base.rglob("*"):
                if not path.is_file() or path.suffix not in TEXT_SUFFIXES:
                    continue
                try:
                    text = path.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    continue
                if OLD_NAME in text:
                    hits.append(str(path.relative_to(ROOT)))
        self.assertEqual(hits, [], f"stale display name in: {hits}")


class TestDoctypeDefinitions(unittest.TestCase):
    def test_renamed_doctype_json_has_new_names(self):
        expected = {
            "test_item_catalog/test_item_catalog.json": NEW_NAME,
            "test_item_catalog_object/test_item_catalog_object.json": "Test Item Catalog Object",
            "test_item_catalog_standard/test_item_catalog_standard.json": "Test Item Catalog Standard",
        }
        for relative, name in expected.items():
            path = DOCTYPE_DIR / relative
            self.assertTrue(path.is_file(), f"missing {relative}")
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["name"], name)

    def test_child_table_options_point_to_new_doctypes(self):
        data = json.loads(
            (DOCTYPE_DIR / "test_item_catalog/test_item_catalog.json").read_text(encoding="utf-8")
        )
        options = {f["fieldname"]: f.get("options") for f in data["fields"]}
        self.assertEqual(options["standards"], "Test Item Catalog Standard")
        self.assertEqual(options["objects"], "Test Item Catalog Object")
        self.assertEqual(data["name"], NEW_NAME)

    def test_link_fieldnames_are_preserved_but_options_moved(self):
        for relative in LINK_FIELDS:
            path = DOCTYPE_DIR / relative
            data = json.loads(path.read_text(encoding="utf-8"))
            field = next(f for f in data["fields"] if f["fieldname"] == "test_project")
            self.assertEqual(field["fieldtype"], "Link")
            self.assertEqual(field["options"], NEW_NAME, relative)

    def test_controller_class_names_match_scrubbed_doctypes(self):
        expected = {
            "test_item_catalog/test_item_catalog.py": "class TestItemCatalog(Document):",
            "test_item_catalog_object/test_item_catalog_object.py": "class TestItemCatalogObject(Document):",
            "test_item_catalog_standard/test_item_catalog_standard.py": "class TestItemCatalogStandard(Document):",
        }
        for relative, declaration in expected.items():
            self.assertIn(declaration, (DOCTYPE_DIR / relative).read_text(encoding="utf-8"))

    def test_form_js_listens_to_new_doctype(self):
        js = (DOCTYPE_DIR / "test_item_catalog/test_item_catalog.js").read_text(encoding="utf-8")
        self.assertIn(f'frappe.ui.form.on("{NEW_NAME}"', js)


class TestWiring(unittest.TestCase):
    def test_patch_runs_before_schema_sync(self):
        lines = (ROOT / "reli_lims/patches.txt").read_text(encoding="utf-8").splitlines()
        self.assertIn("[pre_model_sync]", lines)
        pre = []
        current = None
        for line in lines:
            if line.startswith("["):
                current = line
            elif line.strip() and current == "[pre_model_sync]":
                pre.append(line.strip())
        self.assertIn("reli_lims.patches.p17_test_item_catalog_rename", pre)

    def test_translation_uses_new_label(self):
        csv = (ROOT / "reli_lims/translations/zh.csv").read_text(encoding="utf-8")
        self.assertIn(f"{NEW_NAME},检测项目库,", csv)

    def test_imports_use_the_new_module_path(self):
        for relative in (
            "reli_lims/capability_catalog.py",
            "reli_lims/patches/p16_test_project_dictionary.py",
            "reli_lims/patches/p161_legacy_dictionary_cleanup.py",
            "reli_lims/reli_lims/doctype/test_object/test_object.py",
        ):
            text = (ROOT / relative).read_text(encoding="utf-8")
            self.assertIn(
                "doctype.test_item_catalog.test_item_catalog import project_key", text, relative
            )



class PatchRenameSignatureTest(unittest.TestCase):
    """p17 必须只调用 `frappe.rename_doc` 包装器公开的参数（Issue #79）。

    204 上 Frappe 16.63.1 的包装器签名是
    `(doctype, old, new, force=False, merge=False, *, ignore_if_exists=False,
      show_alert=True, rebuild_search=True)`；p17 曾多传 `ignore_permissions`，
    在 migrate 里直接 TypeError，导致整站无法部署。下面用同签名的假函数跑一遍
    execute()，多传任何参数都会自然失败。
    """

    def _run_patch(self):
        import runpy
        import sys
        import types

        calls = []

        def rename_doc(doctype, old, new, force=False, merge=False, *,
                       ignore_if_exists=False, show_alert=True,
                       rebuild_search=True):
            calls.append({"doctype": doctype, "old": old, "new": new,
                          "force": force, "show_alert": show_alert,
                          "rebuild_search": rebuild_search})
            return new

        fake = types.ModuleType("frappe")
        fake.__version__ = "16.63.1"
        fake._ = lambda text: text
        fake.throw = lambda message: (_ for _ in ()).throw(RuntimeError(message))
        fake.rename_doc = rename_doc
        fake.set_user = lambda user: None
        fake.clear_cache = lambda: None
        fake.enqueue = lambda *args, **kwargs: None
        fake.logger = lambda name: types.SimpleNamespace(warning=lambda *a, **k: None)
        fake.session = types.SimpleNamespace(user="Administrator")
        fake.db = types.SimpleNamespace(
                                        exists=lambda doctype, name: name in {
                                            OLD_NAME, "Test Project Object", "Test Project Standard"},
                                        table_exists=lambda name: False,
                                        has_column=lambda *args: False,
                                        sql=lambda *args, **kwargs: None)

        previous = sys.modules.get("frappe")
        sys.modules["frappe"] = fake
        try:
            namespace = runpy.run_path(str(ROOT / "reli_lims/patches/p17_test_item_catalog_rename.py"))
            plan = [(OLD_NAME, NEW_NAME),
                    ("Test Project Object", "Test Item Catalog Object"),
                    ("Test Project Standard", "Test Item Catalog Standard")]
            namespace["pending_renames"] = lambda exists: list(plan)
            namespace["_rebuild_global_search"] = lambda name: None
            namespace["_sweep_metadata"] = lambda old, new: None
            namespace["execute"]()
        finally:
            if previous is not None:
                sys.modules["frappe"] = previous
            else:
                sys.modules.pop("frappe", None)
        return calls

    def test_patch_uses_only_the_wrapper_signature(self):
        calls = self._run_patch()

        self.assertEqual([call["new"] for call in calls],
                         [NEW_NAME, "Test Item Catalog Object", "Test Item Catalog Standard"])
        for call in calls:
            self.assertEqual(set(call), {"doctype", "old", "new", "force",
                                         "show_alert", "rebuild_search"})
            self.assertTrue(call["force"], "DocType.allow_rename=0，必须靠 force 改名")
            self.assertFalse(call["show_alert"])
            self.assertFalse(call["rebuild_search"])

    def test_patch_source_does_not_pass_unsupported_arguments(self):
        source = (ROOT / "reli_lims/patches/p17_test_item_catalog_rename.py").read_text(encoding="utf-8")

        self.assertNotIn("ignore_permissions", source)


if __name__ == "__main__":
    unittest.main()
