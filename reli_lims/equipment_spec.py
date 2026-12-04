"""Deterministic equipment physical-spec model.

设备物理能力规格 = 「这台设备在某个维度上能做到什么」，与 Laboratory Capability
（「实验室对外声明能做什么」）分开存：规格是匹配输入，能力是对外承诺。

三条硬规则：
1. 规格必须能落到 `parameter_dictionary` 的规范键与规范单位，否则不入库——
   解析不出来的量程宁可不记，也不要变成一笔糊涂账。
2. 匹配（`covers`）只做区间包含判断，不看文字相似度；缺规格一律不算满足。
3. `equipment_snapshot` 是执行时证据快照，本模块只提供独立的 `fingerprint()`，
   绝不改动既有快照结构（旧记录快照不可变，改结构会让历史快照全部对不上）。

本模块不 import frappe，可离线单测（见 tests/test_equipment_spec.py）。
"""
import hashlib
import json
import math
from datetime import date, datetime

from . import parameter_dictionary as dictionary

SPEC_RELATIONS = ("range", "max_only", "min_only", "nominal_tolerance", "single_value")
SPEC_SOURCES = (
    "manufacturer_datasheet",
    "calibration_report",
    "internal_verification",
    "capability_table",
    "nameplate",
    "unknown",
)
CALIBRATION_STATUSES = ("valid", "expiring_soon", "expired", "unknown")
EXPIRING_SOON_DAYS = 30

MATCH_TYPES = ("exact", "probable", "out_of_scope")


def _row_get(row, field, default=None):
    """同时支持 dict 与 Frappe child row 两种取值方式。

    不能用 `getattr(...) or default`：0 / 0.0 是合法量程下限（0–100 °C、0–2000 Hz
    这类最常见），被当成“未填”会让保存被误拒、匹配反向放宽。只把 None 与空串当缺省。
    """
    value = row.get(field, default) if isinstance(row, dict) else getattr(row, field, default)
    return default if value is None or value == "" else value


def _number_or_none(value):
    if value in (None, ""):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return number


def validate_spec_row(row, label=None):
    """校验一行设备规格，返回错误文案列表（空列表 = 合法）。"""
    label = label or "设备规格"
    errors = []

    key = _row_get(row, "parameter_key")
    # 子表行同样来自外部输入：JSON 里传 ["temperature"] 时 `in dict` 会抛
    # TypeError: unhashable type，Asset 保存从「红条校验」变成 500。
    if not isinstance(key, str) or key not in dictionary.PARAMETERS:
        errors.append(f"{label}：参数键 {key!r} 不在参数字典中（可用：{', '.join(dictionary.PARAMETER_KEYS)}）。")
        return errors  # 参数键不合法时后面的单位判断没有意义

    relation = _row_get(row, "relation") or "range"
    if relation not in SPEC_RELATIONS:
        errors.append(f"{label}：relation {relation!r} 非法（可用：{', '.join(SPEC_RELATIONS)}）。")

    unit = _row_get(row, "unit")
    try:
        unit = dictionary.resolve_unit(unit, key)[0]
    except ValueError as exc:
        errors.append(f"{label}：{exc}")
        return errors

    low = _number_or_none(_row_get(row, "min_value"))
    high = _number_or_none(_row_get(row, "max_value"))
    nominal = _number_or_none(_row_get(row, "nominal_value"))
    tolerance = _number_or_none(_row_get(row, "tolerance"))

    for field, value in (("min_value", _row_get(row, "min_value")),
                         ("max_value", _row_get(row, "max_value")),
                         ("nominal_value", _row_get(row, "nominal_value")),
                         ("tolerance", _row_get(row, "tolerance"))):
        if value not in (None, "") and _number_or_none(value) is None:
            errors.append(f"{label}：{field} 不是有效数值（{value!r}）。")

    if relation == "range":
        if low is None or high is None:
            errors.append(f"{label}：relation=range 必须同时填下限与上限。")
        elif low > high:
            errors.append(f"{label}：下限 {low} 大于上限 {high}。")
        elif low == high:
            # Float 列 NOT NULL DEFAULT 0：整行空着保存会变成 range 0–0，随后被当成「真实零点量程」，
            # 0 值需求还能判 exact。点值请用 single_value，range 必须是真区间。
            errors.append(f"{label}：下限与上限都是 {low}，range 不能是点值（点值请用 single_value；"
                          "整行留空也会落库成 0–0）。")
    elif relation == "max_only":
        if high is None:
            errors.append(f"{label}：relation=max_only 必须填上限。")
    elif relation == "min_only":
        if low is None:
            errors.append(f"{label}：relation=min_only 必须填下限。")
    elif relation == "nominal_tolerance":
        if nominal is None or tolerance is None:
            errors.append(f"{label}：relation=nominal_tolerance 必须填标称值与容差。")
        elif tolerance < 0:
            errors.append(f"{label}：容差不能为负。")
    elif relation == "single_value" and nominal is None:
        # 曾经允许拿 min_value 兜底，但 bounds() 只认 nominal_value，
        # 这类行会退化成 min_only 并静默判 exact（500 mm 要求也当满足），故只认标称值。
        errors.append(f"{label}：relation=single_value 必须填标称值（不接受只填下限）。")

    axis = _row_get(row, "axis")
    if key == "dimension" and not axis:
        # 尺寸没有轴等于没写规格：宽/高/深不可互换，落库后也无法补救
        errors.append(f"{label}：尺寸（dimension）必须指定方向（{'/'.join(dictionary.DIMENSION_AXES)}）。")
    elif key == "dimension" and axis and axis not in dictionary.DIMENSION_AXES:
        errors.append(f"{label}：axis {axis!r} 非法（可用：{', '.join(dictionary.DIMENSION_AXES)}）。")
    elif key != "dimension" and axis:
        errors.append(f"{label}：只有尺寸（dimension）允许填轴，其余参数 axis 必须留空。")

    source = _row_get(row, "source")
    if source and source not in SPEC_SOURCES:
        errors.append(f"{label}：source {source!r} 非法（可用：{', '.join(SPEC_SOURCES)}）。")

    # 模块第 1 条硬规则是「规格必须能落到规范单位」：前面逐项校验还不等于能算出来，
    # 用 bounds() 当入库门禁补齐——relation 非法、单边缺边、负容差、换算溢出这些
    # 「能存但算不出来」的行，要在保存时就报红条，而不是等 covers() 读到才报 spec_invalid。
    if not errors:
        try:
            bounds(row)
        except ValueError as exc:
            errors.append(f"{label}：{exc}")

    return errors


def validate_specs(rows):
    """校验整张子表：逐行校验 + 同参数同轴同试验条件不得重复。

    唯一键是 (parameter_key, axis, test_condition)：同一量程在空载与满载下是两条能力，
    只按 (参数, 轴) 去重会让用户没法保存第二种条件下的规格。
    """
    errors = []
    seen = {}
    for index, row in enumerate(rows or [], start=1):
        errors.extend(validate_spec_row(row, label=f"设备规格第 {index} 行"))
        key = _row_get(row, "parameter_key")
        axis = _row_get(row, "axis") or ""
        # 非字符串进下面的 tuple 键同样会抛 unhashable（逐行校验已经报过错，这里是兜底）：
        # 归一成空串后这两行的重复检查直接跳过，不会把「已报错的行」变成 500。
        if not isinstance(key, str):
            key = ""
        if not isinstance(axis, str):
            axis = ""
        # test_condition 进唯一键：同一量程在空载与满载下是两条能力，fingerprint() 也按条件区分，
        # 只用 (参数, 轴) 去重会让用户没法保存第二种条件下的规格。
        # source 不进键：同一能力在说明书与铭牌上都写了，应当合并成一行而不是存两行。
        condition = str(_row_get(row, "test_condition") or "").strip()
        if key:
            pair = (key, axis, condition)
            if pair in seen:
                first = seen[pair]
                errors.append(
                    f"设备规格第 {index} 行：参数 {key}{('/' + axis) if axis else ''}"
                    f"{('（' + condition + '）') if condition else ''} "
                    f"与第 {first} 行重复，同一维度同一条件下只允许一条规格。"
                )
            else:
                seen[pair] = index
    return errors


def bounds(row, target_unit=None):
    """把一行规格换算成 (下限, 上限) 并返回换算后单位；缺边为 None。"""
    key = _row_get(row, "parameter_key")
    # 非字符串键不能让 `in` 抛 TypeError 变成 500，统一按「参数键非法」处理
    if not isinstance(key, str) or key not in dictionary.PARAMETERS:
        raise ValueError(f"未知参数键：{key!r}")
    unit = dictionary.resolve_unit(_row_get(row, "unit"), key)[0]
    target_unit = target_unit or dictionary.PARAMETERS[key]["canonical_unit"]

    def conv(value):
        number = _number_or_none(value)
        return None if number is None else dictionary.convert(number, unit, target_unit, key)

    relation = _row_get(row, "relation") or "range"
    low = _number_or_none(_row_get(row, "min_value"))
    high = _number_or_none(_row_get(row, "max_value"))
    nominal = _number_or_none(_row_get(row, "nominal_value"))
    tolerance = _number_or_none(_row_get(row, "tolerance"))

    # 严格按 relation 取边界：max_only 只有上限、min_only 只有下限。
    # 不能回读另一侧——Frappe 的 Float 列是 NOT NULL DEFAULT 0，空白边界落库后一律变 0.0，
    # 回读会把「未填」当成真实的 0：max_only 5 变成 range 0~5，负值需求全被误拒；
    # min_only 500 变成 range 500~0，正数需求全被误拒。
    if relation not in SPEC_RELATIONS:
        # 非法 relation 不能落进 range 分支：{"relation":"bogus", min:-40, max:180}
        # 会被当成一台真能做 -40~180 °C 的设备判 exact。
        raise ValueError(f"relation={relation!r} 非法（可用：{', '.join(SPEC_RELATIONS)}）")
    if relation == "max_only":
        if high is None:
            # 只填了 relation 没填上限的行会退化成 (None, None) 并判 probable，
            # 比直接报 spec_invalid 更容易被当成「可能有能力」收录。
            raise ValueError("relation=max_only 必须填上限")
        low = None
    elif relation == "min_only":
        if low is None:
            raise ValueError("relation=min_only 必须填下限")
        high = None
    elif relation == "nominal_tolerance":
        if nominal is None or tolerance is None:
            # 与 single_value 一致：缺参就报错，不能落到下面返回已落库的 min/max。
            # Float 列 NOT NULL DEFAULT 0，脏行会静默变成 (0.0, 0.0) 的「零点量程」，
            # 既能骗到 exact 匹配，也会让 fingerprint/equipment_specs 给出误导性的 0 量程。
            raise ValueError("relation=nominal_tolerance 必须填标称值与容差")
        if tolerance < 0:
            # 负容差会算出 low > high 的反向区间，equipment_specs() 的 canonical 会照原样输出
            raise ValueError("relation=nominal_tolerance 的容差不能为负")
        low, high = nominal - tolerance, nominal + tolerance
    elif relation == "single_value":
        if nominal is None:
            raise ValueError("relation=single_value 必须填标称值，不能用下限代替")
        low = high = nominal
    else:
        # relation == "range"：必须是真区间。validate_spec_row() 会拒绝缺边与 0–0，
        # 但那只挂在父 Asset 的 validate 上——直接改子表行（子表 API / 导入 / 手工 DB）
        # 可以绕过去，而 covers() / coverage() / equipment_specs() 直接读这些行：
        # 整行空着落库的 0–0 会让 0 值需求判 exact，双边为空会判 probable。
        if low is None or high is None:
            raise ValueError("relation=range 必须同时填下限与上限")
        if low >= high:
            raise ValueError(f"range 下限 {low} 不能大于等于上限 {high}（点值请用 single_value）")

    return (
        None if low is None else conv(low),
        None if high is None else conv(high),
        target_unit,
    )


def requirement_error(requirement):
    """requirement 自身的合法性检查（与具体设备无关）。

    非法的需求（未知参数键 / 单位不属于该参数 / 三个取值全空）一律 out_of_scope：
    否则同一条脏需求会因「设备恰好有/没有该参数行」得到两种结论——
    没行时 coverage() 返回 probable(spec_missing)，有行时 covers() 返回 out_of_scope，
    而 #37 会把 probable 当「可能满足」收录。
    """
    if not isinstance(requirement, dict):
        return {"reason": "requirement_invalid", "detail": "requirement 必须是对象"}
    key = requirement.get("parameter_key")
    # 先判类型：list/dict 作键会抛 TypeError: unhashable type，从「脏需求」变成 500
    if not isinstance(key, str):
        return {"reason": "requirement_invalid", "detail": f"parameter_key 必须是字符串，实际 {type(key).__name__}"}
    if key not in dictionary.PARAMETERS:
        return {"reason": "unknown_parameter", "parameter_key": key}
    req_unit = requirement.get("unit")
    if req_unit not in (None, ""):
        try:
            dictionary.resolve_unit(req_unit, key)
        except ValueError as exc:
            return {"reason": "unknown_unit", "detail": str(exc)}
    axis = requirement.get("axis")
    if axis not in (None, ""):
        if key != "dimension":
            # 非尺寸参数上的轴会被静默忽略，等于让脏需求「碰巧」过审
            return {"reason": "requirement_invalid",
                    "detail": f"只有 dimension 允许指定 axis，{key} 的 axis 必须留空"}
        if axis not in dictionary.DIMENSION_AXES:
            return {"reason": "requirement_invalid", "detail": f"axis {axis!r} 非法"}
    if (
        requirement.get("value") in (None, "")
        and requirement.get("min") in (None, "")
        and requirement.get("max") in (None, "")
    ):
        return {"reason": "requirement_empty", "parameter_key": key}

    # 取值必须是数值、区间必须有顺序：空区间（min > max）不可能被满足，
    # 但两个边界分别比对时都可能「不触发」，于是反过来判成 exact。
    numbers = {}
    for field in ("value", "min", "max"):
        raw = requirement.get(field)
        if raw in (None, ""):
            continue
        try:
            numbers[field] = float(raw)
        except (TypeError, ValueError):
            return {"reason": "requirement_invalid",
                    "detail": f"{field}={raw!r} 不是有效数值"}
        if not math.isfinite(numbers[field]):
            # nan / inf / "1e309" 都能通过 float()，但后续 convert() 会拒绝非有限数并抛
            # ValueError：covers() 直接 500，coverage() 还会把这个异常误记成 spec_invalid
            # （把「需求脏」归因成「设备规格脏」）。在需求侧就拦掉。
            return {"reason": "requirement_invalid",
                    "detail": f"{field}={raw!r} 不是有限数值"}
    if "min" in numbers and "max" in numbers and numbers["min"] > numbers["max"]:
        return {"reason": "requirement_invalid",
                "detail": f"min {numbers['min']} 大于 max {numbers['max']}（空区间）"}
    if "value" in numbers and ("min" in numbers or "max" in numbers):
        # 同时给点值和区间时无法判断以哪个为准，静默优先 value 会让调用方以为区间生效
        return {"reason": "requirement_invalid",
                "detail": "value 与 min/max 不能同时给出，请只表达一种需求"}

    # 数值有限不代表换算后还站得住：1e308 t 乘 9806.65 直接溢出成 inf。
    # 不在这里拦，covers() 要到 convert() 才炸，同一条脏需求会因设备恰好有/没有该参数行
    # 得到三种结论：probable(spec_missing)、out_of_scope(spec_invalid)、直接抛异常。
    canonical_unit = dictionary.PARAMETERS[key]["canonical_unit"]
    source_unit = req_unit or canonical_unit
    for field, number in numbers.items():
        try:
            dictionary.convert(number, source_unit, canonical_unit, key)
        except (ValueError, TypeError) as exc:
            return {"reason": "requirement_invalid",
                    "detail": f"{field}={number!r} {source_unit} 换算到规范单位 {canonical_unit} 失败：{exc}"}
    return None


def covers(row, requirement, target_unit=None):
    """判断一条设备规格是否覆盖一项要求。

    requirement: dict(parameter_key, unit, min/max 或 value)
    返回 (match_type, gaps)，gap 形如 {required, equipment, delta, unit}。
    """
    key = _row_get(row, "parameter_key")
    if not isinstance(key, str) or key not in dictionary.PARAMETERS:
        return "out_of_scope", [{"reason": "unknown_parameter", "parameter_key": key}]

    invalid = requirement_error(requirement)
    if invalid:
        return "out_of_scope", [invalid]
    requirement_key = requirement.get("parameter_key")
    if requirement_key != key:
        # 不同参数之间没有可比性，不能因为数值碰巧落在区间里就判满足
        return "out_of_scope", [{
            "reason": "parameter_mismatch",
            "equipment_parameter": key,
            "requirement_parameter": requirement_key,
        }]

    target_unit = target_unit or dictionary.PARAMETERS[key]["canonical_unit"]
    try:
        spec_low, spec_high, _ = bounds(row, target_unit)
    except ValueError as exc:
        # 行本身不合法（单位不属于该参数、single_value 缺标称值）时必须在轴检查之前报 spec_invalid：
        # 既不能靠「缺轴」把它降级成 probable，也不能让 ValueError 冒到 API 层变成 500。
        return "out_of_scope", [{"reason": "spec_invalid", "detail": str(exc)}]

    # 轴检查放在 bounds() 之后：行本身不合法（如 single_value 缺标称值）时
    # 必须先报 spec_invalid，不能靠「缺轴」把它降级成 probable 蒙过去。
    spec_axis = _row_get(row, "axis")
    req_axis = requirement.get("axis")
    if key == "dimension" and not spec_axis:
        # 尺寸没有轴等于没写规格：数值碰巧落在区间里也不能判满足（历史/导入脏行）
        return "probable", [{"reason": "spec_axis_missing"}]
    if key == "dimension" and spec_axis and not req_axis:
        return "probable", [{
            "reason": "requirement_axis_unspecified",
            "equipment_axis": spec_axis,
        }]
    if key == "dimension" and spec_axis and req_axis and spec_axis != req_axis:
        # 宽/高/深是三个不同维度，数值碰巧包含也不代表能做这个方向
        return "out_of_scope", [{
            "reason": "axis_mismatch",
            "equipment_axis": spec_axis,
            "requirement_axis": req_axis,
        }]

    req_unit = requirement.get("unit") or ""
    if not req_unit:
        # 需求缺单位时必须按规范单位解释，不能回退到设备行单位：同一段物理量程录成
        # °C 或 K 会让同一份需求算出 exact 与 out_of_scope 两种结论（#37 跨设备比对会
        # 因此不稳定）。规范单位是唯一与设备行无关的确定解释。
        req_unit = dictionary.PARAMETERS[key]["canonical_unit"]
    try:
        req_unit = dictionary.resolve_unit(req_unit, key)[0]
    except ValueError as exc:
        return "out_of_scope", [{"reason": "unknown_unit", "detail": str(exc)}]

    gaps = []
    # 需求侧的换算失败一律归 requirement_invalid：让它抛出去，coverage() 会把它记成
    # spec_invalid（「需求脏」被归因成「设备脏」），#37 会照错方向去改设备数据。
    def _convert_requirement(raw):
        try:
            return dictionary.convert(raw, req_unit, target_unit, key), None
        except (ValueError, TypeError) as exc:
            return None, {"reason": "requirement_invalid", "detail": str(exc)}

    has_value = requirement.get("value") not in (None, "")
    if has_value:
        value, error = _convert_requirement(requirement["value"])
        if error:
            return "out_of_scope", [error]
        if spec_low is None and spec_high is None:
            return "probable", [{"reason": "spec_bounds_unknown", "required": value, "unit": target_unit}]
        if spec_low is not None and value < spec_low:
            gaps.append({"required": value, "equipment": spec_low,
                         "delta": round(spec_low - value, 6), "unit": target_unit})
        if spec_high is not None and value > spec_high:
            gaps.append({"required": value, "equipment": spec_high,
                         "delta": round(value - spec_high, 6), "unit": target_unit})
        if gaps:
            return "out_of_scope", gaps
        # 单点要求需要两侧都能确认；一侧没声明（max_only / min_only）就只是 probable，
        # 不能因为「数值落在已声明的那一侧里」就判满足。
        unknown = []
        if spec_low is None:
            unknown.append({"reason": "spec_low_unknown", "required": value, "unit": target_unit})
        if spec_high is None:
            unknown.append({"reason": "spec_high_unknown", "required": value, "unit": target_unit})
        if unknown:
            return "probable", unknown
        return "exact", []

    req_low = req_high = None
    if requirement.get("min") not in (None, ""):
        req_low, error = _convert_requirement(requirement["min"])
        if error:
            return "out_of_scope", [error]
    if requirement.get("max") not in (None, ""):
        req_high, error = _convert_requirement(requirement["max"])
        if error:
            return "out_of_scope", [error]

    if req_low is None and req_high is None:
        return "out_of_scope", [{"reason": "requirement_empty", "parameter_key": key}]

    # 冲突要先查「需求的一侧越过设备的另一侧」：只比 req_low<spec_low / req_high>spec_high
    # 会漏掉整段错位的情况——设备 200–250 遇到需求 min=300，两个比较都不触发，反而判 exact。
    if req_low is not None and spec_high is not None and req_low > spec_high:
        gaps.append({"reason": "above_equipment_max", "required": req_low, "equipment": spec_high,
                     "delta": round(req_low - spec_high, 6), "unit": target_unit})
    if req_high is not None and spec_low is not None and req_high < spec_low:
        gaps.append({"reason": "below_equipment_min", "required": req_high, "equipment": spec_low,
                     "delta": round(spec_low - req_high, 6), "unit": target_unit})
    if gaps:
        return "out_of_scope", gaps

    # 「未知的一侧」不等于「不满足」：只有真的算得出数值缺口才是越界，缺声明的那一侧降级 probable。
    # 需求只给 min 时，语义是「设备至少要能到达这个水平」，不是「需求区间下无界」——
    # 设备上界有限不构成不满足，所以不因为 spec_high 有限而降级（否则「-70 °C 低温」这种
    # 最常见的单边要求会永远进不了 exact）。
    unknown = []
    if req_low is not None:
        if spec_low is None:
            unknown.append({"reason": "spec_low_unknown", "required": req_low, "unit": target_unit})
        elif req_low < spec_low:
            gaps.append({"required": req_low, "equipment": spec_low,
                         "delta": round(spec_low - req_low, 6), "unit": target_unit})
    if req_high is not None:
        if spec_high is None:
            unknown.append({"reason": "spec_high_unknown", "required": req_high, "unit": target_unit})
        elif req_high > spec_high:
            gaps.append({"required": req_high, "equipment": spec_high,
                         "delta": round(req_high - spec_high, 6), "unit": target_unit})

    if gaps:
        return "out_of_scope", gaps
    if unknown:
        return "probable", unknown
    return "exact", []


MATCH_RANK = {"exact": 0, "probable": 1, "out_of_scope": 2}


def _match_rank(match_type):
    return MATCH_RANK.get(match_type, 3)


def _gap_score(gaps):
    """同档候选之间比缺口严重度：取最大缺口；无可比数值视为无穷大。"""
    deltas = [gap["delta"] for gap in gaps if isinstance(gap.get("delta"), (int, float))]
    return max(deltas) if deltas else float("inf")


def coverage(rows, requirements):
    """批量匹配：每个要求给 exact / probable / out_of_scope 与缺口。

    缺该参数维度的规格 → probable（不能当作满足）；越界 → out_of_scope。
    多个候选都不满足时，先按 match_type 分档，同档再返回缺口最小的那台
    （差 5 °C 不该被差 120 °C 的设备顶掉答案）。
    契约：`rows` 必须是**同一台设备**的规格行。本函数是「这台设备能不能做这项要求」，
    不回答「哪台设备能覆盖全部要求」——跨设备聚合由 #37 负责（否则每个要求各自选中的
    可能是不同设备，拼起来没有意义）。
    注意：本函数只比数值区间，**不校验 test_condition**（空载/负载、环境温度等适用条件），
    适用条件必须由人工复核；结果里带出所选设备的 test_condition 供审核参考。
    也**不做校准否决**（calibration_status 是另一条准入条件，由 #37 聚合时按
    「unknown / expired / null 一律不进入 exact」强制）；本函数只回答「量程够不够」。
    """
    results = []
    for requirement in requirements or []:
        # 必须最先校验：非 dict 的需求（null / 字符串 / 数组）在此前取 .get() 会抛 AttributeError，
        # 把整个匹配入口打成 500，而 covers() 同输入返回 out_of_scope —— 两个入口行为不能不一致。
        invalid = requirement_error(requirement)
        if invalid:
            # 脏需求不参与匹配，也不降级成 probable（见 requirement_error 说明）
            results.append({
                "requirement": requirement,
                "match_type": "out_of_scope",
                "gaps": [invalid],
                "equipment_ref": None,
                "test_condition": None,
            })
            continue
        key = requirement.get("parameter_key")
        req_axis = requirement.get("axis")
        candidates = [
            row for row in (rows or [])
            if _row_get(row, "parameter_key") == key
            and not (key == "dimension" and req_axis and _row_get(row, "axis") != req_axis)
        ]
        if not candidates:
            results.append({
                "requirement": requirement,
                "match_type": "probable",
                "gaps": [{"reason": "spec_missing", "parameter_key": key}],
                "equipment_ref": None,
                "test_condition": None,
            })
            continue
        best, best_key, best_row = None, None, None
        for row in candidates:
            try:
                match_type, gaps = covers(row, requirement)
            except ValueError as exc:
                # covers() 内部已把行侧异常转成 spec_invalid、需求侧异常转成
                # requirement_invalid，走到这里只剩意料之外的 ValueError，兜一道防 500。
                match_type, gaps = "out_of_scope", [{"reason": "spec_invalid", "detail": str(exc)}]
            if match_type == "exact":
                best, best_row = (match_type, gaps), row
                break
            # 先按 match_type 分档（exact > probable > out_of_scope），同档再比缺口。
            # 只比缺口会把「信息不全但可能能做」的 probable 设备顶掉成「明确做不了」的那台。
            key_ = (_match_rank(match_type), _gap_score(gaps))
            if best is None or key_ < best_key:
                best, best_key, best_row = (match_type, gaps), key_, row
        results.append({
            "requirement": requirement,
            "match_type": best[0],
            "gaps": best[1],
            # 优先行上显式带的设备号；Frappe 子表行的 name 是行 ID（随机 hash），
            # 设备号在 parent 上，最后才退化到 name，避免把行 ID 当设备号回出去。
            "equipment_ref": (_row_get(best_row, "equipment_ref")
                              or _row_get(best_row, "parent")
                              or _row_get(best_row, "name")),
            "test_condition": _row_get(best_row, "test_condition"),
        })
    return results


def calibration_status(valid_until, on_date=None):
    """校准有效性：valid / expiring_soon（≤30 天）/ expired / unknown。

    只按已填日期判断，不做「校准周期 12 个月」这类推算——基准日缺失时必须是 unknown。
    """
    check_date = on_date or date.today()
    if isinstance(check_date, datetime):
        check_date = check_date.date()
    elif isinstance(check_date, str):
        check_date = _parse_date(check_date)
    elif not isinstance(check_date, date):
        check_date = None
    if isinstance(valid_until, datetime):
        valid_until = valid_until.date()
    elif isinstance(valid_until, str):
        valid_until = _parse_date(valid_until)
    elif valid_until is not None and not isinstance(valid_until, date):
        # 非 date 的 truthy 值（如 list）会在下面的日期减法处抛 TypeError；
        # 本函数是公开纯函数，类型不符按「无法判断」处理。
        return "unknown"
    if not valid_until or not check_date:
        # 基准日或有效期解析不出来就是 unknown，不能让调用方吃 TypeError
        return "unknown"
    remaining = (valid_until - check_date).days
    if remaining < 0:
        return "expired"
    if remaining <= EXPIRING_SOON_DAYS:
        return "expiring_soon"
    return "valid"


def fingerprint(rows):
    """规格指纹：给匹配/审核快照引用用，稳定可比（与 equipment_snapshot 无关）。

    覆盖：规范参数键、轴、规范单位、有效边界、来源、适用条件（test_condition，归一后去空白）。
    同一段量程在「空载」与「满载」下不是同一条能力，条件变了指纹必须跟着变，
    否则拿指纹做审核留痕时看不出条件已被改过。
    """
    normalized = []
    for row in rows or []:
        key = _row_get(row, "parameter_key")
        if not isinstance(key, str) or key not in dictionary.PARAMETERS:
            # 脏行不参与量程比较，但必须留占位：否则「整表脏」与「完全没有规格」
            # 会算出同一个指纹，审核留痕看不出设备规格已被改坏。
            normalized.append({"invalid": f"parameter_key={key!r}"})
            continue
        try:
            low, high, _ = bounds(row, dictionary.PARAMETERS[key]["canonical_unit"])
        except ValueError as exc:
            # 入库前 validate_specs 已经拦一道，这里容忍历史/导入脏数据，避免整份指纹算不出来。
            normalized.append({"invalid": str(exc)})
            continue
        low, high = _clean_number(low), _clean_number(high)
        axis = _row_get(row, "axis")
        # 非字符串轴进不去枚举校验，但也不该让指纹带上一个 list 值
        axis = axis if isinstance(axis, str) and axis else None
        normalized.append({
            "parameter_key": key,
            "axis": axis,
            "unit": dictionary.PARAMETERS[key]["canonical_unit"],
            "min": low,
            "max": high,
            "source": _row_get(row, "source") or None,
            "test_condition": str(_row_get(row, "test_condition") or "").strip() or None,
        })
    payload = json.dumps(sorted(normalized, key=_spec_sort_key),
                         ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _spec_sort_key(record):
    """按归一化记录的规范 JSON 排序：指纹必须对子表行序不敏感。

    同一 (参数, 轴) 允许在不同 test_condition 下各存一行（validate_specs 如此放行），
    只用 (parameter_key, axis) 排序在并列时退化成「取决于输入顺序」——把两行上下
    调换就会算出不同指纹，让审计误判「规格已变更」。规范 JSON 是内容的全序键。
    """
    return json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _clean_number(value):
    """去掉 -0.0 这类浮点噪声：-0.0 与 0.0 在 JSON 里序列化不同，会让指纹对不上。"""
    if value is None:
        return None
    return 0.0 if value == 0 else value


def _parse_date(value):
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None
