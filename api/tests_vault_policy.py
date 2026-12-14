"""REST API and GraphQL vault paths through vault.policy.decide() (151.5, WP-02b).

One test (or class) per INVENTORY gap the package closes on these channels:
G-03 reveal throttle, G-04 organization move, G-05 audit before decrypt and per
field, G-06 read-scoped API keys, G-12 metadata audit and no-store; plus the
policy state (lockdown) and the portal-user rule on the API channel.
"""
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from accounts.models import Membership, Role, RoleTemplate
from api.models import APIKey
from api.tests_view_permissions import TEST_MIDDLEWARE
from audit.models import AuditLog
from core.models import Organization
from vault import policy_state
from vault.models import Password, VaultRevealRequest

SECRET = 'synthetic-rest-secret-151'
LICENSE = 'SYN-LIC-1515-ABCD'


def _password(org, title='Router', **extra):
    pw = Password.objects.create(organization=org, title=title, username='admin', **extra)
    pw.set_password(SECRET)
    pw.save()
    return pw


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class _Base(TestCase):
    def setUp(self):
        cache.clear()
        policy_state.clear_snapshot_cache()
        self.org = Organization.objects.create(name='Example Clinic', slug='rvp-a')
        self.other = Organization.objects.create(name='Example Accounting', slug='rvp-b')
        self.user = User.objects.create_user('rvp-owner', password='pw')
        Membership.objects.create(user=self.user, organization=self.org, role=Role.OWNER, is_active=True)
        self.pw = _password(self.org)
        self.client = Client()
        self.client.force_login(self.user)

    def tearDown(self):
        policy_state.clear_snapshot_cache()

    def key(self, resource_scopes, role=Role.OWNER):
        obj, plain = APIKey.create_key(self.org, self.user, 'rvp', role=role, resource_scopes=resource_scopes)
        return obj, Client(HTTP_AUTHORIZATION=f'Bearer {plain}')


class RevealThrottleTests(_Base):
    """G-03: REST reveals count against the vault's own 30/hour limit."""

    def test_reveal_limit_is_enforced_on_rest(self):
        codes = [self.client.post(f'/api/passwords/{self.pw.pk}/reveal/').status_code for _ in range(31)]
        self.assertEqual(codes[:30], [200] * 30)
        self.assertEqual(codes[30], 429)

    def test_reveal_limit_is_shared_with_the_web_and_extension_counter(self):
        from django_ratelimit.core import is_ratelimited
        from django.test import RequestFactory
        req = RequestFactory().post('/')
        req.user = self.user
        for _ in range(30):
            is_ratelimited(req, group='vault.reveal', key='user', rate='30/h', increment=True)
        resp = self.client.get(f'/api/passwords/{self.pw.pk}/?reveal=true')
        self.assertEqual(resp.status_code, 429)
        self.assertNotIn(SECRET, resp.content.decode())

    def test_metadata_reads_are_not_counted(self):
        for _ in range(35):
            self.assertEqual(self.client.get(f'/api/passwords/{self.pw.pk}/').status_code, 200)


class MoveTests(_Base):
    """G-04: moving an entry needs vault_edit at the source and vault_create +
    vault_edit at the target, and stays refused until re-encryption exists."""

    def setUp(self):
        super().setUp()
        s = self.client.session
        s['current_organization_id'] = self.org.pk
        s.save()

    def test_move_with_only_view_in_target_is_refused_and_the_denial_audited(self):
        viewer = RoleTemplate.objects.create(name='rvp viewer', vault_view=True)
        Membership.objects.create(user=self.user, organization=self.other, role=Role.READONLY,
                                  role_template=viewer, is_active=True)
        resp = self.client.patch(f'/api/passwords/{self.pw.pk}/', {'organization': self.other.pk},
                                 content_type='application/json')
        self.assertEqual(resp.status_code, 400)
        denied = AuditLog.objects.filter(action='vault_access_denied', object_id=self.pw.pk).latest('pk')
        self.assertEqual(denied.extra_data['action'], 'move')
        self.assertEqual(denied.extra_data['code'], 'permission_denied')
        self.pw.refresh_from_db()
        self.assertEqual(self.pw.organization_id, self.org.pk)
        self.assertEqual(self.pw.get_password(), SECRET)

    def test_move_with_full_rights_is_still_refused_and_secret_stays_readable(self):
        Membership.objects.create(user=self.user, organization=self.other, role=Role.OWNER, is_active=True)
        resp = self.client.patch(f'/api/passwords/{self.pw.pk}/', {'organization': self.other.pk},
                                 content_type='application/json')
        self.assertEqual(resp.status_code, 400)
        self.pw.refresh_from_db()
        self.assertEqual(self.pw.organization_id, self.org.pk)
        self.assertEqual(self.pw.get_password(), SECRET)


class AuditBeforeDecryptTests(_Base):
    """G-05: nothing is decrypted or generated before its audit row, and each
    disclosed field has its own row."""

    def _otp_entry(self):
        pw = _password(self.org, 'Mail admin', password_type='otp')
        pw.set_otp_secret('JBSWY3DPEHPK3PXP')
        pw.license_key = LICENSE
        pw.save()
        return pw

    def test_reveal_query_writes_one_row_per_field(self):
        pw = self._otp_entry()
        resp = self.client.get(f'/api/passwords/{pw.pk}/?reveal=true')
        self.assertEqual(resp.status_code, 200, resp.content)
        body = resp.json()
        self.assertEqual(body['password'], SECRET)
        self.assertEqual(body['license_key'], LICENSE)
        self.assertTrue(body['otp_code'])
        fields = set(AuditLog.objects.filter(object_type='password', object_id=pw.pk,
                                             extra_data__channel='api')
                     .values_list('extra_data__field', flat=True))
        self.assertTrue({'password', 'license_key', 'totp_code'} <= fields)
        self.assertIn('no-store', resp['Cache-Control'])

    def test_nothing_is_decrypted_when_the_audit_cannot_be_written(self):
        pw = self._otp_entry()
        with patch('vault.disclosure._write_audit', side_effect=RuntimeError('audit down')), \
                patch.object(Password, 'get_password', side_effect=AssertionError('decrypted')) as get_pw, \
                patch.object(Password, 'generate_otp', side_effect=AssertionError('generated')) as gen:
            resp = self.client.get(f'/api/passwords/{pw.pk}/?reveal=true')
            otp = self.client.get(f'/api/passwords/{pw.pk}/otp/')
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(otp.status_code, 503)
        get_pw.assert_not_called()
        gen.assert_not_called()
        self.assertNotIn(SECRET, resp.content.decode())

    def test_serializer_never_decrypts_on_its_own(self):
        from api.serializers import PasswordDetailSerializer
        with patch.object(Password, 'get_password', side_effect=AssertionError('decrypted')):
            data = PasswordDetailSerializer(self.pw, context={}).data
        self.assertEqual(data['password'], '**********')
        self.assertIsNone(data['otp_code'])

    def test_approval_is_spent_once_for_all_fields(self):
        pw = self._otp_entry()
        Password.objects.filter(pk=pw.pk).update(requires_reveal_approval=True)
        other = User.objects.create_user('rvp-approver', password='pw')
        VaultRevealRequest.objects.create(password=pw, requester=self.user, status='approved',
                                          justification='Synthetic maintenance window', decided_by=other,
                                          # 151.12: bound to a channel and an end time
                                          channel='api', action='any', decided_at=timezone.now(),
                                          expires_at=timezone.now() + timedelta(hours=1))
        self.assertEqual(self.client.get(f'/api/passwords/{pw.pk}/?reveal=true').status_code, 200)
        second = self.client.get(f'/api/passwords/{pw.pk}/?reveal=true')
        self.assertEqual(second.status_code, 403)
        self.assertEqual(second.json()['code'], 'approval_required')


class ApiKeyScopeTests(_Base):
    """G-06: an API key with read-only vault access never reveals."""

    def test_read_scoped_key_cannot_reveal_but_still_reads_metadata(self):
        _, c = self.key({'vault': 'read'})
        self.assertEqual(c.get(f'/api/passwords/{self.pw.pk}/').status_code, 200)
        for resp in (c.get(f'/api/passwords/{self.pw.pk}/?reveal=true'),
                     c.get(f'/api/passwords/{self.pw.pk}/otp/')):
            self.assertEqual(resp.status_code, 403)
            self.assertEqual(resp.json()['code'], 'api_scope_write_required')
            self.assertNotIn(SECRET, resp.content.decode())

    def test_write_scoped_and_unrestricted_keys_reveal(self):
        for scopes in ({'vault': 'write'}, None):
            _, c = self.key(scopes)
            resp = c.get(f'/api/passwords/{self.pw.pk}/?reveal=true')
            self.assertEqual(resp.status_code, 200, resp.content)
            self.assertEqual(resp.json()['password'], SECRET)

    def test_transition_date_keeps_read_keys_revealing_with_an_audit_mark(self):
        _, c = self.key({'vault': 'read'})
        with override_settings(VAULT_API_READ_SCOPE_REVEAL_UNTIL='2999-01-01'):
            resp = c.get(f'/api/passwords/{self.pw.pk}/?reveal=true')
        self.assertEqual(resp.status_code, 200, resp.content)
        row = AuditLog.objects.filter(object_id=self.pw.pk, extra_data__field='password').latest('pk')
        self.assertTrue(row.extra_data.get('scope_transition'))
        with override_settings(VAULT_API_READ_SCOPE_REVEAL_UNTIL='2000-01-01'):
            self.assertEqual(c.get(f'/api/passwords/{self.pw.pk}/?reveal=true').status_code, 403)
        with override_settings(VAULT_API_READ_SCOPE_REVEAL_UNTIL='not-a-date'):
            self.assertEqual(c.get(f'/api/passwords/{self.pw.pk}/?reveal=true').status_code, 403)

    def test_affected_keys_are_listed_in_system_warnings_not_revoked(self):
        obj, c = self.key({'vault': 'read'})
        from core.system_warnings import collect_system_warnings
        ws = [w for w in collect_system_warnings('info') if w['id'].startswith('vault_api_read_scope_reveal')]
        self.assertEqual(len(ws), 1)
        self.assertIn('1 key', ws[0]['title'])
        obj.refresh_from_db()
        self.assertTrue(obj.is_active)
        self.assertEqual(c.get('/api/passwords/').status_code, 200)


class MetadataAuditTests(_Base):
    """G-12: list and retrieve are audited and never cached."""

    def test_list_and_detail_are_audited_and_no_store(self):
        listing = self.client.get('/api/passwords/')
        self.assertEqual(listing.status_code, 200)
        self.assertIn('no-store', listing['Cache-Control'])
        self.assertTrue(AuditLog.objects.filter(extra_data__event='vault_metadata_list',
                                                extra_data__channel='api').exists())
        detail = self.client.get(f'/api/passwords/{self.pw.pk}/')
        self.assertIn('no-store', detail['Cache-Control'])
        self.assertTrue(AuditLog.objects.filter(object_id=self.pw.pk, action='read',
                                                extra_data__channel='api').exists())


class PolicyStateTests(_Base):
    """Lockdown and the portal-user rule apply to the API channel."""

    def test_api_lockdown_hides_and_refuses(self):
        from vault.models_security import VaultLockdown
        VaultLockdown.objects.create(scope='api')
        self.assertEqual(self.client.get('/api/passwords/').json()['count'], 0)
        detail = self.client.get(f'/api/passwords/{self.pw.pk}/')
        self.assertEqual(detail.status_code, 423)
        self.assertEqual(detail.json()['code'], 'lockdown_active')
        reveal = self.client.post(f'/api/passwords/{self.pw.pk}/reveal/')
        self.assertEqual(reveal.status_code, 423)
        self.assertNotIn(SECRET, reveal.content.decode())

    def test_customer_lockdown_leaves_other_customers_listed(self):
        from vault.models_security import VaultLockdown
        Membership.objects.create(user=self.user, organization=self.other, role=Role.OWNER, is_active=True)
        theirs = _password(self.other, 'Other router')
        VaultLockdown.objects.create(scope='customer', organization=self.org)
        ids = {r['id'] for r in self.client.get('/api/passwords/?organization=all').json()['results']}
        self.assertNotIn(self.pw.pk, ids)
        self.assertIn(theirs.pk, ids)

    def test_portal_user_is_refused_on_every_bearer_channel(self):
        # The web middleware already redirects portal users; decide() now
        # refuses them on the API, mobile and extension channels too.
        from django.test import RequestFactory
        from vault.policy import AccessRequest, decide
        req = RequestFactory().post('/')
        req.user = self.user
        req.auth = object()
        for channel in ('api', 'mobile', 'extension'):
            access = AccessRequest(user=self.user, request=req, channel=channel, action='reveal_password',
                                   credential=self.pw)
            self.assertTrue(decide(access).allowed, channel)
            with patch('core.portal_surface.is_portal_user', return_value=True):
                decision = decide(access)
            self.assertFalse(decision.allowed, channel)
            self.assertEqual(decision.code, 'reveal_denied')


class GraphQLTests(_Base):
    """GraphQL lists metadata only through decide(action='list'), audited."""

    QUERY = '{ passwords { id title } }'

    def _query(self):
        resp = self.client.post('/api/v2/graphql/', {'query': self.QUERY}, content_type='application/json')
        self.assertEqual(resp.status_code, 200, resp.content)
        return {int(r['id']) for r in resp.json()['data']['passwords']}

    def test_lists_and_audits(self):
        self.assertEqual(self._query(), {self.pw.pk})
        self.assertTrue(AuditLog.objects.filter(extra_data__event='vault_metadata_list').exists())

    def test_lockdown_hides_entries(self):
        from vault.models_security import VaultLockdown
        VaultLockdown.objects.create(scope='api')
        self.assertEqual(self._query(), set())
