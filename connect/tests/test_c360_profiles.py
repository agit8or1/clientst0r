"""79.77: connected-application data on the Customer 360 overview and in the
customer health score (connect/c360.py, connect/health_signals.py).

Synthetic data only: profile rows written directly, and one end-to-end case
with the catalog's own valid examples sent by an in-process reference peer.
"""
import time
from datetime import timedelta

from django.contrib.auth.models import User
from django.db import connection as db
from django.test import RequestFactory, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from .base import TEST_MIDDLEWARE
from .test_hub_profiles import ProfileTestCase, example

ON = dict(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, AGIT8OR_CONNECT_ENABLED=True)


def _role(name, view_connections):
    from accounts.models import RoleTemplate
    from accounts.testing import technician_keys
    role = RoleTemplate(name=name, organization=None, audience='internal')
    keys = technician_keys()
    for f in RoleTemplate.permission_field_names():
        setattr(role, f, f in keys)
    role.view_app_connections = view_connections
    role.save()
    return role


def _tech(username, view_connections):
    from accounts.models import UserProfile, UserType
    user = User.objects.create_user(username, password='pw-Tech-1!x')
    profile, _ = UserProfile.objects.get_or_create(user=user)
    profile.user_type = UserType.STAFF
    profile.global_role_template = _role(f'c360 role {username}', view_connections)
    profile.save()
    return user


@override_settings(**ON)
class C360Base(TestCase):
    def setUp(self):
        from core.models import Organization
        from connect.models import Connection
        self.admin = User.objects.create_superuser('c360-admin', 'c360@example.test', 'pw-Admin-1!x')
        self.org_a = Organization.objects.create(name='Acme C360', slug='acme-c360')
        self.org_b = Organization.objects.create(name='Beta C360', slug='beta-c360')
        self.now = timezone.now()
        self.rem0te = Connection.objects.create(direction='inbound', state='active', remote_app_type='rem0te',
                                                remote_installation_id='r-1', base_url='https://rmm.example.test/')
        self.st0r = Connection.objects.create(direction='inbound', state='active', remote_app_type='st0r',
                                              remote_installation_id='s-1', base_url='https://st0r.example.test/')
        self.opn = Connection.objects.create(direction='inbound', state='active', remote_app_type='opnmgr',
                                             remote_installation_id='o-1',
                                             base_url='https://opn.example.test:8443/connect/discovery')

    def state(self, conn, schema, subject, state, org=None, age=timedelta(minutes=5), data=None):
        from connect.models import ProfileState
        return ProfileState.objects.create(
            connection=conn, organization=org or self.org_a, profile='p/1', schema=schema, subject_id=subject,
            state=state, observed_at=self.now - age if age is not None else None, data=data or {},
            received_at=self.now)

    def incident(self, conn, iid, severity='critical', org=None, status='open', ticket=None, data=None):
        from connect.models import ProfileIncident
        return ProfileIncident.objects.create(
            connection=conn, organization=org or self.org_a, profile='p/1', incident_id=iid, status=status,
            severity=severity, kind='device_offline', summary=f'Synthetic incident {iid}',
            last_observed_at=self.now, ticket=ticket, data=data or {})

    def page(self, org=None, user=None):
        self.client.force_login(user or self.admin)
        return self.client.get(reverse('accounts:organization_detail', args=[(org or self.org_a).pk]))

    def panel(self, org=None, user=None, tickets_visible=True):
        from connect import c360
        request = RequestFactory().get('/')
        request.user = user or self.admin
        return c360.panel(request, org or self.org_a, tickets_visible=tickets_visible)


class PanelRenderTests(C360Base):
    def test_panel_shows_counts_states_and_times(self):
        from connect.c360 import BACKUP, DEVICE, DRIFT, FIREWALL, POSTURE, VPN
        self.state(self.rem0te, DEVICE, 'dev-1', 'online')
        self.state(self.rem0te, DEVICE, 'dev-2', 'online')
        self.state(self.rem0te, DEVICE, 'dev-3', 'offline')
        self.state(self.st0r, BACKUP, 'asset-1', 'current')
        self.state(self.st0r, BACKUP, 'asset-2', 'failed')
        fw = {'id': 'fw-1', 'name': 'synthetic-fw', 'path': '/firewall_details.php?id=1'}
        self.state(self.opn, FIREWALL, 'fw-1', 'online', data={'firewall': fw})
        self.state(self.opn, VPN, 'fw-1', 'up', data={'firewall': fw, 'tunnels': [
            {'id': 'vpn-1', 'type': 'wireguard', 'status': 'up'}, {'id': 'vpn-2', 'type': 'ipsec', 'status': 'down'}]})
        self.state(self.opn, DRIFT, 'fw-1', 'drifted', data={'firewall': fw, 'status': 'drifted', 'change_count': 3,
                                                               'path': '/config_drift.php?id=1'})
        self.state(self.opn, POSTURE, 'fw-1', 'assessed', data={'firewall': fw, 'risk_score': 42,
                                                                  'coverage_pct': 80})
        r = self.page()
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'id="cw-connected"')
        self.assertContains(r, '1 offline, 2 online')
        self.assertContains(r, '1 backup status current, 1 backup failed')
        self.assertContains(r, 'Backup status as reported by St0r; not a verified restore.')
        self.assertContains(r, '1 up, 1 down')
        self.assertContains(r, 'risk 42 of 100, coverage 80%')
        self.assertContains(r, 'data-c360-state="current"', count=3)
        self.assertContains(r, 'observed ')
        self.assertContains(r, reverse('connect:hub_org', args=[self.org_a.pk]))
        self.assertContains(r, 'href="https://opn.example.test:8443/firewall_details.php?id=1"')
        self.assertContains(r, 'href="https://opn.example.test:8443/config_drift.php?id=1"')

    def test_incidents_link_their_tickets(self):
        from django.core.management import call_command
        from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
        call_command('psa_seed_defaults', verbosity=0)
        ticket = Ticket.objects.create(
            organization=self.org_a, subject='Synthetic incident ticket', queue=Queue.objects.first(),
            priority=TicketPriority.objects.first(), status=TicketStatus.objects.filter(is_terminal=False).first(),
            ticket_type=TicketType.objects.first())
        self.incident(self.rem0te, 'inc-1', ticket=ticket)
        self.incident(self.rem0te, 'inc-2', severity='low')
        r = self.page()
        self.assertContains(r, 'Synthetic incident inc-1')
        self.assertContains(r, reverse('psa:ticket_detail', args=[ticket.ticket_number]))
        self.assertContains(r, '1 critical or high')
        cp = self.panel()
        self.assertEqual([i['severity'] for i in cp['incidents']], ['critical', 'low'])


class StandaloneTests(C360Base):
    @override_settings(AGIT8OR_CONNECT_ENABLED=False)
    def test_absent_while_connect_is_off(self):
        from connect.c360 import DEVICE
        self.state(self.rem0te, DEVICE, 'dev-1', 'online')
        self.incident(self.rem0te, 'inc-1')
        self.assertIsNone(self.panel())
        r = self.page()
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'cw-connected')
        self.assertNotContains(r, 'Connected applications')

    def test_absent_without_data_or_link(self):
        self.assertIsNone(self.panel())
        self.assertNotContains(self.page(), 'cw-connected')

    def test_linked_customer_without_data_shows_not_reported(self):
        from connect.models import TenantGrant
        TenantGrant.objects.create(connection=self.rem0te, organization=self.org_a, remote_tenant_id='cust-1',
                                   scopes=['events:publish'])
        r = self.page()
        self.assertContains(r, 'data-c360-state="not_reported"', count=3)
        self.assertContains(r, 'Nothing reported for this customer.')
        self.assertNotContains(r, 'data-c360-state="current"')

    def test_customer_users_never_see_it(self):
        from accounts.models import Membership, Role
        from connect.c360 import DEVICE
        self.state(self.rem0te, DEVICE, 'dev-1', 'online')
        user = User.objects.create_user('c360-customer', password='pw-Cust-1!x')
        Membership.objects.create(user=user, organization=self.org_a, role=Role.OWNER, is_active=True)
        self.assertIsNone(self.panel(user=user))
        self.assertNotContains(self.page(user=user), 'cw-connected')


class StateLabellingTests(C360Base):
    def test_stale_is_never_shown_current(self):
        from connect.c360 import DEVICE
        self.state(self.rem0te, DEVICE, 'dev-1', 'online', age=timedelta(hours=3))
        cp = self.panel()
        self.assertEqual(cp['devices']['state'], 'stale')
        self.assertEqual(cp['devices']['counts'], [])
        r = self.page()
        self.assertContains(r, 'data-c360-state="stale"')
        self.assertContains(r, '1 device stale')
        self.assertNotContains(r, '1 online')

    def test_mixed_ages_keep_stale_subjects_apart(self):
        from connect.c360 import DEVICE
        self.state(self.rem0te, DEVICE, 'dev-1', 'online')
        self.state(self.rem0te, DEVICE, 'dev-2', 'online', age=timedelta(days=2))
        cp = self.panel()
        self.assertEqual(cp['devices']['state'], 'current')
        self.assertEqual(cp['devices']['current'], {'online': 1})
        self.assertEqual(cp['devices']['stale'], 1)

    def test_source_flagged_stale_firewall_is_stale(self):
        from connect.c360 import FIREWALL
        self.state(self.opn, FIREWALL, 'fw-1', 'stale', data={'firewall': {'id': 'fw-1', 'name': 'fw'}})
        cp = self.panel()
        self.assertEqual(cp['firewall']['state'], 'stale')
        self.assertEqual(cp['firewalls'][0]['health']['state'], 'stale')

    def test_disconnected_source_is_labelled_and_not_counted(self):
        from connect.c360 import BACKUP
        from connect.models import Connection
        self.state(self.st0r, BACKUP, 'asset-1', 'current')
        self.incident(self.st0r, 'inc-9')
        Connection.objects.filter(pk=self.st0r.pk).update(state=Connection.REVOKED)
        cp = self.panel()
        self.assertEqual(cp['backups']['state'], 'unavailable')
        self.assertEqual(cp['backups']['counts'], [])
        self.assertTrue(cp['incidents'][0]['disconnected'])
        self.assertEqual(cp['incident_counts']['severe_live'], 0)
        r = self.page()
        self.assertContains(r, 'data-c360-state="unavailable"')
        self.assertContains(r, 'Source disconnected')
        self.assertNotContains(r, 'backup status current')


class IsolationTests(C360Base):
    def test_other_customers_data_never_appears(self):
        from connect.c360 import DEVICE, FIREWALL
        self.state(self.rem0te, DEVICE, 'dev-a', 'online')
        self.state(self.rem0te, DEVICE, 'dev-b1', 'offline', org=self.org_b)
        self.state(self.rem0te, DEVICE, 'dev-b2', 'offline', org=self.org_b)
        self.state(self.opn, FIREWALL, 'fw-b', 'offline', org=self.org_b,
                   data={'firewall': {'id': 'fw-b', 'name': 'beta-only-firewall'}})
        self.incident(self.rem0te, 'inc-beta', org=self.org_b)
        r = self.page()
        self.assertContains(r, '1 online')
        self.assertNotContains(r, 'offline,')
        self.assertNotContains(r, '2 offline')
        self.assertNotContains(r, 'beta-only-firewall')
        self.assertNotContains(r, 'Synthetic incident inc-beta')
        cp = self.panel()
        self.assertEqual(cp['incident_counts']['open'], 0)
        self.assertEqual(cp['firewalls'], [])


class PermissionTests(C360Base):
    def setUp(self):
        super().setUp()
        from connect.c360 import FIREWALL
        self.state(self.opn, FIREWALL, 'fw-1', 'online',
                   data={'firewall': {'id': 'fw-1', 'name': 'synthetic-fw', 'path': '/firewall_details.php?id=1'}})

    def test_drill_down_needs_view_app_connections(self):
        without = _tech('c360-tech-no-connect', view_connections=False)
        r = self.page(user=without)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'id="cw-connected"')
        self.assertNotContains(r, 'data-c360-hub')
        self.assertNotContains(r, 'data-c360-product-link')
        self.assertNotContains(r, 'opn.example.test')
        with_perm = _tech('c360-tech-connect', view_connections=True)
        r = self.page(user=with_perm)
        self.assertContains(r, 'data-c360-hub')
        self.assertContains(r, 'href="https://opn.example.test:8443/firewall_details.php?id=1"')

    def test_customer_outside_reach_gets_no_page(self):
        from accounts.models import UserProfile
        tech = _tech('c360-tech-scoped', view_connections=True)
        profile = UserProfile.objects.get(user=tech)
        profile.client_scope = 'selected'
        profile.save()
        profile.scope_organizations.set([self.org_b])
        r = self.page(user=tech)
        self.assertNotContains(r, 'synthetic-fw', status_code=r.status_code)
        self.assertNotEqual(r.status_code, 200)


class ProductLinkTests(TestCase):
    def test_only_https_origins_without_credentials(self):
        from connect.c360 import product_link, safe_origin
        self.assertEqual(safe_origin('https://opn.example.test/connect/x?y=1'), 'https://opn.example.test')
        self.assertEqual(safe_origin('https://opn.example.test:443/'), 'https://opn.example.test')
        self.assertEqual(safe_origin('https://opn.example.test:8443/'), 'https://opn.example.test:8443')
        self.assertEqual(safe_origin('http://opn.example.test/'), '')
        self.assertEqual(safe_origin('https://user:secret@opn.example.test/'), '')
        self.assertEqual(safe_origin(''), '')
        o = 'https://opn.example.test'
        self.assertEqual(product_link(o, '/firewall_details.php?id=4'), o + '/firewall_details.php?id=4')
        self.assertEqual(product_link(o, 'https://evil.example/'), '')
        self.assertEqual(product_link(o, '//evil.example/x'), '')
        self.assertEqual(product_link(o, '/x"onmouseover=1'), '')
        self.assertEqual(product_link('', '/firewall_details.php'), '')
        self.assertEqual(product_link(o, None), '')


class QueryBoundTests(C360Base):
    def _queries(self):
        with CaptureQueriesContext(db) as ctx:
            cp = self.panel()
        self.assertIsNotNone(cp)
        return len(ctx.captured_queries)

    def test_constant_number_of_queries(self):
        from connect.c360 import BACKUP, DEVICE, FIREWALL, VPN
        self.state(self.rem0te, DEVICE, 'dev-0', 'online')
        self.incident(self.rem0te, 'inc-0')
        small = self._queries()
        for i in range(1, 40):
            self.state(self.rem0te, DEVICE, f'dev-{i}', 'offline' if i % 3 else 'online')
            self.state(self.st0r, BACKUP, f'asset-{i}', 'current')
        for i in range(1, 6):
            fw = {'id': f'fw-{i}', 'name': f'fw {i}', 'path': f'/firewall_details.php?id={i}'}
            self.state(self.opn, FIREWALL, f'fw-{i}', 'online', data={'firewall': fw})
            self.state(self.opn, VPN, f'fw-{i}', 'up', data={'firewall': fw, 'tunnels': []})
            self.incident(self.opn, f'inc-{i}', data={'firewall': fw})
        large = self._queries()
        self.assertEqual(small, large)
        self.assertLessEqual(large, 6)


@override_settings(**ON)
class HealthSignalTests(C360Base):
    def ctx(self, org=None):
        from health_score.models import HealthScoreConfig
        from health_score.registry import Context
        org = org or self.org_a
        return Context(client=org, now=self.now, config=HealthScoreConfig.for_client(org))

    def run_sig(self, key, org=None):
        from health_score.registry import _SIGNALS, all_signals, run_signal
        all_signals()
        return run_signal(_SIGNALS[key], self.ctx(org))

    def test_signals_registered_and_left_out_while_connect_is_off(self):
        from health_score.models import HealthScoreConfig
        from health_score.registry import _SIGNALS, all_signals, signal_enabled
        all_signals()
        keys = ('connect_devices', 'connect_backups', 'connect_firewalls', 'connect_incidents')
        config = HealthScoreConfig.for_client(self.org_a)
        for key in keys:
            self.assertTrue(signal_enabled(_SIGNALS[key], config))
            self.assertEqual(_SIGNALS[key].weight, 1.0)
        with self.settings(AGIT8OR_CONNECT_ENABLED=False):
            for key in keys:
                self.assertFalse(signal_enabled(_SIGNALS[key], config))
            from health_score.scoring import compute_client
            data = compute_client(self.org_a)
            present = {s['key'] for d in data['dimensions'].values() for s in d['signals']}
            self.assertFalse(present & set(keys))

    def test_no_data_is_unknown_not_good(self):
        for key in ('connect_devices', 'connect_backups', 'connect_firewalls', 'connect_incidents'):
            out = self.run_sig(key)
            self.assertEqual(out['status'], 'unknown', key)
            self.assertIsNone(out['value'], key)

    def test_offline_ratio(self):
        from connect.c360 import DEVICE
        for i, st in enumerate(('online', 'online', 'online', 'offline', 'unknown')):
            self.state(self.rem0te, DEVICE, f'dev-{i}', st)
        self.state(self.rem0te, DEVICE, 'dev-old', 'online', age=timedelta(days=3))
        out = self.run_sig('connect_devices')
        self.assertEqual(out['value'], 75.0)
        self.assertIn('left out', out['explanation'])

    def test_stale_and_disconnected_are_not_scored(self):
        from connect.c360 import BACKUP, DEVICE
        from connect.models import Connection
        self.state(self.rem0te, DEVICE, 'dev-1', 'online', age=timedelta(hours=5))
        out = self.run_sig('connect_devices')
        self.assertEqual((out['status'], out['value']), ('stale', None))
        self.state(self.st0r, BACKUP, 'asset-1', 'current')
        Connection.objects.filter(pk=self.st0r.pk).update(state=Connection.REVOKED)
        out = self.run_sig('connect_backups')
        self.assertEqual((out['status'], out['value']), ('unknown', None))

    def test_failed_and_overdue_backups_count_against(self):
        from connect.c360 import BACKUP
        self.state(self.st0r, BACKUP, 'a1', 'current')
        self.state(self.st0r, BACKUP, 'a2', 'failed')
        self.state(self.st0r, BACKUP, 'a3', 'overdue')
        self.state(self.st0r, BACKUP, 'a4', 'current')
        out = self.run_sig('connect_backups')
        self.assertEqual(out['value'], 50.0)
        self.assertIn('not a verified restore', out['explanation'])

    def test_firewall_offline_and_stale(self):
        from connect.c360 import FIREWALL
        self.state(self.opn, FIREWALL, 'fw-1', 'online')
        self.state(self.opn, FIREWALL, 'fw-2', 'offline')
        self.state(self.opn, FIREWALL, 'fw-3', 'stale')
        out = self.run_sig('connect_firewalls')
        self.assertEqual(out['value'], 50.0)

    def test_incidents_scored_only_with_current_data(self):
        from connect.c360 import DEVICE
        self.incident(self.rem0te, 'inc-1', severity='critical')
        self.incident(self.rem0te, 'inc-2', severity='high')
        self.incident(self.rem0te, 'inc-3', severity='low')
        self.assertEqual(self.run_sig('connect_incidents')['status'], 'unknown')
        self.state(self.rem0te, DEVICE, 'dev-1', 'online')
        out = self.run_sig('connect_incidents')
        self.assertEqual(out['value'], 65.0)

    def test_other_customer_never_scored_here(self):
        from connect.c360 import DEVICE
        self.state(self.rem0te, DEVICE, 'dev-b', 'offline', org=self.org_b)
        self.assertEqual(self.run_sig('connect_devices')['status'], 'unknown')
        self.assertEqual(self.run_sig('connect_devices', org=self.org_b)['value'], 0.0)


class EndToEndTests(ProfileTestCase):
    """Signed profile events from a reference peer, then the customer page."""

    def test_reported_device_health_on_the_customer_page(self):
        health = example('rem0te-clientst0r-1', 'health.json')
        self.assertEqual(self.send(health)[1]['outcome'], 'applied')
        url = reverse('accounts:organization_detail', args=[self.org_a.pk])
        r = self.ui.get(url, secure=True)
        self.assertContains(r, 'id="cw-connected"')
        # the catalog example is old: stale, never current
        self.assertContains(r, 'data-c360-state="stale"')
        fresh = dict(health['data'], revision=health['data']['revision'] + 1, observed_at=int(time.time()))
        self.assertEqual(self.send(health, data=fresh)[1]['outcome'], 'applied')
        r = self.ui.get(url, secure=True)
        self.assertContains(r, '1 online')
        self.assertContains(r, 'data-c360-state="current"')
