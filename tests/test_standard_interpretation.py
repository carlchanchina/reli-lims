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


if __name__ == "__main__":
    unittest.main()
