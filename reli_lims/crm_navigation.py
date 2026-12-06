"""Framework-free navigation rules for the Frappe CRM single-page app.

Desk links to CRM Deal / CRM Lead / CRM Organization / Opportunity open native
forms, which this workbench no longer uses. All routes here are site-relative
so nothing depends on a deployed host name. The same rules drive the Workspace
definition and the Quotation form button.

Frappe ``Workspace Link`` supports only DocType / Page / Report and has no
``url`` field, so CRM card links are removed instead of rewritten. CRM entries
live in Workspace ``shortcuts``, which do support ``type="URL"``.
"""
import json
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


def is_crm_doctype_row(row):
    """True when a Workspace link/shortcut would open a Desk CRM form."""
    source_type = row.get("link_type") or row.get("type")
    return source_type == "DocType" and row.get("link_to") in CRM_LIST_SEGMENTS


def is_crm_url_row(row):
    """True when a shortcut already points at the FCRM single-page app."""
    return row.get("type") == "URL" and str(row.get("url", "")).startswith(f"{CRM_ROOT}/")


def merge_crm_shortcuts(current, canonical):
    """Replace CRM entries with the canonical rows without duplicating them.

    ``canonical`` maps label -> shortcut row. Any CRM entry already in the
    workspace (Desk DocType row or an older ``/crm/...`` URL row) is replaced by
    the canonical row carrying the same label, and CRM entries whose label is no
    longer canonical are dropped. That keeps the operation idempotent and also
    collapses historical duplicates left by earlier migrate runs.
    """
    merged = []
    seen = set()
    for row in current or []:
        label = row.get("label")
        if is_crm_doctype_row(row) or is_crm_url_row(row):
            if label not in canonical:
                continue
            if label in seen:
                continue
            merged.append(deepcopy(canonical[label]))
            seen.add(label)
        else:
            merged.append(row)
    for label, row in canonical.items():
        if label not in seen:
            merged.append(deepcopy(row))
    return merged


def prune_empty_cards(rows):
    """Drop Card Break headers that no longer own any Link row."""
    kept = []
    index = 0
    while index < len(rows):
        row = rows[index]
        if row.get("type") != "Card Break":
            kept.append(row)
            index += 1
            continue
        cursor = index + 1
        while cursor < len(rows) and rows[cursor].get("type") not in ("Link", "Card Break"):
            cursor += 1
        if cursor < len(rows) and rows[cursor].get("type") == "Link":
            kept.append(row)
            index += 1
        else:
            index = cursor
    return kept


def prune_content_blocks(content, shortcut_labels, card_labels):
    """Compact Workspace content JSON, dropping blocks without a target."""
    blocks = []
    for block in json.loads(content or "[]"):
        if block.get("type") == "shortcut" and block.get("data", {}).get("shortcut_name") not in shortcut_labels:
            continue
        if block.get("type") == "card" and block.get("data", {}).get("card_name") not in card_labels:
            continue
        blocks.append(block)
    return json.dumps(blocks, ensure_ascii=False, separators=(",", ":"))


def add_missing_shortcut_blocks(content, labels, col=4):
    """Append a shortcut block for every label that has none yet.

    ``prune_content_blocks`` only removes blocks, so a newly added canonical
    shortcut (for example 打开 CRM) would stay invisible on sites whose stored
    content predates the change. Admin edits to existing blocks are preserved.
    """
    blocks = json.loads(content or "[]")
    present = {block.get("data", {}).get("shortcut_name")
               for block in blocks if block.get("type") == "shortcut"}
    for index, label in enumerate(sorted(set(labels) - present)):
        blocks.append({"id": f"auto-shortcut-{index}", "type": "shortcut",
                       "data": {"shortcut_name": label, "col": col}})
    return json.dumps(blocks, ensure_ascii=False, separators=(",", ":"))


def convert_workspace(definition):
    """Return a Workspace definition with no Desk CRM entries.

    Card links are removed (Workspace Link cannot hold URLs); shortcuts become
    URL shortcuts. Non-CRM links and shortcuts keep their labels and ordering,
    and content blocks pointing at removed entries are dropped.
    """
    result = deepcopy(definition)
    links = [row for row in result.get("links") or [] if not is_crm_doctype_row(row)]
    result["links"] = prune_empty_cards(links)

    shortcuts = []
    for row in result.get("shortcuts") or []:
        if is_crm_doctype_row(row):
            doctype = row["link_to"]
            row = dict(row)
            row.pop("link_to", None)
            row.pop("link_type", None)
            row.pop("doc_view", None)
            row["type"] = "URL"
            row["url"] = list_route(doctype)
        shortcuts.append(row)
    result["shortcuts"] = shortcuts

    shortcut_labels = {row.get("label") for row in shortcuts}
    card_labels = {row.get("label") for row in result["links"] if row.get("type") == "Card Break"}
    result["content"] = prune_content_blocks(result.get("content"), shortcut_labels, card_labels)
    return result


def desk_crm_targets(definition):
    """CRM entries that would still open a Desk form; empty when converted."""
    targets = []
    for section in ("links", "shortcuts"):
        for row in definition.get(section) or []:
            if is_crm_doctype_row(row):
                targets.append(f"{section}:{row.get('label')}:{row['link_to']}")
    return targets
