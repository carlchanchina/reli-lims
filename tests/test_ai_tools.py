"""ai_tools 的离线契约测试（#37）。

用最小假 frappe 跑：这层的价值就在「规则可复现」，所以测试不碰站点，
把 Document/DB 都换成可控的内存对象，逐条钉住风险码与门禁行为。
"""
import datetime
import json
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class FakeDoc:
    def __init__(self, doctype, data, store=None):
        self.doctype = doctype
        self._data = data
        self._store = store
        self._is_new = not data.get("name")

    def __setattr__(self, key, value):
        # 真实 Frappe Document 的属性写入会落到 _dict；假对象不模拟这一步，
        # `program.ai_generated = 1` 就只挂在实例上，get("ai_generated") 仍是 None。
        if key in {"doctype", "_data", "_store", "_is_new"} or key.startswith("__"):
            object.__setattr__(self, key, value)
        else:
            self._data[key] = value

    def get(self, key, default=None):
        return self._data.get(key, default)

    def set(self, key, value):
        self._data[key] = value

    def append(self, table, row):
        self._data.setdefault(table, []).append(row)

    def is_new(self):
        return self._is_new

    def get_doc_before_save(self):
        return None

    def insert(self, ignore_permissions=False, **_):
        if not self._data.get("name"):
            self._data["name"] = f"{self.doctype.replace(' ', '')}-{len(self._store or {}) + 1}"
            self._is_new = True
        if self._store is not None:
            self._store[(self.doctype, self._data["name"])] = self._data
        return self

    def save(self, ignore_permissions=False, **_):
        if self._store is not None:
            self._store[(self.doctype, self._data["name"])] = self._data
        return self

    def __getattr__(self, name):
        data = self.__dict__.get("_data", {})
        if name in data:
            return data[name]
        raise AttributeError(name)


class FakeDB:
    def __init__(self):
        self.rows = {}

    # ---- 写入辅助
    def put(self, doctype, name, **values):
        values["name"] = name
        self.rows[(doctype, name)] = values
        return values

    def exists(self, doctype, name_or_filters):
        if isinstance(name_or_filters, dict):
            return bool(self.get_all(doctype, filters=name_or_filters, pluck="name", limit_page_length=1))
        return (doctype, name_or_filters) in self.rows

    def get_value(self, doctype, name, fields, as_dict=False):
        row = self.rows.get((doctype, name))
        if row is None:
            return {} if as_dict else None
        if isinstance(fields, str):
            return row.get(fields)
        if as_dict:
            return {field: row.get(field) for field in fields}
        return [row.get(field) for field in fields]

    def get_all(self, doctype, filters=None, fields=None, pluck=None, limit_page_length=None,
                order_by=None, **_):
        rows = []
        for (dt, _name), row in self.rows.items():
            if dt != doctype:
                continue
            if not _match(row, filters or {}):
                continue
            if pluck:
                rows.append(row.get(pluck))
            elif fields:
                rows.append({field: row.get(field) for field in fields})
            else:
                rows.append(dict(row))
        if limit_page_length:
            rows = rows[:limit_page_length]
        return rows


def _match(row, filters):
    for key, expected in filters.items():
        value = row.get(key)
        if isinstance(expected, (list, tuple)) and expected and expected[0] == "in":
            if value not in expected[1]:
                return False
        elif isinstance(expected, (list, tuple)) and expected and expected[0] == ">":
            if value is None or value <= expected[1]:
                return False
        elif value != expected:
            return False
    return True


class _FakeMeta(types.ModuleType):
    def whitelist(self, *args, **kwargs):
        def wrap(func):
            return func

        return wrap


ai_tools = None
equipment_spec = None
_previous = None
AVATAR = "ai@reli.local"


def _install():
    global _previous
    _previous = sys.modules.get("frappe")
    fake = _FakeMeta("frappe")
    fake.__version__ = "16.0.0"
    fake.db = FakeDB()
    fake.session = types.SimpleNamespace(user=AVATAR)
    fake.roles = ["LIMS AI Assistant"]
    fake.get_roles = lambda user=None: fake.roles
    fake.flags = {}
    fake.parse_json = json.loads
    fake.as_json = lambda value: json.dumps(value, ensure_ascii=False, default=str)
    fake.PermissionError = type("PermissionError", (Exception,), {})
    fake.ValidationError = type("ValidationError", (Exception,), {})
    fake.DoesNotExistError = type("DoesNotExistError", (Exception,), {})

    def throw(message, exc=None):
        raise (exc or RuntimeError)(message)

    fake.throw = throw

    def get_doc(*args, **kwargs):
        if len(args) == 1 and isinstance(args[0], dict):
            spec = args[0]
            return FakeDoc(spec["doctype"], dict(spec), fake.db.rows)
        doctype, name = args[0], args[1]
        row = fake.db.rows.get((doctype, name))
        if row is None:
            raise fake.DoesNotExistError(f"{doctype} {name}")
        return FakeDoc(doctype, row, fake.db.rows)

    fake.get_doc = get_doc
    fake.get_all = fake.db.get_all
    sys.modules["frappe"] = fake


def setUpModule():
    global ai_tools, equipment_spec
    _install()
    from reli_lims import equipment_spec as es
    from reli_lims import ai_tools as module

    module.frappe = sys.modules["frappe"]
    ai_tools = module
    equipment_spec = es


def tearDownModule():
    if _previous is None:
        sys.modules.pop("frappe", None)
    else:
        sys.modules["frappe"] = _previous
    if ai_tools is not None:
        ai_tools.frappe = sys.modules.get("frappe")


def _frappe():
    return sys.modules["frappe"]


def _spec(parameter_key, low, high, unit, axis=None):
    return {"parameter_key": parameter_key, "relation": "range", "min_value": low,
            "max_value": high, "unit": unit, "axis": axis}


CONFIG_55 = {"schema_version": 1, "capability_id": "CAP-1",
             "conditions": {"temperature": -55}, "snapshot": {}}


class BaseCase(unittest.TestCase):
    def setUp(self):
        db = _frappe().db
        db.rows.clear()
        _frappe().roles = ["LIMS AI Assistant"]
        _frappe().session.user = AVATAR
        today = datetime.date.today()
        db.put("Test Standard", "GB-1", standard_code="GB/T 1", version="2020", status="Active",
               effective_date=today, interpretation_document="DOC-1",
               interpretation_version="v3", interpretation_hash="a" * 64)
        db.put("Test Standard", "GB-NO-EVIDENCE", standard_code="GB/T 2", version="2019",
               status="Active", effective_date=today)
        db.put("Laboratory Profile", "LAB-1", laboratory_name="实验室一")
        db.put("Test Project", "PRJ-1", project_name="高温试验", active=1)
        db.put("Test Request", "REQ-1", docstatus=1, project="PRJ-1", customer="CUST-1",
               title="高温委托", request_date=today, delivery_date=today,
               business_stage="待试验", result_judgment="Required",
               samples=[{"sample_code": "S1", "product_name": "样品一", "model": "M1"}],
               items=[self.request_item("I1")])
        self.request = db.rows[("Test Request", "REQ-1")]
        db.put("Sample", "SAMPLE-1", test_request="REQ-1", project="PRJ-1", product_name="样品一")
        db.put("Laboratory Capability", "CAP-1", laboratory="LAB-1", test_standard="GB-1",
               test_project="PRJ-1", status="已发布", published=1, reviewed_by="reviewer@x",
               accreditation_type="CNAS", certificate_no="CNAS-1",
               scope_effective_date=today, capability_scope="高低温", industry="电子")
        db.put("Asset", "AST-1", asset_name="高低温箱", custom_reli_laboratory="LAB-1",
               custom_reli_category="climate", custom_reli_calibration_until=today + datetime.timedelta(days=90),
               custom_reli_specs=[_spec("temperature", -70, 150, "°C"),
                                  _spec("humidity", 10, 98, "%RH")])
        db.put("Asset", "AST-2", asset_name="小箱", custom_reli_laboratory="LAB-1",
               custom_reli_category="climate", custom_reli_calibration_until=today + datetime.timedelta(days=90),
               custom_reli_specs=[_spec("temperature", -20, 100, "°C")])

    def request_item(self, item_code, config=None):
        return {"name": f"REQ-1-{item_code}", "item_code": item_code, "standard": "GB-1",
                "test_project": "PRJ-1", "test_condition": "高温保持 2h",
                "capability": "CAP-1",
                "technical_configuration": json.dumps(config or CONFIG_55)}

    def add_request_item(self, item_code, config):
        self.request["items"].append(self.request_item(item_code, config))

    def align(self, config):
        """把委托行与草稿一起改成同一份配置：测的是规格缺口，不是快照不一致。"""
        self.request["items"][0]["technical_configuration"] = json.dumps(config)
        draft = self.draft()
        draft["items"][0]["technical_configuration"] = json.dumps(config)
        return draft

    def draft(self, **overrides):
        draft = {
            "project": "PRJ-1",
            "title": "高温大纲",
            "samples": [{"sample": "SAMPLE-1"}],
            "items": [{
                "item_code": "I1", "standard": "GB-1", "test_project": "PRJ-1",
                "engineer": "eng@x", "asset": "AST-1", "capability": "CAP-1",
                "test_condition": "高温保持 2h",
                "sample_codes": ["SAMPLE-1"],
                "technical_configuration": json.dumps(CONFIG_55),
            }],
        }
        draft.update(overrides)
        return draft


class PermissionTest(BaseCase):
    def test_guest_is_rejected(self):
        _frappe().session.user = "Guest"
        with self.assertRaises(Exception):
            ai_tools.get_test_request_context("REQ-1")

    def test_user_without_the_ai_role_is_rejected(self):
        _frappe().roles = ["Lab Engineer"]
        with self.assertRaises(Exception):
            ai_tools.get_test_request_context("REQ-1")

    def test_ai_role_reads_the_context(self):
        self.assertTrue(ai_tools.get_test_request_context("REQ-1")["ok"])

    def test_missing_doctype_returns_ok_false_not_500(self):
        result = ai_tools.get_test_request_context("NOPE")
        self.assertFalse(result["ok"])
        self.assertIn("不存在", result["message"])


class ContextTest(BaseCase):
    def test_context_carries_samples_items_and_reference(self):
        result = ai_tools.get_test_request_context("REQ-1")
        self.assertEqual(result["samples"][0]["sample_code"], "S1")
        item = result["items"][0]
        self.assertEqual(item["requirements"][0]["parameter_key"], "temperature")
        self.assertEqual(item["requirements"][0]["value"], -55.0)
        reference = result["standards"]["GB-1"]
        self.assertTrue(reference["complete"])
        self.assertEqual(reference["version"], "v3")

    def test_incomplete_reference_is_reported_as_incomplete(self):
        _frappe().db.put("Test Request", "REQ-2", docstatus=1, project="PRJ-1",
                         items=[{"item_code": "I1", "standard": "GB-NO-EVIDENCE"}])
        result = ai_tools.get_test_request_context("REQ-2")
        self.assertFalse(result["standards"]["GB-NO-EVIDENCE"]["complete"])


class MatchTest(BaseCase):
    def test_capability_is_exact_when_a_device_covers_the_requirement(self):
        result = ai_tools.match_laboratory_capabilities_and_equipment(test_request="REQ-1")
        self.assertTrue(result["ok"])
        capability = result["capabilities"][0]
        self.assertEqual(capability["match_type"], "exact")
        self.assertEqual(capability["equipment"][0]["asset"], "AST-1")

    def test_out_of_range_device_stays_out_of_scope_with_a_gap(self):
        _frappe().db.put("Asset", "AST-1", asset_name="高低温箱", custom_reli_laboratory="LAB-1",
                         custom_reli_calibration_until=datetime.date.today() + datetime.timedelta(days=9),
                         custom_reli_specs=[_spec("temperature", -20, 150, "°C")])
        result = ai_tools.match_laboratory_capabilities_and_equipment(test_request="REQ-1")
        capability = result["capabilities"][0]
        self.assertEqual(capability["match_type"], "out_of_scope")
        self.assertTrue(any(gap.get("delta") for gap in capability["gaps"]))

    def test_expired_calibration_never_counts_as_exact(self):
        _frappe().db.put("Asset", "AST-1", asset_name="高低温箱", custom_reli_laboratory="LAB-1",
                         custom_reli_calibration_until=datetime.date.today() - datetime.timedelta(days=1),
                         custom_reli_specs=[_spec("temperature", -70, 150, "°C")])
        result = ai_tools.match_laboratory_capabilities_and_equipment(test_request="REQ-1")
        for asset in result["capabilities"][0]["equipment"]:
            if asset["asset"] == "AST-1":
                self.assertEqual(asset["match_type"], "out_of_scope")
                self.assertIn("calibration_expired", [gap.get("reason") for gap in asset["gaps"]])

    def test_unpublished_capability_is_never_recommended_as_exact(self):
        _frappe().db.put("Laboratory Capability", "CAP-1", laboratory="LAB-1",
                         test_standard="GB-1", test_project="PRJ-1", status="已确认",
                         published=0, reviewed_by="r", accreditation_type="其他")
        result = ai_tools.match_laboratory_capabilities_and_equipment(test_request="REQ-1")
        self.assertEqual(result["capabilities"][0]["match_type"], "out_of_scope")
        self.assertIn("not_published", [gap.get("reason") for gap in result["capabilities"][0]["gaps"]])

    def test_invalid_explicit_requirements_are_rejected(self):
        result = ai_tools.match_laboratory_capabilities_and_equipment(
            requirements=[{"parameter_key": "nope", "value": 1}])
        self.assertFalse(result["ok"])


class HistoryTest(BaseCase):
    def setUp(self):
        super().setUp()
        db = _frappe().db
        db.put("Test Program", "PRG-1", status="Completed", project="PRJ-1",
               test_request="REQ-0", title="历史高温方案")
        db.put("Test Program", "PRG-2", status="Draft", project="PRJ-1", title="草稿")
        db.put("Test Program Item", "IT-1", parent="PRG-1", standard="GB-1",
               test_project="PRJ-1", test_object=None, test_condition="2h")
        db.put("Test Program Item", "IT-2", parent="PRG-2", standard="GB-1",
               test_project="PRJ-1", test_object=None, test_condition="2h")
        db.put("Test Report", "RPT-1", test_program="PRG-1", status="Issued", version="1",
               issued_date=datetime.date.today(), overall_conclusion="合格")

    def test_only_completed_programs_are_returned(self):
        result = ai_tools.search_historical_test_programs(standard="GB-1")
        self.assertTrue(result["ok"])
        names = [row["test_program"] for row in result["programs"]]
        self.assertIn("PRG-1", names)
        self.assertNotIn("PRG-2", names)
        self.assertEqual(result["programs"][0]["reports"][0]["name"], "RPT-1")

    def test_limit_is_validated(self):
        self.assertFalse(ai_tools.search_historical_test_programs(standard="GB-1", limit=0)["ok"])


class AuditTest(BaseCase):
    def codes(self, result):
        return [risk["code"] for risk in result["blocking"]]

    def test_clean_draft_has_no_blocking_risk(self):
        result = ai_tools.audit_test_program_draft(draft=self.draft())
        self.assertTrue(result["ok"])
        self.assertEqual(result["blocking"], [], result["blocking"])
        self.assertTrue(result["summary"]["can_promote"])

    def test_missing_standard_is_blocking(self):
        draft = self.draft()
        draft["items"][0]["standard"] = None
        result = ai_tools.audit_test_program_draft(draft=draft)
        self.assertIn(ai_tools.CODE_REQUIRED_MISSING, self.codes(result))

    def test_missing_evidence_reference_is_blocking(self):
        draft = self.draft()
        draft["items"][0]["standard"] = "GB-NO-EVIDENCE"
        result = ai_tools.audit_test_program_draft(draft=draft)
        self.assertIn(ai_tools.CODE_EVIDENCE_MISSING, self.codes(result))

    def test_unpublished_capability_is_blocking(self):
        _frappe().db.put("Laboratory Capability", "CAP-1", laboratory="LAB-1",
                         test_standard="GB-1", status="待确认", published=0, accreditation_type="其他")
        result = ai_tools.audit_test_program_draft(draft=self.draft())
        self.assertIn(ai_tools.CODE_CNAS_SCOPE, self.codes(result))

    def test_equipment_gap_is_blocking(self):
        draft = self.align({"schema_version": 1, "capability_id": "CAP-1",
                             "conditions": {"temperature": -80}, "snapshot": {}})
        result = ai_tools.audit_test_program_draft(draft=draft)
        self.assertIn(ai_tools.CODE_EQUIPMENT_GAP, self.codes(result))
        gap = [risk for risk in result["blocking"] if risk["code"] == ai_tools.CODE_EQUIPMENT_GAP][0]
        self.assertEqual(gap["evidence"]["asset"], "AST-1")
        self.assertTrue(gap["evidence"]["gaps"])

    def test_expired_calibration_is_blocking(self):
        _frappe().db.put("Asset", "AST-1", asset_name="高低温箱", custom_reli_laboratory="LAB-1",
                         custom_reli_calibration_until=datetime.date.today() - datetime.timedelta(days=5),
                         custom_reli_specs=[_spec("temperature", -70, 150, "°C")])
        result = ai_tools.audit_test_program_draft(draft=self.draft())
        self.assertIn(ai_tools.CODE_CALIBRATION_EXPIRED, self.codes(result))

    def test_same_parameter_with_two_values_conflicts(self):
        config = {"schema_version": 1, "capability_id": "CAP-1",
                  "conditions": {"temperature": -70}, "snapshot": {}}
        self.add_request_item("I2", config)
        draft = self.draft()
        second = dict(draft["items"][0])
        second["item_code"] = "I2"
        second["technical_configuration"] = json.dumps(config)
        draft["items"].append(second)
        result = ai_tools.audit_test_program_draft(draft=draft)
        self.assertIn(ai_tools.CODE_PARAMETER_CONFLICT, self.codes(result))
        conflict = [risk for risk in result["blocking"]
                    if risk["code"] == ai_tools.CODE_PARAMETER_CONFLICT][0]
        self.assertEqual(len(conflict["evidence"]["values"]), 2)

    def test_equivalent_units_are_not_a_conflict(self):
        config = {"schema_version": 1, "capability_id": "CAP-1",
                  "conditions": {"temperature": 85}, "snapshot": {}}
        self.request["items"][0]["technical_configuration"] = json.dumps(config)
        self.add_request_item("I2", config)
        draft = self.draft()
        draft["items"][0]["technical_configuration"] = json.dumps(config)
        second = dict(draft["items"][0])
        second["item_code"] = "I2"
        draft["items"].append(second)
        result = ai_tools.audit_test_program_draft(draft=draft)
        self.assertNotIn(ai_tools.CODE_PARAMETER_CONFLICT, self.codes(result))

    def test_capability_must_match_the_request_line(self):
        draft = self.draft()
        draft["items"][0]["capability"] = "CAP-OTHER"
        _frappe().db.put("Laboratory Capability", "CAP-OTHER", laboratory="LAB-1",
                         test_standard="GB-1", status="已发布", published=1, reviewed_by="r",
                         accreditation_type="其他")
        result = ai_tools.audit_test_program_draft(test_request="REQ-1", draft=draft)
        self.assertIn(ai_tools.CODE_CNAS_SCOPE, self.codes(result))

    def test_snapshot_must_match_the_request_line(self):
        draft = self.draft()
        draft["items"][0]["technical_configuration"] = json.dumps(
            {"schema_version": 1, "capability_id": "CAP-1",
             "conditions": {"temperature": -60}, "snapshot": {}})
        result = ai_tools.audit_test_program_draft(test_request="REQ-1", draft=draft)
        self.assertIn(ai_tools.CODE_PARAMETER_CONFLICT, self.codes(result))

    def test_sample_must_come_from_the_request(self):
        draft = self.draft()
        draft["samples"] = [{"sample": "SAMPLE-FOREIGN"}]
        _frappe().db.put("Sample", "SAMPLE-FOREIGN", test_request="REQ-X", project="PRJ-1")
        result = ai_tools.audit_test_program_draft(test_request="REQ-1", draft=draft)
        self.assertIn(ai_tools.CODE_REQUIRED_MISSING, self.codes(result))


class DraftWriteTest(BaseCase):
    def test_non_draft_status_is_rejected(self):
        result = ai_tools.create_or_update_test_program_draft(
            "REQ-1", self.draft(status="Approved"), agent="workbuddy")
        self.assertFalse(result["ok"])

    def test_unconfirmed_request_is_rejected(self):
        _frappe().db.put("Test Request", "REQ-1", docstatus=0, project="PRJ-1",
                         samples=[], items=[])
        result = ai_tools.create_or_update_test_program_draft("REQ-1", self.draft(), agent="workbuddy")
        self.assertFalse(result["ok"])
        self.assertIn("尚未确认", result["message"])

    def test_first_write_creates_a_draft_with_traceability(self):
        result = ai_tools.create_or_update_test_program_draft(
            "REQ-1", self.draft(), agent="workbuddy", model="test-model")
        self.assertTrue(result["ok"], result)
        program = ai_tools._get(result["test_program"], "Test Program")
        self.assertEqual(program.get("status"), "Draft")
        self.assertEqual(program.get("ai_generated"), 1)
        self.assertEqual(program.get("ai_agent"), "workbuddy")
        self.assertEqual(program.get("ai_interpretation_version"), "v3")
        self.assertEqual(program.get("ai_revision"), 1)

    def test_second_write_updates_the_same_draft(self):
        first = ai_tools.create_or_update_test_program_draft("REQ-1", self.draft(), agent="workbuddy")
        second = ai_tools.create_or_update_test_program_draft("REQ-1", self.draft(), agent="workbuddy")
        self.assertEqual(first["test_program"], second["test_program"])
        program = ai_tools._get(second["test_program"], "Test Program")
        self.assertEqual(program.get("ai_revision"), 2)

    def test_handed_off_draft_is_never_rewritten(self):
        _frappe().db.put("Test Program", "PRG-9", test_request="REQ-1", ai_generated=1,
                         status="Approved", project="PRJ-1")
        result = ai_tools.create_or_update_test_program_draft("REQ-1", self.draft(), agent="workbuddy")
        self.assertFalse(result["ok"])
        self.assertIn("人工接手", result["message"])

    def test_blocking_risk_is_recorded_but_draft_still_saved(self):
        draft = self.align({"schema_version": 1, "capability_id": "CAP-1",
                             "conditions": {"temperature": -80}, "snapshot": {}})
        result = ai_tools.create_or_update_test_program_draft("REQ-1", draft, agent="workbuddy")
        self.assertTrue(result["ok"], result)
        program = ai_tools._get(result["test_program"], "Test Program")
        self.assertGreaterEqual(program.get("ai_blocking_count"), 1)


class GuardTest(BaseCase):
    def _program(self, status, blocking, ai_generated=1):
        return FakeDoc("Test Program", {"name": "PRG-1", "status": status,
                                        "ai_generated": ai_generated,
                                        "ai_blocking_count": blocking})

    def test_ai_draft_with_blocking_risk_cannot_leave_draft(self):
        previous = self._program("Draft", 2)
        current = self._program("Approved", 2)
        with self.assertRaises(_frappe().ValidationError):
            ai_tools.guard_program(current, previous)

    def test_ai_account_cannot_promote_a_clean_draft(self):
        previous = self._program("Draft", 0)
        current = self._program("Approved", 0)
        with self.assertRaises(_frappe().PermissionError):
            ai_tools.guard_program(current, previous)

    def test_human_can_promote_a_clean_draft(self):
        _frappe().roles = ["Lab Manager"]
        previous = self._program("Draft", 0)
        current = self._program("Approved", 0)
        ai_tools.guard_program(current, previous)

    def test_new_ai_program_may_not_start_outside_draft(self):
        with self.assertRaises(_frappe().PermissionError):
            ai_tools.guard_program(self._program("Approved", 0), None)

    def test_manual_program_is_not_guarded(self):
        previous = FakeDoc("Test Program", {"name": "PRG-2", "status": "Draft", "ai_generated": 0})
        current = FakeDoc("Test Program", {"name": "PRG-2", "status": "Approved", "ai_generated": 0})
        ai_tools.guard_program(current, previous)


class SetupTest(unittest.TestCase):
    ROOT = Path(__file__).resolve().parent.parent

    def test_role_and_read_permissions_are_defined(self):
        from reli_lims import ai_tools_setup

        self.assertEqual(ai_tools_setup.AI_ROLE, ai_tools.AI_ROLE)
        self.assertIn("Test Program", ai_tools_setup.READ_DOCTYPES)
        # 只读白名单不能把整套权限放进来：写口只有 ai_tools 一个。
        self.assertNotIn("Role", ai_tools_setup.READ_DOCTYPES)
        self.assertNotIn("User", ai_tools_setup.READ_DOCTYPES)

    def test_program_schema_carries_read_only_ai_fields(self):
        schema = json.loads((self.ROOT / "reli_lims/reli_lims/doctype/test_program/test_program.json")
                            .read_text(encoding="utf-8"))
        fields = {field["fieldname"]: field for field in schema["fields"]}
        for name in ("ai_generated", "ai_agent", "ai_generated_on", "ai_revision",
                     "ai_blocking_count", "ai_audit_snapshot",
                     "ai_interpretation_document", "ai_interpretation_version",
                     "ai_interpretation_hash"):
            with self.subTest(field=name):
                self.assertIn(name, fields)
                self.assertEqual(fields[name].get("read_only"), 1)
        self.assertIn("ai_section", fields)

    def test_migrate_registers_the_ai_account_setup(self):
        hooks = (self.ROOT / "reli_lims/hooks.py").read_text(encoding="utf-8")
        self.assertIn('after_migrate.append("reli_lims.ai_tools_setup.after_migrate")', hooks)

    def test_controller_guards_ai_drafts(self):
        controller = (self.ROOT / "reli_lims/reli_lims/doctype/test_program/test_program.py")
        self.assertIn("guard_program", controller.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
