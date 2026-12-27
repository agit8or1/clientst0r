"""109.1-109.3 / 106.4: tenant inventory with history, reports, and approved
provisioning proposals against a MOCKED Microsoft Graph (FakeGraph below).

No authorized test tenant was used: every Graph call in these tests goes to
FakeGraph, which patches `requests` and records each call. Live tenant
verification is pending."""
import json
import re
from unittest import mock
from urllib.parse import parse_qs, unquote, urlsplit

import requests
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditLog
from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE, _setup_seed
from rmm_permissions import approvals
from rmm_permissions.models import RMMApproval
from tech_access import protected

from .m365_tenant import proposals as props
from .m365_tenant import reports
from .m365_tenant.sync import TenantInventoryError, sync_tenant
from .models import M365AdminProposal as P
from .models import M365AdminStep as S
from .models import M365Connection, M365TenantChange, M365TenantGroup, M365TenantUser

AVAILABLE = mock.patch('tech_access.resolver.unavailable_reason', return_value='')
SKU_E3 = '05e9a617-0261-4cee-bb44-138d3ef5d965'
SKU_BP = 'f245ecc8-75af-4f8e-b61f-27d8114de5f3'


class FakeResponse:
    def __init__(self, status=200, data=None):
        self.status_code = status
        self._data = data
        self.content = b'' if data is None else json.dumps(data).encode()
        self.headers = {'Content-Type': 'application/json'}

    def json(self):
        if self._data is None:
            raise ValueError('no body')
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(f'HTTP {self.status_code}', response=self)


def _https_authority(url):
    try:
        parts = urlsplit(url)
    except ValueError:
        return ''
    return parts.netloc.lower() if parts.scheme == 'https' else ''


class FakeGraph:
    """An in-memory tenant answering the Graph calls Clientst0r makes."""

    def __init__(self):
        self.calls = []
        self.users = {}
        self.groups = {}
        self.members = {}            # group id -> set(user ids)
        self.forbidden = set()       # path prefixes answering 403
        self.fail_once = {}          # (method, regex) -> status
        self.devices = {}
        self.ca = [{'id': 'ca1', 'displayName': 'Require MFA', 'state': 'enabled', 'modifiedDateTime': '2026-01-01'}]
        self.security_defaults = False
        self.score = 40.0
        self.mailbox_ready = set()
        self.ignore_device_actions = False
        self.next_id = 100

    # -- fixtures --------------------------------------------------------------
    def add_user(self, upn, uid=None, user_type='Member', enabled=True, skus=(), last_sign_in=None):
        uid = uid or f'u-{len(self.users) + 1}'
        self.users[uid] = {'id': uid, 'userPrincipalName': upn, 'displayName': upn.split('@')[0].title(),
                           'mail': upn, 'userType': user_type, 'accountEnabled': enabled,
                           'assignedLicenses': [{'skuId': s} for s in skus], 'createdDateTime': '2025-01-01T00:00:00Z',
                           'signInActivity': {'lastSignInDateTime': last_sign_in},
                           'signInSessionsValidFromDateTime': '2026-01-01T00:00:00Z'}
        return uid

    def add_group(self, gid, name, dynamic=False):
        self.groups[gid] = {'id': gid, 'displayName': name, 'groupTypes': ['DynamicMembership'] if dynamic else [],
                            'securityEnabled': True, 'mailEnabled': False, 'resourceProvisioningOptions': []}
        self.members.setdefault(gid, set())

    # -- transport -----------------------------------------------------------------
    @property
    def tenant_calls(self):
        return [c for c in self.calls
                if _https_authority(c[1]) in ('graph.microsoft.com', 'login.microsoftonline.com')]

    @property
    def token_calls(self):
        return [c for c in self.calls if _https_authority(c[1]) == 'login.microsoftonline.com']

    @property
    def writes(self):
        return [c for c in self.calls if c[0] in ('POST', 'PATCH', 'DELETE')
                and _https_authority(c[1]) == 'graph.microsoft.com']

    def start(self, test):
        p = mock.patch.multiple(requests, get=mock.DEFAULT, post=mock.DEFAULT, request=mock.DEFAULT)
        mocks = p.start()
        test.addCleanup(p.stop)
        mocks['get'].side_effect = lambda url, **kw: self.handle('GET', url, kw)
        mocks['post'].side_effect = lambda url, **kw: self.handle('POST', url, kw)
        mocks['request'].side_effect = lambda method, url, **kw: self.handle(method, url, kw)
        return self

    def handle(self, method, url, kw):
        self.calls.append((method, url, kw.get('json'), (kw.get('data') or {}).get('client_id')))
        authority = _https_authority(url)
        if authority == 'login.microsoftonline.com':
            return FakeResponse(200, {'access_token': 'header.' + 'e30' + '.sig'})
        if authority != 'graph.microsoft.com':
            raise AssertionError('Unexpected Graph test origin')
        parts = urlsplit(url)
        path = unquote(parts.path.replace('/v1.0', '', 1))
        params = dict(kw.get('params') or {})
        params.update({k: v[0] for k, v in parse_qs(parts.query).items()})
        return self.refusal(method, path, params) or self.route(method, path, params, kw.get('json'))

    def refusal(self, method, path, params):
        """A configured 403 (missing permission) or one-off failure."""
        sign_in = 'signInActivity' in params.get('$select', '')
        if any(path.startswith(p) and (p != '/users' or sign_in) for p in self.forbidden):
            return FakeResponse(403, {'error': {'code': 'Authorization_RequestDenied'}})
        hit = next(((m, rx) for (m, rx) in self.fail_once if m == method and re.search(rx, path)), None)
        if hit is None:
            return None
        return FakeResponse(self.fail_once.pop(hit), {'error': {'code': 'ServiceUnavailable', 'message': 'later'}})

    def _user(self, ref):
        if ref in self.users:
            return self.users[ref]
        return next((u for u in self.users.values() if u['userPrincipalName'].lower() == ref.lower()), None)

    def route(self, method, path, params, body):
        m = re.match(r'^/users/([^/]+)(/.*)?$', path)
        if m:
            return self.user_route(method, m.group(1), m.group(2) or '', body)
        if path == '/users':
            return self.list_users(params) if method == 'GET' else self.create(body)
        m = re.match(r'^/groups/([^/]+)/members(/\$ref|/([^/]+)/\$ref)?$', path)
        if m:
            return self.member_route(method, m.group(1), m.group(3), body)
        m = re.match(r'^/deviceManagement/managedDevices/([^/]+)(/(\w+))?$', path)
        if m:
            return self.device_route(method, m.group(1), m.group(3))
        return self.read_route(path)

    def list_users(self, params):
        keep = 'signInActivity' in params.get('$select', '')
        rows = [{k: v for k, v in u.items() if keep or k != 'signInActivity'} for u in self.users.values()]
        return FakeResponse(200, {'value': rows})

    def create(self, body):
        if self._user(body['userPrincipalName']):
            return FakeResponse(400, {'error': {'code': 'Request_BadRequest', 'message': 'already exists'}})
        uid = f'new-{self.next_id}'
        self.next_id += 1
        self.add_user(body['userPrincipalName'], uid=uid)
        self.users[uid]['usageLocation'] = body.get('usageLocation')
        return FakeResponse(201, {'id': uid})

    def read_route(self, path):
        static = {
            '/groups': lambda: {'value': list(self.groups.values())},
            '/subscribedSkus': lambda: {'value': [
                {'skuId': SKU_E3, 'skuPartNumber': 'ENTERPRISEPACK', 'consumedUnits': 1,
                 'prepaidUnits': {'enabled': 10}, 'capabilityStatus': 'Enabled'},
                {'skuId': SKU_BP, 'skuPartNumber': 'SPB', 'consumedUnits': 0, 'prepaidUnits': {'enabled': 5},
                 'capabilityStatus': 'Enabled'}]},
            '/reports/authenticationMethods/userRegistrationDetails': lambda: {'value': [
                {'id': uid, 'isMfaRegistered': i % 2 == 0, 'methodsRegistered': ['microsoftAuthenticatorPush'],
                 'isAdmin': False} for i, uid in enumerate(self.users)]},
            '/identity/conditionalAccess/policies': lambda: {'value': self.ca},
            '/policies/identitySecurityDefaultsEnforcementPolicy': lambda: {'isEnabled': self.security_defaults},
            '/security/secureScores': lambda: {'value': [{'currentScore': self.score, 'maxScore': 100,
                                                          'createdDateTime': '2026-12-01'}]},
            '/admin/serviceAnnouncement/issues': lambda: {'value': [
                {'id': 'EX1', 'title': 'Mail delays', 'service': 'Exchange Online', 'status': 'serviceDegradation',
                 'classification': 'incident'}]},
            '/admin/serviceAnnouncement/healthOverviews': lambda: {'value': [
                {'id': 'Exchange', 'service': 'Exchange Online', 'status': 'serviceDegradation'},
                {'id': 'Teams', 'service': 'Microsoft Teams', 'status': 'serviceOperational'}]},
        }
        if path in static:
            return FakeResponse(200, static[path]())
        return FakeResponse(404, {'error': {'code': 'NotFound'}})

    def user_route(self, method, ref, rest, body):
        u = self._user(ref)
        if u is None:
            return FakeResponse(404, {'error': {'code': 'Request_ResourceNotFound'}})
        handler = {('GET', ''): lambda: FakeResponse(200, dict(u)),
                   ('PATCH', ''): lambda: self.patch_user(u, body),
                   ('POST', '/assignLicense'): lambda: self.assign(u, body),
                   ('POST', '/revokeSignInSessions'): lambda: self.revoke(u),
                   ('GET', '/memberOf'): lambda: FakeResponse(200, {'value': [
                       {'id': g} for g, ms in self.members.items() if u['id'] in ms]}),
                   ('GET', '/mailboxSettings'): lambda: (
                       FakeResponse(200, {'timeZone': 'UTC'}) if u['id'] in self.mailbox_ready else
                       FakeResponse(404, {'error': {'code': 'MailboxNotEnabledForRESTAPI'}}))}.get((method, rest))
        return handler() if handler else FakeResponse(404, {'error': {'code': 'NotFound'}})

    @staticmethod
    def patch_user(u, body):
        u.update({k: v for k, v in body.items() if k == 'accountEnabled'})
        return FakeResponse(204)

    @staticmethod
    def assign(u, body):
        have = {lic['skuId'] for lic in u['assignedLicenses']} | {lic['skuId'] for lic in body['addLicenses']}
        u['assignedLicenses'] = [{'skuId': s} for s in sorted(have - set(body['removeLicenses']))]
        return FakeResponse(200, {'id': u['id']})

    @staticmethod
    def revoke(u):
        u['signInSessionsValidFromDateTime'] = timezone.now().isoformat()
        return FakeResponse(200, {'value': True})

    def member_route(self, method, gid, uid, body):
        if gid not in self.members:
            return FakeResponse(404, {'error': {'code': 'NotFound'}})
        if method == 'GET':
            return FakeResponse(200, {'value': [
                {'@odata.type': '#microsoft.graph.user', 'id': m,
                 'userPrincipalName': self.users[m]['userPrincipalName']} for m in sorted(self.members[gid])]})
        if method == 'POST':
            new = body['@odata.id'].rsplit('/', 1)[-1]
            if new in self.members[gid]:
                return FakeResponse(400, {'error': {'code': 'Request_BadRequest',
                                                    'message': 'One or more added object references already exist'}})
            self.members[gid].add(new)
            return FakeResponse(204)
        self.members[gid].discard(uid)
        return FakeResponse(204)

    def device_route(self, method, did, action):
        d = self.devices.setdefault(did, {'id': did, 'managementState': 'managed', 'deviceActionResults': []})
        if method == 'POST':
            if self.ignore_device_actions:
                return FakeResponse(204)
            d['deviceActionResults'].append({'actionName': action, 'actionState': 'pending',
                                             'startDateTime': '2026-12-24T10:00:00Z'})
            return FakeResponse(204)
        return FakeResponse(200, d)


class GraphOriginTests(SimpleTestCase):
    def test_rejects_impostors_without_counting_them_as_tenant_calls(self):
        fake = FakeGraph()
        for url in ('https://login.microsoftonline.com.example.org/token',
                    'https://login.microsoftonline.com@example.org/token',
                    'https://example.org/graph.microsoft.com/users',
                    'https://example.org/?next=login.microsoftonline.com',
                    'http://graph.microsoft.com/v1.0/users',
                    'https://graph.microsoft.com:8443/v1.0/users'):
            with self.subTest(url=url), self.assertRaises(AssertionError):
                fake.handle('POST', url, {})
        self.assertEqual(len(fake.calls), 6)
        self.assertFalse(fake.tenant_calls)
        self.assertFalse(fake.writes)
        self.assertFalse(fake.token_calls)

    def test_token_and_graph_routes_are_distinct(self):
        fake = FakeGraph()
        login = 'https://LOGIN.microsoftonline.com/tenant/token'
        self.assertIn('access_token', fake.handle('POST', login, {}).json())
        graph = 'https://graph.microsoft.com/v1.0/users?name=login.microsoftonline.com'
        self.assertEqual(fake.handle('GET', graph, {}).json()['value'], [])
        self.assertEqual(fake.token_calls, fake.calls[:1])
        self.assertEqual(fake.tenant_calls, fake.calls)
        self.assertFalse(fake.writes)


# -- fixtures -------------------------------------------------------------------------

class _Req:
    def __init__(self, user):
        self.user, self.session, self.META, self.path = user, {}, {}, '/test'


def fresh(user):
    r = _Req(user)
    assert protected.reauthenticate(r, 'pw-' + user.username) == ''
    return r


def make_m365(org, name='Tenant', admin=True):
    conn = M365Connection(organization=org, name=name, tenant_id=f'tenant-{name}')
    conn.set_credentials({'client_id': 'read-app', 'client_secret': 'read-secret'})
    if admin:
        conn.set_admin_credentials({'client_id': 'admin-app', 'client_secret': 'admin-secret',
                                    'tenant_id': conn.tenant_id})
        conn.admin_enabled = True
    conn.default_usage_location = 'US'
    conn.save()
    return conn


def make_ticket(org, subject='Onboard'):
    from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
    return Ticket.objects.create(organization=org, subject=subject, queue=Queue.objects.first(),
                                 priority=TicketPriority.objects.first(), status=TicketStatus.objects.first(),
                                 ticket_type=TicketType.objects.first())


def l3(name, orgs, tier='l3'):
    from mdm.tests_policy_assignment import l3 as make
    u = make(name, orgs, tier=tier)
    role = u.profile.global_role_template
    if not role.tickets_edit:
        role.tickets_edit = True     # test DB only
        role.save()
    return u


class _Base(TestCase):
    def setUp(self):
        from backup_monitoring.tests import seed_psa
        _setup_seed()
        seed_psa()
        AVAILABLE.start()
        self.addCleanup(AVAILABLE.stop)
        self.a = Organization.objects.create(name='Acme M365', slug='acme-m365')
        self.b = Organization.objects.create(name='Birch M365', slug='birch-m365')
        self.conn = make_m365(self.a, 'Acme')
        self.conn_b = make_m365(self.b, 'Birch')
        self.g = FakeGraph().start(self)
        self.g.add_user('ann@acme.example', uid='u-ann', skus=[SKU_E3], last_sign_in='2026-12-20T10:00:00Z')
        self.g.add_user('old@acme.example', uid='u-old', last_sign_in='2025-01-01T10:00:00Z')
        self.g.add_user('off@acme.example', uid='u-off', enabled=False, skus=[SKU_E3])
        self.g.add_user('guest_x#EXT#@acme.example', uid='u-guest', user_type='Guest')
        self.g.add_group('g-sales', 'Sales')
        self.g.add_group('g-all', 'All staff (dynamic)', dynamic=True)
        self.g.members['g-sales'].add('u-ann')


# -- 109.1 / 109.2 -----------------------------------------------------------------------

class TenantInventoryTests(_Base):

    def test_sync_builds_structured_rows_with_history_and_drift(self):
        snap = sync_tenant(self.conn)
        self.assertEqual(snap.status, 'ok')
        self.assertEqual(M365TenantUser.objects.filter(connection=self.conn).count(), 4)
        ann = M365TenantUser.objects.get(object_id='u-ann')
        self.assertEqual(ann.organization, self.a)
        self.assertTrue(ann.sign_in_known)
        self.assertEqual(ann.assigned_sku_ids, [SKU_E3])
        self.assertIsNotNone(ann.mfa_registered)
        self.assertTrue(M365TenantUser.objects.get(object_id='u-guest').is_guest)
        sales = M365TenantGroup.objects.get(object_id='g-sales')
        self.assertEqual([m.user_id for m in sales.memberships.all()], [ann.pk])
        self.assertFalse(M365TenantChange.objects.exists())      # first read is the baseline
        # Licences live in licensing, linked by SKU id.
        from licensing.models import LicenseSubscription
        self.assertTrue(LicenseSubscription.objects.filter(organization=self.a, vendor_subscription_id=SKU_E3).exists())
        # Second read: a user removed, one changed, a CA policy added, score and defaults moved.
        del self.g.users['u-old']
        self.g.users['u-ann']['accountEnabled'] = False
        self.g.ca.append({'id': 'ca2', 'displayName': 'Block legacy', 'state': 'enabledForReportingButNotEnforced'})
        self.g.score, self.g.security_defaults = 47.5, True
        snap2 = sync_tenant(self.conn)
        ch = {(c.kind, c.change, c.object_id) for c in snap2.changes.all()}
        self.assertIn(('user', 'removed', 'u-old'), ch)
        self.assertIn(('user', 'changed', 'u-ann'), ch)
        self.assertIn(('ca_policy', 'added', 'ca2'), ch)
        self.assertIn(('security_defaults', 'changed', 'securityDefaults'), ch)
        self.assertIn(('secure_score', 'changed', 'secureScore'), ch)
        self.assertEqual(M365TenantChange.objects.get(object_id='u-ann').fields['account_enabled'], [True, False])
        self.assertIsNotNone(M365TenantUser.objects.get(object_id='u-old').removed_at)
        sec = reports.security_report(self.conn, snap2)
        self.assertEqual(sec['score_delta'], 7.5)
        self.assertTrue(AuditLog.objects.filter(object_type='integrations.M365TenantSnapshot').exists())

    def test_missing_permission_degrades_and_keeps_last_good_data(self):
        sync_tenant(self.conn)
        self.g.forbidden |= {'/groups', '/reports/authenticationMethods', '/admin/serviceAnnouncement'}
        self.g.forbidden.add('/users')     # only the signInActivity read is refused
        snap = sync_tenant(self.conn)
        self.assertEqual(snap.status, 'partial')
        self.assertEqual(snap.section('users')['state'], 'ok')
        self.assertIn('AuditLog.Read.All', snap.section('sign_in')['detail'])
        self.assertIn('permission Group.Read.All missing', snap.section('groups')['detail'])
        self.assertIn('ServiceHealth.Read.All', snap.section('service_health')['detail'])
        # Last good data kept, not replaced by an empty list.
        self.assertTrue(M365TenantGroup.objects.filter(object_id='g-sales', removed_at__isnull=True).exists())
        self.assertEqual(snap.service_health['issues'][0]['id'], 'EX1')
        f = reports.freshness(snap, 'groups')
        self.assertEqual(f['state'], 'unavailable')
        self.assertIsNotNone(f['read_at'])            # shown as the last good read, not as current

    def test_stale_data_is_never_shown_as_current(self):
        snap = sync_tenant(self.conn)
        later = timezone.now() + timezone.timedelta(hours=reports.STALE_HOURS + 1)
        self.assertFalse(reports.freshness(snap, 'users')['stale'])
        self.assertTrue(reports.freshness(snap, 'users', now=later)['stale'])
        self.assertTrue(reports.freshness(None, 'users')['stale'])

    def test_dormant_disabled_mfa_and_health_reports(self):
        snap = sync_tenant(self.conn)
        dormant, _never, disabled = reports.dormant_report(self.conn)
        self.assertEqual([u.object_id for u in dormant], ['u-old'])
        self.assertEqual([u.object_id for u in disabled], ['u-off'])
        self.assertEqual(reports.health_report(snap)['issues'][0]['title'], 'Mail delays')
        self.assertEqual(len(reports.health_report(snap)['degraded']), 1)
        mfa = reports.mfa_report(self.conn)
        self.assertEqual(mfa['unknown'], 0)

    def test_platform_owned_connection_is_refused(self):
        conn = make_m365(None, 'Platform')
        with self.assertRaises(TenantInventoryError):
            sync_tenant(conn)

    def test_paging_link_to_another_host_is_refused_before_the_token_is_sent(self):
        from integrations.providers.m365 import GraphPagingError, M365Provider
        p = M365Provider('t', 'c', 's')
        page = {'value': [{'id': 1}], '@odata.nextLink': 'https://evil.example/v1.0/users?$skip=1'}
        with mock.patch.object(M365Provider, '_get', side_effect=[page]) as g, \
                self.assertRaises(GraphPagingError):
            p.get_pages_checked('/users')
        self.assertEqual(g.call_count, 1)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class TenantViewIsolationTests(_Base):

    def _client(self, user):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        return c

    def test_report_is_customer_scoped(self):
        from django.contrib.auth import get_user_model
        sync_tenant(self.conn)
        admin = get_user_model().objects.create_superuser('m365-admin', 'a@x.example', 'pw-m365-admin')
        c = self._client(admin)
        r = c.get(reverse('integrations:m365_tenant', args=[self.conn.pk]) + '?tab=users')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'ann@acme.example')
        for tab, _ in reports.TABS:
            self.assertEqual(c.get(reverse('integrations:m365_tenant', args=[self.conn.pk]) + f'?tab={tab}')
                             .status_code, 200)
        # A technician scoped to the other customer reaches neither the report nor a proposal of it.
        from mdm.tests import make_staff
        tech_b = make_staff('m365-tech-b', scope_orgs=[self.b], integrations_view=True, integrations_sync=True)
        cb = self._client(tech_b)
        self.assertEqual(cb.get(reverse('integrations:m365_tenant', args=[self.conn.pk])).status_code, 404)
        calls = len(self.g.calls)
        self.assertIn(cb.post(reverse('integrations:m365_tenant_sync', args=[self.conn.pk])).status_code, (403, 404))
        self.assertEqual(len(self.g.calls), calls)
        self.assertEqual(cb.get(reverse('integrations:m365_tenant', args=[self.conn_b.pk])).status_code, 200)
        req = l3('m365-iso-req', [self.a])
        ticket = make_ticket(self.a)
        data = {'upn': 'iso@acme.example', 'display_name': 'Iso'}
        p = props.preview(req, ticket, self.conn, 'onboard', data)
        prop = props.submit(_Req(req), ticket, self.conn, 'onboard', data, 'why', p['digest'])
        self.assertEqual(cb.get(reverse('integrations:m365_proposal', args=[prop.pk])).status_code, 404)
        self.assertEqual(cb.post(reverse('integrations:m365_proposal_action', args=[prop.pk]),
                                 {'op': 'execute'}).status_code, 404)
        self.assertEqual(cb.get(reverse('integrations:m365_proposal_new', args=[ticket.ticket_number]))
                         .status_code, 404)
        self.assertFalse(M365TenantUser.objects.filter(organization=self.b).exists())
        # The requester's pages render.
        cr = self._client(req)
        self.assertEqual(cr.get(reverse('integrations:m365_proposal', args=[prop.pk])).status_code, 200)
        r = cr.get(reverse('integrations:m365_proposal_new', args=[ticket.ticket_number]))
        self.assertEqual(r.status_code, 200)
        r = cr.post(reverse('integrations:m365_proposal_new', args=[ticket.ticket_number]),
                    dict(data, connection=self.conn.pk, kind='onboard', step='preview'))
        self.assertContains(r, 'Record proposal')


# -- 109.3 -------------------------------------------------------------------------------

class ProposalTests(_Base):

    def setUp(self):
        super().setUp()
        sync_tenant(self.conn)
        self.calls_before = len(self.g.calls)
        self.req = l3('m365-req', [self.a])
        self.appr = l3('m365-appr', [self.a])
        self.ticket = make_ticket(self.a, 'New employee: Zoe')
        self.data = {'upn': 'zoe@acme.example', 'display_name': 'Zoe New', 'given_name': 'Zoe',
                     'surname': 'New', 'usage_location': 'US', 'sku_ids': [SKU_E3], 'group_ids': ['g-sales']}

    def _submit(self, data=None, ticket=None):
        data = data or self.data
        ticket = ticket or self.ticket
        p = props.preview(self.req, ticket, self.conn, 'onboard', data)
        self.assertTrue(p['ok'], p['errors'] or p['decision'].reason)
        return props.submit(_Req(self.req), ticket, self.conn, 'onboard', data, 'New starter', p['digest'])

    def _approve(self, prop):
        ok, msg = approvals.approve(prop.approval, fresh(self.appr))
        self.assertTrue(ok, msg)
        prop.refresh_from_db()

    def test_create_and_preview_onboarding_makes_no_tenant_call(self):
        p = props.preview(self.req, self.ticket, self.conn, 'onboard', self.data)
        self.assertTrue(p['ok'])
        self.assertEqual([s[0] for s in p['steps']],
                         ['create_user', 'assign_licences', 'add_groups', 'mailbox_status', 'device_note'])
        prop = self._submit()
        self.assertEqual(prop.status, P.PENDING_APPROVAL)
        self.assertEqual(prop.approval.digest, prop.digest)
        self.assertEqual(prop.approval.action, 'identity.administer')
        self.assertEqual(len(self.g.calls), self.calls_before)          # no Graph call at all
        self.assertTrue(prop.ticket.comments.filter(body__contains='waiting for a second').exists())

    def test_preview_refuses_another_customers_groups_and_skus(self):
        M365TenantGroup.objects.create(organization=self.b, connection=self.conn_b, object_id='g-birch',
                                       display_name='Birch secret')
        p = props.preview(self.req, self.ticket, self.conn, 'onboard',
                          dict(self.data, group_ids=['g-birch', 'g-all'], sku_ids=['not-a-sku']))
        self.assertFalse(p['ok'])
        self.assertEqual(len(p['errors']), 3)
        with self.assertRaises(props.ProposalError):       # a connection of another customer
            props.preview(self.req, self.ticket, self.conn_b, 'onboard', self.data)

    def test_approve_and_execute_creates_exactly_one_account(self):
        prop = self._submit()
        with self.assertRaises(props.ProposalError):
            props.execute(fresh(self.req), prop)                   # not approved yet
        self.assertFalse(approvals.approve(prop.approval, fresh(self.req))[0])   # never self-approved
        self._approve(prop)
        self.g.mailbox_ready.add('new-100')
        prop = props.execute(fresh(self.req), prop)
        self.assertEqual(prop.status, P.COMPLETED, [(s.key, s.result_message) for s in prop.steps.all()])
        created = [c for c in self.g.writes if c[1].endswith('/v1.0/users') and c[0] == 'POST']
        self.assertEqual(len(created), 1)
        zoe = self.g._user('zoe@acme.example')
        self.assertEqual([lic['skuId'] for lic in zoe['assignedLicenses']], [SKU_E3])
        self.assertIn(zoe['id'], self.g.members['g-sales'])
        self.assertEqual(zoe['usageLocation'], 'US')
        self.assertEqual(prop.target_object_id, zoe['id'])
        self.assertTrue(all(s.status in S.FINAL for s in prop.steps.all()))
        self.assertEqual(prop.steps.get(key='create_user').provider_confirmation['userPrincipalName'],
                         'zoe@acme.example')
        # Writes used the administrative app, never the read app.
        token_clients = {c[3] for c in self.g.token_calls}
        self.assertIn('admin-app', token_clients)
        self.assertEqual(RMMApproval.objects.get(pk=prop.approval_id).status, RMMApproval.CONSUMED)
        # The temporary password is in the vault, never in the audit log or the ticket.
        from vault.models import Password
        entry = Password.objects.get(organization=self.a, username='zoe@acme.example')
        secret = entry.get_password()
        self.assertFalse(AuditLog.objects.filter(description__contains=secret).exists())
        self.assertFalse(self.ticket.comments.filter(body__contains=secret).exists())
        self.assertTrue(self.ticket.comments.filter(body__contains='executed by').exists())

    def test_unauthorized_requests_are_rejected_without_any_graph_call(self):
        prop = self._submit()
        self._approve(prop)
        before = len(self.g.calls)
        with self.assertRaises(props.ProposalError):
            props.execute(fresh(self.appr), prop)                  # not the requester
        with self.assertRaises(props.ProposalError):
            props.execute(_Req(self.req), prop)                    # no step-up
        l1 = l3('m365-l1', [self.a], tier='l1')
        p = props.preview(l1, self.ticket, self.conn, 'onboard', self.data)
        self.assertFalse(p['decision'].allowed)
        with self.assertRaises(props.ProposalError):
            props.submit(_Req(l1), self.ticket, self.conn, 'onboard', self.data, 'why', p['digest'])
        tech_b = l3('m365-b', [self.b])
        with self.assertRaises(props.ProposalError):
            props.submit(_Req(tech_b), self.ticket, self.conn, 'onboard', self.data, 'why', p['digest'])
        self.assertEqual(len(self.g.calls), before)
        self.assertEqual(RMMApproval.objects.get(pk=prop.approval_id).status, RMMApproval.APPROVED)

    def test_partial_provisioning_resumes_safely(self):
        prop = self._submit()
        self._approve(prop)
        self.g.fail_once[('POST', r'/assignLicense$')] = 503
        prop = props.execute(fresh(self.req), prop)
        self.assertEqual(prop.status, P.PARTIAL)
        steps = {s.key: s for s in prop.steps.all()}
        self.assertEqual(steps['create_user'].status, S.DONE)
        self.assertEqual(steps['assign_licences'].status, S.FAILED)
        self.assertEqual(steps['add_groups'].status, S.PENDING)       # stopped at the failure
        # Resume: same requester, fresh step-up, no new approval needed; no second user.
        self.g.mailbox_ready.add(prop.target_object_id)
        prop = props.execute(fresh(self.req), prop)
        self.assertEqual(prop.status, P.COMPLETED)
        self.assertEqual(sum(1 for c in self.g.writes if c[1].endswith('/v1.0/users')), 1)
        self.assertEqual(len([u for u in self.g.users.values() if u['userPrincipalName'] == 'zoe@acme.example']), 1)

    def test_repeated_request_creates_no_duplicate_user_or_licence(self):
        prop = self._submit()
        self._approve(prop)
        self.g.mailbox_ready.add('new-100')
        props.execute(fresh(self.req), prop)
        writes_after_first = len(self.g.writes)
        # The same onboarding requested again on a second ticket.
        prop2 = self._submit(ticket=make_ticket(self.a, 'New employee: Zoe (again)'))
        self._approve(prop2)
        prop2 = props.execute(fresh(self.req), prop2)
        self.assertEqual(prop2.status, P.COMPLETED)
        self.assertEqual(len(self.g.writes), writes_after_first)       # nothing written the second time
        zoe = self.g._user('zoe@acme.example')
        self.assertEqual([lic['skuId'] for lic in zoe['assignedLicenses']], [SKU_E3])

    def test_existing_user_not_created_by_clientst0r_is_never_adopted(self):
        prop = self._submit(dict(self.data, upn='ann@acme.example', group_ids=[], sku_ids=[]))
        self._approve(prop)
        prop = props.execute(fresh(self.req), prop)
        self.assertEqual(prop.status, P.PARTIAL)
        self.assertEqual(prop.steps.get(key='create_user').status, S.FAILED)
        self.assertFalse(self.g.writes)

    def test_offboarding_blocks_revokes_and_removes_with_read_back(self):
        ticket = make_ticket(self.a, 'Offboard: Ann')
        data = {'upn': 'ann@acme.example', 'mailbox': 'Convert to shared mailbox', 'device_action': 'none'}
        p = props.preview(self.req, ticket, self.conn, 'offboard', data)
        self.assertTrue(p['ok'], p['errors'])
        self.assertEqual(p['spec']['remove_group_ids'], ['g-sales'])
        prop = props.submit(_Req(self.req), ticket, self.conn, 'offboard', data, 'Leaver', p['digest'])
        self._approve(prop)
        prop = props.execute(fresh(self.req), prop)
        self.assertEqual(prop.status, P.COMPLETED, [(s.key, s.result_message) for s in prop.steps.all()])
        ann = self.g.users['u-ann']
        self.assertFalse(ann['accountEnabled'])
        self.assertEqual(ann['assignedLicenses'], [])
        self.assertNotIn('u-ann', self.g.members['g-sales'])
        self.assertEqual(prop.steps.get(key='mailbox_note').status, S.MANUAL)
        self.assertTrue(prop.steps.get(key='revoke_sessions').provider_confirmation)

    def test_execution_refused_when_administrative_access_is_off(self):
        prop = self._submit()
        self._approve(prop)
        self.conn.admin_enabled = False
        self.conn.save()
        prop.connection.refresh_from_db()
        before = len(self.g.calls)
        with self.assertRaises(props.ProposalError):
            props.execute(fresh(self.req), prop)
        self.assertEqual(len(self.g.calls), before)
        self.assertEqual(RMMApproval.objects.get(pk=prop.approval_id).status, RMMApproval.APPROVED)   # not spent
