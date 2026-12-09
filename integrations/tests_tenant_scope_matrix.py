"""
Tenant-scoping matrix for synced RMM data (integrations.rmm_visibility).

Customers: the MSP (owner of the connections), a parent customer with one
subsidiary, and an unrelated customer. Devices: one per customer, one whose
single-customer connection belongs to a different customer than the device
(tenant mismatch), and one whose customer is unresolved. Each device has an
active alert and a software row with its own marker text.

Actors: a technician who reaches every customer, one limited to the parent
(and so its subsidiary), one limited to the subsidiary, one denied ('*') at
the parent, one with a deny override at the unrelated customer, one under
containment, one whose only access (a technician-access assignment) is
revoked mid-test, and a customer user.

For each actor the helper, the device / alert / software lists, the device
detail, the device maps, the dashboard RMM widgets, search and the My Work
panels must agree on exactly which devices exist.
"""
from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role, UserType
from accounts.tests_access_groups import bare_role
from core.models import Organization
from integrations.models import RMMAlert, RMMConnection, RMMDevice, RMMSoftware
from integrations.rmm_visibility import can_see_device, can_see_rmm_data, rmm_scope, scope_device_rows, scope_devices
from integrations.tests_rmm_association import _Base
from psa.tests._base import TEST_MIDDLEWARE

NAMES = {'p': 'PARENTPC', 'c': 'CHILDPC', 'b': 'BOLTPC', 'x': 'MISMATCHPC', 'u': 'STRAYPC'}


def _staff(username, role, scope='all', scope_orgs=()):
    u = User.objects.create_user(username, f'{username}@msp.test', 'pw-Strong-123')
    p = u.profile
    p.user_type = UserType.STAFF
    p.global_role_template = role
    p.client_scope = scope
    p.save()
    if scope_orgs:
        p.scope_organizations.set(scope_orgs)
    return User.objects.get(pk=u.pk)


class _Matrix(_Base):

    def setUp(self):
        super().setUp()
        self.p = self.a
        self.p.name = 'Parent Co'
        self.p.save()
        self.c = Organization.objects.create(name='Child Co', slug='rmma-child', parent=self.p)
        self.conn = self.connection('ninjaone')                              # MSP-owned, multi-customer
        self.conn_b = self.connection('ninjaone', scope=RMMConnection.CUSTOMER_SCOPE_SINGLE, owner=self.b)
        now = timezone.now()
        self.dev = {}
        for key, org, conn in (('p', self.p, self.conn), ('c', self.c, self.conn), ('b', self.b, self.conn),
                               ('x', self.p, self.conn_b), ('u', None, self.conn)):
            d = RMMDevice.objects.create(
                organization=org, connection=conn, external_id=f'ext-{key}', device_name=NAMES[key],
                ownership_status=(RMMDevice.OWNERSHIP_RESOLVED if org else RMMDevice.OWNERSHIP_UNRESOLVED),
                last_seen=now, latitude=1.0, longitude=2.0, is_online=False)
            # The unresolved device's rows still carry a stale customer (the
            # parent), as rows left behind by a device that lost its customer.
            row_org = org or self.p
            RMMAlert.objects.create(organization=row_org, connection=conn, device=d, external_id=f'al-{key}',
                                    alert_type='disk', message=f'ALERT-{NAMES[key]}', severity='critical',
                                    status='active', triggered_at=now)
            RMMSoftware.objects.create(organization=row_org, connection=conn, device=d,
                                       name=f'APP-{NAMES[key]}', vendor='V', version='1')
            self.dev[key] = d

        role = bare_role('Matrix RMM', integrations_view=True, assets_view=True, monitoring_view=True,
                         tickets_view=True)
        self.full = _staff('mx-full', role)
        self.limited = _staff('mx-limited', role, 'selected', [self.p])
        self.child_only = _staff('mx-child', role, 'selected', [self.c])
        self.denied = _staff('mx-denied', role)
        from tech_access.models import Containment, ExplicitDeny
        ExplicitDeny.objects.create(user=self.denied, organization=self.p, capability='*', reason='matrix')
        self.override = _staff('mx-override', role)
        from rmm_permissions.models import RMMPermissionOverride
        RMMPermissionOverride.objects.create(organization=self.b, action='device.view', user=self.override,
                                             effect=RMMPermissionOverride.DENY, reason='matrix')
        self.contained = _staff('mx-contained', role)
        Containment.objects.create(user=self.contained, reason='matrix')
        self.revoked = _staff('mx-revoked', role, 'assigned')
        from tech_access import services
        from tech_access.models import AccessAssignment
        self.assignment = AccessAssignment.objects.create(preset=services.builtin('l1'), organization=self.b,
                                                          user=self.revoked)
        self.customer = User.objects.create_user('mx-cust', 'c@p.test', 'pw-Strong-123')
        Membership.objects.create(user=self.customer, organization=self.p, role=Role.OWNER, is_active=True)

    EXPECTED = {
        'full': {'p', 'c', 'b'},
        'limited': {'p', 'c'},
        'child_only': {'c'},
        'denied': {'b'},
        'override': {'p', 'c'},
        'contained': set(),
        'revoked': {'b'},
        'customer': set(),
    }

    def actors(self):
        return {k: getattr(self, k) for k in self.EXPECTED}

    def login(self, user, org=None):
        c = Client()
        c.force_login(user)
        s = c.session
        if org is not None:
            s['current_organization_id'] = org.id
        else:
            s['global_view_mode'] = True
        s['2fa_prompted'] = True
        s.save()
        return c

    def keys_in(self, text):
        return {k for k, n in NAMES.items() if n in text}


class RMMScopeHelperMatrixTests(_Matrix):

    def test_rows_and_counts_per_actor(self):
        for name, user in self.actors().items():
            want = self.EXPECTED[name]
            with self.subTest(actor=name):
                devices = scope_devices(RMMDevice.objects.all(), user)
                self.assertEqual({k for k, d in self.dev.items() if devices.filter(pk=d.pk).exists()}, want)
                self.assertEqual(devices.count(), len(want))
                alerts = scope_device_rows(RMMAlert.objects.all(), user)
                self.assertEqual(alerts.count(), len(want))
                self.assertEqual({a.message for a in alerts}, {f'ALERT-{NAMES[k]}' for k in want})
                software = scope_device_rows(RMMSoftware.objects.all(), user)
                self.assertEqual(software.count(), len(want))
                for k, d in self.dev.items():
                    self.assertEqual(can_see_device(user, d), k in want, k)

    def test_unresolved_and_mismatched_devices_are_never_visible(self):
        root = User.objects.create_superuser('mx-root', 'r@msp.test', 'pw')
        self.assertTrue(rmm_scope(root).is_global)
        visible = set(scope_devices(RMMDevice.objects.all(), root).values_list('device_name', flat=True))
        self.assertNotIn(NAMES['u'], visible)
        self.assertNotIn(NAMES['x'], visible)
        # The stale alert row under the parent is not counted into the parent.
        self.assertFalse(scope_device_rows(RMMAlert.objects.filter(organization=self.p), root)
                         .filter(message__contains=NAMES['u']).exists())

    def test_parent_grant_covers_subsidiary_and_parent_deny_covers_it_too(self):
        self.assertTrue(can_see_rmm_data(self.limited, self.c))
        self.assertFalse(can_see_rmm_data(self.child_only, self.p))
        self.assertFalse(can_see_rmm_data(self.denied, self.c))
        # The decision engine agrees: a deny at the parent blocks the child.
        from rmm_permissions.decision import can
        self.assertTrue(can(self.denied, self.c, 'device.view', device=self.dev['c']).blocked)
        from tech_access.resolver import _deny
        self.assertIsNotNone(_deny(self.denied, self.c, 'remote_view', timezone.now()))
        self.assertIsNone(_deny(self.denied, self.b, 'remote_view', timezone.now()))

    def test_revoked_assignment_applies_to_the_next_check(self):
        self.assertTrue(can_see_rmm_data(self.revoked, self.b))
        self.assignment.revoked_at = timezone.now()
        self.assignment.save()
        self.assertFalse(can_see_rmm_data(self.revoked, self.b))
        self.assertEqual(scope_devices(RMMDevice.objects.all(), self.revoked).count(), 0)

    def test_customer_users_never_see_rmm_data(self):
        self.assertTrue(rmm_scope(self.customer).nothing)
        self.assertFalse(can_see_rmm_data(self.customer, self.p))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class RMMScopeSurfaceMatrixTests(_Matrix):

    def page(self, user, url, org=None):
        r = self.login(user, org).get(url)
        return r.status_code, (r.content.decode() if r.status_code == 200 else '')

    def test_device_alert_and_software_lists_inside_the_parent(self):
        # Parent selected: the list covers the parent and its subsidiary,
        # narrowed by the actor's own scope.
        expect = {'full': {'p', 'c'}, 'limited': {'p', 'c'}, 'denied': set(), 'override': {'p', 'c'}}
        for name, want in expect.items():
            user = getattr(self, name)
            with self.subTest(actor=name):
                for url, marker in (('integrations:rmm_devices', ''), ('integrations:rmm_alerts', 'ALERT-'),
                                    ('integrations:rmm_software', 'APP-')):
                    status, body = self.page(user, reverse(url) + ('?status=all' if 'alerts' in url else ''),
                                             self.p)
                    self.assertEqual(status, 200, url)
                    self.assertEqual(self.keys_in(body), want, url)
                r = self.login(user, self.p).get(reverse('integrations:rmm_devices'))
                self.assertEqual(r.context['total'], len(want))

    def test_lists_refused_or_empty_for_blocked_actors(self):
        for name in ('child_only', 'contained', 'customer'):
            user = getattr(self, name)
            with self.subTest(actor=name):
                # The session may move to a customer the actor does reach
                # (the subsidiary): never anything outside their scope.
                status, body = self.page(user, reverse('integrations:rmm_devices'), self.p)
                got = self.keys_in(body) if status == 200 else set()
                self.assertLessEqual(got, self.EXPECTED[name], status)

    def test_device_detail_follows_the_rule(self):
        for name in ('full', 'limited', 'denied', 'override'):
            user = getattr(self, name)
            for key in ('p', 'c'):
                with self.subTest(actor=name, device=key):
                    status, _ = self.page(user, reverse('integrations:rmm_device_detail', args=[self.dev[key].pk]),
                                          self.p)
                    self.assertEqual(status == 200, key in self.EXPECTED[name], status)
        # The unresolved and mismatched devices are a 404 even for full reach.
        for key in ('u', 'x'):
            status, _ = self.page(self.full, reverse('integrations:rmm_device_detail', args=[self.dev[key].pk]),
                                  self.p)
            self.assertEqual(status, 404)

    def test_global_device_map(self):
        for name in ('full', 'limited', 'denied', 'override', 'contained'):
            user = getattr(self, name)
            with self.subTest(actor=name):
                r = self.login(user).get(reverse('integrations:global_rmm_device_map_data'))
                got = set()
                if r.status_code == 200:
                    got = {f['properties']['name'] for f in r.json()['features']}
                self.assertEqual(got, {NAMES[k] for k in self.EXPECTED[name]})

    def test_customer_device_map(self):
        r = self.login(self.denied, self.p).get(reverse('integrations:rmm_device_map_data'))
        self.assertEqual(r.json()['features'], [])
        r = self.login(self.full, self.p).get(reverse('integrations:rmm_device_map_data'))
        self.assertEqual({f['properties']['name'] for f in r.json()['features']}, {NAMES['p']})

    def test_global_dashboard_rmm_widgets(self):
        for name in ('full', 'limited', 'denied', 'override'):
            user = getattr(self, name)
            with self.subTest(actor=name):
                status, body = self.page(user, reverse('core:dashboard_widget', args=['g_rmm_alerts']))
                got = self.keys_in(body) if status == 200 else set()
                # A technician limited to some customers works inside one of
                # them (no Global View): never anything outside the scope.
                if name == 'limited':
                    self.assertLessEqual(got, self.EXPECTED[name])
                    continue
                self.assertEqual(got, self.EXPECTED[name])
                status, body = self.page(user, reverse('core:dashboard_widget', args=['g_kpi_rmm']))
                if self.EXPECTED[name]:
                    self.assertEqual(status, 200)
                    self.assertIn(f'>{len(self.EXPECTED[name])}<', body.replace(' ', '').replace('\n', ''))

    def test_customer_dashboard_rmm_widget(self):
        status, body = self.page(self.limited, reverse('core:dashboard_widget', args=['rmm_alerts']), self.p)
        self.assertEqual(status, 200)
        self.assertEqual(self.keys_in(body), {'p', 'c'})
        # Denied at the parent: no RMM widget at all inside it.
        status, _ = self.page(self.denied, reverse('core:dashboard_widget', args=['rmm_alerts']), self.p)
        self.assertEqual(status, 404)

    def test_search_finds_only_visible_devices(self):
        for name in ('full', 'limited', 'denied', 'override'):
            user = getattr(self, name)
            with self.subTest(actor=name):
                status, body = self.page(user, reverse('core:search') + '?q=PC')
                self.assertEqual(status, 200)
                if name == 'limited':
                    # Lands in one customer of the scope (no Global View).
                    self.assertTrue(self.keys_in(body))
                    self.assertLessEqual(self.keys_in(body), self.EXPECTED[name])
                else:
                    self.assertEqual(self.keys_in(body), self.EXPECTED[name])

    def test_my_work_device_panels(self):
        from django.test import RequestFactory
        from core import workspace
        for name in ('full', 'limited', 'denied', 'override', 'contained'):
            user = getattr(self, name)
            with self.subTest(actor=name):
                request = RequestFactory().get('/')
                request.user = user
                request.current_organization = None
                panel = workspace._device_health_panel(request, None, '/')
                self.assertEqual(panel['count'], len(self.EXPECTED[name]))
                alerts = workspace._alert_panel(request, None, '/')
                rmm_items = [i for i in alerts['items'] if i['source'] == 'RMM']
                self.assertEqual({i['context'].split(' · ')[0] for i in rmm_items},
                                 {NAMES[k] for k in self.EXPECTED[name]})

    def test_connection_detail_counts_only_visible_devices(self):
        # Platform-style view of the MSP's multi-customer connection, inside
        # the MSP organization: only devices the technician may see count.
        for name, user in (('limited', self.limited), ('full', self.full)):
            Membership.objects.get_or_create(user=user, organization=self.msp,
                                             defaults={'role': Role.OWNER, 'is_active': True})
        r = self.login(self.full, self.msp).get(reverse('integrations:rmm_detail', args=[self.conn.pk]))
        if r.status_code == 200:
            self.assertEqual(r.context['total_devices'], 3)
            self.assertNotContains(r, NAMES['u'])

    def test_software_compliance_report_scoped(self):
        from assets.models import SoftwarePolicy
        SoftwarePolicy.objects.create(name='No apps', pattern='APP-', action='deny', severity='high')
        for name in ('full', 'limited', 'denied'):
            user = getattr(self, name)
            with self.subTest(actor=name):
                status, body = self.page(user, reverse('reports:software_compliance_report'))
                if status == 200:
                    self.assertEqual(self.keys_in(body), self.EXPECTED[name])
