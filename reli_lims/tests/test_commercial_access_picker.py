"""商业选择器在真实站点上的回归（CT104 `bench run-tests` 执行）。

离线单测用 stub 断言 SQL 形状，但无法证明字段真实存在。``Customer`` 没有
``company`` 列；公司维度是 ERPNext 16 的 ``restrict_to_companies`` +
``allowed_companies``。这里建真实客户再调用选择器，把"能不能用、有没有越界"
落到站点上验证。
"""
import uuid

import frappe
from frappe.tests import IntegrationTestCase

from reli_lims import commercial_access


class TestCommercialAccessPicker(IntegrationTestCase):
    def setUp(self):
        super().setUp()
        self.token = uuid.uuid4().hex[:8]
        self.group = frappe.get_doc(
            dict(doctype="Customer Group", customer_group_name=f"选择器分组 {self.token}",
                 parent_customer_group="All Customer Groups", is_group=0)
        ).insert()
        self.customer = frappe.get_doc(
            dict(doctype="Customer", customer_name=f"选择器客户 {self.token}",
                 customer_type="Company", customer_group=self.group.name,
                 territory="All Territories")
        ).insert()

    def pick(self, token, company):
        return commercial_access.customer_query("Customer", token, "name", 0, 20,
                                               {"company": company})

    def ensure_companies(self, count=2):
        """CT104 往往只有一家公司；按 ``test_quotation_origin`` 的先例自建。"""
        companies = frappe.get_all("Company", pluck="name", limit_page_length=count)
        while len(companies) < count:
            token = uuid.uuid4().hex[:6]
            companies.append(
                frappe.get_doc(
                    dict(doctype="Company", company_name=f"选择器验收公司 {token}",
                         abbr=f"P{token[:4]}".upper(), default_currency="USD",
                         country="United States", chart_of_accounts="Standard")
                ).insert().name
            )
        return companies[:count]

    def test_customer_picker_ignores_unknown_company_and_returns_rows(self):
        """按不存在的公司过滤时不能 500；未受限客户对所有公司可用。"""
        rows = self.pick(self.token, "不存在的公司")
        self.assertIn([self.customer.name, self.customer.customer_name], rows)

    def test_restricted_customer_is_hidden_from_other_companies(self):
        """勾选「限制公司」的客户只能在自己被允许的公司里选到。"""
        if not frappe.db.has_column("Customer", "restrict_to_companies"):
            self.skipTest("当前 ERPNext 版本没有公司限制字段")
        home, other = self.ensure_companies(2)
        restricted = frappe.get_doc(
            dict(doctype="Customer", customer_name=f"受限客户 {self.token}",
                 customer_type="Company", customer_group=self.group.name,
                 territory="All Territories", restrict_to_companies=1,
                 allowed_companies=[dict(company=home)])
        ).insert()

        visible_home = {row[0] for row in self.pick(self.token, home)}
        visible_other = {row[0] for row in self.pick(self.token, other)}
        self.assertIn(restricted.name, visible_home)
        self.assertNotIn(restricted.name, visible_other)

    def test_order_picker_returns_empty_without_customer_without_error(self):
        self.assertEqual(
            commercial_access.sales_order_query(
                "Sales Order", None, "name", 0, 20, {"company": "不存在的公司"}
            ),
            [],
        )

    def test_validate_rejects_cross_company_for_lab_user(self):
        """写入路径：``TestRequest.validate`` 必须拒绝越权公司（不只选择器）。

        ``validate`` 先解析公司再校验其他内容，因此只建一张空单、只调 validate
        就能验证门禁接线；不需要站点里有可用的样品/项目数据。
        """
        home, other = self.ensure_companies(2)
        user = f"picker-write-{self.token}@example.com"
        frappe.get_doc(dict(doctype="User", email=user, first_name="Picker Write",
                            send_welcome_email=0, user_type="Website User")
                       ).insert(ignore_permissions=True)
        permission = frappe.get_doc(dict(doctype="User Permission", user=user,
                                         allow="Company", for_value=home,
                                         applicable_for="Test Request")
                                    ).insert(ignore_permissions=True)
        try:
            frappe.clear_cache(user=user)
            frappe.set_user(user)
            doc = frappe.get_doc(dict(doctype="Test Request", company=other))
            with self.assertRaises(frappe.PermissionError):
                doc.validate()
        finally:
            frappe.set_user("Administrator")
            frappe.delete_doc("User Permission", permission.name,
                              ignore_permissions=True, force=True)
            frappe.delete_doc("User", user, ignore_permissions=True, force=True)

    def test_company_gate_requires_user_permission_for_real_user(self):
        """非 Administrator 显式传入越权公司时必须被拒（走真实 User Permission）。

        用例带 ``applicable_for="Test Request"``，专门覆盖 ``get_allowed_docs_for_doctype``
        的 doctype 语义：传 "Company" 会漏掉这条授权。

        离线单测只能证明门禁逻辑；Frappe 16 的 ``has_user_permission`` 收单据
        对象，签名用错会永远放行，所以这里在真实站点上落一条 Company 级
        User Permission 再断言越权被拒。
        """
        home, other = self.ensure_companies(2)
        user = f"picker-gate-{self.token}@example.com"
        frappe.get_doc(dict(doctype="User", email=user, first_name="Picker Gate",
                            send_welcome_email=0, user_type="Website User")
                       ).insert(ignore_permissions=True)
        # applicable_for 必须按「被检查单据」生效：这里限制成 Test Request，
        # 与 commercial_access.COMPANY_SCOPE_DOCTYPE 对齐。
        permission = frappe.get_doc(dict(doctype="User Permission", user=user,
                                         allow="Company", for_value=home,
                                         applicable_for="Test Request")
                                    ).insert(ignore_permissions=True)
        try:
            frappe.clear_cache(user=user)
            frappe.set_user(user)
            self.assertEqual(commercial_access.resolve_company(home), home)
            with self.assertRaises(frappe.PermissionError):
                commercial_access.resolve_company(other)
        finally:
            frappe.set_user("Administrator")
            frappe.delete_doc("User Permission", permission.name,
                              ignore_permissions=True, force=True)
            frappe.delete_doc("User", user, ignore_permissions=True, force=True)
