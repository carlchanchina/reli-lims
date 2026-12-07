"""「最近生成文档」的统一只读入口（reli-lims#72）。

报价单 / 检测委托单 / 检测报告表单上的「最近生成文档」区块，过去直接调
``wekona_documents.studio.api.latest_output``。问题有两个：

1. **查错了存储**：实际产出由 suite 的 Document Studio 写进 ``DS Generation``
   （DEV 上 11 条，Quotation 3 / Test Request 8），而 ``Generated Document``
   里只有解析类产出，所以区块永远为空。
2. **没权限就抛错**：``latest_output`` 先 ``require_source_read`` 再
   ``frappe.get_list("Generated Document")``，没有该 DocType 读权限的账号
   （如 Lab Manager）会拿到 ``PermissionError``，前端弹出红色错误。

这里给 reli_lims 自己的入口：先校验源单据读权限，再依次看 ``DS Generation``
与 ``Generated Document``，按时间取较新的一条。任何一步读不到——
DocType 不存在、单据不存在、没有权限、查询报错——一律返回 ``{}``：
「没有产出」与「无权看产出」对界面是同一个结果，都不该变成报错。

只读，不放宽任何 DocPerm，也不改 wekona_documents / suite 的源码。
"""

import frappe

SOURCE_DOCTYPES = ("Quotation", "Test Request", "Test Report")
DS_GENERATION = "DS Generation"
GENERATED_DOCUMENT = "Generated Document"
DS_READY_STATES = ("ready",)
# 渲染失败/渲染中/草稿的产出不是「已生成的文档」，不能回显给业务用户。
GENERATED_READY_STATES = ("Generated",)


def _exists(doctype, name):
    try:
        return bool(frappe.db.exists(doctype, name))
    except Exception:
        return False


def _doctype_exists(doctype):
    return _exists("DocType", doctype)


def _may_read(doctype, name=None):
    try:
        return bool(frappe.has_permission(doctype, "read", doc=name))
    except Exception:
        return False


def _rows(doctype, filters, fields, order_by="creation desc"):
    """取一条候选记录；权限、字段或排序不成立时返回空列表，不向上抛。"""
    try:
        return frappe.get_all(doctype, filters=filters, fields=fields,
                              order_by=order_by, limit=1) or []
    except Exception:
        return []


def _when(row):
    return str(row.get("creation") or row.get("generated_on") or "")


def _from_ds_generation(source_doctype, source_name):
    if not _doctype_exists(DS_GENERATION) or not _may_read(DS_GENERATION):
        return {}
    fields = ["name", "title", "output_file", "output_type", "creation"]
    rows = _rows(DS_GENERATION,
                 {"source_doctype": source_doctype, "source_name": source_name,
                  "state": ["in", list(DS_READY_STATES)]},
                 fields)
    if not rows:
        return {}
    row = rows[0]
    output_file = row.get("output_file") or ""
    return {
        "title": row.get("title") or "",
        "generation": row.get("name") or "",
        "output_type": row.get("output_type") or "",
        "file_name": "",
        "file_url": "",
        "drive_route": f"/drive/f/{output_file}" if output_file else "",
        "when": _when(row),
        "source": DS_GENERATION,
    }


def _from_generated_document(source_doctype, source_name):
    if not _doctype_exists(GENERATED_DOCUMENT) or not _may_read(GENERATED_DOCUMENT):
        return {}
    fields = ["name", "title", "output_file", "output_type", "creation", "generated_on"]
    rows = _rows(GENERATED_DOCUMENT,
                 {"source_doctype": source_doctype, "source_name": source_name,
                  "status": ["in", list(GENERATED_READY_STATES)]},
                 fields)
    if not rows:
        return {}
    row = rows[0]
    output_file = row.get("output_file") or ""
    return {
        "title": row.get("title") or "",
        "generation": row.get("name") or "",
        "output_type": row.get("output_type") or "",
        "file_name": "",
        "file_url": output_file,
        "drive_route": "",
        "when": _when(row),
        "source": GENERATED_DOCUMENT,
    }


def newest(*candidates):
    """在若干候选里挑 when 最新的一条；空候选全部丢弃。"""
    live = [row for row in candidates if row]
    if not live:
        return {}
    return max(live, key=lambda row: str(row.get("when") or ""))


@frappe.whitelist()
def latest(source_doctype=None, source_name=None):
    """返回该单据最近一次生成的文档；读不到就返回 {}（调用方据此隐藏区块）。"""
    if source_doctype not in SOURCE_DOCTYPES or not source_name:
        return {}
    if not _exists(source_doctype, source_name):
        return {}
    if not _may_read(source_doctype, source_name):
        return {}

    return newest(
        _from_ds_generation(source_doctype, source_name),
        _from_generated_document(source_doctype, source_name),
    )
