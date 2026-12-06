"""DocType Link navigation from Test Request back to its commercial source.

`Test Request` already stores `quotation` / `sales_order`, but a DocType Link
row needs the field on the *linked* doctype, so the commercial documents carry
one read-only, hidden index field that points back at a request.

A source document may legitimately own more than one request (split groups,
partial capacity) while the index holds a single value. The index therefore
names the first request that claimed it among those still alive, and hands
itself to the next surviving request when that one goes away: it is navigation,
not business state. The request itself keeps the authoritative `quotation` /
`sales_order` values, and the index never shadows them.

Only `_write()` / `_settle()` (raw SQL) may move the index. It is a normal
column on a normal commercial document, and Frappe writes every column back on
save, so a Quotation opened before a request claimed it would carry a stale
empty value and wipe the index on its next save. `preserve_index()` runs from
`validate` and from `before_update_after_submit` (submitted documents skip
`validate`) on both source doctypes and restores the stored value; the daily
`reconcile()` repairs whatever slips past both, such as `frappe.db.set_value`.

Deleting a draft must stay possible, so `release_sources()` runs from
`on_trash` - before Frappe's own link check - and hands the index on instead of
letting the new Link field block the delete.
"""
import frappe

SOURCE_FIELD = "custom_reli_test_request"
# Request field that names the source document, in DocType Link order.
SOURCE_FIELDS = (("Quotation", "quotation"), ("Sales Order", "sales_order"))
SOURCE_DOCTYPE_FIELDS = dict(SOURCE_FIELDS)


def source_field():
    """Read-only index field that upstream commercial documents carry."""
    return {
        "fieldname": SOURCE_FIELD, "label": "关联检测委托", "fieldtype": "Link",
        "options": "Test Request", "read_only": 1, "allow_on_submit": 1,
        "no_copy": 1, "print_hide": 1, "hidden": 1, "search_index": 1,
        "description": "上游单据指向首张仍存在的委托，仅供 DocType Link 导航；权威来源关系在委托单上。",
    }


def source_names(doc):
    """Return `{source doctype: document name}` for a request."""
    return {doctype: doc.get(fieldname) for doctype, fieldname in SOURCE_FIELDS
            if doc.get(fieldname)}


def _has_index(doctype):
    """The field only exists after this app's migrate; skip before that."""
    return bool(frappe.db.has_column(doctype, SOURCE_FIELD))


def first_request(doctype, name, exclude=None):
    """Earliest surviving request of a source document, in creation order."""
    filters = {SOURCE_DOCTYPE_FIELDS[doctype]: name}
    if exclude:
        filters["name"] = ("!=", exclude)
    rows = frappe.get_all("Test Request", filters=filters, pluck="name",
                          order_by="creation asc", limit=1)
    return rows[0] if rows else None


def _write(doctype, name, value, expected):
    """Compare-and-set the index; `expected` keeps concurrent claims apart."""
    frappe.db.sql(
        f"""update `tab{doctype}` set `{SOURCE_FIELD}`=%s
        where name=%s and ifnull(`{SOURCE_FIELD}`, '')=%s""",
        (value, name, expected or ""))


def _settle(doctype, name, expected, exclude=None):
    """Repoint a source at its earliest surviving request, or clear the index."""
    _write(doctype, name, first_request(doctype, name, exclude), expected)


def preserve_index(doc, method=None):
    """Undo any client-side change to the index during an ordinary save.

    A form loaded before a request claimed its source still carries the old
    (usually empty) value, and `Document.save` writes every column back, so the
    claim would silently disappear. The stored value wins here; real claimants
    go through `_write`, which runs raw SQL and never passes through a hook.

    Registered on both `validate` (draft saves) and `before_update_after_submit`
    (Frappe skips `validate` when a submitted document is saved, yet still
    writes the whole row). Direct writes - `frappe.db.set_value`, imports, raw
    SQL - bypass both and are repaired by the daily `reconcile()`.
    """
    if not _has_index(doc.doctype):
        return
    stored = frappe.db.get_value(doc.doctype, doc.name, SOURCE_FIELD) if doc.name else None
    if (doc.get(SOURCE_FIELD) or None) != (stored or None):
        doc.set(SOURCE_FIELD, stored)


def sync_sources(doc, previous=None):
    """Index the request on its sources, and settle indexes it left behind."""
    current = source_names(doc)
    stale = source_names(previous) if previous is not None else {}

    for doctype, name in stale.items():
        if current.get(doctype) == name or not _has_index(doctype):
            continue
        if frappe.db.get_value(doctype, name, SOURCE_FIELD) == doc.name:
            _settle(doctype, name, doc.name, exclude=doc.name)

    for doctype, name in current.items():
        if not _has_index(doctype):
            continue
        if previous is not None and previous.get(SOURCE_DOCTYPE_FIELDS[doctype]) == name:
            continue  # 来源没变，不再对商务单据发空 UPDATE
        _write(doctype, name, doc.name, expected="")


def release_sources(doc):
    """Hand the upstream index on before the request row disappears.

    Frappe checks incoming Link fields after `on_trash`, so the index has to
    stop pointing here first; otherwise a sourced draft could never be deleted.
    Draft sales-order requests also carry the item-level pointer that the
    generator wrote, which blocks the delete in the same way.
    """
    for doctype, name in source_names(doc).items():
        if not _has_index(doctype):
            continue
        if frappe.db.get_value(doctype, name, SOURCE_FIELD) == doc.name:
            _settle(doctype, name, doc.name, exclude=doc.name)
    if frappe.db.has_column("Sales Order Item", "custom_reli_request"):
        frappe.db.sql("""update `tabSales Order Item` set `custom_reli_request`=NULL
            where `custom_reli_request`=%s""", doc.name)


def reconcile():
    """Backfill blank indexes and repair values left dangling by older deletes.

    Idempotent and cheap enough for a daily run, which is the backstop for
    every write path the save-time guard cannot see (`frappe.db.set_value`,
    import, raw SQL). Deliberately does not clear the cache.
    """
    for doctype, fieldname in SOURCE_FIELDS:
        if not _has_index(doctype):
            continue
        seen = set()
        rows = frappe.get_all("Test Request", filters={fieldname: ("is", "set")},
                              fields=["name", fieldname], order_by="creation asc",
                              limit_page_length=0)
        for row in rows:
            source = row.get(fieldname)
            if source in seen:
                continue
            seen.add(source)
            if frappe.db.get_value(doctype, source, SOURCE_FIELD) == row.get("name"):
                continue  # 已经指向正确，不再每天发一条空 UPDATE
            _write(doctype, source, row.get("name"), expected="")
        # 索引列上不套 ifnull()，否则 search_index 用不上、每天全表扫两遍。
        for row in frappe.db.sql(
                f"""select source.name, source.`{SOURCE_FIELD}`
                from `tab{doctype}` source
                left join `tabTest Request` request on request.name = source.`{SOURCE_FIELD}`
                where source.`{SOURCE_FIELD}` is not null and source.`{SOURCE_FIELD}` != ''
                and request.name is null""",
                as_dict=True):
            _settle(doctype, row.get("name"), row.get(SOURCE_FIELD))


def after_migrate():
    """Reconcile at migrate time, when the field may just have been created."""
    reconcile()
    frappe.clear_cache()
