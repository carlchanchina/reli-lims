"""P1-B: one-time removal of legacy ``LIMS Portal Adapter`` Custom DocPerms.

The permissions on Wekona Documents DocTypes are owned by
``wekona_documents.services.scoped_access`` since PR-P1-A. This patch removes the
grants that ``reli_lims`` itself used to write, once, instead of re-deleting them on
every ``bench migrate`` (which could also wipe grants restored by operations later).

It runs in ``post_model_sync`` and fails closed: if the scoped-access model is not
provably ready (role, scoped client config, bridge user role, module import), the
migrate aborts and the legacy grants stay in place.
"""
import frappe

from reli_lims.integration_setup import cleanup_legacy_documents_permissions


def execute():
    # Nothing to clean when Wekona Documents is not installed on this site.
    if not frappe.db.exists("DocType", "Document Approved Version"):
        return

    cleanup_legacy_documents_permissions(require_ready_scope=True, verify_removed=True)
    frappe.logger("reli_lims").info(
        "P1-B removed legacy LIMS Portal Adapter Custom DocPerms on Wekona Documents DocTypes"
    )
