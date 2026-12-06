"""DocType Link navigation from Test Request back to its commercial source.

`Test Request` already stores `quotation` / `sales_order`, but a DocType Link
row needs the field on the *linked* doctype, so the commercial documents carry
one read-only, hidden index field that points back at a request.

A source document may legitimately own more than one request (split groups,
partial capacity) while the index holds a single value. The index therefore
always names the earliest *surviving* request of that source: it is navigation,
not business state. The request itself keeps the authoritative `quotation` /
`sales_order` values, and the index never shadows them.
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
        if _has_index(doctype):
            _write(doctype, name, doc.name, expected="")


def after_delete(doc):
    """Only drafts are deletable; never let a source point at a deleted row."""
    for doctype, name in source_names(doc).items():
        if not _has_index(doctype):
            continue
        if frappe.db.get_value(doctype, name, SOURCE_FIELD) == doc.name:
            _settle(doctype, name, doc.name)


def after_migrate():
    """Backfill the index and repair values left dangling by older deletes."""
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
            _write(doctype, source, row.get("name"), expected="")
        for row in frappe.db.sql(
                f"""select source.name, source.`{SOURCE_FIELD}`
                from `tab{doctype}` source
                left join `tabTest Request` request on request.name = source.`{SOURCE_FIELD}`
                where ifnull(source.`{SOURCE_FIELD}`, '') != '' and request.name is null""",
                as_dict=True):
            _settle(doctype, row.get("name"), row.get(SOURCE_FIELD))
    frappe.clear_cache()
