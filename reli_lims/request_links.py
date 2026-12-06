"""DocType Link navigation from Test Request back to its commercial source.

`Test Request` already stores `quotation` / `sales_order`, but a DocType Link
row needs the field on the *linked* doctype, so the commercial documents carry
one read-only index field that points back at the request.

A source document may legitimately own more than one request (split groups,
partial capacity), and a Link field holds a single value. The index therefore
records the first request only and is never overwritten: it is navigation, not
business state. The request itself keeps the authoritative `quotation` /
`sales_order` values.
"""
import frappe

SOURCE_FIELD = "custom_reli_test_request"
# Request field that names the source document, in DocType Link order.
SOURCE_FIELDS = (("Quotation", "quotation"), ("Sales Order", "sales_order"))


def source_field():
    """Read-only index field that upstream commercial documents carry."""
    return {
        "fieldname": SOURCE_FIELD, "label": "关联检测委托", "fieldtype": "Link",
        "options": "Test Request", "read_only": 1, "allow_on_submit": 1,
        "no_copy": 1, "print_hide": 1,
        "description": "上游单据指向首张委托，仅供 DocType Link 导航；同一来源产生多张委托时以委托单为准。",
    }


def source_names(doc):
    """Return `{source doctype: document name}` for a request."""
    return {doctype: doc.get(fieldname) for doctype, fieldname in SOURCE_FIELDS
            if doc.get(fieldname)}


def _has_index(doctype):
    """The field only exists after this app's migrate; skip before that."""
    return bool(frappe.db.has_column(doctype, SOURCE_FIELD))


def sync_sources(doc, previous=None):
    """Index the request on its sources, and drop stale indexes it left behind.

    Never steals an index that already points at another request, and never
    writes when the commercial document is out of reach.
    """
    current = source_names(doc)
    stale = source_names(previous) if previous is not None else {}

    for doctype, name in stale.items():
        if current.get(doctype) == name or not _has_index(doctype):
            continue
        if frappe.db.get_value(doctype, name, SOURCE_FIELD) == doc.name:
            frappe.db.set_value(doctype, name, SOURCE_FIELD, None, update_modified=False)

    for doctype, name in current.items():
        if not _has_index(doctype):
            continue
        if not frappe.db.get_value(doctype, name, SOURCE_FIELD):
            frappe.db.set_value(doctype, name, SOURCE_FIELD, doc.name, update_modified=False)


def after_migrate():
    """Fill the index for requests that predate it; only ever fills blanks."""
    for doctype, fieldname in SOURCE_FIELDS:
        if not frappe.db.has_column(doctype, SOURCE_FIELD):
            continue
        # REQ-{#####} 顺序命名，min(name) 即该来源下的首张委托。
        frappe.db.sql(
            f"""update `tab{doctype}` source
            join (select `{fieldname}` as source_name, min(name) as first_request
                  from `tabTest Request`
                  where ifnull(`{fieldname}`, '') != '' group by `{fieldname}`) first_link
              on first_link.source_name = source.name
            set source.`{SOURCE_FIELD}` = first_link.first_request
            where ifnull(source.`{SOURCE_FIELD}`, '') = ''""")
    frappe.clear_cache()
