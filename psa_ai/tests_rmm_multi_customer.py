"""Multi-customer ticket-rmm-v1 pairing on a platform RMM connection (51.59).

One platform-owned, multi-customer connection serves several customers: each
customer's tenant is the RMM customer ID it is mapped to on the connection,
and the RMM must list that tenant in its signed capabilities response.
Requests carry the customer's own tenant; inbound events are accepted only for
that tenant; another customer's devices and tenants are never reachable.
"""
from django.test import TestCase
from django.utils import timezone

from core.models import Organization
from integrations import ticket_rmm
from integrations.models import RMMConnection, RMMDevice
from integrations.org_import import _eom_filter
from integrations.rmm_association import CustomerIdentity, map_customer

from .models import RMMRequest
from .services import rmm_actions
from .tests_assist import IN_SECRET, OUT_SECRET
from .tests_rmm import ALL_CAPS, RMMActionBase

KEY = 'kid-plat'


def platform_pairing(name='Platform RMM', key_id=KEY, provider='tactical_rmm'):
    conn = RMMConnection.objects.create(organization=None, provider_type=provider, name=name,
                                        base_url='https://rmm.example.com',
                                        customer_scope=RMMConnection.CUSTOMER_SCOPE_MULTI)
    conn.set_credentials({'api_key': 'rk', 'integration_outbound_secret': OUT_SECRET + key_id,
                          'integration_inbound_secret': IN_SECRET + key_id})
    conn.field_mappings = {ticket_rmm.ENABLED: True, ticket_rmm.KEY_ID: key_id}
    conn.save()
    return conn


def list_tenants(conn, tenants, caps=ALL_CAPS):
    doc = ticket_rmm.record_capabilities(conn, {
        'contract': 'ticket-rmm-v1', 'capabilities': caps,
        'tenants': [{'id': t, 'name': f'Tenant {t}'} for t in tenants]})
    conn.refresh_from_db()
    return doc


def map_tenant(conn, tenant, org):
    map_customer(conn, CustomerIdentity(f'id:{tenant}', tenant, f'Customer {tenant}', False), org)


class MultiCustomerPairingTests(TestCase):
    def setUp(self):
        self.a = Organization.objects.create(name='Alpha', slug='mc-alpha')
        self.b = Organization.objects.create(name='Beta', slug='mc-beta')
        self.c = Organization.objects.create(name='Gamma', slug='mc-gamma')
        self.conn = platform_pairing()
        map_tenant(self.conn, 't-alpha', self.a)
        map_tenant(self.conn, 't-beta', self.b)

    def test_only_platform_multi_customer_connections_qualify(self):
        self.assertTrue(ticket_rmm.multi_customer(self.conn))
        self.assertTrue(ticket_rmm.settings(self.conn)['enabled'])
        own_multi = RMMConnection.objects.create(organization=self.a, provider_type='tactical_rmm',
                                                 name='own multi',
                                                 customer_scope=RMMConnection.CUSTOMER_SCOPE_MULTI)
        self.assertFalse(ticket_rmm.pairable(own_multi))
        rem0te = RMMConnection.objects.create(organization=None, provider_type='rem0te', name='r',
                                              customer_scope=RMMConnection.CUSTOMER_SCOPE_MULTI)
        self.assertFalse(ticket_rmm.multi_customer(rem0te))

    def test_a_customer_is_served_only_when_mapping_and_rmm_agree(self):
        self.assertFalse(ticket_rmm.is_processor(self.conn))   # nothing listed yet
        self.assertEqual(ticket_rmm.tenant_for(self.conn, self.a), '')
        list_tenants(self.conn, ['t-alpha', 't-unmapped'])
        self.assertTrue(ticket_rmm.is_processor(self.conn))
        self.assertEqual(ticket_rmm.tenant_for(self.conn, self.a), 't-alpha')
        self.assertEqual(ticket_rmm.tenant_for(self.conn, self.b), '')   # mapped, not listed
        self.assertEqual(ticket_rmm.tenant_for(self.conn, self.c), '')   # not mapped
        self.assertEqual(ticket_rmm.org_for_tenant(self.conn, 't-alpha'), self.a)
        self.assertIsNone(ticket_rmm.org_for_tenant(self.conn, 't-unmapped'))
        self.assertEqual(ticket_rmm.paired_connections(self.a), [self.conn])
        self.assertEqual(ticket_rmm.paired_connections(self.b), [])
        st = ticket_rmm.status(self.conn)
        self.assertEqual(st['state'], 'ok')
        self.assertEqual([(o.pk, t) for o, t in st['served_customers']], [(self.a.pk, 't-alpha')])
        self.assertEqual([t['id'] for t in st['unmatched_tenants']], ['t-unmapped'])
        # The RMM stops listing the tenant: that customer alone stops.
        list_tenants(self.conn, ['t-beta'])
        self.assertEqual(ticket_rmm.tenant_for(self.conn, self.a), '')
        self.assertEqual(ticket_rmm.tenant_for(self.conn, self.b), 't-beta')

    def test_name_only_or_ambiguous_mappings_never_count(self):
        map_customer(self.conn, CustomerIdentity('name:gamma', '', 'Gamma', True), self.c)
        map_tenant(self.conn, 't-alpha-2', self.a)    # a second RMM customer for Alpha
        list_tenants(self.conn, ['t-alpha', 't-alpha-2', 'gamma'])
        self.assertEqual(ticket_rmm.tenant_for(self.conn, self.a), '')
        self.assertEqual(ticket_rmm.tenant_for(self.conn, self.c), '')

    def test_malformed_or_missing_tenant_lists_pair_nothing(self):
        doc = list_tenants(self.conn, ['bad tenant!'])
        self.assertFalse(doc['ok'])
        self.assertFalse(ticket_rmm.is_processor(self.conn))
        doc = ticket_rmm.record_capabilities(self.conn, {'contract': 'ticket-rmm-v1',
                                                         'capabilities': ALL_CAPS,
                                                         'tenant': {'id': 't-alpha'}})
        self.conn.refresh_from_db()
        self.assertFalse(doc['ok'])
        self.assertIn('tenants', doc['error'])
        self.assertEqual(ticket_rmm.tenant_for(self.conn, self.a), '')
        self.assertEqual(ticket_rmm.settings(self.conn)['tenant_id'], '')   # never a single pin

    def test_an_outage_keeps_the_last_confirmed_tenants(self):
        list_tenants(self.conn, ['t-alpha'])
        ticket_rmm.record_failure(self.conn, 'timeout')
        self.conn.refresh_from_db()
        self.assertEqual(ticket_rmm.tenant_for(self.conn, self.a), 't-alpha')
        self.assertEqual(ticket_rmm.status(self.conn)['state'], 'warning')


class MultiCustomerRequestTests(RMMActionBase):
    """Handoffs through a platform pairing, against the test processor."""

    def setUp(self):
        super().setUp()
        # The customers' own pairings are off: the platform pairing serves them.
        for conn in (self.conn_a, self.conn_b):
            m = dict(conn.field_mappings, ticket_rmm_enabled=False)
            RMMConnection.objects.filter(pk=conn.pk).update(field_mappings=m)
        self.plat = platform_pairing()
        map_tenant(self.plat, 't-alpha', self.a)
        map_tenant(self.plat, 't-beta', self.b)
        list_tenants(self.plat, ['t-alpha', 't-beta'])
        self.pdev = RMMDevice.objects.create(
            organization=self.a, connection=self.plat, external_id='p-1', device_name='FRONTDESK-02',
            device_type='workstation', client_id='t-alpha', linked_asset=self.asset,
            data_refreshed_at=timezone.now())

    def test_targets_use_the_customers_own_tenant(self):
        targets = rmm_actions.targets(self.ticket)
        self.assertEqual([t.device.pk for t in targets], [self.pdev.pk])
        self.assertEqual(targets[0].tenant_id, 't-alpha')

    def test_device_reported_under_another_customers_tenant_is_refused(self):
        RMMDevice.objects.filter(pk=self.pdev.pk).update(client_id='t-beta')
        self.assertEqual(rmm_actions.targets(self.ticket), [])
        # Unmapping the customer stops it as well.
        RMMDevice.objects.filter(pk=self.pdev.pk).update(client_id='t-alpha')
        _eom_filter(self.plat, external_type='rmm_client', external_id='t-alpha').delete()
        self.assertEqual(rmm_actions.targets(self.ticket), [])

    def _handoff(self):
        page = self.c.get(f'/psa/rmm/{self.ticket.ticket_number}/handoff/', {'device': self.pdev.pk})
        self.assertEqual(page.status_code, 200)
        self.post('handoff', {'device': self.pdev.pk, 'idempotency_key': page.context['idempotency_key'],
                              'context_digest': page.context['context_digest']})
        return self.last('handoff')

    def test_handoff_carries_the_tenant_and_events_are_tenant_bound(self):
        req = self._handoff()
        self.assertIsNotNone(req)
        conn_pk, method, path, payload, _key = self.calls[-1]
        self.assertEqual((conn_pk, path), (self.plat.pk, '/handoffs'))
        self.assertEqual(payload['tenant_id'], 't-alpha')
        self.assertEqual(payload['organization_id'], self.a.pk)
        self.assertEqual(req.tenant_id, 't-alpha')
        resp = self.event(req, 'handoff.received', 1, key=KEY)
        self.assertEqual(resp.json()['status'], 'applied')
        req.refresh_from_db()
        self.assertEqual(req.status, 'sent')
        # The RMM stops listing Alpha's tenant: later events are refused.
        list_tenants(self.plat, ['t-beta'])
        resp = self.event(req, 'handoff.received', 2, key=KEY, eid='later')
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.json()['error'], 'tenant_mismatch')

    def test_other_pairing_key_cannot_report_on_the_request(self):
        req = self._handoff()
        resp = self.event(req, 'handoff.received', 1, key='kid-beta')
        self.assertIn(resp.status_code, (401, 403, 404))
        self.assertEqual(RMMRequest.objects.get(pk=req.pk).status, 'pending')
