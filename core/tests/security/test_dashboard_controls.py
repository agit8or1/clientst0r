"""Existing security controls on the Phase 152 dashboard endpoints (audit
2026-12-16, roadmap 117.140-117.149).

The dashboard redesign added POST endpoints (layout, widget options, role
defaults, status strip preferences, map view, portal links) and JSON / HTML
fragments that a page polls (widget bodies, figures, status strip, map data).
Each must keep the controls every other page has:

* CSRF: refused without a token and from a foreign Origin, accepted with a
  token (so the refusal is the CSRF check, not a permission answer), with the
  real CsrfViewMiddleware (Client(enforce_csrf_checks=True));
* session expiry: an idle or over-age session gets the login redirect and no
  data, and a POST saves nothing (real SessionIdleTimeoutMiddleware);
* MFA: a session that never passed its second factor, or a user who must
  enrol first, gets no data (real Enforce2FAMiddleware);
* audit: clearing a role default is audited like saving one.

Synthetic users and customers only; no secret is printed.
"""
import json
import time

from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.middleware.csrf import _get_new_csrf_string
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role
from audit.models import AuditLog
from core import security_policy
from core.models import Organization, SystemSetting
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_global, _setup_seed

# Real middleware except django-axes (force_login has no credentials to count).
REAL_MIDDLEWARE = [m for m in django_settings.MIDDLEWARE if 'AxesMiddleware' not in m]
ENV_UNSET = dict(SESSION_IDLE_TIMEOUT=None, SESSION_ABSOLUTE_TIMEOUT=None, REQUIRE_2FA=None)
MARKER = 'Ctl Bravo Hidden'


def _session(client, *, org=None, global_view=False, **values):
    s = client.session
    s['2fa_prompted'] = True
    s.pop('dash_landing_at', None)
    if org is not None:
        s['current_organization_id'] = org.pk
    if global_view:
        s['global_view_mode'] = True
    for k, v in values.items():
        s[k] = v
    s.save()


class _Fixture(TestCase):
    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.org_a = Organization.objects.create(name='Ctl Alpha', slug='ctl-alpha')
        cls.org_b = Organization.objects.create(name=MARKER, slug='ctl-bravo')
        cls.root = User.objects.create_superuser('ctl_root', 'root@ctl.test', 'pw-Synthetic-1')
        cls.cust = User.objects.create_user('ctl_cust', 'c@ctl.test', 'pw-Synthetic-1')
        Membership.objects.create(user=cls.cust, organization=cls.org_a, role=Role.READONLY)

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        security_policy.invalidate()


# ---------------------------------------------------------------------------
# CSRF on every dashboard POST endpoint
# ---------------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DashboardCsrfTests(_Fixture):

    def client_with_token(self, user, **session):
        c = Client(enforce_csrf_checks=True)
        c.force_login(user)
        _session(c, **session)
        token = _get_new_csrf_string()
        c.cookies['csrftoken'] = token
        return c, token

    def _check(self, *, url, body, changed, session, form=False, ok=(200, 204, 302)):
        """No token: 403 and nothing changed. Foreign Origin with a token: 403.
        Token: accepted and the change made."""
        kw = {} if form else {'content_type': 'application/json'}
        data = body if form else json.dumps(body)
        c, token = self.client_with_token(self.root, **session)
        r = c.post(url, data, **kw)
        self.assertEqual(r.status_code, 403, url)
        self.assertFalse(changed(), f'{url} changed state without a CSRF token')
        r = c.post(url, data, HTTP_X_CSRFTOKEN=token, HTTP_ORIGIN='https://evil.example', **kw)
        self.assertEqual(r.status_code, 403, f'{url} accepted a cross-site Origin')
        self.assertFalse(changed())
        r = c.post(url, data, HTTP_X_CSRFTOKEN=token, **kw)
        self.assertIn(r.status_code, ok, (url, r.status_code, r.content[:300]))
        self.assertTrue(changed(), f'{url} did not save with a valid token')

    def test_layout_save(self):
        self._check(url=reverse('core:dashboard_layout_save'), body={'density': 'comfortable'},
                    session={'org': self.org_a},
                    changed=lambda: User.objects.get(pk=self.root.pk).profile.ui_density == 'comfortable')

    def test_widget_settings(self):
        def changed():
            from core import dashboard_layout as dl
            doc = dl.view_doc(User.objects.get(pk=self.root.pk).profile.dashboard_layout_v2, 'org') or {}
            return (doc.get('widget_settings') or {}).get('attention') == {'scope': 'team'}
        self._check(url=reverse('core:dashboard_widget_settings', args=['attention']),
                    body={'settings': {'scope': 'team'}}, session={'org': self.org_a}, changed=changed)

    def test_role_default_save(self):
        from core.models import DashboardRoleDefault
        self._check(url=reverse('core:dashboard_role_default_save'),
                    body={'preset': 'tech_l2', 'layout': {'order': ['attention']}}, session={'org': self.org_a},
                    changed=lambda: DashboardRoleDefault.objects.filter(preset='tech_l2').exists())

    def test_status_strip_preferences(self):
        from integrations.models import IntegrationStripPreference
        self._check(url=reverse('integrations:status_strip_prefs'), body={'problems_only': True},
                    session={'global_view': True},
                    changed=lambda: IntegrationStripPreference.objects.filter(user=self.root).exists())

    def test_map_view_save(self):
        from locations.models import DashboardMapView
        self._check(url=reverse('locations:dashboard_map_view'), body={'lat': 1, 'lng': 1, 'zoom': 3},
                    session={'global_view': True},
                    changed=lambda: DashboardMapView.objects.filter(user=self.root).exists())

    def test_portal_link_edit(self):
        from integrations.models import M365Connection
        conn = M365Connection.objects.create(organization=self.org_a, name='Ctl tenant', tenant_id='ctl-t1')
        self._check(url=reverse('integrations:portal_link_edit', args=['m365', conn.pk]),
                    body={'management_portal_url': 'https://portal.example.com/ctl'}, form=True,
                    session={'global_view': True},
                    changed=lambda: M365Connection.objects.get(pk=conn.pk).management_portal_url
                    == 'https://portal.example.com/ctl')


# ---------------------------------------------------------------------------
# Audit logging of role default changes
# ---------------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class RoleDefaultAuditTests(_Fixture):

    def _post(self, payload):
        return self.client.post(reverse('core:dashboard_role_default_save'), json.dumps(payload),
                                content_type='application/json')

    def test_save_and_clear_are_both_audited(self):
        self.client.force_login(self.root)
        _session(self.client, org=self.org_a)
        rows = AuditLog.objects.filter(object_type='core.DashboardRoleDefault', object_repr='tech_l2')
        self.assertEqual(self._post({'preset': 'tech_l2', 'layout': {'order': ['attention']}}).status_code, 200)
        self.assertEqual(rows.filter(action='update').count(), 1)
        self.assertEqual(self._post({'preset': 'tech_l2', 'action': 'clear'}).status_code, 200)
        self.assertEqual(rows.filter(action='delete', user=self.root).count(), 1)
        # Clearing a default that does not exist changes nothing and writes no row.
        self.assertEqual(self._post({'preset': 'tech_l2', 'action': 'clear'}).status_code, 200)
        self.assertEqual(rows.filter(action='delete').count(), 1)


# ---------------------------------------------------------------------------
# Session expiry and MFA on the polled endpoints (real middleware)
# ---------------------------------------------------------------------------

class _PolledEndpoints:
    """GET endpoints a dashboard page polls, and the layout POST."""

    def gets(self):
        return [
            ('widget', reverse('core:dashboard_widget', args=['attention'])),
            ('figures', reverse('core:dashboard_kpis')),
            ('status strip', reverse('integrations:status_strip')),
            ('map data', reverse('locations:dashboard_map_data')),
        ]

    def assert_no_data(self, response, label):
        self.assertIn(response.status_code, (302, 401, 403), (label, response.status_code))
        body = response.content.decode(errors='replace')
        self.assertNotIn(MARKER, body, label)
        self.assertNotIn('"ok": true', body.lower(), label)

    def post_layout(self, client):
        return client.post(reverse('core:dashboard_layout_save'), json.dumps({'density': 'comfortable'}),
                           content_type='application/json')

    def density(self):
        return User.objects.get(pk=self.root.pk).profile.ui_density


def _save_policy(**fields):
    row = SystemSetting.get_settings()
    for k, v in fields.items():
        setattr(row, k, v)
    row.save()
    security_policy.invalidate()


@override_settings(MIDDLEWARE=REAL_MIDDLEWARE, SECURE_SSL_REDIRECT=False, **ENV_UNSET)
class DashboardSessionExpiryTests(_PolledEndpoints, _Fixture):

    def setUp(self):
        super().setUp()
        _save_policy(require_2fa=False, session_idle_timeout_minutes=10, session_timeout_minutes=60)

    def client_with(self, last_activity_ago, started_ago):
        c = Client()
        c.force_login(self.root)
        now = time.time()
        _session(c, org=self.org_a, _last_activity=now - last_activity_ago, _auth_started=now - started_ago)
        return c

    def test_live_session_gets_the_data(self):
        # Control: the same requests in a live session are answered, so the
        # refusals below come from the expiry check.
        c = self.client_with(30, 300)
        for label, url in self.gets():
            with self.subTest(label):
                self.assertEqual(c.get(url).status_code, 200, label)

    def test_idle_session_gets_nothing(self):
        for label, url in self.gets():
            with self.subTest(label):
                c = self.client_with(11 * 60, 11 * 60)
                r = c.get(url)
                self.assert_no_data(r, label)
                self.assertNotIn('_auth_user_id', c.session)

    def test_over_age_session_gets_nothing(self):
        for label, url in self.gets():
            with self.subTest(label):
                self.assert_no_data(self.client_with(30, 61 * 60).get(url), label)

    def test_expired_session_saves_no_layout(self):
        before = self.density()
        r = self.post_layout(self.client_with(11 * 60, 11 * 60))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.density(), before)


@override_settings(MIDDLEWARE=REAL_MIDDLEWARE, SECURE_SSL_REDIRECT=False, **ENV_UNSET)
class DashboardMfaTests(_PolledEndpoints, _Fixture):

    def setUp(self):
        super().setUp()
        _save_policy(require_2fa=True, session_idle_timeout_minutes=60, session_timeout_minutes=480)

    def test_unverified_session_of_a_user_with_a_device_gets_nothing(self):
        from django_otp.plugins.otp_totp.models import TOTPDevice
        TOTPDevice.objects.create(user=self.root, name='synthetic', confirmed=True)
        for label, url in self.gets():
            with self.subTest(label):
                c = Client()
                c.force_login(self.root)          # no OTP step in this session
                _session(c, org=self.org_a)
                self.assert_no_data(c.get(url), label)
                self.assertNotIn('_auth_user_id', c.session)
        c = Client()
        c.force_login(self.root)
        _session(c, org=self.org_a)
        before = self.density()
        self.assertEqual(self.post_layout(c).status_code, 302)
        self.assertEqual(self.density(), before)

    def test_verified_session_gets_the_data(self):
        from django_otp import DEVICE_ID_SESSION_KEY
        from django_otp.plugins.otp_totp.models import TOTPDevice
        device = TOTPDevice.objects.create(user=self.root, name='synthetic', confirmed=True)
        c = Client()
        c.force_login(self.root)
        _session(c, org=self.org_a, **{DEVICE_ID_SESSION_KEY: device.persistent_id})
        for label, url in self.gets():
            with self.subTest(label):
                self.assertEqual(c.get(url).status_code, 200, label)

    def test_required_enrolment_blocks_the_endpoints(self):
        setup_url = reverse('two_factor:setup')
        c = Client()
        c.force_login(self.root)                  # no device, 2FA required
        _session(c, org=self.org_a)
        for label, url in self.gets():
            with self.subTest(label):
                r = c.get(url)
                self.assert_no_data(r, label)
                self.assertEqual(r['Location'], setup_url)
        before = self.density()
        r = self.post_layout(c)
        self.assertEqual((r.status_code, r['Location']), (302, setup_url))
        self.assertEqual(self.density(), before)
