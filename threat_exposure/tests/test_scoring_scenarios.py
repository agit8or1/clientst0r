"""Spec section 29 scenarios 1-11, 13 and 14 against the pure scoring engine (118.3).

Scenario 12 (customer isolation) is covered by the permission and view tests of 118.2 and later items.
"""

import unittest
from dataclasses import replace
from datetime import datetime

from threat_exposure.scoring import (
    DEFAULT_MODEL, AssessmentInputs, ControlResult, Finding, ProposedChange, Scope, ThreatIntelMatch, compare,
    compute, direction, explain, project,
)
from threat_exposure.scoring import constants as C

AS_OF = datetime(2026, 12, 1)


def ctl(cid, cat, state=C.VERIFIED_EFFECTIVE, scope=None, **kw):
    kw.setdefault('evidence_age_days', 1)
    kw.setdefault('evidence_confidence', 1.0)
    kw.setdefault('provenance', C.PROVENANCE_TECHNICIAN_VERIFIED)
    return ControlResult(control_id=cid, category=cat, state=state, scope_id=scope, **kw)


def healthy_baseline():
    return tuple(ctl('base-%s' % cat, cat) for cat in C.CATEGORIES)


def control(result, control_id, scope_id=None):
    for cat in result.categories:
        for c in cat.controls:
            if c.control_id == control_id and c.scope_id == scope_id:
                return c
    raise AssertionError(control_id)


class Section29Scenarios(unittest.TestCase):
    def test_scenario_01_no_completed_assessment_is_not_zero_risk(self):
        r = compute(AssessmentInputs(as_of=AS_OF))
        self.assertIsNone(r.residual)
        self.assertNotEqual(r.residual, 0)
        self.assertEqual(r.band, C.BAND_INSUFFICIENT)
        self.assertEqual(r.band_label, 'Insufficient data')
        self.assertGreater(r.residual_estimate, 0)
        self.assertTrue(r.provisional)
        self.assertEqual(r.completeness, 0)
        self.assertEqual(r.confidence, 0)

    def test_scenario_02_one_critical_server_among_500_healthy_workstations(self):
        server = Scope('srv', 'Public application server', 'asset', criticality=5,
                       exposure=C.EXPOSURE_INTERNET_FACING, data_sensitivity=5)
        workstations = tuple(Scope('ws%03d' % i, 'Workstation %d' % i, criticality=2) for i in range(500))
        controls = healthy_baseline() + (
            ctl('patch', C.EXTERNAL_EXPOSURE, C.FAILED, 'srv'),
            ctl('waf', C.EXTERNAL_EXPOSURE, C.MISSING, 'srv'),
            ctl('edr', C.ENDPOINT, C.MISSING, 'srv'),
        ) + tuple(ctl('edr', C.ENDPOINT, C.VERIFIED_EFFECTIVE, 'ws%03d' % i) for i in range(500))
        kev = ThreatIntelMatch('m1', 'CVE-2026-0001', 'srv', C.INTEL_CONFIRMED_AFFECTED, known_exploited=True,
                               category=C.EXTERNAL_EXPOSURE, severity=C.SEVERITY_CRITICAL)
        inputs = AssessmentInputs(scopes=(server,) + workstations, controls=controls, intel=(kev,), as_of=AS_OF)
        r = compute(inputs, explain=False)
        # The server keeps its own critical score and its category stays high despite 500 healthy peers.
        self.assertEqual(r.scope('srv').band, C.BAND_CRITICAL)
        self.assertGreaterEqual(r.category(C.ENDPOINT).residual,
                                DEFAULT_MODEL.scope_concentration * max(
                                    cell.residual for cell in r.category(C.ENDPOINT).cells))
        # The confirmed known exploited vulnerability holds the overall at the critical floor.
        self.assertGreaterEqual(r.residual, 95)
        self.assertEqual(r.band, C.BAND_CRITICAL)
        # Without the override, the server's own score is exactly what it is without any workstations, and the
        # endpoint category stays within the concentration bound of the server's cell.
        r2 = compute(replace(inputs, intel=()), explain=False)
        alone = compute(replace(inputs, intel=(), scopes=(server,), controls=controls[:len(C.CATEGORIES) + 3]),
                        explain=False)
        self.assertEqual(r2.scope('srv').residual, alone.scope('srv').residual)
        self.assertIn(r2.scope('srv').band, (C.BAND_ELEVATED, C.BAND_HIGH, C.BAND_CRITICAL))
        srv_cell = max(c.residual for c in r2.category(C.ENDPOINT).cells if c.scope_id == 'srv')
        self.assertGreaterEqual(r2.category(C.ENDPOINT).residual, DEFAULT_MODEL.scope_concentration * srv_cell)

    def test_scenario_03_accepting_a_risk_does_not_reduce_its_score(self):
        web = Scope('web', exposure=C.EXPOSURE_INTERNET_FACING)
        missing = ctl('waf', C.EXTERNAL_EXPOSURE, C.MISSING, 'web')
        finding = Finding('f1', C.EXTERNAL_EXPOSURE, C.SEVERITY_HIGH, 'web', 'No WAF')
        before = compute(AssessmentInputs(scopes=(web,), controls=healthy_baseline() + (missing,),
                                          findings=(finding,), as_of=AS_OF))
        accepted = compute(AssessmentInputs(
            scopes=(web,), controls=healthy_baseline() + (replace(missing, state=C.ACCEPTED_RISK,
                                                                  underlying_state=C.MISSING),),
            findings=(replace(finding, accepted_risk=True),), as_of=AS_OF))
        self.assertEqual(before.residual_exact, accepted.residual_exact)
        self.assertEqual(before.category(C.EXTERNAL_EXPOSURE).residual,
                         accepted.category(C.EXTERNAL_EXPOSURE).residual)
        self.assertIn('control:waf', accepted.accepted_risks)
        self.assertIn('finding:f1', accepted.accepted_risks)

    def test_scenario_04_edr_installed_without_verification_is_not_full_credit(self):
        installed = ctl('edr', C.ENDPOINT, C.UNKNOWN, protection_states=(C.PURCHASED, C.LICENSED, C.INSTALLED))
        claimed = ctl('edr', C.ENDPOINT, C.VERIFIED_EFFECTIVE, protection_states=(C.INSTALLED,))
        verified = ctl('edr', C.ENDPOINT, C.VERIFIED_EFFECTIVE,
                       protection_states=(C.INSTALLED, C.RUNNING, C.REPORTING, C.UPDATED, C.CONFIGURED,
                                          C.ENFORCED, C.LADDER_VERIFIED_EFFECTIVE))
        credits = [control(compute(AssessmentInputs(controls=(c,), as_of=AS_OF)), 'edr').credit
                   for c in (installed, claimed, verified)]
        self.assertLess(credits[0], 1.0)
        self.assertLess(credits[1], 1.0)
        self.assertEqual(credits[2], 1.0)

    def test_scenario_05_mfa_for_half_the_users_is_partial(self):
        c = ctl('m365_mfa', C.IDENTITY, C.PARTIALLY_IMPLEMENTED, coverage_numerator=25, coverage_denominator=50,
                enforcement=C.ENFORCEMENT_ENFORCED)
        r = compute(AssessmentInputs(controls=(c,), as_of=AS_OF))
        e = control(r, 'm365_mfa')
        self.assertAlmostEqual(e.credit, 0.5)
        self.assertEqual(e.coverage, (25, 50))
        self.assertEqual(e.status, 'partial')
        self.assertIn('coverage 25/50', e.notes)

    def test_scenario_06_integration_outage_does_not_mark_controls_healthy(self):
        healthy = ctl('edr', C.ENDPOINT, C.VERIFIED_EFFECTIVE, evidence_source='integration', evidence_age_days=1)
        outage = replace(healthy, source_connected=False)
        old_sync = replace(healthy, evidence_age_days=21)  # last sync three weeks ago, freshness limit 7 days
        r_ok = compute(AssessmentInputs(controls=(healthy,), as_of=AS_OF))
        for c in (outage, old_sync):
            r = compute(AssessmentInputs(controls=(c,), as_of=AS_OF))
            e = control(r, 'edr')
            with self.subTest(source_connected=c.source_connected, age=c.evidence_age_days):
                self.assertEqual(e.status, 'stale')
                self.assertNotIn('edr', r.category(C.ENDPOINT).effective_safeguards)
                self.assertGreater(r.residual_estimate, r_ok.residual_estimate)
                self.assertLess(r.confidence, r_ok.confidence)

    def test_scenario_07_resolved_ticket_without_verification_keeps_risk(self):
        f = Finding('f1', C.ENDPOINT, C.SEVERITY_HIGH, None, 'Failed patches on file server')
        base = AssessmentInputs(controls=healthy_baseline(), as_of=AS_OF)
        open_ = compute(replace(base, findings=(f,)), explain=False)
        closed_unverified = compute(replace(base, findings=(replace(f, status=C.FINDING_RESOLVED_UNVERIFIED),)),
                                    explain=False)
        verified = compute(replace(base, findings=(replace(f, status=C.FINDING_REMEDIATED_VERIFIED),)),
                           explain=False)
        self.assertEqual(open_.residual_exact, closed_unverified.residual_exact)
        self.assertLess(verified.residual_exact, closed_unverified.residual_exact)

    def test_scenario_08_public_website_not_penalized_for_worldwide_access(self):
        def score(purpose):
            site = Scope('site', 'Website', 'service', criticality=3, exposure=C.EXPOSURE_INTERNET_FACING,
                         public_access_purpose=purpose)
            controls = (ctl('geo', C.EXTERNAL_EXPOSURE, C.MISSING, 'site', kind='geo_restriction'),
                        ctl('src_ip', C.EXTERNAL_EXPOSURE, C.MISSING, 'site', kind='source_ip_restriction'),
                        ctl('waf', C.EXTERNAL_EXPOSURE, C.VERIFIED_EFFECTIVE, 'site'),
                        ctl('tls', C.EXTERNAL_EXPOSURE, C.VERIFIED_EFFECTIVE, 'site'))
            return compute(AssessmentInputs(scopes=(site,), controls=controls, as_of=AS_OF))
        public = score(C.PURPOSE_WORLDWIDE_PUBLIC)
        employee = score(C.PURPOSE_EMPLOYEE_ONLY)
        self.assertEqual(control(public, 'geo', 'site').status, 'not_applicable')
        self.assertEqual(public.category(C.EXTERNAL_EXPOSURE).missing_safeguards, ())
        self.assertIn('geo (site)', employee.category(C.EXTERNAL_EXPOSURE).missing_safeguards)
        self.assertLess(public.scope('site').residual, employee.scope('site').residual)

    def test_scenario_09_score_85_to_45_is_improvement(self):
        d = direction(85, 45)
        self.assertEqual(d.direction, C.DIRECTION_IMPROVEMENT)
        self.assertEqual(d.points, 40)

    def test_scenario_10_score_20_to_65_is_deterioration(self):
        d = direction(20, 65)
        self.assertEqual(d.direction, C.DIRECTION_DETERIORATION)
        self.assertEqual(d.points, 45)

    def test_scenario_11_what_if_does_not_change_actual_score(self):
        inputs = AssessmentInputs(controls=healthy_baseline() + (ctl('admin_mfa', C.IDENTITY, C.MISSING),),
                                  as_of=AS_OF)
        actual = compute(inputs)
        p = project(inputs, [ProposedChange.make('control', 'admin_mfa', state=C.VERIFIED_EFFECTIVE)])
        self.assertLess(p.projected.residual_exact, actual.residual_exact)
        self.assertEqual(p.current.residual_exact, actual.residual_exact)
        self.assertEqual(compute(inputs).residual_exact, actual.residual_exact)
        self.assertEqual(inputs.controls[-1].state, C.MISSING)

    def test_scenario_13_unknown_patch_status_is_neither_vulnerable_nor_patched(self):
        srv = Scope('srv', exposure=C.EXPOSURE_INTERNET_FACING)
        patch = ctl('patch_status', C.ENDPOINT, C.UNKNOWN, 'srv')
        intel = ThreatIntelMatch('m', 'CVE-2026-7', 'srv', C.INTEL_PATCH_STATUS_UNKNOWN, known_exploited=True)
        r = compute(AssessmentInputs(scopes=(srv,), controls=healthy_baseline() + (patch,), intel=(intel,),
                                     as_of=AS_OF))
        e = control(r, 'patch_status', 'srv')
        self.assertEqual(e.status, 'unknown')
        self.assertEqual(e.effective_state, C.UNKNOWN)
        cat = r.category(C.ENDPOINT)
        self.assertNotIn('patch_status (srv)', cat.missing_safeguards)    # not confirmed vulnerable
        self.assertNotIn('patch_status (srv)', cat.effective_safeguards)  # not confirmed patched
        self.assertIn('patch_status (srv)', cat.unknown_controls)
        self.assertEqual(r.overrides, ())                                 # no KEV floor on an unknown
        self.assertEqual(r.findings, ())                                  # not counted as an affected finding
        self.assertGreater(r.uncertainty, 0)

    def test_scenario_14_methodology_change_distinguishable_from_posture(self):
        inputs = AssessmentInputs(controls=healthy_baseline() + (ctl('admin_mfa', C.IDENTITY, C.MISSING),),
                                  as_of=AS_OF)
        old = compute(inputs)
        new_model = DEFAULT_MODEL.with_changes(
            version='tea-2027.1', category_weights=dict(C.DEFAULT_CATEGORY_WEIGHTS, identity=40))
        # Same answers, new model: the whole change is methodology.
        same_posture = compare(old, compute(inputs, new_model))
        self.assertNotEqual(same_posture.methodology.delta, 0)
        self.assertEqual(same_posture.posture.delta, 0)
        # Posture improves under the new model as well: the two parts are reported separately and add up.
        fixed = replace(inputs, controls=healthy_baseline() + (ctl('admin_mfa', C.IDENTITY),))
        c = compare(old, compute(fixed, new_model))
        self.assertEqual(c.posture.direction, C.DIRECTION_IMPROVEMENT)
        self.assertEqual(c.methodology.direction, C.DIRECTION_DETERIORATION)
        self.assertEqual(c.methodology.delta + c.posture.delta, c.total.delta)
        self.assertEqual(explain(compute(fixed, new_model))['model_version'], 'tea-2027.1')
