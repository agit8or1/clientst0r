"""118.21 what-if remediation planner: the pure projection (determinism,
overlaps counted once, the stored inputs never modified), the service (the
projection never changes the stored score, saved plans are projected),
conversions through the 118.17 actions without duplicates, permissions, the
"Remediation planning" switch, isolation (scenario 12) and the overview's
"Projected risk after remediation"."""
import json
from datetime import datetime

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditLog
from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_for, _enable_psa_global, _setup_seed
from threat_exposure import overview, planner, recalc
from threat_exposure.models import (
    ControlAssessment, ControlDefinition, Finding, RemediationPlan, ScoreResult, ThreatExposureSettings,
)
from threat_exposure.scoring import AssessmentInputs, ControlResult, Finding as EngineFinding, compute
from threat_exposure.scoring import constants as C
from threat_exposure.scoring.planner import PlanItem, apply_items, plan
from threat_exposure.tests.test_foundation import make_tech, set_system

AS_OF = datetime(2026, 12, 1, 12, 0, 0)


def engine_inputs():
    controls = (
        ControlResult('identity-mfa-enforcement', C.IDENTITY, C.MISSING, observed_at=AS_OF, importance=3),
        ControlResult('identity-administrative-mfa-enforcement', C.IDENTITY, C.MISSING, observed_at=AS_OF,
                      importance=5),
        ControlResult('backup-immutable-backups', C.BACKUP, C.MISSING, observed_at=AS_OF, importance=3),
        ControlResult('backup-recoverable-backups-for-critical-systems', C.BACKUP, C.FAILED, observed_at=AS_OF,
                      importance=5, override_key=C.OVERRIDE_NO_RECOVERABLE_BACKUPS),
        ControlResult('endpoint-edr-coverage', C.ENDPOINT, C.VERIFIED_EFFECTIVE, observed_at=AS_OF),
    )
    findings = (EngineFinding('finding:1', C.ENDPOINT, C.SEVERITY_CRITICAL, title='Unpatched server',
                              dedup_key='manual:1'),)
    return AssessmentInputs(controls=controls, findings=findings, as_of=AS_OF)


class PureProjectionTests(SimpleTestCase):
    def items(self):
        return [PlanItem('a', 'control', 'identity-mfa-enforcement', None, 'MFA', labor_hours=4),
                PlanItem('b', 'control', 'backup-recoverable-backups-for-critical-systems', None, 'Backups',
                         labor_hours=10, one_time_cost=1000, monthly_cost=50),
                PlanItem('c', 'finding', 'finding:1', None, 'Patch', labor_hours=2)]

    def test_deterministic_and_inputs_untouched(self):
        inp = engine_inputs()
        before = compute(inp, explain=False)
        p1 = plan(inp, self.items())
        p2 = plan(inp, self.items())
        self.assertEqual(json.dumps(p1, sort_keys=True), json.dumps(p2, sort_keys=True))
        self.assertEqual(compute(inp, explain=False).residual_exact, before.residual_exact)
        self.assertEqual(p1['current']['score'], before.residual_estimate)

    def test_projection_is_a_full_recalculation(self):
        inp = engine_inputs()
        p = plan(inp, self.items())
        self.assertLess(p['projected']['score'], p['current']['score'])
        self.assertEqual(p['change'], C.DIRECTION_IMPROVEMENT)
        self.assertEqual(p['remaining_overrides'], [])
        self.assertEqual(p['remaining_critical_findings'], [])
        new, applied, unmatched = apply_items(inp, self.items())
        self.assertEqual(p['projected']['exact'], round(compute(new, explain=False).residual_exact, 2))
        # overlapping improvements are not added up
        solo_sum = sum(r['solo_reduction'] for r in p['items'])
        self.assertNotAlmostEqual(solo_sum, p['reduction'], places=1)

    def test_order_puts_critical_conditions_first_then_reduction_per_hour(self):
        p = plan(engine_inputs(), self.items())
        self.assertEqual(p['order'][0], 'b')  # lifts the backup critical override
        rows = {r['id']: r for r in p['items']}
        self.assertTrue(rows['b']['resolves_override'])
        rest = [rows[i]['reduction_per_hour'] for i in p['order'][1:]]
        self.assertEqual(rest, sorted(rest, reverse=True))
        self.assertEqual(p['totals']['one_time_cost'], 1000.0)
        self.assertEqual(p['totals']['annual_cost'], 600.0)
        self.assertEqual(p['totals']['labor_hours'], 16.0)

    def test_unmatched_items_project_no_change(self):
        p = plan(engine_inputs(), [PlanItem('x', 'tracked', '', None, 'Remote tool')])
        self.assertEqual(p['unmatched'], ['x'])
        self.assertEqual(p['reduction'], 0.0)


def answer(org, key, state):
    ctl = ControlDefinition.objects.get(key=key)
    return ControlAssessment.objects.update_or_create(
        organization=org, control=ctl, scope_key='customer',
        defaults=dict(scope_kind='customer', state=state, provenance='manual', observed_at=timezone.now()))[0]


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PlannerServiceTests(TestCase):
    def setUp(self):
        set_system(threat_exposure_enabled=True)
        self.a = Organization.objects.create(name='Plan A', slug='plan-a')
        self.b = Organization.objects.create(name='Plan B', slug='plan-b')
        self.su = User.objects.create_superuser('plan-su', 'su@example.invalid', 'pw')
        answer(self.a, 'identity-mfa-enforcement', 'missing')
        answer(self.a, 'backup-immutable-backups', 'partially_implemented')
        self.finding = Finding.objects.create(organization=self.a, dedup_key='manual:p1', title='Unpatched server',
                                              category='endpoint', severity='high', status='confirmed',
                                              estimated_labor_hours=3, estimated_one_time_cost=500)
        self.result = recalc.recalculate(self.a, force=True)

    def login(self, user):
        self.client.force_login(user)

    def ids(self):
        cands = planner.candidates(self.a, self.result)
        by = {c['id']: c for c in cands}
        self.assertIn('c:identity-mfa-enforcement@customer', by)
        self.assertIn(f'f:{self.finding.pk}', by)
        self.assertEqual(by[f'f:{self.finding.pk}']['labor_hours'], 3.0)
        return ['c:identity-mfa-enforcement@customer', 'c:backup-immutable-backups@customer', f'f:{self.finding.pk}']

    def snapshot(self):
        latest = ScoreResult.objects.filter(organization=self.a).order_by('-computed_at', '-pk').first()
        return (ScoreResult.objects.filter(organization=self.a).count(), latest.pk, latest.engine_score,
                latest.final_score, latest.inputs_hash,
                list(ControlAssessment.objects.filter(organization=self.a).values_list('state', flat=True)))

    def test_projection_and_saving_never_change_the_stored_score(self):
        before = self.snapshot()
        projection, chosen = planner.project(self.a, self.ids())
        self.assertEqual(len(chosen), 3)
        self.assertLess(projection['projected']['exact'], projection['current']['exact'])
        self.assertGreater(projection['reduction'], 0)
        plan_row = planner.save_plan(self.su, self.a, 'Q1 plan', self.ids())
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(plan_row.is_projected)
        self.assertEqual(plan_row.projected_score, projection['projected']['score'])
        self.assertEqual(plan_row.based_on_id, self.result.pk)
        self.assertEqual(str(plan_row), 'Q1 plan (projected)')
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_plan_saved').exists())

    def test_projection_is_deterministic(self):
        p1, _ = planner.project(self.a, self.ids())
        p2, _ = planner.project(self.a, list(reversed(self.ids())))
        self.assertEqual(p1['projected'], p2['projected'])
        self.assertEqual(p1['scenarios'], p2['scenarios'])

    def test_recommended_set_is_offered(self):
        cands = planner.candidates(self.a, self.result)
        self.assertTrue(planner.recommended_ids(cands))

    def test_no_inputs_needs_a_recalculation(self):
        ScoreResult.objects.create(organization=self.b, model_version='tea-2026.1', inputs_hash='h', breakdown={})
        with self.assertRaises(planner.NoInputs):
            planner.project(self.b, ['c:identity-mfa-enforcement@customer'])

    def test_save_needs_manage_findings(self):
        auditor = make_tech('plan-aud', 'auditor', orgs=[self.a])
        with self.assertRaises(PermissionDenied):
            planner.save_plan(auditor, self.a, 'x', self.ids())
        self.login(auditor)
        self.assertEqual(self.client.get(reverse('threat_exposure:planner', args=[self.a.pk])).status_code, 404)

    def test_switch_off_hides_the_planner(self):
        st = ThreatExposureSettings.get()
        st.remediation_planning_enabled = False
        st.save()
        self.login(self.su)
        self.assertEqual(self.client.get(reverse('threat_exposure:planner', args=[self.a.pk])).status_code, 404)
        r = self.client.get(reverse('accounts:organization_detail', args=[self.a.pk]) + '?tab=threat&te=roadmap')
        self.assertContains(r, 'Remediation planning is turned off')

    def test_pages_and_overview_card(self):
        self.login(self.su)
        url = reverse('threat_exposure:planner', args=[self.a.pk])
        r = self.client.get(url)
        self.assertContains(r, 'Choose remediations')
        r = self.client.post(url, {'item': self.ids(), 'action': 'project'})
        self.assertContains(r, 'Projected')
        self.assertContains(r, 'Recommended implementation order')
        self.assertEqual(RemediationPlan.objects.count(), 0)
        self.assertContains(self.client.get(url + '?preset=recommended'), 'Projected risk reduction')
        r = self.client.post(url, {'item': self.ids(), 'action': 'save', 'name': 'Board plan'})
        plan_row = RemediationPlan.objects.get()
        self.assertRedirects(r, reverse('threat_exposure:plan_detail', args=[self.a.pk, plan_row.pk]))
        r = self.client.get(reverse('threat_exposure:plan_detail', args=[self.a.pk, plan_row.pk]))
        self.assertContains(r, 'Board plan')
        self.assertContains(r, 'not the actual score')
        d = overview.dashboard(self.a, staff=True)
        self.assertEqual(d['projected_plan']['plan'].pk, plan_row.pk)
        r = self.client.get(reverse('threat_exposure:overview', args=[self.a.pk]))
        self.assertContains(r, 'Board plan')
        r = self.client.get(reverse('accounts:organization_detail', args=[self.a.pk]) + '?tab=threat&te=roadmap')
        self.assertContains(r, 'Board plan')
        planner.set_status(self.su, plan_row, 'archived')
        self.assertIsNone(overview.dashboard(self.a, staff=True)['projected_plan'])

    def test_overview_keeps_the_empty_state_without_a_plan(self):
        self.login(self.su)
        r = self.client.get(reverse('threat_exposure:overview', args=[self.a.pk]))
        self.assertContains(r, 'No saved remediation plan')

    def test_isolation(self):
        other = recalc.recalculate(self.b, force=True)
        plan_b = RemediationPlan.objects.create(organization=self.b, name='B plan', based_on=other)
        tech = make_tech('plan-tech', orgs=[self.a])
        self.login(tech)
        self.assertEqual(self.client.get(reverse('threat_exposure:planner', args=[self.a.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse('threat_exposure:planner', args=[self.b.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse('threat_exposure:plan_detail',
                                                 args=[self.b.pk, plan_b.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse('threat_exposure:plan_detail',
                                                 args=[self.a.pk, plan_b.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('threat_exposure:plan_convert', args=[self.b.pk, plan_b.pk]),
                                          {'kind': 'ticket'}).status_code, 404)
        # a finding of another customer is never offered
        Finding.objects.create(organization=self.b, dedup_key='manual:b', title='B gap', category='endpoint')
        self.assertFalse([c for c in planner.candidates(self.a, self.result) if c['label'] == 'B gap'])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PlanConversionTests(TestCase):
    def setUp(self):
        set_system(threat_exposure_enabled=True)
        _setup_seed()
        _enable_psa_global()
        self.a = Organization.objects.create(name='Conv A', slug='conv-a')
        _enable_psa_for(self.a)
        self.su = User.objects.create_superuser('conv-su', 'su@example.invalid', 'pw')
        answer(self.a, 'identity-mfa-enforcement', 'missing')
        self.finding = Finding.objects.create(organization=self.a, dedup_key='manual:c1', title='Unpatched server',
                                              category='endpoint', severity='high', status='confirmed')
        recalc.recalculate(self.a, force=True)
        self.plan = planner.save_plan(self.su, self.a, 'Conv plan',
                                      [f'f:{self.finding.pk}', 'c:identity-mfa-enforcement@customer'])

    def test_converted_plan_is_never_duplicated(self):
        from psa.models import Ticket
        linked, skipped = planner.convert(self.plan, 'ticket', self.su)
        self.assertEqual(len(linked), 1)
        self.assertTrue(linked[0]['created'])
        self.assertEqual(len(skipped), 1)  # the control gap has no finding yet
        linked2, _ = planner.convert(self.plan, 'ticket', self.su)
        self.assertFalse(linked2[0]['created'])
        self.assertEqual(linked2[0]['record_id'], linked[0]['record_id'])
        self.assertEqual(Ticket.objects.filter(organization=self.a).count(), 1)
        self.plan.refresh_from_db()
        self.assertEqual(len(self.plan.conversions), 1)
        self.finding.refresh_from_db()
        self.assertEqual(self.finding.ticket_id, linked[0]['record_id'])

    def test_convert_view(self):
        from psa.models import Ticket
        self.client.force_login(self.su)
        url = reverse('threat_exposure:plan_convert', args=[self.a.pk, self.plan.pk])
        self.client.post(url, {'kind': 'ticket'})
        self.client.post(url, {'kind': 'ticket'})
        self.assertEqual(Ticket.objects.filter(organization=self.a).count(), 1)
        self.assertEqual(self.client.post(url, {'kind': 'bogus'}).status_code, 404)
