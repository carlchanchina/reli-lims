"""商业选择器在真实站点上的回归（CT104 `bench run-tests` 执行）。

离线单测用 stub 断言 SQL 形状，但无法证明字段真实存在。``Customer`` 是 ERPNext
全局主数据，没有 ``company`` 列；一旦选择器按公司过滤，就会落到不存在的列上
直接报错。这里建一个真实客户再调用选择器，把"能不能用"落到站点上验证。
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

    def test_customer_picker_ignores_unknown_company_and_returns_rows(self):
        """"company" 不是 Customer 的字段，传了也必须被忽略而不是 500。"""
        rows = commercial_access.customer_query(
            "Customer", self.token, "name", 0, 20, {"company": "不存在的公司"}
        )
        self.assertIn([self.customer.name, self.customer.customer_name], rows)

    def test_order_picker_returns_empty_without_customer_without_error(self):
        self.assertEqual(
            commercial_access.sales_order_query(
                "Sales Order", None, "name", 0, 20, {"company": "不存在的公司"}
            ),
            [],
        )
