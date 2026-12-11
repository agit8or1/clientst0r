"""
CI gate for the authorization inventory (117.5 / 117.6).

Fails when
  * docs/security/authz-inventory.json is stale (regenerate with
    python3 scripts/security/authz_inventory.py),
  * an endpoint has no recognised authorization requirement (UNKNOWN) or uses
    a decorator / DRF class the inventory registry has not reviewed,
  * a public endpoint is missing from docs/security/authz-public-allowlist.json,
    an allowlist entry lacks a reason, owner or mechanism, or matches nothing,
  * a GraphQL root field does not require sign-in or has no scoping,
  * an endpoint classified protected answers an anonymous request.

New endpoints must declare authorization (a recognised decorator, DRF
permission class or in-view check) or be added to the reviewed allowlist.
"""
from django.conf import settings as django_settings
from django.test import Client, SimpleTestCase, TestCase, override_settings

from core.authz_inventory import detector
from core.authz_inventory.probe import probe


def _inventory():
    if not hasattr(_inventory, 'value'):
        _inventory.value = detector.build_inventory()
    return _inventory.value


class AuthzInventoryGateTests(SimpleTestCase):

    def test_no_unknown_endpoints(self):
        unknown = [(e['route'], e['view'], e.get('unrecognized', []))
                   for e in _inventory()['endpoints'] if e['classification'] == 'UNKNOWN']
        self.assertEqual(unknown, [], 'Endpoints without a recognised authorization requirement. Add a '
                         'reviewed check, teach core/authz_inventory/registry.py, or allowlist a public endpoint.')

    def test_inventory_file_is_current(self):
        current = detector.INVENTORY_PATH.read_text() if detector.INVENTORY_PATH.exists() else ''
        fresh = detector.render(_inventory())
        if current != fresh:
            import difflib
            diff = '\n'.join(list(difflib.unified_diff(current.splitlines(), fresh.splitlines(),
                                                        lineterm='', n=0))[:12])
            self.fail('docs/security/authz-inventory.json is stale: run python3 scripts/security/authz_inventory.py\n'
                      + diff[:3000])

    def test_allowlist_entries_are_reviewed_and_used(self):
        entries = detector.load_allowlist()['entries']
        for i, e in enumerate(entries):
            for key in ('match', 'reason', 'owner', 'mechanism', 'reviewed'):
                self.assertTrue(e.get(key), f'allowlist entry {i} lacks {key}')
        self.assertEqual(_inventory()['unused_allowlist_entries'], [],
                         'allowlist entries that match no endpoint (remove them)')

    def test_public_endpoints_are_allowlisted_or_fixed_redirects(self):
        for e in _inventory()['endpoints']:
            if e['classification'] == 'public':
                self.assertTrue(e.get('public_reason'), e['route'])

    def test_graphql_root_fields_require_sign_in_and_scope(self):
        for f in _inventory()['graphql']:
            if f['type'] in ('Query',) or f['kind'] == 'mutation':
                self.assertIn('login_required', f['authentication'], f)
                if f['field'] != 'me':
                    self.assertNotEqual(f['scoping'], ['not detected'], f)

    def test_protected_endpoints_declare_authentication(self):
        for e in _inventory()['endpoints']:
            if e['classification'] == 'protected':
                self.assertTrue(e['authentication'], e['route'])


@override_settings(SECURE_SSL_REDIRECT=False, RATELIMIT_ENABLE=False)
class AnonymousProbeTests(TestCase):
    """Every protected endpoint refuses a request without credentials."""

    def test_protected_endpoints_refuse_anonymous_requests(self):
        client = Client(raise_request_exception=False)
        problems = []
        checked = 0
        for record in _inventory()['endpoints']:
            if record['classification'] != 'protected':
                continue
            result = probe(client, record)
            if result is None:
                continue
            checked += 1
            path, method, status, problem = result
            if problem:
                problems.append(f'{method} {path} ({record["view"]}): {problem}')
        self.assertGreater(checked, 1000)
        self.assertEqual(problems, [])
