"""118.11 cloud, SaaS and data protection: Microsoft Secure Score stored and
shown separately (never the risk score), pre-fill from Microsoft 365 data and
documentation, privileged cloud accounts, and the cloud page."""
from django.urls import reverse

from threat_exposure.coverage import engine_map, prefill_cloud, refresh
from threat_exposure.models import ControlAssessment, SecureScoreRecord

from ._coverage_base import CoverageBase, m365, mfa_policy, row

SCORE = {'currentScore': 41.0, 'maxScore': 82.0, 'createdDateTime': '2026-12-10T00:00:00Z'}


class SecureScoreTests(CoverageBase):
    def test_secure_score_is_stored_and_kept_separate(self):
        m365(self.a, secure_score=SCORE)
        refresh.run('cloud', self.a, self.su)
        rec = SecureScoreRecord.objects.get(organization=self.a)
        self.assertEqual((rec.current_score, rec.max_score, rec.percentage), (41.0, 82.0, 50.0))
        self.assertEqual(str(rec.score_date), '2026-12-10')
        self.assertFalse(rec.is_stale())
        # Secure Score fills no control answer and is no engine input.
        self.assertIsNone(row(self.a, 'cloud-saas-microsoft-365-security-configuration'))
        inputs = engine_map.build_inputs(self.a, ['cloud'])
        self.assertNotIn('secure score', repr(inputs).lower())
        self.assertNotIn('securescore', repr(inputs).lower())
        self.assertFalse([c for c in inputs.controls if c.control_id == 'cloud-saas-microsoft-365-security-configuration'
                          and c.state != 'unknown'])
        # A second refresh of the same score date updates the row instead of adding one.
        refresh.run('cloud', self.a, self.su)
        self.assertEqual(SecureScoreRecord.objects.filter(organization=self.a).count(), 1)

    def test_secure_score_page_says_it_is_not_the_risk_score(self):
        m365(self.a, secure_score=SCORE)
        prefill_cloud.sync_secure_scores(self.a)
        resp = self.login(self.su).get(reverse('threat_exposure:area', args=[self.a.pk, 'cloud']))
        self.assertContains(resp, 'Microsoft Secure Score (shown separately)')
        self.assertContains(resp, 'never replaces or feeds the Threat &amp; Exposure risk score')
        self.assertContains(resp, '41 of 82')

    def test_disconnected_tenant_score_is_stale(self):
        m365(self.a, secure_score=SCORE, active=False)
        prefill_cloud.sync_secure_scores(self.a)
        self.assertTrue(SecureScoreRecord.objects.get(organization=self.a).is_stale())

    def test_other_customer_score_not_shown(self):
        m365(self.b, secure_score={'currentScore': 77.0, 'maxScore': 99.0})
        prefill_cloud.sync_secure_scores(self.b)
        tech = self.tech('cov-a-cloud', 'tech_l2', [self.a])
        resp = self.login(tech).get(reverse('threat_exposure:area', args=[self.a.pk, 'cloud']))
        self.assertNotContains(resp, '77 of 99')


class CloudPrefillTests(CoverageBase):
    def test_tenant_data_and_documentation_prefill(self):
        from customer360.models import CloudService
        CloudService.objects.create(organization=self.a, platform='other', name='Accounting SaaS')
        m365(self.a, users=8, guests=2, admins=2, policies=[mfa_policy()],
             defender_alerts=[{'id': 'a1', 'severity': 'low'}])
        refresh.run('cloud', self.a, self.su)
        priv = row(self.a, 'cloud-saas-privileged-cloud-accounts-with-mfa')
        self.assertEqual((priv.coverage_numerator, priv.coverage_denominator, priv.state),
                         (2, 2, 'enabled_unverified'))
        self.assertEqual(row(self.a, 'cloud-saas-cloud-security-alerts').state, 'enabled_unverified')
        guests = row(self.a, 'cloud-saas-guest-accounts-reviewed-cloud')
        self.assertEqual((guests.state, guests.detail['guest_count']), ('unknown', 2))
        inv = row(self.a, 'cloud-saas-saas-application-inventory')
        self.assertEqual((inv.provenance, inv.evidence_source), ('manual', 'document'))
        # Only cloud and data protection rows are written by the cloud refresh.
        self.assertFalse(ControlAssessment.objects.filter(organization=self.a, control__category='identity').exists())

    def test_admins_without_any_mfa_policy_stay_unknown(self):
        m365(self.a, users=8, admins=2, policies=[])
        refresh.run('cloud', self.a, self.su)
        self.assertIsNone(row(self.a, 'cloud-saas-privileged-cloud-accounts-with-mfa'))
