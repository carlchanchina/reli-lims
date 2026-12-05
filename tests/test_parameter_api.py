"""parameter_api 的契约测试：可预期失败一律返回 {ok:false}，不抛 500。

这些用例离线跑（用最小的假 frappe 模块），覆盖三类此前会打成 500 的入参：
歧义单位、非字符串参数、无键解析。
"""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _install_fake_frappe():
    """把最小的 frappe 塞进 sys.modules，只提供 API 模块 import 期与调用期用到的东西。

    本模块是离线契约测试，需要完全可控的 fake，所以无条件覆盖并**保存原值**，
    由 tearDownModule 精确恢复——否则装了真 Frappe 的机器上会一直遮蔽真实模块。
    `__version__` 也给上：别的测试可能拿它做守卫。
    """
    previous = sys.modules.get("frappe")
    fake = types.ModuleType("frappe")
    fake.__version__ = "15.0.0"
    fake.whitelist = lambda *args, **kwargs: (lambda func: func)
    fake.DoesNotExistError = type("DoesNotExistError", (Exception,), {})
    fake.PermissionError = type("PermissionError", (Exception,), {})
    fake.flags = {}
    fake.throw = lambda message: (_ for _ in ()).throw(RuntimeError(message))
    fake.get_doc = lambda *args, **kwargs: None
    sys.modules["frappe"] = fake
    return previous


parameter_api = None
_previous_frappe = None


def setUpModule():
    """假 frappe 在**开始跑本模块时**才装。

    `unittest discover` 是先导入全部测试模块再逐个执行；若在 import 期装，从那一刻起
    所有模块看到的 sys.modules["frappe"] 都是假的（本模块按文件名字母序偏前，
    test_standard_interpretation 等都会被波及）。放到这里，影响面就只剩本模块用例。
    """
    global parameter_api, _previous_frappe
    _previous_frappe = _install_fake_frappe()
    module = sys.modules.get("reli_lims.parameter_api")
    if module is None:
        from reli_lims import parameter_api as module
    # 复用别人已导入的实例时，同步它的 frappe 全局，否则测试改的是 sys.modules 里的
    # 假模块、调用却走另一个对象（第 7 轮踩过）。
    module.frappe = sys.modules["frappe"]
    parameter_api = module


def tearDownModule():
    """跑完本模块就把假 frappe 摘掉。

    `unittest discover` 在同一个进程里跑所有模块，假 frappe 若留在 sys.modules，
    后面所有模块都会带它跑（例如 standard_interpretation 的门禁测试会被假 throw 劫持）。
    """
    if _previous_frappe is None:
        sys.modules.pop("frappe", None)
    else:
        sys.modules["frappe"] = _previous_frappe
    # 模块级 `import frappe` 已把假模块绑到 parameter_api.frappe 上：只恢复 sys.modules
    # 不够，模块全局也要跟着指回去（可能是别人的 fake、真 Frappe，或确实没有）。
    parameter_api.frappe = sys.modules.get("frappe")


class TestConvertValueContract(unittest.TestCase):
    def test_ambiguous_target_unit_does_not_raise(self):
        # convert() 成功后如果用 None 重新解析目标单位，m / t 会抛未捕获 ValueError（500）
        for args in ((1, "mm", "m"), (1, "kgf", "t")):
            result = parameter_api.convert_value(*args)
            self.assertTrue(result["ok"], result)
            self.assertIn("parameter", result)

    def test_cross_parameter_conversion_is_rejected(self):
        result = parameter_api.convert_value(1, "mm", "kg")
        self.assertFalse(result["ok"])
        self.assertIn("不支持", result["message"])

    def test_non_string_parameter_is_rejected(self):
        result = parameter_api.convert_value(1, "mm", "m", ["dimension"])
        self.assertFalse(result["ok"])
        self.assertIn("parameter 必须是字符串", result["message"])

    def test_load_mass_conversion_reports_assumption(self):
        # kg/t 按 kgf 换成 N 是约定，必须回给调用方，否则会被当成无损换算
        result = parameter_api.convert_value(500, "kg", "N")
        self.assertTrue(result["ok"])
        self.assertEqual(result["assumptions"], ["kg_as_kgf"])

    def test_temperature_conversion_has_no_assumption(self):
        result = parameter_api.convert_value(0, "°C", "K")
        self.assertTrue(result["ok"])
        self.assertEqual(result["value"], 273.15)
        self.assertEqual(result["assumptions"], [])


class TestParseContract(unittest.TestCase):
    def test_ambiguous_unit_needs_parameter_key(self):
        self.assertFalse(parameter_api.parse("5m")["ok"])
        ok = parameter_api.parse("5m", "dimension")
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["key"], "dimension")

    def test_parameter_key_must_be_string(self):
        self.assertFalse(parameter_api.parse("5m", ["dimension"])["ok"])

    def test_plain_fragment_still_parses(self):
        result = parameter_api.parse("2天")
        self.assertTrue(result["ok"])
        self.assertEqual(result["canonical_value"], 48)

    def test_overflowing_magnitude_does_not_raise(self):
        # 400 位数字：float() 得到 inf，_as_number 抛 ValueError。必须在解析入口收住，
        # 否则 parse_quantity 的异常会一路冒到 whitelisted 方法变成 500。
        self.assertFalse(parameter_api.parse("9" * 400 + "h")["ok"])

    def test_overflowing_conversion_does_not_raise(self):
        # 1e308 GHz -> Hz 溢出成 inf：Infinity 不是合法 JSON，客户端 JSON.parse 会失败
        result = parameter_api.parse("9" * 308 + "GHz")
        self.assertFalse(result["ok"])


class TestConvertOverflowContract(unittest.TestCase):
    def test_conversion_overflow_is_reported_not_returned_as_infinity(self):
        result = parameter_api.convert_value(1e308, "GHz", "Hz")
        self.assertFalse(result["ok"])
        self.assertIn("溢出", result["message"])

    def test_non_finite_input_is_rejected(self):
        for raw in (float("nan"), float("inf")):
            self.assertFalse(parameter_api.convert_value(raw, "°C", "K")["ok"], raw)


class _FakeAsset:
    def __init__(self, rows, values=None, permission_error=None):
        self.name = "EQ-001"
        self.asset_name = "高低温试验箱"
        self.values = values if values is not None else {
            "custom_reli_specs": rows,
            "custom_reli_laboratory": "LAB-01",
            "custom_reli_category": "climate",
            "custom_reli_calibration_until": None,
        }
        self._permission_error = permission_error

    def check_permission(self, perm):
        if self._permission_error is not None:
            raise self._permission_error

    def get(self, name):
        return self.values.get(name)


class TestEquipmentSpecsContract(unittest.TestCase):
    """equipment_specs 是唯一读 Asset 并做权限检查的只读接口（第 7 轮评审建议补契约用例）。"""

    def setUp(self):
        # 必须用 parameter_api 实际绑定的那个对象：discover 下 sys.modules["frappe"]
        # 可能已被别的测试换成另一个 fake，两者的 get_doc 不是同一个。
        self.frappe = parameter_api.frappe
        self._original_get_doc = self.frappe.get_doc

    def tearDown(self):
        self.frappe.get_doc = self._original_get_doc

    def _serve(self, asset):
        self.frappe.get_doc = lambda *args, **kwargs: asset

    def test_missing_asset_returns_ok_false(self):
        def raise_missing(*args, **kwargs):
            raise self.frappe.DoesNotExistError("not found")

        self.frappe.get_doc = raise_missing
        result = parameter_api.equipment_specs("NOPE")
        self.assertFalse(result["ok"])
        self.assertIn("设备不存在", result["message"])

    def test_permission_error_is_raised_not_disguised_as_ok_false(self):
        # 403 必须让调用方看见：把「没权限读」伪装成「没有规格」会让 Agent 把受限设备当空规格匹配
        denial = self.frappe.PermissionError("nope")
        self._serve(_FakeAsset([], permission_error=denial))
        with self.assertRaises(self.frappe.PermissionError):
            parameter_api.equipment_specs("EQ-001")

    def test_dirty_row_reports_canonical_error(self):
        dirty = _FakeAsset([{
            "parameter_key": "temperature", "relation": "range",
            "unit": "°C", "min_value": 0, "max_value": 0,
        }])
        self._serve(dirty)
        result = parameter_api.equipment_specs("EQ-001")
        self.assertTrue(result["ok"])
        self.assertIn("error", result["specs"][0]["canonical"])
        # 有一行算不出来的规格，指纹必须和「完全没有规格」不同，否则审计看不出被改坏
        self._serve(_FakeAsset([]))
        clean = parameter_api.equipment_specs("EQ-001")
        self.assertNotEqual(result["spec_fingerprint"], clean["spec_fingerprint"])

    def test_valid_row_exposes_canonical_and_assumptions(self):
        self._serve(_FakeAsset([{
            "parameter_key": "load", "relation": "range",
            "unit": "kg", "min_value": 0, "max_value": 500,
        }]))
        spec = parameter_api.equipment_specs("EQ-001")["specs"][0]
        self.assertEqual(spec["canonical"]["unit"], "N")
        self.assertEqual(spec["canonical"]["max"], 4903.325)
        # 质量当力算属于约定，必须回传，否则 #37 会把 500 kg 当 500 N 用
        self.assertEqual(spec["assumptions"], ["kg_as_kgf"])

    def test_chinese_mass_unit_keeps_assumption(self):
        # 「公斤」是最常见的录入写法；只认字面量 kg/t 会让 canonical 按 kgf 换成 N、
        # assumptions 却是空，下游照样当成无损换算
        for unit in ("公斤", "千克", "KG", "吨"):
            self._serve(_FakeAsset([{
                "parameter_key": "load", "relation": "range",
                "unit": unit, "min_value": 0, "max_value": 500,
            }]))
            spec = parameter_api.equipment_specs("EQ-001")["specs"][0]
            self.assertEqual(spec["assumptions"], ["kg_as_kgf"], unit)

    def test_force_unit_has_no_assumption(self):
        self._serve(_FakeAsset([{
            "parameter_key": "load", "relation": "range",
            "unit": "牛顿", "min_value": 0, "max_value": 500,
        }]))
        self.assertEqual(parameter_api.equipment_specs("EQ-001")["specs"][0]["assumptions"], [])


class TestMissingArguments(unittest.TestCase):
    """whitelisted 方法缺必填参数时，Python TypeError 会变成 500（第 8 轮评审建议）。

    参数给默认 None 并在函数内返回 {ok:false}，才符合本模块「可预期失败不抛 500」的契约。
    """

    def test_missing_required_arguments_return_ok_false(self):
        calls = (
            lambda: parameter_api.normalize_parameter(),
            lambda: parameter_api.convert_value(),
            lambda: parameter_api.parse(),
            lambda: parameter_api.equipment_specs(),
        )
        for call in calls:
            result = call()
            self.assertFalse(result["ok"])
            self.assertTrue(result["message"])


if __name__ == "__main__":
    unittest.main()
