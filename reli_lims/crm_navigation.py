"""Framework-free navigation rules for the Frappe CRM single-page app.

Desk links to CRM Deal / CRM Lead / CRM Organization / Opportunity open native
forms, which this workbench no longer uses. All routes here are site-relative
so nothing depends on a deployed host name. The same rules drive the Workspace
definition and the Quotation form button.
"""
from copy import deepcopy
from urllib.parse import quote

CRM_ROOT = "/crm"

# ERPNext Opportunity is the legacy deal entry: it must also land in FCRM.
CRM_LIST_SEGMENTS = {
    "CRM Deal": "deals",
    "CRM Lead": "leads",
    "CRM Organization": "organizations",
    "Contact": "contacts",
    "Opportunity": "deals",
}

BOOTINFO_FIELD = "reli_crm_routes"


def list_route(doctype):
    """Site-relative FCRM list route for a commercial DocType."""
    segment = CRM_LIST_SEGMENTS.get(doctype)
    if not segment:
        raise ValueError(f"Unsupported CRM doctype: {doctype!r}")
    return f"{CRM_ROOT}/{segment}"


def doc_route(doctype, name):
    """Site-relative FCRM record route, with the document name URL-encoded."""
    if not name:
        raise ValueError("A CRM document name is required")
    return f"{list_route(doctype)}/{quote(str(name), safe='')}"


def bootinfo_routes():
    """Route map exposed to Desk scripts as ``frappe.boot.reli_crm_routes``."""
    return {
        segment: f"{CRM_ROOT}/{segment}"
        for segment in sorted(set(CRM_LIST_SEGMENTS.values()))
    }


def extend_bootinfo(bootinfo):
    """Frappe ``extend_bootinfo`` hook; no framework import needed for tests."""
    setattr(bootinfo, BOOTINFO_FIELD, bootinfo_routes())


def convert_workspace(definition):
    """Return a Workspace definition with every CRM DocType entry as a URL.

    Labels and ordering stay untouched so the Workspace ``content`` blocks
    keep referring to the same shortcut names. Card breaks and non-CRM links
    (Customer, Quotation, Sales Order, LIMS DocTypes) remain native.
    """
    result = deepcopy(definition)
    for section in ("links", "shortcuts"):
        for row in result.get(section) or []:
            source_type = row.get("link_type") or row.get("type")
            doctype = row.get("link_to")
            if source_type != "DocType" or doctype not in CRM_LIST_SEGMENTS:
                continue
            url = list_route(doctype)
            row.pop("link_to", None)
            row.pop("doc_view", None)
            if section == "links":
                row["link_type"] = "URL"
            else:
                row.pop("link_type", None)
                row["type"] = "URL"
            row["url"] = url
    return result


def desk_crm_targets(definition):
    """CRM entries that would still open a Desk form; empty when converted."""
    targets = []
    for section in ("links", "shortcuts"):
        for row in definition.get(section) or []:
            source_type = row.get("link_type") or row.get("type")
            if source_type == "DocType" and row.get("link_to") in CRM_LIST_SEGMENTS:
                targets.append(f"{section}:{row.get('label')}:{row['link_to']}")
    return targets
