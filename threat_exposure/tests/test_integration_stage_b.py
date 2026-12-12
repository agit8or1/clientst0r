"""Stage B integration (118.4-118.14): one synthetic customer with data in
every area goes through the single adapter (threat_exposure.inputs) and the
recalculation (threat_exposure.recalc), plus the unified category
not-applicable service (threat_exposure.applicability)."""
from collections import Counter
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.utils import timezone

from assets.models import Asset
from core.models import Organization
from threat_exposure import applicability, recalc
from threat_exposure import inputs as te_inputs
from threat_exposure.coverage import engine_map
from threat_exposure.models import (Assessment, BusinessProfile, CategoryApplicabilityDecision, ControlAssessment,
                                    ControlDefinition, DataClassificationRecord, ExternalService, IncidentRecord,
                                    Observation, ThreatExposureSettings)
from threat_exposure.scoring import compute
from threat_exposure.scoring import constants as C
from threat_exposure.tests.test_foundation import make_tech, set_system

AREA_CATEGORIES = ('external_exposure', 'identity', 'endpoint', 'internal_network', 'remote_access', 'email',
                   'cloud_saas', 'data_protection', 'backup', 'monitoring', 'third_party', 'human', 'physical')


def lenient():
    st = ThreatExposureSettings.get()
    st.insufficient_completeness = 0
    st.insufficient_confidence = 0
    st.save()


def first_control(category, **filters):
    return (ControlDefinition.objects.filter(category=category, is_active=True, **filters)
            .order_by('sort_order', 'key').first())


def answer(org, control, state, **kw):
    kw.setdefault('scope_kind', 'customer')
    row = ControlAssessment(organization=org, control=control, state=state, provenance='technician_verified',
                            observed_at=timezone.now(), **kw)
    row.save()
    return row


class StageBEndToEndTests(TestCase):
    def setUp(self):
        set_system(threat_exposure_enabled=True)
        self.org = Organization.objects.create(name='E2E', slug='e2e')
        self.other = Organization.objects.create(name='E2E-B', slug='e2e-b')
        self.su = User.objects.create_superuser('e2e-su', 'su@example.invalid', 'pw')

    def populate(self):
        org = self.org
        # 118.4 profile and data classification (regulated: governance shortens the review interval)
        BusinessProfile.objects.create(organization=org, revenue_dependency='high', provenance='manual',
                                       remote_employee_count=3)
        DataClassificationRecord.objects.create(organization=org, classification='phi', present=True)
        server = Asset.objects.create(organization=org, name='SRV-1', asset_type='server')
        Asset.objects.create(organization=org, name='LT-1', asset_type='laptop')
        # 118.5 exposure
        svc = ExternalService.objects.create(organization=org, name='Portal', app_type='employee_portal',
                                             exposure='internet_facing', public_access_purpose='employee_only',
                                             criticality='important')
        auth = ControlDefinition.objects.get(key='external-exposure-authentication-required')
        answer(org, auth, 'enabled_unverified', scope_kind='service', external_service=svc)
        # 118.7 identity: partial MFA coverage
        self.mfa = first_control('identity', measures_coverage=True)
        answer(org, self.mfa, 'partially_implemented', coverage_numerator=24, coverage_denominator=50)
        # 118.8 endpoint: one server row with its protection ladder
        endpoint = first_control('endpoint', uses_protection_ladder=True) or first_control('endpoint')
        answer(org, endpoint, 'partially_implemented', scope_kind='asset', asset=server,
               protection_states=['installed', 'reporting'])
        # finding candidate observation (non-scoring)
        Observation.objects.create(organization=org, control=endpoint, source='integration',
                                   adapter_key='endpoint_candidates', raw_payload={'finding_candidate': True},
                                   normalized_status='failed')
        # one customer-wide answer in every other area
        self.answered = {}
        for cat, state in (('internal_network', 'enabled_unverified'), ('remote_access', 'missing'),
                           ('email', 'verified_effective'), ('cloud_saas', 'enabled_unverified'),
                           ('data_protection', 'partially_implemented'), ('backup', 'enabled_unverified'),
                           ('monitoring', 'missing'), ('third_party', 'enabled_unverified'),
                           ('human', 'missing'), ('physical', 'enabled_unverified')):
            ctl = first_control(cat)
            self.assertIsNotNone(ctl, cat)
            answer(org, ctl, state)
            self.answered[cat] = ctl
        # 118.13 an unconfirmed standalone incident
        IncidentRecord.objects.create(organization=org, title='Suspicious sign-in', severity='high')
        # 118.14 a completed assessment (the review schedule starts from it)
        Assessment.objects.create(organization=org, status='approved',
                                  completed_at=timezone.now() - timedelta(days=10))
        # Category not applicable: physical, requested and approved by two people.
        requester = make_tech('e2e-l2', 'tech_l2')
        approver = make_tech('e2e-mgr', 'service_manager')
        req = applicability.request_na(requester, org, 'physical', 'Fully remote company, no premises.')
        applicability.decide(approver, req, 'approve')
        # another customer's data never leaks in
        answer(self.other, self.answered['email'], 'missing')
        return svc

    def test_every_area_feeds_one_adapter_without_double_counting(self):
        lenient()
        self.populate()
        inp = te_inputs.build_inputs(self.org, timezone.now())
        pairs = Counter((c.control_id, c.scope_id) for c in inp.controls)
        self.assertEqual([p for p, n in pairs.items() if n > 1], [])  # each control and scope once
        stored = ControlAssessment.objects.filter(organization=self.org)
        for row in stored:
            matches = [c for c in inp.controls if c.control_id == row.control.key and c.state == row.state]
            self.assertEqual(len(matches), 1, row.control.key)  # every stored row passed, once
        self.assertEqual({a.category for a in inp.applicability}, {'physical'})
        self.assertEqual(len(inp.incidents), 1)
        self.assertFalse(inp.incidents[0].confirmed_compromise)
        self.assertEqual(inp.findings, ())  # a finding candidate is not a finding
        self.assertEqual(inp.profile.data_sensitivity, 5)
        scopes = {s.scope_id: s for s in inp.scopes}
        server_scope = [s for k, s in scopes.items() if k.startswith('asset:')]
        self.assertEqual([s.criticality for s in server_scope], [4])
        # the per-area slice is the same rows, not a second adapter
        sliced = engine_map.build_inputs(self.org, ['identity', 'endpoint', 'email', 'cloud'])
        self.assertEqual({c.category for c in sliced.controls} - {'identity', 'endpoint', 'email', 'cloud_saas',
                                                                  'data_protection'}, set())
        self.assertEqual(Counter((c.control_id, c.scope_id) for c in sliced.controls),
                         Counter((c.control_id, c.scope_id) for c in inp.controls
                                 if c.category in ('identity', 'endpoint', 'email', 'cloud_saas',
                                                   'data_protection')))

        row = recalc.recalculate(self.org, force=True)
        self.assertFalse(row.insufficient_data)
        self.assertIsNotNone(row.final_score)
        self.assertTrue(0 < row.final_score < 100)
        result = compute(inp)
        cats = {c.category: c for c in result.categories}
        self.assertFalse(cats['physical'].applicable)
        for cat in AREA_CATEGORIES:
            if cat == 'physical':
                continue
            self.assertTrue(cats[cat].applicable, cat)
            self.assertIsNotNone(cats[cat].residual, cat)
            ids = Counter((c.control_id, c.scope_id) for c in cats[cat].controls)
            self.assertEqual([p for p, n in ids.items() if n > 1], [], cat)
        # partial MFA gives partial coverage
        mfa = [c for c in cats['identity'].controls if c.control_id == self.mfa.key][0]
        self.assertEqual(mfa.status, 'partial')
        self.assertEqual(tuple(mfa.coverage), (24, 50))
        self.assertTrue(0 < mfa.credit < 1)
        # governance: shown in "Why this score?" and the review date set from the 180-day regulated interval
        gov = row.breakdown['governance']
        self.assertTrue(gov['regulated'])
        self.assertEqual(gov['review_interval_days'], 180)
        nxt = Assessment.objects.get(organization=self.org).next_review_on
        self.assertEqual(nxt, (timezone.now() - timedelta(days=10)).date() + timedelta(days=180))

    def test_adapter_observations_feed_the_same_rows_without_double_counting(self):
        """118.24: integration adapters write observations and fill unanswered
        rows; a person's answer is kept (with a conflict), observations never
        become results of their own and finding candidates stay out."""
        from security_alerts.models import SecurityVendorConnection

        from threat_exposure.adapters import runner
        from threat_exposure.models import ObservationConflict
        lenient()
        self.populate()
        st = ThreatExposureSettings.get()
        st.integration_adapters_enabled = True
        st.save()
        before = te_inputs.build_inputs(self.org, timezone.now())
        edr = ControlDefinition.objects.get(key='monitoring-edr-monitoring')
        self.assertFalse(ControlAssessment.objects.filter(organization=self.org, control=edr).exists())
        SecurityVendorConnection.objects.create(
            organization=self.org, client_org=self.org, name='EDR console', provider='sentinelone', category='edr',
            last_sync_at=timezone.now(), last_sync_status='ok')
        # an extra integration observation that disagrees with the technician's MFA answer
        mfa_row = ControlAssessment.objects.get(organization=self.org, control=self.mfa)
        Observation.objects.create(organization=self.org, control=self.mfa, control_assessment=mfa_row,
                                   source='integration', adapter_key='identity_local', normalized_status='missing',
                                   observed_at=timezone.now(), fresh_until=timezone.now() + timedelta(days=7),
                                   raw_payload={'source_connected': True})
        runner.run_customer(self.org)
        after = te_inputs.build_inputs(self.org, timezone.now())
        pairs = Counter((c.control_id, c.scope_id) for c in after.controls)
        self.assertEqual([p for p, n in pairs.items() if n > 1], [])
        self.assertEqual(len(after.controls), len(before.controls))  # an Unknown placeholder became the row
        edr_results = [c for c in after.controls if c.control_id == edr.key]
        self.assertEqual(len(edr_results), 1)
        self.assertEqual((edr_results[0].state, edr_results[0].provenance), ('enabled_unverified',
                                                                            'integration_observed'))
        before_edr = [c for c in before.controls if c.control_id == edr.key]
        self.assertEqual([c.state for c in before_edr], [C.UNKNOWN])
        # the technician's answer is kept and the disagreement is a review task
        mfa_row.refresh_from_db()
        self.assertEqual(mfa_row.state, 'partially_implemented')
        self.assertTrue(ObservationConflict.objects.filter(control_assessment=mfa_row, status='open').exists())
        mfa = [c for c in after.controls if c.control_id == self.mfa.key][0]
        self.assertEqual((mfa.state, tuple([mfa.coverage_numerator, mfa.coverage_denominator])),
                         ('partially_implemented', (24, 50)))
        self.assertEqual(after.findings, ())  # the endpoint finding candidate is still not a finding
        row = recalc.recalculate(self.org, force=True)
        self.assertIsNotNone(row.final_score)
        # the other customer's data never leaks in
        self.assertFalse(Observation.objects.filter(organization=self.other).exists())

    def test_active_compromise_sets_floor_100(self):
        lenient()
        self.populate()
        IncidentRecord.objects.create(organization=self.org, title='Ransomware', severity='critical',
                                      status='active', confirmed_compromise=True, compromise_evidence='Ransom note')
        row = recalc.recalculate(self.org, force=True)
        self.assertEqual(row.override_floor, 100)
        self.assertEqual(row.final_score, 100)

    def test_empty_customer_is_insufficient_data(self):
        row = recalc.recalculate(self.org, force=True)
        self.assertTrue(row.insufficient_data)
        self.assertIsNone(row.final_score)
        self.assertEqual(row.band, C.BAND_INSUFFICIENT)

    def test_governance_fact_and_required_control_reach_applicability(self):
        from threat_exposure.resilience.governance import GovernanceFactors
        ctl = ControlDefinition.objects.filter(is_active=True).exclude(applies_when=[]).exclude(
            category='governance').first()
        fact = ctl.applies_when[0] if isinstance(ctl.applies_when[0], str) else None
        if fact:
            facts = dict.fromkeys(te_inputs.profile_facts(self.org))
            facts[fact] = False
            self.assertFalse(te_inputs.control_applies(ctl, facts, {}))
            self.assertTrue(te_inputs.control_applies(ctl, facts, {}, required={ctl.key}))
        merged = te_inputs.merge_governance_facts({'has_locations': None, 'has_vendors': False},
                                                  GovernanceFactors(facts={'has_locations': True,
                                                                           'has_vendors': True}))
        self.assertEqual(merged, {'has_locations': True, 'has_vendors': False})  # fills unknown only


class CategoryApplicabilityServiceTests(TestCase):
    def setUp(self):
        set_system(threat_exposure_enabled=True)
        self.org = Organization.objects.create(name='NA', slug='na')
        self.l2 = make_tech('na-l2', 'tech_l2')
        self.mgr = make_tech('na-mgr', 'service_manager')

    def test_rules(self):
        with self.assertRaises(ValidationError):
            applicability.request_na(self.l2, self.org, 'human', '   ')
        auditor = make_tech('na-aud', 'auditor')
        with self.assertRaises(PermissionDenied):
            applicability.request_na(auditor, self.org, 'human', 'Reason')
        req = applicability.request_na(self.mgr, self.org, 'human', 'One-person company')
        with self.assertRaises(ValidationError):
            applicability.request_na(self.l2, self.org, 'human', 'Again')  # one open decision per category
        with self.assertRaises(PermissionDenied):
            applicability.decide(self.mgr, req, 'approve')  # not the requester
        with self.assertRaises(PermissionDenied):
            applicability.decide(self.l2, req, 'approve')  # needs threat_approve_exceptions
        self.assertEqual(applicability.engine_applicability(self.org), ())  # pending never reaches the engine
        other = make_tech('na-mgr2', 'service_manager')
        req = applicability.decide(other, req, 'approve')
        self.assertEqual(req.status, 'approved')
        out = applicability.engine_applicability(self.org)
        self.assertEqual([(a.category, a.applicable, a.approved_by) for a in out], [('human', False, 'na-mgr2')])
        req = applicability.decide(self.l2, req, 'revoke')
        self.assertEqual(applicability.engine_applicability(self.org), ())
        with self.assertRaises(ValidationError):
            req.delete()
        rejected = applicability.request_na(self.l2, self.org, 'human', 'Second try')
        applicability.decide(self.mgr, rejected, 'reject')
        self.assertEqual(applicability.engine_applicability(self.org), ())
        self.assertEqual(CategoryApplicabilityDecision.objects.filter(organization=self.org).count(), 2)

    def test_superuser_may_approve_own_request(self):
        su = User.objects.create_superuser('na-su', 'su@example.invalid', 'pw')
        req = applicability.request_na(su, self.org, 'backup', 'No data kept at all.')
        self.assertEqual(applicability.decide(su, req, 'approve').status, 'approved')
