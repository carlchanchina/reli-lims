"""Install narrow Reli LIMS adapter permissions and clean up legacy cross-app perms."""
import frappe

ROLE = "LIMS Portal Adapter"

OWNED_ADAPTER_DOCTYPES = (
    "Item",
    "Capability Upload",
    "Laboratory Capability",
    "Laboratory Profile",
)
# Permissions on Wekona Documents DocTypes are owned by wekona_documents.services.scoped_access.
LEGACY_DOCUMENTS_DOCTYPES = (
    "Incoming Document",
    "Document Processing Run",
    "Document Extraction",
    "Document Approved Version",
    "Document Template",
    "Document Schema",
    "Document AI Provider",
)


def cleanup_legacy_documents_permissions():
    """Idempotently remove legacy LIMS Portal Adapter Custom DocPerms on Wekona Documents tables."""
    for doctype in LEGACY_DOCUMENTS_DOCTYPES:
        if not frappe.db.exists("DocType", doctype):
            continue
        names = frappe.get_all(
            "Custom DocPerm",
            filters={"parent": doctype, "role": ROLE},
            pluck="name",
        )
        for perm_name in names:
            frappe.delete_doc("Custom DocPerm", perm_name, ignore_permissions=True)
        if names:
            frappe.clear_cache(doctype=doctype)


def backfill_documents_provenance():
    """Stamp source_app/service_client_user on existing Incoming Documents linked by Capability Upload."""
    if not frappe.db.exists("DocType", "Incoming Document") or not frappe.db.table_exists("Capability Upload"):
        return
    if not (
        frappe.db.has_column("Incoming Document", "source_app")
        and frappe.db.has_column("Incoming Document", "service_client_user")
    ):
        return
    bridge_user = frappe.conf.get("reli_lims_portal_bridge_user") or ""
    documents = frappe.get_all(
        "Capability Upload",
        filters={"document": ["is", "set"]},
        pluck="document",
    )
    for document in sorted(set(documents)):
        if not frappe.db.exists("Incoming Document", document):
            continue
        current = frappe.db.get_value(
            "Incoming Document",
            document,
            ["source_app", "service_client_user"],
            as_dict=True,
        ) or {}
        updates = {}
        if not current.get("source_app"):
            updates["source_app"] = "reli_lims"
        if bridge_user and not current.get("service_client_user"):
            updates["service_client_user"] = bridge_user
        if updates:
            frappe.db.set_value("Incoming Document", document, updates, update_modified=False)


def backfill_capability_source_versions():
    """Populate approved_version_name and approved_payload_hash on legacy Capability Source rows."""
    if not frappe.db.exists("DocType", "Document Approved Version") or not frappe.db.table_exists("Capability Source"):
        return
    if not (
        frappe.db.has_column("Capability Source", "approved_version_name")
        and frappe.db.has_column("Capability Source", "approved_payload_hash")
    ):
        return
    sources = frappe.get_all(
        "Capability Source",
        filters={"documents_review_status": "Approved"},
        fields=["name", "documents_source_id", "documents_version", "approved_version_name", "approved_payload_hash"],
    )
    for row in sources:
        if row.get("approved_version_name") and row.get("approved_payload_hash"):
            continue
        document = (row.get("documents_source_id") or "").rsplit(":", 1)[0]
        if not document or not row.get("documents_version"):
            continue
        approved = frappe.db.get_value(
            "Document Approved Version",
            {
                "document": document,
                "version": row.get("documents_version"),
                "version_type": "Structured",
            },
            ["name", "payload_hash"],
            as_dict=True,
        )
        if not approved:
            continue
        updates = {}
        if not row.get("approved_version_name") and approved.get("name"):
            updates["approved_version_name"] = approved["name"]
        if not row.get("approved_payload_hash") and approved.get("payload_hash"):
            updates["approved_payload_hash"] = approved["payload_hash"]
        if updates:
            frappe.db.set_value("Capability Source", row["name"], updates, update_modified=False)


def after_migrate():
    from frappe.permissions import add_permission

    for role in (ROLE, "LIMS Capability Reader"):
        if not frappe.db.exists("Role", role):
            frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 0}).insert(ignore_permissions=True)
    for doctype in OWNED_ADAPTER_DOCTYPES:
        if not frappe.db.exists("DocType", doctype):
            continue
        name = frappe.db.get_value("Custom DocPerm", {"parent": doctype, "role": ROLE, "permlevel": 0})
        if not name:
            name = add_permission(doctype, ROLE, ptype="read")
        if name and doctype == "Capability Upload":
            frappe.db.set_value("Custom DocPerm", name, "write", 1)
        frappe.clear_cache(doctype=doctype)

    cleanup_legacy_documents_permissions()
    backfill_documents_provenance()
    backfill_capability_source_versions()

    from reli_lims.capability_eligibility import refresh_all
    refresh_all()
