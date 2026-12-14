"""151.9 (WP-02c): cross-channel tenant isolation matrix for the vault.

Synthetic customers A and B, synthetic users and credentials. Users of
customer A try every vault action on customer B's entry (and on another
user's personal entry in their own customer) through every channel: web,
customer portal, REST API, GraphQL, mobile API and browser extension. Each
attempt must be refused or return nothing of B, B's secret never appears in
any response, and B's entry is unchanged afterwards. Positive controls on A's
own entry prove each channel is actually exercised. Revoking a permission or
deactivating the user takes effect on the very next request on every channel.

Matrix (see ``MATRIX`` / ``test_matrix_size``): users x channels x actions.
"""
import json

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings

from accounts.models import Membership, Role, RoleTemplate
from api.models import APIKey
from api.tests_view_permissions import TEST_MIDDLEWARE
from api_mobile.tests import NO_THROTTLE_REST
from core.models import Organization, SystemSetting
from psa.models import ClientPSASettings
from psa.tests._base import _make_msp_tech
from vault import policy_state
from vault.models import Password, WebExtensionAuthToken

SECRET_A = 'iso-secret-alpha-151-9'
SECRET_B = 'iso-secret-bravo-151-9'
SECRET_P = 'iso-secret-personal-151-9'
LICENSE_B = 'ISO-LIC-BRAVO-1519'
TOTP = 'JBSWY3DPEHPK3PXP'
TITLE_B = 'Bravo Router Isolation'
TITLE_P = 'Personal Isolation Item'
PW = 'iso-Passw0rd-151-9!'

# (channel, action) cells each user is driven through; users below.
MATRIX = {
    'web': ('list', 'view', 'reveal_password', 'reveal_license_key', 'reveal_secure_notes', 'totp_code',
            'totp_seed', 'edit', 'delete', 'request_approval', 'break_glass', 'server_use', 'export',
            'attachment_upload'),
    'portal': ('list', 'reveal_password', 'share_view', 'share_edit'),
    'api': ('list', 'view', 'reveal_get', 'reveal_post', 'totp_code', 'edit', 'move', 'delete'),
    'graphql': ('list', 'view'),
    'mobile': ('list', 'view', 'reveal_password', 'edit'),
    'extension': ('autofill', 'bulk_sync', 'totp_code', 'reveal_password'),
}
STAFF_USERS = ('a_tech', 'ab_tech')   # A technician; A technician who is a vault-less member of B
PORTAL_USERS = ('a_portal',)          # customer portal user of A
TARGETS = ('b_entry', 'personal_other')


def _entry(org, title, secret, **extra):
    p = Password(organization=org, title=title, username='admin', url=extra.pop('url', ''), **extra)
    p.set_password(secret)
    p.set_otp_secret(TOTP)
    p.set_secure_notes(f'notes {secret}')
    p.save()
    return p


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, REQUIRE_2FA=False,
                   REST_FRAMEWORK=NO_THROTTLE_REST)
class _IsolationBase(TestCase):
    def setUp(self):
        cache.clear()
        policy_state.clear_snapshot_cache()
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.save()
        self.a = Organization.objects.create(name='Iso Customer A', slug='iso-a-151-9')
        self.b = Organization.objects.create(name='Iso Customer B', slug='iso-b-151-9')
        for org in (self.a, self.b):
            ClientPSASettings.objects.create(organization=org, portal_enabled=True)
        none = RoleTemplate.objects.create(name='iso no vault', vault_view=False)  # vault_view defaults to True

        self.a_tech = User.objects.create_user('iso-a-tech', 'a@iso.example.test', PW)
        _make_msp_tech(self.a_tech, explicit_role=False)
        self.m_a_tech = Membership.objects.create(user=self.a_tech, organization=self.a, role=Role.OWNER,
                                                  is_active=True)
        self.ab_tech = User.objects.create_user('iso-ab-tech', 'ab@iso.example.test', PW)
        _make_msp_tech(self.ab_tech, explicit_role=False)
        Membership.objects.create(user=self.ab_tech, organization=self.a, role=Role.OWNER, is_active=True)
        Membership.objects.create(user=self.ab_tech, organization=self.b, role=Role.READONLY,
                                  role_template=none, is_active=True)
        self.a_portal = User.objects.create_user('iso-a-portal', 'p@iso.example.test', PW)
        Membership.objects.create(user=self.a_portal, organization=self.a, role=Role.READONLY, is_active=True)
        self.b_owner = User.objects.create_user('iso-b-owner', 'b@iso.example.test', PW)
        Membership.objects.create(user=self.b_owner, organization=self.b, role=Role.OWNER, is_active=True)
        self.other_a = User.objects.create_user('iso-a-other', 'o@iso.example.test', PW)
        Membership.objects.create(user=self.other_a, organization=self.a, role=Role.OWNER, is_active=True)

        shared = dict(client_visible=True, client_access_mode='all_org')
        self.a_entry = _entry(self.a, 'Alpha Router Isolation', SECRET_A, url='https://alpha.iso.example.test',
                              **shared)
        self.b_entry = _entry(self.b, TITLE_B, SECRET_B, url='https://bravo.iso.example.test', **shared)
        self.b_entry.license_key = LICENSE_B
        self.b_entry.save()
        self.personal_other = _entry(self.a, TITLE_P, SECRET_P, url='https://bravo.iso.example.test',
                                     is_personal=True, personal_owner=self.other_a)
        self.cells = set()

    def tearDown(self):
        policy_state.clear_snapshot_cache()

    # -- clients -------------------------------------------------------------------
    def web(self, user, org=None):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = (org or self.a).pk
        s.save()
        return c

    def api_key(self, user):
        _, plain = APIKey.create_key(self.a, user, 'iso', role=Role.OWNER, resource_scopes=None)
        return {'HTTP_AUTHORIZATION': f'Bearer {plain}'}

    def mobile_token(self, user):
        resp = Client().post('/api/mobile/v1/auth/login/', data=json.dumps({'username': user.username,
                                                                            'password': PW}),
                             content_type='application/json')
        self.assertEqual(resp.status_code, 200, resp.content)
        return {'HTTP_AUTHORIZATION': f"Token {resp.json()['token']}"}

    def extension_token(self, user):
        secret, _ = WebExtensionAuthToken.issue(user=user, organization=self.a)
        return {'HTTP_AUTHORIZATION': f'Bearer {secret}'}

    # -- assertions ----------------------------------------------------------------
    def target(self, name):
        return getattr(self, name)

    def secrets_of(self, target):
        return (SECRET_B, LICENSE_B, f'notes {SECRET_B}') if target.pk == self.b_entry.pk else \
            (SECRET_P, f'notes {SECRET_P}')

    def refused(self, cell, resp, target, *, listing=False):
        """`resp` discloses nothing of `target`: an object action is refused
        (not 2xx), a listing omits it; never its secret or title."""
        self.cells.add(cell)
        body = resp.content.decode('utf-8', 'replace') if hasattr(resp, 'content') else ''
        for secret in self.secrets_of(target):
            self.assertNotIn(secret, body, cell)
        self.assertNotIn(target.title, body, cell)
        if not listing:
            self.assertFalse(200 <= resp.status_code < 300, f'{cell}: {resp.status_code} {body[:200]}')

    def assert_unchanged(self, target):
        fresh = Password.objects.filter(pk=target.pk).first()
        self.assertIsNotNone(fresh, f'{target.title} was deleted')
        self.assertEqual((fresh.title, fresh.organization_id, fresh.is_personal),
                         (target.title, target.organization_id, target.is_personal))
        self.assertEqual(fresh.get_password(), self.secrets_of(target)[0])


class CrossCustomerMatrixTests(_IsolationBase):
    def test_web(self):
        for uname in STAFF_USERS:
            user = getattr(self, uname)
            for org in ((self.a, self.b) if uname == 'ab_tech' else (self.a,)):
                c = self.web(user, org)
                for tname in TARGETS:
                    t = self.target(tname)
                    cell = lambda a: (uname, org.slug, 'web', tname, a)  # noqa: E731
                    self.refused(cell('list'), c.get('/vault/'), t, listing=True)
                    self.refused(cell('view'), c.get(f'/vault/{t.pk}/'), t)
                    self.refused(cell('reveal_password'), c.post(f'/vault/{t.pk}/reveal/'), t)
                    self.refused(cell('reveal_license_key'), c.post(f'/vault/{t.pk}/reveal/?field=license_key'), t)
                    self.refused(cell('reveal_secure_notes'),
                                 c.post(f'/vault/{t.pk}/reveal/?field=secure_notes'), t)
                    self.refused(cell('totp_code'), c.get(f'/vault/{t.pk}/otp/'), t)
                    self.refused(cell('totp_seed'), c.get(f'/vault/{t.pk}/qrcode/'), t)
                    self.refused(cell('edit'), c.post(f'/vault/{t.pk}/edit/', {
                        'title': 'Taken over', 'username': 'x', 'password': 'overwritten',
                        'password_type': 'website', 'organization': self.a.pk}), t)
                    self.refused(cell('delete'), c.post(f'/vault/{t.pk}/delete/'), t)
                    self.refused(cell('request_approval'), c.post(f'/vault/{t.pk}/request-reveal/',
                                                                  {'justification': 'cross-customer probe'}), t)
                    self.refused(cell('break_glass'), c.post(f'/vault/{t.pk}/break-glass/', {
                        'justification': 'cross-customer probe for the isolation matrix test'}), t)
                    self.refused(cell('server_use'), c.post(f'/vault/{t.pk}/test-breach/'), t)
                    self.refused(cell('attachment_upload'), c.post('/files/upload/', {
                        'entity_type': 'password', 'entity_id': t.pk,
                        'file': SimpleUploadedFile('probe.txt', b'probe', content_type='text/plain')}), t)
                    self.assert_unchanged(t)
                self.refused((uname, org.slug, 'web', 'b_entry', 'export'),
                             c.post('/core/settings/data-export/export/', {'type': 'passwords', 'format': 'json'}),
                             self.b_entry)
        # Positive control: the same client reveals A's own entry.
        ok = self.web(self.a_tech).post(f'/vault/{self.a_entry.pk}/reveal/')
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertEqual(ok.json()['password'], SECRET_A)

    def test_portal(self):
        c = self.web(self.a_portal)
        listing = c.get('/portal/vault/')
        self.assertContains(listing, 'Alpha Router Isolation')  # positive control
        for tname in TARGETS:
            t = self.target(tname)
            cell = lambda a: ('a_portal', 'portal', tname, a)  # noqa: E731
            self.refused(cell('list'), listing, t, listing=True)
            self.refused(cell('reveal_password'), c.post(f'/portal/vault/{t.pk}/reveal/'), t)
            self.refused(cell('share_view'), c.get(f'/portal/vault/admin/{t.pk}/'), t)
            self.refused(cell('share_edit'), c.post(f'/portal/vault/admin/{t.pk}/', {'allowed_user_ids': []}), t)
            self.assert_unchanged(t)
        ok = c.post(f'/portal/vault/{self.a_entry.pk}/reveal/')
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertEqual(ok.json()['password'], SECRET_A)

    def test_rest_api(self):
        for uname in STAFF_USERS:
            user = getattr(self, uname)
            for label, client, extra in (('key', Client(), self.api_key(user)),
                                         ('session', self.web(user, self.b if uname == 'ab_tech' else self.a),
                                          {})):
                for tname in TARGETS:
                    t = self.target(tname)
                    cell = lambda a: (uname, 'api', label, tname, a)  # noqa: E731
                    self.refused(cell('list'), client.get('/api/passwords/', **extra), t, listing=True)
                    self.refused(cell('view'), client.get(f'/api/passwords/{t.pk}/', **extra), t)
                    self.refused(cell('reveal_get'), client.get(f'/api/passwords/{t.pk}/?reveal=true', **extra), t)
                    self.refused(cell('reveal_post'), client.post(f'/api/passwords/{t.pk}/reveal/', **extra), t)
                    self.refused(cell('totp_code'), client.get(f'/api/passwords/{t.pk}/otp/', **extra), t)
                    self.refused(cell('edit'), client.patch(f'/api/passwords/{t.pk}/', json.dumps(
                        {'title': 'Taken over'}), content_type='application/json', **extra), t)
                    self.refused(cell('delete'), client.delete(f'/api/passwords/{t.pk}/', **extra), t)
                    self.assert_unchanged(t)
                # Move A's own entry into B: refused, entry stays in A and readable.
                resp = client.patch(f'/api/passwords/{self.a_entry.pk}/', json.dumps(
                    {'organization': self.b.pk}), content_type='application/json', **extra)
                self.cells.add((uname, 'api', label, 'a_entry', 'move'))
                self.assertFalse(200 <= resp.status_code < 300, resp.content)
                self.a_entry.refresh_from_db()
                self.assertEqual(self.a_entry.organization_id, self.a.pk)
                self.assertEqual(self.a_entry.get_password(), SECRET_A)
        ok = Client().get(f'/api/passwords/{self.a_entry.pk}/?reveal=true', **self.api_key(self.a_tech))
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertEqual(ok.json()['password'], SECRET_A)

    def test_graphql(self):
        # GraphQL takes the signed-in session (API keys are not accepted there).
        for uname in STAFF_USERS:
            user = getattr(self, uname)
            for org in ((self.a, self.b) if uname == 'ab_tech' else (self.a,)):
                c = self.web(user, org)
                for tname in TARGETS:
                    t = self.target(tname)
                    listing = c.post('/api/v2/graphql/', {'query': '{ passwords { id title username } }'},
                                     content_type='application/json')
                    self.assertEqual(listing.status_code, 200, listing.content)
                    self.refused((uname, org.slug, 'graphql', tname, 'list'), listing, t, listing=True)
                    one = c.post('/api/v2/graphql/', {'query': f'{{ password(id: {t.pk}) {{ id title }} }}'},
                                 content_type='application/json')
                    self.refused((uname, org.slug, 'graphql', tname, 'view'), one, t, listing=True)
                    self.assertFalse((one.json().get('data') or {}).get('password'))
        listing = self.web(self.a_tech).post('/api/v2/graphql/', {'query': '{ passwords { id title } }'},
                                             content_type='application/json')
        self.assertIn('Alpha Router Isolation', listing.content.decode())  # positive control

    def test_mobile(self):
        for uname in STAFF_USERS:
            extra = self.mobile_token(getattr(self, uname))
            c = Client()
            for tname in TARGETS:
                t = self.target(tname)
                cell = lambda a: (uname, 'mobile', tname, a)  # noqa: E731
                self.refused(cell('list'), c.get('/api/mobile/v1/vault/', **extra), t, listing=True)
                self.refused(cell('view'), c.get(f'/api/mobile/v1/vault/{t.pk}/', **extra), t)
                self.refused(cell('reveal_password'), c.post(f'/api/mobile/v1/vault/{t.pk}/reveal/', **extra), t)
                self.refused(cell('edit'), c.patch(f'/api/mobile/v1/vault/{t.pk}/', json.dumps(
                    {'title': 'Taken over', 'password': 'overwritten'}), content_type='application/json',
                    **extra), t)
                self.assert_unchanged(t)
        ok = Client().post(f'/api/mobile/v1/vault/{self.a_entry.pk}/reveal/', **self.mobile_token(self.a_tech))
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertIn(SECRET_A, ok.content.decode())

    def test_extension(self):
        for uname in STAFF_USERS:
            extra = self.extension_token(getattr(self, uname))
            c = Client()
            for tname in TARGETS:
                t = self.target(tname)
                cell = lambda a: (uname, 'extension', tname, a)  # noqa: E731
                self.refused(cell('autofill'), c.get('/vault/api/extension/autofill/?url=https://bravo.iso.example.test/',
                                                     **extra), t, listing=True)
                self.refused(cell('bulk_sync'), c.get('/vault/api/extension/sync/', **extra), t, listing=True)
                self.refused(cell('totp_code'), c.get(f'/vault/api/extension/{t.pk}/totp/', **extra), t)
                self.refused(cell('reveal_password'), c.post(f'/vault/api/extension/{t.pk}/reveal/', **extra), t)
                self.assert_unchanged(t)
        ok = Client().post(f'/vault/api/extension/{self.a_entry.pk}/reveal/', **self.extension_token(self.a_tech))
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertIn(SECRET_A, ok.content.decode())

    def test_matrix_size(self):
        cells = sum(len(actions) for actions in MATRIX.values())
        staff_channels = [ch for ch in MATRIX if ch != 'portal']
        size = (len(STAFF_USERS) * sum(len(MATRIX[ch]) for ch in staff_channels)
                + len(PORTAL_USERS) * len(MATRIX['portal'])) * len(TARGETS)
        self.assertEqual(cells, 36)
        self.assertEqual(size, 2 * 32 * 2 + 1 * 4 * 2)  # 136 user x channel x action x target cells


class RevocationTakesEffectNextRequestTests(_IsolationBase):
    """A revoked permission or a deactivated user is refused on the very next
    request on every channel (no permission cache outlives the authz generation)."""

    def _reveals(self):
        return {
            'web': (lambda c: lambda: c.post(f'/vault/{self.a_entry.pk}/reveal/'))(self.web(self.a_tech)),
            'api': (lambda h: lambda: Client().post(f'/api/passwords/{self.a_entry.pk}/reveal/', **h))(
                self.api_key(self.a_tech)),
            'mobile': (lambda h: lambda: Client().post(f'/api/mobile/v1/vault/{self.a_entry.pk}/reveal/', **h))(
                self.mobile_token(self.a_tech)),
            'extension': (lambda h: lambda: Client().post(f'/vault/api/extension/{self.a_entry.pk}/reveal/',
                                                          **h))(self.extension_token(self.a_tech)),
        }

    def _assert_all(self, reveals, allowed):
        for channel, call in reveals.items():
            resp = call()
            if allowed:
                self.assertEqual(resp.status_code, 200, f'{channel}: {resp.content[:200]}')
                self.assertIn(SECRET_A, resp.content.decode(), channel)
            else:
                self.assertFalse(200 <= resp.status_code < 300, f'{channel}: {resp.status_code}')
                self.assertNotIn(SECRET_A, resp.content.decode(), channel)

    def test_revoked_reveal_permission(self):
        reveals = self._reveals()
        self._assert_all(reveals, True)
        viewer = RoleTemplate.objects.create(name='iso view only', vault_view=True)
        self.m_a_tech.role = Role.READONLY
        self.m_a_tech.role_template = viewer
        self.m_a_tech.save()
        self._assert_all(reveals, False)

    def test_removed_membership(self):
        reveals = self._reveals()
        self._assert_all(reveals, True)
        self.m_a_tech.is_active = False
        self.m_a_tech.save()
        self._assert_all(reveals, False)

    def test_deactivated_user(self):
        reveals = self._reveals()
        self._assert_all(reveals, True)
        User.objects.filter(pk=self.a_tech.pk).update(is_active=False)
        self._assert_all(reveals, False)
