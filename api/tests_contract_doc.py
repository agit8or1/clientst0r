"""Phase 43.6 — docs/api-multi-org.md describes the multi-organization API as
the code implements it: the same scope names, key prefixes and addresses.
The behaviour itself is tested in api/tests.py (MultiOrgAPIKeyScopeTests,
OrganizationViewSetTests) and api/tests_authz_tech.py."""
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase
from django.urls import Resolver404, resolve

from api import models as api_models

DOC = Path(settings.BASE_DIR) / 'docs' / 'api-multi-org.md'


class MultiOrgContractDocTests(SimpleTestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.text = DOC.read_text()

    def _scope_choices(self):
        field = api_models.APIKey._meta.get_field('scope')
        return {value for value, _label in field.choices}

    def test_scope_table_matches_the_model(self):
        table = set(re.findall(r'^\| `([a-z_]+)`', self.text, re.M))
        self.assertEqual(table, self._scope_choices())

    def test_key_prefixes_match(self):
        self.assertIn(f'start with `{api_models.API_KEY_PREFIX}`', self.text)
        for legacy in api_models.LEGACY_API_KEY_PREFIXES:
            self.assertIn(f'`{legacy}`', self.text)
        for example in re.findall(r'Bearer ([a-z_]+_live_)', self.text):
            self.assertEqual(example, api_models.API_KEY_PREFIX)

    def test_documented_addresses_exist(self):
        paths = set(re.findall(r'`(/api/[a-z/]*)`', self.text))
        paths |= {'/' + p for p in re.findall(r'your-domain\.com/(api/[a-z/]+)', self.text)}
        self.assertGreaterEqual(len(paths), 4)
        for path in sorted(paths):
            with self.subTest(path=path):
                try:
                    resolve(path)
                except Resolver404:
                    self.fail(f'{path} is documented but not routed')
