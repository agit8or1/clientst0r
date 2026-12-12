"""OPTIONAL AI (118.26): the AI client is always mocked; no provider is ever
called. Drafts are ai_suggested with sources, invalid output is dropped and
never stored, confirmation needs threat_confirm_ai, adjustments respect the
mode and the engine's bounds and go stale, AI off hides everything, and one
customer's records never reach another's prompt."""
import json
from unittest import mock

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.test import TestCase, override_settings

from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE
from threat_exposure import adjustments, provenance, recalc
from threat_exposure.ai import adjust, assists, core, drafting
from threat_exposure.models import (AIDraft, BusinessProfile, ControlAssessment, DataClassificationRecord,
                                    ExternalService, ScoreAdjustment, ScoreResult, ThreatExposureSettings)
from threat_exposure.wizard import answers, sections as S

from .test_foundation import make_tech, set_system
from . import test_profile as _tp
from .test_profile import _Base as ProfileBase, lenient_thresholds

PREPARE = 'psa_ai.services.policy_call.prepare_for_org'
COMPLETE = 'psa_ai.services.policy_call.complete_for_org'
LABEL = 'psa_ai.services.policy_call.model_label'


def ai_on(drafting_on=True, mode='off', max_points=10):
    set_system(threat_exposure_enabled=True, psa_ai_enabled=True)
    st = ThreatExposureSettings.get()
    st.ai_assistance_enabled = True
    st.ai_generated_assessment_enabled = drafting_on
    st.ai_adjustment_mode = mode
    st.ai_adjustment_max_points = max_points
    st.save()


class FakeAI:
    """Patches the psa_ai gateway; records prompts; returns `answer`."""

    def __init__(self, answer):
        self.answer = answer if isinstance(answer, str) else json.dumps(answer)
        self.prompts = []

    def complete(self, org, policy, profile, system, user_text):
        self.prompts.append(user_text)
        return self.answer, 10, 10

    def __enter__(self):
        self._p = [mock.patch(PREPARE, return_value=(object(), object())),
                   mock.patch(COMPLETE, side_effect=self.complete),
                   mock.patch(LABEL, return_value='mock-model')]
        for p in self._p:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in self._p:
            p.stop()


def first_control():
    return S.controls_for(S.SECTIONS['identity'])[0]


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AIBase(TestCase):
    def setUp(self):
        set_system(threat_exposure_enabled=True)
        self.a = Organization.objects.create(name='AI-A', slug='ai-a')
        self.b = Organization.objects.create(name='AI-B Secretco', slug='ai-b')
        self.su = User.objects.create_superuser('ai-su', 'su@example.invalid', 'pw')
        self.mgr = make_tech('ai-mgr', 'service_manager', [self.a])
        self.l2 = make_tech('ai-l2', 'tech_l2', [self.a])
        self.l1 = make_tech('ai-l1', 'tech_l1', [self.a])
        self.svc = ExternalService.objects.create(organization=self.a, name='Portal', app_type='web_app')

    def refs(self):
        _data, book = core.build_facts(self.su, self.a)
        return book


class AIOffTests(AIBase):
    def test_everything_hidden_and_refused_with_ai_off(self):
        self.client.force_login(self.su)
        self.assertEqual(self.client.get(f'/threat-exposure/{self.a.pk}/ai/').status_code, 404)
        self.assertEqual(self.client.post(f'/threat-exposure/{self.a.pk}/ai/generate/').status_code, 404)
        with self.assertRaises(core.Refused):
            drafting.generate(self.su, self.a)
        with self.assertRaises(core.Refused):
            assists.run(self.su, self.a, 'executive_summary')
        set_system(threat_exposure_enabled=True, psa_ai_enabled=False)
        st = ThreatExposureSettings.get()
        st.ai_assistance_enabled = True
        st.ai_generated_assessment_enabled = True
        st.ai_adjustment_mode = 'auto'
        st.save()
        self.assertFalse(core.assistance_on())  # psa_ai_enabled off wins
        self.assertEqual(adjustments.effective_ai_adjustment(self.a)[0], 'off')
        self.assertIsNone(adjust.needs_adjustment(self.a))
        self.assertEqual(adjust.request_due(), 0)
        from threat_exposure.wizard import service
        service.start(self.su, self.a, prefill=False)
        page = self.client.get(f'/threat-exposure/{self.a.pk}/wizard/')
        self.assertNotContains(page, 'Generate assessment with AI')
        self.assertNotContains(self.client.get(f'/threat-exposure/{self.a.pk}/profile/'), 'AI assistance')

    def test_drafting_switch_separate_from_assistance(self):
        ai_on(drafting_on=False)
        self.assertTrue(core.available(self.mgr, self.a))
        self.assertFalse(core.available(self.mgr, self.a, drafting=True))
        self.assertFalse(core.available(self.l2, self.a))  # no threat_ai_generate


class DraftingTests(AIBase):
    def setUp(self):
        super().setUp()
        ai_on()

    def test_generate_writes_ai_suggested_with_sources_and_drops_invalid(self):
        c = first_control()
        kept_ctl = S.controls_for(S.SECTIONS['identity'])[1]
        answers.save_control(self.l2, self.a, kept_ctl, {'state': 'missing'})
        out = {
            'profile': {'remote_employee_count': {'value': 7, 'refs': [f'customer:{self.a.pk}']},
                        'revenue_dependency': {'value': 'enormous', 'refs': [f'customer:{self.a.pk}']},
                        'operating_hours': {'value': '9-5', 'refs': ['asset:999999']}},
            'classifications': {'pii': {'present': True, 'refs': [f'customer:{self.a.pk}']},
                                'bogus': {'present': True, 'refs': [f'customer:{self.a.pk}']}},
            'controls': [
                {'key': c.key, 'state': 'enabled_unverified', 'reason': 'Tenant policy', 'refs':
                    [f'service:{self.svc.pk}']},
                {'key': kept_ctl.key, 'state': 'enabled_unverified', 'refs': [f'customer:{self.a.pk}']},
                {'key': S.controls_for(S.SECTIONS['endpoint'])[0].key, 'state': 'verified_effective',
                 'refs': [f'customer:{self.a.pk}']},
                {'key': 'no_such_control', 'state': 'missing', 'refs': [f'customer:{self.a.pk}']},
                {'key': S.controls_for(S.SECTIONS['email'])[0].key, 'state': 'missing'}],
            'services': [{'id': self.svc.pk, 'exposure': 'partner', 'refs': [f'service:{self.svc.pk}']},
                         {'id': 424242, 'exposure': 'partner', 'refs': [f'customer:{self.a.pk}']}],
            'score': 12, 'findings': [{'title': 'x'}], 'verified': True,
        }
        with FakeAI(out) as fake:
            draft = drafting.generate(self.mgr, self.a)
        self.assertEqual(len(fake.prompts), 1)
        self.assertEqual(draft.status, 'ok')
        row = ControlAssessment.objects.get(organization=self.a, control=c)
        self.assertEqual((row.state, row.provenance), ('enabled_unverified', 'ai_suggested'))
        self.assertTrue(row.provenance_sources)
        self.assertIsNone(row.verified_by_id)
        kept = ControlAssessment.objects.get(organization=self.a, control=kept_ctl)
        self.assertEqual((kept.state, kept.provenance), ('missing', 'manual'))  # never replaced
        self.assertFalse(ControlAssessment.objects.filter(organization=self.a, state='verified_effective').exists())
        self.assertFalse(ControlAssessment.objects.filter(organization=self.a,
                                                          control__key=S.controls_for(S.SECTIONS['email'])[0].key)
                         .exists())
        p = BusinessProfile.objects.get(organization=self.a)
        self.assertEqual((p.remote_employee_count, p.provenance), (7, 'ai_suggested'))
        self.assertNotEqual(p.revenue_dependency, 'enormous')
        self.assertFalse(p.operating_hours)
        self.assertEqual(DataClassificationRecord.objects.get(organization=self.a, classification='pii').provenance,
                         'ai_suggested')
        self.assertFalse(DataClassificationRecord.objects.filter(organization=self.a, classification='bogus')
                         .exists())
        self.svc.refresh_from_db()
        self.assertEqual((self.svc.exposure, self.svc.provenance), ('partner', 'ai_suggested'))
        items = {r['item'] for r in draft.detail['rejected']}
        for expected in ('score', 'findings', 'verified', 'profile.revenue_dependency', 'profile.operating_hours',
                         'class.bogus', 'control.no_such_control', 'service.424242'):
            self.assertIn(expected, items)
        self.assertEqual(ScoreAdjustment.objects.count(), 0)
        from threat_exposure.models import Finding
        self.assertFalse(Finding.objects.filter(organization=self.a).exists())

    def test_unparseable_output_stores_nothing(self):
        with FakeAI('I cannot comply, sorry.'):
            draft = drafting.generate(self.mgr, self.a)
        self.assertEqual(draft.status, 'failed')
        self.assertFalse(ControlAssessment.objects.filter(organization=self.a).exists())
        self.assertFalse(BusinessProfile.objects.filter(organization=self.a, provenance='ai_suggested').exists())

    def test_generate_needs_permission(self):
        with FakeAI({}), self.assertRaises(core.Refused):
            drafting.generate(self.l2, self.a)

    def test_other_customer_records_never_in_prompt(self):
        ExternalService.objects.create(organization=self.b, name='Secret-B-App')
        with FakeAI({}) as fake:
            drafting.generate(self.mgr, self.a)
        self.assertNotIn('Secret-B-App', fake.prompts[0])
        self.assertNotIn('Secretco', fake.prompts[0])
        self.assertIn('Portal', fake.prompts[0])
        self.client.force_login(self.mgr)
        self.assertEqual(self.client.get(f'/threat-exposure/{self.b.pk}/ai/').status_code, 404)


class ConfirmationTests(AIBase):
    def setUp(self):
        super().setUp()
        ai_on()
        c = first_control()
        with FakeAI({'controls': [{'key': c.key, 'state': 'missing', 'refs': [f'service:{self.svc.pk}']}]}):
            drafting.generate(self.mgr, self.a)
        self.row = ControlAssessment.objects.get(organization=self.a, control=c)

    def test_confirm_needs_permission(self):
        self.assertEqual(self.row.provenance, 'ai_suggested')
        with self.assertRaises(PermissionDenied):
            provenance.confirm(self.l1, [self.row])
        self.client.force_login(self.l1)
        self.client.post(f'/threat-exposure/{self.a.pk}/wizard/confirm/', {'selected': [f'control:{self.row.pk}']})
        self.row.refresh_from_db()
        self.assertEqual(self.row.provenance, 'ai_suggested')
        self.client.force_login(self.l2)
        page = self.client.get(f'/threat-exposure/{self.a.pk}/wizard/confirm/')
        self.assertContains(page, f'control:{self.row.pk}')
        self.client.post(f'/threat-exposure/{self.a.pk}/wizard/confirm/', {'selected': [f'control:{self.row.pk}']})
        self.row.refresh_from_db()
        self.assertEqual((self.row.provenance, self.row.confirmed_by_id), ('technician_verified', self.l2.pk))

    def test_reject_returns_to_unknown(self):
        self.client.force_login(self.l2)
        self.client.post(f'/threat-exposure/{self.a.pk}/wizard/confirm/',
                         {'selected': [f'control:{self.row.pk}'], 'action': 'reject'})
        self.row.refresh_from_db()
        self.assertEqual((self.row.state, self.row.provenance), ('unknown', 'unknown'))


class AssistTests(AIBase):
    def setUp(self):
        super().setUp()
        ai_on(drafting_on=False)

    def test_assist_stores_draft_with_records_and_rejects_uncited(self):
        ref = f'service:{self.svc.pk}'
        with FakeAI({'text': 'The portal is exposed.', 'refs': [ref]}):
            d = assists.run(self.mgr, self.a, 'executive_summary')
        self.assertEqual(d.status, 'ok')
        self.assertTrue(d.cited_records)
        with FakeAI({'text': 'Uncited claim.', 'refs': ['asset:999']}):
            d2 = assists.run(self.mgr, self.a, 'customer_communication')
        self.assertNotEqual(d2.status, 'ok')
        self.assertFalse(d2.text)
        self.client.force_login(self.mgr)
        self.assertEqual(self.client.get(f'/threat-exposure/{self.a.pk}/ai/drafts/{d.pk}/').status_code, 200)
        self.assertEqual(AIDraft.objects.filter(organization=self.a).count(), 2)


class AdjustmentTests(ProfileBase):
    synthetic = _tp.AdapterTests.synthetic  # the scored synthetic customer of the stage B tests
    def setUp(self):
        super().setUp()
        lenient_thresholds()
        self.synthetic()
        self.mgr = make_tech('adj-mgr', 'security_admin', [self.a])
        self.l2 = make_tech('adj-l2', 'tech_l2', [self.a])

    def score(self):
        return recalc.recalculate(self.a, force=True)

    def answer_for(self, points, ref=None):
        _d, book = core.build_facts(self.su, self.a, onboarding=False)
        return {'points': points, 'reason': 'Missed factor in the records.',
                'refs': [ref or next(iter(book.refs))]}

    def test_suggest_waits_for_approval_and_is_bounded(self):
        ai_on(mode='suggest', max_points=5)
        base = self.score()
        with FakeAI(self.answer_for(40)):
            adj = adjust.propose(self.a, self.su)
        self.assertEqual(adj.status, 'proposed')
        row = ScoreResult.objects.filter(organization=self.a).latest('computed_at', 'pk')
        self.assertEqual(row.final_score, row.engine_score)  # not applied before approval
        with self.assertRaises(PermissionDenied):
            adjustments.decide(self.l2, adj, 'accept')
        adjustments.decide(self.mgr, adj, 'accept')
        row = self.score()
        self.assertLessEqual(abs(row.final_score - row.engine_score), 5)
        self.assertEqual(row.final_score, min(100, row.engine_score + 5))
        self.assertTrue(base)

    def test_auto_applies_labelled_revertible_and_goes_stale(self):
        ai_on(mode='auto', max_points=10)
        self.score()
        with FakeAI(self.answer_for(-3)):
            adj = adjust.propose(self.a, self.su)
        self.assertEqual(adj.status, 'auto_applied')
        row = ScoreResult.objects.filter(organization=self.a).latest('computed_at', 'pk')
        self.assertEqual(row.final_score, max(0, row.engine_score - 3))
        self.assertIsNone(adjust.needs_adjustment(self.a))  # one per answer set
        # the answers change -> the adjustment goes stale, is dropped, and is re-requested in the background
        ControlAssessment.objects.filter(organization=self.a).first().delete()
        row = self.score()
        adj.refresh_from_db()
        self.assertEqual(adj.status, 'stale')
        self.assertEqual(row.final_score, row.engine_score)
        self.assertIsNotNone(adjust.needs_adjustment(self.a))
        with FakeAI(self.answer_for(-2)):
            self.assertEqual(adjust.request_due(), 1)
        adj2 = ScoreAdjustment.objects.filter(organization=self.a, status='auto_applied').get()
        adjustments.decide(self.mgr, adj2, 'revert')
        row = self.score()
        self.assertEqual(row.final_score, row.engine_score)

    def test_invalid_adjustment_output_rejected(self):
        ai_on(mode='auto')
        self.score()
        for bad in ({'points': 'lots', 'reason': 'x', 'refs': []}, {'points': 3, 'reason': '', 'refs': ['x']},
                    {'points': 3, 'reason': 'Because.', 'refs': ['asset:424242']}, 'not json'):
            with FakeAI(bad):
                self.assertIsNone(adjust.propose(self.a, self.su))
        self.assertFalse(ScoreAdjustment.objects.filter(organization=self.a).exists())

    def test_off_mode_never_calls_the_model(self):
        ai_on(mode='off')
        self.score()
        with FakeAI(self.answer_for(5)) as fake:
            self.assertIsNone(adjust.propose(self.a, self.su))
        self.assertEqual(fake.prompts, [])
