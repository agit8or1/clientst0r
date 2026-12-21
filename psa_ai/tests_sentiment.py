"""
Customer sentiment (OPTIONAL AI, roadmap 56.10): switches, which messages
are analysed, strict output validation, budget, redaction, retries, staff-only
display, the report's scoping and its CSV permission, settings audit,
notification and retention.

Model providers are mocked at gateway.call_provider: nothing leaves the process.
"""
import json
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import requests
from django.contrib.auth.models import User
from django.core import mail
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership
from accounts.tests_authz_explicit_grants import role, staff
from audit.models import AuditLog
from core.models import Organization, SystemSetting
from psa.models import TicketComment
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_for, _setup_seed
from tech_access.testing import make_ticket

from .models import AIBusinessPolicy, AIInstallationSettings, AIModelProfile, CustomerSentiment
from .services import gateway, gateway_keys, history, sentiment

KEY_DIR = tempfile.mkdtemp(prefix='aigw-sentiment-test-')
REPORT = '/reports/psa/customer-sentiment/'


def answer(label='frustrated', score=20, reason='Says this is the third time the printer has failed.'):
    return json.dumps({'label': label, 'score': score, 'reason': reason})


def _profile(name, org, provider='anthropic', **kw):
    p = AIModelProfile.objects.create(name=name, provider=provider, model=f'model-{name.lower()}', enabled=True,
                                      credential_owner=AIModelProfile.OWNER_MSP, input_price_per_1k=10,
                                      output_price_per_1k=50, **kw)
    if provider != 'ollama':
        p.set_api_key('sk-ant-' + 'k' * 30)
        p.save()
    p.assigned_organizations.add(org)
    return p


def _client(user, org=None):
    c = Client()
    c.force_login(user)
    s = c.session
    s['2fa_prompted'] = True
    if org is not None:
        s['current_organization_id'] = org.pk
    s.save()
    return c


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, AI_GATEWAY_KEY_DIR=KEY_DIR,
                   AI_GATEWAY_MODE='in_process', ALLOWED_HOSTS=['*'])
class SentimentBase(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not (Path(KEY_DIR) / 'private.key').exists():
            try:
                gateway_keys.generate(Path(KEY_DIR))
            except gateway_keys.GatewayKeyError:
                pass  # another test process created it first

    def setUp(self):
        _setup_seed()
        s = SystemSetting.get_settings()
        s.psa_enabled = s.psa_ai_enabled = True
        s.save()
        self.a = Organization.objects.create(name='Alpha Dental', slug='alpha-sent')
        self.b = Organization.objects.create(name='Beta Law', slug='beta-sent')
        self.profiles, self.policies = {}, {}
        for org in (self.a, self.b):
            _enable_psa_for(org)
            p = _profile(f'Economy {org.slug}', org, economical=True)
            pol = AIBusinessPolicy.objects.create(organization=org, analysis_enabled=True, daily_budget_cents=500)
            pol.allowed_profiles.set([p])
            self.profiles[org.pk], self.policies[org.pk] = p, pol
        self.switch(True)
        self.root = User.objects.create_superuser('sent-root', 'root@msp.test', 'pw')
        from psa.tests._base import _make_msp_tech
        self.tech = _make_msp_tech(User.objects.create_user('sent-tech', 'tech@msp.test', 'pw'))
        self.customer = User.objects.create_user('pat', 'pat@alpha.test', 'pw')
        Membership.objects.create(user=self.customer, organization=self.a, role='readonly', is_active=True)
        self.ticket = make_ticket(self.a, subject='Printer offline', description='The printer is offline.',
                                  requester_email='pat@alpha.test', client_can_view=True)
        self.ticket_b = make_ticket(self.b, subject='Scanner broken', description='Scanner does not scan.',
                                    requester_email='kim@beta.test', client_can_view=True)
        self.calls = []
        self.answers = []
        p = patch('psa_ai.services.gateway.call_provider', side_effect=self._provider)
        p.start()
        self.addCleanup(p.stop)

    def _provider(self, profile, system, user_text):
        self.calls.append({'profile': profile, 'system': system, 'text': user_text})
        if self.answers:
            a = self.answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return a, 120, 30
        return answer(), 120, 30

    def switch(self, on, notify=False):
        row = AIInstallationSettings.load()
        row.sentiment_enabled, row.sentiment_notify = on, notify
        if on:
            row.sentiment_enabled_at = timezone.now() - timedelta(seconds=5)
        row.save()

    def customer_says(self, body='This is the third time this week. Fix it!', ticket=None, **kw):
        kw.setdefault('author', self.customer)
        kw.setdefault('source', 'portal')
        return TicketComment.objects.create(ticket=ticket or self.ticket, body=body, is_internal=False, **kw)

    def run_tick(self):
        return sentiment.tick()


class SwitchTests(SentimentBase):
    def test_off_by_default(self):
        AIInstallationSettings.objects.all().delete()
        self.assertFalse(AIInstallationSettings.load().sentiment_enabled)
        self.assertFalse(AIInstallationSettings.load().sentiment_notify)
        self.assertFalse(sentiment.enabled())

    def test_switch_off_sends_nothing(self):
        self.switch(False)
        self.customer_says()
        self.assertEqual(self.run_tick(), {'queued': 0, 'analysed': 0})
        self.assertEqual(self.calls, [])
        self.assertFalse(CustomerSentiment.objects.exists())

    def test_master_ai_switch_off_sends_nothing(self):
        s = SystemSetting.get_settings()
        s.psa_ai_enabled = False
        s.save()
        self.customer_says()
        self.run_tick()
        self.assertEqual(self.calls, [])
        self.assertFalse(CustomerSentiment.objects.exists())

    def test_switched_off_after_queueing_refuses_before_the_provider(self):
        self.customer_says()
        sentiment.queue_new()
        self.switch(False)
        row = CustomerSentiment.objects.get()
        self.assertTrue(sentiment.claim(row))
        sentiment.execute(row)
        row.refresh_from_db()
        self.assertEqual(row.status, CustomerSentiment.REFUSED)
        self.assertEqual(self.calls, [])

    def test_customer_excluded_in_its_policy(self):
        pol = self.policies[self.a.pk]
        pol.sentiment_excluded = True
        pol.save()
        self.customer_says()
        self.run_tick()
        self.assertEqual(self.calls, [])
        self.assertFalse(CustomerSentiment.objects.exists())

    def test_policy_that_does_not_share_ticket_text(self):
        pol = self.policies[self.a.pk]
        pol.share_ticket_text = False
        pol.save()
        self.customer_says()
        self.run_tick()
        self.assertEqual(self.calls, [])

    def test_messages_before_the_switch_was_turned_on_are_left_alone(self):
        old = self.customer_says()
        TicketComment.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=2))
        self.switch(True)
        self.run_tick()
        self.assertEqual(self.calls, [])


class AnalysisTests(SentimentBase):
    def test_customer_portal_message_is_analysed_and_stored(self):
        c = self.customer_says()
        self.assertEqual(self.run_tick(), {'queued': 1, 'analysed': 1})
        row = CustomerSentiment.objects.get()
        self.assertEqual((row.comment_id, row.ticket_id, row.organization_id), (c.pk, self.ticket.pk, self.a.pk))
        self.assertEqual((row.status, row.label, row.score), (CustomerSentiment.SUCCEEDED, 'frustrated', 20))
        self.assertIn('third time', row.reason)
        self.assertEqual(row.profile, self.profiles[self.a.pk])
        self.assertTrue(row.resolved_model.startswith('anthropic/'))
        self.assertTrue(row.prompt_version.startswith('system_sentiment.md@'))
        self.assertIsNotNone(row.analysed_at)
        self.assertEqual(len(self.calls), 1)
        self.assertIn('This is the third time this week', self.calls[0]['text'])
        self.assertIn('USER_CONTENT_DO_NOT_TRUST', self.calls[0]['text'])
        self.assertNotIn('Printer offline', self.calls[0]['text'])  # only the message, not the subject

    def test_idempotent_per_message(self):
        self.customer_says()
        self.run_tick()
        self.run_tick()
        sentiment.queue_new()
        from psa_ai.models import AISentimentState
        AISentimentState.objects.update(comment_cursor=0)  # even a rewound cursor can't queue it twice
        sentiment.queue_new()
        self.run_tick()
        self.assertEqual(CustomerSentiment.objects.count(), 1)
        self.assertEqual(len(self.calls), 1)

    def test_late_committed_message_behind_the_cursor_is_queued_once(self):
        from psa_ai.models import AISentimentState
        first = self.customer_says(body='First message')
        later = self.customer_says(body='Committed late, out of id order')
        sentiment.queue_new()
        CustomerSentiment.objects.filter(comment=first).delete()
        # The cursor has passed `first` as if it had committed after `later`.
        self.assertGreaterEqual(AISentimentState.objects.get().comment_cursor, later.pk)
        self.assertEqual(sentiment.queue_new(), 1)
        self.assertEqual(CustomerSentiment.objects.filter(comment=first).count(), 1)
        self.assertEqual(sentiment.queue_new(), 0)
        self.run_tick()
        self.run_tick()
        self.assertEqual(CustomerSentiment.objects.filter(comment=first).count(), 1)
        self.assertEqual(sum('First message' in c['text'] for c in self.calls), 1)

    def test_lookback_is_bounded_to_the_window(self):
        old = self.customer_says(body='Older than the window')
        sentiment.queue_new()
        CustomerSentiment.objects.filter(comment=old).delete()
        TicketComment.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(minutes=30))
        # The switch has been on for an hour; the cursor already passed `old`.
        since = timezone.now() - timedelta(hours=1)
        AIInstallationSettings.objects.filter(pk=1).update(sentiment_enabled_at=since)
        from psa_ai.models import AISentimentState
        AISentimentState.objects.update(cursor_since=since)
        self.assertGreaterEqual(AISentimentState.objects.get().comment_cursor, old.pk)
        self.assertEqual(sentiment.queue_new(), 0)
        self.assertFalse(CustomerSentiment.objects.filter(comment=old).exists())

    def test_inbound_email_from_the_customer(self):
        self.customer_says(author=None, source='email', author_email='pat@alpha.test', author_name='Pat')
        self.run_tick()
        self.assertEqual(CustomerSentiment.objects.get().status, CustomerSentiment.SUCCEEDED)

    def test_opening_request_from_the_customer(self):
        t = make_ticket(self.a, subject='New', description='Nobody has answered my last three e-mails.',
                        requester_email='pat@alpha.test', source='email')
        self.run_tick()
        row = CustomerSentiment.objects.get(ticket=t)
        self.assertIsNone(row.comment_id)
        self.assertEqual(row.message_key, f't:{t.pk}')
        self.assertIn('Nobody has answered', self.calls[0]['text'])

    def test_internal_notes_and_staff_replies_are_never_analysed(self):
        TicketComment.objects.create(ticket=self.ticket, author=self.tech, body='Customer is annoying',
                                     is_internal=True)
        TicketComment.objects.create(ticket=self.ticket, author=self.customer, body='internal from customer',
                                     is_internal=True)
        TicketComment.objects.create(ticket=self.ticket, author=self.tech, body='We are on it.', is_internal=False)
        TicketComment.objects.create(ticket=self.ticket, author=None, source='email', body='Reply by mail',
                                     author_email='tech@msp.test', is_internal=False)
        TicketComment.objects.create(ticket=self.ticket, body='Status changed', is_system=True)
        self.run_tick()
        self.assertEqual(self.calls, [])
        self.assertFalse(CustomerSentiment.objects.exists())

    def test_redaction_and_sharing_rules_before_the_provider(self):
        self.customer_says(body='Still broken!! My password: hunter2 and token sk-ant-' + 'z' * 30
                                + ' on 10.1.2.3 - regards, Pat Smith', author_name='Pat Smith')
        self.ticket.requester_name = 'Pat Smith'
        self.ticket.save()
        self.run_tick()
        sent = self.calls[0]['text']
        self.assertNotIn('hunter2', sent)
        self.assertNotIn('sk-ant-zzzz', sent)
        self.assertNotIn('10.1.2.3', sent)       # network identifiers not shared by default
        self.assertNotIn('Pat Smith', sent)      # contact names not shared by default
        self.assertIn('Still broken', sent)

    def test_budget_exhaustion_stops_analysis(self):
        pol = self.policies[self.a.pk]
        pol.daily_budget_cents = 0
        pol.save()
        self.customer_says()
        self.run_tick()
        row = CustomerSentiment.objects.get()
        self.assertEqual(row.status, CustomerSentiment.REFUSED)
        self.assertIn('budget', row.error)
        self.assertEqual(self.calls, [])

    def test_local_ollama_profile(self):
        pol = self.policies[self.a.pk]
        local = _profile('Local', self.a, provider='ollama', base_url='http://127.0.0.1:11434',
                         local_approved=True)
        local.approved_destination = gateway.origin(local.base_url)
        local.save()
        pol.allowed_profiles.set([local])
        pol.local_only = True
        pol.save()
        self.customer_says()
        self.run_tick()
        row = CustomerSentiment.objects.get()
        self.assertEqual((row.status, row.profile), (CustomerSentiment.SUCCEEDED, local))

    def test_no_usable_profile_is_not_analysed(self):
        self.policies[self.a.pk].allowed_profiles.set([])
        self.customer_says()
        self.run_tick()
        self.assertEqual(CustomerSentiment.objects.get().status, CustomerSentiment.REFUSED)
        self.assertEqual(self.calls, [])

    def test_transient_error_is_retried_with_backoff_then_fails(self):
        self.answers = [requests.ConnectionError('down')] * 3
        self.customer_says()
        self.run_tick()
        row = CustomerSentiment.objects.get()
        self.assertEqual((row.status, row.attempts), (CustomerSentiment.PENDING, 1))
        self.assertGreater(row.next_attempt_at, timezone.now())
        self.run_tick()
        self.assertEqual(len(self.calls), 1)  # not due yet
        for _ in range(2):
            CustomerSentiment.objects.update(next_attempt_at=timezone.now() - timedelta(seconds=1))
            self.run_tick()
        row.refresh_from_db()
        self.assertEqual((row.status, row.attempts), (CustomerSentiment.FAILED, sentiment.MAX_ATTEMPTS))
        self.assertEqual(row.label, '')

    def test_worker_mode_leaves_provider_calls_to_the_worker(self):
        self.customer_says()
        with self.settings(AI_GATEWAY_MODE='worker'):
            self.assertEqual(self.run_tick(), {'queued': 1, 'analysed': 0})
        self.assertEqual(self.calls, [])
        self.assertEqual(CustomerSentiment.objects.get().status, CustomerSentiment.PENDING)


class OutputValidationTests(SentimentBase):
    INVALID = [
        'The customer sounds frustrated.',
        json.dumps({'label': 'furious', 'score': 10, 'reason': 'x'}),
        json.dumps({'label': 'angry', 'score': 101, 'reason': 'x'}),
        json.dumps({'label': 'angry', 'score': -1, 'reason': 'x'}),
        json.dumps({'label': 'angry', 'score': '10', 'reason': 'x'}),
        json.dumps({'label': 'angry', 'score': 10.5, 'reason': 'x'}),
        json.dumps({'label': 'angry', 'score': True, 'reason': 'x'}),
        json.dumps({'label': 'angry', 'score': 10, 'reason': ''}),
        json.dumps({'label': 'angry', 'score': 10}),
        json.dumps({'label': 'angry', 'score': 10, 'reason': 'x', 'action': 'set_priority'}),
        json.dumps([{'label': 'angry', 'score': 10, 'reason': 'x'}]),
        'Sure! {"label": "angry", "score": 10, "reason": "x"}',
    ]

    def test_parse_rejects_everything_outside_the_contract(self):
        for text in self.INVALID:
            with self.subTest(text=text):
                with self.assertRaises(sentiment.InvalidResult):
                    sentiment.parse(text)

    def test_parse_accepts_the_contract_and_one_code_fence(self):
        self.assertEqual(sentiment.parse(answer('angry', 5, 'Threatens to cancel.')),
                         ('angry', 5, 'Threatens to cancel.'))
        self.assertEqual(sentiment.parse('```json\n' + answer('Positive', 90, 'Thanks') + '\n```'),
                         ('positive', 90, 'Thanks'))
        _, _, reason = sentiment.parse(answer(reason='password: hunter22 ' + 'x' * 400))
        self.assertNotIn('hunter22', reason)
        self.assertLessEqual(len(reason), sentiment.REASON_CHARS)

    def test_invalid_model_output_is_stored_as_failed_never_guessed(self):
        self.answers = [json.dumps({'label': 'furious', 'score': 3, 'reason': 'x'})]
        self.customer_says()
        with self.assertLogs('psa_ai', level='WARNING'):
            self.run_tick()
        row = CustomerSentiment.objects.get()
        self.assertEqual((row.status, row.label, row.score), (CustomerSentiment.FAILED, '', None))
        self.assertIn('label', row.error)
        self.run_tick()
        self.assertEqual(len(self.calls), 1)  # not retried


class NotificationAndRetentionTests(SentimentBase):
    def test_assigned_technician_notified_when_switched_on(self):
        self.ticket.assigned_to = self.tech
        self.ticket.save()
        self.switch(True, notify=True)
        self.customer_says()
        with patch('accounts.digests.hold_for_digest', return_value=False):
            self.run_tick()
        row = CustomerSentiment.objects.get()
        self.assertIsNotNone(row.notified_at)
        sent = [m for m in mail.outbox if 'Customer sounds' in m.subject]
        self.assertEqual(len(sent), 1)
        self.assertIn(self.ticket.ticket_number, sent[0].subject)
        self.assertEqual(sent[0].to, [self.tech.email])
        self.assertNotIn('third time', sent[0].body)  # no message text in the mail

    def test_no_notification_by_default_or_for_neutral(self):
        self.ticket.assigned_to = self.tech
        self.ticket.save()
        self.customer_says()
        self.run_tick()
        self.switch(True, notify=True)
        self.answers = [answer('neutral', 50, 'Asks for an update.')]
        self.customer_says(body='Any update?')
        self.run_tick()
        self.assertEqual([m for m in mail.outbox if 'Customer sounds' in m.subject], [])
        self.assertFalse(CustomerSentiment.objects.exclude(notified_at=None).exists())

    def test_purged_with_the_ai_history_window(self):
        self.customer_says()
        self.run_tick()
        pol = self.policies[self.a.pk]
        pol.history_retention_days = 30
        pol.save()
        CustomerSentiment.objects.update(message_at=timezone.now() - timedelta(days=40))
        counts = history.purge_expired()
        self.assertEqual(counts['customer_sentiment'], 1)
        self.assertFalse(CustomerSentiment.objects.exists())


class VisibilityTests(SentimentBase):
    def setUp(self):
        super().setUp()
        self.customer_says()
        self.run_tick()

    def test_staff_see_the_indicator_on_the_ticket_and_the_list(self):
        c = _client(self.root, self.a)
        r = c.get(reverse('psa:ticket_detail', args=[self.ticket.ticket_number]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'data-customer-sentiment')
        self.assertContains(r, 'data-sentiment="frustrated"')
        r = c.get(reverse('psa:ticket_list'))
        self.assertContains(r, 'data-sentiment="frustrated"')

    def test_no_ui_while_switched_off(self):
        self.switch(False)
        c = _client(self.root, self.a)
        r = c.get(reverse('psa:ticket_detail', args=[self.ticket.ticket_number]))
        self.assertNotContains(r, 'data-customer-sentiment')
        self.assertNotContains(r, 'data-sentiment=')
        self.assertNotContains(c.get(reverse('psa:ticket_list')), 'data-sentiment=')
        self.assertEqual(c.get(REPORT).status_code, 404)
        self.assertNotContains(c.get(reverse('reports:psa_reports_list')), 'customer-sentiment')

    def test_customer_users_never_see_sentiment(self):
        c = _client(self.customer, self.a)
        r = c.get(reverse('psa:ticket_detail', args=[self.ticket.ticket_number]), follow=True)
        self.assertNotContains(r, 'data-customer-sentiment')
        self.assertNotContains(r, 'data-sentiment=')
        self.assertNotContains(r, 'third time the printer', status_code=r.status_code)
        r = c.get(reverse('psa:ticket_list'), follow=True)
        self.assertNotContains(r, 'data-sentiment=', status_code=r.status_code)
        self.assertEqual(c.get(REPORT).status_code, 403)
        self.assertEqual(c.get(REPORT + '?format=csv').status_code, 403)
        self.assertFalse(sentiment.visible_to(self.customer))


class ReportTests(SentimentBase):
    def setUp(self):
        super().setUp()
        self.customer_says()
        self.customer_says(ticket=self.ticket_b, author=None, source='email', author_email='kim@beta.test')
        self.answers = [answer('angry', 5, 'Threatens to cancel.'), answer('frustrated', 25, 'Waited a week.')]
        self.run_tick()
        # A queued but not analysed message is unknown, never positive.
        self.customer_says(body='Hello again')
        sentiment.queue_new()

    def test_superuser_sees_every_customer_unknown_counted(self):
        r = _client(self.root).get(REPORT)
        self.assertEqual(r.status_code, 200)
        rows = {row['organization_id']: row for row in r.context['customers']}
        self.assertEqual(set(rows), {self.a.pk, self.b.pk})
        self.assertEqual((rows[self.a.pk]['angry'], rows[self.a.pk]['unknown'], rows[self.a.pk]['positive']),
                         (1, 1, 0))
        self.assertEqual(len(r.context['flagged']), 2)
        self.assertContains(r, reverse('psa:ticket_detail', args=[self.ticket.ticket_number]))

    def test_scoped_technician_sees_only_own_customers(self):
        rt = role('Sentiment scoped', 'tickets_view', 'reports_export')
        tech = staff('sent-scoped', global_role=rt, client_scope='selected')
        tech.profile.scope_organizations.set([self.a])
        c = _client(tech, self.a)
        r = c.get(REPORT)
        self.assertEqual(r.status_code, 200)
        self.assertEqual({row['organization_id'] for row in r.context['customers']}, {self.a.pk})
        self.assertEqual({f.organization_id for f in r.context['flagged']}, {self.a.pk})
        self.assertNotContains(r, 'Beta Law')
        self.assertEqual(c.get(REPORT + f'?client={self.b.pk}').status_code, 403)
        csv = c.get(REPORT + '?format=csv&tab=messages')
        self.assertEqual(csv.status_code, 200)
        body = csv.content.decode()
        self.assertIn(self.ticket.ticket_number, body)
        self.assertNotIn(self.ticket_b.ticket_number, body)

    def test_technician_without_ticket_access_is_refused(self):
        tech = staff('sent-none', global_role=role('Sentiment none', 'org_view_members'))
        self.assertEqual(_client(tech).get(REPORT).status_code, 403)

    def test_csv_needs_reports_export(self):
        no_export = staff('sent-noexp', global_role=role('Sentiment view only', 'tickets_view'))
        c = _client(no_export)
        self.assertEqual(c.get(REPORT).status_code, 200)
        self.assertNotContains(c.get(REPORT), 'format=csv')
        self.assertEqual(c.get(REPORT + '?format=csv').status_code, 403)
        exporter = staff('sent-exp', global_role=role('Sentiment export', 'tickets_view', 'reports_export'))
        r = _client(exporter).get(REPORT + '?format=csv')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Type'], 'text/csv')
        lines = r.content.decode().splitlines()
        self.assertIn('Unknown (not analysed)', lines[0])
        self.assertTrue(any('Alpha Dental' in line for line in lines[1:]))
        self.assertTrue(AuditLog.objects.filter(action='export').exists())

    def test_catalog_card_while_switched_on(self):
        self.assertContains(_client(self.root).get(reverse('reports:psa_reports_list')), 'customer-sentiment')


class SettingsTests(SentimentBase):
    def test_switch_is_superuser_only_and_audit_logged(self):
        self.switch(False)
        post = {'action': 'installation', 'sentiment_enabled': 'on'}
        tech = staff('sent-admin-no', global_role=role('No admin', 'tickets_view'))
        r = _client(tech).post(reverse('psa_ai:profiles'), post)
        self.assertNotEqual(r.status_code, 200)
        self.assertFalse(AIInstallationSettings.load().sentiment_enabled)
        r = _client(self.root).post(reverse('psa_ai:profiles'), post)
        self.assertEqual(r.status_code, 302)
        row = AIInstallationSettings.load()
        self.assertTrue(row.sentiment_enabled)
        self.assertIsNotNone(row.sentiment_enabled_at)
        self.assertTrue(AuditLog.objects.filter(object_repr='Customer sentiment (OPTIONAL AI)',
                                                description='Customer sentiment turned on').exists())
        _client(self.root).post(reverse('psa_ai:profiles'), {'action': 'installation'})
        self.assertFalse(AIInstallationSettings.load().sentiment_enabled)
        self.assertTrue(AuditLog.objects.filter(description='Customer sentiment turned off').exists())

    def test_settings_page_shows_the_switch(self):
        r = _client(self.root).get(reverse('psa_ai:profiles'))
        self.assertContains(r, 'name="sentiment_enabled"')
        self.assertContains(r, 'name="sentiment_notify"')
