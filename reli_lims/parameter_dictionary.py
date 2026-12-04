"""Deterministic test-parameter and unit dictionary.

为什么是代码而不是 DocType：这组键名是 #37 确定性 Tool API、设备规格匹配与
`equipment-spec-extraction@1.0.0` Schema 三方的共同契约，改动必须走代码评审而不是
后台随手改主数据；否则同一份数据在 LIMS、文档系统与 Agent 侧会各算一套。

约定：
- 本模块不 import frappe，可离线单测（见 tests/test_parameter_dictionary.py）。
- 规范键（key）与 agent-knowledge-lab 的 `equipment-spec-extraction@1.0.0`
  `definitions.parameterKey` 枚举严格一致，新增键必须同步升级两边版本。
- 单位换算一律走「先换到基准单位、再换到目标单位」，基准单位见 canonical_unit；
  温度这类带偏移的量（K/°F）用 (factor, offset) 表示 base = v * factor + offset，
  禁止用纯乘系数糊过去。
"""
import math
import re
import unicodedata

DICTIONARY_VERSION = "1.0.0"

# 规范键（顺序即 UI 展示顺序，也是 Schema 枚举顺序）
PARAMETER_KEYS = (
    "temperature",
    "humidity",
    "duration",
    "ramp_rate",
    "frequency",
    "acceleration",
    "dimension",
    "load",
)

# units: 规范单位 -> (factor, offset)，base = value * factor + offset
PARAMETERS = {
    "temperature": {
        "label_zh": "温度",
        "canonical_unit": "°C",
        "units": {"°C": (1.0, 0.0), "K": (1.0, -273.15), "°F": (5.0 / 9.0, -32.0 * 5.0 / 9.0)},
        "unit_aliases": {
            "°c": "°C", "c": "°C", "度": "°C", "摄氏": "°C", "摄氏度": "°C", "degc": "°C",
            "k": "K", "开尔文": "K",
            "°f": "°F", "f": "°F", "华氏": "°F", "华氏度": "°F",
        },
        # "t" 是有意的别名：参数名位置（Excel 表头写 t、正文「t=85」）按温度解释是常态，
        # 单位位置上的 "t" 才是吨——那一侧由 AMBIGUOUS_UNITS 强制要求显式参数键，
        # 两者入口不同，不会互相串（normalize_key 只做参数名归一，不碰单位）。
        "aliases": ["温度", "试验温度", "环境温度", "箱内温度", "temperature", "temp", "t"],
    },
    "humidity": {
        "label_zh": "相对湿度",
        "canonical_unit": "%RH",
        "units": {"%RH": (1.0, 0.0)},
        "unit_aliases": {
            "%rh": "%RH", "rh": "%RH", "rh%": "%RH", "%": "%RH",
            "相对湿度": "%RH", "湿度": "%RH", "humidity": "%RH",
        },
        "aliases": ["相对湿度", "湿度", "rh", "humidity"],
    },
    "duration": {
        "label_zh": "时长",
        "canonical_unit": "h",
        "units": {"h": (1.0, 0.0), "min": (1.0 / 60.0, 0.0), "s": (1.0 / 3600.0, 0.0), "d": (24.0, 0.0)},
        "unit_aliases": {
            "h": "h", "hr": "h", "hrs": "h", "hour": "h", "hours": "h", "小时": "h", "时": "h",
            "min": "min", "mins": "min", "minute": "min", "分钟": "min", "分": "min",
            "s": "s", "sec": "s", "second": "s", "秒": "s",
            "d": "d", "day": "d", "days": "d", "天": "d", "日": "d",
        },
        "aliases": ["时长", "持续时间", "保持时间", "试验时间", "duration", "time", "holdtime"],
    },
    "ramp_rate": {
        "label_zh": "温变速率",
        "canonical_unit": "°C/min",
        "units": {
            "°C/min": (1.0, 0.0), "K/min": (1.0, 0.0),
            "°C/h": (1.0 / 60.0, 0.0), "K/h": (1.0 / 60.0, 0.0),
            "°C/s": (60.0, 0.0),
        },
        "unit_aliases": {
            "°c/min": "°C/min", "k/min": "K/min", "℃/min": "°C/min", "度/分": "°C/min", "度/分钟": "°C/min",
            "°c/h": "°C/h", "k/h": "K/h", "度/小时": "°C/h",
            "°c/s": "°C/s",
        },
        "aliases": ["温变速率", "温度变化速率", "升温速率", "降温速率", "变温速率", "ramp rate"],
    },
    "frequency": {
        "label_zh": "频率",
        "canonical_unit": "Hz",
        "units": {"Hz": (1.0, 0.0), "kHz": (1e3, 0.0), "MHz": (1e6, 0.0), "GHz": (1e9, 0.0)},
        "unit_aliases": {"hz": "Hz", "赫兹": "Hz", "khz": "kHz", "mhz": "MHz", "ghz": "GHz"},
        "aliases": ["频率", "振动频率", "frequency", "freq"],
    },
    "acceleration": {
        "label_zh": "加速度",
        "canonical_unit": "m/s²",
        "units": {"m/s²": (1.0, 0.0), "g": (9.80665, 0.0), "Gal": (0.01, 0.0)},
        "unit_aliases": {"m/s2": "m/s²", "m/s^2": "m/s²", "g": "g", "gal": "Gal", "重力加速度": "g"},
        "aliases": ["加速度", "振动加速度", "冲击加速度", "acceleration", "accel"],
    },
    "dimension": {
        "label_zh": "尺寸",
        "canonical_unit": "mm",
        "units": {"mm": (1.0, 0.0), "cm": (10.0, 0.0), "m": (1000.0, 0.0), "µm": (0.001, 0.0), "in": (25.4, 0.0)},
        "unit_aliases": {
            "mm": "mm", "毫米": "mm", "cm": "cm", "厘米": "cm", "m": "m", "米": "m",
            "um": "µm", "μm": "µm", "µm": "µm", "微米": "µm",
            "in": "in", "inch": "in", "英寸": "in",
        },
        "aliases": ["尺寸", "长", "宽", "高", "深度", "直径", "dimension", "size", "length", "width", "height"],
    },
    "load": {
        "label_zh": "载荷",
        "canonical_unit": "N",
        "units": {
            "N": (1.0, 0.0), "kN": (1000.0, 0.0), "kgf": (9.80665, 0.0),
            # 设备载荷语境下 kg / t 一律按 kgf（力）换算，不是质量：
            # 1 kg 载荷 = 9.80665 N。若将来要表达质量，必须新增 mass 参数键，不能复用本键。
            "kg": (9.80665, 0.0), "t": (9806.65, 0.0), "lbf": (4.4482216152605, 0.0),
        },
        "unit_aliases": {
            "n": "N", "牛顿": "N", "kn": "kN", "千牛": "kN",
            "kgf": "kgf", "公斤力": "kgf",
            "kg": "kg", "千克": "kg", "公斤": "kg",
            "t": "t", "吨": "t",
            "lbf": "lbf",
        },
        "aliases": ["载荷", "负荷", "负载", "试验力", "load", "force"],
    },
}

# 设备品类码（与 agent-knowledge-lab equipment-spec-extraction@1.0.0 的 equipmentCategory 一致）
EQUIPMENT_CATEGORIES = (
    "temperature_humidity_chamber",
    "thermal_shock_chamber",
    "vibration_shaker",
    "mechanical_shock_machine",
    "drop_tester",
    "salt_spray_chamber",
    "ip_test_equipment",
    "emc_chamber",
    "universal_testing_machine",
    "oven_furnace",
    "other",
)

# 尺寸维度轴，与 Schema 的 axis 枚举一致
DIMENSION_AXES = ("length", "width", "height", "depth", "diameter", "diagonal", "other")

_QUANTITY_RE = re.compile(r"^\s*([+-]?\d+(?:\.\d+)?)\s*(.*?)\s*$")
_KEY_SUFFIXES = ("设定值", "要求值", "参数值", "参数", "值")

_unit_index = None
_alias_index = None


def _norm_text(text):
    """NFKC + 去空白/下划线/连字符 + 小写；℃ 经 NFKC 会变成 °C，² 变成 2。"""
    if text is None:
        return ""
    folded = unicodedata.normalize("NFKC", str(text)).strip().lower()
    return re.sub(r"[\s_\-]+", "", folded)


def _build_indexes():
    global _unit_index, _alias_index
    if _unit_index is not None and _alias_index is not None:
        return _unit_index, _alias_index

    unit_index = {}
    alias_index = {}
    for key in PARAMETER_KEYS:
        spec = PARAMETERS[key]
        table = {}
        for unit in spec["units"]:
            table[_norm_text(unit)] = unit
        for alias, unit in spec["unit_aliases"].items():
            table[_norm_text(alias)] = unit
        unit_index[key] = table
        for alias in spec["aliases"]:
            alias_index[_norm_text(alias)] = key
        alias_index[_norm_text(key)] = key

    _unit_index, _alias_index = unit_index, alias_index
    return _unit_index, _alias_index


def normalize_key(text):
    """把各种写法归一到规范键；认不出来返回 None，不做模糊猜测。"""
    alias_index = _build_indexes()[1]
    norm = _norm_text(text)
    if not norm:
        return None
    if norm in alias_index:
        return alias_index[norm]
    for suffix in _KEY_SUFFIXES:
        suffix_norm = _norm_text(suffix)
        if norm.endswith(suffix_norm) and norm[: -len(suffix_norm)] in alias_index:
            return alias_index[norm[: -len(suffix_norm)]]
    return None


# 无参数键时必须拒绝猜写的单位：历史上「5m」既可能是 5 米也可能是 5 分钟，
# 静默按米算会把「保持 5m」这种写法算成形位尺寸。
# 只在「调用方没给参数键」时才有歧义：同一串写法在不同参数下含义不同。
# m = 米（dimension）/ 分钟（duration）；
# t = 吨（load，单位）与温度参数别名 t 同形，光凭 "5t" 判断不了是 5 吨还是温度 5，
#     所以要求显式给 parameter_key，宁可报错也不猜（猜错会把载荷当成温度写进规格表）。
AMBIGUOUS_UNITS = {
    # m 在原文里既可能是米（dimension）也可能是分钟的随手缩写；本字典 duration 只收 min/s/h/d，
    # 所以不能「顺手」把 m 当米——时长写成 5 米比报错更难查。
    "m": "米（dimension）/ 分钟的随手缩写（本字典 duration 只收 min）",
    "t": "吨（load，单位）与温度参数别名 t 同形",
    # g 既可能是加速度 g（9.80665 m/s²）也可能是质量克；gal 既可能是 Gal 也可能是加仑。
    # 两者在本字典里只有加速度含义，无键时一律拒绝，宁可报错也不猜（猜错是千倍量级）。
    "g": "加速度 g（acceleration）/ 质量克（本字典不支持克）",
    "gal": "重力加速度 Gal（acceleration）/ 加仑（本字典不支持加仑）",
}


def resolve_unit(text, key=None):
    """单位写法 -> (规范单位, 所属参数键)。无法识别或跨参数歧义时抛 ValueError。"""
    if key is not None and not isinstance(key, str):
        # 非字符串键在下面 `key not in unit_index` 会抛 TypeError: unhashable，
        # 而本函数对其他非法入参一律抛 ValueError，调用方按 ValueError 兜底会漏掉。
        raise ValueError(f"参数键必须是字符串，实际 {type(key).__name__}")
    unit_index = _build_indexes()[0]
    norm = _norm_text(text)
    if not norm:
        raise ValueError("单位不能为空。")
    if key is None and norm in AMBIGUOUS_UNITS:
        raise ValueError(
            f"单位 {text!r} 有歧义（{AMBIGUOUS_UNITS[norm]}），必须指定参数键。")
    if key is not None:
        if key not in unit_index:
            raise ValueError(f"未知参数键：{key}")
        unit = unit_index[key].get(norm)
        if unit is None:
            raise ValueError(f"参数 {key} 不支持单位 {text!r}，可用：{', '.join(PARAMETERS[key]['units'])}")
        return unit, key

    hits = [(unit, k) for k, table in unit_index.items() if (unit := table.get(norm)) is not None]
    if not hits:
        raise ValueError(f"无法识别的单位：{text!r}")
    keys = {k for _, k in hits}
    if len(keys) > 1:
        raise ValueError(f"单位 {text!r} 在多个参数下都存在（{', '.join(sorted(keys))}），必须指定参数键。")
    return hits[0]


def convert(value, from_unit, to_unit, key=None):
    """确定性换算：value 从 from_unit 换到 to_unit，返回 float。

    禁止跨参数换算（如把 Hz 换成 mm）；温度走偏移换算，不是简单乘系数。
    """
    number = _as_number(value)
    src_unit, src_key = resolve_unit(from_unit, key)
    dst_unit, dst_key = resolve_unit(to_unit, key or src_key)
    if src_key != dst_key:
        raise ValueError(f"不支持跨参数换算：{src_key} -> {dst_key}")
    factor_src, offset_src = PARAMETERS[src_key]["units"][src_unit]
    factor_dst, offset_dst = PARAMETERS[dst_key]["units"][dst_unit]
    base = number * factor_src + offset_src
    result = (base - offset_dst) / factor_dst
    # 输入有限不代表结果有限：1e308 GHz 乘 1e9 直接溢出成 inf，序列化成 JSON 就是
    # `Infinity`（非法 JSON，客户端 JSON.parse 会失败），流进匹配还会污染 gaps/delta。
    if not math.isfinite(result):
        raise ValueError(
            f"换算溢出：{value!r} {src_unit} -> {dst_unit} 超出可表示范围")
    # 消掉 47.99999999999999 这类浮点噪声；用 12 位有效数字而不是固定小数位，
    # 否则 1 s -> 0.000278 h 这种小值会被截得再换回来对不上。
    return float(f"{result:.12g}")


def to_canonical(value, unit, key):
    """把值换到该参数的基准单位。"""
    canonical = PARAMETERS[key]["canonical_unit"]
    return convert(value, unit, canonical, key)


def conversion_assumptions(key, *units):
    """换算里隐含的假设，必须回给调用方。

    只有「质量当力算」一种：原文「箱体负载 500 kg」通常指质量，按 kgf 换成 N 是
    设备载荷语境的约定。不告知，调用方会当成无损换算。

    units 允许是录入原文（「公斤」「KG」「吨」）：这里先归一到规范单位再比对。
    只认 'kg' / 't' 字面量会漏掉最常见的中文写法——canonical 已按 kgf 换成 N，
    assumptions 却是空的，下游照样把质量当力当成无损换算。
    """
    if key != "load":
        return []
    resolved = set()
    for unit in units:
        if unit in (None, ""):
            continue
        try:
            resolved.add(resolve_unit(unit, key)[0])
        except (ValueError, TypeError):
            # 认不出来就当作没有假设：这里只负责提示，不该让调用方失败
            continue
    if resolved & {"kg", "t"}:
        return ["kg_as_kgf"]
    return []


def parse_quantity(text, key=None):
    """解析 '85度' / '2天' / '-55 °C' / '5℃/min' 这类片段。

    返回 dict(key, unit, value, canonical_value, canonical_unit, assumptions)；
    解析不出（含单位有歧义）则返回 None。
    这是给历史文本/Excel 导入用的归一入口，宁可返回 None 也不猜。
    """
    match = _QUANTITY_RE.match(str(text or ""))
    if not match:
        return None
    raw_value, unit_text = match.group(1), match.group(2)
    if not unit_text:
        return None
    try:
        unit, key = resolve_unit(unit_text, key)
    except ValueError:
        return None
    try:
        # `_as_number` 对非有限数与超长数字串（float("9"*400) = inf）抛 ValueError，
        # `to_canonical` 可能因换算溢出抛 ValueError：两者都只该让本片段解析失败，
        # 不能让 500 冒到 API 层——这是「宁可返回 None 也不猜」的入口契约。
        value = _as_number(raw_value)
        canonical_value = to_canonical(value, unit, key)
    except (ValueError, TypeError):
        return None
    assumptions = conversion_assumptions(key, unit)
    return {
        "key": key,
        "unit": unit,
        "value": value,
        "canonical_unit": PARAMETERS[key]["canonical_unit"],
        "canonical_value": canonical_value,
        "assumptions": assumptions,
        "dictionary_version": DICTIONARY_VERSION,
    }


def describe(key):
    """给 API/前端用的单参数说明。"""
    spec = PARAMETERS[key]
    return {
        "key": key,
        "label_zh": spec["label_zh"],
        "canonical_unit": spec["canonical_unit"],
        "units": list(spec["units"]),
        "aliases": list(spec["aliases"]),
        "dictionary_version": DICTIONARY_VERSION,
    }


def describe_all():
    return [describe(key) for key in PARAMETER_KEYS]


def _as_number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"不是有效数值：{value!r}") from None
    if not math.isfinite(number):
        raise ValueError(f"不是有效数值：{value!r}")
    return number
