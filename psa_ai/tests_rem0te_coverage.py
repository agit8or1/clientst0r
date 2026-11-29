"""
Monitoring coverage for Rem0te's signed alert feed (roadmap 82.14): every
poll is a monitoring collection, a failed read opens a coverage gap, alerts
Rem0te raised inside the gap are marked delivered late (whichever path
brings them), and the missed window counts as fully recovered only when
the sequence numbers prove it: no hole from the cursor up to Rem0te's
last_sequence, nothing rejected, nothing older than the lookback cap.
Runs against the in-process Rem0te of integrations/rem0te/testing.py.
"""
from datetime import timedelta, timezone as dt_timezone

from django.contrib.contenttypes.models import ContentType
from django.utils import timezone

from events import coverage
from events import source_health as sh
from events.models import CoverageWindow, EventSettings
from events.sources import ADAPTERS as EVENT_ADAPTERS
from integrations.models import IntegrationSyncHealth
from integrations.rem0te import alerts, pairing, testing as rt

from .models import Rem0teAlertTicket
from .tests_rem0te import Rem0teBase

FEED = '/alerts/events'


def _iso(dt):
    return dt.astimezone(dt_timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


class Rem0teFeedCoverageTests(Rem0teBase):
    def org(self):
        return pairing.organization_id(self.conn_a)

    def raise_alert(self, seq, occurred, alert_id=None):
        ev = self.fake.alert_event(self.org(), seq, alert_id=alert_id or f'cmalertcov0000000000000{seq:03d}',
                                   endpoint='cmendpointa0000000000000001')
        ev['alert_event']['occurred_at'] = _iso(occurred)
        ev['signature'] = rt.sign_event(ev['alert_event'], alert=True)
        return ev

    def feed_row(self):
        ct = ContentType.objects.get_for_model(type(self.conn_a))
        return IntegrationSyncHealth.objects.get(content_type=ct, object_id=self.conn_a.pk, kind='rem0te_alerts')

    def go_down(self):
        """A good poll, then a failed one: the gap opens. Its start is moved
        ten minutes back so event times inside it are unambiguous."""
        alerts.poll(self.conn_a)
        self.fake.fail = lambda m, r: ('unreachable',) if r == FEED else None
        alerts.poll(self.conn_a)
        w = CoverageWindow.objects.get(kind='rem0te_alerts', state=coverage.COVERAGE_GAP)
        w.coverage_lost_at = timezone.now() - timedelta(minutes=10)
        w.first_failure_at = w.coverage_lost_at
        w.save()
        return w

    def come_back(self):
        self.fake.fail = None
        alerts.poll(self.conn_a)
        coverage.backfill_tick()

    def test_quiet_poll_is_a_verified_collection(self):
        alerts.poll(self.conn_a)
        row = self.feed_row()
        self.assertEqual(row.collection_outcome, sh.SUCCESS)
        self.assertEqual(row.verification, sh.V_CONNECTION_TEST)
        self.assertEqual(row.organization_id, self.a.pk)
        self.assertEqual(row.stale_after_minutes, 15)

    def test_failed_poll_opens_a_gap_with_the_reason(self):
        alerts.poll(self.conn_a)
        self.fake.fail = lambda m, r: (401, 'SIGNATURE_REJECTED', 'no') if r == FEED else None
        alerts.poll(self.conn_a)
        row = self.feed_row()
        self.assertEqual(row.collection_outcome, sh.FAILED)
        self.assertEqual(row.failure_reason, sh.AUTHENTICATION_FAILURE)
        w = CoverageWindow.objects.get(kind='rem0te_alerts')
        self.assertEqual((w.state, w.organization_id), (coverage.COVERAGE_GAP, self.a.pk))

    def test_alerts_raised_in_the_gap_are_late_and_the_window_is_proven_complete(self):
        w = self.go_down()
        during = timezone.now() - timedelta(minutes=5)
        self.raise_alert(1, during)
        self.raise_alert(2, during + timedelta(minutes=1))
        self.come_back()
        rows = list(Rem0teAlertTicket.objects.filter(connection=self.conn_a).order_by('alert_id'))
        self.assertEqual(len(rows), 2)
        for r in rows:
            self.assertTrue(r.delivered_late)
            self.assertEqual(r.coverage_window_id, w.pk)
            self.assertGreaterEqual(r.delivery_delay_seconds, 200)
            self.assertIn('Delivered late', r.ticket.description)
            self.assertTrue(EVENT_ADAPTERS['rem0te'].envelope(r)['delivered_late'])
        w.refresh_from_db()
        self.assertEqual(w.state, coverage.RECOVERED_LATE)
        self.assertEqual(w.backfill_state, 'complete')
        self.assertEqual(w.recovered_count, 2)
        self.assertFalse(w.lookback_truncated)
        self.assertTrue(w.capability['supports_history'])

    def test_alert_raised_before_the_gap_is_not_late(self):
        self.go_down()
        self.raise_alert(1, timezone.now() - timedelta(hours=2))
        self.come_back()
        r = Rem0teAlertTicket.objects.get(connection=self.conn_a)
        self.assertFalse(r.delivered_late)
        self.assertNotIn('Delivered late', r.ticket.description)
        self.assertIsNotNone(r.occurred_at)

    def test_hole_in_the_sequence_is_never_complete(self):
        w = self.go_down()
        during = timezone.now() - timedelta(minutes=5)
        self.raise_alert(1, during)
        self.raise_alert(2, during)
        self.raise_alert(3, during)
        # Rem0te no longer returns event 2 (pruned, or never sent).
        self.fake.alert_events = [e for e in self.fake.alert_events if e['alert_event']['sequence'] != 2]
        self.come_back()
        w.refresh_from_db()
        self.assertEqual(w.state, coverage.PARTIAL_RECOVERY)
        self.assertEqual(w.backfill_state, 'incomplete')

    def test_outage_longer_than_the_lookback_cap_is_partial(self):
        s = EventSettings.get()
        s.backfill_max_lookback_hours = 1
        s.save()
        w = self.go_down()
        w.coverage_lost_at = timezone.now() - timedelta(hours=3)
        w.save()
        self.raise_alert(1, timezone.now() - timedelta(minutes=5))
        self.come_back()
        w.refresh_from_db()
        self.assertEqual(w.state, coverage.PARTIAL_RECOVERY)
        self.assertTrue(w.lookback_truncated)

    def test_backfill_disabled_resolves_without_history(self):
        s = EventSettings.get()
        s.backfill_enabled = False
        s.save()
        w = self.go_down()
        self.raise_alert(1, timezone.now() - timedelta(minutes=5))
        self.come_back()
        w.refresh_from_db()
        self.assertEqual((w.state, w.backfill_state), (coverage.PARTIAL_RECOVERY, 'disabled'))

    def test_refused_pairing_records_a_failed_read_instead_of_going_quiet(self):
        alerts.poll(self.conn_a)
        self.fake.fail = lambda m, r: (401, 'KEY_UNKNOWN', 'unknown key') if r == '/capabilities' else None
        pairing.check(self.conn_a)
        self.conn_a.refresh_from_db()
        self.assertFalse(pairing.is_processor(self.conn_a))
        from integrations.rem0te import reconcile
        reconcile.reconcile(self.conn_a)
        row = self.feed_row()
        self.assertEqual(row.collection_outcome, sh.FAILED)
        self.assertEqual(row.failure_reason, sh.AUTHENTICATION_FAILURE)
        self.assertTrue(CoverageWindow.objects.filter(kind='rem0te_alerts', state=coverage.COVERAGE_GAP).exists())

    def test_never_polled_connection_has_no_feed_source(self):
        self.fake.fail = lambda m, r: (401, 'KEY_UNKNOWN', 'unknown key') if r == '/capabilities' else None
        pairing.check(self.conn_b)
        self.conn_b.refresh_from_db()
        alerts.poll(self.conn_b)
        ct = ContentType.objects.get_for_model(type(self.conn_b))
        self.assertFalse(IntegrationSyncHealth.objects.filter(content_type=ct, object_id=self.conn_b.pk,
                                                              kind='rem0te_alerts').exists())

    def test_capability_is_declared_and_provable(self):
        cap = coverage.Rem0teAlertsBackfill(self.conn_a).capability
        self.assertTrue(cap.can_prove_complete())
        self.assertEqual(cap.max_lookback, timedelta(hours=EventSettings.get().backfill_max_lookback_hours))
        self.assertTrue(coverage.Rem0teAlertsBackfill(self.conn_a).can_fetch())

    def test_foreign_event_in_the_feed_is_skipped_not_counted_missing(self):
        w = self.go_down()
        during = timezone.now() - timedelta(minutes=5)
        self.raise_alert(1, during)
        foreign = self.raise_alert(2, during)
        foreign['alert_event']['organization_id'] = self.org()  # still in this feed...
        foreign['alert_event']['peer_id'] = 'someone-else'       # ...but for another peer
        foreign['signature'] = rt.sign_event(foreign['alert_event'], alert=True)
        self.come_back()
        w.refresh_from_db()
        self.assertEqual(Rem0teAlertTicket.objects.filter(connection=self.conn_a).count(), 1)
        self.assertEqual(w.state, coverage.RECOVERED_LATE)
