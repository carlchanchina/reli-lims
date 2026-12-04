import json

import frappe
from frappe import _
from frappe.model.document import Document


def _allow_historical_preview_import():
    conf = getattr(frappe, "conf", None) or {}
    flags = getattr(frappe, "flags", None)
    return bool(
        conf.get("developer_mode")
        and conf.get("reli_lims_allow_historical_preview_import")
        and getattr(flags, "in_cnas_dev_import", False)
    )


class CapabilitySource(Document):
    def validate(self):
        old = self.get_doc_before_save()
        if old:
            fields = ("laboratory", "documents_source_id", "documents_version",
                      "approved_version_name", "approved_payload_hash",
                      "documents_review_status", "structured_json", "source_type",
                      "certificate_no", "source_file_url", "issue_date", "expiry_date")
            if any(self.get(key) != old.get(key) for key in fields):
                frappe.throw(_("来源审核快照不可修改，请使用新的版本化来源 ID。"))

        if self.issue_date and self.expiry_date and self.expiry_date < self.issue_date:
            frappe.throw(_("有效期不能早于签发日期。"))

        if self.documents_review_status != "Approved" and not (
            _allow_historical_preview_import()
            and self.documents_review_status == "Historical Preview"
        ):
            frappe.throw(_("仅允许导入 wekona_documents 中已审核通过的结构化文档。"))

        try:
            payload = json.loads(self.structured_json) if isinstance(self.structured_json, str) else self.structured_json
        except (TypeError, ValueError):
            frappe.throw(_("审核后结构化结果必须是有效 JSON。"))

        if not isinstance(payload, dict):
            frappe.throw(_("审核后结构化结果必须是对象，并包含 items 能力数组。"))

        items = payload.get("items")
        if not isinstance(items, list) or not items:
            frappe.throw(_("审核后结构化结果必须包含非空 items 能力数组。"))

        rows = set()
        for index, item in enumerate(items, start=1):
            if not isinstance(item, dict):
                frappe.throw(_("第 {0} 条能力必须是对象。").format(index))
            if not (item.get("test_method") or item.get("test_method_name")):
                frappe.throw(_("第 {0} 条能力缺少检测项目。").format(index))
            if not (item.get("standard_code") or item.get("test_standard")):
                frappe.throw(_("第 {0} 条能力缺少检测标准。").format(index))

            row = str(item.get("source_row") or index)
            if row in rows:
                frappe.throw(_("来源行标识不能重复。"))
            rows.add(row)
