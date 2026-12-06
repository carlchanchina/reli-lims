"""Company resolution belongs to the controller, not a self-referencing default."""
import json
from pathlib import Path
import unittest


class RequestMetadataTest(unittest.TestCase):
    def test_company_does_not_fetch_nonexistent_company_column(self):
        root = Path(__file__).resolve().parents[1]
        schema = json.loads((root/'reli_lims/reli_lims/doctype/test_request/test_request.json').read_text())
        company = next(field for field in schema['fields'] if field['fieldname'] == 'company')
        self.assertFalse(company.get('default'))
        self.assertEqual(company['options'], 'Company')

    def test_company_resolution_delegates_to_commercial_access(self):
        """公司解析只保留一套口径：默认值/权限校验都走商业投影模块。"""
        root = Path(__file__).resolve().parents[1]
        source = (root/'reli_lims/reli_lims/doctype/test_request/test_request.py').read_text()
        self.assertIn('from reli_lims.commercial_access import resolve_company', source)
        self.assertNotIn("get_user_default('Company')", source)
        self.assertNotIn("get_global_default('company')", source)
