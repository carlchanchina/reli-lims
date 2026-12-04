"""parameter_api 的契约测试：可预期失败一律返回 {ok:false}，不抛 500。

这些用例离线跑（用最小的假 frappe 模块），覆盖三类此前会打成 500 的入参：
歧义单位、非字符串参数、无键解析。
"""
import importlib
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _install_fake_frappe():
    """把最小的 frappe 塞进 sys.modules，只提供 API 模块 import 期与调用期用到的东西。"""
    fake = types.ModuleType("frappe")
    fake.whitelist = lambda *args, **kwargs: (lambda func: func)
    fake.DoesNotExistError = type("DoesNotExistError", (Exception,), {})
    fake.PermissionError = type("PermissionError", (Exception,), {})
    fake.flags = {}
    fake.throw = lambda message: (_ for _ in ()).throw(RuntimeError(message))
    fake.get_doc = lambda *args, **kwargs: None
    previous = sys.modules.get("frappe")
    sys.modules["frappe"] = fake
    return previous


_previous_frappe = _install_fake_frappe()
from reli_lims import parameter_api


def tearDownModule():
    """跑完本模块就把假 frappe 摘掉。

    `unittest discover` 在同一个进程里跑所有模块，假 frappe 若留在 sys.modules，
    后面所有模块都会带它跑（例如 standard_interpretation 的门禁测试会被假 throw 劫持）。
    """
    if _previous_frappe is None:
        sys.modules.pop("frappe", None)
    else:
        sys.modules["frappe"] = _previous_frappe
    # 模块级 `import frappe` 已经把假模块绑到 parameter_api.frappe 上，只恢复 sys.modules
    # 不够——后续测试经 parameter_api 调用仍会拿到假 get_doc（静默返回 None）。
    try:
        importlib.reload(parameter_api)
    except ImportError:
        # 离线环境本来没有 frappe，没法 reload 成真的；置 None 比留假对象诚实：
        # 后续误用会立刻 AttributeError，而不是被假模块掩盖。
        parameter_api.frappe = None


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


if __name__ == "__main__":
    unittest.main()
