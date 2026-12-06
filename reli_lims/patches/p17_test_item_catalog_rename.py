"""pre_model_sync patch: rename the detection-item dictionary to `Test Item Catalog`.

This patch must run *before* Frappe's schema sync. ``bench migrate`` does::

    [pre_model_sync] patches  ->  frappe.model.sync.sync_all()  ->  [post_model_sync]

Running here means the old DocType/table is still intact and the new empty
table has not been created yet, so ``frappe.rename_doc`` can perform a real
``RENAME TABLE`` and keep all rows. On a brand-new site the new DocTypes are
already installed from JSON and the old names do not exist, so the plan is a
no-op; on a site that already migrated, the plan is empty too.

``frappe.rename_doc`` (Frappe 16, ``frappe/model/rename_doc.py``) rewrites:
  * ``tabDocType.name`` and its DocField/permission child rows
  * Link/Table ``options`` in DocField, Custom Field and Property Setter
  * document-level Link values (which also covers most metadata DocTypes whose
    ``*_doctype`` fields are Links to ``DocType``)
  * ``parenttype`` of child-table rows
  * the physical table name via ``DocType.after_rename``
  * Custom DocPerm, attachments, versions, user settings

The extra sweep below is a belt-and-suspenders pass for metadata holders that
may store the doctype name in a plain (non-Link) column on some sites. It is
idempotent and guarded by table/column existence checks.

Only DocType *names* move. Link fieldnames such as ``test_project`` stay as
they are — see ``docs/TEST_ITEM_CATALOG_RENAME.md``.
"""

import frappe
from frappe import _

from reli_lims.catalog_rename import META_REFERENCES, conflicts, pending_renames


def _exists(name):
    return bool(frappe.db.exists("DocType", name))


def _sweep_metadata(old, new):
    """Rewrite metadata columns that still name the old DocType.

    Best-effort: a missing/unexpected metadata table must not abort a migration
    whose DocType rename has already been committed by ``rename_doc``.
    """
    for doctype, fieldname in META_REFERENCES:
        try:
            if not frappe.db.table_exists(doctype):
                continue
            if not frappe.db.has_column(doctype, fieldname):
                continue
            frappe.db.sql(
                f"update `tab{doctype}` set `{fieldname}`=%s where `{fieldname}`=%s",
                (new, old),
            )
        except Exception:
            frappe.logger("reli_lims").warning(
                f"could not rewrite {doctype}.{fieldname} during {old} -> {new}",
                exc_info=True,
            )


def _rebuild_global_search(name):
    """Global search indexes rows under their DocType name; requeue for the new one."""
    try:
        frappe.enqueue(
            "frappe.utils.global_search.rebuild_for_doctype",
            doctype=name,
            queue="long",
        )
    except Exception:
        # Offline benches may have no worker running. Search will be rebuilt by
        # the next migrate; the rename itself is already committed.
        frappe.logger("reli_lims").warning(
            f"could not enqueue global search rebuild for {name}", exc_info=True
        )


def execute():
    duplicated = conflicts(_exists)
    if duplicated:
        frappe.throw(
            _("检测项目库改名中止：新旧 DocType 同时存在（{0}）。请先确认哪张表持有数据，"
              "删除空表后重跑 migrate。").format(
                ", ".join(f"{old} / {new}" for old, new in duplicated)
            )
        )

    plan = pending_renames(_exists)
    if not plan:
        return

    previous_user = None
    if frappe.session.user != "Administrator":
        previous_user = frappe.session.user
        frappe.set_user("Administrator")
    try:
        for old, new in plan:
            frappe.rename_doc(
                "DocType",
                old,
                new,
                force=True,             # DocType.allow_rename is 0 for these three
                ignore_permissions=True,
                show_alert=False,
                rebuild_search=False,
            )
            _sweep_metadata(old, new)
            _rebuild_global_search(new)
    finally:
        if previous_user is not None:
            frappe.set_user(previous_user)
    frappe.clear_cache()
