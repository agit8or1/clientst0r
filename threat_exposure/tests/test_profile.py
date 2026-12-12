"""118.4 business risk profile and the engine adapter (threat_exposure.inputs,
threat_exposure.recalc): build_inputs and recalculate on a synthetic
customer, empty assessments, the queue and background command, AI
adjustment, category applicability, the profile pages, pre-fill, isolation
and the template control emphasis editor."""
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from assets.models import Asset, Relationship, Service
from audit.models import AuditLog
from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE
from threat_exposure import inputs as te_inputs
from threat_exposure import recalc
from threat_exposure.models import (BusinessProcess, BusinessProfile, CategoryApplicabilityDecision,
                                    ControlAssessment, ControlDefinition, CriticalityRating,
                                    DataClassificationRecord, ExternalService, Finding, IndustryTemplate,
                                    RecalculationRequest, ScoreAdjustment, ScoreResult, ScoringConfig,
                                    ThreatExposureSettings)
from threat_exposure.scoring import inputs_fingerprint
from threat_exposure.scoring import constants as C
from threat_exposure.tests.test_foundation import make_tech, set_system

GEO = 'external-exposure-geographic-restrictions'
WAF = 'external-exposure-web-application-firewall'
PATCH = 'external-exposure-current-security-patches'


def lenient_thresholds(**extra):
    """Score small synthetic assessments: no insufficient-data cut-off."""
    st = ThreatExposureSettings.get()
    st.insufficient_completeness = 0
    st.insufficient_confidence = 0
    for k, v in extra.items():
        setattr(st, k, v)
    st.save()
    return st


def ctl(key):
    return ControlDefinition.objects.get(key=key)


def answer(org, key, state, svc=None, **kw):
    row = ControlAssessment(organization=org, control=ctl(key), state=state,
                            scope_kind='service' if svc else 'customer', external_service=svc,
                            provenance=kw.pop('provenance', 'technician_verified'),
                            observed_at=kw.pop('observed_at', timezone.now()), **kw)
    row.save()
    return row


class _Base(TestCase):
    def setUp(self):
        set_system(threat_exposure_enabled=True)
        self.a = Organization.objects.create(name='TP-A', slug='tp-a')
        self.b = Organization.objects.create(name='TP-B', slug='tp-b')
        self.su = User.objects.create_superuser('tp-su', 'su@example.invalid', 'pw')


class AdapterTests(_Base):
    def synthetic(self):
        org = self.a
        hc = IndustryTemplate.objects.get(key='healthcare')
        BusinessProfile.objects.create(organization=org, industry_template=hc, revenue_dependency='high',
                                       provenance='manual', remote_employee_count=4)
        DataClassificationRecord.objects.create(organization=org, classification='phi', present=True)
        for i in range(2):
            Asset.objects.create(organization=org, name=f'SRV{i}', asset_type='server')
        for i in range(3):
            Asset.objects.create(organization=org, name=f'LT{i}', asset_type='laptop')
        web = ExternalService.objects.create(organization=org, name='Website', app_type='public_website',
                                             exposure='internet_facing', public_access_purpose='worldwide_public',
                                             criticality='important', data_classifications=['public'])
        portal = ExternalService.objects.create(organization=org, name='Portal', app_type='employee_portal',
                                                exposure='internet_facing', public_access_purpose='employee_only',
                                                criticality='mission_critical', data_classifications=['phi'])
        answer(org, GEO, 'missing', web)
        answer(org, GEO, 'missing', portal)
        mfa = ControlDefinition.objects.filter(category='identity', is_active=True).first()
        ControlAssessment.objects.create(organization=org, control=mfa, state='partially_implemented',
                                         coverage_numerator=24, coverage_denominator=50, provenance='manual')
        Finding.objects.create(organization=org, dedup_key='portal-patch', title='Portal unpatched',
                               category='external_exposure', severity='high', external_service=portal)
        return web, portal, mfa

    def test_build_inputs_from_stored_records(self):
        web, portal, mfa = self.synthetic()
        inp = te_inputs.build_inputs(self.a, timezone.now())
        self.assertEqual(inp.profile.industry, 'healthcare')
        self.assertEqual(inp.profile.template, 'healthcare')
        self.assertEqual(inp.profile.business_impact, 4)
        self.assertEqual(inp.profile.data_sensitivity, 5)
        scopes = {s.scope_id: s for s in inp.scopes}
        self.assertEqual(scopes[f'service:{portal.pk}'].public_access_purpose, 'employee_only')
        self.assertEqual(scopes[f'service:{portal.pk}'].criticality, 5)
        self.assertEqual(scopes[f'service:{web.pk}'].data_sensitivity, 1)
        geo = [c for c in inp.controls if c.control_id == GEO]
        self.assertEqual({c.scope_id for c in geo}, {f'service:{web.pk}', f'service:{portal.pk}'})
        self.assertTrue(all(c.kind == 'geo_restriction' for c in geo))
        # stored identity row passed with its coverage; generic over categories
        ident = [c for c in inp.controls if c.control_id == mfa.key]
        self.assertEqual((ident[0].coverage_numerator, ident[0].coverage_denominator), (24, 50))
        # every applicable control without a row is Unknown, never missing
        waf = [c for c in inp.controls if c.control_id == WAF]
        self.assertEqual(len(waf), 2)
        self.assertTrue(all(c.state == C.UNKNOWN for c in waf))
        # public RDP control only for remote-desktop services
        self.assertFalse([c for c in inp.controls if c.control_id == 'external-exposure-public-remote-desktop-restricted'])
        self.assertGreater(inp.expected_controls['external_exposure'], 10)
        self.assertIn('identity', inp.expected_controls)
        self.assertEqual(len(inp.findings), 1)
        self.assertEqual(inp.findings[0].scope_id, f'service:{portal.pk}')
        self.assertEqual(inp.incidents, ())
        self.assertEqual(inp.intel, ())
        # the fingerprint is stable between runs (age comes from observed_at)
        again = te_inputs.build_inputs(self.a, timezone.now())
        self.assertEqual(inputs_fingerprint(inp), inputs_fingerprint(again))

    def test_record_counts_and_overrides(self):
        Asset.objects.create(organization=self.a, name='S', asset_type='server')
        Asset.objects.create(organization=self.b, name='S-B', asset_type='server')
        prof = BusinessProfile.objects.create(organization=self.a, count_overrides={'endpoints': 60})
        rows = {r['key']: r for r in te_inputs.effective_counts(self.a, prof)}
        self.assertEqual((rows['servers']['value'], rows['servers']['source']), (1, 'records'))
        self.assertEqual((rows['endpoints']['value'], rows['endpoints']['source']), (60, 'override'))
        self.assertEqual(rows['endpoints']['records'], 0)
        facts = te_inputs.profile_facts(self.a, prof)
        self.assertTrue(facts['has_servers'])
        self.assertIsNone(facts['has_vendors'])  # zero records is unknown, not "no vendors"

    def test_empty_assessment_is_insufficient_never_zero(self):
        row = recalc.recalculate(self.a)
        self.assertTrue(row.insufficient_data)
        self.assertIsNone(row.final_score)
        self.assertIsNone(row.engine_score)
        self.assertEqual(row.band, C.BAND_INSUFFICIENT)
        self.assertGreater(row.residual_estimate, 0)

    def test_recalculate_stores_result_and_service_scores(self):
        lenient_thresholds()
        web, portal, _mfa = self.synthetic()
        row = recalc.recalculate(self.a)
        self.assertFalse(row.insufficient_data)
        self.assertIsNotNone(row.final_score)
        self.assertGreater(row.final_score, 0)
        self.assertTrue(row.provisional)
        self.assertEqual(row.breakdown['direction'], 'higher score = higher risk')
        portal.refresh_from_db()
        self.assertIsNotNone(portal.risk_score)
        self.assertEqual(portal.detail['score']['scope_id'], f'service:{portal.pk}')
        self.assertTrue(portal.detail['score']['controls'])
        self.assertTrue(portal.detail['score']['findings'])
        # unchanged inputs are not stored again
        self.assertEqual(recalc.recalculate(self.a).pk, row.pk)
        self.assertNotEqual(recalc.recalculate(self.a, force=True).pk, row.pk)

    def test_context_aware_geo(self):
        lenient_thresholds()
        common = dict(organization=self.a, exposure='internet_facing', criticality='business_critical')
        public = ExternalService.objects.create(name='Public site', app_type='public_website',
                                                public_access_purpose='worldwide_public', **common)
        staff = ExternalService.objects.create(name='Staff app', app_type='employee_portal',
                                               public_access_purpose='employee_only', **common)
        for svc in (public, staff):
            for key in ControlDefinition.objects.filter(category='external_exposure', default_scope='service',
                                                        is_active=True).values_list('key', flat=True):
                answer(self.a, key, 'verified_effective', svc)
            ControlAssessment.objects.filter(external_service=svc, control__key__in=(
                GEO, 'external-exposure-geographic-allowlisting', 'external-exposure-source-ip-restrictions')
            ).update(state='missing')
        recalc.recalculate(self.a)
        public.refresh_from_db()
        staff.refresh_from_db()
        self.assertLess(public.risk_score, staff.risk_score)
        geo = [c for c in public.detail['score']['controls'] if c['control_id'] == GEO][0]
        self.assertEqual(geo['status'], 'not_applicable')
        geo_staff = [c for c in staff.detail['score']['controls'] if c['control_id'] == GEO][0]
        self.assertEqual(geo_staff['status'], 'missing')

    def test_service_without_answers_is_insufficient(self):
        svc = ExternalService.objects.create(organization=self.a, name='Unknown svc', app_type='api')
        recalc.recalculate(self.a)
        svc.refresh_from_db()
        self.assertIsNone(svc.risk_score)
        self.assertTrue(svc.detail['score']['insufficient'])
        self.assertIsNotNone(svc.detail['score']['estimate'])

    def test_category_applicability_needs_approval(self):
        CategoryApplicabilityDecision.objects.create(organization=self.a, category='physical',
                                                     justification='Fully remote company', status='pending')
        self.assertEqual(te_inputs.build_inputs(self.a).applicability, ())
        CategoryApplicabilityDecision.objects.filter(organization=self.a).update(status='approved', decided_by=self.su)
        app = te_inputs.build_inputs(self.a).applicability
        self.assertEqual([(x.category, x.applicable) for x in app], [('physical', False)])
        self.assertEqual(app[0].justification, 'Fully remote company')

    def test_template_emphasis_excludes_and_weights_controls(self):
        t = IndustryTemplate.objects.get(key='custom')
        t.control_overrides = {WAF: {'applicability': 'not_applicable'}, PATCH: {'weight': 9}}
        t.save()
        BusinessProfile.objects.create(organization=self.a, industry_template=t)
        ExternalService.objects.create(organization=self.a, name='S', app_type='api')
        inp = te_inputs.build_inputs(self.a)
        self.assertFalse([c for c in inp.controls if c.control_id == WAF])
        self.assertEqual({c.importance for c in inp.controls if c.control_id == PATCH}, {9.0})

    def test_ai_adjustment_applied_and_stale(self):
        lenient_thresholds()
        set_system(psa_ai_enabled=True)
        st = ThreatExposureSettings.get()
        st.ai_assistance_enabled = True
        st.ai_adjustment_mode = 'auto'
        st.save()
        self.synthetic()
        base = recalc.recalculate(self.a)
        fp = inputs_fingerprint(te_inputs.build_inputs(self.a))
        adj = ScoreAdjustment.objects.create(
            organization=self.a, result=base, mode='auto', engine_score=base.engine_score, points=5, max_points=10,
            reason='Missed factor', cited_records=['service:1'], model_version='m', prompt_version='p',
            based_on=fp)
        row = recalc.recalculate(self.a, force=True)
        self.assertEqual(row.adjustment_status, C.ADJ_STATUS_APPLIED)
        self.assertEqual(row.final_score, min(100, row.engine_score + 5))
        adj.refresh_from_db()
        self.assertEqual(adj.status, 'auto_applied')
        # answers change -> the adjustment is stale and dropped, never blocking
        answer(self.a, WAF, 'missing', ExternalService.objects.get(name='Website'))
        row2 = recalc.recalculate(self.a, force=True)
        self.assertEqual(row2.adjustment_status, C.ADJ_STATUS_STALE)
        self.assertEqual(row2.final_score, row2.engine_score)
        adj.refresh_from_db()
        self.assertEqual(adj.status, 'stale')

    def test_module_off_does_nothing(self):
        set_system(threat_exposure_enabled=False)
        self.assertIsNone(recalc.recalculate(self.a))
        self.assertIsNone(recalc.request(self.a, 'x'))
        out = StringIO()
        call_command('threat_exposure_recalculate', stdout=out)
        self.assertIn('off', out.getvalue())
        self.assertFalse(ScoreResult.objects.exists())

    def test_queue_and_background_command(self):
        recalc.request(self.a, 'test', inline=False)
        self.assertTrue(RecalculationRequest.objects.filter(organization=self.a).exists())
        st = ThreatExposureSettings.get()
        st.automated_scoring_enabled = False
        st.save()
        call_command('threat_exposure_recalculate', stdout=StringIO())
        self.assertFalse(ScoreResult.objects.exists())
        st.automated_scoring_enabled = True
        st.save()
        out = StringIO()
        call_command('threat_exposure_recalculate', stdout=out)
        self.assertIn('1 queued', out.getvalue())
        self.assertFalse(RecalculationRequest.objects.exists())
        self.assertEqual(ScoreResult.objects.filter(organization=self.a).count(), 1)
        self.assertFalse(ScoreResult.objects.filter(organization=self.b).exists())

    def test_small_customer_recalculates_after_commit(self):
        with self.captureOnCommitCallbacks(execute=True):
            recalc.request(self.a, 'saved')
        self.assertTrue(ScoreResult.objects.filter(organization=self.a).exists())
        self.assertFalse(RecalculationRequest.objects.exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ProfilePageTests(_Base):
    def setUp(self):
        super().setUp()
        self.tech = make_tech('tp-tech', 'tech_l2', orgs=[self.a])
        self.c = Client()
        self.c.force_login(self.tech)

    def url(self, name, org=None, **kw):
        return reverse(f'threat_exposure:{name}', kwargs=dict(org_id=(org or self.a).pk, **kw))

    def test_overview_and_isolation(self):
        Asset.objects.create(organization=self.a, name='S', asset_type='server')
        r = self.c.get(self.url('profile'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'From records')
        self.assertContains(r, 'No score has been calculated yet')
        for name in ('profile', 'profile_edit', 'profile_criticality', 'profile_dependencies'):
            self.assertEqual(self.c.get(self.url(name, self.b)).status_code, 404, name)
        self.assertEqual(self.c.post(self.url('recalculate', self.b)).status_code, 404)
        set_system(threat_exposure_enabled=False)
        self.assertEqual(self.c.get(self.url('profile')).status_code, 404)

    def test_reader_cannot_edit(self):
        reader = make_tech('tp-aud', 'auditor', orgs=[self.a])
        c = Client()
        c.force_login(reader)
        self.assertEqual(c.get(self.url('profile')).status_code, 200)
        self.assertEqual(c.get(self.url('profile_edit')).status_code, 404)
        self.assertEqual(c.post(self.url('profile_criticality'), {}).status_code, 404)

    def test_edit_profile_audited_and_recalculated(self):
        hc = IndustryTemplate.objects.get(key='healthcare')
        data = {'industry_template': hc.pk, 'remote_employee_count': '5', 'revenue_dependency': 'high',
                'application_access_countries': 'us, ca', 'employee_access_countries': 'US',
                'regulatory_requirements': 'HIPAA', 'has_cyber_insurance': 'true', 'count_endpoints': '40'}
        with self.captureOnCommitCallbacks(execute=True):
            r = self.c.post(self.url('profile_edit'), data)
        self.assertEqual(r.status_code, 302)
        p = BusinessProfile.objects.get(organization=self.a)
        self.assertEqual(p.application_access_countries, ['US', 'CA'])
        self.assertEqual(p.count_overrides, {'endpoints': 40})
        self.assertTrue(p.has_cyber_insurance)
        self.assertEqual(p.provenance, 'manual')
        log = AuditLog.objects.filter(extra_data__event='threat_profile_changed').latest('pk')
        self.assertIn('industry_template', log.extra_data['changed_fields'])
        self.assertTrue(ScoreResult.objects.filter(organization=self.a).exists())
        # invalid country refused
        r = self.c.post(self.url('profile_edit'), dict(data, employee_access_countries='XX1'))
        self.assertEqual(r.status_code, 200)
        # verified by a technician who may verify
        self.c.post(self.url('profile_edit'), dict(data, verified='on'))
        p.refresh_from_db()
        self.assertEqual(p.provenance, 'technician_verified')
        self.assertEqual(p.confirmed_by, self.tech)

    def test_classification_edit(self):
        svc = Service.objects.create(organization=self.a, name='EHR')
        other = Service.objects.create(organization=self.b, name='Other EHR')
        data = {'present': 'true', 'residence': 'EHR database', 'applications': [svc.pk],
                'backup_locations': 'Offsite', 'access_description': 'Clinicians', 'external_sharing': 'Labs',
                'encryption': 'both', 'retention_requirement': '7 years', 'impact_disclosure': 'severe',
                'impact_destruction': 'major', 'impact_unavailability': 'major'}
        r = self.c.post(self.url('profile_classification', key='phi'), data)
        self.assertEqual(r.status_code, 302)
        rec = DataClassificationRecord.objects.get(organization=self.a, classification='phi')
        self.assertTrue(rec.present)
        self.assertEqual(list(rec.applications.all()), [svc])
        self.assertEqual(rec.impact_disclosure, 'severe')
        r = self.c.post(self.url('profile_classification', key='phi'), dict(data, applications=[other.pk]))
        self.assertEqual(r.status_code, 200)  # another customer's service is not a choice
        self.assertEqual(self.c.get(self.url('profile_classification', key='nope')).status_code, 404)

    def test_criticality_ratings(self):
        srv = Asset.objects.create(organization=self.a, name='DC1', asset_type='server')
        foreign = Asset.objects.create(organization=self.b, name='B-DC', asset_type='server')
        r = self.c.get(self.url('profile_criticality'))
        self.assertContains(r, 'DC1')
        self.assertNotContains(r, 'B-DC')
        self.c.post(self.url('profile_criticality'), {f'crit-asset-{srv.pk}': 'mission_critical',
                                                      f'crit-asset-{foreign.pk}': 'mission_critical'})
        self.assertEqual(CriticalityRating.objects.get(asset=srv).criticality, 'mission_critical')
        self.assertFalse(CriticalityRating.objects.filter(asset=foreign).exists())
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_criticality_changed').exists())
        self.c.post(self.url('profile_criticality'), {f'crit-asset-{srv.pk}': ''})
        self.assertFalse(CriticalityRating.objects.filter(asset=srv).exists())

    def test_processes_and_dependencies(self):
        a1 = Asset.objects.create(organization=self.a, name='APP1', asset_type='server')
        a2 = Asset.objects.create(organization=self.a, name='DB1', asset_type='server')
        r = self.c.post(self.url('profile_process_new'), {'name': 'Billing', 'assets': [a1.pk],
                                                          'max_tolerable_downtime_hours': '4'})
        self.assertEqual(r.status_code, 302)
        proc = BusinessProcess.objects.get(organization=self.a, name='Billing')
        self.assertEqual(list(proc.assets.all()), [a1])
        self.c.post(self.url('profile_dependencies'), {'action': 'add', 'source': a1.pk, 'target': a2.pk})
        rel = Relationship.objects.get(organization=self.a, relation_type='depends')
        self.assertEqual((rel.source_id, rel.target_id), (a1.pk, a2.pk))
        self.assertContains(self.c.get(self.url('profile_dependencies')), 'depends on')
        self.c.post(self.url('profile_dependencies'), {'action': 'remove', 'relationship': rel.pk})
        self.assertFalse(Relationship.objects.filter(pk=rel.pk).exists())
        self.c.post(self.url('profile_process_delete', pk=proc.pk))
        self.assertFalse(BusinessProcess.objects.filter(pk=proc.pk).exists())

    def test_category_not_applicable_flow(self):
        r = self.c.post(self.url('profile_applicability'), {'action': 'request', 'category': 'physical',
                                                            'justification': ''})
        self.assertFalse(CategoryApplicabilityDecision.objects.exists())
        self.c.post(self.url('profile_applicability'), {'action': 'request', 'category': 'physical',
                                                        'justification': 'No offices'})
        dec = CategoryApplicabilityDecision.objects.get()
        self.assertEqual(dec.status, 'pending')
        # L2 cannot approve (no "Approve risk exceptions")
        self.c.post(self.url('profile_applicability'), {'action': 'approve', 'decision': dec.pk})
        dec.refresh_from_db()
        self.assertEqual(dec.status, 'pending')
        manager = make_tech('tp-mgr', 'service_manager', orgs=[self.a])
        mc = Client()
        mc.force_login(manager)
        mc.post(self.url('profile_applicability'), {'action': 'approve', 'decision': dec.pk})
        dec.refresh_from_db()
        self.assertEqual(dec.status, 'approved')
        self.assertEqual(dec.decided_by, manager)
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_category_na_approved').exists())
        self.c.post(self.url('profile_applicability'), {'action': 'revoke', 'decision': dec.pk})
        dec.refresh_from_db()
        self.assertEqual(dec.status, 'revoked')
        self.assertEqual(r.status_code, 302)

    def test_requester_cannot_approve_own(self):
        manager = make_tech('tp-mgr2', 'service_manager', orgs=[self.a])
        mc = Client()
        mc.force_login(manager)
        mc.post(self.url('profile_applicability'), {'action': 'request', 'category': 'human',
                                                    'justification': 'One-person company'})
        dec = CategoryApplicabilityDecision.objects.get()
        mc.post(self.url('profile_applicability'), {'action': 'approve', 'decision': dec.pk})
        dec.refresh_from_db()
        self.assertEqual(dec.status, 'pending')

    def test_prefill_regulatory_from_compliance(self):
        from compliance.models import ComplianceFramework, OrganizationCompliance
        fw = ComplianceFramework.objects.create(slug='tp-hipaa', name='HIPAA Security Rule')
        OrganizationCompliance.objects.create(organization=self.a, framework=fw)
        self.c.post(self.url('prefill'))
        p = BusinessProfile.objects.get(organization=self.a)
        self.assertEqual(p.regulatory_requirements, ['HIPAA Security Rule'])
        self.assertEqual(p.provenance, 'manual')
        self.assertEqual(p.provenance_sources[0]['type'], 'compliance.OrganizationCompliance')
        # never overwrites an answer a person gave
        p.regulatory_requirements = ['Own entry']
        p.save()
        self.c.post(self.url('prefill'))
        p.refresh_from_db()
        self.assertEqual(p.regulatory_requirements, ['Own entry'])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class TemplateEmphasisTests(_Base):
    def setUp(self):
        super().setUp()
        self.c = Client()
        self.c.force_login(self.su)
        self.t = IndustryTemplate.objects.get(key='legal')

    def test_edit_control_emphasis(self):
        url = reverse('threat_exposure:template_controls', kwargs={'pk': self.t.pk})
        self.assertContains(self.c.get(url), 'never claims regulatory compliance')
        rev = ScoringConfig.get().revision
        r = self.c.post(url, {f'app-{WAF}': 'required', f'w-{WAF}': '7', f'app-{GEO}': 'not_applicable'})
        self.assertEqual(r.status_code, 302)
        self.t.refresh_from_db()
        self.assertEqual(self.t.control_overrides[WAF], {'applicability': 'required', 'weight': 7})
        self.assertEqual(self.t.control_overrides[GEO], {'applicability': 'not_applicable'})
        self.assertNotIn('data-protection-data-classification-documented', self.t.control_overrides)
        self.assertGreater(ScoringConfig.get().revision, rev)
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_template_changed').exists())
        r = self.c.post(url, {f'w-{WAF}': '11'})
        self.assertEqual(r.status_code, 200)

    def test_duplicate_and_permissions(self):
        r = self.c.post(reverse('threat_exposure:template_duplicate', kwargs={'pk': self.t.pk}))
        copy = IndustryTemplate.objects.get(key='legal-custom')
        self.assertRedirects(r, reverse('threat_exposure:template_edit', kwargs={'pk': copy.pk}),
                             fetch_redirect_response=False)
        self.assertFalse(copy.is_builtin)
        self.assertEqual(copy.control_overrides, self.t.control_overrides)
        tech = make_tech('tp-t2', 'tech_l2')
        c = Client()
        c.force_login(tech)
        self.assertEqual(c.get(reverse('threat_exposure:template_controls', kwargs={'pk': self.t.pk})).status_code,
                         403)
