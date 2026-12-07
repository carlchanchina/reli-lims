"""实验室角色读取商业单据的**有界投影**。

背景：委托受理要引用客户、报价单、销售订单，但实验室内勤/工程师不该为了"能选到报价"
被授予 Sales User（那会连带取得报价、销售订单的写入权）。Frappe 的自定义权限会整体
覆盖原生权限，不能用来"只加一条 read"。因此这里只暴露选择与校验必需的最少字段，
写入、金额明细、其它客户的单据一律不返回。

约定：
  * 仅实验室角色可调用；
  * 返回字段固定，不接受调用方指定字段；
  * 客户按 ERPNext 的「公司限制」（restrict_to_companies + allowed_companies）收敛到当前公司；
  * 报价/销售订单必须锁定公司与客户，只返回已提交且属于该客户与公司的单据；
  * 调用方显式指定的公司必须落在该用户的 Company 级 User Permission 内，读写同口径。
"""
import frappe
from frappe import _

LAB_ROLES = ("Lab Manager", "Lab Engineer", "Lab Reviewer", "System Manager")


def _require_lab():
    if frappe.session.user == "Administrator":
        return
    if not set(LAB_ROLES).intersection(set(frappe.get_roles())):
        frappe.throw(_("没有权限读取商业单据。"), frappe.PermissionError)


def _like(txt):
    return f"%{(txt or '').strip()}%"


def _filters(filters):
    """Link 字段的 filters 从 HTTP 进来是 JSON 字符串，表单内调用是 dict。"""
    if isinstance(filters, str):
        return frappe.parse_json(filters) or {}
    return filters or {}


# 本模块的选择器与委托单都服务于 Test Request，Company User Permission 的
# ``applicable_for`` 要按这个单据判断，不能按 "Company" 判断。
COMPANY_SCOPE_DOCTYPE = "Test Request"


def _company_user_permissions(user=None):
    """当前用户的 User Permission 记录，按 allow doctype 分组（Frappe 原生语义）。"""
    from frappe.core.doctype.user_permission.user_permission import get_user_permissions

    return get_user_permissions(user).get("Company") or []


def _allowed_companies(doctype=COMPANY_SCOPE_DOCTYPE, user=None):
    """用户在目标单据上被允许的公司名单。

    ``get_allowed_docs_for_doctype(permissions, doctype)`` 的 doctype 是**被检查
    单据**：它只保留 ``applicable_for`` 为空或等于该 doctype 的记录。传 "Company"
    会把 ``applicable_for="Test Request"`` 的授权漏掉，既可能越权也可能误拒。

    返回空列表表示未设置 Company 级 User Permission（此时不限制）。
    """
    from frappe.permissions import get_allowed_docs_for_doctype

    return get_allowed_docs_for_doctype(_company_user_permissions(user), doctype)


def _ensure_company_permission(company, doctype=COMPANY_SCOPE_DOCTYPE):
    """显式指定的公司必须落在该用户对目标单据的 Company 级 User Permission 内。

    读取侧已按公司收敛，写入侧同样不能采信调用方给出的任意 ``company``：
    越权公司直接拒绝，而不是静默改写成默认公司。未配置任何 Company 级
    User Permission 时 Frappe 视为不限制，行为不变。

    注意 Frappe 16 的 ``has_user_permission(doc, user)`` 收的是单据对象，
    不能按 ``(doctype, docname)`` 传：传字符串会落到 ``doc.get`` 抛
    ``AttributeError``（而不是像早期版本那样返回 True）。
    """
    if not company or frappe.session.user == "Administrator":
        return
    allowed = _allowed_companies(doctype)
    if allowed and company not in allowed:
        frappe.throw(_("没有权限使用该公司：{0}").format(company), frappe.PermissionError)


def resolve_company(company=None, check_permission=True, doctype=COMPANY_SCOPE_DOCTYPE):
    """本次单据/查询锁定的公司：显式传入优先，其次用户/全局默认，最后唯一公司。

    选择器绝不在"公司未知"时放行跨公司数据；公司确实无法确定时返回 None，
    由调用方按各自语义收敛（客户只留未受限客户，报价/订单返回空集），与
    ``Test Request`` 落库前的默认公司规则保持一致。

    ``check_permission`` 只影响显式传入的分支：客户链接保存时公司由
    ``Web Form Request.doc_values`` 固定，客户账号不参与这条校验。
    """
    if company:
        if check_permission:
            _ensure_company_permission(company, doctype)
        return company
    company = (frappe.defaults.get_user_default("Company")
               or frappe.defaults.get_global_default("company"))
    if company:
        return company
    try:
        companies = frappe.get_list("Company", pluck="name", page_length=2)
    except frappe.PermissionError:
        # 无 Company 读权限的角色不能因为回退查询把选择器整个打挂。
        return None
    return companies[0] if len(companies) == 1 else None


def _company(filters):
    """选择器用的公司解析：filters 里的 company 视为显式传入，走权限门禁。"""
    filters = _filters(filters)
    return resolve_company(filters.get("company"))


@frappe.whitelist()
def default_company():
    """新建委托单时前端要带出的公司：与落库口径完全一致（服务端解析）。

    与同模块其他选择器一致，仅实验室角色可调用，避免把站点默认公司暴露给
    客户/Website User 账号。
    """
    _require_lab()
    return resolve_company() or ""


@frappe.whitelist()
def customer_query(doctype, txt, searchfield, start, page_len, filters):
    """客户选择器：只返回编号与客户名称，并按公司限制收敛。

    ERPNext 16 用 ``restrict_to_companies`` + ``allowed_companies`` 声明
    「该客户只允许在下列公司交易」（未勾选限制的客户对所有公司可用），语义与
    ``erpnext.stock.doctype.company_restriction.get_restriction_criterion`` 一致。
    更早的版本没有这两列（``Allowed To Transact With`` 是内部客户用，不是公司
    限制），此时退回不按公司收敛，避免落到不存在的列上直接 500。
    """
    _require_lab()
    filters = _filters(filters)
    company = _company(filters)
    conditions = []
    params = {"start": int(start or 0), "page_len": int(page_len or 20)}
    if (txt or "").strip():
        conditions.append("(c.name like %(txt)s or c.customer_name like %(txt)s)")
        params["txt"] = _like(txt)
    if frappe.db.has_column("Customer", "restrict_to_companies"):
        restricted = "ifnull(c.restrict_to_companies, 0) = 0"
        if company:
            restricted += (
                " or exists (select 1 from `tabCompany Restriction` cr"
                " where cr.parent = c.name and cr.parenttype = 'Customer'"
                " and cr.parentfield = 'allowed_companies'"
                " and cr.company = %(company)s)"
            )
            params["company"] = company
        conditions.append(f"({restricted})")
    where = f"where {' and '.join(conditions)}" if conditions else ""
    rows = frappe.db.sql(
        f"""select c.name, c.customer_name from `tabCustomer` c
        {where}
        order by c.modified desc
        limit %(start)s, %(page_len)s""",
        params,
        as_dict=True,
    )
    return [[row.name, row.customer_name or row.name] for row in rows]


@frappe.whitelist()
def _fulfillable_exists_sql(alias="q"):
    """SQL predicate: the quotation still has a testing line with quantity left."""
    return f"""exists (
        select 1 from `tabQuotation Item` qi
        where qi.parent = {alias}.name
          and qi.custom_reli_business_type = '检测服务'
          and ifnull(qi.custom_reli_capability, '') != ''
          and ifnull(qi.custom_reli_configuration, '') not in ('', 'null', '{{}}')
          and qi.qty > (select coalesce(sum(soi.qty), 0) from `tabSales Order Item` soi
             join `tabSales Order` so on so.name = soi.parent
             where soi.quotation_item = qi.name and so.docstatus < 2)
    )"""


def quotation_query(doctype, txt, searchfield, start, page_len, filters):
    """报价选择器：已提交、属于该客户/公司，且仍有可履约检测服务行。

    客户来源既可以是原生 ``quotation_to = "Customer"``，也可以是 Frappe CRM
    创建的 ``quotation_to = "CRM Deal"``；后者只读 ``CRM Deal.erpnext_customer``
    这一跳（reli-lims#88），绝不因为 ``quotation_to`` 是 CRM 商机就放行。
    """
    from reli_lims.quotation_origin import (
        CRM_DEAL,
        deal_names_for_customer,
        quotation_customer_map,
    )

    _require_lab()
    filters = _filters(filters)
    customer = filters.get("customer")
    company = _company(filters)
    if not customer or not company:
        return []
    conditions = [
        "q.docstatus = 1",
        "q.quotation_to in ('Customer', 'CRM Deal')",
        "q.company = %(company)s",
    ]
    params = {
        "start": int(start or 0),
        "page_len": int(page_len or 20),
        "company": company,
        "customer": customer,
    }
    deals = deal_names_for_customer(customer)
    if deals:
        params["deals"] = tuple(deals)
        conditions.append(
            "((q.quotation_to = 'Customer' and q.party_name = %(customer)s)"
            f" or (q.quotation_to = '{CRM_DEAL}' and q.party_name in %(deals)s))"
        )
    else:
        conditions.append("(q.quotation_to = 'Customer' and q.party_name = %(customer)s)")
    if (txt or "").strip():
        conditions.append("q.name like %(txt)s")
        params["txt"] = _like(txt)
    conditions.append(_fulfillable_exists_sql("q"))
    rows = frappe.db.sql(
        f"""select q.name, q.transaction_date, q.quotation_to, q.party_name
        from `tabQuotation` q
        where {" and ".join(conditions)}
        order by q.transaction_date desc, q.name desc
        limit %(start)s, %(page_len)s""",
        params,
        as_dict=True,
    )
    customers = quotation_customer_map(rows)
    return [
        [row.name, f"{row.name}｜{row.transaction_date}｜{customers.get(row.name) or row.party_name}"]
        for row in rows
    ]


@frappe.whitelist()
def sales_order_query(doctype, txt, searchfield, start, page_len, filters):
    """销售订单选择器：只返回已提交、且属于该客户/公司的单据编号与日期。"""
    _require_lab()
    filters = _filters(filters)
    customer = filters.get("customer")
    company = _company(filters)
    if not customer or not company:
        return []
    conditions = {"docstatus": 1, "customer": customer, "company": company}
    rows = frappe.get_all(
        "Sales Order",
        filters=conditions,
        or_filters=[["name", "like", _like(txt)]],
        fields=["name", "transaction_date", "customer"],
        order_by="transaction_date desc",
        limit_start=int(start or 0),
        limit_page_length=int(page_len or 20),
    )
    return [[row.name, f"{row.name}｜{row.transaction_date}｜{row.customer}"] for row in rows]


def quotation_facts(name):
    """校验用事实：状态、客户、公司；不读取金额与明细。"""
    return frappe.db.get_value("Quotation", name, ["docstatus", "quotation_to", "party_name", "company"],
                               as_dict=True)


def quotation_detail(name):
    """把报价转成委托时所需的最少字段：行号、数量、能力与技术快照。

    实验室内勤要按报价行生成委托行，绕不开这部分数据；这里只取技术配置与数量，
    不返回价格、折扣、税额等商业信息。
    """
    facts = quotation_facts(name)
    if not facts:
        return None
    items = frappe.get_all(
        "Quotation Item",
        filters={"parent": name},
        fields=["name", "qty", "custom_reli_capability", "custom_reli_configuration"],
        order_by="idx asc",
        limit_page_length=500,
    )
    return {
        "name": name,
        "party_name": facts.party_name,
        "company": facts.company,
        "docstatus": facts.docstatus,
        "quotation_to": facts.quotation_to,
        "items": [dict(row) for row in items],
    }


def quotation_line(name):
    """单条报价行：能力、技术快照与单价（仅服务端校验与快照使用）。"""
    return frappe.db.get_value("Quotation Item", name,
                               ["parent", "qty", "rate", "custom_reli_capability",
                                "custom_reli_configuration"],
                               as_dict=True)


def sales_order_facts(name):
    return frappe.db.get_value("Sales Order", name, ["docstatus", "customer", "company"], as_dict=True)


def quotation_lines(name):
    """销售订单引用了哪些报价单（只读引用字段，不读行明细）。"""
    return frappe.get_all("Sales Order Item", filters={"parent": name},
                          pluck="prevdoc_docname", limit_page_length=500)
