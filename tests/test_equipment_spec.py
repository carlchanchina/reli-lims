"""设备物理规格校验与匹配的离线单测（不依赖 Frappe 运行时）。"""
import json
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path
from typing import ClassVar

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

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
        # 只声明了上限：数值在已声明一侧内也只能 probable（下限没声明，不能判满足）
        match_type, gaps = equipment_spec.covers(
            spec, {"parameter_key": "ramp_rate", "value": 3, "unit": "°C/min"})
        self.assertEqual(match_type, "probable")
        self.assertEqual(gaps[0]["reason"], "spec_low_unknown")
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


class TestOneSidedBounds(unittest.TestCase):
    """Frappe Float 列是 NOT NULL DEFAULT 0：空白边界落库后是 0.0，

    所以 bounds() 必须按 relation 决定有效边界，不能回读另一侧。
    """

    def test_min_only_ignores_stored_zero_max(self):
        # 设备载荷「>= 500 N」，max 列落库后为 0
        row_ = row(parameter_key="load", unit="N", relation="min_only", min_value=500, max_value=0)
        self.assertEqual(equipment_spec.bounds(row_), (500.0, None, "N"))
        # 同为单边的需求（>= 500 N）可以判满足，不会被落库的 0 误拒
        self.assertEqual(
            equipment_spec.covers(row_, {"parameter_key": "load", "min": 500, "unit": "N"})[0],
            "exact")
        # 单点需求需要两侧确认：上限没声明只能 probable
        self.assertEqual(
            equipment_spec.covers(row_, {"parameter_key": "load", "value": 600, "unit": "N"})[0],
            "probable")

    def test_max_only_ignores_stored_zero_min(self):
        # 设备「最高 85 °C」，min 列落库后为 0；-10 °C 的需求应判越界而不是判满足
        row_ = row(relation="max_only", min_value=0, max_value=85)
        self.assertEqual(equipment_spec.bounds(row_), (None, 85.0, "°C"))
        # 不能因为落库的 0 就把 -10 °C 判成满足，也不该判越界：下限压根没声明 → probable
        match_type, gaps = equipment_spec.covers(
            row_, {"parameter_key": "temperature", "value": -10, "unit": "°C"})
        self.assertEqual(match_type, "probable")
        self.assertEqual(gaps[0]["reason"], "spec_low_unknown")

    def test_max_only_fingerprint_differs_from_range_with_zero(self):
        self.assertNotEqual(
            equipment_spec.fingerprint([row(relation="max_only", min_value=0, max_value=5)]),
            equipment_spec.fingerprint([row(min_value=0, max_value=5)]),
        )

    def test_stored_zero_on_irrelevant_side_still_passes_validation(self):
        # Frappe 的 Float 列 NOT NULL DEFAULT 0：单边规格第一次保存后，另一侧读回就是 0.0。
        # 校验器如果要求「另一侧必空」，这类设备第二次保存 Asset 就会被自己锁死。
        self.assertEqual(equipment_spec.validate_spec_row(
            row(relation="max_only", min_value=0, max_value=85)), [])
        self.assertEqual(equipment_spec.validate_spec_row(
            row(parameter_key="load", unit="N", relation="min_only", min_value=500, max_value=0)), [])


class TestOneSidedAgainstRangeRequirement(unittest.TestCase):
    """未知的一侧不等于「不满足」：单边规格遇区间需求应 probable，只有算得出 delta 才 out_of_scope。"""

    def test_max_only_vs_range_is_probable(self):
        row_ = row(relation="max_only", min_value=0, max_value=85)
        match_type, gaps = equipment_spec.covers(
            row_, {"parameter_key": "temperature", "min": 0, "max": 50, "unit": "°C"})
        self.assertEqual(match_type, "probable")
        self.assertEqual(gaps[0]["reason"], "spec_low_unknown")

    def test_min_only_vs_range_is_probable(self):
        row_ = row(parameter_key="load", unit="N", relation="min_only", min_value=500, max_value=0)
        match_type, gaps = equipment_spec.covers(
            row_, {"parameter_key": "load", "min": 600, "max": 700, "unit": "N"})
        self.assertEqual(match_type, "probable")
        self.assertEqual(gaps[0]["reason"], "spec_high_unknown")

    def test_one_sided_still_out_of_scope_when_numeric_gap(self):
        row_ = row(relation="max_only", min_value=0, max_value=85)
        match_type, gaps = equipment_spec.covers(
            row_, {"parameter_key": "temperature", "min": 0, "max": 120, "unit": "°C"})
        self.assertEqual(match_type, "out_of_scope")
        self.assertEqual(gaps[0]["delta"], 35.0)

    def test_probable_candidate_beats_out_of_scope_candidate(self):
        rows = [
            row(name="EQ-B", relation="range", min_value=200, max_value=250),
            row(name="EQ-A", relation="max_only", min_value=0, max_value=85),
        ]
        results = equipment_spec.coverage(
            rows, [{"parameter_key": "temperature", "min": 0, "max": 50, "unit": "°C"}])
        self.assertEqual(results[0]["match_type"], "probable")
        self.assertEqual(results[0]["equipment_ref"], "EQ-A")


class TestDimensionAxis(unittest.TestCase):
    """宽/高/深是不同维度：数值碰巧包含也不代表做得了这个方向。"""

    def dimension_row(self, axis, nominal=600):
        return row(parameter_key="dimension", unit="mm", relation="nominal_tolerance",
                   min_value=None, max_value=None, nominal_value=nominal, tolerance=5, axis=axis)

    def test_axis_mismatch_is_out_of_scope(self):
        match_type, gaps = equipment_spec.covers(
            self.dimension_row("height"), {"parameter_key": "dimension", "axis": "width",
                                           "value": 600, "unit": "mm"})
        self.assertEqual(match_type, "out_of_scope")
        self.assertEqual(gaps[0]["reason"], "axis_mismatch")

    def test_axis_match_is_exact(self):
        match_type, _ = equipment_spec.covers(
            self.dimension_row("width"), {"parameter_key": "dimension", "axis": "width",
                                          "value": 600, "unit": "mm"})
        self.assertEqual(match_type, "exact")

    def test_dimension_requires_axis(self):
        errors = equipment_spec.validate_spec_row(
            row(parameter_key="dimension", unit="mm", relation="nominal_tolerance",
                min_value=None, max_value=None, nominal_value=600, tolerance=5, axis=None))
        self.assertTrue(any("必须指定方向" in e for e in errors))

    def test_requirement_without_axis_is_only_probable(self):
        # 需求没说宽/高/深，就不能拿 width 的规格判 exact
        match_type, gaps = equipment_spec.covers(
            self.dimension_row("width"), {"parameter_key": "dimension", "value": 600, "unit": "mm"})
        self.assertEqual(match_type, "probable")
        self.assertEqual(gaps[0]["reason"], "requirement_axis_unspecified")

    def test_coverage_filters_candidates_by_axis(self):
        rows = [self.dimension_row("height", nominal=600), self.dimension_row("width", nominal=600)]
        results = equipment_spec.coverage(
            rows, [{"parameter_key": "dimension", "axis": "width", "value": 600, "unit": "mm"}])
        self.assertEqual(results[0]["match_type"], "exact")


class TestEquipmentRef(unittest.TestCase):
    def test_parent_is_used_when_name_is_row_id(self):
        # 真实子表行：name 是随机行 ID，设备号在 parent 上
        row_ = doc_row(name="a1b2c3d4", parent="EQ-0007")
        results = equipment_spec.coverage(
            [row_], [{"parameter_key": "temperature", "value": 25, "unit": "°C"}])
        self.assertEqual(results[0]["equipment_ref"], "EQ-0007")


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
    def test_invalid_reference_date_returns_unknown(self):
        # 之前 on_date 解析失败会让 check_date=None 在减法处抛 TypeError
        self.assertEqual(equipment_spec.calibration_status("2027-01-01", "not-a-date"), "unknown")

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

    def test_invalid_rows_still_change_the_fingerprint(self):
        # 脏行不参与量程比较，但必须让指纹变化：否则「有一条规格被改坏」与「没有这条规格」
        # 算同一个指纹，审核留痕就看不出设备规格被改坏，#37 会继续沿用旧结论。
        broken = row(unit="%RH")
        self.assertNotEqual(
            equipment_spec.fingerprint([broken, row()]),
            equipment_spec.fingerprint([row()]),
        )
        self.assertNotEqual(
            equipment_spec.fingerprint([broken]),
            equipment_spec.fingerprint([]),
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


class TestRequirementValidity(unittest.TestCase):
    """脏需求不能靠「设备恰好没有该参数行」降级成 probable（#38 评审第 1 条）。"""

    def test_unknown_parameter_is_out_of_scope_even_without_candidate_rows(self):
        results = equipment_spec.coverage(
            [row()], [{"parameter_key": "hardness", "value": 50, "unit": "HRC"}])
        self.assertEqual(results[0]["match_type"], "out_of_scope")
        self.assertEqual(results[0]["gaps"][0]["reason"], "unknown_parameter")

    def test_unknown_unit_is_out_of_scope_even_without_candidate_rows(self):
        results = equipment_spec.coverage(
            [row(parameter_key="load", unit="N", relation="range", min_value=0, max_value=1000)],
            [{"parameter_key": "humidity", "value": 50, "unit": "PH"}])
        self.assertEqual(results[0]["match_type"], "out_of_scope")
        self.assertEqual(results[0]["gaps"][0]["reason"], "unknown_unit")

    def test_empty_requirement_is_out_of_scope_not_probable(self):
        results = equipment_spec.coverage([row()], [{"parameter_key": "temperature"}])
        self.assertEqual(results[0]["match_type"], "out_of_scope")
        self.assertEqual(results[0]["gaps"][0]["reason"], "requirement_empty")

    def test_requirement_and_covers_agree_on_dirty_input(self):
        req = {"parameter_key": "hardness", "value": 50, "unit": "HRC"}
        covered = equipment_spec.covers(row(), req)[0]
        aggregated = equipment_spec.coverage([row()], [req])[0]["match_type"]
        self.assertEqual(covered, aggregated)


class TestUnitSourceOfRequirement(unittest.TestCase):
    """需求缺单位时必须按规范单位解释（#38 第 5 轮评审第 1 条）。

    若回退到「设备行原始单位」，同一段物理量程录成 °C 或 K 会让同一份需求得出
    两种结论——covers()/coverage() 是 #37 跨设备比对的判据，必须与录入单位无关。
    """

    def test_missing_unit_ignores_equipment_row_unit(self):
        celsius = row(unit="°C", min_value=-40, max_value=180)
        kelvin = row(unit="K", min_value=233.15, max_value=453.15)
        req = {"parameter_key": "temperature", "value": 85}
        self.assertEqual(equipment_spec.covers(celsius, req)[0], "exact")
        self.assertEqual(equipment_spec.covers(kelvin, req)[0], "exact")
        self.assertEqual(
            equipment_spec.coverage([celsius], [req])[0]["match_type"],
            equipment_spec.coverage([kelvin], [req])[0]["match_type"],
        )

    def test_explicit_requirement_unit_is_still_honoured(self):
        # 需求明确写了单位就要按它解释：85 K 远低于 -40 °C 以下限，不能被当成 85 °C
        self.assertEqual(
            equipment_spec.covers(row(), {"parameter_key": "temperature", "value": 85, "unit": "K"})[0],
            "out_of_scope",
        )

    def test_invalid_equipment_row_reports_spec_invalid_instead_of_raising(self):
        # 行单位不属于该参数：covers 返回 out_of_scope，不能把 ValueError 冒到 API 层变 500
        broken = row(unit="%RH")
        match_type, gaps = equipment_spec.covers(broken, {"parameter_key": "temperature", "value": 25})
        self.assertEqual(match_type, "out_of_scope")
        self.assertEqual(gaps[0]["reason"], "spec_invalid")


class TestDimensionAxisDirtyRows(unittest.TestCase):
    """尺寸没有轴等于没写规格；脏行也不能被轴缺失洗成 probable（#38 评审第 2 条）。"""

    def test_dimension_row_without_axis_is_never_exact(self):
        dirty = row(parameter_key="dimension", axis=None, relation="nominal_tolerance",
                    min_value=None, max_value=None, nominal_value=600, tolerance=5, unit="mm")
        match_type, gaps = equipment_spec.covers(
            dirty, {"parameter_key": "dimension", "value": 600, "unit": "mm"})
        self.assertEqual(match_type, "probable")
        self.assertEqual(gaps[0]["reason"], "spec_axis_missing")

    def test_invalid_dimension_row_still_reports_spec_invalid(self):
        # 行本身不合法（single_value 缺标称值）+ 缺轴：必须先报 spec_invalid，不能靠缺轴蒙成 probable
        results = equipment_spec.coverage(
            [row(parameter_key="dimension", axis=None, relation="single_value",
                 nominal_value=None, min_value=5, unit="mm")],
            [{"parameter_key": "dimension", "value": 500, "unit": "mm"}])
        self.assertEqual(results[0]["match_type"], "out_of_scope")
        self.assertEqual(results[0]["gaps"][0]["reason"], "spec_invalid")

    def test_concrete_axis_row_is_filtered_when_requirement_has_no_axis(self):
        # 有轴规格 vs 无轴需求：无法确认方向，只能 probable
        results = equipment_spec.coverage(
            [row(parameter_key="dimension", axis="width", relation="nominal_tolerance",
                 min_value=None, max_value=None, nominal_value=600, tolerance=5, unit="mm")],
            [{"parameter_key": "dimension", "value": 600, "unit": "mm"}])
        self.assertEqual(results[0]["match_type"], "probable")
        self.assertEqual(results[0]["gaps"][0]["reason"], "requirement_axis_unspecified")


class TestFingerprintConditions(unittest.TestCase):
    def test_test_condition_change_changes_fingerprint(self):
        # 同一段量程在空载与满载下不是同一条能力，条件变了指纹必须变
        self.assertNotEqual(
            equipment_spec.fingerprint([row(test_condition="空载")]),
            equipment_spec.fingerprint([row(test_condition="满载 500 kg")]),
        )

    def test_blank_and_none_test_condition_agree(self):
        self.assertEqual(
            equipment_spec.fingerprint([row(test_condition=None)]),
            equipment_spec.fingerprint([row(test_condition="  ")]),
        )

    def test_order_independent_within_same_parameter_and_axis(self):
        # 同一 (参数, 轴) 在不同 test_condition 下各存一行是允许的：只按
        # (parameter_key, axis) 排序时这两行并列，换序会算出不同指纹，
        # 让审计误判「规格已变更」（#38 第 5 轮评审第 2 条）。
        unloaded = row(test_condition="空载")
        loaded = row(min_value=-40, max_value=150, test_condition="满载 500 kg")
        self.assertNotEqual(equipment_spec.fingerprint([unloaded]),
                            equipment_spec.fingerprint([loaded]))
        self.assertEqual(equipment_spec.fingerprint([unloaded, loaded]),
                         equipment_spec.fingerprint([loaded, unloaded]))


class TestDirtySpecRows(unittest.TestCase):
    """脏行不得被静默解释成 0 量程（#38 评审建议）。"""

    def test_nominal_tolerance_without_values_raises(self):
        dirty = row(parameter_key="temperature", relation="nominal_tolerance",
                    min_value=None, max_value=None, nominal_value=None, tolerance=None)
        with self.assertRaises(ValueError):
            equipment_spec.bounds(dirty)

    def test_nominal_tolerance_without_values_is_spec_invalid(self):
        results = equipment_spec.coverage(
            [row(parameter_key="temperature", relation="nominal_tolerance",
                 min_value=None, max_value=None, nominal_value=None, tolerance=None)],
            [{"parameter_key": "temperature", "min": -70, "max": 180, "unit": "°C"}])
        self.assertEqual(results[0]["match_type"], "out_of_scope")
        self.assertEqual(results[0]["gaps"][0]["reason"], "spec_invalid")

    def test_non_dict_requirement_does_not_raise(self):
        # coverage() 曾经先取 requirement.get() 再校验，非 dict 入参会抛 AttributeError（500）
        for bad in ("temperature", None, ["temperature"], 42):
            results = equipment_spec.coverage([row()], [bad])
            self.assertEqual(results[0]["match_type"], "out_of_scope")
            self.assertEqual(results[0]["gaps"][0]["reason"], "requirement_invalid")

    def test_covers_and_coverage_agree_on_non_dict_requirement(self):
        covered = equipment_spec.covers(row(), "temperature")[0]
        aggregated = equipment_spec.coverage([row()], ["temperature"])[0]["match_type"]
        self.assertEqual(covered, aggregated)


class TestOneSidedRequirementConflicts(unittest.TestCase):
    """单边需求越过设备另一侧必须 out_of_scope（#38 第四轮评审第 1 条）。

    旧实现只比 req_low<spec_low 与 req_high>spec_high，整段错位时两个比较都不触发，
    于是「设备 200–250 °C 遇到需求 ≥300 °C」被判 exact。
    """

    def test_requirement_min_above_spec_max_is_out_of_scope(self):
        match_type, gaps = equipment_spec.covers(
            row(min_value=200, max_value=250),
            {"parameter_key": "temperature", "min": 300, "unit": "°C"})
        self.assertEqual(match_type, "out_of_scope")
        self.assertEqual(gaps[0]["reason"], "above_equipment_max")
        self.assertEqual(gaps[0]["delta"], 50)

    def test_requirement_max_below_spec_min_is_out_of_scope(self):
        match_type, gaps = equipment_spec.covers(
            row(min_value=200, max_value=250),
            {"parameter_key": "temperature", "max": 100, "unit": "°C"})
        self.assertEqual(match_type, "out_of_scope")
        self.assertEqual(gaps[0]["reason"], "below_equipment_min")

    def test_requirement_min_above_max_only_spec_is_out_of_scope(self):
        match_type, gaps = equipment_spec.covers(
            row(relation="max_only", max_value=85, min_value=None),
            {"parameter_key": "temperature", "min": 300, "unit": "°C"})
        self.assertEqual(match_type, "out_of_scope")
        self.assertEqual(gaps[0]["reason"], "above_equipment_max")

    def test_requirement_max_below_min_only_spec_is_out_of_scope(self):
        match_type, gaps = equipment_spec.covers(
            row(parameter_key="load", unit="N", relation="min_only", min_value=500),
            {"parameter_key": "load", "max": 100, "unit": "N"})
        self.assertEqual(match_type, "out_of_scope")
        self.assertEqual(gaps[0]["reason"], "below_equipment_min")

    def test_single_sided_requirement_within_spec_stays_exact(self):
        # 需求「至少 -70 °C」的语义是「设备要能到达这个水平」，设备上界有限不构成不满足
        match_type, _ = equipment_spec.covers(
            row(min_value=-70, max_value=150),
            {"parameter_key": "temperature", "min": -70, "unit": "°C"})
        self.assertEqual(match_type, "exact")


class TestRequirementInterval(unittest.TestCase):
    def test_min_greater_than_max_is_invalid(self):
        match_type, gaps = equipment_spec.covers(
            row(min_value=0, max_value=500),
            {"parameter_key": "temperature", "min": 300, "max": 100, "unit": "°C"})
        self.assertEqual(match_type, "out_of_scope")
        self.assertEqual(gaps[0]["reason"], "requirement_invalid")

    def test_non_numeric_bound_is_invalid_not_spec_invalid(self):
        # 脏需求不能记成「设备的问题」（spec_invalid）
        match_type, gaps = equipment_spec.covers(
            row(min_value=0, max_value=500),
            {"parameter_key": "temperature", "min": "低温", "unit": "°C"})
        self.assertEqual(match_type, "out_of_scope")
        self.assertEqual(gaps[0]["reason"], "requirement_invalid")

    def test_unhashable_parameter_key_is_invalid(self):
        match_type, gaps = equipment_spec.covers(
            row(), {"parameter_key": ["temperature"], "min": 1})
        self.assertEqual(match_type, "out_of_scope")
        self.assertEqual(gaps[0]["reason"], "requirement_invalid")

    def test_axis_on_non_dimension_parameter_is_invalid(self):
        match_type, gaps = equipment_spec.covers(
            row(), {"parameter_key": "temperature", "axis": "width", "min": 1, "unit": "°C"})
        self.assertEqual(match_type, "out_of_scope")
        self.assertEqual(gaps[0]["reason"], "requirement_invalid")


class TestRangeMustBeInterval(unittest.TestCase):
    def test_empty_row_saved_as_zero_zero_is_rejected(self):
        # Float 列 NOT NULL DEFAULT 0：整行留空会变成 range 0–0，随后被当成真实零点量程
        errors = equipment_spec.validate_spec_row(
            row(relation="range", min_value=0, max_value=0), label="第 1 行")
        self.assertTrue(any("range 不能是点值" in e for e in errors), errors)

    def test_real_range_still_passes(self):
        self.assertEqual(equipment_spec.validate_spec_row(
            row(relation="range", min_value=-70, max_value=150), label="第 1 行"), [])


class TestSpecDedupeKey(unittest.TestCase):
    def test_same_parameter_different_condition_is_allowed(self):
        rows = [
            row(min_value=-70, max_value=150, test_condition="空载"),
            row(min_value=-40, max_value=150, test_condition="满载 500 kg"),
        ]
        self.assertEqual(equipment_spec.validate_specs(rows), [])

    def test_same_parameter_same_condition_is_still_rejected(self):
        rows = [
            row(min_value=-70, max_value=150, test_condition="空载"),
            row(min_value=-40, max_value=150, test_condition="空载"),
        ]
        self.assertTrue(any("重复" in e for e in equipment_spec.validate_specs(rows)))


class TestNonStringSpecFields(unittest.TestCase):
    """子表行字段是外部输入：list/dict 作键会抛 unhashable，Asset 保存变 500（第 6 轮评审第 1 条）。"""

    def test_validate_specs_reports_instead_of_raising_for_list_key(self):
        errors = equipment_spec.validate_specs([{"parameter_key": ["temperature"]}])
        self.assertTrue(any("参数键" in e for e in errors))
        self.assertFalse(any("unhashable" in e for e in errors))

    def test_validate_specs_reports_instead_of_raising_for_list_axis(self):
        errors = equipment_spec.validate_specs([{
            "parameter_key": "dimension", "axis": ["width"], "relation": "range",
            "unit": "mm", "min_value": 1, "max_value": 2,
        }])
        self.assertTrue(any("axis" in e for e in errors))

    def test_covers_reports_unknown_parameter_for_list_key(self):
        broken = {"parameter_key": ["temperature"], "unit": "°C",
                  "relation": "range", "min_value": -40, "max_value": 180}
        match_type, gaps = equipment_spec.covers(broken, {"parameter_key": "temperature", "value": 25})
        self.assertEqual(match_type, "out_of_scope")
        self.assertEqual(gaps[0]["reason"], "unknown_parameter")

    def test_bounds_raises_value_error_not_type_error(self):
        with self.assertRaises(ValueError):
            equipment_spec.bounds({"parameter_key": ["temperature"], "unit": "°C"})

    def test_fingerprint_skips_non_string_key(self):
        # 脏行不参与指纹，但不能让整份指纹算不出来
        self.assertTrue(equipment_spec.fingerprint([{"parameter_key": ["temperature"]}]))


class TestBoundsRangeGuard(unittest.TestCase):
    """bounds() 必须自己守住 range 合法性：子表行可以绕过父文档 validate（第 6 轮评审第 2 条）。"""

    def test_zero_range_is_spec_invalid_not_exact(self):
        zero = row(min_value=0, max_value=0)
        match_type, gaps = equipment_spec.covers(zero, {"parameter_key": "temperature", "value": 0})
        self.assertEqual(match_type, "out_of_scope")
        self.assertEqual(gaps[0]["reason"], "spec_invalid")

    def test_missing_bounds_is_spec_invalid_not_probable(self):
        empty = row(min_value=None, max_value=None)
        match_type, gaps = equipment_spec.covers(empty, {"parameter_key": "temperature", "value": 25})
        self.assertEqual(match_type, "out_of_scope")
        self.assertEqual(gaps[0]["reason"], "spec_invalid")

    def test_reversed_range_is_spec_invalid(self):
        reversed_row = row(min_value=180, max_value=-40)
        self.assertEqual(equipment_spec.covers(reversed_row, {"parameter_key": "temperature", "value": 25})[0],
                         "out_of_scope")


class TestNonFiniteRequirement(unittest.TestCase):
    """nan / inf 能通过 float()，但必须在需求侧拦掉（第 6 轮评审第 3 条）。"""

    def test_non_finite_value_is_requirement_invalid(self):
        for raw in (float("nan"), float("inf"), float("-inf"), "1e309"):
            match_type, gaps = equipment_spec.covers(
                row(), {"parameter_key": "temperature", "value": raw})
            self.assertEqual(match_type, "out_of_scope", raw)
            self.assertEqual(gaps[0]["reason"], "requirement_invalid", raw)

    def test_non_finite_min_is_requirement_invalid(self):
        match_type, gaps = equipment_spec.covers(
            row(), {"parameter_key": "temperature", "min": float("-inf")})
        self.assertEqual(match_type, "out_of_scope")
        self.assertEqual(gaps[0]["reason"], "requirement_invalid")

    def test_coverage_does_not_misattribute_as_spec_invalid(self):
        # 需求脏不能被记成「设备规格脏」，否则 #37 会按错误的归因去修设备数据
        results = equipment_spec.coverage([row()], [{"parameter_key": "temperature", "value": float("nan")}])
        self.assertEqual(results[0]["gaps"][0]["reason"], "requirement_invalid")

    def test_value_and_interval_together_is_rejected(self):
        # 同时给点值和区间时静默优先 value，会让调用方以为区间生效
        match_type, gaps = equipment_spec.covers(
            row(), {"parameter_key": "temperature", "value": 25, "min": -70})
        self.assertEqual(match_type, "out_of_scope")
        self.assertEqual(gaps[0]["reason"], "requirement_invalid")


class TestRequirementConversionOverflow(unittest.TestCase):
    """数值有限不代表换算后站得住（第 8 轮评审第 1 条）。

    1e308 t 乘 9806.65 直接溢出。若放行，同一条脏需求会因设备恰好有/没有 load 行
    得到三种结论：probable(spec_missing) / out_of_scope(spec_invalid) / 抛异常。
    """

    LOAD_ROW: ClassVar[dict] = {"parameter_key": "load", "unit": "t",
                                "relation": "range", "min_value": 1, "max_value": 50}

    def test_overflowing_value_is_requirement_invalid(self):
        bad = {"parameter_key": "load", "value": 1e308, "unit": "t"}
        match_type, gaps = equipment_spec.covers(self.LOAD_ROW, bad)
        self.assertEqual(match_type, "out_of_scope")
        self.assertEqual(gaps[0]["reason"], "requirement_invalid")

    def test_overflowing_interval_is_requirement_invalid(self):
        for field in ("min", "max"):
            bad = {"parameter_key": "load", field: 1e308, "unit": "t"}
            match_type, gaps = equipment_spec.covers(self.LOAD_ROW, bad)
            self.assertEqual(match_type, "out_of_scope", field)
            self.assertEqual(gaps[0]["reason"], "requirement_invalid", field)

    def test_same_conclusion_with_and_without_candidate_row(self):
        bad = {"parameter_key": "load", "value": 1e308, "unit": "t"}
        for rows in ([], [self.LOAD_ROW]):
            result = equipment_spec.coverage(rows, [bad])[0]
            self.assertEqual(result["match_type"], "out_of_scope", len(rows))
            self.assertEqual(result["gaps"][0]["reason"], "requirement_invalid", len(rows))

    def test_finite_value_in_canonical_unit_still_works(self):
        # 1e308 N 本身是合法有限的规范值，不能一并拒掉
        match_type, gaps = equipment_spec.covers(self.LOAD_ROW, {"parameter_key": "load", "value": 1e308})
        self.assertEqual(match_type, "out_of_scope")
        self.assertNotIn("reason", gaps[0])
        self.assertEqual(gaps[0]["equipment"], 490332.5)  # 50 t → N


class TestBoundsRelationGuard(unittest.TestCase):
    """bounds() 必须自己守住 relation（第 7 轮评审第 2 条）。

    子表行绕过父 Asset 的 validate 后，未知 relation 落进 range 分支会被当成真实能力，
    max_only/min_only 缺边会退化成 (None, None) 判 probable，负容差会产出反向区间。
    """

    def test_unknown_relation_is_not_treated_as_range(self):
        bogus = row(relation="bogus", min_value=-40, max_value=180)
        match_type, gaps = equipment_spec.covers(bogus, {"parameter_key": "temperature", "value": 85})
        self.assertEqual(match_type, "out_of_scope")
        self.assertEqual(gaps[0]["reason"], "spec_invalid")

    def test_max_only_without_upper_bound_is_spec_invalid(self):
        broken = row(relation="max_only", min_value=None, max_value=None)
        match_type, gaps = equipment_spec.covers(broken, {"parameter_key": "temperature", "value": 85})
        self.assertEqual(match_type, "out_of_scope")
        self.assertEqual(gaps[0]["reason"], "spec_invalid")

    def test_min_only_without_lower_bound_is_spec_invalid(self):
        broken = row(relation="min_only", min_value=None, max_value=None)
        match_type, gaps = equipment_spec.covers(broken, {"parameter_key": "temperature", "value": 85})
        self.assertEqual(match_type, "out_of_scope")
        self.assertEqual(gaps[0]["reason"], "spec_invalid")

    def test_negative_tolerance_is_spec_invalid(self):
        broken = row(relation="nominal_tolerance", min_value=None, max_value=None,
                     nominal_value=100, tolerance=-5)
        match_type, _ = equipment_spec.covers(broken, {"parameter_key": "temperature", "value": 100})
        self.assertEqual(match_type, "out_of_scope")

    def test_validate_spec_row_rejects_unknown_relation(self):
        errors = equipment_spec.validate_spec_row(row(relation="bogus"))
        self.assertTrue(any("relation" in e for e in errors))

    def test_validate_spec_row_guards_unrepresentable_rows(self):
        # 「规格必须能落到规范单位」要用 bounds() 兜底，否则能存但算不出来的行会流进匹配
        errors = equipment_spec.validate_spec_row(row(min_value=0, max_value=0))
        self.assertTrue(any("点值" in e or "大于等于" in e for e in errors))


class TestCalibrationStatusTypes(unittest.TestCase):
    """公开纯函数遇到非 date 类型应按 unknown 处理，不该抛 TypeError（第 7 轮评审建议）。"""

    def test_non_date_valid_until_is_unknown(self):
        self.assertEqual(equipment_spec.calibration_status(["2026-01-01"]), "unknown")
        self.assertEqual(equipment_spec.calibration_status(12345), "unknown")

    def test_non_date_reference_date_is_unknown(self):
        self.assertEqual(equipment_spec.calibration_status("2026-01-01", on_date=[1]), "unknown")


if __name__ == "__main__":
    unittest.main()
