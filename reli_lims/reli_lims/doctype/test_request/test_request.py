import frappe
from frappe import _
from reli_lims.i18n import scope_error_message
from frappe.model.document import Document
from frappe.utils import now_datetime

from reli_lims.request_scope import validate_scope
from reli_lims.services.request_files import validate_photos
from reli_lims.validation import require_role


class TestRequest(Document):
    def validate(self):
        from reli_lims.customer_share import (customer_scope_errors, in_customer_save,
                                              prepare_customer_rows)
        customer_links = in_customer_save()
        if customer_links:
            # 客户链接保存：新增样品行没有内部编号，先补号再校验。
            prepare_customer_rows(self)
        # 与选择器共用同一套公司口径（显式 → 用户默认 → 全局默认 → 唯一公司）。
        # 显式传入的公司一律过 Company 级 User Permission 校验，越权直接拒绝，不静默
        # 改写成默认公司。客户链接端点虽是 allow_guest，但持 token 的任意登录用户都能
        # 调，按“路径”豁免会被内部账号借道；客户账号本身没有 Company 权限，
        # 门禁对其天然放行，所以这里不需要按 customer_links 开例外。
        from reli_lims.commercial_access import resolve_company
        self.company = resolve_company(self.company or None)
        if not self.company:
            frappe.throw(_('未能确定公司：站点未设置默认公司或存在多个公司，请先在用户默认值里设置公司后再保存检测委托单。'))
        if self.get('customer') and not self.get('customer_display_name'):
            self.customer_display_name = frappe.db.get_value('Customer', self.customer, 'customer_name')
        try:
            if customer_links:
                # 客户可以先保存未完成草稿，只拦会破坏数据结构的输入。
                errors = customer_scope_errors(self.as_dict())
                if errors:
                    frappe.throw(' '.join(errors))
            else:
                from reli_lims.sales_order_testing import validate_order_draft
                if not validate_order_draft(self):
                    validate_scope(self.as_dict())
        except ValueError as exc:
            frappe.throw(scope_error_message(exc))
        previous = self.get_doc_before_save()
        for key in ('project', 'confirmed_by', 'confirmed_on'):
            if str(self.get(key) or '') != str((previous.get(key) if previous else None) or ''):
                frappe.throw(_('确认记录字段不能直接修改。'))
        if not customer_links:
            # 客户链接读取的客户/公司由 Web Form Request.doc_values 固定，
            # 不能再要求客户具备实验室内部读取权限。
            #
            # 实验室侧不持有 Customer / Company 的 DocPerm：授予它会连带取得销售
            # 单据权限（Sales User 覆盖 60 个单据），属于无关授权。委托单上的客户
            # 与公司是业务事实，这里校验"确实存在"，选择器另走有界投影
            # （reli_lims.commercial_access），不展开客户敏感字段。
            for dt, name in (('Customer', self.customer), ('Company', self.company)):
                if name and not frappe.db.exists(dt, name):
                    frappe.throw(_('委托单引用的{0}不存在。').format(_(dt)))
        if self.get('payer_same_as_customer'):
            self.payer_customer = self.customer
        if self.get('payer_customer') and not customer_links:
            if not frappe.db.exists('Customer', self.payer_customer):
                frappe.throw(_('付款客户不存在。'))
        if self.get('report_same_as_customer'):
            self.report_company = frappe.db.get_value('Customer', self.customer, 'customer_name')
            self.report_address = self.get('applicant_address')
        assignments = self.get('sample_assignments') or []
        for row in self.items:
            row.applicable_sample_codes = ', '.join(pair.sample_code for pair in assignments
                                                    if pair.item_code == row.item_code)
        from reli_lims.request_commercial import validate_commercial_links
        validate_commercial_links(self)
        validate_photos(self)
        from reli_lims.request_confirmation import validate_confirmation
        validate_confirmation(self)

    @frappe.whitelist(methods=['POST'])
    def request_customer_confirmation(self):
        from reli_lims.request_confirmation import await_customer
        await_customer(self)

    @frappe.whitelist(methods=['POST'])
    def share_customer_attachment(self, file_id: str):
        from reli_lims.request_confirmation import share_customer_attachment
        return share_customer_attachment(self, file_id)

    @frappe.whitelist(methods=['POST'])
    def send_customer_fill_link(self, expires_days=7, customer_email=None, note=None):
        from reli_lims.customer_share import send_link
        return send_link(self.name, expires_days=expires_days, customer_email=customer_email, note=note)

    @frappe.whitelist(methods=['POST'])
    def revoke_customer_fill_link(self):
        from reli_lims.customer_share import revoke_link
        return revoke_link(self.name)

    @frappe.whitelist(methods=['POST'])
    def review_customer_fill(self, approve=1, note=None):
        from reli_lims.customer_share import lab_review
        return lab_review(self.name, approve=approve, note=note)

    def before_submit(self):
        require_role('Lab Manager')
        # Lock before side effects; native submit also checks modification/docstatus.
        stored = frappe.db.get_value('Test Request', self.name,
                                     ['docstatus', 'project'], as_dict=True, for_update=True)
        if not stored or stored.docstatus != 0 or stored.project:
            frappe.throw(_('本委托单已经确认，请勿重复确认。'))
        from reli_lims.request_submission import validate_submission
        validate_submission(self, stored)

    def on_submit(self):
        from reli_lims.services.test_request import create_project
        project = create_project(self)
        self.db_set({'project': project, 'confirmed_by': frappe.session.user,
                     'confirmed_on': now_datetime()}, update_modified=False)

    def on_update(self):
        # 标准 DocType Link 需要上游单据持有回指字段；插入与修改都由这里收敛，
        # insert 之后的 on_update 也会跑，不必再挂 after_insert。
        from reli_lims.customer_share import in_customer_save
        if in_customer_save():
            # 客户免登录填写只允许改委托自身，不能触发商务单据的写回。
            return
        from reli_lims.request_links import sync_sources
        sync_sources(self, self.get_doc_before_save())

    def before_update_after_submit(self):
        frappe.throw(_('已确认的检测委托内容不可修改。'))

    def before_cancel(self):
        frappe.throw(_('当前版本不支持取消已确认的检测委托单。'))

    def on_trash(self):
        if self.docstatus:
            frappe.throw(_('已确认的检测委托单不能删除。'))
        # 上游回指字段是测试新增的 Link，必须在 Frappe 的入链检查之前交还，
        # 否则「有来源的草稿」会变成删不掉的数据。
        from reli_lims.request_links import release_sources
        release_sources(self)
