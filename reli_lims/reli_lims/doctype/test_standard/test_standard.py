from frappe.model.document import Document

from reli_lims import standard_interpretation


class TestStandard(Document):
    def validate(self):
        self.full_name = f"{self.standard_code}:{self.version} — {self.title}"
        # 只读指针：三项要么全空、要么齐全且 hash 合法；回写统一走 attach_reference。
        standard_interpretation.validate_reference(self)
