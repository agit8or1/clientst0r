"""106.4 Approved device actions (lock / retire on Intune) against a MOCKED
Microsoft Graph: second-person approval bound to the digest, step-up, typed
confirmation for retire, a separate action app registration, confirmation
only from the provider's read-back, customer isolation, and no tenant call
for any refused request. No authorized test tenant was used."""
from django.test import TestCase

from core.models import Organization
from integrations.tests_m365_admin import AVAILABLE, FakeGraph, _Req, fresh, l3
from psa.tests._base import _setup_seed
from rmm_permissions import approvals
from rmm_permissions.models import RMMApproval

from . import device_actions as da
from .models import MdmDevice
from .models import MdmDeviceAction as A
from .tests import make_conn


class DeviceActionTests(TestCase):

    def setUp(self):
        _setup_seed()
        AVAILABLE.start()
        self.addCleanup(AVAILABLE.stop)
        self.a = Organization.objects.create(name='Acme Dev', slug='acme-dev')
        self.b = Organization.objects.create(name='Birch Dev', slug='birch-dev')
        self.conn = make_conn(self.a, 'intune')
        self.conn.set_action_credentials({'client_id': 'action-app', 'client_secret': 'x', 'tenant_id': 'tenant-1'})
        self.conn.actions_enabled = True
        self.conn.save()
        self.dev = MdmDevice.objects.create(connection=self.conn, organization=self.a, provider_id='md-1',
                                            name='LT-ANN', platform='windows', assigned_user_email='ann@acme.example')
        other = make_conn(self.b, 'intune')
        self.foreign = MdmDevice.objects.create(connection=other, organization=self.b, provider_id='md-9',
                                                name='BIRCH-1')
        self.req = l3('dev-req', [self.a])
        self.appr = l3('dev-appr', [self.a])
        self.g = FakeGraph().start(self)

    def _approved(self, action='lock'):
        act = da.request(self.req, self.dev, action, 'Lost laptop')
        self.assertEqual(act.status, A.PENDING_APPROVAL)
        self.assertEqual(act.approval.digest, act.digest)
        ok, msg = approvals.approve(act.approval, fresh(self.appr))
        self.assertTrue(ok, msg)
        return act

    def test_lock_is_confirmed_through_provider_read_back(self):
        act = self._approved('lock')
        self.assertFalse(self.g.calls)
        act = da.send(fresh(self.req), act)
        self.assertEqual(act.status, A.CONFIRMED)
        self.assertEqual(act.provider_confirmation['actionName'], 'remoteLock')
        self.assertEqual(act.provider_confirmation['actionState'], 'pending')
        posts = [c for c in self.g.writes if c[1].endswith('/managedDevices/md-1/remoteLock')]
        self.assertEqual(len(posts), 1)
        self.assertEqual({c[3] for c in self.g.calls if 'login.microsoftonline.com' in c[1]}, {'action-app'})
        self.assertEqual(RMMApproval.objects.get(pk=act.approval_id).status, RMMApproval.CONSUMED)

    def test_retire_needs_typed_confirmation_and_step_up(self):
        act = self._approved('retire')
        with self.assertRaises(da.DeviceActionError):
            da.send(fresh(self.req), act, typed='wrong')
        with self.assertRaises(da.DeviceActionError):
            da.send(_Req(self.req), act, typed='LT-ANN')            # no step-up
        with self.assertRaises(da.DeviceActionError):
            da.send(fresh(self.appr), act, typed='LT-ANN')          # not the requester
        self.assertFalse(self.g.calls)
        act = da.send(fresh(self.req), act, typed='LT-ANN')
        self.assertEqual(act.status, A.CONFIRMED)

    def test_unconfirmed_action_stays_sent_until_intune_lists_it(self):
        act = self._approved('lock')
        self.g.ignore_device_actions = True
        act = da.send(fresh(self.req), act)
        self.assertEqual(act.status, A.SENT)
        self.g.devices['md-1']['deviceActionResults'].append({'actionName': 'remoteLock', 'actionState': 'done'})
        act = da.check(_Req(self.req), act)
        self.assertEqual(act.status, A.CONFIRMED)

    def test_refusals_never_reach_intune(self):
        with self.assertRaises(da.DeviceActionError):
            da.request(self.req, self.foreign, 'lock', 'x')         # other customer's device
        l1 = l3('dev-l1', [self.a], tier='l1')
        with self.assertRaises(da.DeviceActionError):
            da.request(l1, self.dev, 'lock', 'x')                   # tier lacks device.administer
        with self.assertRaises(da.DeviceActionError):
            da.request(self.req, self.dev, 'wipe', 'x')             # wipe is not offered
        act = self._approved('lock')
        self.conn.actions_enabled = False
        self.conn.save()
        act.connection.refresh_from_db()
        with self.assertRaises(da.DeviceActionError):
            da.send(fresh(self.req), act)
        self.assertFalse(self.g.calls)
        self.assertEqual(RMMApproval.objects.get(pk=act.approval_id).status, RMMApproval.APPROVED)

    def test_action_app_must_differ_from_the_read_app(self):
        self.conn.set_action_credentials({'client_id': 'app', 'client_secret': 'x', 'tenant_id': 'tenant-1'})
        self.conn.save()
        with self.assertRaises(da.DeviceActionError):
            da.client_for(self.conn)
        self.conn.set_action_credentials({'client_id': 'other', 'client_secret': 'x', 'tenant_id': 'tenant-2'})
        with self.assertRaises(da.DeviceActionError):
            da.client_for(self.conn)
