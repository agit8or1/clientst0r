"""118.20 threat scenarios: the pure scenario model (the spec's list,
determinism, unknown handling, each scenario's drivers, overrides, not
applicable, weakest scope), storage with the ScoreResult, the pages and the
Customer 360 section, isolation (scenario 12) and the module switch."""
import json
from dataclasses import replace
from datetime import datetime

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE
from threat_exposure import recalc, seed_data
from threat_exposure.models import ControlAssessment, ControlDefinition, ScoreEngineData, ScoreResult
from threat_exposure.scoring import AssessmentInputs, CategoryApplicability, ControlResult, Scope, compute
from threat_exposure.scoring import constants as C
from threat_exposure.scoring import scenarios as S
from threat_exposure.tests.test_foundation import make_tech, set_system

AS_OF = datetime(2026, 12, 1, 12, 0, 0)
SPEC_TITLES = (
    'Internet-facing application compromise', 'Ransomware', 'Business email compromise', 'Credential theft',
    'Unauthorized remote access', 'Data exfiltration', 'Insider threats', 'Vendor compromise',
    'Cloud account compromise', 'Unauthorized file sharing', 'Backup destruction', 'Loss of critical infrastructure',
    'Physical equipment theft', 'Business interruption', 'Sensitive information disclosure',
    'Loss of critical vendor services',
)
SERVICE = 'service:1'


def _category(key):
    for prefix, cat in (('external-exposure-', C.EXTERNAL_EXPOSURE), ('internal-network-', C.INTERNAL_NETWORK),
                        ('identity-', C.IDENTITY), ('endpoint-', C.ENDPOINT), ('remote-access-', C.REMOTE_ACCESS),
                        ('email-', C.EMAIL), ('cloud-saas-', C.CLOUD_SAAS), ('data-protection-', C.DATA_PROTECTION),
                        ('backup-', C.BACKUP), ('monitoring-', C.MONITORING), ('physical-', C.PHYSICAL),
                        ('third-party-', C.THIRD_PARTY), ('human-', C.HUMAN)):
        if key.startswith(prefix):
            return cat
    raise AssertionError(key)


def inputs_for(defn, state, *, others=C.UNKNOWN, extra=(), applicability=()):
    """Every control of every scenario (unknown), with this scenario's drivers in `state`."""
    drivers = {k for k, _w in defn.prevent + defn.recover} if defn else set()
    keys = sorted({k for d in S.SCENARIOS for k, _w in d.prevent + d.recover})
    controls = []
    for k in keys:
        cat = _category(k)
        sid = SERVICE if cat == C.EXTERNAL_EXPOSURE else None
        controls.append(ControlResult(control_id=k, category=cat, scope_id=sid, name=k,
                                      state=state if k in drivers else others, observed_at=AS_OF,
                                      evidence_source='technician', provenance=C.PROVENANCE_TECHNICIAN_VERIFIED))
    scopes = (Scope(SERVICE, name='Portal', kind='service', exposure=C.EXPOSURE_INTERNET_FACING, criticality=4),)
    return AssessmentInputs(scopes=scopes, controls=tuple(controls) + tuple(extra), as_of=AS_OF,
                            applicability=tuple(applicability))


def scen(inputs, key):
    return S.evaluate_scenario(S.definition(key), compute(inputs, explain=False))


class ScenarioCatalogTests(SimpleTestCase):
    def test_every_spec_scenario_is_modelled(self):
        self.assertEqual(tuple(s.title for s in S.SCENARIOS), SPEC_TITLES)
        self.assertEqual(len(set(S.SCENARIO_KEYS)), len(SPEC_TITLES))

    def test_every_driver_is_a_catalog_control(self):
        catalog = {k for k, _f in seed_data.control_rows()}
        for d in S.SCENARIOS:
            for k, w in d.prevent + d.recover:
                with self.subTest(scenario=d.key, control=k):
                    self.assertIn(k, catalog)
                    self.assertGreater(w, 0)
            self.assertTrue(d.prevent, d.key)
            for cat in d.primary_categories:
                self.assertIn(cat, C.CATEGORIES)


class ScenarioModelTests(SimpleTestCase):
    def test_deterministic(self):
        inp = inputs_for(S.definition('ransomware'), C.PARTIALLY_IMPLEMENTED, others=C.MISSING)
        a = S.payload(compute(inp, explain=False))
        b = S.payload(compute(inp, explain=False))
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))
        self.assertEqual(a['model_version'], S.SCENARIO_MODEL_VERSION)

    def test_unknown_is_insufficient_never_secure(self):
        unknown = inputs_for(None, C.UNKNOWN)
        verified = inputs_for(None, C.UNKNOWN, others=C.VERIFIED_EFFECTIVE)
        res_u = S.evaluate(compute(unknown, explain=False))
        res_v = {s.key: s for s in S.evaluate(compute(verified, explain=False))}
        for s in res_u:
            with self.subTest(scenario=s.key):
                self.assertTrue(s.insufficient)
                self.assertIsNone(s.residual)
                self.assertEqual(s.band, C.BAND_INSUFFICIENT)
                self.assertGreater(s.residual_estimate, 0)
                self.assertGreater(s.residual_estimate, res_v[s.key].residual_estimate)
                self.assertEqual(s.existing, ())
                self.assertTrue(s.unknown)

    def test_each_scenario_responds_to_its_own_drivers(self):
        for d in S.SCENARIOS:
            with self.subTest(scenario=d.key):
                missing = scen(inputs_for(d, C.MISSING), d.key)
                verified = scen(inputs_for(d, C.VERIFIED_EFFECTIVE), d.key)
                self.assertFalse(missing.insufficient)
                self.assertFalse(verified.insufficient)
                self.assertGreater(missing.residual, verified.residual)
                self.assertGreaterEqual(missing.inherent, missing.residual)
                self.assertEqual(set(missing.missing), {k for k, _w in d.prevent + d.recover})
                self.assertEqual(set(verified.existing), {k for k, _w in d.prevent + d.recover})
                self.assertIsNotNone(missing.projected_residual)
                self.assertLess(missing.projected_residual, missing.residual)
                self.assertTrue(1 <= missing.likelihood_level <= 5 and 1 <= missing.impact_level <= 5)

    def test_largest_weighted_gap_listed_first(self):
        d = S.definition('ransomware')
        s = scen(inputs_for(d, C.MISSING), 'ransomware')
        top_weight = max(w for _k, w in d.prevent + d.recover)
        weights = dict(d.prevent + d.recover)
        self.assertEqual(weights[s.missing[0]], top_weight)

    def test_critical_override_sets_a_floor_and_is_never_hidden(self):
        floor_ctl = ControlResult(control_id='backup-recoverable-backups-for-critical-systems-x', category=C.BACKUP,
                                  state=C.FAILED, override_key=C.OVERRIDE_NO_RECOVERABLE_BACKUPS, observed_at=AS_OF)
        s = scen(inputs_for(None, C.UNKNOWN, extra=(floor_ctl,)), 'ransomware')
        self.assertFalse(s.insufficient)
        self.assertGreaterEqual(s.residual, 85)
        self.assertEqual(s.floor, 85)
        self.assertIn(C.OVERRIDE_NO_RECOVERABLE_BACKUPS, s.overrides)
        # a scenario that does not name the override is not floored
        self.assertEqual(scen(inputs_for(None, C.UNKNOWN, extra=(floor_ctl,)), 'physical_theft').floor, 0)

    def test_accepted_risk_keeps_its_technical_state(self):
        d = S.definition('business_email_compromise')
        base = inputs_for(d, C.MISSING)
        accepted = replace(base, controls=tuple(
            replace(c, state=C.ACCEPTED_RISK, underlying_state=C.MISSING, accepted_risk=True)
            if c.control_id in dict(d.prevent) else c for c in base.controls))
        self.assertEqual(scen(base, d.key).residual, scen(accepted, d.key).residual)

    def test_category_not_applicable_makes_scenario_not_applicable(self):
        na = (CategoryApplicability(C.PHYSICAL, False, 'Fully remote company', 'admin'),)
        s = scen(inputs_for(S.definition('physical_theft'), C.MISSING, applicability=na), 'physical_theft')
        self.assertFalse(s.applicable)
        self.assertIsNone(s.residual)
        self.assertEqual(s.band, C.BAND_NOT_APPLICABLE)
        self.assertIn('Fully remote company', s.na_reason)

    def test_no_internet_facing_service_stays_insufficient(self):
        d = S.definition('internet_app_compromise')
        inp = inputs_for(d, C.VERIFIED_EFFECTIVE)
        inp = replace(inp, scopes=(), controls=tuple(c for c in inp.controls if c.category != C.EXTERNAL_EXPOSURE))
        s = scen(inp, d.key)
        self.assertTrue(s.insufficient)
        self.assertIn('internet-facing', s.insufficient_reason)

    def test_weakest_scope_is_not_masked(self):
        d = S.definition('ransomware')
        good = [ControlResult(control_id='endpoint-edr-coverage', category=C.ENDPOINT, scope_id=f'asset:{i}',
                              state=C.VERIFIED_EFFECTIVE, observed_at=AS_OF) for i in range(20)]
        bad = ControlResult(control_id='endpoint-edr-coverage', category=C.ENDPOINT, scope_id='asset:99',
                            state=C.MISSING, observed_at=AS_OF)
        base = inputs_for(d, C.VERIFIED_EFFECTIVE)
        inp = replace(base, controls=tuple(
            c for c in base.controls if c.control_id != 'endpoint-edr-coverage') + tuple(good) + (bad,))
        s = scen(inp, 'ransomware')
        row = next(r for r in s.safeguards if r.control_id == 'endpoint-edr-coverage')
        self.assertEqual(row.status, 'missing')
        self.assertEqual(row.credit, 0.0)
        self.assertIn('asset:99', s.affected_scopes)
        self.assertIn('endpoint-edr-coverage', s.missing)

    def test_heatmap_never_plots_insufficient_data(self):
        items = S.payload(compute(inputs_for(None, C.UNKNOWN), explain=False))['items']
        heat = S.heatmap(items)
        plotted = sum(len(c['items']) for r in heat['rows'] for c in r['cells'])
        self.assertEqual(plotted, 0)
        self.assertEqual(len(heat['insufficient']), len(S.SCENARIOS))
        self.assertEqual([r['level'] for r in heat['rows']], [5, 4, 3, 2, 1])

    def test_ratings_are_not_probabilities(self):
        s = scen(inputs_for(S.definition('ransomware'), C.MISSING), 'ransomware')
        self.assertIn('not measured incident probabilities', s.explanation[0])


def answer(org, key, state):
    ctl = ControlDefinition.objects.get(key=key)
    ControlAssessment.objects.update_or_create(
        organization=org, control=ctl, scope_key='customer',
        defaults=dict(scope_kind='customer', state=state, provenance='manual', observed_at=timezone.now()))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ScenarioStorageAndPageTests(TestCase):
    def setUp(self):
        set_system(threat_exposure_enabled=True)
        self.a = Organization.objects.create(name='Scen A', slug='scen-a')
        self.b = Organization.objects.create(name='Scen B', slug='scen-b')
        self.su = User.objects.create_superuser('scen-su', 'su@example.invalid', 'pw')
        for key, _w in S.definition('ransomware').prevent:
            answer(self.a, key, 'missing')

    def login(self, user):
        self.client.force_login(user)

    def test_recalc_stores_scenarios_with_the_result(self):
        row = recalc.recalculate(self.a, force=True)
        stored = row.breakdown['scenarios']
        self.assertEqual(stored['model_version'], S.SCENARIO_MODEL_VERSION)
        self.assertEqual([s['key'] for s in stored['items']], list(S.SCENARIO_KEYS))
        ransom = next(s for s in stored['items'] if s['key'] == 'ransomware')
        self.assertIn('endpoint-edr-coverage', ransom['missing'])
        # the engine inputs are kept for the latest result only
        self.assertTrue(ScoreEngineData.objects.filter(result=row).exists())
        row2 = recalc.recalculate(self.a, force=True)
        self.assertEqual(ScoreEngineData.objects.filter(organization=self.a).count(), 1)
        self.assertEqual(ScoreEngineData.objects.get(organization=self.a).result_id, row2.pk)
        self.assertEqual(row2.engine_data.engine_inputs().as_of, row2.engine_result.inputs.as_of)

    def test_pages_render_stored_scenarios(self):
        recalc.recalculate(self.a, force=True)
        self.login(self.su)
        r = self.client.get(reverse('threat_exposure:scenarios', args=[self.a.pk]))
        self.assertContains(r, 'Likelihood and impact heatmap')
        self.assertContains(r, 'Ransomware')
        self.assertContains(r, 'not statistically validated')
        r = self.client.get(reverse('threat_exposure:scenario_detail', args=[self.a.pk, 'ransomware']))
        self.assertContains(r, 'Missing safeguards')
        self.assertContains(r, 'Affected business processes')
        self.assertContains(r, 'Projected')
        self.assertEqual(self.client.get(reverse('threat_exposure:scenario_detail',
                                                 args=[self.a.pk, 'no-such'])).status_code, 404)
        r = self.client.get(reverse('accounts:organization_detail', args=[self.a.pk]) + '?tab=threat&te=scenarios')
        self.assertContains(r, 'Likelihood and impact heatmap')
        self.assertNotContains(r, 'available in a later release', status_code=200)

    def test_page_without_stored_scenarios_says_so(self):
        ScoreResult.objects.create(organization=self.a, model_version='tea-2026.1', inputs_hash='h', breakdown={})
        self.login(self.su)
        r = self.client.get(reverse('threat_exposure:scenarios', args=[self.a.pk]))
        self.assertContains(r, 'predates threat scenarios')

    def test_isolation_and_permissions(self):
        recalc.recalculate(self.b, force=True)
        tech = make_tech('scen-tech', orgs=[self.a])
        self.login(tech)
        self.assertEqual(self.client.get(reverse('threat_exposure:scenarios', args=[self.a.pk])).status_code, 200)
        for name, args in (('threat_exposure:scenarios', [self.b.pk]),
                           ('threat_exposure:scenario_detail', [self.b.pk, 'ransomware'])):
            self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 404)
        customer = User.objects.create_user('scen-cust', password='pw')
        self.login(customer)
        self.assertIn(self.client.get(reverse('threat_exposure:scenarios', args=[self.a.pk])).status_code, (403, 404))

    def test_module_off_is_404(self):
        set_system(threat_exposure_enabled=False)
        self.login(self.su)
        self.assertEqual(self.client.get(reverse('threat_exposure:scenarios', args=[self.a.pk])).status_code, 404)
