"""P1-B: one-time removal of legacy ``LIMS Portal Adapter`` Custom DocPerms.

The permissions on Wekona Documents DocTypes are owned by
``wekona_documents.services.scoped_access`` since PR-P1-A. This patch removes the
grants that ``reli_lims`` itself used to write, once, instead of re-deleting them on
every ``bench migrate`` (which could also wipe grants restored by operations later).

It runs in ``post_model_sync`` and never blocks migrate:

* no legacy grant -> no-op;
* legacy grant but the scoped-access model is not ready -> keep the grant, log a
  warning and leave the cleanup to ``cleanup_deferred_documents_permissions()`` after
  the two-phase rollout (see docs/reli-lims/2026-12-03-p1-boundary-audit.md).
"""
import frappe

from reli_lims.integration_setup import cleanup_legacy_documents_permissions


def execute():
    # Nothing to clean when Wekona Documents is not installed on this site.
    if not frappe.db.exists("DocType", "Document Approved Version"):
        return

    result = cleanup_legacy_documents_permissions(require_ready_scope=True, verify_removed=True)
    if result["status"] == "cleaned":
        frappe.logger("reli_lims").info(
            "P1-B removed %s legacy LIMS Portal Adapter Custom DocPerm(s) on Wekona Documents DocTypes",
            result["deleted"],
        )
    elif result["status"] == "deferred":
        frappe.logger("reli_lims").warning(
            "P1-B deferred legacy LIMS Portal Adapter DocPerm cleanup; after finishing the "
            "two-phase wekona_documents rollout run "
            "reli_lims.integration_setup.cleanup_deferred_documents_permissions"
        )
