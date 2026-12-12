"""118.27: the optional Threat & Exposure component of the customer health
score: off by default, the inverted latest stored final score when on,
insufficient data contributing nothing (labelled), provisional results
labelled, stale results not scored, the methodology change on turning it on
or off (audited and labelled on the snapshot), and who sees it."""
from datetime import timedelta

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditLog
from core.models import Organization
from health_score import permissions, present, registry, scoring
from health_score.models import CustomerHealthSnapshot, HealthScoreConfig
from health_score.portal_views import portal_summary
from health_score.tests import TEST_MIDDLEWARE, _login, _staff
from threat_exposure.models import ScoreResult
from threat_exposure.tests.test_foundation import set_system

KEY = 'threat_exposure_risk'


def stored(org, score, *, insufficient=False, provisional=False, days_ago=0):
    row = ScoreResult.objects.create(
        organization=org, model_version='tea-2026.1', inputs_hash='x', engine_score=None if insufficient else score,
        final_score=None if insufficient else score, band='insufficient_data' if insufficient else 'moderate',
        completeness=80, confidence=70, insufficient_data=insufficient, provisional=provisional, breakdown={})
    if days_ago:
        ScoreResult.objects.filter(pk=row.pk).update(computed_at=timezone.now() - timedelta(days=days_ago))
    return row


def threat_signal(data):
    for s in data['dimensions']['security']['signals']:
        if s['key'] == KEY:
            return s
    return None


class ComponentTests(TestCase):
    def setUp(self):
        set_system(threat_exposure_enabled=True)
        self.org = Organization.objects.create(name='HS-TE', slug='hs-te')

    def config(self, on=True):
        cfg, _ = HealthScoreConfig.objects.get_or_create(organization=None)
        cfg.include_threat_exposure = on
        cfg.save()
        return cfg

    def test_registered_and_off_by_default(self):
        self.assertIn(KEY, {s.key for s in registry.all_signals()})
        self.assertFalse(HealthScoreConfig().include_threat_exposure)
        stored(self.org, 30)
        self.assertIsNone(threat_signal(scoring.compute_client(self.org)))

    def test_on_uses_inverted_latest_final_score(self):
        self.config()
        stored(self.org, 80, days_ago=3)
        stored(self.org, 30)
        sig = threat_signal(scoring.compute_client(self.org))
        self.assertEqual((sig['value'], sig['status'], sig['risk_score']), (70.0, 'warn', 30))
        self.assertEqual(sig['label_note'], '')
        self.assertIn('100 minus the risk score', sig['explanation'])

    def test_insufficient_data_contributes_nothing(self):
        self.config()
        stored(self.org, 0, insufficient=True)
        data = scoring.compute_client(self.org)
        sig = threat_signal(data)
        self.assertEqual((sig['value'], sig['status'], sig['label_note']), (None, 'unknown', 'Insufficient data'))
        self.config(False)
        off = scoring.compute_client(self.org)
        self.assertEqual(data['dimensions']['security']['value'], off['dimensions']['security']['value'])
        self.assertEqual(data['overall'], off['overall'])

    def test_no_result_is_not_scored(self):
        self.config()
        sig = threat_signal(scoring.compute_client(self.org))
        self.assertEqual((sig['value'], sig['status']), (None, 'unknown'))

    def test_provisional_is_labelled(self):
        self.config()
        stored(self.org, 40, provisional=True)
        sig = threat_signal(scoring.compute_client(self.org))
        self.assertEqual((sig['value'], sig['label_note'], sig['provisional']), (60.0, 'Provisional', True))

    def test_stale_result_not_scored(self):
        self.config()
        stored(self.org, 10, days_ago=60)
        sig = threat_signal(scoring.compute_client(self.org))
        self.assertEqual((sig['value'], sig['status']), (None, 'stale'))

    def test_module_off_leaves_it_out(self):
        self.config()
        stored(self.org, 30)
        set_system(threat_exposure_enabled=False)
        self.assertIsNone(threat_signal(scoring.compute_client(self.org)))

    def test_isolation_reads_own_customer_only(self):
        self.config()
        other = Organization.objects.create(name='HS-TE-B', slug='hs-te-b')
        stored(other, 90)
        self.assertEqual(threat_signal(scoring.compute_client(self.org))['status'], 'unknown')

    def test_methodology_change_between_snapshots(self):
        stored(self.org, 30)
        snap = scoring.compute_and_save(self.org)
        CustomerHealthSnapshot.objects.filter(pk=snap.pk).update(date=timezone.localdate() - timedelta(days=1))
        self.config()
        cur = scoring.compute_and_save(self.org)
        changes = scoring.methodology_changes(cur, scoring.previous_snapshot(cur))
        self.assertEqual([(c['key'], c['change']) for c in changes], [(KEY, 'added')])
        self.assertNotIn(KEY, [c['key'] for c in scoring.explain_change(cur, scoring.previous_snapshot(cur))])

    def test_hidden_without_threat_permission_and_in_portal(self):
        self.config()
        stored(self.org, 30)
        snap = scoring.compute_and_save(self.org)
        tech = _staff('hs-te-tech')            # no threat_view_scores
        # enabled: hidden from a technician without threat_view_scores
        self.assertIn('threat', permissions.hidden_requirements(tech, self.org))
        p = present.present(snap, tech, self.org)
        keys = [s['key'] for d in p['dimensions'] for s in d['signals']]
        self.assertNotIn(KEY, keys)
        from django.contrib.auth.models import User
        su = User.objects.create_superuser('hs-te-su', 'su@example.invalid', 'x')
        self.assertNotIn('threat', permissions.hidden_requirements(su, self.org))
        summary = portal_summary(self.org)
        self.assertIsNotNone(summary)
        self.assertTrue(all(r['value'] is None for r in summary['rows'] if r['label'] == 'Security'))


class HiddenRequirementTests(TestCase):
    """'threat' is a hidden requirement only while the component is part of the computation."""

    def setUp(self):
        set_system(threat_exposure_enabled=True)
        self.org = Organization.objects.create(name='HS-TE-H', slug='hs-te-h')
        self.tech = _staff('hs-te-hidden')

    def test_not_listed_while_off(self):
        self.assertNotIn('threat', permissions.hidden_requirements(self.tech, self.org))
        HealthScoreConfig.objects.create(organization=None, include_threat_exposure=True)
        set_system(threat_exposure_enabled=False)
        self.assertNotIn('threat', permissions.hidden_requirements(self.tech, self.org))

    def test_listed_while_enabled_without_permission(self):
        HealthScoreConfig.objects.create(organization=None, include_threat_exposure=True)
        self.assertIn('threat', permissions.hidden_requirements(self.tech, self.org))
        HealthScoreConfig.objects.create(organization=self.org, include_threat_exposure=False)
        self.assertNotIn('threat', permissions.hidden_requirements(self.tech, self.org))   # client override


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SettingsTests(TestCase):
    def setUp(self):
        set_system(threat_exposure_enabled=True, client_health_enabled=True)
        from django.contrib.auth.models import User
        self.su = User.objects.create_superuser('hs-te-admin', 'a@example.invalid', 'x')

    def test_toggle_is_recorded_as_methodology_change(self):
        c = _login(self.su)
        r = c.get(reverse('health_score:settings'))
        self.assertContains(r, 'Include Threat &amp; Exposure')
        c.post(reverse('health_score:settings'), {'include_threat_exposure': '1'})
        self.assertTrue(HealthScoreConfig.objects.get(organization=None).include_threat_exposure)
        log = AuditLog.objects.filter(extra_data__event='health_score_methodology_changed')
        self.assertEqual(log.count(), 1)
        c.post(reverse('health_score:settings'), {'include_threat_exposure': '1'})       # unchanged
        self.assertEqual(log.count(), 1)
        c.post(reverse('health_score:settings'), {})
        self.assertFalse(HealthScoreConfig.objects.get(organization=None).include_threat_exposure)
        self.assertEqual(log.count(), 2)
