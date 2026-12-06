"""Authorized read access to a source document plus link-label expansion."""
import frappe


def source_document(doctype: str, name: str, output_format: str = 'pdf'):
    """Load a source document after checking read/print (and export for spreadsheets)."""
    doc = frappe.get_doc(doctype, name)
    doc.check_permission('read')
    doc.check_permission('print')
    if output_format == 'xlsx':
        doc.check_permission('export')
    doc.apply_fieldlevel_read_permissions()
    return doc


def label_items(data):
    """Expand linked project/object/method/standard/sample names onto the row dicts."""
    cache = {}
    for row in data.get('items') or []:
        configuration = frappe.parse_json(row['technical_configuration']) if row.get('technical_configuration') else {}
        snapshot = configuration.get('snapshot') or {}
        for field, doctype, display in (('test_project', 'Test Item Catalog', 'project_name'),
                                         ('test_object', 'Test Object', 'object_name'),
                                         ('test_method', 'Test Method', 'method_name'),
                                         ('standard', 'Test Standard', 'full_name')):
            name = row.get(field)
            if not name:
                continue
            snapshot_field = {'test_project': 'project_label', 'test_object': 'test_object_label',
                              'test_method': 'method_label', 'standard': 'standard_label'}[field]
            snapshot_link = 'test_standard' if field == 'standard' else field
            if snapshot.get(snapshot_link) == name and snapshot.get(snapshot_field):
                row[field + '_label'] = snapshot[snapshot_field]
                continue
            key = (doctype, name)
            if key not in cache:
                linked = frappe.get_doc(doctype, name)
                linked.check_permission('read')
                linked.apply_fieldlevel_read_permissions()
                cache[key] = linked.as_dict().get(display) or name
            row[field + '_label'] = cache[key]
    for row in data.get('samples') or []:
        name = row.get('sample')
        if not name:
            continue
        key = ('Sample', name)
        if key not in cache:
            sample = frappe.get_doc('Sample', name)
            sample.check_permission('read')
            cache[key] = sample.as_dict().get('product_name') or name
        # 报告/方案要能认出货，而不是只给内部样品编号。
        row['sample_label'] = f'{name} {cache[key]}' if cache[key] != name else name
    return data
