"""
Objective 3 — Rem0te ticket integration, Clientst0r side (roadmap 63.12,
63.14, 63.16): the data-driven action catalog gated on what the peer
advertises, a second approver and scheduling window for restarts and
update installs, outcomes that are never recorded as a success unless they
are one, one automatic timeline note and one recovery verdict per request,
the six newer monitor kinds active only under an agreed revision, the
shared warranty dedupe key, and the ticket panel's device facts.

Against the in-process Rem0te (integrations/rem0te/testing.py): a mocked
peer, never a live one. Revision 4 is Clientst0r's proposal (CR-CS4) and is
inactive in the product; tests switch `revision4.ACTIVE` on to exercise the
handlers that wait behind it.
"""
from datetime import date, timedelta
from typing import ClassVar
from unittest.mock import patch

from django.db import connection as db_connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from assets.models import Asset
from integrations.models import RMMDevice
from integrations.rem0te import actions, catalog, monitor_kinds, pairing, revision4
from integrations.rem0te import testing as rt
from psa.models import Ticket, TicketComment
from rmm_permissions.models import RMMApproval
from tech_access.testing import grant, make_tech

from .models import MonitorTicketKey, Rem0teAlertTicket, RMMRequest
from .services import device_panel, rmm_actions, rmm_outcomes, warranty_tickets
from .tests_rem0te import EVENTS, Rem0teBase

ENDPOINT = 'cmendpointa0000000000000001'
NEW_ACTIONS = ['windows.service.restart@1', 'windows.disk.cleanup@1', 'windows.reboot.scheduled@1',
               'windows.updates.install@1', 'health.diagnostics.collect@1']


def catalog_entry(key, digest=None, **over):
    defn = catalog.DEFINITIONS[key]
    entry = {'action': key, 'params_schema_sha256': digest or revision4.digest(catalog.params_schema(key)),
             'risk': defn['risk'], 'approvals_required': defn['approvals_required'],
             'needs_window': defn['needs_window']}
    entry.update(over)
    return entry


class Objective3Base(Rem0teBase):
    def setUp(self):
        super().setUp()
        self.asset = Asset.objects.create(organization=self.a, name='Front desk', hostname='FRONTDESK-01',
                                          asset_type='desktop', warranty_expiry=date.today() + timedelta(days=12),
                                          warranty_status='ProSupport')
        self.device = RMMDevice.objects.create(organization=self.a, connection=self.conn_a, external_id=ENDPOINT,
                                               device_name='FRONTDESK-01', device_type='workstation',
                                               linked_asset=self.asset, is_online=True, last_seen=timezone.now(),
                                               data_refreshed_at=timezone.now())
        self.ticket.related_asset = self.asset
        self.ticket.save()

    def pair(self, revision=4, actions_list=None, action_catalog=None, alert_kinds=None, version='0.200.0'):
        """Re-check conn_a against a Rem0te reporting `revision`."""
        caps = rt.capabilities(version=version, revision=revision,
                               organizations=[rt.organization(pairing.organization_id(self.conn_a))])
        caps['features']['actions'] = ['windows.service.start@1'] + list(actions_list or [])
        if revision >= 4:
            caps['action_catalog'] = list(action_catalog if action_catalog is not None else
                                          [catalog_entry(k) for k in actions_list or []])
            caps['alert_kinds'] = list(alert_kinds or [])
        self.fake.caps = caps
        doc = pairing.check(self.conn_a)
        self.assertTrue(doc['compatible'], doc.get('error'))
        self.conn_a.refresh_from_db()
        return doc

    def offered(self):
        return [a['key'] for a in pairing.proposable_actions(self.conn_a)]

    def propose(self, user, key_action, key='key-obj3-0001', **kw):
        kw.setdefault('description', 'Windows Update service is stuck; restart it.')
        return rmm_actions.refer_fix(user, self.ticket, self.device.pk, key, action_key=key_action, **kw)

    def notes(self):
        return TicketComment.objects.filter(ticket=self.ticket, source='rmm', is_internal=True)


class CatalogGatingTests(Objective3Base):
    """Actions are offered only when the peer advertises them with a known schema."""

    def test_new_actions_hidden_while_revision_4_is_inactive(self):
        self.pair(actions_list=NEW_ACTIONS)
        self.assertEqual(self.offered(), ['windows.service.start@1'])
        self.assertIn('peer_additions', pairing.last_check(self.conn_a))  # recorded, not used

    @patch.object(revision4, 'ACTIVE', True)
    def test_advertised_with_matching_schema_is_offered(self):
        self.pair(actions_list=NEW_ACTIONS)
        self.assertEqual(self.offered(), ['windows.service.start@1'] + NEW_ACTIONS)
        rows = {a['key']: a for a in pairing.proposable_actions(self.conn_a)}
        self.assertTrue(rows['windows.reboot.scheduled@1']['second_approver'])
        self.assertTrue(rows['windows.updates.install@1']['needs_window'])
        self.assertEqual(rows['windows.updates.install@1']['approvals_required'], 2)

    @patch.object(revision4, 'ACTIVE', True)
    def test_unknown_action_or_different_schema_never_offered(self):
        self.pair(actions_list=['windows.service.restart@1', 'shell.exec@1'],
                  action_catalog=[catalog_entry('windows.service.restart@1', digest='0' * 64),
                                  {'action': 'shell.exec@1', 'params_schema_sha256': 'a' * 64, 'risk': 'low',
                                   'approvals_required': 1, 'needs_window': False}])
        self.assertEqual(self.offered(), ['windows.service.start@1'])
        with self.assertRaises(rmm_actions.ActionRefused):
            self.propose(self.tech, 'shell.exec@1')
        self.assertEqual(self.fake.proposals, {})

    @patch.object(revision4, 'ACTIVE', True)
    def test_advertised_in_catalog_but_not_in_features_is_not_offered(self):
        self.pair(actions_list=[], action_catalog=[catalog_entry('windows.service.restart@1')])
        self.assertEqual(self.offered(), ['windows.service.start@1'])

    @patch.object(revision4, 'ACTIVE', True)
    def test_older_peer_degrades_gracefully(self):
        self.pair(actions_list=NEW_ACTIONS)
        self.assertIn('windows.service.restart@1', self.offered())
        # The same Rem0te downgraded to revision 3: the new actions disappear, the old one stays.
        self.pair(revision=3, actions_list=NEW_ACTIONS, version='0.194.3')
        self.assertEqual(self.offered(), ['windows.service.start@1'])
        self.assertEqual({k for k, _ in pairing.kinds_not_sent(self.conn_a)}, set(monitor_kinds.KINDS))
        html = self.c.get(f'/psa/t/{self.ticket.ticket_number}/').content.decode()
        self.assertNotIn('windows.service.restart@1', html)


@patch.object(revision4, 'ACTIVE', True)
class CatalogActionTests(Objective3Base):
    def setUp(self):
        super().setUp()
        self.pair(actions_list=NEW_ACTIONS)

    def test_approved_action_records_its_verified_result_once(self):
        req, _ = self.propose(self.tech, 'windows.service.restart@1', params={'service': 'wuauserv'})
        req.refresh_from_db()
        sent = req.payload['rem0te_proposal']
        self.assertEqual((sent['action'], sent['params']), ({'id': 'windows.service.restart', 'version': 1},
                                                            {'service': 'wuauserv'}))
        self.assertEqual((req.actor, req.device, req.organization, req.status),
                         (self.tech, self.device, self.a, 'received'))
        p = next(iter(self.fake.proposals.values()))
        p.update(status='succeeded', outcome='succeeded', observed={'after10s': 'running'})
        for _ in range(3):  # repeated polls and refreshes: one note
            actions.refresh(req, force=True)
        req.refresh_from_db()
        self.assertEqual((req.status, req.recovery_state), ('succeeded', 'pending'))
        self.assertEqual(self.notes().count(), 1)
        note = self.notes().get()
        self.assertEqual(req.timeline_note_id, note.pk)
        for text in ('Requested by lee', 'FRONTDESK-01', 'Alpha Dental', 'Approvals required', 'succeeded'):
            self.assertIn(text, note.body)
        self.assertFalse(note.author_id)
        # Monitoring: the computer's alert recovered after the request.
        Rem0teAlertTicket.objects.create(connection=self.conn_a, organization=self.a, alert_id='cmalertrec0000000001',
                                         rem0te_endpoint_id=ENDPOINT, state='resolved', kind='SERVICE_STOPPED',
                                         title='wuauserv stopped', last_sequence=1, resolved_at=timezone.now())
        self.assertEqual(rmm_outcomes.verify_pending(connection=self.conn_a), 1)
        self.assertEqual(rmm_outcomes.verify_pending(connection=self.conn_a), 0)
        req.refresh_from_db()
        self.assertEqual(req.recovery_state, 'verified')
        self.assertEqual(self.notes().count(), 2)
        self.ticket.refresh_from_db()
        self.assertNotEqual(self.ticket.status.slug, 'closed')

    def test_invalid_parameters_are_refused_before_sending(self):
        for n, bad in enumerate(({'service': 'spooler; del C:\\*'}, {}, {'service': 'x' * 65})):
            with self.assertRaises(rmm_actions.ActionRefused) as cm:
                self.propose(self.tech, 'windows.service.restart@1', params=bad, key=f'key-bad-{n}0001')
            self.assertEqual(cm.exception.status, 400)
        self.assertEqual(self.fake.proposals, {})
        # Fields outside the action's schema are never sent.
        req, _ = self.propose(self.tech, 'windows.service.restart@1', params={'service': 'wuauserv', 'command': 'x'},
                              key='key-extra-0001')
        self.assertEqual(req.payload['rem0te_proposal']['params'], {'service': 'wuauserv'})

    def test_reboot_needs_window_and_second_approver(self):
        l3 = make_tech('senior')
        grant(l3, self.a, 'l3')
        approver = make_tech('peer')
        grant(approver, self.a, 'l3')
        kw = {'params': {'notify_user': '1'}, 'key': 'key-reboot-0001'}
        with self.assertRaises(rmm_actions.ActionRefused) as cm:
            self.propose(l3, 'windows.reboot.scheduled@1', **kw)
        self.assertEqual(cm.exception.status, 400)  # no window
        kw.update(starts_in_minutes='120', window_hours='2')
        with self.assertRaises(rmm_actions.ActionRefused) as cm:
            self.propose(l3, 'windows.reboot.scheduled@1', **kw)
        self.assertEqual(cm.exception.status, 409)
        self.assertEqual(self.fake.proposals, {})
        approval = RMMApproval.objects.get(requester=l3)
        self.assertEqual(approval.status, RMMApproval.PENDING)
        # Expired before it was approved and used: still refused, a fresh approval is asked for.
        RMMApproval.objects.filter(pk=approval.pk).update(status=RMMApproval.APPROVED, decided_by=approver,
                                                          expires_at=timezone.now() - timedelta(minutes=1))
        with self.assertRaises(rmm_actions.ActionRefused):
            self.propose(l3, 'windows.reboot.scheduled@1', **kw)
        self.assertEqual(self.fake.proposals, {})
        fresh = RMMApproval.objects.filter(requester=l3, status=RMMApproval.PENDING).get()
        RMMApproval.objects.filter(pk=fresh.pk).update(status=RMMApproval.APPROVED, decided_by=approver)
        req, _ = self.propose(l3, 'windows.reboot.scheduled@1', **kw)
        sent = req.payload['rem0te_proposal']
        self.assertEqual((sent['starts_in_minutes'], sent['window_hours'], sent['params']),
                         (120, 2, {'notify_user': True}))
        self.assertEqual(RMMApproval.objects.get(pk=fresh.pk).status, RMMApproval.CONSUMED)

    def test_other_customer_or_missing_permission_refused(self):
        asset_b = Asset.objects.create(organization=self.b, name='Theirs', asset_type='desktop')
        dev_b = RMMDevice.objects.create(organization=self.b, connection=self.conn_b, external_id='cmendpointb000000001',
                                         device_name='THEIRS', linked_asset=asset_b, data_refreshed_at=timezone.now())
        with self.assertRaises(rmm_actions.ActionRefused):
            rmm_actions.refer_fix(self.tech, self.ticket, dev_b.pk, 'key-other-0001', description='restart it',
                                  action_key='windows.service.restart@1', params={'service': 'wuauserv'})
        l1 = make_tech('helpdesk')
        grant(l1, self.a, 'l1')
        with self.assertRaises(rmm_actions.ActionRefused):
            self.propose(l1, 'windows.updates.install@1', key='key-l1-00001',
                         params={'classification': 'security', 'reboot': 'never'}, starts_in_minutes=0,
                         window_hours=4)
        self.assertEqual(self.fake.proposals, {})

    def test_unsuccessful_or_unknown_outcomes_are_never_success(self):
        for n, (status, outcome) in enumerate((('succeeded', 'uncertain'), ('succeeded', 'not_executed'),
                                              ('unknown', None), ('refused_by_endpoint', 'refused'))):
            RMMRequest.objects.update(status='failed')  # one open proposal per action and computer
            req, _ = self.propose(self.tech, 'windows.service.restart@1', params={'service': 'wuauserv'},
                                  key=f'key-outcome-{n}001')
            p = next(v for v in self.fake.proposals.values() if v['idempotency_key'].endswith(f'key-outcome-{n}001'))
            p.update(status=status, outcome=outcome)
            actions.refresh(req, force=True)
            actions.refresh(req, force=True)
            req.refresh_from_db()
            self.assertEqual(req.status, 'failed', (status, outcome))
            self.assertEqual(req.recovery_state, '')
        self.assertEqual(self.notes().count(), 4)
        v = device_panel.verification(self.ticket)
        self.assertFalse(v['all_ok'])

    def test_expired_request_is_recorded_once_and_not_polled(self):
        req, _ = self.propose(self.tech, 'windows.service.restart@1', params={'service': 'wuauserv'})
        RMMRequest.objects.filter(pk=req.pk).update(approval_expires_at=timezone.now() - timedelta(hours=1))
        req.refresh_from_db()
        self.fake.fail = lambda m, r: ('unreachable',)
        actions.refresh(req, force=True)
        actions.refresh(req, force=True)
        req.refresh_from_db()
        self.assertEqual(req.status, 'expired')
        self.assertEqual(self.notes().count(), 1)
        self.assertEqual(actions.poll_open(connection=self.conn_a), 0)

    def test_recovery_not_confirmed_when_alert_stays_open(self):
        req, _ = self.propose(self.tech, 'windows.service.restart@1', params={'service': 'wuauserv'})
        next(iter(self.fake.proposals.values())).update(status='succeeded', outcome='succeeded')
        actions.refresh(req, force=True)
        Rem0teAlertTicket.objects.create(connection=self.conn_a, organization=self.a, alert_id='cmalertopen000000001',
                                         rem0te_endpoint_id=ENDPOINT, state='open', kind='SERVICE_STOPPED',
                                         title='still stopped', last_sequence=1)
        self.assertEqual(rmm_outcomes.verify_pending(), 0)  # inside the window: still waiting
        later = timezone.now() + rmm_outcomes.RECOVERY_WINDOW + timedelta(minutes=1)
        self.assertEqual(rmm_outcomes.verify_pending(now=later), 1)
        req.refresh_from_db()
        self.assertEqual(req.recovery_state, 'not_verified')


class MonitorKindTests(Objective3Base):
    def alert(self, seq, kind, detail, alert_id='cmalertkind000000000001'):
        signed = self.fake.alert_event(pairing.organization_id(self.conn_a), seq, alert_id=alert_id,
                                       endpoint=ENDPOINT, kind=kind)
        event = signed['alert_event']
        event['alert']['detail'] = detail
        return {'alert_event': event, 'signature': rt.sign_event(event, alert=True)}

    SILENT: ClassVar[dict] = {'last_seen_at': '2026-12-24T08:00:00.000Z', 'silent_minutes': 95,
                              'threshold_minutes': 30}

    def test_not_sent_while_revision_4_inactive(self):
        self.pair(alert_kinds=list(monitor_kinds.KINDS))
        self.assertEqual({k for k, _ in pairing.kinds_not_sent(self.conn_a)}, set(monitor_kinds.KINDS))
        before = Ticket.objects.count()
        r = rt.signed_post(self.rc, EVENTS, self.alert(1, 'AGENT_SILENT', self.SILENT))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Ticket.objects.count(), before)
        self.assertFalse(Rem0teAlertTicket.objects.exists())

    @patch.object(revision4, 'ACTIVE', True)
    def test_listed_kind_opens_one_ticket_with_its_detail(self):
        self.pair(alert_kinds=['AGENT_SILENT'])
        self.assertNotIn('AGENT_SILENT', {k for k, _ in pairing.kinds_not_sent(self.conn_a)})
        before = Ticket.objects.count()
        ev = self.alert(1, 'AGENT_SILENT', self.SILENT)
        self.assertEqual(rt.signed_post(self.rc, EVENTS, ev).status_code, 200)
        self.assertEqual(rt.signed_post(self.rc, EVENTS, ev).json()['status'], 'duplicate')
        again = self.alert(2, 'AGENT_SILENT', self.SILENT)  # the same alert re-raised under a new event id
        rt.signed_post(self.rc, EVENTS, again)
        self.assertEqual(Ticket.objects.count(), before + 1)
        row = Rem0teAlertTicket.objects.get()
        self.assertEqual((row.kind, row.ticket.related_asset), ('AGENT_SILENT', self.asset))
        self.assertIn('silent_minutes: 95', row.ticket.description)
        # A kind Rem0te does not list, or a detail that does not match its schema, is not understood.
        rt.signed_post(self.rc, EVENTS, self.alert(3, 'UPTIME_LONG', {'last_boot_at': '2026-01-01T00:00:00.000Z',
                                                                      'uptime_days': 300, 'threshold_days': 30},
                                                   alert_id='cmalertkind000000000002'))
        rt.signed_post(self.rc, EVENTS, self.alert(4, 'AGENT_SILENT', {'silent_minutes': 'lots'},
                                                   alert_id='cmalertkind000000000003'))
        self.assertEqual(Ticket.objects.count(), before + 1)

    @patch.object(revision4, 'ACTIVE', True)
    def test_warranty_local_then_rem0te_shares_one_ticket(self):
        self.pair(alert_kinds=['WARRANTY_EXPIRING'])
        local = warranty_tickets.open_local(self.asset)
        self.assertIsNotNone(local)
        self.assertIsNone(warranty_tickets.open_local(self.asset))  # repeated run: nothing new
        before = Ticket.objects.count()
        detail = {'expires_on': self.asset.warranty_expiry.isoformat(), 'days_remaining': 12, 'source': 'vendor_lookup'}
        rt.signed_post(self.rc, EVENTS, self.alert(1, 'WARRANTY_EXPIRING', detail))
        self.assertEqual(Ticket.objects.count(), before)
        self.assertEqual(Rem0teAlertTicket.objects.get().ticket, local)
        self.assertEqual(MonitorTicketKey.objects.count(), 1)

    @patch.object(revision4, 'ACTIVE', True)
    def test_warranty_rem0te_then_local_shares_one_ticket(self):
        self.pair(alert_kinds=['WARRANTY_EXPIRING'])
        before = Ticket.objects.count()
        detail = {'expires_on': self.asset.warranty_expiry.isoformat(), 'days_remaining': 12, 'source': 'manual'}
        rt.signed_post(self.rc, EVENTS, self.alert(1, 'WARRANTY_EXPIRING', detail))
        self.assertEqual(Ticket.objects.count(), before + 1)
        self.assertEqual(warranty_tickets.open_local_all(), 0)
        self.assertEqual(Ticket.objects.count(), before + 1)
        key = MonitorTicketKey.objects.get()
        self.assertEqual(key.ticket, Rem0teAlertTicket.objects.get().ticket)


class TicketPanelFactsTests(Objective3Base):
    def page(self):
        return self.c.get(f'/psa/t/{self.ticket.ticket_number}/').content.decode()

    def test_facts_carry_source_age_and_unsupported_is_said(self):
        html = self.page()
        self.assertIn('data-rmm-facts', html)
        self.assertIn('data-rmm-warranty="expiring"', html)
        self.assertIn('computer inventory doesn&#x27;t share disks.', html)
        self.assertIn('utilisation are not provided by this RMM', html)
        self.assertIn('data-rmm-fact="software"', html)
        self.assertNotIn('data-rmm-stale', html)
        RMMDevice.objects.filter(pk=self.device.pk).update(data_refreshed_at=timezone.now() - timedelta(days=5))
        self.assertIn('data-rmm-stale', self.page())

    def test_warranty_states(self):
        self.assertEqual(device_panel.warranty_fact(None)['state'], 'unknown')
        self.asset.warranty_expiry = date.today() - timedelta(days=1)
        self.assertEqual(device_panel.warranty_fact(self.asset)['state'], 'expired')
        self.asset.warranty_expiry = date.today() + timedelta(days=400)
        self.assertEqual(device_panel.warranty_fact(self.asset)['state'], 'active')

    def test_monitoring_history_shown(self):
        Rem0teAlertTicket.objects.create(connection=self.conn_a, organization=self.a, alert_id='cmalerthist00000001',
                                         rem0te_endpoint_id=ENDPOINT, state='open', kind='DISK_FREE',
                                         title='C: below 10% free', last_sequence=1)
        html = self.page()
        self.assertIn('Rem0te · DISK_FREE', html)
        self.assertIn('C: below 10% free', html)

    def test_panel_queries_are_bounded_per_device(self):
        """The device facts add a small, fixed number of reads per device (no
        call to the RMM); measured against the panel without them."""
        from psa.affected import add

        def count():
            with CaptureQueriesContext(db_connection) as ctx:
                rmm_actions.panel(self.tech, self.ticket)
            return len(ctx.captured_queries)

        def without_facts():
            with patch.object(device_panel, 'security_facts', lambda *a: None), \
                    patch.object(device_panel, 'inventory_facts', lambda *a: {}), \
                    patch.object(device_panel, 'resource_facts', lambda *a: {}):
                return count()
        one, one_base = count(), without_facts()
        for n in range(3):
            asset = Asset.objects.create(organization=self.a, name=f'PC-{n}', asset_type='desktop')
            RMMDevice.objects.create(organization=self.a, connection=self.conn_a, external_id=f'cmendpointq{n}0000001',
                                     device_name=f'PC-{n}', linked_asset=asset, is_online=True,
                                     last_seen=timezone.now(), data_refreshed_at=timezone.now())
            add(self.ticket, asset.pk, self.tech)
        four, four_base = count(), without_facts()
        self.assertLessEqual(one - one_base, 10, (one, one_base))
        self.assertLessEqual((four - four_base) / 4, 10, (four, four_base))
        # The whole panel (including the existing per-action permission checks) stays bounded too.
        self.assertLessEqual((four - one) / 3, 70, (one, four))
        with patch('integrations.rem0te.client.request') as call:
            self.assertEqual(self.c.get(f'/psa/t/{self.ticket.ticket_number}/').status_code, 200)
        call.assert_not_called()
