"""118.7 identity and authentication: coverage capture per population,
enrollment versus enforcement, pre-fill from synced Microsoft 365 data and
Phase 111 access reviews, stale / disconnected sources, the
privileged-cloud-MFA override, not-applicable rules, permissions and customer
isolation, and the mapping to engine inputs."""
from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditLog
from threat_exposure.coverage import capture, engine_map, refresh
from threat_exposure import applicability
from threat_exposure.models import CategoryApplicabilityDecision, ControlAssessment, Observation
from threat_exposure.scoring import compute

from ._coverage_base import CoverageBase, control, engine_control, m365, mfa_policy, row
from .test_foundation import set_system

POP = 'Microsoft 365: all users'
ADMINS = 'Microsoft 365: administrators'


class IdentityCaptureTests(CoverageBase):
    def test_partial_mfa_coverage_is_partial(self):
        """Spec scenario 5: MFA for half the users shows partial coverage."""
        ca = control('identity-mfa-enforcement')
        saved = capture.save_answer(self.su, self.a, ca, capture.scope_kwargs('population', population='All users'),
                                    {'state': 'partially_implemented', 'coverage_numerator': 25,
                                     'coverage_denominator': 50, 'enforcement': 'enforced'})
        self.assertEqual(saved.provenance, 'manual')
        self.assertEqual(saved.scope_key, 'population:all users')
        c, _r = engine_control(self.a, 'identity-mfa-enforcement', ['identity'])
        self.assertAlmostEqual(c.credit, 0.5, places=3)
        self.assertEqual(c.status, 'partial')
        self.assertEqual(c.coverage, (25, 50))
        self.assertTrue(Observation.objects.filter(control_assessment=saved, source='manual').exists())
        log = AuditLog.objects.filter(object_type='threat_exposure.ControlAssessment', object_id=saved.pk).first()
        self.assertIsNotNone(log)
        self.assertEqual(log.extra_data['event'], 'threat_control_answered')
        self.assertEqual(log.extra_data['changed_fields']['coverage_numerator']['to'], 25)

    def test_enrollment_without_enforcement_never_full_credit(self):
        ca = control('identity-mfa-enforcement')
        capture.save_answer(self.su, self.a, ca, capture.scope_kwargs('population', population='All users'),
                            {'state': 'verified_effective', 'coverage_numerator': 50, 'coverage_denominator': 50,
                             'enforcement': 'enrolled_only'}, verify=True)
        c, _r = engine_control(self.a, 'identity-mfa-enforcement', ['identity'])
        self.assertLessEqual(c.credit, 0.5)
        self.assertIn('enrolled but not enforced', c.notes)

    def test_coverage_numbers_with_unknown_state_derive_the_state(self):
        ca = control('identity-vpn-mfa')
        saved = capture.save_answer(self.su, self.a, ca, capture.scope_kwargs('population', population='VPN users'),
                                    {'state': 'unknown', 'coverage_numerator': 22, 'coverage_denominator': 22,
                                     'enforcement': 'enforced'})
        self.assertEqual(saved.state, 'enabled_unverified')

    def test_admin_mfa_zero_coverage_triggers_override(self):
        ca = control('identity-administrative-mfa-enforcement')
        saved = capture.save_answer(self.su, self.a, ca, capture.scope_kwargs('population', population='Admins'),
                                    {'state': 'partially_implemented', 'coverage_numerator': 0,
                                     'coverage_denominator': 5, 'enforcement': 'enforced'})
        self.assertEqual(saved.state, 'missing')
        _c, result = engine_control(self.a, 'identity-administrative-mfa-enforcement', ['identity'])
        self.assertIn('privileged_cloud_without_mfa', [o.key for o in result.overrides])

    def test_partial_admin_mfa_keeps_partial_credit(self):
        ca = control('identity-administrative-mfa-enforcement')
        saved = capture.save_answer(self.su, self.a, ca, capture.scope_kwargs('population', population='Admins'),
                                    {'state': 'partially_implemented', 'coverage_numerator': 4,
                                     'coverage_denominator': 5, 'enforcement': 'enforced'})
        self.assertEqual(saved.state, 'partially_implemented')

    def test_not_applicable_needs_justification(self):
        ca = control('identity-passkeys')
        with self.assertRaises(ValidationError):
            capture.save_answer(self.su, self.a, ca, capture.scope_kwargs(), {'state': 'not_applicable'})
        saved = capture.save_answer(self.su, self.a, ca, capture.scope_kwargs(),
                                    {'state': 'not_applicable', 'justification': 'No device supports passkeys yet'})
        self.assertEqual(saved.not_applicable_by, self.su)
        c, _r = engine_control(self.a, 'identity-passkeys', ['identity'])
        self.assertEqual(c.status, 'not_applicable')

    def test_unknown_is_never_zero_credit_or_failure(self):
        ca = control('identity-password-policy')
        capture.save_answer(self.su, self.a, ca, capture.scope_kwargs(), {'state': 'unknown'})
        c, _r = engine_control(self.a, 'identity-password-policy', ['identity'])
        self.assertEqual(c.status, 'unknown')
        self.assertGreater(c.credit, 0.0)
        self.assertLess(c.credit, 0.6)

    def test_verify_needs_permission(self):
        l1 = self.tech('cov-l1', 'tech_l1')
        ca = control('identity-mfa-enforcement')
        with self.assertRaises(PermissionDenied):
            capture.save_answer(l1, self.a, ca, capture.scope_kwargs(), {'state': 'enabled_unverified'}, verify=True)
        saved = capture.save_answer(l1, self.a, ca, capture.scope_kwargs(), {'state': 'enabled_unverified'})
        self.assertEqual(saved.provenance, 'manual')
        reader = self.tech('cov-aud', 'auditor')
        with self.assertRaises(PermissionDenied):
            capture.save_answer(reader, self.a, ca, capture.scope_kwargs(), {'state': 'missing'})


class IdentityPrefillTests(CoverageBase):
    def test_m365_policy_prefills_partial_coverage_per_population(self):
        m365(self.a, users=50, policies=[mfa_policy(exclude_users=['id-1', 'id-2'])])
        summary = refresh.run('identity', self.a, self.su)
        self.assertGreaterEqual(summary['updated'], 2)
        r = row(self.a, 'identity-mfa-enforcement', population=POP)
        self.assertEqual((r.coverage_numerator, r.coverage_denominator), (48, 50))
        self.assertEqual(r.enforcement, 'enforced')
        self.assertEqual(r.state, 'partially_implemented')
        self.assertEqual(r.provenance, 'integration_observed')
        self.assertEqual(r.provenance_sources[0]['type'], 'integrations.M365Connection')
        self.assertTrue(r.source_connected)
        self.assertIsNotNone(r.observed_at)
        self.assertTrue(row(self.a, 'identity-conditional-access'))
        # Exclusions present: administrator coverage cannot be established.
        self.assertIsNone(row(self.a, 'identity-administrative-mfa-enforcement', population=ADMINS))
        c, _r = engine_control(self.a, 'identity-mfa-enforcement', ['identity'])
        self.assertAlmostEqual(c.credit, 0.96, places=2)  # partial with coverage: 1.0 x 48/50

    def test_full_policy_covers_admins_and_cloud_privileged(self):
        m365(self.a, users=10, admins=3, policies=[mfa_policy()])
        refresh.run('identity', self.a, self.su)
        r = row(self.a, 'identity-administrative-mfa-enforcement', population=ADMINS)
        self.assertEqual((r.coverage_numerator, r.coverage_denominator, r.state), (3, 3, 'enabled_unverified'))
        self.assertNotIn('reader@example.invalid', str(r.detail))

    def test_no_policy_never_proves_mfa_missing(self):
        m365(self.a, users=10, policies=[])
        refresh.run('identity', self.a, self.su)
        self.assertIsNone(row(self.a, 'identity-mfa-enforcement', population=POP))
        self.assertFalse(ControlAssessment.objects.filter(organization=self.a, state='missing').exists())

    def test_report_only_policy_is_monitoring_only(self):
        m365(self.a, users=10, policies=[mfa_policy(state='enabledForReportingButNotEnforced')])
        refresh.run('identity', self.a, self.su)
        r = row(self.a, 'identity-mfa-enforcement', population=POP)
        self.assertEqual(r.state, 'monitoring_only')

    def test_disconnected_integration_is_not_healthy(self):
        """Spec scenario 6: an integration outage never marks controls healthy."""
        m365(self.a, users=10, policies=[mfa_policy()], active=False)
        refresh.run('identity', self.a, self.su)
        r = row(self.a, 'identity-mfa-enforcement', population=POP)
        self.assertFalse(r.source_connected)
        self.assertEqual(r.display_state, 'stale')
        c, _r = engine_control(self.a, 'identity-mfa-enforcement', ['identity'])
        self.assertEqual(c.status, 'stale')
        self.assertLessEqual(c.credit, 0.2)

    def test_failed_sync_and_old_sync_are_stale(self):
        m365(self.a, users=10, policies=[mfa_policy()], status='error')
        refresh.run('identity', self.a, self.su)
        self.assertFalse(row(self.a, 'identity-mfa-enforcement', population=POP).source_connected)
        m365(self.b, users=10, policies=[mfa_policy()], when=timezone.now() - timedelta(days=30))
        refresh.run('identity', self.b, self.su)
        c, _r = engine_control(self.b, 'identity-mfa-enforcement', ['identity'])
        self.assertEqual(c.status, 'stale')

    def test_refresh_never_overwrites_a_technician_answer(self):
        m365(self.a, users=50, policies=[mfa_policy(exclude_users=['x'])])
        ca = control('identity-mfa-enforcement')
        capture.save_answer(self.su, self.a, ca, capture.scope_kwargs('population', population=POP),
                            {'state': 'verified_effective', 'coverage_numerator': 50, 'coverage_denominator': 50,
                             'enforcement': 'enforced'}, verify=True)
        summary = refresh.run('identity', self.a, self.su)
        self.assertGreaterEqual(summary['kept'], 1)
        r = row(self.a, 'identity-mfa-enforcement', population=POP)
        self.assertEqual((r.coverage_numerator, r.provenance), (50, 'technician_verified'))
        self.assertTrue(Observation.objects.filter(control_assessment=r, adapter_key='identity_local').exists())
        # A second refresh with unchanged data stores no duplicate observation.
        before = Observation.objects.filter(control_assessment=r).count()
        refresh.run('identity', self.a, self.su)
        self.assertEqual(Observation.objects.filter(control_assessment=r).count(), before)

    def test_access_review_prefill_is_documentation_evidence(self):
        from accounts.identity_models import AccessReview
        AccessReview.objects.create(organization=self.a, status='completed', due_at=timezone.now(),
                                    completed_at=timezone.now() - timedelta(days=10), kept_count=4)
        refresh.run('identity', self.a, self.su)
        r = row(self.a, 'identity-periodic-access-reviews')
        self.assertEqual(r.provenance, 'manual')
        self.assertEqual(r.state, 'partially_implemented')
        self.assertIn('not the customer', r.detail['prefill']['note'])

    def test_privileged_cloud_accounts_without_mfa_map_to_override(self):
        ca = control('cloud-saas-privileged-cloud-accounts-with-mfa')
        saved = capture.save_answer(self.su, self.a, ca, capture.scope_kwargs(),
                                    {'state': 'partially_implemented', 'coverage_numerator': 3,
                                     'coverage_denominator': 5})
        self.assertEqual(saved.state, 'missing')
        result = compute(engine_map.build_inputs(self.a, ['cloud']))
        trig = [o for o in result.overrides if o.key == 'privileged_cloud_without_mfa']
        self.assertTrue(trig)
        self.assertGreaterEqual(result.residual or result.residual_estimate, trig[0].floor)


class CategoryNotApplicableTests(CoverageBase):
    def test_request_then_approval_by_someone_else(self):
        l1 = self.tech('cov-l1', 'tech_l1')
        mgr = self.tech('cov-mgr', 'service_manager')
        with self.assertRaises(ValidationError):
            applicability.request_na(l1, self.a, 'cloud_saas', '  ')
        req = applicability.request_na(l1, self.a, 'cloud_saas', 'No cloud services at all')
        self.assertEqual(engine_map.build_inputs(self.a, ['cloud']).applicability, ())
        with self.assertRaises(PermissionDenied):
            applicability.decide(l1, req, 'approve')
        req = applicability.decide(mgr, req, 'approve')
        app = engine_map.build_inputs(self.a, ['cloud']).applicability
        self.assertEqual([(x.category, x.applicable) for x in app], [('cloud_saas', False)])
        result = compute(engine_map.build_inputs(self.a, ['cloud']))
        self.assertFalse(result.category('cloud_saas').applicable)
        applicability.decide(mgr, req, 'revoke')
        self.assertEqual(engine_map.build_inputs(self.a, ['cloud']).applicability, ())
        self.assertTrue(CategoryApplicabilityDecision.objects.filter(pk=req.pk, status='revoked').exists())  # revoking keeps the row


class IdentityViewTests(CoverageBase):
    def test_pages_render_for_every_area(self):
        m365(self.a, users=5, policies=[mfa_policy()])
        c = self.login(self.su)
        for area in ('identity', 'endpoint', 'email', 'cloud'):
            resp = c.get(reverse('threat_exposure:area', args=[self.a.pk, area]))
            self.assertEqual(resp.status_code, 200, area)
            self.assertContains(resp, 'Refresh from synced records')
        self.assertEqual(c.get(reverse('threat_exposure:area', args=[self.a.pk, 'nope'])).status_code, 404)

    def test_edit_page_saves_and_audits(self):
        c = self.login(self.su)
        url = reverse('threat_exposure:control_edit', args=[self.a.pk, 'identity', 'identity-mfa-enforcement'])
        self.assertEqual(c.get(url + '?scope_kind=population&population=VPN').status_code, 200)
        resp = c.post(url, {'scope_kind': 'population', 'population': 'VPN', 'state': 'partially_implemented',
                            'coverage_numerator': '8', 'coverage_denominator': '14', 'enforcement': 'enforced',
                            'evidence_source': 'technician', 'application': 'Payroll app'})
        self.assertEqual(resp.status_code, 302)
        r = row(self.a, 'identity-mfa-enforcement', population='VPN')
        self.assertEqual((r.coverage_numerator, r.coverage_denominator), (8, 14))
        self.assertEqual(r.detail['application'], 'Payroll app')
        bad = c.post(url, {'scope_kind': 'customer', 'state': 'not_applicable', 'evidence_source': 'technician'})
        self.assertEqual(bad.status_code, 200)
        self.assertContains(bad, 'justification')

    def test_refresh_requires_post_and_edit_permission(self):
        url = reverse('threat_exposure:area_refresh', args=[self.a.pk, 'identity'])
        c = self.login(self.su)
        self.assertEqual(c.get(url).status_code, 405)
        self.assertEqual(c.post(url).status_code, 302)
        reader = self.tech('cov-aud', 'auditor')
        c = self.login(reader)
        self.assertEqual(c.get(reverse('threat_exposure:area', args=[self.a.pk, 'identity'])).status_code, 200)
        self.assertEqual(c.post(url).status_code, 404)

    def test_scoped_technician_never_sees_other_customer(self):
        """Spec scenario 12."""
        tech = self.tech('cov-a-only', 'tech_l2', [self.a])
        c = self.login(tech)
        for area in ('identity', 'endpoint', 'email', 'cloud'):
            self.assertEqual(c.get(reverse('threat_exposure:area', args=[self.a.pk, area])).status_code, 200)
            self.assertEqual(c.get(reverse('threat_exposure:area', args=[self.b.pk, area])).status_code, 404)
        url = reverse('threat_exposure:control_edit', args=[self.b.pk, 'identity', 'identity-mfa-enforcement'])
        self.assertEqual(c.post(url, {'state': 'missing', 'evidence_source': 'technician'}).status_code, 404)
        self.assertFalse(ControlAssessment.objects.filter(organization=self.b).exists())

    def test_module_off_hides_pages(self):
        set_system(threat_exposure_enabled=False)
        c = self.login(self.su)
        self.assertEqual(c.get(reverse('threat_exposure:area', args=[self.a.pk, 'identity'])).status_code, 404)

    def test_category_na_flow_through_view(self):
        c = self.login(self.su)
        url = reverse('threat_exposure:category_na', args=[self.a.pk, 'identity'])
        c.post(url, {'action': 'request', 'category': 'identity', 'justification': 'Test'})
        req = CategoryApplicabilityDecision.objects.get(organization=self.a)
        self.assertTrue(req.is_pending)
        # The superuser may approve a request it made (no other person exists on small installs).
        c.post(url, {'action': 'approve', 'pk': req.pk})
        req.refresh_from_db()
        self.assertTrue(req.is_active)
