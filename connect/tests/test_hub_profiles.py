"""MSP status profiles (rem0te-clientst0r/1, opnmgr-clientst0r/1, st0r-clientst0r/1) received by the hub.

In-process reference peers deliver signed events with the catalog's own valid
examples (docs/agit8or-connect/kit/catalog/examples); synthetic data only.
"""
import json
from pathlib import Path

from django.conf import settings

from agit8or_connect.reference_peer import ReferencePeer

from .base import ConnectTestCase

EXAMPLES = Path(settings.BASE_DIR) / 'docs' / 'agit8or-connect' / 'kit' / 'catalog' / 'examples'


def seed_psa():
    from django.core.management import call_command
    call_command('psa_seed_defaults', verbosity=0)


def example(profile, name):
    return json.loads((EXAMPLES / profile / 'valid' / name).read_text())['envelope']


class ProfileTestCase(ConnectTestCase):
    APP = 'rem0te'
    HOST = 'https://rmm3.test'

    def setUp(self):
        super().setUp()
        self.ppeer = self.make_peer(self.APP, self.HOST)
        self.pconn, self.conn = self.pair_inbound(self.ppeer)
        self.conn.refresh_from_db()

    def make_peer(self, app, host, tenants=None):
        name = {'rem0te': 'rem0te-clientst0r', 'opnmgr': 'opnmgr-clientst0r', 'st0r': 'st0r-clientst0r'}[app]
        return ReferencePeer(host, self.net, app_type=app, display_name=f'{app} lab',
                             tenants=tenants or {'cust-1': 'Peer One'}, extra_extensions={name: 1})

    def send(self, env, *, peer=None, pconn=None, tenant='cust-1', data=None, event_id=None):
        peer, pconn = peer or self.ppeer, pconn or self.pconn
        r = peer.send_event(pconn.id, env['type'], tenant, data if data is not None else env['data'],
                            event_id=event_id)
        return r.status, json.loads(r.body or b'{}')


class NegotiationTests(ProfileTestCase):
    def test_profile_is_negotiated_and_advertised(self):
        from connect import identity, profiles
        self.assertEqual(self.conn.negotiated_extensions.get('rem0te-clientst0r'), 1)
        self.assertEqual(profiles.profile_id(self.conn), 'rem0te-clientst0r/1')
        ext = identity.document()['extensions']
        for name in ('rem0te-clientst0r', 'opnmgr-clientst0r', 'st0r-clientst0r'):
            self.assertEqual(ext.get(name), 1)
        self.assertIn('rem0te.device.health', profiles.inbound_types(self.conn))

    def test_catalog_is_verified_against_the_pin(self):
        from connect import profiles
        cat = profiles.profile_catalog()
        self.assertIn('st0r-clientst0r/1', cat.profiles)


class Rem0teProfileTests(ProfileTestCase):
    def test_alert_and_health_are_applied_with_revision_order(self):
        from connect.models import ProfileIncident, ProfileState, SyncReceipt
        env = example('rem0te-clientst0r-1', 'rem0te.json')
        status, body = self.send(env)
        self.assertEqual((status, body.get('outcome')), (200, 'applied'), body)
        inc = ProfileIncident.objects.get(connection=self.conn)
        self.assertEqual((inc.organization_id, inc.status, inc.incident_id), (self.org_a.pk, 'open', 'inc-45'))
        health = example('rem0te-clientst0r-1', 'health.json')
        self.assertEqual(self.send(health)[1]['outcome'], 'applied')
        st = ProfileState.objects.get(connection=self.conn)
        self.assertEqual(st.schema, 'rem0te.device.health/1')
        older = dict(health['data'], revision=health['data']['revision'] - 1) if health['data']['revision'] > 1 \
            else None
        newer = dict(health['data'], revision=health['data']['revision'] + 1, state='offline')
        self.assertEqual(self.send(health, data=newer)[1]['outcome'], 'applied')
        st.refresh_from_db()
        self.assertEqual(st.state, 'offline')
        if older:
            self.assertEqual(self.send(health, data=older)[1]['outcome'], 'stale')
        same_rev_other = dict(newer, state='online')
        self.assertEqual(self.send(health, data=same_rev_other)[1]['outcome'], 'conflict')
        st.refresh_from_db()
        self.assertEqual(st.state, 'offline')                       # a conflict changes nothing
        self.assertTrue(SyncReceipt.objects.exists())

    def test_duplicate_event_is_a_no_op(self):
        from connect.models import ProfileIncident
        env = example('rem0te-clientst0r-1', 'rem0te.json')
        self.send(env, event_id='7d1f1b0e-5a52-4c1e-9d0f-0000000000d1')
        status, body = self.send(env, event_id='7d1f1b0e-5a52-4c1e-9d0f-0000000000d1')
        self.assertEqual((status, body['status']), (200, 'duplicate'))
        self.assertEqual(ProfileIncident.objects.count(), 1)

    def test_unknown_fields_are_dropped_and_invalid_data_refused(self):
        from connect.models import ProfileIncident
        env = example('rem0te-clientst0r-1', 'rem0te.json')
        extra = dict(env['data'], **{'pass' + 'word': 'synthetic-value', 'script': 'echo synthetic'})
        status, _ = self.send(env, data=extra)
        self.assertEqual(status, 200)
        inc = ProfileIncident.objects.get()
        self.assertNotIn('password', json.dumps(inc.data))
        self.assertNotIn('script', json.dumps(inc.data))
        bad = dict(env['data'], severity='apocalyptic', revision=9)
        status, _ = self.send(env, data=bad)
        self.assertEqual(status, 400)

    def test_ungranted_tenant_is_refused(self):
        env = example('rem0te-clientst0r-1', 'rem0te.json')
        status, _ = self.send(env, tenant='cust-9')
        self.assertEqual(status, 403)

    def test_resolved_alert_never_closes_a_ticket(self):
        from psa.models import Ticket
        from connect.models import Connection, ProfileIncident
        seed_psa()
        Connection.objects.filter(pk=self.conn.pk).update(profile_tickets=True)
        env = example('rem0te-clientst0r-1', 'rem0te.json')
        self.send(env)
        inc = ProfileIncident.objects.get()
        self.assertIsNotNone(inc.ticket_id, inc.ticket_note)
        resolved = dict(env['data'], revision=env['data']['revision'] + 1)
        self.send(dict(env, type='alert.resolved'), data=resolved)
        inc.refresh_from_db()
        self.assertEqual(inc.status, 'resolved')
        self.assertFalse(Ticket.objects.get(pk=inc.ticket_id).status.is_terminal)

    def test_ticket_status_goes_back_to_the_originating_installation_only(self):
        from psa.models import Ticket, TicketStatus
        from connect.models import Connection, OutboundEvent, ProfileIncident
        seed_psa()
        Connection.objects.filter(pk=self.conn.pk).update(profile_tickets=True)
        other = self.make_peer('rem0te', 'https://rmm4.test', tenants={'cust-1': 'Peer One B'})
        opconn, oconn = self.pair_inbound(other, org=self.org_b)
        self.send(example('rem0te-clientst0r-1', 'rem0te.json'))
        inc = ProfileIncident.objects.get(connection=self.conn)
        self.assertIsNotNone(inc.ticket_id, inc.ticket_note)
        t = Ticket.objects.get(pk=inc.ticket_id)
        done = TicketStatus.objects.filter(is_terminal=True).first()
        self.assertIsNotNone(done)
        t.status = done
        t.save()
        sent = OutboundEvent.objects.filter(event_type='clientst0r.ticket.status')
        self.assertEqual(set(sent.values_list('connection_id', flat=True)), {self.conn.pk})
        data = sent.first().envelope['data']
        self.assertEqual((data['incident_id'], data['state'], data['schema']), ('inc-45', 'resolved', 'msp.ticket/1'))
        self.assertFalse(OutboundEvent.objects.filter(connection=oconn, event_type__startswith='clientst0r.').exists())


class DedupWithTicketRmmV1Tests(ProfileTestCase):
    def test_existing_rem0te_ticket_integration_owns_the_ticket(self):
        from integrations.models import RMMConnection
        from connect.models import Connection, ProfileIncident
        Connection.objects.filter(pk=self.conn.pk).update(profile_tickets=True)
        RMMConnection.objects.create(organization=self.org_a, provider_type='rem0te', name='Rem0te (v1)',
                                     base_url='https://rmm3.test', is_active=True)
        self.send(example('rem0te-clientst0r-1', 'rem0te.json'))
        inc = ProfileIncident.objects.get()
        self.assertIsNone(inc.ticket_id)
        self.assertIn('Rem0te ticket integration', inc.ticket_note)


class OpnmgrProfileTests(ProfileTestCase):
    APP = 'opnmgr'
    HOST = 'https://opn2.test'

    def test_firewall_examples_are_applied(self):
        from connect.models import ProfileIncident, ProfileState
        for name in ('01-alert-raised-firewall-offline.json', '06-firewall-inventory.json',
                     '08-firewall-health-stale.json', '09-vpn-status.json', '10-security-posture-partial.json',
                     '11-config-drift.json'):
            env = example('opnmgr-clientst0r-1', name)
            status, body = self.send(env)
            self.assertEqual((status, body.get('outcome')), (200, 'applied'), (name, body))
        self.assertEqual(ProfileIncident.objects.get().status, 'open')
        states = dict(ProfileState.objects.values_list('schema', 'state'))
        self.assertEqual(states['opnmgr.firewall.health/1'], 'stale')    # stale is never shown healthy

    def test_resolved_ticket_is_no_evidence_of_health(self):
        from connect import hub
        from connect.models import ProfileState
        self.send(example('opnmgr-clientst0r-1', '08-firewall-health-stale.json'))
        row = hub.organization_rows([self.org_a.pk])[0]
        fw = next(h for h in row['health_list'] if h['name'] == 'firewall')
        self.assertNotEqual(fw['state'], 'ok')
        self.assertTrue(ProfileState.objects.exists())


class St0rProfileTests(ProfileTestCase):
    APP = 'st0r'
    HOST = 'https://st0r2.test'

    def test_backup_alert_and_health(self):
        from connect import hub
        from connect.models import ProfileIncident, ProfileState
        for name in ('st0r.json', 'health.json'):
            status, body = self.send(example('st0r-clientst0r-1', name))
            self.assertEqual((status, body.get('outcome')), (200, 'applied'), body)
        self.assertEqual(ProfileIncident.objects.count(), 1)
        st = ProfileState.objects.get()
        row = hub.organization_rows([self.org_a.pk])[0]
        backup = next(h for h in row['health_list'] if h['name'] == 'backup')
        self.assertIn(backup['state'], ('reported', 'stale'))
        self.assertIn(st.state, backup['label'])

    def test_disconnected_source_does_not_look_healthy(self):
        from connect import hub, lifecycle
        self.send(example('st0r-clientst0r-1', 'health.json'))
        lifecycle.revoke(self.conn, self.admin)
        row = hub.organization_rows([self.org_a.pk])
        backup = next(h for h in row[0]['health_list'] if h['name'] == 'backup') if row else {'state': 'none'}
        self.assertNotEqual(backup.get('state'), 'reported')


class MultipleInstallationsProfileTests(ProfileTestCase):
    def test_two_rem0te_installations_keep_separate_subjects(self):
        from connect.models import ProfileState
        other = self.make_peer('rem0te', 'https://rmm5.test')
        opconn, oconn = self.pair_inbound(other, org=self.org_b)
        health = example('rem0te-clientst0r-1', 'health.json')
        self.assertEqual(self.send(health)[1]['outcome'], 'applied')
        self.assertEqual(self.send(health, peer=other, pconn=opconn)[1]['outcome'], 'applied')
        self.assertEqual(ProfileState.objects.count(), 2)
        self.assertEqual(set(ProfileState.objects.values_list('organization_id', flat=True)),
                         {self.org_a.pk, self.org_b.pk})

    def test_v1_peer_events_keep_working(self):
        """A connection without a negotiated profile still accepts the v1 alert types."""
        status, body = self.peer_v1_send()
        self.assertEqual(status, 200, body)

    def peer_v1_send(self):
        pconn, conn = self.pair_inbound(self.peer, org=self.org_b)
        r = self.peer.send_event(pconn.id, 'alert.raised', 'cust-1', {'title': 'synthetic'})
        return r.status, json.loads(r.body or b'{}')


class OpnmgrTicketLifecycleTests(ProfileTestCase):
    APP = 'opnmgr'
    HOST = 'https://opn3.test'

    def test_created_then_resolved_then_reopened_in_revision_order(self):
        from psa.models import Ticket, TicketStatus
        from connect.models import Connection, OutboundEvent, ProfileIncident
        seed_psa()
        Connection.objects.filter(pk=self.conn.pk).update(profile_tickets=True)
        self.send(example('opnmgr-clientst0r-1', '01-alert-raised-firewall-offline.json'))
        inc = ProfileIncident.objects.get()
        self.assertIsNotNone(inc.ticket_id, inc.ticket_note)
        t = Ticket.objects.get(pk=inc.ticket_id)
        t.status = TicketStatus.objects.filter(is_terminal=True).first()
        t.save()
        t.status = TicketStatus.objects.filter(is_terminal=False).exclude(slug='new').first()
        t.save()
        sent = list(OutboundEvent.objects.filter(connection=self.conn, event_type__startswith='clientst0r.ticket.')
                    .order_by('created_at', 'pk'))
        types = [e.event_type for e in sent]
        self.assertEqual(types[0], 'clientst0r.ticket.created')
        self.assertIn('clientst0r.ticket.resolved', types)
        self.assertEqual(types[-1], 'clientst0r.ticket.reopened')
        revs = [e.envelope['data']['revision'] for e in sent]
        self.assertEqual(revs, sorted(revs))
        self.assertEqual(len(set(revs)), len(revs))
        self.assertTrue(all(e.envelope['data']['incident_id'] == inc.incident_id for e in sent))
        # the source's incident stays open: a resolved ticket is no evidence the firewall is healthy
        inc.refresh_from_db()
        self.assertEqual(inc.status, 'open')

    def test_tickets_are_off_by_default(self):
        from connect.models import ProfileIncident
        self.send(example('opnmgr-clientst0r-1', '01-alert-raised-firewall-offline.json'))
        self.assertIsNone(ProfileIncident.objects.get().ticket_id)


class ProfileSettingsUiTests(ProfileTestCase):
    def test_ticket_toggle_and_hub_pages(self):
        from django.urls import reverse
        from connect.models import ConnectAuditEvent as AuditEntry
        url = reverse('connect:directory_settings', args=[self.conn.pk])
        page = self.ui.get(url)
        self.assertContains(page, 'rem0te-clientst0r/1')
        self.ui.post(url, {'op': 'tickets', 'profile_tickets': 'on'})
        self.conn.refresh_from_db()
        self.assertTrue(self.conn.profile_tickets)
        self.assertTrue(AuditEntry.objects.filter(operation='profile.tickets').exists())
        self.send(example('rem0te-clientst0r-1', 'health.json'))
        self.assertEqual(self.ui.get(reverse('connect:hub')).status_code, 200)
        self.assertEqual(self.ui.get(reverse('connect:hub_org', args=[self.org_a.pk])).status_code, 200)


class HubCustomerBoundaryTests(ProfileTestCase):
    """A technician limited to some customers sees only those on the hub pages (regression)."""

    def scoped_tech(self, orgs):
        from django.contrib.auth.models import User
        from django.test import Client
        from accounts.models import RoleTemplate, UserProfile, UserType
        from accounts.testing import technician_keys
        role = RoleTemplate.objects.create(name='hub scoped role')
        keys = technician_keys()
        for f in RoleTemplate.permission_field_names():
            setattr(role, f, f in keys)
        role.view_app_connections = True
        role.save()
        user = User.objects.create_user('hub-scoped-tech', password='pw-Tech-1!x')
        profile, _ = UserProfile.objects.get_or_create(user=user)
        profile.user_type = UserType.STAFF
        profile.global_role_template = role
        profile.client_scope = UserProfile.CLIENT_SCOPE_SELECTED
        profile.save()
        profile.scope_organizations.set(orgs)
        c = Client()
        c.force_login(user)
        return c

    def test_other_customers_are_not_reachable(self):
        from django.urls import reverse
        other = self.make_peer('rem0te', 'https://rmm6.test', tenants={'cust-1': 'Other Customer Co'})
        self.pair_inbound(other, org=self.org_b)
        c = self.scoped_tech([self.org_a])
        self.assertEqual(c.get(reverse('connect:hub_org', args=[self.org_a.pk])).status_code, 200)
        self.assertEqual(c.get(reverse('connect:hub_org', args=[self.org_b.pk])).status_code, 404)
        page = c.get(reverse('connect:hub'))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, self.org_a.name)
        self.assertNotContains(page, self.org_b.name)
        # an unrestricted administrator still sees both
        full = self.ui.get(reverse('connect:hub'))
        self.assertContains(full, self.org_b.name)
