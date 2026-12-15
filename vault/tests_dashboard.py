"""Vault Security dashboard (roadmap 151.20, WP-14).

Who may open it (install-wide viewers, customer-scoped MSP viewers, nobody
else), what it counts (encryption format mix, classifications, approvals,
incidents, lockdowns, hardware keys, multi-factor, audit chain, rotation
jobs), that no secret, ciphertext, key or fingerprint reaches the HTML, that
a failing section shows as unknown instead of breaking the page or passing,
and that the number of queries does not grow with the data.
"""
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role, RoleTemplate
from core.models import Organization
from psa.tests._base import _make_msp_tech
from vault import keystore as ks
from vault import policy_state
from vault.models import Password, VaultRevealRequest
from vault.models_keystore import VaultRecoveryVerification
from vault.models_security import VaultLockdown, VaultSecurityIncident
from vault.tests_envelope import _RootKeyMixin
from vault.tests_extension_gate import TEST_MIDDLEWARE

SECRET = 'dash-secret-151-20-value'
NOTE_SECRET = 'dash-note-151-20-secret'

# Ceiling for an install-wide viewer (measured 2026-12-15 with a little headroom);
# the scaling test below is the stronger guard.
QUERY_CEILING = 60


def _login(client, user, org=None):
    client.force_login(user)
    s = client.session
    s['2fa_prompted'] = True
    if org is not None:
        s['current_organization_id'] = org.id
    s.save()


def _pw(org, title, **kw):
    p = Password(organization=org, title=title, username='admin', **kw)
    p.set_password(SECRET)
    p.set_secure_notes(NOTE_SECRET)
    p.save()
    return p


_seq = iter(range(1, 10 ** 6))


def _incident(org=None, severity='high', status='open'):
    n = next(_seq)
    return VaultSecurityIncident.objects.create(rule_key='disclosure_volume', dedupe_key=f'dash-{n}',
                                                organization=org, severity=severity, status=status)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False)
class _Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.a = Organization.objects.create(name='Dash A', slug='dash-151-20-a')
        cls.b = Organization.objects.create(name='Dash B', slug='dash-151-20-b')
        cls.admin = User.objects.create_superuser('dash-admin', 'dash-admin@example.test', 'dash-admin-pw-151!')

    def setUp(self):
        cache.clear()
        policy_state.clear_snapshot_cache()
        self.c = Client()
        self.url = reverse('vault:security_dashboard')

    def scoped_viewer(self, org, name='dash-scoped'):
        viewer = User.objects.create_user(name, password='dash-pw-151!')
        _make_msp_tech(viewer, explicit_role=False)
        tmpl = RoleTemplate.objects.create(name=f'{name} tmpl', vault_view=True, vault_security_view=True)
        Membership.objects.create(user=viewer, organization=org, role=Role.READONLY, role_template=tmpl)
        return viewer


class PermissionTests(_Base):

    def test_superuser_sees_every_section(self):
        _login(self.c, self.admin, self.a)
        resp = self.c.get(self.url)
        self.assertEqual(resp.status_code, 200)
        for section in ('keystore', 'encryption', 'classifications', 'approvals', 'detection', 'lockdowns',
                        'hardware_keys', 'audit_chain'):
            self.assertContains(resp, f'data-section="{section}"')
        self.assertContains(resp, reverse('vault:security_setup'))

    def test_member_without_permission_is_refused(self):
        member = User.objects.create_user('dash-member', password='dash-pw-151!')
        full = RoleTemplate.objects.create(name='dash full', vault_view=True, vault_view_password=True)
        Membership.objects.create(user=member, organization=self.a, role=Role.ADMIN, role_template=full)
        _login(self.c, member, self.a)
        self.assertEqual(self.c.get(self.url).status_code, 403)

    def test_technician_without_permission_is_refused(self):
        tech = User.objects.create_user('dash-tech', password='dash-pw-151!')
        _make_msp_tech(tech, explicit_role=False)
        full = RoleTemplate.objects.create(name='dash tech', vault_view=True, vault_view_password=True)
        Membership.objects.create(user=tech, organization=self.a, role=Role.ADMIN, role_template=full)
        _login(self.c, tech, self.a)
        self.assertEqual(self.c.get(self.url).status_code, 403)

    def test_customer_user_with_the_flag_is_refused(self):
        # vault_security_view is staff-only: a customer user's role never opens it.
        cust = User.objects.create_user('dash-cust', password='dash-pw-151!')
        tmpl = RoleTemplate.objects.create(name='dash cust', vault_view=True, vault_security_view=True)
        Membership.objects.create(user=cust, organization=self.a, role=Role.ADMIN, role_template=tmpl)
        _login(self.c, cust, self.a)
        self.assertEqual(self.c.get(self.url).status_code, 403)

    def test_post_is_not_allowed(self):
        _login(self.c, self.admin, self.a)
        self.assertEqual(self.c.post(self.url, {}).status_code, 405)

    def test_customer_scoped_viewer_sees_only_their_customer(self):
        for i in range(3):
            _pw(self.a, f'A {i}', classification='privileged')
        for i in range(5):
            _pw(self.b, f'B {i}', classification='sensitive')
        _incident(self.a)
        _incident(self.b)
        _incident(None)
        viewer = self.scoped_viewer(self.a)
        _login(self.c, viewer, self.a)
        resp = self.c.get(self.url)
        self.assertEqual(resp.status_code, 200)
        s = resp.context['s']
        self.assertFalse(s['install'])
        self.assertEqual(s['encryption']['entries_total'], 3)
        self.assertEqual((s['classifications']['privileged'], s['classifications']['sensitive']), (3, 0))
        self.assertEqual(s['detection']['open'], 1)
        for key in ('keystore', 'hardware_keys', 'mfa', 'audit_chain', 'rotation'):
            self.assertNotIn(key, s)
        self.assertNotContains(resp, 'data-section="keystore"')
        self.assertNotContains(resp, reverse('vault:security_setup'))

    def test_nav_tab_follows_the_permission(self):
        from core import navigation
        tab = next(t for sec in navigation.SECTIONS if sec.key == 'vault_passwords'
                   for t in sec.tabs if t.url_name == 'vault:security_dashboard')
        from core.navigation import _check_vault_security_dashboard
        self.assertTrue(_check_vault_security_dashboard(self.admin, {}))
        self.assertTrue(_check_vault_security_dashboard(self.scoped_viewer(self.a), {}))
        plain = User.objects.create_user('dash-plain', password='dash-pw-151!')
        self.assertFalse(_check_vault_security_dashboard(plain, {}))
        self.assertIn('vault:security_setup', tab.also)


class CountTests(_Base):

    def test_counts(self):
        _pw(self.a, 'std')
        _pw(self.a, 'priv', classification='privileged', usage='service')
        p = _pw(self.b, 'crit', classification='critical', requires_reveal_approval=True)
        VaultRevealRequest.objects.create(password=p, requester=self.admin, justification='need it')
        VaultLockdown.objects.create(scope=VaultLockdown.SCOPE_CUSTOMER, organization=self.b, reason='x')
        _incident(self.a, severity='critical')
        _incident(self.a, severity='low', status='acknowledged')
        _incident(self.a, status='resolved')
        _login(self.c, self.admin, self.a)
        s = self.c.get(self.url).context['s']
        self.assertTrue(s['install'])
        self.assertEqual((s['encryption']['entries_total'], s['encryption']['entries_legacy'],
                          s['encryption']['entries_v3']), (3, 3, 0))
        c = s['classifications']
        self.assertEqual((c['standard'], c['privileged'], c['critical'], c['service'], c['approval_flag']),
                         (1, 1, 1, 1, 1))
        self.assertEqual(s['approvals']['pending_requests'], 1)
        self.assertEqual((s['detection']['open'], s['detection']['open_high']), (2, 1))
        self.assertEqual(s['detection']['rules_monitor'] + s['detection']['rules_enforcing']
                         + s['detection']['rules_disabled'], s['detection']['rules_total'])
        self.assertEqual(s['lockdowns']['active'], 1)
        self.assertEqual(s['keystore']['mode'], 'legacy')
        self.assertEqual(s['hardware_keys']['mode'], 'disabled')
        self.assertGreaterEqual(s['mfa']['without_mfa'], 1)   # the superuser has no second factor here
        self.assertEqual(s['audit_chain']['state'] in ('not_started', 'never_verified', 'ok', 'stale'), True)

    def test_failing_section_shows_unknown_not_fine(self):
        _login(self.c, self.admin, self.a)
        with patch('vault.security_summary._audit_chain', side_effect=RuntimeError('boom')), \
                self.assertLogs('vault.security_summary', level='ERROR'):
            resp = self.c.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.context['s']['audit_chain'].get('unknown'))
        self.assertContains(resp, 'unknown</span> audit chain')
        self.assertNotContains(resp, 'ui-badge--done">verified</span>')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False)
class RootKeyModeTests(_RootKeyMixin, TestCase):
    """A real root key file and envelope v3 entries: the page shows the mode,
    the key id label and the format counts, never a key, a fingerprint, a
    ciphertext or a value."""

    def test_ready_mode_without_key_material(self):
        f = ks.load(use_cache=False)
        VaultRecoveryVerification.objects.create(kind='root_kit', ok=True, kids=f.kids(),
                                                 fingerprints=f.fingerprints(), by_label='test')
        entries = [self.new_entry(title=f'E{i}') for i in range(2)]
        admin = User.objects.create_superuser('dash-rk-admin', 'rk@example.test', 'dash-rk-pw-151!')
        c = Client()
        _login(c, admin, self.org)
        resp = c.get(reverse('vault:security_dashboard'))
        self.assertEqual(resp.status_code, 200)
        s = resp.context['s']
        self.assertEqual((s['keystore']['mode'], s['keystore']['kit_state']), ('ready', 'current'))
        self.assertIs(s['keystore']['envelope_writes'], True)
        self.assertEqual(s['encryption']['entries_v3'], 2)
        body = resp.content.decode()
        from vault.tests_envelope import LICENSE, NOTES, PW, TOTP
        for value in (PW, NOTES, TOTP, LICENSE):
            self.assertNotIn(value, body)
        for fp in f.fingerprints().values():
            self.assertNotIn(fp, body)
        raw = Password.objects.filter(pk=entries[0].pk).values_list('encrypted_password', flat=True).first()
        self.assertNotIn(raw, body)
        self.assertNotIn(str(entries[0].record_uuid), body)


class NoSecretsTests(_Base):

    def test_no_value_or_ciphertext_in_the_page(self):
        p = _pw(self.a, 'Core switch', classification='privileged')
        _login(self.c, self.admin, self.a)
        body = self.c.get(self.url).content.decode()
        raw = Password.objects.filter(pk=p.pk).values('encrypted_password', 'encrypted_notes').first()
        for value in (SECRET, NOTE_SECRET, raw['encrypted_password'], raw['encrypted_notes'], 'Core switch'):
            self.assertNotIn(value, body)


class QueryBudgetTests(_Base):

    def _count(self, user, org):
        _login(self.c, user, org)
        self.c.get(self.url)  # warm per-process caches (navigation, settings)
        with CaptureQueriesContext(connection) as ctx:
            resp = self.c.get(self.url)
        self.assertEqual(resp.status_code, 200)
        return len(ctx.captured_queries)

    def test_queries_do_not_grow_with_rows(self):
        base_admin = self._count(self.admin, self.a)
        viewer = self.scoped_viewer(self.a, 'dash-budget-viewer')
        base_viewer = self._count(viewer, self.a)
        for i in range(12):
            p = _pw(self.a if i % 2 else self.b, f'Row {i}', classification=('standard', 'sensitive')[i % 2])
            VaultRevealRequest.objects.create(password=p, requester=self.admin, justification='j')
            _incident(self.a if i % 2 else None)
        VaultLockdown.objects.create(scope=VaultLockdown.SCOPE_CUSTOMER, organization=self.a, reason='x',
                                     activated_at=timezone.now() - timedelta(minutes=5))
        self.assertEqual(self._count(self.admin, self.a), base_admin)
        self.assertEqual(self._count(viewer, self.a), base_viewer)
        self.assertLessEqual(base_admin, QUERY_CEILING)
        self.assertLessEqual(base_viewer, QUERY_CEILING)
