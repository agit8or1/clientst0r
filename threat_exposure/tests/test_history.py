"""118.18 snapshots and change tracking: immutability, reproduction,
methodology vs posture (scenario 14, AI adjustment on/off counts as
methodology), comparisons, the schedule, retention, switches and isolation."""
from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from threat_exposure import snapshot_codec, snapshots
from threat_exposure.models import AssessmentSnapshot, ScoringConfig
from threat_exposure.models.history import SnapshotImmutable
from threat_exposure.scoring import examples
from threat_exposure.tests.test_findings import OVERRIDE_CONTROL, PLAIN_CONTROL, FindingsBase, answer, set_switch
from threat_exposure.tests.test_foundation import make_tech, set_system


def age(snap, days):
    AssessmentSnapshot.objects.filter(pk=snap.pk).update(taken_at=timezone.now() - timedelta(days=days))


class CodecTests(FindingsBase):
    def test_inputs_and_model_round_trip(self):
        from threat_exposure.scoring import DEFAULT_MODEL, compute, inputs_fingerprint
        inputs = examples.acme_inputs()
        model = DEFAULT_MODEL.with_changes(ai_adjustment_max=12.0)
        self.assertEqual(snapshot_codec.unpack(snapshot_codec.pack(inputs)), inputs)
        self.assertEqual(snapshot_codec.unpack(snapshot_codec.pack(model)), model)
        payload = snapshot_codec.engine_payload(compute(inputs, model))
        again = snapshot_codec.reproduce(payload)
        self.assertEqual(again.final_score, compute(inputs, model).final_score)
        self.assertEqual(payload['inputs_hash'], inputs_fingerprint(inputs))


class SnapshotTests(FindingsBase):
    def test_snapshot_is_immutable_and_reproducible(self):
        answer(self.a, PLAIN_CONTROL, 'missing')
        snap = snapshots.take(self.a, 'manual', user=self.su, reason='Baseline')
        self.assertEqual(snap.change_kind, 'initial')
        self.assertTrue(snap.payload_intact())
        snap.reason = 'changed'
        with self.assertRaises(SnapshotImmutable):
            snap.save()
        with self.assertRaises(SnapshotImmutable):
            snap.delete()
        check = snapshots.reproduction_check(AssessmentSnapshot.objects.get(pk=snap.pk))
        self.assertTrue(check['ok'], check)
        self.assertTrue(check['intact'])

    def test_change_tracking_records_controls_findings_and_technician(self):
        from threat_exposure import findings_generate, recalc
        s1 = snapshots.take(self.a, 'manual', user=self.su)
        answer(self.a, PLAIN_CONTROL, 'missing')
        recalc.recalculate(self.a, force=True)
        findings_generate.sync(self.a)
        s2 = snapshots.take(self.a, 'before_remediation', user=self.su, reason='Before MFA project')
        ch = s2.payload['changes']
        self.assertEqual(s2.previous_id, s1.pk)
        self.assertEqual(ch['technician'], self.su.username)
        self.assertEqual(ch['reason'], 'Before MFA project')
        self.assertTrue(any(c['control'] == f'{PLAIN_CONTROL}@customer' for c in ch['controls_changed']))
        self.assertIn(f'control:{PLAIN_CONTROL}@customer', ch['findings_opened'])
        self.assertEqual(s2.change_kind, 'posture')
        self.assertFalse(ch['comparison']['methodology_changed'])

    def test_scenario_14_methodology_is_told_apart_from_posture(self):
        answer(self.a, OVERRIDE_CONTROL, 'failed')
        s1 = snapshots.take(self.a, 'manual')
        cfg = ScoringConfig.get()
        weights = dict(cfg.category_weights)
        weights['identity'] += 5
        weights['external_exposure'] -= 5
        cfg.category_weights = weights
        cfg.revision += 1  # the settings page bumps it on every saved change
        cfg.save()
        s2 = snapshots.take(self.a, 'manual')
        self.assertEqual(s2.change_kind, 'methodology')
        cmp = s2.payload['changes']['comparison']
        self.assertTrue(cmp['methodology_changed'])
        self.assertEqual(cmp['posture']['delta'], 0)
        self.assertIn('category_weights', s2.payload['changes']['policy_changes'])
        self.assertGreater(s2.config_revision, s1.config_revision)
        answer(self.a, OVERRIDE_CONTROL, 'verified_effective')
        s3 = snapshots.take(self.a, 'manual')
        self.assertEqual(s3.change_kind, 'posture')
        self.assertFalse(s3.payload['changes']['comparison']['methodology_changed'])
        self.assertLess(s3.payload['changes']['comparison']['posture']['delta'], 0)  # improvement

    def test_ai_adjustment_turned_on_is_methodology(self):
        answer(self.a, PLAIN_CONTROL, 'missing')
        snapshots.take(self.a, 'manual')
        set_system(psa_ai_enabled=True)
        set_switch(ai_assistance_enabled=True, ai_adjustment_mode='suggest')
        s2 = snapshots.take(self.a, 'manual')
        self.assertEqual(s2.change_kind, 'methodology')
        self.assertIn('ai_adjustment_mode', s2.payload['changes']['policy_changes'])

    def test_switch_off_takes_nothing(self):
        set_switch(snapshots_enabled=False)
        self.assertIsNone(snapshots.take(self.a, 'manual'))
        self.assertFalse(AssessmentSnapshot.objects.exists())

    def test_scheduled_snapshots_once_a_day_and_retention(self):
        answer(self.a, PLAIN_CONTROL, 'missing')
        from threat_exposure import recalc
        recalc.recalculate(self.a, force=True)
        call_command('threat_exposure_snapshots', stdout=StringIO())
        daily = AssessmentSnapshot.objects.filter(organization=self.a, kind='daily')
        self.assertEqual(daily.count(), 1)
        self.assertEqual(snapshots.run_scheduled(), 0)  # already taken today
        self.assertFalse(AssessmentSnapshot.objects.filter(organization=self.b).exists())
        old = snapshots.take(self.a, 'manual')
        age(old, 4000)
        age(daily.first(), 3999)
        newest = snapshots.take(self.a, 'manual')
        removed = snapshots.prune()
        self.assertEqual(removed, 2)
        self.assertTrue(AssessmentSnapshot.objects.filter(pk=newest.pk).exists())

    def test_retention_keeps_the_newest(self):
        snap = snapshots.take(self.a, 'manual')
        age(snap, 4000)
        self.assertEqual(snapshots.prune(), 0)


class ComparisonTests(FindingsBase):
    def test_periods_and_custom_range(self):
        answer(self.a, OVERRIDE_CONTROL, 'failed')
        s1 = snapshots.take(self.a, 'manual')
        age(s1, 40)
        answer(self.a, OVERRIDE_CONTROL, 'verified_effective')
        s2 = snapshots.take(self.a, 'manual')
        for period in ('7d', '30d'):
            with self.subTest(period=period):
                c = snapshots.comparison(self.a, period=period)
                self.assertEqual((c['old'].pk, c['new'].pk), (s1.pk, s2.pk))
                self.assertFalse(c['earliest_available'])
                self.assertLessEqual(c['comparison']['posture']['delta'], 0)
        # 90 days: no snapshot that old, so the earliest one in the range is used.
        c = snapshots.comparison(self.a, period='90d')
        self.assertTrue(c['earliest_available'])
        self.assertEqual(c['old'].pk, s1.pk)
        today = timezone.localdate()
        self.assertIsNone(snapshots.comparison(self.a, start=today - timedelta(days=60),
                                               end=today - timedelta(days=50)))
        c = snapshots.comparison(self.a, start=today - timedelta(days=45), end=today)
        self.assertEqual((c['old'].pk, c['new'].pk), (s1.pk, s2.pk))
        self.assertIsNone(snapshots.comparison(self.a, period='12m', now=timezone.now() - timedelta(days=100)))


class HistoryPageTests(FindingsBase):
    def test_pages_render_and_take_a_snapshot(self):
        answer(self.a, PLAIN_CONTROL, 'missing')
        resp = self.client.post(reverse('threat_exposure:snapshot_new', args=[self.a.pk]),
                                {'kind': 'qbr', 'reason': 'Q4 review'})
        self.assertEqual(resp.status_code, 302)
        snap = AssessmentSnapshot.objects.get(organization=self.a)
        self.assertEqual(snap.kind, 'qbr')
        snapshots.take(self.a, 'manual')
        for url in (reverse('threat_exposure:history_home', args=[self.a.pk]),
                    reverse('threat_exposure:history_home', args=[self.a.pk]) + '?period=custom&start=2026-01-01&end=2026-12-31',
                    reverse('threat_exposure:snapshot_detail', args=[self.a.pk, snap.pk]),
                    reverse('threat_exposure:snapshot_detail', args=[self.a.pk, snap.pk]) + '?reproduce=1'):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)
        html = self.client.get(reverse('threat_exposure:snapshot_detail', args=[self.a.pk, snap.pk]) + '?reproduce=1')
        self.assertContains(html, 'Reproduced')

    def test_scenario_12_isolation(self):
        snap = snapshots.take(self.b, 'manual')
        tech = make_tech('hist-scoped', 'tech_l2', orgs=[self.a])
        self.login(tech)
        self.assertEqual(self.client.get(reverse('threat_exposure:history_home', args=[self.a.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse('threat_exposure:history_home', args=[self.b.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse('threat_exposure:snapshot_detail',
                                                 args=[self.b.pk, snap.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse('threat_exposure:snapshot_detail',
                                                 args=[self.a.pk, snap.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('threat_exposure:snapshot_new', args=[self.b.pk]),
                                          {'kind': 'manual'}).status_code, 404)
