"""Test Standard -> 文档系统解读版本指针的离线单测（不依赖 Frappe 运行时）。"""
import unittest

from reli_lims import standard_interpretation as reference

HASH = "a" * 64


class TestReferenceErrors(unittest.TestCase):
    def test_all_empty_is_allowed(self):
        self.assertEqual(reference.reference_errors({}), [])
        self.assertEqual(reference.reference_errors({
            "interpretation_document": "",
            "interpretation_version": None,
            "interpretation_hash": None,
        }), [])

    def test_complete_reference_is_allowed(self):
        self.assertEqual(reference.reference_errors({
            "interpretation_document": "WD-IN-2026-0361",
            "interpretation_version": "AV-STD-0361-v2",
            "interpretation_hash": HASH,
        }), [])

    def test_partial_reference_is_rejected(self):
        errors = reference.reference_errors({
            "interpretation_document": "WD-IN-2026-0361",
            "interpretation_version": "AV-STD-0361-v2",
            "interpretation_hash": "",
        })
        self.assertTrue(any("三项齐全" in e for e in errors))
        self.assertTrue(any("interpretation_hash" in e for e in errors))

    def test_hash_must_look_like_sha256(self):
        errors = reference.reference_errors({
            "interpretation_document": "WD-IN-2026-0361",
            "interpretation_version": "v2",
            "interpretation_hash": "latest",
        })
        self.assertTrue(any("sha256" in e for e in errors))

    def test_uppercase_hash_is_accepted_and_normalized(self):
        # 部分工具输出大写 sha256：校验应接受，但入库必须统一小写
        digest = "A" * 64
        values = reference.normalize({
            "interpretation_document": "WD-IN-2026-0361",
            "interpretation_version": "AV-STD-0361-v2",
            "interpretation_hash": digest,
        })
        self.assertEqual(values["interpretation_hash"], "a" * 64)
        self.assertEqual(reference.reference_errors(values), [])

    def test_short_hash_is_rejected(self):
        # 32 位是 MD5，契约写的是 sha256，不能放行
        errors = reference.reference_errors({
            "interpretation_document": "WD-IN-2026-0361",
            "interpretation_version": "AV-STD-0361-v2",
            "interpretation_hash": "a" * 32,
        })
        self.assertTrue(any("64 位" in e for e in errors))

    def test_whitespace_inside_values_is_rejected(self):
        errors = reference.reference_errors({
            "interpretation_document": "WD-IN 2026 0361",
            "interpretation_version": "AV-STD-0361-v2",
            "interpretation_hash": HASH,
        })
        self.assertTrue(any("空白" in e for e in errors))

    def test_object_with_attributes_is_supported(self):
        class Doc:
            interpretation_document = "WD-IN-2026-0361"
            interpretation_version = "AV-STD-0361-v2"
            interpretation_hash = HASH

        self.assertEqual(reference.reference_errors(Doc()), [])


class TestNormalize(unittest.TestCase):
    def test_strips_and_lowercases_hash(self):
        values = reference.normalize({
            "interpretation_document": "  WD-IN-2026-0361  ",
            "interpretation_version": " AV-STD-0361-v2 ",
            "interpretation_hash": " " + HASH.upper() + " ",
        })
        self.assertEqual(values["interpretation_document"], "WD-IN-2026-0361")
        self.assertEqual(values["interpretation_version"], "AV-STD-0361-v2")
        self.assertEqual(values["interpretation_hash"], HASH)

    def test_missing_keys_become_empty_strings(self):
        values = reference.normalize({})
        self.assertEqual(
            {name: values[name] for name in reference.REFERENCE_FIELDS},
            {"interpretation_document": "", "interpretation_version": "", "interpretation_hash": ""},
        )


class TestReferenceWriteLock(unittest.TestCase):
    """attach / detach 都必须取行锁：否则并发回调会 lost update（#38 评审第 3 条）。"""

    def setUp(self):
        import sys
        import types

        calls = []
        self.calls = calls

        class FakeDoc:
            def __init__(self):
                self.values = {
                    "interpretation_document": "WD-IN-2026-0361",
                    "interpretation_version": "AV-STD-0361-v2",
                    "interpretation_hash": HASH,
                }
                self.saved = 0
                self.comments = []

            def check_permission(self, perm):
                calls.append(("perm", perm))

            def get(self, name):
                return self.values.get(name)

            def set(self, name, value):
                self.values[name] = value

            def add_comment(self, kind, text):
                self.comments.append((kind, text))

            def save(self):
                self.saved += 1

        self.doc = FakeDoc()

        def get_doc(doctype, name, for_update=False):
            calls.append(("get_doc", doctype, name, for_update))
            return self.doc

        fake = types.ModuleType("frappe")
        fake.get_doc = get_doc
        fake.flags = {}
        fake.throw = lambda message: (_ for _ in ()).throw(RuntimeError(message))

        self._previous = sys.modules.get("frappe")
        sys.modules["frappe"] = fake

    def tearDown(self):
        import sys

        if self._previous is None:
            sys.modules.pop("frappe", None)
        else:
            sys.modules["frappe"] = self._previous

    def test_attach_takes_row_lock(self):
        reference.attach_reference("GB/T 2423.1-2008", "WD-IN-2026-0361", "AV-STD-0361-v3", "b" * 64)
        self.assertIn(("get_doc", "Test Standard", "GB/T 2423.1-2008", True), self.calls)
        self.assertEqual(self.doc.saved, 1)

    def test_detach_takes_row_lock(self):
        reference.detach_reference("GB/T 2423.1-2008")
        self.assertIn(("get_doc", "Test Standard", "GB/T 2423.1-2008", True), self.calls)
        self.assertEqual(self.doc.saved, 1)
        self.assertEqual(self.doc.get("interpretation_hash"), "")


class TestCreatePathGate(unittest.TestCase):
    """create 时自带指针同样绕过 attach_reference，必须被拦（#38 评审建议）。"""

    def setUp(self):
        import sys
        import types

        self.thrown = []

        class FakeDoc:
            def __init__(self):
                self.values = {
                    "interpretation_document": "WD-IN-2026-0361",
                    "interpretation_version": "AV-STD-0361-v3",
                    "interpretation_hash": "b" * 64,
                }

            def get(self, name):
                return self.values.get(name)

            def get_doc_before_save(self):
                return None

        self.doc = FakeDoc()

        def throw(message):
            raise RuntimeError(message)

        fake = types.ModuleType("frappe")
        fake.flags = {}
        fake.throw = throw
        self._previous = sys.modules.get("frappe")
        sys.modules["frappe"] = fake

    def tearDown(self):
        import sys

        if self._previous is None:
            sys.modules.pop("frappe", None)
        else:
            sys.modules["frappe"] = self._previous

    def test_create_with_reference_is_rejected(self):
        with self.assertRaises(RuntimeError) as ctx:
            reference.validate_reference(self.doc)
        self.assertIn("新建 Test Standard 时不能自带标准解读引用", str(ctx.exception))

    def test_create_without_reference_passes(self):
        self.doc.values = {name: "" for name in reference.REFERENCE_FIELDS}
        reference.validate_reference(self.doc)  # 不该抛

    def test_write_flag_is_the_only_bypass(self):
        import sys

        sys.modules["frappe"].flags[reference.WRITE_FLAG] = True
        reference.validate_reference(self.doc)  # attach_reference 内部走这条路


class TestUpdatePathGate(unittest.TestCase):
    """更新路径：已有指针被手改同样绕过 attach/detach，必须被拦（#38 第 5 轮评审建议）。

    这是审计门禁的关键一半——只测 create 路径的话，后续改动可能悄悄把
    get_doc_before_save() 的比较分支放开而没人发现。
    """

    def setUp(self):
        import sys
        import types

        baseline = {
            "interpretation_document": "WD-IN-2026-0361",
            "interpretation_version": "AV-STD-0361-v3",
            "interpretation_hash": "b" * 64,
        }

        class Values:
            def __init__(self, values):
                self.values = values

            def get(self, name):
                return self.values.get(name)

        previous = Values(dict(baseline))

        class FakeDoc(Values):
            def get_doc_before_save(self):
                return previous

        self.doc = FakeDoc(dict(baseline))

        fake = types.ModuleType("frappe")
        fake.flags = {}
        fake.throw = lambda message: (_ for _ in ()).throw(RuntimeError(message))
        self._previous = sys.modules.get("frappe")
        sys.modules["frappe"] = fake

    def tearDown(self):
        import sys

        if self._previous is None:
            sys.modules.pop("frappe", None)
        else:
            sys.modules["frappe"] = self._previous

    def test_unchanged_reference_passes(self):
        reference.validate_reference(self.doc)  # 编辑正文等无关字段不该被拦

    def test_hand_edited_hash_is_rejected(self):
        self.doc.values["interpretation_hash"] = "c" * 64
        with self.assertRaises(RuntimeError) as ctx:
            reference.validate_reference(self.doc)
        self.assertIn("只能由文档系统回写", str(ctx.exception))
        self.assertIn("interpretation_hash", str(ctx.exception))

    def test_hand_cleared_reference_is_rejected(self):
        # 清空三个字段能绕过 reference_errors（全空合法），所以必须靠「与旧值比对」拦住：
        # 摘除指针只能走 detach_reference，否则审计链上看不出是谁摘的。
        for name in reference.REFERENCE_FIELDS:
            self.doc.values[name] = ""
        with self.assertRaises(RuntimeError) as ctx:
            reference.validate_reference(self.doc)
        self.assertIn("只能由文档系统回写", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
