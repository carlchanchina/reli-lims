"""Column metadata for the three laboratory documents.

Only the column headings stay here: they describe what a document must show, which is
Reli LIMS domain knowledge. The template files, output formats and renderers that used
to live next to this metadata now belong to ``wekona_documents``.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class DocumentColumns:
    key: str
    title: str
    columns: tuple[str, ...]


TEMPLATES = {
    'Quotation': DocumentColumns('quotation', '检测报价单',
                                 ('序号', '检测项目', '单位', '单价', '数量', '金额')),
    'Test Request': DocumentColumns('commission', '检测委托单',
                                    ('序号', '检测项目', '执行标准', '适用样品', '测试条件')),
    'Test Report': DocumentColumns('test_report', '检测报告',
                                   ('序号', '检测项目', '执行标准', '适用样品', '结果', '结论')),
}


def get_columns(doctype: str) -> DocumentColumns:
    spec = TEMPLATES.get(doctype)
    if not spec:
        raise ValueError('不支持的文档类型。')
    return spec
