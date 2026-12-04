"""设备物理规格校验与匹配的离线单测（不依赖 Frappe 运行时）。"""
import json
import unittest
from datetime import date, timedelta
from pathlib import Path

from reli_lims import equipment_spec


def row(**values):
    base = {
        "parameter_key": "temperature",
        "axis": None,
        "relation": "range",
        "min_value": -40,
        "max_value": 180,
        "nominal_value": None,
        "tolerance": None,
        "unit": "°C",
        "test_condition": "空载",
        "source": "manufacturer_datasheet",
        "notes": None,
    }
    base.update(values)
    return base


class DocumentRow:
    """模拟 Frappe 子表行：只支持属性访问，getattr 取不到时给 None（不是 KeyError）。

    生产走的是这条路径；之前所有用例都用 dict，`or default` 把 0 当空的分支完全没被覆盖。
    """

    def __init__(self, **values):
        self._values = dict(values)

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return self._values.get(name)


def doc_row(**values):
    return DocumentRow(**row(**values))


class TestDocumentRowInputs(unittest.TestCase):
    """0 值必须原样保留：0 °C 下限、0 容差都是合法输入。"""

    def test_zero_lower_bound_is_kept(self):
        self.assertEqual(equipment_spec.validate_spec_row(doc_row(min_value=0, max_value=100)), [])
        self.assertEqual(equipment_spec.bounds(doc_row(min_value=0, max_value=100)),
                         (0.0, 100.0, "°C"))

    def test_zero_tolerance_is_kept(self):
        self.assertEqual(equipment_spec.validate_spec_row(
            doc_row(relation="nominal_tolerance", nominal_value=25, tolerance=0)), [])

    def test_zero_lower_bound_does_not_match_below_range(self):
        # 0 °C 下限的箱体不能判成满足 -70 °C
        match_type, gaps = equipment_spec.covers(
            doc_row(min_value=0, max_value=100), {"parameter_key": "temperature", "value": -70, "unit": "°C"})
        self.assertEqual(match_type, "out_of_scope")
        self.assertEqual(gaps[0]["delta"], 70.0)

    def test_zero_lower_bound_fingerprint_matches_kelvin(self):
        self.assertEqual(
            equipment_spec.fingerprint([doc_row(min_value=0, max_value=100)]),
            equipment_spec.fingerprint([doc_row(unit="K", min_value=273.15, max_value=373.15)]),
        )

    def test_dict_and_document_rows_agree(self):
        self.assertEqual(equipment_spec.bounds(row(min_value=0, max_value=100)),
                         equipment_spec.bounds(doc_row(min_value=0, max_value=100)))


class TestValidateSpecRow(unittest.TestCase):
    def test_valid_range_row(self):
        self.assertEqual(equipment_spec.validate_spec_row(row()), [])

    def test_range_requires_both_bounds(self):
        errors = equipment_spec.validate_spec_row(row(max_value=None))
        self.assertTrue(any("必须同时填下限与上限" in e for e in errors))

    def test_min_greater_than_max_rejected(self):
        errors = equipment_spec.validate_spec_row(row(min_value=180, max_value=-40))
        self.assertTrue(any("大于上限" in e for e in errors))

    def test_single_value_requires_nominal_not_lower_bound(self):
        # 只填下限历史上能过校验但 bounds 只认标称值，会退化成 min_only 并静默判 exact
        errors = equipment_spec.validate_spec_row(row(relation="single_value", nominal_value=None, min_value=5))
        self.assertTrue(any("必须填标称值" in e for e in errors))
        self.assertEqual(equipment_spec.validate_spec_row(
            row(relation="single_value", min_value=None, max_value=None, nominal_value=5)), [])

    def test_single_value_without_nominal_raises_instead_of_degrading(self):
        with self.assertRaises(ValueError):
            equipment_spec.bounds(row(relation="single_value", nominal_value=None, min_value=5))

    def test_invalid_row_is_not_reported_as_exact(self):
        results = equipment_spec.coverage(
            [row(relation="single_value", nominal_value=None, min_value=5, parameter_key="dimension", unit="mm")],
            [{"parameter_key": "dimension", "value": 500, "unit": "mm"}])
        self.assertEqual(results[0]["match_type"], "out_of_scope")
        self.assertEqual(results[0]["gaps"][0]["reason"], "spec_invalid")

    def test_unknown_parameter_rejected(self):
        errors = equipment_spec.validate_spec_row(row(parameter_key="hardness"))
        self.assertTrue(any("不在参数字典中" in e for e in errors))

    def test_unit_must_belong_to_parameter(self):
        errors = equipment_spec.validate_spec_row(row(unit="%RH"))
        self.assertTrue(any("不支持单位" in e for e in errors))

    def test_nominal_tolerance_requires_both(self):
        errors = equipment_spec.validate_spec_row(
            row(relation="nominal_tolerance", nominal_value=600, tolerance=None))
        self.assertTrue(any("必须填标称值与容差" in e for e in errors))

    def test_single_value_requires_nominal(self):
        errors = equipment_spec.validate_spec_row(
            row(relation="single_value", min_value=None, max_value=None, nominal_value=None))
        self.assertTrue(any("必须填标称值" in e for e in errors))

    def test_axis_only_allowed_for_dimension(self):
        errors = equipment_spec.validate_spec_row(row(axis="width"))
        self.assertTrue(any("只有尺寸" in e for e in errors))
        self.assertEqual(equipment_spec.validate_spec_row(
            row(parameter_key="dimension", axis="width", unit="mm")), [])

    def test_duplicate_parameter_axis_rejected(self):
        errors = equipment_spec.validate_specs([
            row(parameter_key="dimension", axis="width", unit="mm"),
            row(parameter_key="dimension", axis="width", unit="mm"),
        ])
        self.assertTrue(any("重复" in e for e in errors))
        # 不同轴不算重复
        self.assertEqual(equipment_spec.validate_specs([
            row(parameter_key="dimension", axis="width", unit="mm"),
            row(parameter_key="dimension", axis="height", unit="mm"),
        ]), [])


class TestBounds(unittest.TestCase):
    def test_bounds_normalized_to_canonical_unit(self):
        low, high, unit = equipment_spec.bounds(row(unit="K", min_value=233.15, max_value=453.15))
        self.assertEqual(unit, "°C")
        self.assertAlmostEqual(low, -40.0, places=6)
        self.assertAlmostEqual(high, 180.0, places=6)

    def test_nominal_tolerance_expands_to_bounds(self):
        low, high, _ = equipment_spec.bounds(
            row(relation="nominal_tolerance", nominal_value=600, tolerance=5, min_value=None, max_value=None))
        self.assertEqual((low, high), (595.0, 605.0))

    def test_unknown_parameter_raises(self):
        with self.assertRaises(ValueError):
            equipment_spec.bounds(row(parameter_key="hardness"))


class TestCovers(unittest.TestCase):
    def test_value_inside_range_is_exact(self):
        match_type, gaps = equipment_spec.covers(
            row(), {"parameter_key": "temperature", "value": 85, "unit": "°C"})
        self.assertEqual((match_type, gaps), ("exact", []))

    def test_value_below_range_reports_delta(self):
        match_type, gaps = equipment_spec.covers(
            row(), {"parameter_key": "temperature", "value": -70, "unit": "°C"})
        self.assertEqual(match_type, "out_of_scope")
        self.assertEqual(gaps[0]["delta"], 30.0)
        self.assertEqual(gaps[0]["equipment"], -40.0)

    def test_requirement_in_fahrenheit_is_converted_before_comparison(self):
        match_type, gaps = equipment_spec.covers(
            row(), {"parameter_key": "temperature", "value": 176, "unit": "°F"})
        self.assertEqual((match_type, gaps), ("exact", []))

    def test_max_only_spec(self):
        spec = row(parameter_key="ramp_rate", relation="max_only", min_value=None,
                   max_value=5, unit="°C/min")
        self.assertEqual(equipment_spec.covers(
            spec, {"parameter_key": "ramp_rate", "value": 3, "unit": "°C/min"})[0], "exact")
        match_type, gaps = equipment_spec.covers(
            spec, {"parameter_key": "ramp_rate", "value": 8, "unit": "°C/min"})
        self.assertEqual(match_type, "out_of_scope")
        self.assertEqual(gaps[0]["delta"], 3.0)

    def test_unknown_unit_is_out_of_scope_not_guessed(self):
        match_type, gaps = equipment_spec.covers(
            row(), {"parameter_key": "temperature", "value": 85, "unit": "硬度"})
        self.assertEqual(match_type, "out_of_scope")
        self.assertEqual(gaps[0]["reason"], "unknown_unit")

    def test_unknown_parameter_is_out_of_scope(self):
        match_type, gaps = equipment_spec.covers(
            row(), {"parameter_key": "hardness", "value": 50, "unit": "HRC"})
        self.assertEqual((match_type, gaps[0]["reason"]), ("out_of_scope", "unknown_parameter"))


class TestCoverage(unittest.TestCase):
    def test_missing_parameter_is_probable_not_satisfied(self):
        results = equipment_spec.coverage(
            [row()], [{"parameter_key": "humidity", "min": 10, "max": 98, "unit": "%RH"}])
        self.assertEqual(results[0]["match_type"], "probable")
        self.assertEqual(results[0]["gaps"][0]["reason"], "spec_missing")

    def test_best_candidate_wins(self):
        rows = [
            row(min_value=-70, max_value=100),
            row(min_value=-40, max_value=180),
        ]
        results = equipment_spec.coverage(
            rows, [{"parameter_key": "temperature", "value": 150, "unit": "°C"}])
        self.assertEqual(results[0]["match_type"], "exact")


class TestCoverageSelection(unittest.TestCase):
    def test_smallest_gap_candidate_is_reported(self):
        rows = [
            row(name="EQ-0001", min_value=-40, max_value=100),
            row(name="EQ-0002", min_value=-40, max_value=175),
        ]
        results = equipment_spec.coverage(
            rows, [{"parameter_key": "temperature", "value": 180, "unit": "°C"}])
        self.assertEqual(results[0]["match_type"], "out_of_scope")
        self.assertEqual(results[0]["equipment_ref"], "EQ-0002")
        self.assertEqual(results[0]["gaps"][0]["delta"], 5.0)

    def test_condition_is_carried_out_for_human_review(self):
        results = equipment_spec.coverage(
            [row(test_condition="空载，25 °C")],
            [{"parameter_key": "temperature", "value": 85, "unit": "°C"}])
        self.assertEqual(results[0]["test_condition"], "空载，25 °C")

    def test_missing_spec_has_no_equipment_ref(self):
        results = equipment_spec.coverage(
            [row()], [{"parameter_key": "load", "value": 500, "unit": "N"}])
        self.assertIsNone(results[0]["equipment_ref"])


class TestCalibrationStatus(unittest.TestCase):
    def test_boundaries(self):
        today = date(2026, 12, 4)
        self.assertEqual(equipment_spec.calibration_status(today + timedelta(days=90), today), "valid")
        self.assertEqual(equipment_spec.calibration_status(today + timedelta(days=30), today), "expiring_soon")
        self.assertEqual(equipment_spec.calibration_status(today, today), "expiring_soon")
        self.assertEqual(equipment_spec.calibration_status(today - timedelta(days=1), today), "expired")
        self.assertEqual(equipment_spec.calibration_status(None, today), "unknown")
        self.assertEqual(equipment_spec.calibration_status("", today), "unknown")

    def test_accepts_iso_strings(self):
        self.assertEqual(equipment_spec.calibration_status("2027-03-17", "2026-12-04"), "valid")
        self.assertEqual(equipment_spec.calibration_status("not-a-date", "2026-12-04"), "unknown")


class TestFingerprint(unittest.TestCase):
    def test_stable_and_order_independent(self):
        first = row()
        second = row(parameter_key="humidity", min_value=10, max_value=98, unit="%RH")
        self.assertEqual(
            equipment_spec.fingerprint([first, second]),
            equipment_spec.fingerprint([second, first]),
        )

    def test_changes_when_value_changes(self):
        self.assertNotEqual(
            equipment_spec.fingerprint([row(max_value=180)]),
            equipment_spec.fingerprint([row(max_value=150)]),
        )

    def test_same_physical_range_in_different_units_is_same_fingerprint(self):
        self.assertEqual(
            equipment_spec.fingerprint([row()]),
            equipment_spec.fingerprint([row(unit="K", min_value=233.15, max_value=453.15)]),
        )

    def test_zero_lower_bound_does_not_leak_minus_zero(self):
        # 0 °C 与 273.15 K 换算后是 0.0 而不是 -0.0，二者指纹必须相同
        celsius = row(min_value=0, max_value=100)
        kelvin = row(unit="K", min_value=273.15, max_value=373.15)
        self.assertEqual(equipment_spec.fingerprint([celsius]),
                         equipment_spec.fingerprint([kelvin]))
        self.assertEqual(equipment_spec.bounds(celsius)[0], 0.0)

    def test_invalid_rows_are_skipped_instead_of_raising(self):
        broken = row(unit="%RH")  # 温度参数配湿度单位
        self.assertTrue(equipment_spec.fingerprint([broken]))
        self.assertEqual(
            equipment_spec.fingerprint([broken, row()]),
            equipment_spec.fingerprint([row()]),
        )


class TestDocTypeOptionsParity(unittest.TestCase):
    """DocType 的 Select 选项是手抄的，必须和参数字典/规格常量对齐，否则 UI 存得进、匹配算不出。"""

    def setUp(self):
        path = (Path(__file__).resolve().parent.parent / "reli_lims" / "reli_lims" / "doctype"
                / "laboratory_equipment_spec" / "laboratory_equipment_spec.json")
        self.doc = json.loads(path.read_text(encoding="utf-8"))
        self.fields = {f["fieldname"]: f for f in self.doc["fields"]}

    def options(self, fieldname):
        return [opt for opt in (self.fields[fieldname].get("options") or "").split("\n") if opt]

    def test_parameter_key_options(self):
        from reli_lims import parameter_dictionary

        self.assertEqual(self.options("parameter_key"), list(parameter_dictionary.PARAMETER_KEYS))

    def test_axis_options(self):
        from reli_lims import parameter_dictionary

        self.assertEqual(self.options("axis"), list(parameter_dictionary.DIMENSION_AXES))

    def test_relation_and_source_options(self):
        self.assertEqual(self.options("relation"), list(equipment_spec.SPEC_RELATIONS))
        self.assertEqual(self.options("source"), list(equipment_spec.SPEC_SOURCES))


if __name__ == "__main__":
    unittest.main()
