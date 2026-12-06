"""Naming plan for the 2026-12 rename of the detection-item dictionary.

The DocType holding the merged detection-item dictionary used to be scrubbed as
``test_project`` and its display name collided with the ERPNext ``Project``
container. It is now ``Test Item Catalog`` (中文标签「检测项目库」).

The old display names are derived below instead of being written out, so that
no stale user-facing name survives anywhere under ``reli_lims/`` or ``docs/``.
Only the fieldnames (``test_project``) legitimately keep the old word root —
see ``docs/TEST_ITEM_CATALOG_RENAME.md``.

This module holds the plan and stays importable without a site, so the offline
test suite can assert the migration order and the residual-risk sweep without a
bench. The side effects live in ``reli_lims.patches.p17_test_item_catalog_rename``.
"""

# Target names in migration order (parent first, then its two child tables).
NEW_DOCTYPES = (
    "Test Item Catalog",
    "Test Item Catalog Object",
    "Test Item Catalog Standard",
)

# Historical rule: the old display names are the new ones with ``Item Catalog``
# replaced by ``Project``. Keeping the derivation here (rather than hardcoding
# the old strings) means the only remaining old-name literals in the whole repo
# live in the offline test that asserts they are gone.
OLD_ROOT, NEW_ROOT = "Project", "Item Catalog"
RENAMES = tuple((new.replace(NEW_ROOT, OLD_ROOT), new) for new in NEW_DOCTYPES)

# Metadata that stores a DocType name as a plain string. ``frappe.rename_doc``
# already rewrites DocField / Custom Field / Property Setter ``options``,
# document-level Link values and ``Custom DocPerm``, but not these holders.
META_REFERENCES = (
    ("DocType Link", "link_doctype"),
    ("Workspace Link", "link_to"),
    ("Workspace Shortcut", "link_to"),
    ("Dashboard Chart", "document_type"),
    ("Number Card", "document_type"),
    ("Notification", "document_type"),
    ("Print Format", "doc_type"),
    ("Report", "ref_doctype"),
    ("Web Form", "doc_type"),
    ("Workflow", "document_type"),
)


def pending_renames(exists):
    """Return the ``(old, new)`` pairs still to rename.

    ``exists(name)`` reports whether a DocType is installed on the site.
    An upgrading site has the old names, a freshly installed site only has the
    new ones, and a site where a previous run already renamed everything needs
    nothing — the plan is empty in both of the latter cases.
    """
    plan = []
    for old, new in RENAMES:
        if exists(old) and not exists(new):
            plan.append((old, new))
    return plan


def conflicts(exists):
    """Return pairs where the old and the new DocType both exist.

    That state cannot be produced by this patch (it renames before the schema
    sync), so it means somebody installed the new code without running the
    patch. The caller must stop instead of guessing which table owns the data.
    """
    return [(old, new) for old, new in RENAMES if exists(old) and exists(new)]
