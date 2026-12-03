"""Install narrow Reli LIMS adapter permissions and clean up legacy cross-app perms."""
import importlib.util

import frappe

ROLE = "LIMS Portal Adapter"
SCOPED_SERVICE_ROLE = "Document Scoped Service"
SCOPED_CLIENTS_CONF_KEY = "wekona_documents_scoped_clients"
BRIDGE_USER_CONF_KEY = "reli_lims_portal_bridge_user"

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


def _scoped_client_entry(user: str):
    clients = frappe.conf.get(SCOPED_CLIENTS_CONF_KEY)
    if not isinstance(clients, dict) or not user:
        return None
    entry = clients.get(user)
    return entry if isinstance(entry, dict) else None


def documents_scope_gaps():
    """Return the reasons the Wekona Documents scoped-access model is not ready.

    Empty list means the new permission model is provably in place, so the legacy
    ``LIMS Portal Adapter`` DocPerms may be removed without widening or blocking access.
    """
    gaps = []
    bridge_user = frappe.conf.get(BRIDGE_USER_CONF_KEY) or ""
    if not bridge_user:
        gaps.append(f"site_config 缺少 {BRIDGE_USER_CONF_KEY}")

    try:
        scoped_module = importlib.util.find_spec("wekona_documents.services.scoped_access")
    except (ImportError, ModuleNotFoundError, ValueError):
        scoped_module = None
    if scoped_module is None:
        gaps.append("wekona_documents.services.scoped_access 不可导入（wekona_documents 未部署）")

    if not frappe.db.exists("Role", SCOPED_SERVICE_ROLE):
        gaps.append(f"角色 {SCOPED_SERVICE_ROLE} 不存在")

    entry = _scoped_client_entry(bridge_user)
    if not entry:
        gaps.append(f"{SCOPED_CLIENTS_CONF_KEY} 未配置 {bridge_user} 的 scoped client")
    elif "reli_lims" not in (entry.get("source_apps") or []):
        gaps.append(f"{SCOPED_CLIENTS_CONF_KEY}[{bridge_user}].source_apps 未包含 reli_lims")

    if bridge_user and not frappe.db.exists(
        "Has Role", {"parent": bridge_user, "parenttype": "User", "role": SCOPED_SERVICE_ROLE}
    ):
        gaps.append(f"{bridge_user} 未持有角色 {SCOPED_SERVICE_ROLE}")

    return gaps


def assert_documents_scope_ready():
    """Fail closed: refuse to drop the legacy grants until the new model is ready."""
    gaps = documents_scope_gaps()
    if gaps:
        frappe.throw(
            "Wekona Documents scoped access 未就绪，已拒绝清理旧权限（fail-closed）："
            + "；".join(gaps)
        )


def legacy_documents_permissions():
    """List legacy ``LIMS Portal Adapter`` Custom DocPerms left on Wekona Documents tables."""
    rows = []
    for doctype in LEGACY_DOCUMENTS_DOCTYPES:
        if not frappe.db.exists("DocType", doctype):
            continue
        rows.extend(
            frappe.get_all(
                "Custom DocPerm",
                filters={"parent": doctype, "role": ROLE},
                pluck="name",
            )
        )
    return rows


def assert_no_legacy_documents_permissions():
    """Post-check: the legacy grants must be gone, otherwise keep the migrate failing."""
    remaining = legacy_documents_permissions()
    if remaining:
        frappe.throw(
            "旧 LIMS Portal Adapter 权限清理后仍残留，已中止（fail-closed）：" + ", ".join(remaining)
        )


def cleanup_legacy_documents_permissions(*, require_ready_scope: bool = True, verify_removed: bool = True):
    """One-shot removal of legacy ``LIMS Portal Adapter`` Custom DocPerms.

    Must run once from the P1-B patch (not on every ``after_migrate``). It verifies the
    Wekona Documents scoped-access model before and after removal so a half-applied
    deployment fails closed instead of widening or blocking permissions.
    """
    if require_ready_scope:
        assert_documents_scope_ready()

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

    if verify_removed:
        assert_no_legacy_documents_permissions()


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

    # Legacy Wekona Documents grants are removed once by
    # reli_lims.patches.p1b_legacy_documents_permissions, never on every migrate.
    backfill_documents_provenance()
    backfill_capability_source_versions()

    from reli_lims.capability_eligibility import refresh_all
    refresh_all()
