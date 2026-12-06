"""检测大纲 AI 助手的确定性 Tool API 与草稿门禁（#37）。

这一层回答两类问题，且只回答这两类：

1. **证据是什么** —— 委托单上下文、能力/设备匹配、历史案例。全部确定性、只读，
   失败返回 `{ok: false, message}`，不抛 500。
2. **能不能过门禁** —— 规则审核清单与受控草稿写入。审核结论是**规则**，不是模型判断；
   同一份输入永远得到同一份清单，否则「AI 说可以」就没法被复核。

边界（与 #36 的分工，写死在 equipment_spec 的契约里）：
- `equipment_spec.coverage()` 只回答「这台设备能否覆盖这些要求」，且要求 rows 来自同一台设备；
  **跨设备聚合由本模块负责**（每个要求可能落在不同设备上，拼起来才有意义）。
- 校准否决也由本模块强制：`unknown / expired` 一律不进 exact。

安全边界：
- 不写提示词、不调用模型；`ai_model` 只是调用方自报的追溯字段。
- 只读 API 不依赖 DocPerm：受限 AI 账号**不应该**拥有整表读权限，所以这里按字段白名单
  读（`ignore_permissions` 读白名单 DocType），读不到的东西不返回，而不是"有权限就能读全库"。
- 唯一写口 `create_or_update_test_program_draft()` 只写 Draft 与追溯字段，任何状态推进都由
  人工（Lab Manager）在 Desk 里完成。
"""
import re

import frappe

from . import equipment_spec, parameter_dictionary

AI_ROLE = "LIMS AI Assistant"
DRAFT = "Draft"
PROGRAM = "Test Program"
REQUEST = "Test Request"

BLOCKING = "block"
WARNING = "warn"
INFO = "info"

# 风险码是契约：Agent 侧要按码做分支，改码名等于改对外接口。
CODE_CNAS_SCOPE = "cnas_scope_exceeded"
CODE_EQUIPMENT_GAP = "equipment_spec_gap"
CODE_CALIBRATION_EXPIRED = "calibration_expired"
CODE_PARAMETER_CONFLICT = "parameter_conflict"
CODE_REQUIRED_MISSING = "required_missing"
CODE_EVIDENCE_MISSING = "standard_evidence_missing"
CODE_CAPABILITY_PROBABLE = "capability_probable"
CODE_CALIBRATION_UNKNOWN = "calibration_unknown"
CODE_CONDITION_UNPARSED = "condition_unparsed"
CODE_MATCH_EXACT = "match_exact"

RISK_CODES = {
    CODE_CNAS_SCOPE: (BLOCKING, "超出 CNAS/CMA 认可能力范围"),
    CODE_EQUIPMENT_GAP: (BLOCKING, "超出设备物理规格"),
    CODE_CALIBRATION_EXPIRED: (BLOCKING, "设备校准已过期"),
    CODE_PARAMETER_CONFLICT: (BLOCKING, "检测参数互相冲突"),
    CODE_REQUIRED_MISSING: (BLOCKING, "草稿必填内容缺失"),
    CODE_EVIDENCE_MISSING: (BLOCKING, "缺少标准解读证据引用"),
    CODE_CAPABILITY_PROBABLE: (WARNING, "能力仅能判定为可能满足"),
    CODE_CALIBRATION_UNKNOWN: (WARNING, "设备校准状态未知"),
    CODE_CONDITION_UNPARSED: (INFO, "检测条件文本未能完整解析为参数"),
    CODE_MATCH_EXACT: (INFO, "能力与设备均确认覆盖"),
}

# 只读白名单：受限账号能看到的全部业务字段。加字段要连同测试一起改。
REQUEST_FIELDS = (
    "name", "title", "request_date", "delivery_date", "customer", "company", "project",
    "business_stage", "result_judgment", "judgment_basis", "subcontract_consent",
    "report_requirements", "report_language", "fixture_required", "fixture_provider",
    "test_flow_notes", "method_choice_consent", "sample_summary", "test_summary", "notes",
    "responsible_engineer", "customer_confirmation_notes", "engineering_review_notes",
)
REQUEST_SAMPLE_FIELDS = (
    "sample_code", "customer_sample_code", "product_name", "model", "serial_no", "quantity",
    "dimensions", "weight_kg", "notes",
)
REQUEST_ITEM_FIELDS = (
    "item_code", "test_project", "test_object", "standard", "test_condition", "capability",
    "technical_configuration", "applicable_sample_codes", "notes",
)
STANDARD_FIELDS = (
    "name", "standard_code", "version", "status", "effective_date", "full_name",
    "interpretation_document", "interpretation_version", "interpretation_hash",
)
PROGRAM_FIELDS = (
    "name", "title", "project", "customer", "test_request", "status",
    "ai_generated", "ai_agent", "ai_generated_on", "ai_blocking_count",
)

# 「-55℃」「85 %RH」「2天」这类片段；只用来给冲突检测补充证据，解析不出不阻断。
_TOKENS = re.compile(r"[-+]?\d+(?:\.\d+)?\s*(?:%RH|%|℃|°C|°F|K|kPa|Pa|h|小时|天|min|分钟|s|Hz|kHz|MHz|G|g|kg|t|mm|cm|m|N|kN|kgf)\b", re.IGNORECASE)


def _fail(message, **extra):
    payload = {"ok": False, "message": message}
    payload.update(extra)
    return payload


# --------------------------------------------------------------------- permissions


def _roles(user=None):
    return set(frappe.get_roles(user)) if user else set(frappe.get_roles())


def _is_ai_user(user=None):
    user = user or frappe.session.user
    return user != "Guest" and AI_ROLE in _roles(user)


def require_ai_reader():
    """受限 AI 账号或管理员可读。Guest 与无关角色一律拒绝。"""
    user = frappe.session.user
    if user == "Guest":
        raise frappe.PermissionError("FORBIDDEN")
    if user == "Administrator" or "System Manager" in _roles(user):
        return
    if AI_ROLE not in _roles(user):
        raise frappe.PermissionError("FORBIDDEN")


def require_ai_writer():
    """写口与只读口同一个角色：AI 账号只有「写草稿」这一项额外能力，没有第二套角色。"""
    require_ai_reader()


# --------------------------------------------------------------------- 读取


def _get(name, doctype):
    """按白名单读一张单据；不存在返回 None，不做权限检查。"""
    if not name or not isinstance(name, str):
        return None
    if not frappe.db.exists(doctype, name):
        return None
    return frappe.get_doc(doctype, name)


def _standard_reference(standard_name):
    """标准解读指针的三项状态：complete 为 True 才算有证据。"""
    values = frappe.db.get_value("Test Standard", standard_name, list(STANDARD_FIELDS), as_dict=True) or {}
    document = str(values.get("interpretation_document") or "")
    version = str(values.get("interpretation_version") or "")
    digest = str(values.get("interpretation_hash") or "")
    return {
        "document": document or None,
        "version": version or None,
        "hash": digest or None,
        "complete": bool(document and version and digest),
        "standard_code": values.get("standard_code"),
        "standard_version": values.get("version"),
        "standard_status": values.get("status"),
        "effective_date": str(values.get("effective_date") or "") or None,
    }


def _condition_requirements(configuration):
    """从 technical_configuration.conditions 抽参数需求。

    key 是能力模板里的键（可能是 ``temperature`` 也可能是「温度」），统一走
    parameter_dictionary 归一；归一不出的一律跳过——脏键不能变成「设备不满足」的结论。
    """
    if isinstance(configuration, str):
        try:
            configuration = frappe.parse_json(configuration)
        except (ValueError, TypeError):
            return []
    if not isinstance(configuration, dict):
        return []
    conditions = configuration.get("conditions")
    if not isinstance(conditions, dict):
        return []
    requirements = []
    for key, value in conditions.items():
        parameter_key = parameter_dictionary.normalize_key(str(key))
        if not parameter_key:
            continue
        number = _number(value)
        if number is None:
            continue
        requirements.append({
            "parameter_key": parameter_key,
            "value": number,
            "unit": parameter_dictionary.PARAMETERS[parameter_key]["canonical_unit"],
            "source": "technical_configuration",
            "source_key": str(key),
        })
    return requirements


def _number(value):
    if isinstance(value, bool) or value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def _text_requirements(text):
    """从自由文本抽参数需求（宽松解析，只作补充证据）。"""
    if not isinstance(text, str) or not text.strip():
        return [], []
    found, unparsed = [], []
    for token in _TOKENS.findall(text):
        parsed = parameter_dictionary.parse_quantity(token)
        if not parsed or parsed.get("key") not in parameter_dictionary.PARAMETERS:
            unparsed.append(token.strip())
            continue
        found.append({
            "parameter_key": parsed["key"],
            "value": parsed["value"],
            "unit": parsed.get("unit"),
            "source": "test_condition",
            "source_key": token.strip(),
        })
    return found, unparsed


def _request_items(doc):
    items = []
    for row in doc.get("items") or []:
        configuration = row.get("technical_configuration")
        requirements = _condition_requirements(configuration)
        text_requirements, unparsed = _text_requirements(row.get("test_condition"))
        items.append({
            "source_request_item": row.get("name"),
            "item_code": row.get("item_code"),
            "test_project": row.get("test_project"),
            "test_object": row.get("test_object"),
            "standard": row.get("standard"),
            "capability": row.get("capability"),
            "test_condition": row.get("test_condition"),
            "applicable_sample_codes": row.get("applicable_sample_codes"),
            "notes": row.get("notes"),
            "requirements": requirements or text_requirements,
            "condition_unparsed": unparsed,
            "configuration": configuration,
        })
    return items


def get_test_request_context(test_request):
    """读一张委托单的确定性上下文：委托信息、样品、项目与标准指针、下游单据。"""
    require_ai_reader()
    doc = _get(test_request, REQUEST)
    if doc is None:
        return _fail(f"检测委托单不存在：{test_request}")

    samples = [
        {field: row.get(field) for field in REQUEST_SAMPLE_FIELDS}
        for row in (doc.get("samples") or [])
    ]
    items = _request_items(doc)
    standards = {}
    for item in items:
        name = item.get("standard")
        if name and name not in standards:
            standards[name] = _standard_reference(name)
    programs = frappe.get_all(
        PROGRAM, filters={"test_request": doc.name}, fields=list(PROGRAM_FIELDS),
        order_by="creation asc", limit_page_length=50,
    )
    reports = frappe.get_all(
        "Test Report", filters={"test_request": doc.name},
        fields=["name", "status", "version", "issued_date", "test_program"],
        order_by="creation asc", limit_page_length=50,
    )
    return {
        "ok": True,
        "test_request": doc.name,
        "context": {field: doc.get(field) for field in REQUEST_FIELDS},
        "samples": samples,
        "items": items,
        "standards": standards,
        "downstream": {"test_programs": programs, "test_reports": reports},
        "dictionary_version": parameter_dictionary.DICTIONARY_VERSION,
    }


# --------------------------------------------------------------------- 匹配


def _capability_state(capability):
    """能力能否作为「可受理」证据。返回 (state, reason)。"""
    if capability.get("demo_only"):
        return "ineligible", "demo_only"
    if capability.get("status") != "已发布" or not capability.get("published"):
        return "ineligible", "not_published"
    if not capability.get("reviewed_by"):
        return "ineligible", "not_reviewed"
    if capability.get("accreditation_type") in {"CNAS", "CMA"}:
        if not capability.get("certificate_no") or not capability.get("scope_effective_date"):
            return "ineligible", "missing_accreditation_evidence"
    return "eligible", None


def _expired(capability, today=None):
    """认可范围到期日：缺日期按「未过期但未知」处理，交给证据规则去拦。"""
    source = capability.get("source")
    if not source:
        return False
    expiry = frappe.db.get_value("Capability Source", source, "expiry_date")
    if not expiry:
        return False
    import datetime

    return expiry < (today or datetime.date.today())


def _asset_specs(asset):
    doc = _get(asset, "Asset")
    if doc is None:
        return None
    return doc


def _candidate_assets(laboratory):
    """实验室下的设备。按品类过滤暂无依据，因此取全部设备但要逐台判规格。"""
    if not laboratory:
        return []
    return frappe.get_all(
        "Asset", filters={"custom_reli_laboratory": laboratory},
        fields=["name", "asset_name", "custom_reli_category", "custom_reli_calibration_until"],
        limit_page_length=200,
    )


def _match_asset(asset_row, requirements):
    """单台设备的匹配结果：coverage + 校准否决。"""
    doc = _asset_specs(asset_row.get("name"))
    rows = doc.get("custom_reli_specs") or [] if doc is not None else []
    results = equipment_spec.coverage(rows, requirements) if requirements else []
    calibration = equipment_spec.calibration_status(
        asset_row.get("custom_reli_calibration_until"))

    match_type = "exact"
    gaps = []
    for result in results:
        if result["match_type"] == "out_of_scope":
            match_type = "out_of_scope"
        elif result["match_type"] == "probable" and match_type != "out_of_scope":
            match_type = "probable"
        gaps.extend(result.get("gaps") or [])

    # 校准否决：过期不能算 exact；未知只能 probable——「没填日期」不等于「校准有效」。
    if calibration == "expired":
        match_type, gaps = "out_of_scope", gaps + [{"reason": "calibration_expired"}]
    elif calibration in ("unknown", "expiring_soon") and match_type == "exact":
        match_type = "probable"

    return {
        "asset": asset_row.get("name"),
        "asset_name": asset_row.get("asset_name"),
        "category": asset_row.get("custom_reli_category"),
        "calibration_status": calibration,
        "calibration_until": str(asset_row.get("custom_reli_calibration_until") or "") or None,
        "match_type": match_type,
        "requirements": results,
        "gaps": gaps,
        # 指纹用于审核留痕：同一物理量程换了单位应给出同一指纹（#36 单测钉住）。
        "spec_fingerprint": _fingerprint(rows),
    }


def _fingerprint(rows):
    try:
        return equipment_spec.fingerprint(rows)
    except (ValueError, TypeError):
        return None


_RANK = {"exact": 0, "probable": 1, "out_of_scope": 2}


def _worst(types):
    if not types:
        return "out_of_scope"
    return max(types, key=lambda value: _RANK.get(value, 3))


def match_laboratory_capabilities_and_equipment(test_request=None, requirements=None,
                                                laboratory=None, standard=None,
                                                include_out_of_scope=True):
    """按标准/项目/参数匹配能力与设备，输出 exact / probable / out_of_scope 与缺口。

    聚合口径（本模块的职责，equipment_spec 不代劳）：
    - 每个要求可以落在**不同**设备上，所以先按能力聚合它所在实验室的全部设备；
    - 只有全部要求 exact 且校准有效，能力才 exact；
    - 任一要求 out_of_scope 即 out_of_scope，并带出该要求的缺口。
    """
    require_ai_reader()
    explicit = _explicit_requirements(requirements)
    if explicit is not None and not explicit:
        return _fail("requirements 不是有效的需求列表")

    items = []
    if test_request:
        doc = _get(test_request, REQUEST)
        if doc is None:
            return _fail(f"检测委托单不存在：{test_request}")
        items = _request_items(doc)
        if not items:
            return _fail(f"检测委托单没有检测项目：{test_request}")
        if requirements is None:
            explicit = [req for item in items for req in item["requirements"]]

    if requirements is None and not test_request:
        return _fail("需要 test_request 或 requirements 之一")

    wanted_standards = {item["standard"] for item in items if item.get("standard")}
    if standard:
        wanted_standards.add(standard)
    filters = {}
    if laboratory:
        filters["laboratory"] = laboratory
    if wanted_standards:
        filters["test_standard"] = ("in", sorted(wanted_standards))
    elif items:
        # 委托行没有标准时不能匹配到「任意标准」的能力，否则等于给了个没有依据的推荐。
        return _fail("委托单的检测项目没有检测依据，无法匹配能力")

    capabilities = frappe.get_all(
        "Laboratory Capability", filters=filters,
        fields=["name", "laboratory", "test_standard", "test_project", "test_object",
                "status", "published", "reviewed_by", "demo_only", "accreditation_type",
                "certificate_no", "scope_effective_date", "capability_scope", "limitation",
                "source", "industry"],
        limit_page_length=200,
    )

    matches = []
    for row in capabilities:
        state, reason = _capability_state(frappe.get_doc("Laboratory Capability", row["name"]))
        if state != "eligible":
            if not include_out_of_scope:
                continue
            matches.append(_capability_match(row, "out_of_scope",
                                             [{"reason": reason or "capability_ineligible"}]))
            continue
        if _expired(frappe.get_doc("Laboratory Capability", row["name"])):
            matches.append(_capability_match(row, "out_of_scope",
                                             [{"reason": "accreditation_expired"}]))
            continue

        assets = [_match_asset(asset, explicit or []) for asset in _candidate_assets(row["laboratory"])]
        eligible_assets = [asset for asset in assets if asset["match_type"] != "out_of_scope"]
        pool = eligible_assets or assets
        best_type = _worst([asset["match_type"] for asset in pool]) if pool else "out_of_scope"
        gaps = []
        if not assets:
            gaps.append({"reason": "no_equipment"})
        elif not eligible_assets:
            gaps.extend(assets[0]["gaps"])
        match = _capability_match(row, best_type, gaps)
        match["equipment"] = sorted(assets, key=lambda a: _RANK.get(a["match_type"], 3))
        matches.append(match)

    matches.sort(key=lambda row: (_RANK.get(row["match_type"], 3), row["capability"]))
    return {
        "ok": True,
        "requirements": explicit if explicit is not None else [],
        "capabilities": matches,
        "dictionary_version": parameter_dictionary.DICTIONARY_VERSION,
    }


def _explicit_requirements(value):
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = frappe.parse_json(value)
        except (ValueError, TypeError):
            return []
    if not isinstance(value, list):
        return []
    clean = []
    for row in value:
        if not isinstance(row, dict):
            return []
        if equipment_spec.requirement_error(row):
            return []
        clean.append(row)
    return clean


def _capability_match(row, match_type, gaps):
    return {
        "capability": row["name"],
        "laboratory": row["laboratory"],
        "standard": row.get("test_standard"),
        "test_project": row.get("test_project"),
        "test_object": row.get("test_object"),
        "industry": row.get("industry"),
        "accreditation_type": row.get("accreditation_type"),
        "certificate_no": row.get("certificate_no"),
        "scope": row.get("capability_scope"),
        "limitation": row.get("limitation"),
        "match_type": match_type,
        "gaps": gaps,
        "equipment": [],
    }


# --------------------------------------------------------------------- 历史案例


def search_historical_test_programs(standard=None, test_project=None, industry=None,
                                    test_object=None, limit=20):
    """检索已完成的检测方案与已签发报告，按标准/项目/行业/对象过滤。

    只返回摘要：够 Agent 判断「以前怎么做的」，不返回客户联系人这类与方案无关的信息。
    """
    require_ai_reader()
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        return _fail("limit 必须是整数")
    if not 1 <= limit <= 50:
        return _fail("limit 必须在 1 到 50 之间")

    filters = {}
    if test_project:
        filters["test_project"] = test_project
    if test_object:
        filters["test_object"] = test_object
    if standard:
        filters["standard"] = standard
    if not any((standard, test_project, test_object, industry)):
        return _fail("至少需要一个过滤条件（standard / test_project / industry / test_object）")

    # 先限定「已完成的方案」，再在子表里按条件检索：子表没有 status 字段，
    # 直接把状态塞进 item filters 会查不到任何行（且不会报错，静默返回空列表）。
    completed = frappe.get_all(PROGRAM, filters={"status": "Completed"},
                               pluck="name", limit_page_length=500)
    if not completed:
        return {"ok": True, "count": 0, "programs": [],
                "dictionary_version": parameter_dictionary.DICTIONARY_VERSION}
    item_filters = dict(filters, parent=("in", list(completed)))
    rows = frappe.get_all(
        "Test Program Item", filters=item_filters,
        fields=["parent", "standard", "test_project", "test_object", "test_condition"],
        order_by="creation desc", limit_page_length=limit * 5,
    )
    programs = []
    seen = set()
    for row in rows:
        if row["parent"] in seen:
            continue
        program = _get(row["parent"], PROGRAM)
        if program is None:
            continue
        if industry:
            capability = frappe.get_all(
                "Laboratory Capability",
                filters={"test_standard": row["standard"], "industry": industry},
                pluck="name", limit_page_length=1,
            ) if row["standard"] else []
            if not capability:
                continue
        seen.add(row["parent"])
        programs.append({
            "test_program": program.name,
            "title": program.get("title"),
            "project": program.get("project"),
            "test_request": program.get("test_request"),
            "status": program.get("status"),
            "standard": row["standard"],
            "test_project": row["test_project"],
            "test_object": row["test_object"],
            "test_condition": row["test_condition"],
            "reports": frappe.get_all(
                "Test Report", filters={"test_program": program.name,
                                        "status": ("in", ["Issued", "Revised"])},
                fields=["name", "version", "issued_date", "overall_conclusion"],
                limit_page_length=5,
            ),
        })
        if len(programs) >= limit:
            break
    return {"ok": True, "count": len(programs), "programs": programs,
            "dictionary_version": parameter_dictionary.DICTIONARY_VERSION}


# --------------------------------------------------------------------- 审核


def _risk(code, subject, message, evidence=None):
    severity, label = RISK_CODES[code]
    return {
        "code": code,
        "severity": severity,
        "label": label,
        "subject": subject,
        "message": message,
        "evidence": evidence or {},
    }


def _draft_items(draft):
    items = []
    for row in draft.get("items") or []:
        if not isinstance(row, dict):
            continue
        configuration = row.get("technical_configuration")
        requirements = _condition_requirements(configuration)
        text_requirements, unparsed = _text_requirements(row.get("test_condition"))
        items.append({
            "source_request_item": row.get("name"),
            "item_code": row.get("item_code"),
            "test_project": row.get("test_project"),
            "test_object": row.get("test_object"),
            "standard": row.get("standard"),
            "engineer": row.get("engineer"),
            "asset": row.get("asset"),
            "capability": row.get("capability"),
            "test_condition": row.get("test_condition"),
            "sample_codes": row.get("sample_codes") or [],
            "requirements": requirements or text_requirements,
            "condition_unparsed": unparsed,
        })
    return items


def _draft_samples(draft):
    samples = []
    for row in draft.get("samples") or []:
        if isinstance(row, dict):
            samples.append(str(row.get("sample") or row.get("sample_code") or ""))
        elif isinstance(row, str):
            samples.append(row)
    return [name for name in samples if name]


def audit_test_program_draft(test_request=None, program=None, draft=None):
    """按结构化风险码审核草稿。返回 blocking / warnings / infos 三档清单。

    三种输入任选其一：已有草稿名、草稿结构、或（test_request + 草稿结构）。
    `program` 与 `draft` 同时给出时以 `draft` 为准（审核的是「将要写入的内容」）。
    """
    require_ai_reader()
    if isinstance(draft, str):
        try:
            draft = frappe.parse_json(draft)
        except (ValueError, TypeError):
            return _fail("draft 不是合法 JSON")

    if not isinstance(draft, dict):
        if not program:
            return _fail("需要 program 或 draft 之一")
        doc = _get(program, PROGRAM)
        if doc is None:
            return _fail(f"检测方案不存在：{program}")
        draft = _program_as_draft(doc)

    if not isinstance(draft, dict):
        return _fail("draft 必须是对象")

    # 从已有方案审计时没有显式传单号，但来源校验仍要跑：不强求调用方再传一次。
    if test_request is None:
        test_request = draft.get("test_request")

    risks = []
    items = _draft_items(draft)
    samples = _draft_samples(draft)
    project = draft.get("project")

    risks.extend(_required_risks(draft, items, samples, project))
    risks.extend(_intake_risks(test_request, draft, samples, project, items))
    risks.extend(_evidence_risks(items))
    risks.extend(_capability_risks(items))
    risks.extend(_equipment_risks(items))
    risks.extend(_conflict_risks(items))

    blocking = [risk for risk in risks if risk["severity"] == BLOCKING]
    warnings = [risk for risk in risks if risk["severity"] == WARNING]
    infos = [risk for risk in risks if risk["severity"] == INFO]
    return {
        "ok": True,
        "auditable": True,
        "blocking": blocking,
        "warnings": warnings,
        "infos": infos,
        "summary": {
            "item_count": len(items),
            "sample_count": len(samples),
            "blocking_count": len(blocking),
            "warning_count": len(warnings),
            "can_promote": not blocking,
            "codes": sorted({risk["code"] for risk in blocking}),
        },
        "dictionary_version": parameter_dictionary.DICTIONARY_VERSION,
    }


def _program_as_draft(doc):
    assignments = {}
    for row in doc.get("sample_assignments") or []:
        assignments.setdefault(row.get("item_code"), []).append(row.get("sample"))
    return {
        "project": doc.get("project"),
        "title": doc.get("title"),
        "test_request": doc.get("test_request"),
        "samples": [{"sample": row.get("sample")} for row in (doc.get("samples") or [])],
        "items": [
            {
                "item_code": row.get("item_code"),
                "test_project": row.get("test_project"),
                "test_object": row.get("test_object"),
                "standard": row.get("standard"),
                "engineer": row.get("engineer"),
                "asset": row.get("asset"),
                "capability": row.get("capability"),
                "test_condition": row.get("test_condition"),
                "technical_configuration": row.get("technical_configuration"),
                "sample_codes": assignments.get(row.get("item_code"), []),
            }
            for row in (doc.get("items") or [])
        ],
    }


def _required_risks(draft, items, samples, project):
    risks = []
    if not project:
        risks.append(_risk(CODE_REQUIRED_MISSING, "project", "草稿缺少所属项目。"))
    if not samples:
        risks.append(_risk(CODE_REQUIRED_MISSING, "samples", "草稿至少需要一个样品。"))
    if not items:
        risks.append(_risk(CODE_REQUIRED_MISSING, "items", "草稿至少需要一个检测项目。"))
    for item in items:
        subject = item.get("item_code") or "(未编号)"
        if not item.get("item_code"):
            risks.append(_risk(CODE_REQUIRED_MISSING, subject, "检测项目缺少项目编号。"))
        if not item.get("standard"):
            risks.append(_risk(CODE_REQUIRED_MISSING, subject, "检测项目缺少检测依据。"))
        if not (item.get("test_project") or item.get("test_method")):
            risks.append(_risk(CODE_REQUIRED_MISSING, subject, "检测项目缺少统一检测项目。"))
        if not item.get("sample_codes"):
            risks.append(_risk(CODE_REQUIRED_MISSING, subject, "检测项目没有适用样品。"))
        unknown = [name for name in item["sample_codes"] if name not in samples]
        if unknown:
            risks.append(_risk(CODE_REQUIRED_MISSING, subject,
                               f"检测项目引用了方案外的样品：{'、'.join(sorted(unknown))}"))
    return risks


def _config_digest(value):
    """技术快照的比较键：None 与空串等价，dict 按排序键比较（键序不同不算改内容）。"""
    if value in (None, ""):
        return None
    if isinstance(value, str):
        try:
            value = frappe.parse_json(value)
        except (ValueError, TypeError):
            return value
    if isinstance(value, dict):
        import json as _json

        return _json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return value


def _intake_risks(test_request, draft, samples, project, items):
    """草稿必须能在 Test Program 的来源校验里活下来，先在审核阶段暴露出来。

    否则 create_or_update 会在 `validate_program_source` 抛错，调用方只能看到 500。
    """
    if not test_request:
        return []
    doc = _get(test_request, REQUEST)
    if doc is None:
        return [_risk(CODE_REQUIRED_MISSING, "test_request", f"检测委托单不存在：{test_request}")]
    risks = []
    if doc.get("docstatus") != 1:
        risks.append(_risk(CODE_REQUIRED_MISSING, "test_request",
                          "检测委托单尚未确认，不能作为方案来源。",
                          {"docstatus": doc.get("docstatus")}))
    if project and doc.get("project") and doc.get("project") != project:
        risks.append(_risk(CODE_REQUIRED_MISSING, "project",
                          "草稿项目与委托单项目不一致。",
                          {"draft_project": project, "request_project": doc.get("project")}))
    for name in samples:
        owner = frappe.db.get_value("Sample", name, "test_request")
        if owner != doc.name:
            risks.append(_risk(CODE_REQUIRED_MISSING, name,
                              "方案样品不是该委托单收样产生的样品。",
                              {"sample": name, "sample_test_request": owner}))
    request_items = {row.get("item_code"): row for row in (doc.get("items") or [])}
    for item in items:
        subject = item.get("item_code") or "(未编号)"
        source = request_items.get(item.get("item_code"))
        if source is None:
            risks.append(_risk(CODE_REQUIRED_MISSING, subject,
                              "草稿检测项目在委托单里找不到对应行。"))
            continue
        # execution_records.validate_snapshot 会逐字比对这两项，自拟值在保存时必被拒；
        # 在审核阶段先给出来，调用方才知道该改哪一边。
        if str(item.get("capability") or "") != str(source.get("capability") or ""):
            risks.append(_risk(CODE_CNAS_SCOPE, subject,
                              "草稿能力必须与受理委托行一致。",
                              {"draft": item.get("capability"), "request": source.get("capability")}))
        if _config_digest(item.get("technical_configuration")) != _config_digest(
                source.get("technical_configuration")):
            risks.append(_risk(CODE_PARAMETER_CONFLICT, subject,
                              "草稿技术快照必须与受理委托行一致。",
                              {"draft": item.get("technical_configuration"),
                               "request": source.get("technical_configuration")}))
    return risks


def _evidence_risks(items):
    risks = []
    for standard in sorted({item["standard"] for item in items if item.get("standard")}):
        reference = _standard_reference(standard)
        if not reference["complete"]:
            risks.append(_risk(
                CODE_EVIDENCE_MISSING, standard,
                "检测依据缺少已审核的标准解读引用（document/version/hash 三项齐全才算）。",
                {"standard": standard, "reference": reference},
            ))
        elif reference.get("standard_status") not in (None, "Active"):
            risks.append(_risk(
                CODE_EVIDENCE_MISSING, standard,
                f"检测依据状态为 {reference['standard_status']}，不能作为当前方案依据。",
                {"standard": standard, "status": reference.get("standard_status")},
            ))
    return risks


def _capability_risks(items):
    risks = []
    for item in items:
        subject = item.get("item_code") or "(未编号)"
        name = item.get("capability")
        if not name:
            risks.append(_risk(CODE_CNAS_SCOPE, subject,
                              "检测项目未关联受理能力，无法证明在认可范围内。"))
            continue
        capability = _get(name, "Laboratory Capability")
        if capability is None:
            risks.append(_risk(CODE_CNAS_SCOPE, subject, f"受理能力不存在：{name}"))
            continue
        state, reason = _capability_state(capability)
        if state != "eligible":
            risks.append(_risk(CODE_CNAS_SCOPE, subject,
                              f"受理能力不可用（{reason}），不能作为方案依据。",
                              {"capability": name, "reason": reason}))
            continue
        if item.get("standard") and capability.get("test_standard") != item["standard"]:
            risks.append(_risk(CODE_CNAS_SCOPE, subject,
                              "受理能力对应的检测依据与项目行不一致。",
                              {"capability": name,
                               "capability_standard": capability.get("test_standard"),
                               "item_standard": item["standard"]}))
        accreditation = capability.get("accreditation_type")
        if accreditation in {"CNAS", "CMA"} and _expired(capability):
            risks.append(_risk(CODE_CNAS_SCOPE, subject,
                              "受理能力的认可范围已过期。", {"capability": name}))
    return risks


def _equipment_risks(items):
    risks = []
    for item in items:
        subject = item.get("item_code") or "(未编号)"
        asset = item.get("asset")
        if not asset:
            if item["requirements"]:
                risks.append(_risk(
                    CODE_EQUIPMENT_GAP, subject,
                    "检测项目有参数要求但未指定设备，无法判定规格覆盖。",
                    {"requirements": item["requirements"]},
                ))
            continue
        doc = _asset_specs(asset)
        if doc is None:
            risks.append(_risk(CODE_EQUIPMENT_GAP, subject, f"设备不存在：{asset}"))
            continue
        rows = doc.get("custom_reli_specs") or []
        for result in equipment_spec.coverage(rows, item["requirements"]):
            if result["match_type"] == "out_of_scope":
                risks.append(_risk(CODE_EQUIPMENT_GAP, subject,
                                   "设备规格不覆盖该检测条件。",
                                   {"asset": asset, "requirement": result["requirement"],
                                    "gaps": result["gaps"]}))
            elif result["match_type"] == "probable":
                risks.append(_risk(CODE_CAPABILITY_PROBABLE, subject,
                                   "设备规格只能判定为可能满足，需人工确认。",
                                   {"asset": asset, "requirement": result["requirement"],
                                    "gaps": result["gaps"]}))
        calibration = equipment_spec.calibration_status(doc.get("custom_reli_calibration_until"))
        if calibration == "expired":
            risks.append(_risk(CODE_CALIBRATION_EXPIRED, subject,
                              "设备校准已过期。", {"asset": asset}))
        elif calibration == "unknown":
            risks.append(_risk(CODE_CALIBRATION_UNKNOWN, subject,
                              "设备校准状态未知（未填校准有效期）。", {"asset": asset}))
        if item["condition_unparsed"]:
            risks.append(_risk(CODE_CONDITION_UNPARSED, subject,
                              "部分检测条件文本未能解析为参数，未参与规格比对。",
                              {"tokens": item["condition_unparsed"]}))
    return risks


def _conflict_risks(items):
    """同一检测依据 + 同一检测项目下，同名参数出现不同取值即为冲突。"""
    risks = []
    grouped = {}
    for item in items:
        key = (item.get("standard"), item.get("test_project"))
        if not all(key):
            continue
        for requirement in item["requirements"]:
            grouped.setdefault((key, requirement["parameter_key"]), []).append(
                (item.get("item_code") or "(未编号)", requirement))
    for (key, parameter_key), entries in sorted(grouped.items(), key=lambda kv: str(kv[0])):
        values = {}
        for item_code, requirement in entries:
            values.setdefault(_value_key(requirement), []).append(item_code)
        if len(values) <= 1:
            continue
        risks.append(_risk(
            CODE_PARAMETER_CONFLICT, f"{key[0]} / {key[1]} / {parameter_key}",
            "同一检测依据下同名参数出现不同取值，需人工确认以哪个为准。",
            {
                "parameter_key": parameter_key,
                "values": [
                    {"value": value, "items": sorted(set(codes))}
                    for value, codes in sorted(values.items())
                ],
            },
        ))
    return risks


def _value_key(requirement):
    """同参数比较只比规范单位下的数值：85 ℃ 与 358.15 K 是同一个值，不能算冲突。"""
    try:
        value = parameter_dictionary.convert(
            requirement.get("value"), requirement.get("unit"),
            parameter_dictionary.PARAMETERS[requirement["parameter_key"]]["canonical_unit"],
            requirement["parameter_key"],
        )
    except (ValueError, TypeError, KeyError):
        return str(requirement.get("value"))
    return float(value)


# --------------------------------------------------------------------- 受控写入


def _ai_reference(items):
    """标准解读指针快照：取草稿里第一条有指针的标准。"""
    for item in items:
        standard = item.get("standard")
        if not standard:
            continue
        reference = _standard_reference(standard)
        if reference["complete"]:
            return reference
    return None


def create_or_update_test_program_draft(test_request, draft, agent=None, model=None):
    """幂等创建/更新关联委托单的 AI 草稿。只写 Draft，绝不推进状态。

    幂等键是 ``test_request``：同一张委托单只保留一份 AI 草稿，重复调用按最新内容覆盖
    草稿行并递增 ``ai_revision``。已离开 Draft 的方案一律拒绝改写（人工接手后 AI 不得再动）。
    """
    require_ai_writer()
    if not isinstance(draft, dict):
        if isinstance(draft, str):
            try:
                draft = frappe.parse_json(draft)
            except (ValueError, TypeError):
                return _fail("draft 不是合法 JSON")
        if not isinstance(draft, dict):
            return _fail("draft 必须是对象")

    doc = _get(test_request, REQUEST)
    if doc is None:
        return _fail(f"检测委托单不存在：{test_request}")

    # 与 request_provenance.validate_program_source 对齐的预检：这三条不满足时保存必然抛错，
    # 提前返回可解释的失败，而不是把 500 丢给调用方。
    if doc.get("docstatus") != 1:
        return _fail("检测委托单尚未确认，不能生成检测方案草稿。")
    project = draft.get("project") or doc.get("project")
    if not project:
        return _fail("草稿缺少所属项目。")
    if doc.get("project") and doc.get("project") != project:
        return _fail("草稿项目与委托单项目不一致。")
    samples = _draft_samples(draft)
    if not samples:
        return _fail("草稿至少需要一个样品。")
    for name in samples:
        owner = frappe.db.get_value("Sample", name, "test_request")
        if owner != doc.name:
            return _fail(f"样品 {name} 不是该委托单收样产生的样品。")

    request_items = {row.get("item_code"): row for row in (doc.get("items") or [])}
    for item in _draft_items(draft):
        if item.get("item_code") not in request_items:
            return _fail(f"草稿检测项目 {item.get('item_code')} 在委托单里找不到对应行。")

    status = draft.get("status") or DRAFT
    if status != DRAFT:
        # 入参想推进状态就不写：AI 账号没有这个权力，静默改成 Draft 会让调用方误以为生效。
        return _fail(f"AI 只能写 Draft 草稿，拒绝写入状态 {status}")

    audit = audit_test_program_draft(test_request=test_request, draft=draft)
    if not audit.get("ok"):
        return audit

    items = _draft_items(draft)

    existing = frappe.get_all(
        PROGRAM, filters={"test_request": doc.name, "ai_generated": 1},
        fields=["name", "status"], order_by="creation asc", limit_page_length=1,
    )
    if existing:
        program = _get(existing[0]["name"], PROGRAM)
        if program is None:
            return _fail(f"检测方案不存在：{existing[0]['name']}")
        if program.get("status") != DRAFT:
            return _fail("该委托单的 AI 草稿已被人工接手（状态不是 Draft），拒绝改写。")
    else:
        program = frappe.get_doc({
            "doctype": PROGRAM,
            "test_request": doc.name,
            "project": doc.get("project"),
            "customer": doc.get("customer"),
            "title": draft.get("title") or f"{doc.get('title') or doc.name} 检测大纲（AI 草稿）",
            "status": DRAFT,
        })

    _apply_draft(program, items, samples, request_items)
    program.ai_generated = 1
    program.ai_revision = (program.get("ai_revision") or 0) + 1
    program.ai_agent = (agent or frappe.session.user or "")[:140]
    program.ai_generated_on = _now()
    program.ai_model = (model or "")[:140] or None
    program.ai_blocking_count = audit["summary"]["blocking_count"]
    program.ai_warning_count = audit["summary"]["warning_count"]
    program.ai_audit_snapshot = frappe.as_json(audit)
    reference = _ai_reference(items)
    program.ai_interpretation_document = reference["document"] if reference else None
    program.ai_interpretation_version = reference["version"] if reference else None
    program.ai_interpretation_hash = reference["hash"] if reference else None

    if program.is_new():
        program.insert(ignore_permissions=True)
    else:
        # 已有人工确认过的方案不允许 AI 覆盖：Draft 之外的状态在上面的存在性检查里已拒；
        # 这里再挡一次「Draft 但已被人工编辑过」的改写，避免把人工修改静默回滚。
        if program.get("ai_generated") and not _is_ai_user() and program.get("owner") != (agent or ""):
            return _fail("该草稿已被人工编辑，AI 不再改写。")
        program.save(ignore_permissions=True)
    return {
        "ok": True,
        "test_program": program.name,
        "status": program.get("status"),
        "audit": audit["summary"],
        "blocking": audit["blocking"],
        "revision": program.get("ai_revision") or 0,
    }


def _apply_draft(program, items, samples, request_items):
    program.set("samples", [])
    for name in samples:
        program.append("samples", {"sample": name})
    program.set("items", [])
    program.set("sample_assignments", [])
    for item in items:
        source = request_items.get(item.get("item_code")) or {}
        # 能力与受理技术快照必须与委托行逐字一致：execution_records.validate_snapshot
        # 会拿它们跟委托行比对，AI 自拟的快照在保存时必被拒。权威来源是委托行，不是草稿。
        program.append("items", {
            "item_code": item.get("item_code"),
            "test_project": item.get("test_project"),
            "test_object": item.get("test_object"),
            "standard": item.get("standard"),
            "asset": item.get("asset"),
            "capability": source.get("capability"),
            "source_request_item": source.get("name"),
            "test_condition": item.get("test_condition") or source.get("test_condition"),
            "technical_configuration": source.get("technical_configuration"),
            "status": "Pending",
        })
        for sample in item.get("sample_codes") or []:
            program.append("sample_assignments", {"item_code": item.get("item_code"),
                                                   "sample": sample})


def _now():
    import datetime

    return datetime.datetime.now()


# --------------------------------------------------------------------- 状态门禁


def guard_program(doc, previous=None):
    """Test Program 控制器调用：AI 草稿不能自己离场，阻断项未清零不能流转。

    只拦「从 Draft 出去」这一步：
    - AI 账号写方案时状态必须是 Draft（新建也一样，previous 为空不能当作放行）；
    - 已生成草稿且仍有阻断项时，任何状态推进都拒绝（与人工角色校验叠加，不替代它）。
    """
    if not doc.get("ai_generated"):
        return
    current = doc.get("status")
    if current == DRAFT:
        return
    if previous is None or previous.get("status") != current:
        if doc.get("ai_blocking_count"):
            raise frappe.ValidationError(
                "AI 草稿仍有 "
                f"{doc.get('ai_blocking_count')} 项阻断风险，处理完之前不能流转到 {current}。"
            )
        if _is_ai_user():
            raise frappe.PermissionError("AI 服务账号不能推进检测方案状态。")
