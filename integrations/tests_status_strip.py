"""152.13 dashboard integration status strip and 152.14 management portal links.

The strip reads stored health only (no provider call on render or refresh),
maps states to colours as specified, hides turned-off and unconfigured
connections, sanitises errors, offers Retry / Settings only with permission,
respects customer scope, keeps per-user preferences server side; portal links
are validated (https, no credentials, LAN http only when allowed) and open in
a new tab with rel="noopener noreferrer".
"""
import base64
import json
import re
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import connection
from django.template.loader import render_to_string
from django.test import Client, RequestFactory, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.tests_access_groups import bare_role, customer, login, staff
from audit.models import AuditLog
from core.models import Organization
from integrations import health, health_overview, portal_links, retry_queue, status_strip
from integrations.models import (AccountingConnection, IntegrationStripPreference, M365Connection,
                                 PSAConnection, RMMConnection, UnifiConnection)
from psa.tests._base import TEST_MIDDLEWARE

SECRET = 'SECRET-KEY-98765'


def synthetic_jwt():
    """A TEST-ONLY dummy in the shape of a JWT (three base64url parts, header starting
    `eyJ`), built at run time from placeholder text: unsigned (alg "none"), no key exists
    for it and nothing accepts it. Only the redaction of token-shaped text is tested."""
    def part(raw):
        return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')
    return '.'.join((part(b'{"alg":"none","typ":"JWT"}'), part(b'{"sub":"test-only-dummy"}'),
                     part(b'test-only-not-a-signature')))


def make_rmm(org, name, **kw):
    conn = RMMConnection.objects.create(organization=org, provider_type='tactical_rmm', name=name,
                                        base_url='https://rmm.example.test', **kw)
    conn.set_credentials({'api_key': SECRET})
    conn.save()
    return conn


def global_client(user):
    c = Client()
    login(c, user)
    s = c.session
    s['global_view_mode'] = True
    s.save()
    return c


def req(user, org=None):
    r = RequestFactory().get('/')
    r.user, r.current_organization = user, org
    return r


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.a = Organization.objects.create(name='Strip Alpha', slug='strip-alpha')
        cls.b = Organization.objects.create(name='Strip Bravo', slug='strip-bravo')
        viewer = bare_role('Strip viewer', integrations_view=True)
        syncer = bare_role('Strip syncer', integrations_view=True, integrations_sync=True)
        admin = bare_role('Strip admin', integrations_view=True, integrations_sync=True,
                          integrations_configure=True)
        cls.viewer = staff('strip-viewer', viewer)
        cls.syncer = staff('strip-syncer', syncer)
        cls.admin = staff('strip-admin', admin)
        cls.only_a = staff('strip-only-a', syncer, 'selected', [cls.a])
        cls.portal_user = customer('strip-portal', cls.a)
        from django.contrib.auth.models import User
        cls.superuser = User.objects.create_superuser('strip-super', 's@x.test', 'pw-Strong-123')

    def setUp(self):
        cache.clear()

    def items(self, user, org=None):
        return {i['name']: i for i in status_strip.build_strip(req(user, org))['strip']['items']}


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, INTEGRATION_RETRY_INLINE=True)
class StripStateTests(Base):

    def test_colours_follow_stored_health(self):
        ok = make_rmm(self.a, 'RMM OK')
        stale = make_rmm(self.a, 'RMM STALE')
        failing = make_rmm(self.a, 'RMM FAILING')
        partial = make_rmm(self.a, 'RMM PARTIAL')
        make_rmm(self.a, 'RMM NEVER')
        off = make_rmm(self.a, 'RMM OFF', is_active=False)
        health.record_sync(ok, 'rmm', status='success', created=2, updated=5)
        health.record_sync(stale, 'rmm', status='success', when=timezone.now() - timedelta(days=5))
        health.record_sync(failing, 'rmm', status='error', error='Connection refused')
        health.record_sync(partial, 'rmm', status='partial', error='2 devices failed', failed=2)
        health.record_sync(off, 'rmm', status='error', error='x')
        with mock.patch('integrations.sync.RMMSync.sync_all', side_effect=AssertionError('provider called')), \
                mock.patch('integrations.sync.PSASync.sync_all', side_effect=AssertionError('provider called')):
            items = self.items(self.superuser)
        self.assertEqual(items['RMM OK']['tone'], 'healthy')
        self.assertEqual(items['RMM STALE']['tone'], 'warning')
        self.assertEqual(items['RMM PARTIAL']['tone'], 'warning')
        self.assertEqual(items['RMM FAILING']['tone'], 'critical')
        self.assertEqual(items['RMM NEVER']['tone'], 'unknown')
        self.assertNotIn('RMM OFF', items)
        # A past success is worded as such, never as a live connection.
        self.assertTrue(items['RMM OK']['status'].startswith('Last sync succeeded'))
        self.assertNotIn('onnected', ' '.join(i['status'] for i in items.values()))
        self.assertEqual(items['RMM OK']['stats'], {'created': 2, 'updated': 5, 'skipped': 0, 'failed': 0})

    def test_running_retry_is_blue(self):
        conn = make_rmm(self.a, 'RMM RUNNING')
        health.record_sync(conn, 'rmm', status='success')
        job = retry_queue.enqueue('rmm', conn.pk, conn.name, self.superuser, None)
        self.assertTrue(retry_queue.claim(job.pk, 'web-1:1:x'))
        item = self.items(self.superuser)['RMM RUNNING']
        self.assertEqual((item['state'], item['tone']), ('syncing', 'syncing'))
        self.assertEqual(item['status'], 'Retry running now')

    def test_waiting_retry_says_queued(self):
        conn = make_rmm(self.a, 'RMM QUEUED')
        retry_queue.enqueue('rmm', conn.pk, conn.name, self.superuser, None)
        item = self.items(self.superuser)['RMM QUEUED']
        self.assertEqual((item['state'], item['status']), ('syncing', 'Retry queued'))

    def test_problems_first_and_overflow(self):
        for n in range(7):
            make_rmm(self.a, f'RMM N{n}')
        bad = make_rmm(self.a, 'RMM Z BAD')
        health.record_sync(bad, 'rmm', status='error', error='boom')
        strip = status_strip.build_strip(req(self.superuser))['strip']
        self.assertEqual(strip['shown'][0]['name'], 'RMM Z BAD')
        self.assertEqual(len(strip['shown']), status_strip.MAX_VISIBLE)
        self.assertEqual(len(strip['overflow']), 8 - status_strip.MAX_VISIBLE)
        html = render_to_string('core/dashboard/_integration_strip.html', {'strip': strip})
        self.assertIn('+2', html)

    def test_nothing_configured_draws_nothing(self):
        strip = status_strip.build_strip(req(self.superuser))
        self.assertEqual(strip['strip']['items'], [])
        self.assertEqual(render_to_string('core/dashboard/_integration_strip.html', strip).strip(), '')
        make_rmm(self.a, 'ONLY OFF', is_active=False)
        cache.clear()
        strip = status_strip.build_strip(req(self.superuser))
        self.assertEqual(render_to_string('core/dashboard/_integration_strip.html', strip).strip(), '')

    def test_errors_are_sanitised(self):
        conn = make_rmm(self.a, 'RMM LEAKY')
        jwt = synthetic_jwt()
        health.record_sync(conn, 'rmm', status='error', error=(
            f'401 at https://admin:hunter22@rmm.example.test/api?api_key={SECRET}&x=1 '
            f'Authorization: Bearer {jwt} raw {SECRET} opaque ABCDEFGHIJKLMNOPQRSTUVWXYZabcdef0123456789'))
        item = self.items(self.superuser)['RMM LEAKY']
        self.client.force_login(self.superuser)
        payload = self.client.get(reverse('integrations:status_strip')).json()
        for text in (item['error'], payload['html']):
            for leaked in (SECRET, 'hunter22', jwt, 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdef0123456789'):
                self.assertNotIn(leaked, text)
        self.assertIn('401', item['error'])
        self.assertLessEqual(len(item['error']), 200)
        self.assertEqual(status_strip.sanitize_error(None, 'token=abc123 ok'), 'token=*** ok')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, INTEGRATION_RETRY_INLINE=True)
class StripSummaryWordingTests(Base):
    """152.63: "no problems" only when every shown connection has a current
    successful sync; never-synced (grey) connections are named as such."""

    def summary(self, user):
        strip = status_strip.build_strip(req(user))
        html = render_to_string('core/dashboard/_integration_strip.html', strip)
        return strip['strip']['counts'], html.split('int-strip-summary', 1)[1].split('</button>', 1)[0]

    def test_all_grey_says_not_synced_yet(self):
        make_rmm(self.a, 'GREY ONE')
        make_rmm(self.a, 'GREY TWO')
        counts, text = self.summary(self.superuser)
        self.assertEqual((counts['never'], counts['active'], counts['all_clear']), (2, 2, False))
        self.assertIn('2 integrations · not synced yet', text)
        self.assertNotIn('no problems', text)

    def test_mixed_counts_never_synced_and_retrying(self):
        ok = make_rmm(self.a, 'MIX OK')
        make_rmm(self.a, 'MIX GREY')
        running = make_rmm(self.a, 'MIX RUNNING')
        health.record_sync(ok, 'rmm', status='success')
        health.record_sync(running, 'rmm', status='success')
        job = retry_queue.enqueue('rmm', running.pk, running.name, self.superuser, None)
        self.assertTrue(retry_queue.claim(job.pk, 'web-1:1:x'))
        _counts, text = self.summary(self.superuser)
        self.assertIn('1 not synced yet', text)
        self.assertIn('1 retrying', text)
        self.assertNotIn('no problems', text)

    def test_failing_and_grey(self):
        bad = make_rmm(self.a, 'MIX BAD')
        make_rmm(self.a, 'MIX GREY 2')
        health.record_sync(bad, 'rmm', status='error', error='boom')
        _counts, text = self.summary(self.superuser)
        self.assertIn('1 failing', text)
        self.assertIn('1 not synced yet', text)
        self.assertNotIn('no problems', text)

    def test_all_current_says_no_problems(self):
        ok = make_rmm(self.a, 'ALL OK')
        health.record_sync(ok, 'rmm', status='success')
        counts, text = self.summary(self.superuser)
        self.assertTrue(counts['all_clear'])
        self.assertIn('no problems', text)
        self.assertNotIn('not synced', text)


class ProviderLabelTests(TestCase):
    """152.63: a connected application of type "other" (and every other
    type) is shown with its display label, never the raw lower-case code."""

    def test_app_type_labels(self):
        from connect.catalog import app_type_label
        self.assertEqual(app_type_label('other'), 'Other application')
        self.assertEqual(app_type_label('rem0te'), 'Rem0te')
        self.assertEqual(app_type_label('someapp'), 'Someapp')
        self.assertEqual(app_type_label(''), 'Peer')

    def test_connect_source_uses_the_label(self):
        source = health_overview.SOURCES_BY_KEY['connect']
        self.assertEqual(source.provider(SimpleNamespace(remote_app_type='other')), 'Other application')
        self.assertEqual(source.provider(SimpleNamespace(remote_app_type='rem0te')), 'Rem0te')
        # The strip's short name and the tiles' provider follow the label.
        self.assertEqual(status_strip.abbreviate('Other application'), 'Other')

    def test_choice_providers_use_display_labels(self):
        # Every other source reads the model's choice label (get_provider*_display).
        conn = SimpleNamespace(get_provider_type_display=lambda: 'Other')
        self.assertEqual(health_overview._provider_display(conn), 'Other')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, INTEGRATION_RETRY_INLINE=True)
class StripAccessTests(Base):

    def setUp(self):
        super().setUp()
        self.conn_a = make_rmm(self.a, 'ALPHA-RMM')
        self.conn_b = make_rmm(self.b, 'BRAVO-RMM')
        health.record_sync(self.conn_a, 'rmm', status='error', error='boom')
        health.record_sync(self.conn_b, 'rmm', status='error', error='boom')

    def test_customer_portal_user_and_anonymous_get_nothing(self):
        self.assertFalse(status_strip.gate_strip(req(self.portal_user, self.a)))
        c = Client()
        login(c, self.portal_user, self.a)
        self.assertEqual(c.get(reverse('integrations:status_strip')).status_code, 403)
        self.assertEqual(c.post(reverse('integrations:status_strip_prefs'), {'icons_only': '1'}).status_code, 403)
        self.assertFalse(IntegrationStripPreference.objects.exists())
        r = Client().get(reverse('integrations:status_strip'))
        self.assertEqual(r.status_code, 302)

    def test_scoped_technician_sees_only_their_customers(self):
        c = global_client(self.only_a)
        html = c.get(reverse('integrations:status_strip')).json()['html']
        self.assertIn('ALPHA-RMM', html)
        self.assertNotIn('BRAVO-RMM', html)
        names = set(self.items(self.only_a))
        self.assertEqual(names, {'ALPHA-RMM'})
        # Inside customer B the technician gets nothing either.
        self.assertNotIn('BRAVO-RMM', set(self.items(self.only_a, self.b)))

    def test_inside_a_customer_only_its_connections(self):
        self.assertEqual(set(self.items(self.admin, self.a)), {'ALPHA-RMM'})

    def test_retry_and_settings_only_when_allowed(self):
        viewer = self.items(self.viewer)['ALPHA-RMM']
        self.assertFalse(viewer['can_retry'])
        self.assertEqual(viewer['settings_url'], '')
        syncer = self.items(self.syncer)['ALPHA-RMM']
        self.assertTrue(syncer['can_retry'])
        self.assertEqual(syncer['settings_url'], '')
        admin = self.items(self.admin)['ALPHA-RMM']
        self.assertTrue(admin['can_retry'])
        self.assertEqual(admin['settings_url'], reverse('integrations:rmm_edit', args=[self.conn_a.pk]))
        html = global_client(self.viewer).get(reverse('integrations:status_strip')).json()['html']
        self.assertNotIn('data-int-retry', html)
        self.assertNotIn('Settings</a>', html)

    def test_retry_endpoint_answers_json(self):
        url = reverse('integrations:health_retry', args=['rmm', self.conn_a.pk])
        with mock.patch('integrations.health_overview._dispatch'):
            r = global_client(self.syncer).post(url, HTTP_ACCEPT='application/json')
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['ok'])
        self.assertTrue(AuditLog.objects.filter(object_type='integration_retry').exists())
        r = global_client(self.viewer).post(url, HTTP_ACCEPT='application/json')
        self.assertEqual(r.status_code, 409)
        self.assertFalse(r.json()['ok'])
        r = global_client(self.only_a).post(reverse('integrations:health_retry', args=['rmm', self.conn_b.pk]),
                                            HTTP_ACCEPT='application/json')
        self.assertEqual(r.status_code, 404)

    def test_csrf_required_for_preferences(self):
        c = Client(enforce_csrf_checks=True)
        login(c, self.admin)
        r = c.post(reverse('integrations:status_strip_prefs'), data=json.dumps({'icons_only': True}),
                   content_type='application/json')
        self.assertEqual(r.status_code, 403)
        self.assertFalse(IntegrationStripPreference.objects.exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class StripPreferenceTests(Base):

    def setUp(self):
        super().setUp()
        self.one = make_rmm(self.a, 'PREF ONE')
        self.two = make_rmm(self.a, 'PREF TWO')
        self.bad = make_rmm(self.a, 'PREF BAD')
        health.record_sync(self.one, 'rmm', status='success')
        health.record_sync(self.two, 'rmm', status='success')
        health.record_sync(self.bad, 'rmm', status='error', error='boom')

    def post(self, data):
        c = global_client(self.admin)
        return c.post(reverse('integrations:status_strip_prefs'), data=json.dumps(data),
                      content_type='application/json')

    def test_saved_server_side_and_applied(self):
        r = self.post({'pinned': [f'rmm:{self.two.pk}', 'bogus', '../x'], 'hidden': [f'rmm:{self.one.pk}'],
                       'icons_only': True, 'order': [f'rmm:{self.bad.pk}']})
        self.assertEqual(r.status_code, 200)
        pref = IntegrationStripPreference.objects.get(user=self.admin)
        self.assertEqual(pref.pinned, [f'rmm:{self.two.pk}'])
        self.assertEqual(pref.hidden, [f'rmm:{self.one.pk}'])
        self.assertTrue(pref.icons_only)
        strip = status_strip.build_strip(req(self.admin))['strip']
        self.assertEqual([i['name'] for i in strip['shown']], ['PREF TWO', 'PREF BAD'])
        self.assertIn('is-icons-only', r.json()['html'])

    def test_problems_only_and_hide_strip(self):
        self.post({'problems_only': True})
        strip = status_strip.build_strip(req(self.admin))['strip']
        self.assertEqual([i['name'] for i in strip['shown']], ['PREF BAD'])
        r = self.post({'visible': False})
        self.assertIn('int-strip-show', r.json()['html'])
        self.assertNotIn('int-strip-list', r.json()['html'])
        # Other users are unaffected.
        self.assertTrue(status_strip.get_prefs(self.viewer)['visible'])

    def test_clean_prefs_bounds_input(self):
        prefs = status_strip.clean_prefs({'pinned': 'rmm:1', 'order': [f'rmm:{n}' for n in range(500)],
                                          'hidden': [1, None, 'psa:2'], 'visible': 'yes'})
        self.assertEqual(prefs['pinned'], [])
        self.assertEqual(len(prefs['order']), status_strip.MAX_PREF_KEYS)
        self.assertEqual(prefs['hidden'], ['psa:2'])
        self.assertFalse(prefs['visible'])

    def test_query_count_does_not_grow_per_render(self):
        c = global_client(self.admin)
        c.get(reverse('integrations:status_strip'))   # warm the per-user cache
        with CaptureQueriesContext(connection) as warm:
            r = c.get(reverse('integrations:status_strip'))
        self.assertEqual(r.status_code, 200)
        # Cached rows: neither the connections nor their stored health are read
        # again, and adding connections does not add queries.
        tables = ' '.join(q['sql'] for q in warm.captured_queries)
        self.assertNotIn('rmm_connections', tables)
        self.assertNotIn('integration_sync_health', tables)
        for n in range(5):
            make_rmm(self.a, f'PREF EXTRA {n}')
        c.get(reverse('integrations:status_strip'))   # new connections: warm again
        with CaptureQueriesContext(connection) as more:
            c.get(reverse('integrations:status_strip'))
        self.assertLessEqual(len(more.captured_queries), len(warm.captured_queries))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PortalLinkTests(Base):

    def conn(self, **kw):
        return SimpleNamespace(get_credentials=lambda: {'api_key': SECRET}, **kw)

    def test_validation(self):
        v = portal_links.validate_portal_url
        self.assertEqual(v(' https://console.example.com/x '), 'https://console.example.com/x')
        self.assertEqual(v(''), '')
        for bad in ('http://console.example.com/', 'javascript:alert(1)', '/relative',
                    'https://user:pw@console.example.com/', 'https://c.example.com/?token=abc',
                    'https://c.example.com/?api_key=1', 'https://c.example.com/#access_token=x',
                    'ftp://c.example.com/', 'https://c.example.com/a b'):
            with self.assertRaises(ValidationError, msg=bad):
                v(bad)
        with self.assertRaises(ValidationError):
            v('http://203.0.113.5/', allow_http=True)        # public host: never plain http
        self.assertEqual(v('http://192.168.1.10:8443/', allow_http=True), 'http://192.168.1.10:8443/')
        self.assertEqual(v('http://opnsense.lan/', allow_http=True), 'http://opnsense.lan/')
        with self.assertRaises(ValidationError):
            v(f'https://c.example.com/{SECRET}', secrets=[SECRET])

    def test_resolution_order(self):
        org = self.a
        m365 = M365Connection.objects.create(organization=org, name='Tenant', tenant_id='t1')
        self.assertEqual(portal_links.resolve('m365', m365)['url'], 'https://admin.microsoft.com/')
        m365.management_portal_url = 'https://admin.microsoft.com/?tenant=t1'
        self.assertEqual(portal_links.resolve('m365', m365),
                         {'url': 'https://admin.microsoft.com/?tenant=t1', 'kind': 'custom',
                          'label': 'Management portal'})
        qbo = AccountingConnection(organization=None, provider_type='quickbooks_online', name='Books')
        self.assertEqual(portal_links.resolve('accounting', qbo)['url'], 'https://qbo.intuit.com/')
        halo = PSAConnection(organization=org, provider_type='halo_psa', name='Halo',
                             base_url='https://acme.halopsa.com/api/v2?x=1')
        self.assertEqual(portal_links.resolve('psa', halo), {'url': 'https://acme.halopsa.com/',
                                                             'kind': 'instance', 'label': 'Console'})
        cw = PSAConnection(organization=org, provider_type='connectwise_manage', name='CW',
                           base_url='https://api-na.myconnectwise.net')
        self.assertEqual(portal_links.resolve('psa', cw)['url'], '')     # API host is not the console
        cloud = UnifiConnection(organization=org, name='U', mode='cloud')
        self.assertEqual(portal_links.resolve('unifi', cloud)['url'], 'https://unifi.ui.com/')
        lan = UnifiConnection(organization=org, name='U2', mode='self_hosted', host='http://10.0.0.2:8443')
        self.assertEqual(portal_links.resolve('unifi', lan)['url'], '')  # http instance address: no link
        lan.management_portal_url = 'http://10.0.0.2:8443/'
        self.assertEqual(portal_links.resolve('unifi', lan)['url'], 'http://10.0.0.2:8443/')
        # A stored value written around the form is checked again when drawn.
        cw.management_portal_url = 'http://evil.example.com/'
        self.assertEqual(portal_links.resolve('psa', cw)['url'], '')
        cw.management_portal_url = 'https://evil.example.com/?token=1'
        self.assertEqual(portal_links.resolve('psa', cw)['url'], '')

    def test_strip_link_opens_in_new_tab(self):
        m365 = M365Connection.objects.create(organization=self.a, name='Tenant Link', tenant_id='t2')
        health.record_sync(m365, 'm365', status='success')
        html = global_client(self.superuser).get(reverse('integrations:status_strip')).json()['html']
        self.assertIn('href="https://admin.microsoft.com/" target="_blank" rel="noopener noreferrer"', html)
        self.assertNotIn(SECRET, html)
        # Without a portal the name opens the connection's page in Clientst0r.
        PSAConnection.objects.create(organization=self.a, provider_type='connectwise_manage', name='NO PORTAL PSA',
                                     base_url='https://api-na.myconnectwise.net')
        cache.clear()
        html = global_client(self.superuser).get(reverse('integrations:status_strip')).json()['html']
        self.assertIn('open the integration in Clientst0r', html)

    def test_editor_permissions_and_audit(self):
        m365 = M365Connection.objects.create(organization=self.a, name='Tenant Edit', tenant_id='t3')
        url = reverse('integrations:portal_link_edit', args=['m365', m365.pk])
        self.assertEqual(global_client(self.viewer).get(url).status_code, 403)
        self.assertEqual(global_client(self.viewer).post(
            url, {'management_portal_url': 'https://x.example.com/'}).status_code, 403)
        self.assertEqual(global_client(self.only_a).get(url).status_code, 403)   # sync, not configure
        c = global_client(self.admin)
        self.assertEqual(c.get(url).status_code, 200)
        r = c.post(url, {'management_portal_url': 'http://portal.example.com/'})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Use an https:// address')
        r = c.post(url, {'management_portal_url': 'https://portal.example.com/m365'})
        self.assertEqual(r.status_code, 302)
        m365.refresh_from_db()
        self.assertEqual(m365.management_portal_url, 'https://portal.example.com/m365')
        self.assertTrue(AuditLog.objects.filter(user=self.admin).exists())
        # Connection types that keep their console address on their own page.
        rmm = make_rmm(self.a, 'EDIT RMM')
        self.assertEqual(c.get(reverse('integrations:portal_link_edit', args=['rmm', rmm.pk])).status_code, 404)
        self.assertEqual(c.get(reverse('integrations:portal_link_edit', args=['m365', 999999])).status_code, 404)

    def test_editor_form_carries_and_requires_the_csrf_token(self):
        # Semgrep django-no-csrf-token on portal_link_form.html (audit 2026-12-16, 117.121) is a
        # pattern-length false positive: the form has the token and a POST without it is refused.
        m365 = M365Connection.objects.create(organization=self.a, name='Tenant CSRF', tenant_id='t5')
        url = reverse('integrations:portal_link_edit', args=['m365', m365.pk])
        c = Client(enforce_csrf_checks=True)
        login(c, self.admin)
        s = c.session
        s['global_view_mode'] = True
        s.save()
        page = c.get(url)
        self.assertEqual(page.status_code, 200)
        form = page.content.decode().split('<form method="post"', 1)[1].split('</form>', 1)[0]
        self.assertIn('name="csrfmiddlewaretoken"', form)
        self.assertEqual(c.post(url, {'management_portal_url': 'https://csrf.example.com/'}).status_code, 403)
        m365.refresh_from_db()
        self.assertEqual(m365.management_portal_url, '')
        token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', form)[1]
        r = c.post(url, {'management_portal_url': 'https://csrf.example.com/', 'csrfmiddlewaretoken': token})
        self.assertEqual(r.status_code, 302)
        m365.refresh_from_db()
        self.assertEqual(m365.management_portal_url, 'https://csrf.example.com/')

    def test_editor_inside_another_customer_is_404(self):
        m365_b = M365Connection.objects.create(organization=self.b, name='Tenant B', tenant_id='t4')
        c = Client()
        login(c, self.admin, self.a)
        url = reverse('integrations:portal_link_edit', args=['m365', m365_b.pk])
        self.assertEqual(c.get(url).status_code, 404)
