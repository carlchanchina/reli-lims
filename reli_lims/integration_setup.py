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


def _as_names(values) -> tuple[str, ...]:
    if not values:
        return ()
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, (list, tuple, set)):
        return ()
    return tuple(str(v).strip() for v in values if isinstance(v, str) and str(v).strip())


def _log(level: str, message: str, *args):
    logger = getattr(frappe, "logger", None)
    if logger is None:
        return
    getattr(logger("reli_lims"), level)(message, *args)


def _scoped_client_entry(user: str):
    clients = frappe.conf.get(SCOPED_CLIENTS_CONF_KEY)
    if not isinstance(clients, dict) or not user:
        return None
    entry = clients.get(user)
    return entry if isinstance(entry, dict) else None


def _scoped_hook_gaps():
    """Check that wekona_documents itself registered its scoped-access hooks."""
    get_hooks = getattr(frappe, "get_hooks", None)
    if get_hooks is None:  # unit-test stubs
        return []
    gaps = []
    for hook_name in ("has_permission", "permission_query_conditions"):
        targets = {}
        for item in get_hooks(hook_name) or []:
            if isinstance(item, dict):
                targets.update(item)
        method = str(targets.get("Incoming Document") or "")
        if not method.startswith("wekona_documents.services.scoped_access."):
            gaps.append(
                f"{hook_name}['Incoming Document'] 未指向 wekona_documents.services.scoped_access"
            )
    return gaps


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
    else:
        if "reli_lims" not in _as_names(entry.get("source_apps")):
            gaps.append(f"{SCOPED_CLIENTS_CONF_KEY}[{bridge_user}].source_apps 未包含 reli_lims")
        expected_template = frappe.conf.get("reli_lims_cnas_extraction_profile")
        if expected_template and expected_template not in _as_names(entry.get("templates")):
            gaps.append(
                f"{SCOPED_CLIENTS_CONF_KEY}[{bridge_user}].templates 未包含 "
                f"reli_lims_cnas_extraction_profile={expected_template}"
            )
        expected_provider = frappe.conf.get("reli_lims_cnas_ai_provider")
        if expected_provider and expected_provider not in _as_names(entry.get("ai_providers")):
            gaps.append(
                f"{SCOPED_CLIENTS_CONF_KEY}[{bridge_user}].ai_providers 未包含 "
                f"reli_lims_cnas_ai_provider={expected_provider}"
            )

    if bridge_user and not frappe.db.exists(
        "Has Role", {"parent": bridge_user, "parenttype": "User", "role": SCOPED_SERVICE_ROLE}
    ):
        gaps.append(f"{bridge_user} 未持有角色 {SCOPED_SERVICE_ROLE}")

    gaps.extend(_scoped_hook_gaps())

    return gaps


def assert_documents_scope_ready():
    """Strict gate for manual runs: refuse to drop the legacy grants until ready."""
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

    Runs once from the P1-B patch (never from ``after_migrate``). It is deliberately
    non-blocking for ``bench migrate``:

    * no legacy grant -> return immediately, without touching the readiness gate
      (new/minimal sites must not fail migrate, and the ``Document Scoped Service``
      role is created by wekona_documents' ``after_migrate`` which runs later);
    * legacy grant + scope not ready -> keep the grant, log a warning and report
      ``deferred`` so operations can finish the two-phase rollout and re-run
      ``cleanup_deferred_documents_permissions``.
    """
    legacy = legacy_documents_permissions()
    if not legacy:
        return {"status": "nothing_to_clean", "deleted": 0, "gaps": []}

    gaps = documents_scope_gaps() if require_ready_scope else []
    if gaps:
        _log(
            "warning",
            "P1-B deferred legacy LIMS Portal Adapter DocPerm cleanup; Wekona Documents "
            "scoped access not ready: %s",
            "；".join(gaps),
        )
        return {"status": "deferred", "deleted": 0, "gaps": gaps, "pending": legacy}

    deleted = 0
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
            deleted += 1
        if names:
            frappe.clear_cache(doctype=doctype)

    if verify_removed:
        assert_no_legacy_documents_permissions()

    return {"status": "cleaned", "deleted": deleted, "gaps": []}


def cleanup_deferred_documents_permissions():
    """Manual follow-up after the two-phase rollout is complete."""
    assert_documents_scope_ready()
    return cleanup_legacy_documents_permissions(require_ready_scope=True, verify_removed=True)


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
