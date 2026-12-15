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
  * a record looked up without a customer filter, or a record-id URL whose
    record check the detector does not recognise, is not reviewed in
    docs/security/authz-object-review.json (117.49),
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

    def test_flagged_record_lookups_are_reviewed(self):
        """117.49: every record lookup flagged as made without a customer filter has
        a reviewed entry naming the check that limits it, and every entry still
        matches a flagged endpoint."""
        unreviewed = [(e['route'], e['view']) for e in _inventory()['endpoints'] if e.get('review')]
        self.assertEqual(unreviewed, [], 'Record lookups without a customer filter: add the customer / record '
                         'check, or review it in docs/security/authz-object-review.json (check, reviewed, '
                         'reviewed_by)')
        reviewed = {(e['route'], e['view']) for e in _inventory()['endpoints']
                    if e['object_check'][0].startswith('reviewed: ')}
        for key, entry in detector.load_object_review().items():
            for field in ('check', 'reviewed', 'reviewed_by'):
                self.assertTrue(entry.get(field), f'{key} lacks {field}')
            self.assertIn(key, reviewed, f'review entry {key} matches no flagged endpoint (remove it)')

    def test_record_id_urls_have_a_detected_or_reviewed_check(self):
        """117.49: every URL that carries a record id has a record check the
        detector recognises, or a reviewed entry naming it; a new one without
        either fails CI."""
        missing = [(e['route'], e['view']) for e in _inventory()['endpoints']
                   if e['object_check'] == ['not detected']]
        self.assertEqual(missing, [], 'Record-id URLs without a detected record check: scope the lookup to '
                         'the customers the user can reach, or review the check in '
                         'docs/security/authz-object-review.json (check, reviewed, reviewed_by)')

    def test_fixed_redirects_with_a_record_id_read_no_record(self):
        """117.49: the admin's "<object_id>/" redirect is reported as reading no record."""
        rows = [e for e in _inventory()['endpoints']
                if e['view'] == 'django.views.generic.base.RedirectView' and e['route'].startswith('/admin/')
                and '<path:object_id>' in e['route']]
        self.assertTrue(rows)
        for e in rows:
            self.assertTrue(e['object_check'][0].startswith('n/a (fixed redirect'), e['route'])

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
