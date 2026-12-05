"""参数字典与设备规格的只读 API（供前端、Agent Tool Adapter 与文档系统调用）。

设计取向：全部确定性、全部只读。可预期的业务失败（入参非法、设备不存在、规格脏）
返回 {ok: false, message} 或以 canonical.error 带出，不抛 500。
例外：**权限不足仍按 Frappe 的 403 抛出**，不伪装成 ok:false —— 调用方必须能区分
「没权限读这台设备」和「这台设备没有规格」，两者混淆会让 Agent 把受限设备当成空规格去匹配。
写设备规格仍走 Desk 表单（Asset）与后续 #37 的受控写入 API，这里不开写口。
"""
import frappe

from . import equipment_spec, parameter_dictionary


@frappe.whitelist()
def dictionary():
    """整份参数字典（键名 / 中文名 / 单位 / 别名）与相关枚举。"""
    return {
        "ok": True,
        "version": parameter_dictionary.DICTIONARY_VERSION,
        "parameters": parameter_dictionary.describe_all(),
        "categories": list(parameter_dictionary.EQUIPMENT_CATEGORIES),
        "axes": list(parameter_dictionary.DIMENSION_AXES),
        "relations": list(equipment_spec.SPEC_RELATIONS),
        "sources": list(equipment_spec.SPEC_SOURCES),
    }


@frappe.whitelist()
def normalize_parameter(text=None):
    """把『温度』『RH』『2天』里的参数名归一到规范键；认不出返回 matched=false。"""
    key = parameter_dictionary.normalize_key(text)
    result = {
        "ok": key is not None,
        "matched": key is not None,
        "key": key,
        "label_zh": parameter_dictionary.PARAMETERS[key]["label_zh"] if key else None,
        "dictionary_version": parameter_dictionary.DICTIONARY_VERSION,
    }
    if key is None:
        # 与模块内其余只读 API 对齐：失败也带 message，调用方不必猜 ok:false 的原因。
        result["message"] = f"无法识别的参数名：{text!r}"
    return result


@frappe.whitelist()
def convert_value(value=None, from_unit=None, to_unit=None, parameter=None):
    """确定性单位换算。跨参数换算会被拒绝。"""
    # JSON 里传 list/dict、或同名 form 字段重复时，parameter 不是 str；
    # 直接拿去查字典会抛 TypeError: unhashable type 并变成 500，违反本模块「失败返回 ok:false」的契约。
    if parameter not in (None, "") and not isinstance(parameter, str):
        return {"ok": False, "message": f"parameter 必须是字符串或空，实际 {type(parameter).__name__}"}
    try:
        result = parameter_dictionary.convert(value, from_unit, to_unit, parameter or None)
        # 规范单位也在 try 里解析：convert() 成功后用 None 重新解析，遇到 m / t 这类
        # 歧义单位会抛未捕获的 ValueError（换算成功了却变成 500）。
        # 先按 from_unit 定出参数键，再用该键解析两端，保证与 convert() 内的判定一致。
        _, resolved_key = parameter_dictionary.resolve_unit(from_unit, parameter or None)
        resolved_from_unit = parameter_dictionary.resolve_unit(from_unit, resolved_key)[0]
        resolved_to_unit = parameter_dictionary.resolve_unit(to_unit, resolved_key)[0]
        canonical_from, canonical_to = resolved_from_unit, resolved_to_unit
    except (ValueError, TypeError) as exc:
        return {"ok": False, "message": str(exc)}
    return {
        "ok": True,
        "value": result,
        "from_unit": canonical_from,
        "to_unit": canonical_to,
        "parameter": resolved_key,
        # 「500 kg 按 kgf 换成 N」这类隐含假设必须回给调用方，否则会被当成无损换算
        "assumptions": parameter_dictionary.conversion_assumptions(
            resolved_key, resolved_from_unit, resolved_to_unit),
        "dictionary_version": parameter_dictionary.DICTIONARY_VERSION,
    }


@frappe.whitelist()
def parse(text=None, parameter=None):
    """解析『85度』『2天』『-55 °C』这类片段，输出规范键与基准单位值。

    `parameter` 可选：m / t / g / gal 这类同形单位在无键时一律拒绝（见 AMBIGUOUS_UNITS），
    调用方知道语境时传进来即可消歧，否则这类片段永远解析不出来。
    """
    if parameter not in (None, "") and not isinstance(parameter, str):
        return {"ok": False, "message": f"parameter 必须是字符串或空，实际 {type(parameter).__name__}"}
    parsed = parameter_dictionary.parse_quantity(text, parameter or None)
    if not parsed:
        # 失败原因不止「单位歧义」一种（数值超长/换算溢出同样返回 None），
        # 所以只在调用方没给参数时提示这个可行动作，不把原因说死。
        hint = "（若单位含义取决于参数语境，请同时传 parameter）" if parameter in (None, "") else ""
        return {"ok": False, "message": f"无法解析为参数+数值+单位：{text!r}{hint}"}
    return dict(parsed, ok=True)


@frappe.whitelist()
def equipment_specs(asset=None):
    """读一台设备的结构化规格 + 校准有效性 + 指纹（只读，用于匹配与审核留痕）。

    每个 spec 同时带两类值：`unit` / `min_value` / `max_value` 是**录入原值**，
    `canonical` 是归一后的规范单位与边界（脏行以 `canonical.error` 带出）。
    跨设备比较、Agent 匹配一律用 `canonical`——原值单位可能是 K 或 mm，直接比会把 K 当 °C。
    """
    if not isinstance(asset, str) or not asset.strip():
        return {"ok": False, "message": f"asset 必须是设备名（字符串），实际 {type(asset).__name__}"}
    try:
        doc = frappe.get_doc("Asset", asset)
        doc.check_permission("read")
    except frappe.DoesNotExistError:
        return {"ok": False, "message": f"设备不存在：{asset}"}
    rows = doc.get("custom_reli_specs") or []
    specs = []
    for row in rows:
        relation = row.get("relation")
        # raw 字段也要按 relation 归一：Float 列落库后未填的一侧是 0.0，
        # 原样回出去，消费方会读成「真的从 0 开始」。
        # nominal_tolerance / single_value 的边界由 nominal±tolerance 派生（见 canonical），
        # 原样回 min/max 会给出两个跟 relation 无关的 0.0，比置空更容易误导。
        derived = relation in ("nominal_tolerance", "single_value")
        try:
            low, high, canonical_unit = equipment_spec.bounds(row)
            canonical = {"min": low, "max": high, "unit": canonical_unit}
        except ValueError as exc:
            canonical = {"error": str(exc)}
        entry = {
            # canonical 放最前：跨设备/跨 Agent 比较必须用它。上面的 unit/min_value/max_value
            # 是录入原值（可能是 K 或 mm），直接拿来比会把 K 当 °C 用。
            "canonical": canonical,
            "parameter_key": row.get("parameter_key"),
            "axis": row.get("axis") or None,
            "relation": relation,
            "unit": row.get("unit"),
            "min_value": None if derived or relation == "max_only" else row.get("min_value"),
            "max_value": None if derived or relation == "min_only" else row.get("max_value"),
            "nominal_value": row.get("nominal_value"),
            "tolerance": row.get("tolerance"),
            "test_condition": row.get("test_condition"),
            "source": row.get("source") or None,
            # kg / t 载荷按 kgf 换成 N 是约定，不是无损换算：不回传的话 #37 会把质量当力用
            "assumptions": parameter_dictionary.conversion_assumptions(
                row.get("parameter_key"), row.get("unit")),
        }
        specs.append(entry)
    return {
        "ok": True,
        "asset": doc.name,
        "asset_name": doc.asset_name,
        "laboratory": doc.get("custom_reli_laboratory"),
        "category": doc.get("custom_reli_category"),
        "calibration_until": str(doc.get("custom_reli_calibration_until") or "") or None,
        "calibration_status": equipment_spec.calibration_status(doc.get("custom_reli_calibration_until")),
        "specs": specs,
        "spec_fingerprint": _safe_fingerprint(rows),
        "dictionary_version": parameter_dictionary.DICTIONARY_VERSION,
    }


def _safe_fingerprint(rows):
    """指纹算不出来时返回 None，而不是把调用方打成 500。

    脏行不是被忽略，而是在指纹里留 `{"invalid": ...}` 占位——否则「整表脏」与
    「完全没有规格」会算出同一个指纹，审核留痕看不出设备规格被改坏。
    除 `ValueError` 外还要接 `TypeError`：子表行字段可能是 list/dict（子表 API 直传），
    归一化阶段会抛 unhashable，这类脏行同样只该让指纹缺失，不该 500。
    """
    try:
        return equipment_spec.fingerprint(rows)
    except (ValueError, TypeError):
        return None
