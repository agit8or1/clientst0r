"""63.23 Policy assignment requests: preview of affected endpoints, customer
scope, second-person approval bound to the exact operation, hand-off (no
provider is verified, so nothing is sent), per-device results and audit."""
from unittest import mock

from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import RoleTemplate
from audit.models import AuditLog
from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE, _setup_seed
from rmm_permissions import approvals
from rmm_permissions.models import RMMApproval
from tech_access import protected
from tech_access.testing import grant, make_tech

from . import policy_assignment as pa
from .models import MdmDevice, PolicyAssignmentRequest as PAR, PolicyAssignmentTarget as PAT
from .tests import make_conn

AVAILABLE = mock.patch('tech_access.resolver.unavailable_reason', return_value='')


class _Req:
    def __init__(self, user):
        self.user, self.session, self.META, self.path = user, {}, {}, '/test'


def fresh(user):
    r = _Req(user)
    assert protected.reauthenticate(r, 'pw-' + user.username) == ''
    return r


def l3(name, orgs, tier='l3'):
    """An RMM L3 technician (role template with the MDM manage flags too) with
    technician access at `orgs`. Permissions come from the explicit global
    role (117.1 / 117.3), so other tiers are built the same way."""
    u = make_tech(name)
    role = RoleTemplate.objects.get(rmm_tier=tier, organization__isnull=True)
    if not (role.integrations_view and role.integrations_configure):
        role.integrations_view = role.integrations_configure = True   # test DB only: MDM manage flags
        role.save()
    p = u.profile
    p.global_role_template = role
    p.save()
    for o in orgs:
        grant(u, o, tier)
    return u


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PolicyAssignmentTests(TestCase):

    def setUp(self):
        _setup_seed()
        AVAILABLE.start()
        self.addCleanup(AVAILABLE.stop)
        self.a = Organization.objects.create(name='Acme Policy', slug='acme-pol')
        self.b = Organization.objects.create(name='Birch Policy', slug='birch-pol')
        self.req_user = l3('pol-requester', [self.a])
        self.approver = l3('pol-approver', [self.a])
        self.conn = make_conn(self.a, 'intune')
        self.d1 = MdmDevice.objects.create(connection=self.conn, organization=self.a, provider_id='p1', name='LT-1',
                                           serial_number='S1', platform='windows')
        self.d2 = MdmDevice.objects.create(connection=self.conn, organization=self.a, provider_id='p2', name='LT-2',
                                           serial_number='S2', platform='windows')
        self.gone = MdmDevice.objects.create(connection=self.conn, organization=self.a, provider_id='p3',
                                             name='OLD', removed_at=timezone.now())
        other = make_conn(self.b, 'intune')
        self.foreign = MdmDevice.objects.create(connection=other, organization=self.b, provider_id='x1',
                                                name='BIRCH-SECRET')

    def _submit(self, ids=None):
        ids = ids or [self.d1.pk, self.d2.pk]
        p = pa.preview(self.req_user, self.a, 'mdm', self.conn, ids, 'assign', 'cfg-123')
        return pa.submit(_Req(self.req_user), self.a, 'mdm', self.conn, ids, 'assign', 'cfg-123', 'BitLocker',
                         'Encryption baseline', p['digest'])

    def test_preview_lists_only_this_customers_current_devices(self):
        p = pa.preview(self.req_user, self.a, 'mdm', self.conn,
                       [self.d1.pk, self.d2.pk, self.gone.pk, self.foreign.pk], 'assign', 'cfg-123')
        self.assertEqual({t['pk'] for t in p['included']}, {self.d1.pk, self.d2.pk})
        reasons = {t['pk']: t['reason'] for t in p['excluded']}
        self.assertIn('different customer', reasons[self.foreign.pk])
        self.assertIn('No longer reported', reasons[self.gone.pk])
        self.assertTrue(p['decision'].needs_approval)
        self.assertEqual(p['support']['label'], 'Not verified')
        self.assertFalse(PAR.objects.exists())

    def test_submit_refuses_a_changed_preview(self):
        p = pa.preview(self.req_user, self.a, 'mdm', self.conn, [self.d1.pk], 'assign', 'cfg-123')
        with self.assertRaises(pa.PolicyRequestError):
            pa.submit(_Req(self.req_user), self.a, 'mdm', self.conn, [self.d1.pk, self.d2.pk], 'assign', 'cfg-123',
                      'BitLocker', 'why', p['digest'])

    def test_full_flow_approval_handoff_results_and_audit(self):
        par = self._submit()
        self.assertEqual(par.status, PAR.PENDING_APPROVAL)
        self.assertEqual(par.targets.count(), 2)
        self.assertEqual(par.approval.digest, par.digest)
        with self.assertRaises(pa.PolicyRequestError):
            pa.send(_Req(self.req_user), par)                       # not approved yet
        self.assertFalse(approvals.approve(par.approval, fresh(self.req_user))[0])   # never self-approved
        ok, msg = approvals.approve(par.approval, fresh(self.approver))
        self.assertTrue(ok, msg)
        par.refresh_from_db()
        pa.refresh_status(par)
        self.assertEqual(par.status, PAR.APPROVED)
        with self.assertRaises(pa.PolicyRequestError):
            pa.send(_Req(self.approver), par)                       # only the requester sends
        pa.send(_Req(self.req_user), par)
        par.refresh_from_db()
        self.assertEqual(par.status, PAR.HANDED_OFF)
        self.assertEqual(par.approval.status, RMMApproval.CONSUMED)
        self.assertEqual(set(par.targets.values_list('result', flat=True)), {PAT.NOT_SENT})
        t1, t2 = list(par.targets.order_by('device_name'))
        with self.assertRaises(pa.PolicyRequestError):
            pa.record_result(_Req(self.req_user), par, t1, PAT.FAILED, '')   # failure needs the message
        pa.record_result(_Req(self.req_user), par, t1, PAT.SUCCEEDED, '')
        pa.record_result(_Req(self.approver), par, t2, PAT.REFUSED, 'Device not enrolled')
        par.refresh_from_db()
        self.assertEqual(par.status, PAR.PARTIAL)
        history = [h.description for h in pa.history(par)]
        self.assertTrue(any('requested' in h for h in history))
        self.assertTrue(any('handed off' in h for h in history))
        self.assertTrue(any('Device not enrolled' in h for h in history))
        self.assertTrue(AuditLog.objects.filter(object_type='rmm_approval').exists())

    def test_technician_without_l3_cannot_request(self):
        # An L1 technician who may manage MDM at this customer: the RMM tier,
        # not a missing permission, is what refuses the request.
        l1 = l3('pol-l1', [self.a], tier='l1')
        p = pa.preview(l1, self.a, 'mdm', self.conn, [self.d1.pk], 'assign', 'cfg')
        self.assertFalse(p['decision'].allowed)
        self.assertFalse(p['ok'])
        with self.assertRaises(pa.PolicyRequestError):                # the server re-checks on submit
            pa.submit(_Req(l1), self.a, 'mdm', self.conn, [self.d1.pk], 'assign', 'cfg', '', 'why', p['digest'])
        self.assertFalse(PAR.objects.exists())

    def test_rem0te_devices_are_excluded(self):
        from integrations.models import RMMDevice
        from integrations.rem0te.testing import make_connection
        conn = make_connection(self.a)
        dev = RMMDevice.objects.create(connection=conn, organization=self.a, external_id='r1', device_name='R-PC',
                                       device_type='workstation')
        p = pa.preview(self.req_user, self.a, 'rmm', conn, [dev.pk], 'assign', 'pol-1')
        self.assertFalse(p['included'])
        self.assertIn('Rem0te', p['excluded'][0]['reason'])
        self.assertEqual(pa.support_for('rmm', 'rem0te')['label'], 'Not offered')

    def test_pages(self):
        c = Client()
        c.force_login(self.req_user)
        r = c.get(reverse('mdm:policy_new'), {'customer': self.a.pk, 'connection': f'mdm:{self.conn.pk}'})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'LT-1')
        self.assertNotContains(r, 'BIRCH-SECRET')
        self.assertContains(r, 'Not verified')
        r = c.post(reverse('mdm:policy_new'), {'customer': self.a.pk, 'connection': f'mdm:{self.conn.pk}',
                                               'step': 'preview', 'operation': 'assign', 'policy_ref': 'cfg-9',
                                               'policy_name': 'Baseline', 'devices': [self.d1.pk]})
        self.assertContains(r, 'would be affected')
        digest = r.context['preview']['digest']
        r = c.post(reverse('mdm:policy_new'), {'customer': self.a.pk, 'connection': f'mdm:{self.conn.pk}',
                                               'step': 'submit', 'operation': 'assign', 'policy_ref': 'cfg-9',
                                               'policy_name': 'Baseline', 'devices': [self.d1.pk],
                                               'reason': 'Baseline rollout', 'digest': digest})
        par = PAR.objects.get()
        self.assertRedirects(r, reverse('mdm:policy_detail', args=[par.pk]), fetch_redirect_response=False)
        self.assertContains(c.get(reverse('mdm:policy_detail', args=[par.pk])), 'Waiting for approval')
        self.assertContains(c.get(reverse('mdm:policy_list')), 'Baseline')
        outsider = l3('pol-outsider', [self.b])
        prof = outsider.profile                                       # client scope: Birch only
        prof.client_scope = 'selected'
        prof.save()
        prof.scope_organizations.set([self.b])
        c.force_login(outsider)
        self.assertEqual(c.get(reverse('mdm:policy_detail', args=[par.pk])).status_code, 404)

    def test_provider_screens_say_not_verified(self):
        from .provider_screens import MDM
        self.assertEqual(MDM.get('intune').actions, {'Policy assignment': 'not verified'})
        self.assertEqual(MDM.get('abm').actions, {'Policy assignment': 'not offered'})
        from integrations.provider_catalog import RMM
        self.assertEqual(RMM.get('rem0te').actions, {'Policy assignment': 'not offered'})
