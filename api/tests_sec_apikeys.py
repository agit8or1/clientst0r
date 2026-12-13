"""Security remediation 117.8 / 117.9: an API key's access is the
intersection of its level, scope, the owner's current permissions and
membership, the customer's state, record scope, network rules, certificate,
expiry and revocation; Read-Only keys never write or reveal; a machine
identity never uses an approval granted to a person; key lifecycle changes
(re-enabling, rotation) cannot undo a revocation; plaintext keys never reach
the logs or the audit trail."""
import logging
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role, RoleTemplate
from api.models import APIKey, APIKeyScope
from api.tests_view_permissions import FULL, TEST_MIDDLEWARE, _password, _rows
from assets.models import Asset
from audit.models import AuditLog
from core.models import Organization
from docs.models import Document


def _login(client, user, org):
    client.force_login(user)
    s = client.session
    s['2fa_prompted'] = True
    s['current_organization_id'] = org.id
    s.save()


def _make_msp_tech(user, global_role=None, client_scope='all', orgs=()):
    from accounts.models import UserProfile, UserType
    profile, _ = UserProfile.objects.get_or_create(user=user)
    profile.user_type = UserType.STAFF
    profile.global_role_template = global_role
    profile.client_scope = client_scope
    profile.save()
    if orgs:
        profile.scope_organizations.set(orgs)
    return user


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class _Base(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='SK-A', slug='sk-a')
        self.other = Organization.objects.create(name='SK-B', slug='sk-b')
        self.user = User.objects.create_user('sk-owner', password='pw')
        self.m = Membership.objects.create(user=self.user, organization=self.org, role=Role.OWNER,
                                           is_active=True)
        self.asset = Asset.objects.create(organization=self.org, name='sk-asset', asset_type='server')

    def key(self, role=Role.OWNER, scope=APIKeyScope.SINGLE, org=None, user=None):
        obj, raw = APIKey.create_key(organization=org or self.org, user=user or self.user, name='k',
                                     role=role, scope=scope)
        return obj, raw

    def client_for(self, raw):
        return Client(HTTP_AUTHORIZATION=f'Bearer {raw}')


class KeyIntersectionTests(_Base):
    """Every dimension takes access away on the next request."""

    def test_baseline_works(self):
        _, raw = self.key()
        self.assertEqual(self.client_for(raw).get('/api/assets/').status_code, 200)

    def test_unknown_level_fails_closed(self):
        obj, raw = self.key()
        APIKey.objects.filter(pk=obj.pk).update(role='superadmin')
        self.assertEqual(self.client_for(raw).get('/api/assets/').status_code, 401)

    def test_unknown_level_grants_nothing_in_level_check(self):
        from api.permissions import key_role_allows

        class R:
            api_key = APIKey(role='')
        self.assertFalse(key_role_allows(R(), 'assets_view'))

    def test_unknown_scope_fails_closed(self):
        obj, raw = self.key()
        APIKey.objects.filter(pk=obj.pk).update(scope='everything')
        self.assertEqual(self.client_for(raw).get('/api/assets/').status_code, 401)

    def test_unknown_scope_reaches_nothing(self):
        from api.scoping import _key_reach_ids
        obj, _ = self.key()
        obj.scope = 'bogus'
        self.assertEqual(_key_reach_ids(obj, self.user), [])

    def test_permission_removed(self):
        _, raw = self.key()
        c = self.client_for(raw)
        self.assertEqual(c.get('/api/assets/').status_code, 200)
        self.m.role_template = RoleTemplate.objects.create(name='sk-noapi', **dict(FULL, api_access=False))
        self.m.save()
        self.assertEqual(c.get('/api/assets/').status_code, 401)

    def test_membership_removed(self):
        _, raw = self.key()
        c = self.client_for(raw)
        self.assertEqual(c.get('/api/assets/').status_code, 200)
        self.m.is_active = False
        self.m.save()
        self.assertEqual(c.get('/api/assets/').status_code, 401)

    def test_customer_offboarded(self):
        _, raw = self.key()
        self.org.is_active = False
        self.org.save()
        self.assertEqual(self.client_for(raw).get('/api/assets/').status_code, 401)

    def test_account_suspended(self):
        _, raw = self.key()
        self.user.is_active = False
        self.user.save()
        self.assertEqual(self.client_for(raw).get('/api/assets/').status_code, 401)

    def test_expired(self):
        obj, raw = self.key()
        APIKey.objects.filter(pk=obj.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.client_for(raw).get('/api/assets/').status_code, 401)

    def test_revoked_and_deleted(self):
        obj, raw = self.key()
        APIKey.objects.filter(pk=obj.pk).update(is_active=False)
        self.assertEqual(self.client_for(raw).get('/api/assets/').status_code, 401)
        obj.delete()
        self.assertEqual(self.client_for(raw).get('/api/assets/').status_code, 401)

    def test_certificate_required(self):
        obj, raw = self.key()
        APIKey.objects.filter(pk=obj.pk).update(client_cert_sha256='a' * 64)
        self.assertEqual(self.client_for(raw).get('/api/assets/').status_code, 401)

    def test_network_restriction(self):
        from api import key_lifecycle
        obj, raw = self.key()
        key_lifecycle.set_sources(obj, ['198.51.100.0/24'], self.user)
        self.assertEqual(self.client_for(raw).get('/api/assets/').status_code, 403)

    def test_all_scope_only_reaches_customers_with_api_access(self):
        Membership.objects.create(user=self.user, organization=self.other, is_active=True,
                                  role_template=RoleTemplate.objects.create(
                                      name='sk-b-noapi', **dict(FULL, api_access=False)))
        Asset.objects.create(organization=self.other, name='sk-other-asset', asset_type='server')
        _, raw = self.key(scope=APIKeyScope.ALL)
        c = self.client_for(raw)
        orgs = {o['id'] for o in _rows(c.get('/api/organizations/'))}
        self.assertEqual(orgs, {self.org.id})
        names = {a['name'] for a in _rows(c.get('/api/assets/?organization=all'))}
        self.assertNotIn('sk-other-asset', names)
        self.assertEqual(c.get(f'/api/assets/?organization={self.other.id}').status_code, 403)

    def test_restricted_technician_all_key_bounded_by_client_scope(self):
        tech = User.objects.create_user('sk-tech', password='pw')
        role = RoleTemplate.objects.create(name='sk-global', **FULL)
        _make_msp_tech(tech, global_role=role, client_scope='selected', orgs=[self.org])
        _, raw = self.key(scope=APIKeyScope.ALL, user=tech)
        orgs = {o['id'] for o in _rows(self.client_for(raw).get('/api/organizations/'))}
        self.assertIn(self.org.id, orgs)
        self.assertNotIn(self.other.id, orgs)

    def test_record_scope_own_limits_key(self):
        self.m.record_scope = 'own'
        self.m.save()
        other_user = User.objects.create_user('sk-author', password='pw')
        Document.objects.create(organization=self.org, title='mine', slug='sk-mine', created_by=self.user,
                                is_published=True)
        Document.objects.create(organization=self.org, title='theirs', slug='sk-theirs',
                                created_by=other_user, is_published=True)
        _, raw = self.key()
        titles = {d['title'] for d in _rows(self.client_for(raw).get('/api/documents/'))}
        self.assertEqual(titles, {'mine'})


class ReadOnlyKeyTests(_Base):
    def test_read_only_key_never_writes_anywhere(self):
        _, raw = self.key(role=Role.READONLY)
        c = self.client_for(raw)
        r = c.post('/api/assets/', {'name': 'x', 'asset_type': 'server'}, content_type='application/json')
        self.assertEqual(r.status_code, 403)
        self.assertIn('Read-Only', r.json()['detail'])
        # The backstop covers every write method and endpoint family.
        for method, url in (('patch', f'/api/assets/{self.asset.pk}/'), ('delete', f'/api/assets/{self.asset.pk}/'),
                            ('post', '/api/contacts/'), ('put', f'/api/assets/{self.asset.pk}/')):
            self.assertEqual(getattr(c, method)(url, {}, content_type='application/json').status_code, 403,
                             (method, url))
        self.assertTrue(Asset.objects.filter(pk=self.asset.pk, name='sk-asset').exists())
        refused = AuditLog.objects.filter(action='api_call', success=False, user=self.user)
        self.assertTrue(refused.exists())
        self.assertEqual(refused.first().extra_data.get('refused'), 'read_only_key')

    def test_read_only_key_never_reveals(self):
        pw = _password(self.org, 'sk-pw')
        _, raw = self.key(role=Role.READONLY)
        c = self.client_for(raw)
        for r in (c.get(f'/api/passwords/{pw.pk}/?reveal=true'), c.post(f'/api/passwords/{pw.pk}/reveal/'),
                  c.get(f'/api/passwords/{pw.pk}/otp/'), c.get(f'/api/passwords/{pw.pk}/')):
            self.assertNotIn('s3cret-value', r.content.decode())

    def test_api_key_not_accepted_by_mobile_vault_or_graphql(self):
        pw = _password(self.org, 'sk-pw2')
        _, raw = self.key()
        c = self.client_for(raw)
        r = c.post(f'/api/mobile/v1/vault/{pw.pk}/reveal/')
        self.assertIn(r.status_code, (401, 403))
        self.assertNotIn('s3cret-value', r.content.decode())
        r = c.post('/api/v2/graphql/', {'query': '{ passwords { id title } }'}, content_type='application/json')
        self.assertNotIn('s3cret-value', r.content.decode())
        self.assertNotIn('sk-pw2', r.content.decode())


class MachineIdentityApprovalTests(_Base):
    def test_key_cannot_use_an_approval_granted_to_the_person(self):
        from vault.models import VaultRevealRequest
        pw = _password(self.org, 'sk-gated', requires_reveal_approval=True)
        VaultRevealRequest.objects.create(password=pw, requester=self.user, status='approved',
                                          decided_at=timezone.now(),
                                          expires_at=timezone.now() + timedelta(hours=1))
        _, raw = self.key()
        c = self.client_for(raw)
        for r in (c.post(f'/api/passwords/{pw.pk}/reveal/'), c.get(f'/api/passwords/{pw.pk}/?reveal=true')):
            self.assertEqual(r.status_code, 403)
            self.assertNotIn('s3cret-value', r.content.decode())
            self.assertIn('approval', r.content.decode())
        # The approval was not spent by the refused machine requests.
        self.assertTrue(VaultRevealRequest.objects.filter(password=pw, revealed_at__isnull=True).exists())

    def test_is_machine_identity(self):
        from api.permissions import is_machine_identity

        class R:
            pass
        r = R()
        self.assertFalse(is_machine_identity(r))
        r.api_key = APIKey()
        self.assertTrue(is_machine_identity(r))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class KeyLifecycleTests(_Base):
    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_user('sk-admin', password='pw')
        Membership.objects.create(user=self.admin, organization=self.org, role=Role.ADMIN, is_active=True)
        self.member = User.objects.create_user('sk-member', password='pw')
        Membership.objects.create(user=self.member, organization=self.org, role=Role.EDITOR, is_active=True)

    def _web(self, user):
        c = Client()
        _login(c, user, self.org)
        return c

    def test_owner_cannot_reenable_key_an_administrator_switched_off(self):
        obj, raw = self.key(user=self.member, role=Role.EDITOR)
        url = reverse('api:apikey_toggle', args=[obj.pk])
        self.assertEqual(self._web(self.admin).post(url).status_code, 200)
        obj.refresh_from_db()
        self.assertFalse(obj.is_active)
        self.assertEqual(obj.deactivated_by, self.admin)
        r = self._web(self.member).post(url)
        self.assertEqual(r.status_code, 403)
        obj.refresh_from_db()
        self.assertFalse(obj.is_active)
        self.assertEqual(self.client_for(raw).get('/api/assets/').status_code, 401)

    def test_owner_can_reenable_own_switched_off_key(self):
        obj, _ = self.key(user=self.member, role=Role.EDITOR)
        url = reverse('api:apikey_toggle', args=[obj.pk])
        c = self._web(self.member)
        self.assertEqual(c.post(url).json()['is_active'], False)
        self.assertEqual(c.post(url).json()['is_active'], True)
        events = list(AuditLog.objects.filter(object_type='APIKey', object_id=obj.pk, action='update')
                      .values_list('extra_data__operation', flat=True))
        self.assertIn('api_key_disable', events)
        self.assertIn('api_key_enable', events)

    def test_offboarded_key_needs_an_administrator(self):
        obj, _ = self.key(user=self.member, role=Role.EDITOR)
        APIKey.objects.filter(pk=obj.pk).update(is_active=False)  # as offboarding does
        r = self._web(self.member).post(reverse('api:apikey_toggle', args=[obj.pk]))
        self.assertEqual(r.status_code, 403)

    def test_rotated_key_cannot_be_switched_back_on(self):
        from api import key_lifecycle
        obj, raw = self.key()
        new, new_raw = key_lifecycle.rotate(obj, self.user, 0)
        obj.refresh_from_db()
        self.assertFalse(obj.is_active)
        r = self._web(self.admin).post(reverse('api:apikey_toggle', args=[obj.pk]))
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.client_for(raw).get('/api/assets/').status_code, 401)
        self.assertEqual(self.client_for(new_raw).get('/api/assets/').status_code, 200)

    def test_rotation_grace_period_then_expiry(self):
        from api import key_lifecycle
        obj, raw = self.key()
        key_lifecycle.rotate(obj, self.user, 1)
        self.assertEqual(self.client_for(raw).get('/api/assets/').status_code, 200)
        APIKey.objects.filter(pk=obj.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.client_for(raw).get('/api/assets/').status_code, 401)

    def test_key_creation_is_audited(self):
        r = self._web(self.user).post(reverse('api:apikey_create'), {'name': 'sk-new', 'role': Role.EDITOR,
                                                                       'resource_tickets': 'read'})
        self.assertEqual(r.status_code, 200)
        key = APIKey.objects.get(name='sk-new')
        entry = AuditLog.objects.get(object_type='APIKey', object_id=key.pk, action='create')
        self.assertEqual(entry.extra_data['operation'], 'api_key_create')
        self.assertTrue(entry.extra_data.get('correlation_id'))

    def test_concurrency_limit_still_enforced(self):
        from api import concurrency
        obj, raw = self.key()
        APIKey.objects.filter(pk=obj.pk).update(max_concurrent_requests=1)
        obj.refresh_from_db()
        lease = concurrency.acquire(obj)
        try:
            self.assertEqual(self.client_for(raw).get('/api/assets/').status_code, 429)
        finally:
            concurrency.release(lease)
        self.assertEqual(self.client_for(raw).get('/api/assets/').status_code, 200)


class LeadCaptureKeyTests(_Base):
    url = '/crm/api/leads/capture/'
    body = {'company_name': 'Acme', 'email': 'a@example.com'}

    def setUp(self):
        super().setUp()
        # CRM is MSP-internal: crm_create_lead is a staff-only permission.
        self.user.profile.user_type = 'staff'
        self.user.profile.save()

    def test_lead_capture_applies_every_key_rule(self):
        obj, raw = self.key(role=Role.EDITOR)
        c = self.client_for(raw)
        self.assertEqual(c.post(self.url, self.body, content_type='application/json').status_code, 200)
        APIKey.objects.filter(pk=obj.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(c.post(self.url, self.body, content_type='application/json').status_code, 401)

    def test_lead_capture_refuses_read_only_key(self):
        _, raw = self.key(role=Role.READONLY)
        r = self.client_for(raw).post(self.url, self.body, content_type='application/json')
        self.assertEqual(r.status_code, 403)

    def test_lead_capture_honours_network_rules_and_certificate(self):
        from api import key_lifecycle
        obj, raw = self.key(role=Role.EDITOR)
        key_lifecycle.set_sources(obj, ['198.51.100.0/24'], self.user)
        r = self.client_for(raw).post(self.url, self.body, content_type='application/json')
        self.assertEqual(r.status_code, 403)
        obj2, raw2 = self.key(role=Role.EDITOR)
        APIKey.objects.filter(pk=obj2.pk).update(client_cert_sha256='b' * 64)
        self.assertEqual(self.client_for(raw2).post(self.url, self.body,
                                                    content_type='application/json').status_code, 401)

    def test_lead_capture_refuses_offboarded_customer(self):
        _, raw = self.key(role=Role.EDITOR)
        self.org.is_active = False
        self.org.save()
        self.assertEqual(self.client_for(raw).post(self.url, self.body,
                                                   content_type='application/json').status_code, 401)


class NoPlaintextKeyTests(_Base):
    def test_plaintext_key_never_logged_or_audited(self):
        obj, raw = self.key()
        bad = raw[:-4] + '0000'
        with self.assertLogs(level='DEBUG') as logs:
            logging.getLogger('api_access').info('marker')
            self.client_for(raw).get('/api/assets/')
            self.client_for(raw).post('/api/assets/', {'name': 'n', 'asset_type': 'server'},
                                      content_type='application/json')
            self.client_for(bad).get('/api/assets/')
            self.client_for(raw).get(f'/api/assets/?api_key={raw}')
        text = '\n'.join(logs.output)
        self.assertNotIn(raw, text)
        self.assertNotIn(bad, text)
        for row in AuditLog.objects.all():
            self.assertNotIn(raw, repr((row.description, row.object_repr, row.path, row.extra_data)))

    def test_log_filter_masks_keys(self):
        from audit.apps import SecretLogFilter
        _, raw = self.key()
        record = logging.LogRecord('x', logging.ERROR, __file__, 1, 'failed with %s', (raw,), None)
        SecretLogFilter().filter(record)
        self.assertNotIn(raw, record.getMessage())
        self.assertIn(raw[:12], record.getMessage())

    def test_log_filter_installed_on_handlers(self):
        from audit.apps import SecretLogFilter
        for handler in logging.getLogger().handlers:
            if handler.__class__.__name__ == '_CapturingHandler':
                continue
            self.assertTrue(any(isinstance(f, SecretLogFilter) for f in handler.filters), handler)

    def test_key_stored_hashed(self):
        obj, raw = self.key()
        obj.refresh_from_db()
        self.assertNotIn(raw, repr(obj.__dict__))
        self.assertEqual(obj.key_prefix, raw[:12])
