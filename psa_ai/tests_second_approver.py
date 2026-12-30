"""117.66 OPTIONAL AI: optional second approver for high-impact AI-suggested
actions (start workflow, escalate), and 117.94: the per-customer daily
request limit for documentation AI on the install-wide provider."""
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings

from accounts.models import Membership, Role
from audit.models import AuditLog
from core.models import Organization
from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
from psa_ai.models import AIActionLog, AIInstallationSettings, AISuggestion, AIUsageBucket
from psa_ai.tests import TEST_MIDDLEWARE, _enable_ai, _seed


def _second_approver(on=True):
    row = AIInstallationSettings.load()
    row.high_impact_second_approver = on
    row.save()


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SecondApproverTests(TestCase):

    def setUp(self):
        _seed()
        _enable_ai()
        from psa.tests._base import _make_msp_tech
        from tech_access.testing import grant
        self.org = Organization.objects.create(name='Two Keys', slug='two-keys')
        self.users = {}
        for name, level, role in (('tech', 'l1', Role.EDITOR), ('lead', 'l3', Role.OWNER),
                                  ('lead2', 'l3', Role.OWNER)):
            u = _make_msp_tech(User.objects.create_user(name, password='pw', email=f'{name}@x.test'))
            Membership.objects.update_or_create(user=u, organization=self.org,
                                                defaults={'role': role, 'is_active': True})
            grant(u, self.org, level)
            self.users[name] = u
        self.ticket = Ticket.objects.create(
            organization=self.org, subject='Server down', queue=Queue.objects.first(),
            status=TicketStatus.objects.filter(slug='new').first(), priority=TicketPriority.objects.first(),
            ticket_type=TicketType.objects.first())

    def _suggest(self, action_type='escalate', payload=None):
        return AISuggestion.objects.create(
            organization=self.org, native_ticket=self.ticket, kind='action',
            risk_level='high' if action_type in ('escalate', 'start_workflow') else 'low',
            review_state='draft', model_name='m', confidence=Decimal('0.9'), action_type=action_type,
            action_payload=payload if payload is not None else {'reason': 'outage'}, suggested_body='x',
            requested_by=self.users['tech'])

    def _post(self, who, s):
        c = Client()
        c.force_login(self.users[who])
        session = c.session
        session['current_organization_id'] = self.org.id
        session.save()
        return c.post(f'/psa/ai/suggestion/{s.pk}/apply/')

    def test_off_by_default_one_approval_applies(self):
        s = self._suggest()
        self._post('lead', s)
        s.refresh_from_db()
        self.assertEqual(s.review_state, 'approved')
        self.assertIsNone(s.first_approver)

    def test_two_different_approvers_needed(self):
        _second_approver()
        s = self._suggest()
        self._post('lead', s)
        s.refresh_from_db()
        self.assertEqual((s.review_state, s.first_approver), ('pending_review', self.users['lead']))
        self.assertFalse(AIActionLog.objects.filter(suggestion=s).exists())
        self.assertTrue(AuditLog.objects.filter(object_type='psa_ai.AISuggestion', object_id=s.pk,
                                                description__icontains='First approval').exists())
        # The same person cannot give the second approval.
        self._post('lead', s)
        s.refresh_from_db()
        self.assertEqual(s.review_state, 'pending_review')
        self.assertFalse(AIActionLog.objects.filter(suggestion=s).exists())
        self.assertTrue(AuditLog.objects.filter(object_id=s.pk, success=False,
                                                description__icontains='Second approval refused').exists())
        # A different lead can.
        self._post('lead2', s)
        s.refresh_from_db()
        self.assertEqual((s.review_state, s.reviewer), ('approved', self.users['lead2']))
        self.assertTrue(AIActionLog.objects.get(suggestion=s).success)

    def test_second_approval_needs_approve_others(self):
        _second_approver()
        s = self._suggest()
        self._post('lead', s)
        self._post('tech', s)  # L1: may not approve other people's requests
        s.refresh_from_db()
        self.assertEqual(s.review_state, 'pending_review')
        self.assertFalse(AIActionLog.objects.filter(suggestion=s).exists())

    def test_low_risk_actions_unaffected(self):
        _second_approver()
        s = self._suggest('set_status', {'target_slug': 'in-progress'})
        self._post('lead', s)
        s.refresh_from_db()
        self.assertEqual(s.review_state, 'approved')

    def test_applier_refuses_without_two_people(self):
        from psa_ai.services.action_applier import apply_suggestion
        _second_approver()
        s = self._suggest()
        log = apply_suggestion(s, actor=self.users['lead'])
        self.assertFalse(log.success)
        self.assertIn('Second approval required', log.error)
        s.first_approver = self.users['lead']
        s.save()
        self.assertFalse(apply_suggestion(s, actor=self.users['lead']).success)

    def test_ticket_page_shows_first_approval(self):
        _second_approver()
        s = self._suggest()
        self._post('lead', s)
        c = Client()
        c.force_login(self.users['lead2'])
        session = c.session
        session['current_organization_id'] = self.org.id
        session.save()
        page = c.get(f'/psa/t/{self.ticket.ticket_number}/')
        self.assertContains(page, 'Give second approval and apply')
        self.assertContains(page, 'data-testid="ai-first-approval"')


class DocsAIDailyRequestLimitTests(TestCase):
    class _Provider:
        def __init__(self):
            self.calls = 0

        def generate(self, system_prompt='', user_prompt='', **kw):
            self.calls += 1
            return {'success': True, 'content': 'ok'}

    def setUp(self):
        self.org = Organization.objects.create(name='Docs Budget', slug='docs-budget')
        self.other = Organization.objects.create(name='Docs Budget 2', slug='docs-budget-2')
        from core.models import SystemSetting
        ss = SystemSetting.get_settings()
        ss.psa_ai_enabled = True
        ss.save()

    def _limit(self, n):
        row = AIInstallationSettings.load()
        row.docs_ai_daily_requests = n
        row.save()

    def _guarded(self, org):
        from docs.services.ai_guard import GuardedProvider
        inner = self._Provider()
        return inner, GuardedProvider(inner, org, 'ollama')

    def test_no_limit_by_default(self):
        inner, g = self._guarded(self.org)
        for _ in range(5):
            self.assertTrue(g.generate(user_prompt='hello')['success'])
        self.assertEqual(inner.calls, 5)
        self.assertFalse(AIUsageBucket.objects.filter(scope='docs').exists())

    def test_limit_per_customer_per_day(self):
        from docs.services.ai_guard import DAILY_LIMIT_REFUSAL
        self._limit(2)
        inner, g = self._guarded(self.org)
        self.assertTrue(g.generate(user_prompt='a')['success'])
        self.assertTrue(g.generate(user_prompt='b')['success'])
        third = g.generate(user_prompt='c')
        self.assertFalse(third['success'])
        self.assertEqual(third['error'], DAILY_LIMIT_REFUSAL)
        self.assertEqual(inner.calls, 2)
        # Another customer has its own count.
        inner2, g2 = self._guarded(self.other)
        self.assertTrue(g2.generate(user_prompt='a')['success'])
        self.assertEqual(AIUsageBucket.objects.get(scope='docs', organization=self.org).generations, 2)

    def test_refused_text_does_not_use_the_budget(self):
        self._limit(1)
        inner, g = self._guarded(self.org)
        self.assertFalse(g.generate(user_prompt='admin password: hunter2hunter2')['success'])
        self.assertTrue(g.generate(user_prompt='fine')['success'])

    def test_zero_refuses_everything(self):
        self._limit(0)
        inner, g = self._guarded(self.org)
        self.assertFalse(g.generate(user_prompt='a')['success'])
        self.assertEqual(inner.calls, 0)

    def test_installation_form_saves_and_audits(self):
        from psa_ai.profile_views import InstallationForm
        form = InstallationForm({'monthly_budget_cents': '', 'docs_ai_daily_requests': '50',
                                 'high_impact_second_approver': 'on', 'command_allowlist': ''},
                                instance=AIInstallationSettings.load())
        self.assertTrue(form.is_valid(), form.errors)
        row = form.save()
        self.assertEqual((row.docs_ai_daily_requests, row.high_impact_second_approver), (50, True))
