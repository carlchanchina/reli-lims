"""Narrow service identity and laboratory scope for integration adapters.

Permissions for Wekona Documents DocTypes are owned by
``wekona_documents.services.scoped_access``; this module only guards Reli LIMS
DocTypes and the narrow ERPNext ``Item`` lookup used by the portal adapter.
"""
import frappe


def require_bridge():
    expected = frappe.conf.get("reli_lims_portal_bridge_user")
    if (not expected or frappe.session.user != expected
            or frappe.session.user in {"Guest", "Administrator"}
            or not {"Mercur Integration", "LIMS Portal Adapter"}.issubset(frappe.get_roles())):
        frappe.throw("FORBIDDEN", frappe.PermissionError)


def laboratory_scope(laboratory, user=None):
    user = user or frappe.session.user
    if user == "Administrator" or "System Manager" in frappe.get_roles(user):
        return True
    return bool(frappe.db.exists("User Permission", {
        "user": user, "allow": "Laboratory Profile", "for_value": laboratory,
    }))


def check_laboratory(laboratory):
    if not laboratory_scope(laboratory):
        frappe.throw("SCOPE_MISMATCH", frappe.PermissionError)


def capability_permission(doc, user=None, ptype=None):
    user = user or frappe.session.user
    roles = set(frappe.get_roles(user))
    if (user == frappe.conf.get("reli_lims_portal_bridge_user")
            and "Mercur Integration" in roles and ptype == "read"):
        return any(binding.get("laboratory_id") == doc.laboratory
                   for binding in (frappe.conf.get("reli_lims_portal_laboratories") or []))
    if user == "Administrator" or "System Manager" in roles:
        return True
    allowed_roles = {"Lab Manager", "Lab Reviewer"} if ptype in {"read", "write", "report", "export", "print"} else {"Lab Manager"}
    return bool(roles.intersection(allowed_roles)) and laboratory_scope(doc.laboratory, user)


def capability_query(user=None):
    user = user or frappe.session.user
    if user == "Administrator" or "System Manager" in frappe.get_roles(user):
        return ""
    labs = frappe.get_all("User Permission", filters={"user": user,
        "allow": "Laboratory Profile"}, pluck="for_value")
    values = ",".join(frappe.db.escape(lab) for lab in labs) or "NULL"
    return f"`tabLaboratory Capability`.`laboratory` IN ({values})"


def source_permission(doc, user=None, ptype=None):
    return capability_permission(doc, user, ptype)


def source_query(user=None):
    return capability_query(user).replace("tabLaboratory Capability", "tabCapability Source")


def upload_permission(doc, user=None, ptype=None):
    user = user or frappe.session.user
    if user == frappe.conf.get("reli_lims_portal_bridge_user"):
        return ptype in {"read", "write"}
    return not portal_adapter_scope(user)


def profile_permission(doc, user=None, ptype=None):
    return capability_permission(frappe._dict(laboratory=doc.name), user, ptype)


def profile_query(user=None):
    return capability_query(user).replace("`tabLaboratory Capability`.`laboratory`", "`tabLaboratory Profile`.`name`")


def require_capability_reader():
    user = frappe.session.user
    if (user == frappe.conf.get("reli_lims_capability_reader_user")
            and user not in {"Guest", "Administrator"}
            and "LIMS Capability Reader" in frappe.get_roles()):
        return
    require_bridge()


def portal_adapter_scope(user=None):
    """Whether this request must be narrowed to the portal-adapter view of ``Item``.

    ``frappe.get_roles("Administrator")`` returns **every role in the site**, and
    ``integration_setup.after_migrate`` creates ``LIMS Portal Adapter`` on every
    site. Deciding by role name alone therefore classifies Administrator (and every
    background job, migrate and test that runs as it) as the adapter: list queries
    are silently emptied by ``1=0`` while document-level ``has_permission`` still
    passes through the Administrator short-circuit — "the record opens, the list is
    empty". Administrator must be exempted before the role is inspected.

    ``Guest`` needs no branch of its own: ``get_roles("Guest")`` returns ``["Guest"]``
    directly, so the adapter role can never be attached to it.
    """
    user = user or frappe.session.user
    if user == "Administrator":
        return False
    return "LIMS Portal Adapter" in frappe.get_roles(user)


def item_permission(doc, user=None, ptype=None):
    user = user or frappe.session.user
    if not portal_adapter_scope(user):
        return True
    return (user == frappe.conf.get("reli_lims_portal_bridge_user") and ptype == "read"
            and doc.name == frappe.flags.get("reli_lims_portal_item"))


def item_query(user=None):
    if portal_adapter_scope(user):
        # Portal adapter reads explicit Item records only, never enumerates them.
        return "1=0"
    return ""
