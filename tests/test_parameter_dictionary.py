"""参数字典的离线单测（不依赖 Frappe 运行时）。

覆盖 issue #36 点名的三类：别名归一、单位换算（2 天→48 h、85 度→85 °C）、
字典自身的一致性（别名不重复、基准单位存在、换算系数合法）。
"""
import unittest

from reli_lims import parameter_dictionary as dictionary


class TestNormalizeKey(unittest.TestCase):
    def test_chinese_and_english_aliases(self):
        cases = {
            "温度": "temperature",
            "试验温度": "temperature",
            "temp": "temperature",
            "Temperature": "temperature",
            "相对湿度": "humidity",
            "RH": "humidity",
            "湿度": "humidity",
            "保持时间": "duration",
            "duration": "duration",
            "升温速率": "ramp_rate",
            "温变速率": "ramp_rate",
            "ramp rate": "ramp_rate",
            "频率": "frequency",
            "加速度": "acceleration",
            "长": "dimension",
            "宽": "dimension",
            "载荷": "load",
            "负荷": "load",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(dictionary.normalize_key(text), expected)

    def test_suffix_and_key_forms(self):
        self.assertEqual(dictionary.normalize_key("温度值"), "temperature")
        self.assertEqual(dictionary.normalize_key("试验参数"), None)
        self.assertEqual(dictionary.normalize_key("temperature"), "temperature")
        self.assertEqual(dictionary.normalize_key("  Tempe-rature "), "temperature")

    def test_unknown_returns_none_instead_of_guessing(self):
        for text in ("", None, "盐雾等级", "颜色", 42):
            with self.subTest(text=text):
                self.assertIsNone(dictionary.normalize_key(text))


class TestConvert(unittest.TestCase):
    def test_days_to_hours(self):
        self.assertEqual(dictionary.convert(2, "天", "h", "duration"), 48.0)
        self.assertEqual(dictionary.convert(48, "h", "d", "duration"), 2.0)
        self.assertEqual(dictionary.convert(90, "min", "h", "duration"), 1.5)

    def test_degree_alias_to_celsius(self):
        self.assertEqual(dictionary.convert(85, "度", "°C", "temperature"), 85.0)
        self.assertEqual(dictionary.convert(85, "摄氏度", "°C", "temperature"), 85.0)
        # NFKC 会把全角 ℃ 折成 °C，两种写法必须同解
        self.assertEqual(dictionary.convert(85, "℃", "°C", "temperature"), 85.0)

    def test_temperature_offset_is_not_a_plain_factor(self):
        self.assertAlmostEqual(dictionary.convert(-40, "°F", "°C", "temperature"), -40.0, places=6)
        self.assertAlmostEqual(dictionary.convert(273.15, "K", "°C", "temperature"), 0.0, places=6)
        self.assertAlmostEqual(dictionary.convert(100, "°C", "K", "temperature"), 373.15, places=6)

    def test_acceleration_and_load(self):
        self.assertAlmostEqual(dictionary.convert(1, "g", "m/s²", "acceleration"), 9.80665, places=6)
        self.assertAlmostEqual(dictionary.convert(500, "kg", "N", "load"), 4903.325, places=6)
        self.assertAlmostEqual(dictionary.convert(1, "kN", "kgf", "load"), 101.971621, places=5)

    def test_ramp_rate_units(self):
        self.assertAlmostEqual(dictionary.convert(60, "°C/h", "°C/min", "ramp_rate"), 1.0, places=6)
        self.assertAlmostEqual(dictionary.convert(5, "K/min", "°C/min", "ramp_rate"), 5.0, places=6)
        self.assertAlmostEqual(dictionary.convert(1, "°C/s", "°C/min", "ramp_rate"), 60.0, places=6)

    def test_cross_parameter_conversion_is_rejected(self):
        with self.assertRaises(ValueError):
            dictionary.convert(1, "Hz", "mm")
        with self.assertRaises(ValueError):
            dictionary.convert(1, "mm", "h", "dimension")

    def test_ambiguous_unit_requires_parameter(self):
        # m 在真实文本里既是米也是分钟：无参数键时必须报歧义，不能默认按米算
        with self.assertRaises(ValueError) as ctx:
            dictionary.resolve_unit("m")
        self.assertIn("歧义", str(ctx.exception))
        # 给了参数键就确定
        self.assertEqual(dictionary.resolve_unit("m", "dimension"), ("m", "dimension"))
        with self.assertRaises(ValueError):
            dictionary.resolve_unit("m", "duration")
        # parse_quantity 走无键路径，因此「保持 5m」直接判为解析失败而不是算成 5 米
        self.assertIsNone(dictionary.parse_quantity("5m"))
        self.assertEqual(dictionary.parse_quantity("5m", "dimension")["canonical_value"], 5000.0)

    def test_load_kg_assumption_is_reported(self):
        parsed = dictionary.parse_quantity("500kg")
        self.assertEqual(parsed["key"], "load")
        self.assertIn("kg_as_kgf", parsed["assumptions"])
        self.assertAlmostEqual(parsed["canonical_value"], 4903.325)

    def test_invalid_number_rejected(self):
        for value in ("abc", None, float("nan"), float("inf")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                dictionary.convert(value, "h", "min", "duration")


class TestParseQuantity(unittest.TestCase):
    def test_common_fragments(self):
        parsed = dictionary.parse_quantity("2天")
        self.assertEqual(parsed["key"], "duration")
        self.assertEqual(parsed["canonical_value"], 48.0)
        self.assertEqual(parsed["canonical_unit"], "h")

        parsed = dictionary.parse_quantity("85度")
        self.assertEqual(parsed["key"], "temperature")
        self.assertEqual(parsed["canonical_value"], 85.0)

        parsed = dictionary.parse_quantity("-55 °C")
        self.assertEqual(parsed["value"], -55.0)
        self.assertEqual(parsed["key"], "temperature")

        parsed = dictionary.parse_quantity("5℃/min")
        self.assertEqual(parsed["key"], "ramp_rate")
        self.assertEqual(parsed["unit"], "°C/min")

    def test_unparseable_returns_none(self):
        for text in ("85", "abc", "", None, "约 85 度左右"):
            with self.subTest(text=text):
                self.assertIsNone(dictionary.parse_quantity(text))


class TestDictionaryIntegrity(unittest.TestCase):
    def test_keys_align_with_schema_enum(self):
        self.assertEqual(
            dictionary.PARAMETER_KEYS,
            ("temperature", "humidity", "duration", "ramp_rate",
             "frequency", "acceleration", "dimension", "load"),
        )

    def test_every_parameter_is_describable(self):
        for key in dictionary.PARAMETER_KEYS:
            with self.subTest(key=key):
                spec = dictionary.PARAMETERS[key]
                self.assertTrue(spec["label_zh"])
                self.assertIn(spec["canonical_unit"], spec["units"])
                self.assertTrue(spec["aliases"])
                described = dictionary.describe(key)
                self.assertEqual(described["dictionary_version"], dictionary.DICTIONARY_VERSION)
                self.assertIn(spec["canonical_unit"], described["units"])

    def test_aliases_do_not_collide_across_parameters(self):
        owner = {}
        for key in dictionary.PARAMETER_KEYS:
            for alias in dictionary.PARAMETERS[key]["aliases"] + [key]:
                norm = dictionary._norm_text(alias)
                previous = owner.get(norm)
                self.assertIn(
                    previous, (None, key),
                    f"别名 {alias!r} 同时映射到 {previous} 和 {key}",
                )
                owner[norm] = key

    def test_units_are_convertible_to_canonical(self):
        for key in dictionary.PARAMETER_KEYS:
            canonical = dictionary.PARAMETERS[key]["canonical_unit"]
            for unit in dictionary.PARAMETERS[key]["units"]:
                with self.subTest(key=key, unit=unit):
                    converted = dictionary.convert(1, unit, canonical, key)
                    # 换算结果本身保留 6 位小数，回程允许 4 位以内的显示误差
                    self.assertAlmostEqual(
                        dictionary.convert(converted, canonical, unit, key), 1.0, places=4)

    def test_categories_and_axes_cover_schema_enums(self):
        self.assertEqual(len(dictionary.EQUIPMENT_CATEGORIES), 11)
        self.assertIn("other", dictionary.EQUIPMENT_CATEGORIES)
        self.assertEqual(
            dictionary.DIMENSION_AXES,
            ("length", "width", "height", "depth", "diameter", "diagonal", "other"),
        )


if __name__ == "__main__":
    unittest.main()
