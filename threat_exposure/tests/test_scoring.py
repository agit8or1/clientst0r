"""Unit tests for the pure scoring engine (118.3). No database: plain unittest.TestCase."""

import json
import os
import unittest
from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta

from threat_exposure.scoring import (
    DEFAULT_MODEL, AssessmentInputs, CategoryApplicability, ControlResult, CustomerProfile, Finding, Incident,
    OverrideRule, ProposedChange, Scope, ScoreAdjustment, ThreatIntelMatch, band_for, compare, compute, direction,
    explain, inputs_fingerprint, project, round_score,
)
from threat_exposure.scoring import constants as C
from threat_exposure.scoring.examples import acme_inputs, acme_report

AS_OF = datetime(2026, 12, 1, 12, 0, 0)
TV = C.PROVENANCE_TECHNICIAN_VERIFIED


def ctl(cid, cat=C.IDENTITY, state=C.VERIFIED_EFFECTIVE, scope=None, **kw):
    kw.setdefault('evidence_age_days', 1)
    kw.setdefault('evidence_confidence', 1.0)
    kw.setdefault('provenance', TV)
    return ControlResult(control_id=cid, category=cat, state=state, scope_id=scope, **kw)


def full_inputs(state=C.VERIFIED_EFFECTIVE, **kw):
    """One verified control per category, customer-wide: a complete, confident assessment."""
    controls = tuple(ctl('c-%s' % cat, cat, state) for cat in C.CATEGORIES)
    kw.setdefault('as_of', AS_OF)
    return AssessmentInputs(controls=controls, **kw)


def credit_of(result, control_id, scope_id=None):
    for cat in result.categories:
        for c in cat.controls:
            if c.control_id == control_id and c.scope_id == scope_id:
                return c
    raise AssertionError('control %s not in result' % control_id)


class BandBoundaryTests(unittest.TestCase):
    def test_every_band_boundary(self):
        cases = [(0, C.BAND_MINIMAL), (19, C.BAND_MINIMAL), (20, C.BAND_LOW), (34, C.BAND_LOW),
                 (35, C.BAND_MODERATE), (49, C.BAND_MODERATE), (50, C.BAND_ELEVATED), (69, C.BAND_ELEVATED),
                 (70, C.BAND_HIGH), (84, C.BAND_HIGH), (85, C.BAND_CRITICAL), (100, C.BAND_CRITICAL)]
        for score, band in cases:
            with self.subTest(score=score):
                self.assertEqual(band_for(score), band)

    def test_rounding_is_half_up_at_boundaries(self):
        self.assertEqual(round_score(19.5), 20)
        self.assertEqual(band_for(19.49), C.BAND_MINIMAL)
        self.assertEqual(band_for(19.5), C.BAND_LOW)
        self.assertEqual(band_for(84.5), C.BAND_CRITICAL)
        self.assertEqual(round_score(-4), 0)
        self.assertEqual(round_score(140), 100)

    def test_none_is_insufficient_data(self):
        self.assertEqual(band_for(None), C.BAND_INSUFFICIENT)

    def test_custom_thresholds(self):
        model = DEFAULT_MODEL.with_changes(band_thresholds=((90, C.BAND_CRITICAL), (0, C.BAND_MINIMAL)))
        self.assertEqual(band_for(89, model), C.BAND_MINIMAL)
        self.assertEqual(band_for(90, model), C.BAND_CRITICAL)


class DirectionTests(unittest.TestCase):
    def test_decrease_is_improvement(self):
        d = direction(85, 45)
        self.assertEqual(d.direction, C.DIRECTION_IMPROVEMENT)
        self.assertEqual(d.delta, -40)
        self.assertEqual(d.points, 40)

    def test_increase_is_deterioration(self):
        self.assertEqual(direction(20, 65).direction, C.DIRECTION_DETERIORATION)

    def test_unchanged_and_unknown(self):
        self.assertEqual(direction(50, 50).direction, C.DIRECTION_UNCHANGED)
        self.assertEqual(direction(None, 50).direction, 'unknown')

    def test_more_safeguards_never_raise_the_score(self):
        weak = compute(full_inputs(C.MISSING), explain=False)
        strong = compute(full_inputs(C.VERIFIED_EFFECTIVE), explain=False)
        self.assertLess(strong.residual, weak.residual)
        self.assertLessEqual(strong.residual, strong.inherent)
        self.assertEqual(direction(weak.residual, strong.residual).direction, C.DIRECTION_IMPROVEMENT)

    def test_state_order_is_monotonic(self):
        order = [C.VERIFIED_EFFECTIVE, C.ENABLED_UNVERIFIED, C.PARTIALLY_IMPLEMENTED, C.MONITORING_ONLY,
                 C.MISCONFIGURED, C.MISSING]
        scores = [compute(full_inputs(s), explain=False).residual_exact for s in order]
        self.assertEqual(scores, sorted(scores))


class WeightingTests(unittest.TestCase):
    def test_default_weights_sum_to_100(self):
        self.assertEqual(sum(C.DEFAULT_CATEGORY_WEIGHTS.values()), 100)
        self.assertEqual(C.DEFAULT_CATEGORY_WEIGHTS[C.EXTERNAL_EXPOSURE], 18)
        self.assertEqual(C.DEFAULT_CATEGORY_WEIGHTS[C.PHYSICAL], 1)

    def test_heavier_category_moves_score_more(self):
        base = full_inputs()
        def fail(cat):
            controls = tuple(replace(c, state=C.MISSING) if c.category == cat else c for c in base.controls)
            return compute(replace(base, controls=controls), explain=False).residual_exact
        self.assertGreater(fail(C.EXTERNAL_EXPOSURE), fail(C.PHYSICAL))

    def test_normalized_weights_sum_to_one(self):
        r = compute(full_inputs(), explain=False)
        self.assertAlmostEqual(sum(c.normalized_weight for c in r.categories), 1.0)

    def test_custom_weights(self):
        weights = dict(C.DEFAULT_CATEGORY_WEIGHTS, physical=60)
        model = DEFAULT_MODEL.with_changes(category_weights=weights, version='custom')
        r = compute(full_inputs(), model, explain=False)
        self.assertAlmostEqual(r.category(C.PHYSICAL).normalized_weight, 60 / 159)
        self.assertEqual(r.model_version, 'custom')

    def test_invalid_model_rejected(self):
        with self.assertRaises(ValueError):
            compute(full_inputs(), DEFAULT_MODEL.with_changes(category_weights={C.IDENTITY: 0}))
        with self.assertRaises(ValueError):
            compute(full_inputs(), DEFAULT_MODEL.with_changes(unknown_mode='optimistic'))
        with self.assertRaises(ValueError):
            compute(full_inputs(), DEFAULT_MODEL.with_changes(enrolled_only_factor=1.0))


class NotApplicableTests(unittest.TestCase):
    def test_justified_category_is_removed_and_weights_renormalized(self):
        na = (CategoryApplicability(C.PHYSICAL, applicable=False, justification='Fully remote company, no office'),)
        r = compute(full_inputs(applicability=na), explain=False)
        phys = r.category(C.PHYSICAL)
        self.assertFalse(phys.applicable)
        self.assertEqual(phys.band, C.BAND_NOT_APPLICABLE)
        self.assertEqual(phys.normalized_weight, 0)
        self.assertAlmostEqual(r.category(C.EXTERNAL_EXPOSURE).normalized_weight, 18 / 99)
        self.assertAlmostEqual(sum(c.normalized_weight for c in r.categories), 1.0)
        self.assertEqual(r.unjustified_not_applicable, ())

    def test_unjustified_category_is_reported_and_still_scored(self):
        na = (CategoryApplicability(C.PHYSICAL, applicable=False, justification='  '),)
        r = compute(full_inputs(applicability=na), explain=False)
        self.assertTrue(r.category(C.PHYSICAL).applicable)
        self.assertIn(C.PHYSICAL, r.unjustified_not_applicable)

    def test_unjustified_control_na_is_unknown(self):
        inputs = full_inputs()
        controls = inputs.controls + (ctl('x', C.IDENTITY, C.NOT_APPLICABLE),
                                      ctl('y', C.IDENTITY, C.NOT_APPLICABLE, justification='No guest accounts'))
        r = compute(replace(inputs, controls=controls))
        self.assertEqual(credit_of(r, 'x').status, 'unknown')
        self.assertEqual(credit_of(r, 'y').status, 'not_applicable')
        self.assertIn('control:x', r.unjustified_not_applicable)


class UnknownTests(unittest.TestCase):
    def test_unknown_never_counts_as_secure(self):
        for mode in C.UNKNOWN_MODES:
            model = DEFAULT_MODEL.with_changes(unknown_mode=mode)
            unknown = compute(full_inputs(C.UNKNOWN), model, explain=False)
            unverified = compute(full_inputs(C.ENABLED_UNVERIFIED), model, explain=False)
            verified = compute(full_inputs(C.VERIFIED_EFFECTIVE), model, explain=False)
            with self.subTest(mode=mode):
                self.assertGreater(unknown.residual_estimate, unverified.residual_estimate)
                self.assertGreater(unknown.residual_estimate, verified.residual_estimate)

    def test_unknown_mode_is_configurable_and_conservative(self):
        scores = [compute(full_inputs(C.UNKNOWN), DEFAULT_MODEL.with_changes(unknown_mode=m),
                          explain=False).residual_exact for m in C.UNKNOWN_MODES]
        self.assertEqual(scores, sorted(scores, reverse=True))  # pessimistic > conservative > neutral

    def test_unknown_raises_uncertainty(self):
        known = compute(full_inputs(), explain=False)
        unknown = compute(full_inputs(C.UNKNOWN), explain=False)
        self.assertEqual(known.uncertainty, 0)
        self.assertGreater(unknown.uncertainty, known.uncertainty)
        self.assertLessEqual(unknown.uncertainty_low, unknown.residual_estimate)
        self.assertGreaterEqual(unknown.uncertainty_high, unknown.residual_estimate)

    def test_all_unknown_is_insufficient_data(self):
        r = compute(full_inputs(C.UNKNOWN), explain=False)
        self.assertTrue(r.insufficient)
        self.assertIsNone(r.residual)
        self.assertEqual(r.band, C.BAND_INSUFFICIENT)
        self.assertEqual(r.completeness, 0)
        self.assertGreater(r.residual_estimate, 0)

    def test_partially_answered_is_provisional(self):
        inputs = full_inputs()
        controls = tuple(replace(c, state=C.UNKNOWN) if i % 2 else c for i, c in enumerate(inputs.controls))
        r = compute(replace(inputs, controls=controls), explain=False)
        self.assertFalse(r.insufficient)
        self.assertTrue(r.provisional)
        self.assertIsNotNone(r.residual)

    def test_complete_verified_assessment_is_not_provisional(self):
        r = compute(full_inputs(), explain=False)
        self.assertFalse(r.provisional, r.provisional_reasons)
        self.assertEqual(r.completeness, 100)

    def test_unknown_is_not_a_confirmed_failure(self):
        rule = 'control:x'
        inputs = AssessmentInputs(controls=(ctl('x', C.REMOTE_ACCESS, C.UNKNOWN,
                                                override_key=C.OVERRIDE_PUBLIC_RDP_NO_MFA),), as_of=AS_OF)
        r = compute(inputs)
        self.assertEqual(r.overrides, ())
        self.assertNotIn('x', r.category(C.REMOTE_ACCESS).missing_safeguards)
        self.assertIn('x', r.category(C.REMOTE_ACCESS).unknown_controls)
        self.assertNotIn(rule, [o.source_ref for o in r.overrides])


class LadderAndFreshnessTests(unittest.TestCase):
    def test_installed_only_gets_partial_credit(self):
        r = compute(AssessmentInputs(controls=(
            ctl('edr', C.ENDPOINT, C.VERIFIED_EFFECTIVE, protection_states=(C.PURCHASED, C.INSTALLED)),),
            as_of=AS_OF))
        self.assertEqual(credit_of(r, 'edr').credit, DEFAULT_MODEL.ladder_credits[C.INSTALLED])

    def test_verified_effective_ladder_gets_full_credit(self):
        full = tuple(C.PROTECTION_LADDER)
        r = compute(AssessmentInputs(controls=(ctl('edr', C.ENDPOINT, C.VERIFIED_EFFECTIVE,
                                                   protection_states=full),), as_of=AS_OF))
        self.assertEqual(credit_of(r, 'edr').credit, 1.0)

    def test_ladder_gap_stops_credit(self):
        # verified_effective claimed but not running: credit stops at "installed".
        flags = (C.INSTALLED, C.REPORTING, C.UPDATED, C.LADDER_VERIFIED_EFFECTIVE)
        r = compute(AssessmentInputs(controls=(ctl('edr', C.ENDPOINT, C.VERIFIED_EFFECTIVE,
                                                   protection_states=flags),), as_of=AS_OF))
        self.assertEqual(credit_of(r, 'edr').credit, DEFAULT_MODEL.ladder_credits[C.INSTALLED])

    def test_stale_definitions_lose_credit(self):
        not_updated = (C.INSTALLED, C.RUNNING, C.REPORTING)
        updated = not_updated + (C.UPDATED, C.CONFIGURED, C.ENFORCED, C.LADDER_VERIFIED_EFFECTIVE)
        r1 = compute(AssessmentInputs(controls=(ctl('av', C.ENDPOINT, protection_states=not_updated),),
                                      as_of=AS_OF))
        r2 = compute(AssessmentInputs(controls=(ctl('av', C.ENDPOINT, protection_states=updated),), as_of=AS_OF))
        self.assertLess(credit_of(r1, 'av').credit, credit_of(r2, 'av').credit)
        self.assertLess(credit_of(r1, 'av').credit, 1.0)
        self.assertGreater(r1.residual_exact, r2.residual_exact)

    def test_expired_evidence_is_stale(self):
        old = ctl('mfa', C.IDENTITY, evidence_source='integration', evidence_age_days=30)
        fresh = ctl('mfa', C.IDENTITY, evidence_source='integration', evidence_age_days=3)
        ro = compute(AssessmentInputs(controls=(old,), as_of=AS_OF))
        rf = compute(AssessmentInputs(controls=(fresh,), as_of=AS_OF))
        self.assertEqual(credit_of(ro, 'mfa').effective_state, C.STALE)
        self.assertEqual(credit_of(ro, 'mfa').confidence, 0)
        self.assertLess(credit_of(ro, 'mfa').credit, credit_of(rf, 'mfa').credit)

    def test_observed_at_uses_the_passed_time(self):
        c = ctl('mfa', C.IDENTITY, evidence_source='technician', evidence_age_days=None,
                observed_at=AS_OF - timedelta(days=200))
        r = compute(AssessmentInputs(controls=(c,), as_of=AS_OF))
        self.assertEqual(credit_of(r, 'mfa').effective_state, C.STALE)
        r2 = compute(AssessmentInputs(controls=(c,), as_of=AS_OF - timedelta(days=100)))
        self.assertEqual(credit_of(r2, 'mfa').effective_state, C.VERIFIED_EFFECTIVE)

    def test_fresher_evidence_has_higher_confidence(self):
        a = compute(AssessmentInputs(controls=(ctl('m', evidence_age_days=1),), as_of=AS_OF))
        b = compute(AssessmentInputs(controls=(ctl('m', evidence_age_days=150),), as_of=AS_OF))
        self.assertGreater(credit_of(a, 'm').confidence, credit_of(b, 'm').confidence)

    def test_disconnected_integration_observation_is_not_healthy(self):
        c = ctl('edr', C.ENDPOINT, C.VERIFIED_EFFECTIVE, evidence_source='integration', evidence_age_days=1,
                source_connected=False)
        r = compute(AssessmentInputs(controls=(c,), as_of=AS_OF))
        e = credit_of(r, 'edr')
        self.assertEqual(e.status, 'stale')
        self.assertNotIn('edr', r.category(C.ENDPOINT).effective_safeguards)
        self.assertLessEqual(e.credit, DEFAULT_MODEL.state_credits[C.STALE])

    def test_stale_negative_observation_stays_negative(self):
        c = ctl('backup', C.BACKUP, C.MISSING, evidence_age_days=900)
        r = compute(AssessmentInputs(controls=(c,), as_of=AS_OF))
        self.assertEqual(credit_of(r, 'backup').effective_state, C.MISSING)


class CoverageTests(unittest.TestCase):
    def test_partial_mfa_coverage_gets_partial_credit(self):
        c = ctl('mfa', state=C.PARTIALLY_IMPLEMENTED, coverage_numerator=24, coverage_denominator=50,
                enforcement=C.ENFORCEMENT_ENFORCED)
        r = compute(AssessmentInputs(controls=(c,), as_of=AS_OF))
        self.assertAlmostEqual(credit_of(r, 'mfa').credit, 0.48)
        self.assertEqual(credit_of(r, 'mfa').coverage, (24, 50))

    def test_enrollment_without_enforcement_is_not_full_credit(self):
        enrolled = ctl('mfa', state=C.VERIFIED_EFFECTIVE, coverage_numerator=50, coverage_denominator=50,
                       enforcement=C.ENFORCEMENT_ENROLLED_ONLY)
        enforced = replace(enrolled, enforcement=C.ENFORCEMENT_ENFORCED)
        r1 = compute(AssessmentInputs(controls=(enrolled,), as_of=AS_OF))
        r2 = compute(AssessmentInputs(controls=(enforced,), as_of=AS_OF))
        self.assertLess(credit_of(r1, 'mfa').credit, 1.0)
        self.assertEqual(credit_of(r2, 'mfa').credit, 1.0)
        self.assertIn('enrolled but not enforced', credit_of(r1, 'mfa').notes)


class ConcentrationTests(unittest.TestCase):
    def test_worst_asset_is_not_diluted(self):
        server = Scope('srv', 'Exposed server', criticality=5, exposure=C.EXPOSURE_INTERNET_FACING)
        bad = ctl('patch', C.ENDPOINT, C.FAILED, 'srv')
        alone = compute(AssessmentInputs(scopes=(server,), controls=(bad,), as_of=AS_OF), explain=False)
        many_scopes = (server,) + tuple(Scope('ws%03d' % i, criticality=2) for i in range(300))
        many_controls = (bad,) + tuple(ctl('patch', C.ENDPOINT, C.VERIFIED_EFFECTIVE, 'ws%03d' % i)
                                       for i in range(300))
        crowd = compute(AssessmentInputs(scopes=many_scopes, controls=many_controls, as_of=AS_OF), explain=False)
        cat_alone = alone.category(C.ENDPOINT).residual
        cat_crowd = crowd.category(C.ENDPOINT).residual
        self.assertGreaterEqual(cat_crowd, DEFAULT_MODEL.scope_concentration * cat_alone)
        self.assertEqual(crowd.scope('srv').residual, alone.scope('srv').residual)


class DuplicateFindingTests(unittest.TestCase):
    def test_same_dedup_key_counts_once(self):
        f1 = Finding('a', C.EXTERNAL_EXPOSURE, C.SEVERITY_CRITICAL, None, 'Missing patch', dedup_key='cve-1')
        f2 = Finding('b', C.ENDPOINT, C.SEVERITY_HIGH, None, 'Missing patch', dedup_key='cve-1', source='scan')
        base = full_inputs()
        one = compute(replace(base, findings=(f1,)), explain=False)
        two = compute(replace(base, findings=(f1, f2)), explain=False)
        self.assertAlmostEqual(one.residual_exact, two.residual_exact)
        self.assertEqual(len(two.findings), 1)
        self.assertEqual(two.findings[0].finding_id, 'a')
        self.assertEqual(two.findings[0].merged_ids, ('b',))

    def test_intel_and_finding_with_same_key_count_once(self):
        f = Finding('a', C.ENDPOINT, C.SEVERITY_HIGH, None, dedup_key='CVE-2026-1:')
        m = ThreatIntelMatch('m1', 'CVE-2026-1', None, C.INTEL_CONFIRMED_AFFECTED, severity=C.SEVERITY_HIGH)
        r = compute(replace(full_inputs(), findings=(f,), intel=(m,)), explain=False)
        self.assertEqual(len(r.findings), 1)

    def test_distinct_keys_both_count(self):
        f1 = Finding('a', C.ENDPOINT, C.SEVERITY_HIGH)
        f2 = Finding('b', C.ENDPOINT, C.SEVERITY_HIGH)
        one = compute(replace(full_inputs(), findings=(f1,)), explain=False)
        two = compute(replace(full_inputs(), findings=(f1, f2)), explain=False)
        self.assertGreater(two.residual_exact, one.residual_exact)

    def test_reopened_finding_counts_again(self):
        f = Finding('a', C.ENDPOINT, C.SEVERITY_HIGH, status=C.FINDING_REMEDIATED_VERIFIED)
        closed = compute(replace(full_inputs(), findings=(f,)), explain=False)
        reopened = compute(replace(full_inputs(), findings=(replace(f, status=C.FINDING_REOPENED),)), explain=False)
        self.assertGreater(reopened.residual_exact, closed.residual_exact)


class AcceptedRiskTests(unittest.TestCase):
    def test_accepted_control_keeps_technical_contribution(self):
        base = AssessmentInputs(controls=(ctl('m', state=C.MISSING),), as_of=AS_OF)
        accepted_flag = AssessmentInputs(controls=(ctl('m', state=C.MISSING, accepted_risk=True),), as_of=AS_OF)
        accepted_state = AssessmentInputs(controls=(ctl('m', state=C.ACCEPTED_RISK, underlying_state=C.MISSING),),
                                          as_of=AS_OF)
        r0, r1, r2 = (compute(i, explain=False) for i in (base, accepted_flag, accepted_state))
        self.assertEqual(r0.residual_exact, r1.residual_exact)
        self.assertEqual(r0.residual_exact, r2.residual_exact)
        self.assertIn('control:m', r1.accepted_risks)
        self.assertIn('control:m', r2.accepted_risks)

    def test_accepted_state_without_underlying_is_treated_as_missing(self):
        r = compute(AssessmentInputs(controls=(ctl('m', state=C.ACCEPTED_RISK),), as_of=AS_OF))
        self.assertEqual(credit_of(r, 'm').effective_state, C.MISSING)
        self.assertTrue(credit_of(r, 'm').accepted_risk)

    def test_accepted_finding_keeps_its_score(self):
        f = Finding('a', C.ENDPOINT, C.SEVERITY_HIGH)
        r1 = compute(replace(full_inputs(), findings=(f,)), explain=False)
        r2 = compute(replace(full_inputs(), findings=(replace(f, accepted_risk=True),)), explain=False)
        self.assertEqual(r1.residual_exact, r2.residual_exact)
        self.assertIn('finding:a', r2.accepted_risks)


class CompensatingTests(unittest.TestCase):
    def test_compensating_state_gets_configurable_partial_credit(self):
        r = compute(AssessmentInputs(controls=(ctl('c', state=C.COMPENSATING_CONTROL),), as_of=AS_OF))
        self.assertEqual(credit_of(r, 'c').credit, 0.5)
        model = DEFAULT_MODEL.with_changes(compensating_credit=0.3)
        r = compute(AssessmentInputs(controls=(ctl('c', state=C.COMPENSATING_CONTROL),), as_of=AS_OF), model)
        self.assertEqual(credit_of(r, 'c').credit, 0.3)

    def test_compensating_flag_lifts_a_missing_control(self):
        r = compute(AssessmentInputs(controls=(ctl('c', state=C.MISSING, compensating=True),), as_of=AS_OF))
        self.assertEqual(credit_of(r, 'c').credit, 0.5)
        self.assertEqual(credit_of(r, 'c').status, 'compensating')

    def test_compensating_never_reaches_full_credit(self):
        with self.assertRaises(ValueError):
            compute(full_inputs(), DEFAULT_MODEL.with_changes(compensating_credit=1.0))


class OverrideTests(unittest.TestCase):
    def setUp(self):
        self.web = Scope('web', 'Web server', criticality=2, exposure=C.EXPOSURE_INTERNET_FACING)
        self.base = replace(full_inputs(), scopes=(self.web,))

    def _with(self, **kw):
        return compute(replace(self.base, **kw))

    def test_default_floors(self):
        floors = {r.key: r.floor for r in DEFAULT_MODEL.override_rules}
        self.assertEqual(floors, {
            C.OVERRIDE_ACTIVE_COMPROMISE: 100, C.OVERRIDE_KEV_INTERNET_FACING: 95, C.OVERRIDE_PUBLIC_RDP_NO_MFA: 95,
            C.OVERRIDE_UNAUTH_PUBLIC_ADMIN: 95, C.OVERRIDE_NO_RECOVERABLE_BACKUPS: 85,
            C.OVERRIDE_PRIVILEGED_CLOUD_NO_MFA: 80, C.OVERRIDE_UNSUPPORTED_INTERNET_SERVER: 80,
        })

    def test_active_compromise_sets_floor_100(self):
        r = self._with(incidents=(Incident('i1', 'web', C.SEVERITY_CRITICAL, confirmed_compromise=True,
                                           title='Webshell found'),))
        self.assertEqual(r.residual, 100)
        self.assertEqual(r.band, C.BAND_CRITICAL)
        o = r.overrides[0]
        self.assertEqual((o.key, o.asset, o.evidence), (C.OVERRIDE_ACTIVE_COMPROMISE, 'Web server', 'Webshell found'))
        self.assertTrue(o.remediation)
        self.assertTrue(o.reason)

    def test_resolved_compromise_releases_floor(self):
        r = self._with(incidents=(Incident('i1', 'web', status=C.INCIDENT_RESOLVED, confirmed_compromise=True),))
        self.assertEqual(r.overrides, ())

    def test_kev_on_internet_facing_system(self):
        m = ThreatIntelMatch('m', 'CVE-2026-9', 'web', C.INTEL_CONFIRMED_AFFECTED, known_exploited=True)
        r = self._with(intel=(m,))
        self.assertGreaterEqual(r.residual, 95)
        self.assertEqual(r.overrides[0].key, C.OVERRIDE_KEV_INTERNET_FACING)
        self.assertGreaterEqual(r.scope('web').residual, 95)

    def test_kev_on_internal_system_does_not_trigger(self):
        internal = replace(self.web, exposure=C.EXPOSURE_INTERNAL)
        m = ThreatIntelMatch('m', 'CVE-2026-9', 'web', C.INTEL_CONFIRMED_AFFECTED, known_exploited=True)
        r = compute(replace(self.base, scopes=(internal,), intel=(m,)))
        self.assertEqual(r.overrides, ())

    def test_control_override_rdp(self):
        c = ctl('rdp_mfa', C.REMOTE_ACCESS, C.MISSING, 'web', override_key=C.OVERRIDE_PUBLIC_RDP_NO_MFA,
                evidence='Firewall rule 12 publishes 3389 to any')
        r = self._with(controls=self.base.controls + (c,))
        self.assertEqual(r.residual, 95)
        self.assertEqual(r.overrides[0].evidence, 'Firewall rule 12 publishes 3389 to any')

    def test_each_default_override_can_trigger(self):
        for rule in DEFAULT_MODEL.override_rules:
            f = Finding('f-' + rule.key, C.EXTERNAL_EXPOSURE, C.SEVERITY_CRITICAL, 'web', override_key=rule.key)
            with self.subTest(rule=rule.key):
                r = self._with(findings=(f,))
                self.assertEqual(r.residual, rule.floor)
                self.assertEqual(r.override_floor, rule.floor)

    def test_acceptance_does_not_suppress_override(self):
        c = ctl('rdp_mfa', C.REMOTE_ACCESS, C.ACCEPTED_RISK, 'web', underlying_state=C.MISSING,
                override_key=C.OVERRIDE_PUBLIC_RDP_NO_MFA)
        r = self._with(controls=self.base.controls + (c,))
        self.assertEqual(r.residual, 95)
        self.assertTrue(r.overrides[0].accepted_risk)

    def test_overrides_are_configurable(self):
        c = ctl('rdp_mfa', C.REMOTE_ACCESS, C.MISSING, 'web', override_key=C.OVERRIDE_PUBLIC_RDP_NO_MFA)
        rules = tuple(replace(r, floor=70) if r.key == C.OVERRIDE_PUBLIC_RDP_NO_MFA else r
                      for r in DEFAULT_MODEL.override_rules)
        r = compute(replace(self.base, controls=self.base.controls + (c,)),
                    DEFAULT_MODEL.with_changes(override_rules=rules))
        self.assertEqual(r.residual, 70)
        disabled = tuple(replace(r, enabled=False) for r in DEFAULT_MODEL.override_rules)
        r = compute(replace(self.base, controls=self.base.controls + (c,)),
                    DEFAULT_MODEL.with_changes(override_rules=disabled))
        self.assertEqual(r.overrides, ())

    def test_unsupported_server_suppressed_by_effective_compensation(self):
        bad = ctl('supported_os', C.EXTERNAL_EXPOSURE, C.MISSING, 'web',
                  override_key=C.OVERRIDE_UNSUPPORTED_INTERNET_SERVER)
        comp = ctl('isolation', C.EXTERNAL_EXPOSURE, C.COMPENSATING_CONTROL, 'web')
        r1 = self._with(controls=self.base.controls + (bad,))
        r2 = self._with(controls=self.base.controls + (bad, comp))
        self.assertEqual(r1.overrides[0].key, C.OVERRIDE_UNSUPPORTED_INTERNET_SERVER)
        self.assertEqual(r2.overrides, ())

    def test_override_lifts_inherent_too(self):
        r = self._with(incidents=(Incident('i1', 'web', confirmed_compromise=True),))
        self.assertGreaterEqual(r.inherent, r.residual)

    def test_override_never_hidden_by_insufficient_data(self):
        r = compute(AssessmentInputs(incidents=(Incident('i', None, confirmed_compromise=True),), as_of=AS_OF))
        self.assertFalse(r.insufficient)
        self.assertEqual(r.residual, 100)
        self.assertTrue(r.provisional)


class ContextExposureTests(unittest.TestCase):
    def _score(self, purpose):
        s = Scope('app', 'App', criticality=3, exposure=C.EXPOSURE_INTERNET_FACING, public_access_purpose=purpose)
        geo = ctl('geo', C.EXTERNAL_EXPOSURE, C.MISSING, 'app', kind='geo_restriction')
        waf = ctl('waf', C.EXTERNAL_EXPOSURE, C.VERIFIED_EFFECTIVE, 'app')
        return compute(AssessmentInputs(scopes=(s,), controls=(geo, waf), as_of=AS_OF))

    def test_worldwide_website_not_penalized_for_geo(self):
        public = self._score(C.PURPOSE_WORLDWIDE_PUBLIC)
        employee = self._score(C.PURPOSE_EMPLOYEE_ONLY)
        self.assertEqual(credit_of(public, 'geo', 'app').status, 'not_applicable')
        self.assertEqual(credit_of(employee, 'geo', 'app').status, 'missing')
        self.assertLess(public.scope('app').residual, employee.scope('app').residual)


class InherentResidualTests(unittest.TestCase):
    def test_inherent_ignores_safeguards(self):
        a = compute(full_inputs(C.VERIFIED_EFFECTIVE), explain=False)
        b = compute(full_inputs(C.MISSING), explain=False)
        self.assertEqual(a.inherent_exact, b.inherent_exact)
        self.assertLess(a.residual_exact, b.residual_exact)

    def test_inherent_grows_with_exposure_impact_and_likelihood(self):
        def inh(**kw):
            scope = Scope('s', **kw)
            return compute(AssessmentInputs(scopes=(scope,), controls=(ctl('x', C.ENDPOINT, scope='s'),),
                                            as_of=AS_OF), explain=False).category(C.ENDPOINT).inherent
        self.assertGreater(inh(exposure=C.EXPOSURE_INTERNET_FACING), inh(exposure=C.EXPOSURE_INTERNAL))
        self.assertGreater(inh(criticality=5), inh(criticality=1))
        inc = compute(AssessmentInputs(scopes=(Scope('s'),), controls=(ctl('x', C.ENDPOINT, scope='s'),),
                                       incidents=(Incident('i', 's'),), as_of=AS_OF), explain=False)
        self.assertGreater(inc.category(C.ENDPOINT).inherent, inh())

    def test_residual_floor_keeps_some_risk(self):
        r = compute(full_inputs(), explain=False)
        self.assertGreater(r.residual_exact, 0)
        self.assertLessEqual(r.residual_exact, r.inherent_exact)

    def test_industry_raises_likelihood(self):
        base = compute(full_inputs(profile=CustomerProfile(industry='nonprofit')), explain=False)
        health = compute(full_inputs(profile=CustomerProfile(industry='healthcare')), explain=False)
        self.assertGreater(health.inherent_exact, base.inherent_exact)


class ProvenanceTests(unittest.TestCase):
    def test_ai_suggested_verified_is_capped(self):
        c = ctl('mfa', provenance=C.PROVENANCE_AI_SUGGESTED)
        r = compute(AssessmentInputs(controls=(c,), as_of=AS_OF))
        e = credit_of(r, 'mfa')
        self.assertEqual(e.credit, DEFAULT_MODEL.state_credits[C.ENABLED_UNVERIFIED])
        self.assertEqual(e.provenance, C.PROVENANCE_AI_SUGGESTED)
        self.assertNotIn('mfa', r.category(C.IDENTITY).effective_safeguards)

    def test_customer_self_reported_is_capped(self):
        c = ctl('mfa', provenance=C.PROVENANCE_CUSTOMER_SELF_REPORTED)
        r = compute(AssessmentInputs(controls=(c,), as_of=AS_OF))
        self.assertLess(credit_of(r, 'mfa').credit, 1.0)

    def test_technician_confirmation_raises_confidence_and_credit(self):
        ai = full_inputs()
        ai = replace(ai, controls=tuple(replace(c, provenance=C.PROVENANCE_AI_SUGGESTED) for c in ai.controls))
        confirmed = replace(ai, controls=tuple(replace(c, provenance=TV) for c in ai.controls))
        r_ai, r_ok = compute(ai, explain=False), compute(confirmed, explain=False)
        self.assertGreater(r_ok.confidence, r_ai.confidence)
        self.assertLess(r_ok.residual_exact, r_ai.residual_exact)

    def test_all_ai_suggested_assessment_is_provisional(self):
        ai = full_inputs(profile=CustomerProfile(provenance=C.PROVENANCE_AI_SUGGESTED))
        ai = replace(ai, controls=tuple(replace(c, provenance=C.PROVENANCE_AI_SUGGESTED) for c in ai.controls))
        r = compute(ai)
        self.assertTrue(r.provisional)
        self.assertIn('profile', r.unconfirmed_values)
        self.assertEqual(len(r.unconfirmed_values), len(C.CATEGORIES) + 1)
        tree = explain(r)
        node = tree['categories'][0]['controls'][0]
        self.assertEqual(node['provenance'], C.PROVENANCE_AI_SUGGESTED)
        self.assertTrue(node['unconfirmed'])

    def test_unconfirmed_compensation_does_not_suppress_override(self):
        web = Scope('web', exposure=C.EXPOSURE_INTERNET_FACING)
        bad = ctl('os', C.EXTERNAL_EXPOSURE, C.MISSING, 'web', override_key=C.OVERRIDE_UNSUPPORTED_INTERNET_SERVER)
        comp = ctl('iso', C.EXTERNAL_EXPOSURE, C.COMPENSATING_CONTROL, 'web', provenance=C.PROVENANCE_AI_SUGGESTED)
        r = compute(AssessmentInputs(scopes=(web,), controls=(bad, comp), as_of=AS_OF))
        self.assertEqual(r.override_floor, 80)


class AiAdjustmentTests(unittest.TestCase):
    def setUp(self):
        self.inputs = full_inputs(C.ENABLED_UNVERIFIED)
        self.engine = compute(self.inputs, explain=False).engine_score
        self.auto = DEFAULT_MODEL.with_changes(ai_adjustment_mode=C.AI_ADJUST_AUTO)
        self.suggest = DEFAULT_MODEL.with_changes(ai_adjustment_mode=C.AI_ADJUST_SUGGEST)

    def adj(self, points, inputs=None, **kw):
        inputs = inputs or self.inputs
        return replace(inputs, adjustment=ScoreAdjustment(points, 'Reason', 'ai:test',
                                                          based_on=inputs_fingerprint(inputs), **kw))

    def test_off_by_default(self):
        r = compute(self.adj(5), explain=False)
        self.assertEqual(r.final_score, r.engine_score)
        self.assertEqual(r.adjustment_status, C.ADJ_STATUS_OFF)

    def test_auto_mode_applied(self):
        r = compute(self.adj(5), self.auto, explain=False)
        self.assertEqual(r.engine_score, self.engine)
        self.assertEqual(r.applied_adjustment, 5)
        self.assertEqual(r.final_score, self.engine + 5)
        self.assertEqual(r.residual, r.final_score)
        self.assertFalse(r.clamped)
        self.assertFalse(compute(self.inputs, self.auto, explain=False).provisional)
        self.assertTrue(r.provisional)
        self.assertIn('includes an AI score adjustment of +5 points', r.provisional_reasons)

    def test_bounds_clamp_to_maximum(self):
        r = compute(self.adj(40), self.auto, explain=False)
        self.assertEqual(r.applied_adjustment, 10)
        self.assertTrue(r.clamped)
        r = compute(self.adj(-40), self.auto, explain=False)
        self.assertEqual(r.applied_adjustment, -10)
        r = compute(self.adj(40), self.auto.with_changes(ai_adjustment_max=25), explain=False)
        self.assertEqual(r.applied_adjustment, 25)
        with self.assertRaises(ValueError):
            compute(self.inputs, self.auto.with_changes(ai_adjustment_max=26))

    def test_result_clamped_to_0_100(self):
        low = full_inputs(C.VERIFIED_EFFECTIVE)
        r = compute(self.adj(-10, low), self.auto, explain=False)
        self.assertGreaterEqual(r.final_score, 0)
        self.assertEqual(r.final_score, max(0, r.engine_score - 10))

    def test_never_below_override_floor(self):
        inputs = replace(self.inputs, incidents=(Incident('i', None, confirmed_compromise=True),))
        r = compute(self.adj(-10, inputs), self.auto, explain=False)
        self.assertEqual(r.engine_score, 100)
        self.assertEqual(r.final_score, 100)
        self.assertEqual(r.applied_adjustment, 0)
        self.assertTrue(r.clamped)

    def test_suggest_mode_not_applied_until_accepted(self):
        r = compute(self.adj(5), self.suggest, explain=False)
        self.assertEqual(r.final_score, r.engine_score)
        self.assertEqual(r.adjustment_status, C.ADJ_STATUS_PROPOSED)
        self.assertEqual(r.proposed_adjustment, 5)
        r = compute(self.adj(5, decision=C.ADJ_ACCEPTED, decided_by='tech'), self.suggest, explain=False)
        self.assertEqual(r.final_score, r.engine_score + 5)
        r = compute(self.adj(5, decision=C.ADJ_REJECTED), self.suggest, explain=False)
        self.assertEqual(r.final_score, r.engine_score)

    def test_reverted_auto_adjustment_not_applied(self):
        r = compute(self.adj(5, decision=C.ADJ_REVERTED), self.auto, explain=False)
        self.assertEqual(r.final_score, r.engine_score)
        self.assertEqual(r.adjustment_status, C.ADJ_STATUS_REVERTED)

    def test_stale_adjustment_dropped(self):
        changed = replace(self.adj(5), controls=self.inputs.controls[1:])
        r = compute(changed, self.auto, explain=False)
        self.assertEqual(r.adjustment_status, C.ADJ_STATUS_STALE)
        self.assertEqual(r.final_score, r.engine_score)

    def test_classification_uses_final_score(self):
        inputs = AssessmentInputs(controls=tuple(ctl('c-%s' % cat, cat) for cat in C.CATEGORIES), as_of=AS_OF)
        engine = compute(inputs, explain=False)
        self.assertEqual(engine.band, band_for(engine.engine_score))
        target_band_low = min(low for low, _ in DEFAULT_MODEL.band_thresholds if low > engine.engine_score)
        points = target_band_low - engine.engine_score
        self.assertLessEqual(points, 25)
        r = compute(self.adj(points, inputs), self.auto.with_changes(ai_adjustment_max=25), explain=False)
        self.assertEqual(r.applied_adjustment, points)
        self.assertEqual(r.band, band_for(r.final_score))
        self.assertNotEqual(r.band, band_for(r.engine_score))

    def test_direction_rule_positive_adjustment_means_more_risk(self):
        up = compute(self.adj(5), self.auto, explain=False)
        down = compute(self.adj(-5), self.auto, explain=False)
        self.assertEqual(direction(up.engine_score, up.final_score).direction, C.DIRECTION_DETERIORATION)
        self.assertEqual(direction(down.engine_score, down.final_score).direction, C.DIRECTION_IMPROVEMENT)

    def test_why_this_score_shows_adjustment_line(self):
        tree = explain(compute(self.adj(5), self.auto))
        self.assertEqual(tree['engine_score'], self.engine)
        self.assertEqual(tree['adjustment']['applied_points'], 5)
        self.assertEqual(tree['adjustment']['reason'], 'Reason')
        self.assertEqual(tree['final_score'], self.engine + 5)

    def test_toggling_the_setting_is_methodology_not_posture(self):
        inputs = self.adj(5)
        off = compute(inputs, explain=False)
        on = compute(inputs, self.auto, explain=False)
        c = compare(off, on)
        self.assertEqual(c.total.delta, 5)
        self.assertEqual(c.methodology.delta, 5)
        self.assertEqual(c.posture.delta, 0)
        # An adjustment that appears with the setting turned on is still methodology, never posture.
        c = compare(compute(self.inputs, explain=False), on)
        self.assertEqual(c.posture.delta, 0)
        self.assertEqual(c.methodology.delta, 5)

    def test_not_applied_to_insufficient_data(self):
        empty = AssessmentInputs(as_of=AS_OF)
        r = compute(self.adj(-10, empty), self.auto, explain=False)
        self.assertTrue(r.insufficient)
        self.assertEqual(r.adjustment_status, C.ADJ_STATUS_INSUFFICIENT)


class ModelCompareTests(unittest.TestCase):
    def test_methodology_change_separated_from_posture(self):
        old_inputs = full_inputs(C.ENABLED_UNVERIFIED)
        new_inputs = full_inputs(C.VERIFIED_EFFECTIVE)
        old_model = DEFAULT_MODEL
        new_model = DEFAULT_MODEL.with_changes(version='tea-2027.1', residual_floor=0.3)
        old = compute(old_inputs, old_model, explain=False)
        new = compute(new_inputs, new_model, explain=False)
        c = compare(old, new)
        self.assertTrue(c.methodology_changed)
        self.assertEqual(c.old_model_version, DEFAULT_MODEL.version)
        self.assertEqual(c.new_model_version, 'tea-2027.1')
        self.assertEqual(c.methodology.delta + c.posture.delta, c.total.delta)
        self.assertEqual(c.methodology.direction, C.DIRECTION_DETERIORATION)  # higher floor = more residual
        self.assertEqual(c.posture.direction, C.DIRECTION_IMPROVEMENT)        # controls were verified

    def test_same_model_is_pure_posture(self):
        old = compute(full_inputs(C.MISSING), explain=False)
        new = compute(full_inputs(C.VERIFIED_EFFECTIVE), explain=False)
        c = compare(old, new)
        self.assertFalse(c.methodology_changed)
        self.assertEqual(c.methodology.delta, 0)
        self.assertEqual(c.posture.delta, c.total.delta)

    def test_result_carries_model_version(self):
        r = compute(full_inputs(), DEFAULT_MODEL.with_changes(version='v-x'), explain=False)
        self.assertEqual(r.model_version, 'v-x')
        self.assertEqual(explain(compute(full_inputs()))['model_version'], DEFAULT_MODEL.version)


class WhatIfTests(unittest.TestCase):
    def test_projection_is_full_recalculation_not_a_sum(self):
        # Two overlapping fixes in one cell: individual reductions added together overstate the combined one.
        scope = Scope('s', criticality=5, exposure=C.EXPOSURE_INTERNET_FACING)
        inputs = AssessmentInputs(scopes=(scope,), controls=(
            ctl('a', C.EXTERNAL_EXPOSURE, C.MISSING, 's'), ctl('b', C.EXTERNAL_EXPOSURE, C.MISSING, 's')),
            findings=(Finding('f', C.EXTERNAL_EXPOSURE, C.SEVERITY_CRITICAL, 's', override_key=None),),
            as_of=AS_OF)
        fix_a = ProposedChange.make('control', 'a', state=C.VERIFIED_EFFECTIVE)
        fix_f = ProposedChange.make('finding', 'f', status=C.FINDING_REMEDIATED_VERIFIED)
        pa = project(inputs, [fix_a])
        pf = project(inputs, [fix_f])
        both = project(inputs, [fix_a, fix_f])
        self.assertNotAlmostEqual(both.reduction, pa.reduction + pf.reduction)
        self.assertEqual(both.projected.residual_exact, compute(apply_both(inputs, fix_a, fix_f)).residual_exact)

    def test_projection_does_not_change_actual(self):
        inputs = full_inputs(C.MISSING)
        before = compute(inputs, explain=False)
        p = project(inputs, [ProposedChange.make('control', 'c-%s' % C.IDENTITY, state=C.VERIFIED_EFFECTIVE)])
        self.assertEqual(p.current.residual_exact, before.residual_exact)
        self.assertLess(p.projected.residual_exact, before.residual_exact)
        self.assertEqual(compute(inputs, explain=False).residual_exact, before.residual_exact)
        self.assertEqual(inputs.controls[1].state, C.MISSING)
        self.assertEqual(p.direction.direction, C.DIRECTION_IMPROVEMENT)

    def test_add_remove_and_unmatched(self):
        inputs = full_inputs()
        p = project(inputs, [
            ProposedChange.make('add', record=ctl('new', C.EMAIL, C.VERIFIED_EFFECTIVE), label='add DMARC'),
            ProposedChange.make('control', 'c-%s' % C.PHYSICAL, remove=True, label='drop'),
            ProposedChange.make('control', 'nope', state=C.MISSING, label='missing'),
        ])
        self.assertEqual(p.applied, ('add DMARC', 'drop'))
        self.assertEqual(p.unmatched, ('missing',))

    def test_inputs_are_immutable(self):
        inputs = full_inputs()
        with self.assertRaises(FrozenInstanceError):
            inputs.controls[0].state = C.MISSING


def apply_both(inputs, *changes):
    from threat_exposure.scoring import apply_changes
    return apply_changes(inputs, changes)[0]


class ExplanationTests(unittest.TestCase):
    def test_tree_contains_required_parts(self):
        r = compute(acme_inputs())
        tree = explain(r)
        json.dumps(tree, default=str)
        self.assertEqual(tree['model_version'], DEFAULT_MODEL.version)
        ext = tree['categories'][0]
        self.assertEqual(ext['category'], C.EXTERNAL_EXPOSURE)
        self.assertEqual(ext['weight'], 18)
        for key in ('controls', 'effective_safeguards', 'missing_safeguards', 'confidence', 'findings',
                    'affected_scopes'):
            self.assertIn(key, ext)
        node = ext['controls'][0]
        for key in ('credit', 'gap', 'overall_reduction', 'provenance', 'status', 'notes'):
            self.assertIn(key, node)
        self.assertTrue(tree['recommendations'])

    def test_recommendations_ranked_by_marginal_reduction(self):
        r = compute(acme_inputs())
        reductions = [x.overall_reduction for x in r.recommendations if not x.resolves_override]
        self.assertEqual(reductions, sorted(reductions, reverse=True))
        top = r.recommendations[0]
        fixed = project(acme_inputs(), [ProposedChange.make(
            'finding', top.ref, status=C.FINDING_REMEDIATED_VERIFIED)] if top.kind == 'finding' else [
            ProposedChange.make('control', top.ref, scope_id=top.scope_id, state=C.VERIFIED_EFFECTIVE)])
        self.assertGreater(fixed.reduction, 0)

    def test_incremental_contribution_equals_full_recalculation(self):
        from threat_exposure.scoring.engine import _fixed_control
        web = Scope('web', exposure=C.EXPOSURE_INTERNET_FACING)
        base = acme_inputs()
        inputs = replace(base, scopes=base.scopes + (web,), controls=base.controls + (
            ctl('rdp', C.REMOTE_ACCESS, C.MISSING, 'web', override_key=C.OVERRIDE_PUBLIC_RDP_NO_MFA),
            ctl('os', C.EXTERNAL_EXPOSURE, C.MISSING, 'web', override_key=C.OVERRIDE_UNSUPPORTED_INTERNET_SERVER,
                compensating=False)))
        r = compute(inputs)
        checked = 0
        for cat in r.categories:
            for ce in cat.controls:
                if ce.overall_reduction is None or ce.credit >= 1.0 or ce.status == 'not_applicable':
                    continue
                controls = tuple(_fixed_control(c) if (c.control_id, c.scope_id) == (ce.control_id, ce.scope_id)
                                 else c for c in inputs.controls)
                full = compute(replace(inputs, controls=controls), explain=False)
                with self.subTest(control=ce.control_id, scope=ce.scope_id):
                    self.assertAlmostEqual(r.residual_exact - full.residual_exact, ce.overall_reduction, places=1)
                    self.assertAlmostEqual(cat.residual - full.category(cat.category).residual,
                                           ce.category_reduction, places=1)
                checked += 1
        self.assertGreater(checked, 20)

    def test_recommendation_that_clears_override_ranks_first(self):
        web = Scope('web', exposure=C.EXPOSURE_INTERNET_FACING)
        inputs = replace(full_inputs(C.ENABLED_UNVERIFIED), scopes=(web,), controls=full_inputs(
            C.ENABLED_UNVERIFIED).controls + (ctl('rdp', C.REMOTE_ACCESS, C.MISSING, 'web',
                                                  override_key=C.OVERRIDE_PUBLIC_RDP_NO_MFA),))
        r = compute(inputs)
        self.assertEqual(r.recommendations[0].ref, 'rdp')
        self.assertTrue(r.recommendations[0].resolves_override)


class DeterminismTests(unittest.TestCase):
    def test_same_inputs_same_output(self):
        a = compute(acme_inputs())
        b = compute(acme_inputs())
        self.assertEqual(explain(a), explain(b))
        self.assertEqual(a.residual_exact, b.residual_exact)

    def test_input_order_does_not_matter(self):
        i = acme_inputs()
        rev = replace(i, controls=tuple(reversed(i.controls)), findings=tuple(reversed(i.findings)),
                      scopes=tuple(reversed(i.scopes)))
        self.assertEqual(compute(i, explain=False).residual_exact, compute(rev, explain=False).residual_exact)

    def test_engine_reads_no_clock_or_randomness(self):
        import threat_exposure.scoring as pkg
        root = os.path.dirname(pkg.__file__)
        for name in sorted(os.listdir(root)):
            if not name.endswith('.py'):
                continue
            with open(os.path.join(root, name)) as fh:
                src = fh.read()
            with self.subTest(module=name):
                self.assertNotIn('import random', src)
                self.assertNotIn('.now(', src)
                self.assertNotIn('.today(', src)
                self.assertNotIn('time.time', src)
                self.assertNotIn('django', src)

    def test_fingerprint_is_stable_and_ignores_adjustment(self):
        i = acme_inputs()
        self.assertEqual(inputs_fingerprint(i), inputs_fingerprint(acme_inputs()))
        self.assertEqual(inputs_fingerprint(i), inputs_fingerprint(replace(i, adjustment=ScoreAdjustment(3))))
        self.assertNotEqual(inputs_fingerprint(i), inputs_fingerprint(replace(i, controls=i.controls[1:])))


class DocumentationTests(unittest.TestCase):
    def test_scoring_md_worked_example_matches_engine(self):
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        with open(os.path.join(root, 'docs', 'threat_exposure', 'SCORING.md')) as fh:
            doc = fh.read()
        self.assertIn(acme_report(), doc)
