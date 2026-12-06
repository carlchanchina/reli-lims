"""Build the flat render context for a laboratory document."""
from .mapping import commission, quotation, test_report
from .sources import label_items, source_document


def build_context(doc):
    data = doc.as_dict()
    if doc.doctype == 'Quotation':
        return quotation.build_context(data)
    if doc.doctype == 'Test Request':
        return commission.build_context(label_items(data))
    program = source_document('Test Program', data.get('test_program'))
    return test_report.build_context(data, label_items(program.as_dict()))
