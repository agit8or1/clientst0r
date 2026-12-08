"""The later Service Intelligence parts that work without AI:
115.2 response review (built-in checks), 115.4 communication quality
reporting, 115.7 template recommendation, subtasks and mobile API, 115.11
built-in closure review, 115.12 template success rates and suggestions,
115.17 product page and contextual help."""
import json
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role
from core.a11y_lint import check_html, summarize
from core.models import Organization
from psa.models import Queue, Ticket, TicketChecklistItem, TicketComment, TicketPriority, TicketStatus, TicketType
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_global, _make_msp_tech, _setup_seed
from service_intelligence import closure_review, communication_reporting, help as si_help, knowledge
from service_intelligence import response_review as rr
from service_intelligence import workflows as wf
from service_intelligence.models import (ChecklistSubtask, ChecklistTemplate, ChecklistTemplateStep,
                                         CommunicationPreference, ReplyCheckRecord, ResponseReview,
                                         TicketClosureRecord)


class _Base(TestCase):

    def setUp(self):
        _setup_seed()
        _enable_psa_global()
        self.org = Organization.objects.create(name='Acme Insights', slug='acme-sii')
        self.other_org = Organization.objects.create(name='Other Insights', slug='other-sii')
        self.tech = self._tech('tech_sii')
        self.admin = User.objects.create_superuser('admin_sii', 'admin@msp.test', 'pw')
        self.ticket = self._ticket(self.org)

    def _tech(self, username):
        user = _make_msp_tech(User.objects.create_user(username, password='pw', email=f'{username}@msp.test'))
        Membership.objects.create(user=user, organization=self.org, role=Role.OWNER, is_active=True)
        return user

    def _ticket(self, org, subject='Network down', **kw):
        return Ticket.objects.create(
            organization=org, subject=subject, description=kw.pop('description', 'x'),
            queue=kw.pop('queue', Queue.objects.first()), priority=TicketPriority.objects.first(),
            ticket_type=kw.pop('ticket_type', TicketType.objects.first()),
            status=TicketStatus.objects.get(slug='new'), **kw)

    def client_for(self, user, org=None):
        c = Client()
        c.force_login(user)
        s = c.session
        s['current_organization_id'] = (org or self.org).id
        s['2fa_prompted'] = True
        s.save()
        return c

    def customer(self, username='cust_sii'):
        cust = User.objects.create_user(username, password='pw')
        Membership.objects.create(user=cust, organization=self.org, role=Role.EDITOR, is_active=True)
        self.ticket.client_can_view = True
        self.ticket.save()
        return cust

    def scoped_tech(self, username='scoped_sii', template='tech_l2'):
        from core.tests._r681_fixture import staff
        u = staff(username, template)
        u.profile.client_scope = 'selected'
        u.profile.save()
        u.profile.scope_organizations.add(self.other_org)
        return u

    def approved(self, name='Network', titles=('Step A',), **rec):
        t = ChecklistTemplate.objects.create(name=name, category='network', created_by=self.tech,
                                             recommend_keywords=rec.pop('keywords', ''))
        for n, title in enumerate(titles, 1):
            ChecklistTemplateStep.objects.create(template=t, order=n, title=title,
                                                 subtasks=rec.get('subtasks', {}).get(title, []))
        for name_ in ('recommend_ticket_types', 'recommend_queues', 'recommend_priorities'):
            if rec.get(name_):
                getattr(t, name_).set(rec[name_])
        wf.approve_template(t, user=self.admin)
        wf.set_template_active(t, True, user=self.admin)
        t.refresh_from_db()
        return t


# --- 115.2 -----------------------------------------------------------------------------------------

class ResponseReviewCheckTests(TestCase):

    def cats(self, text, **kw):
        return {c.category for c in rr.builtin_concerns(text, **kw)}

    def test_secret_promise_tone_and_spelling(self):
        found = rr.builtin_concerns('Your password: hunter2. I guarantee this will be fixed within 10 minutes. '
                                    'As I already said, please recieve the update.')
        cats = {c.category for c in found}
        self.assertTrue({'sensitive_data', 'promises', 'tone', 'spelling'} <= cats)
        secret = next(c for c in found if c.category == 'sensitive_data')
        self.assertNotIn('hunter2', secret.reason + secret.quote + secret.suggestion,
                         'a detected secret is never quoted back')
        spell = next(c for c in found if c.category == 'spelling')
        self.assertEqual((spell.quote, spell.replacement), ('recieve', 'receive'))

    def test_jargon_depends_on_preference(self):
        simple = {'technical_level': {'value': 'simple', 'label': 'Simple'}}
        technical = {'technical_level': {'value': 'technical', 'label': 'Technical'}}
        text = 'I updated the DNS record. I will check back tomorrow.'
        self.assertIn('jargon', self.cats(text, preferences=simple))
        self.assertNotIn('jargon', self.cats(text, preferences=technical))
        self.assertNotIn('jargon', self.cats('I updated the DNS (name lookup) record. I will check back.',
                                             preferences=simple))
        c = next(c for c in rr.builtin_concerns(text, preferences=simple) if c.category == 'jargon')
        self.assertTrue(c.replacement.startswith('DNS ('))

    def test_empathy_needs_frustrated_customer(self):
        text = 'The service was restarted. I will follow up tomorrow.'
        self.assertIn('empathy', self.cats(text, customer_message='This is the third time, unacceptable!'))
        self.assertNotIn('empathy', self.cats('Sorry for the trouble. ' + text,
                                              customer_message='This is the third time, unacceptable!'))
        self.assertNotIn('empathy', self.cats(text, customer_message='Thanks for the help.'))

    def test_clean_reply_scores_high(self):
        text = 'Thank you for the details. I restarted the print service. I will check with you at 3 pm.'
        concerns = rr.builtin_concerns(text)
        self.assertEqual(concerns, [])
        self.assertEqual(rr.score(concerns), 100)
        self.assertLess(rr.score(rr.builtin_concerns('password: abc123xyz')), 100)

    def test_invented_detects_new_times_links_and_commitments(self):
        self.assertEqual(rr.invented('I will call you back.', 'I will give you a call back.'), [])
        self.assertTrue(rr.invented('I will call you back.', 'I will call you back within 2 hours.'))
        self.assertTrue(rr.invented('I will call you back.', 'See https://example.com, I will call.'))
        self.assertTrue(rr.invented('I will call you back.', 'I guarantee I will call you back.'))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ResponseReviewViewTests(_Base):

    def url(self, ticket=None):
        return reverse('service_intelligence:response_review', args=[(ticket or self.ticket).ticket_number])

    def test_review_records_categories_not_text(self):
        CommunicationPreference.objects.create(organization=self.org, technical_level='simple')
        r = self.client_for(self.tech).post(self.url(), {'body': 'Fixed the VPN. password: hunter2'})
        self.assertEqual(r.status_code, 200)
        data = r.json()
        cats = {c['category'] for c in data['concerns']}
        self.assertIn('sensitive_data', cats)
        self.assertIn('jargon', cats)
        self.assertFalse(data['ai']['analysis'], 'AI is off by default')
        self.assertEqual(data['rewrite_actions'], [])
        rec = ResponseReview.objects.get(pk=data['review_id'])
        self.assertEqual(rec.source, ResponseReview.SOURCE_HEURISTIC)
        self.assertNotIn('hunter2', json.dumps(rec.concerns))
        self.assertEqual(rec.organization, self.org)

    def test_feedback_counts(self):
        c = self.client_for(self.tech)
        rid = c.post(self.url(), {'body': 'Please recieve the file.'}).json()['review_id']
        r = c.post(reverse('service_intelligence:response_review_feedback', args=[self.ticket.ticket_number]),
                   {'review_id': rid, 'accepted': 1, 'rejected': 2})
        self.assertEqual(r.status_code, 200)
        rec = ResponseReview.objects.get(pk=rid)
        self.assertEqual((rec.rewrites_accepted, rec.rewrites_rejected), (1, 2))
        other = self.client_for(self.admin)
        r = other.post(reverse('service_intelligence:response_review_feedback', args=[self.ticket.ticket_number]),
                       {'review_id': rid, 'accepted': 5})
        self.assertEqual(r.status_code, 404, 'only the author records feedback on a review')

    def test_customer_and_out_of_scope_refused(self):
        cust = self.customer()
        self.assertEqual(self.client_for(cust).post(self.url(), {'body': 'x'}).status_code, 404)
        scoped = self.scoped_tech()
        self.assertEqual(self.client_for(scoped, self.other_org).post(self.url(), {'body': 'x'}).status_code, 404)
        self.assertFalse(ResponseReview.objects.exists())

    def test_rewrite_refused_when_ai_off(self):
        r = self.client_for(self.tech).post(
            reverse('service_intelligence:response_rewrite', args=[self.ticket.ticket_number]),
            {'body': 'hello', 'action': 'simpler'})
        self.assertEqual(r.status_code, 404)

    def test_composer_has_analyze_button(self):
        r = self.client_for(self.tech).get(reverse('psa:ticket_detail', args=[self.ticket.ticket_number]))
        self.assertContains(r, 'data-si-review')
        self.assertContains(r, 'response_review.js')
        self.assertContains(r, 'data-si-help="response_review"')


# --- 115.4 -----------------------------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CommunicationReportTests(_Base):

    def setUp(self):
        super().setUp()
        other_ticket = self._ticket(self.other_org)
        for _ in range(5):
            ResponseReview.objects.create(ticket=self.ticket, organization=self.org, user=self.tech, score=70,
                                          concern_counts={'clarity': 1}, word_count=40)
        ResponseReview.objects.create(ticket=other_ticket, organization=self.other_org, user=self.tech, score=20,
                                      concern_counts={'tone': 2})
        ReplyCheckRecord.objects.create(ticket=self.ticket, user=self.tech, decision='acknowledged',
                                        findings=[{'rule_key': 'too_long', 'rule_name': 'Long replies'}])
        self.url = reverse('service_intelligence:communication_report')

    def test_report_figures_and_coaching(self):
        data = communication_reporting.report(self.admin, days=30)
        self.assertEqual(data['total_reviews'], 6)
        clarity = next(r for r in data['recurring'] if r['category'] == 'Clarity')
        self.assertEqual(clarity['replies'], 5)
        self.assertEqual(data['rules'], [('Long replies', 1)])
        self.assertTrue(any('Clarity concerns in 5 of 6' in c['text'] for c in data['coaching']))
        tech = data['technicians'][0]
        self.assertEqual((tech['reviews'], tech['acknowledged']), (6, 1))
        self.assertIn('not a basis for discipline', data['disclaimer'])

    def test_customer_filter_and_period(self):
        data = communication_reporting.report(self.admin, days=30, organization_id=self.other_org.pk)
        self.assertEqual(data['total_reviews'], 1)
        ResponseReview.objects.update(created_at=timezone.now() - timedelta(days=60))
        self.assertEqual(communication_reporting.report(self.admin, days=30)['total_reviews'], 0)

    def test_page_for_manager_scoped(self):
        r = self.client_for(self.admin).get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'not a basis for discipline')
        self.assertEqual(check_html(r.content.decode()), [], summarize(check_html(r.content.decode())))
        mgr = self.scoped_tech('mgr_sii', 'service_manager')
        self.assertTrue(communication_reporting.can_view(mgr))
        data = communication_reporting.report(mgr, days=30)
        self.assertEqual(data['total_reviews'], 1, 'only customers in the manager\'s scope')
        r = self.client_for(mgr, self.other_org).get(self.url + f'?customer={self.org.pk}')
        self.assertEqual(r.status_code, 404, 'a customer outside the scope')

    def test_technician_and_customer_refused(self):
        tech = self.scoped_tech('l2_sii', 'tech_l2')
        self.assertFalse(communication_reporting.can_view(tech))
        self.assertEqual(self.client_for(tech, self.other_org).get(self.url).status_code, 404)
        self.assertEqual(self.client_for(self.customer()).get(self.url).status_code, 404)

    def test_ai_summary_needs_one_customer_and_ai(self):
        r = self.client_for(self.admin).post(self.url, {})
        self.assertEqual(r.status_code, 302)
        from service_intelligence.models import IntelligenceOutput
        self.assertFalse(IntelligenceOutput.objects.exists())


# --- 115.7 -----------------------------------------------------------------------------------------

class RecommendationTests(_Base):

    def test_classification_keyword_and_history(self):
        tt = TicketType.objects.first()
        by_type = self.approved('By type', recommend_ticket_types=[tt])
        by_word = self.approved('By word', keywords='printer, scanner')
        self.approved('Unrelated', keywords='payroll')
        ticket = self._ticket(self.org, subject='Front desk printer jammed')
        names = [r['template'].name for r in wf.recommended_templates(ticket)]
        self.assertEqual(names[0], 'By type')
        self.assertIn('By word', names)
        self.assertNotIn('Unrelated', names)
        wf.apply_template(ticket, by_type, user=self.tech)
        self.assertNotIn('By type', [r['template'].name for r in wf.recommended_templates(ticket)],
                         'a template already on the ticket is not recommended again')
        # History: used on a resolved ticket of the same type and customer.
        hist = self.approved('From history')
        done = self._ticket(self.org, subject='Something else', resolved_at=timezone.now())
        wf.apply_template(done, hist, user=self.tech)
        rows = {r['template'].name: r for r in wf.recommended_templates(self._ticket(self.org, subject='zzz'), 10)}
        self.assertIn('From history', rows)
        self.assertIn('resolved ticket', rows['From history']['reasons'][-1])
        self.assertIsNotNone(by_word)

    def test_recommendation_survives_new_version(self):
        tt = TicketType.objects.first()
        t = self.approved('Versioned', recommend_ticket_types=[tt], keywords='vpn')
        draft = wf.editable_version(t, user=self.admin)
        self.assertEqual(list(draft.recommend_ticket_types.all()), [tt])
        self.assertEqual(draft.recommend_keywords, 'vpn')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SubtaskTests(_Base):

    def test_step_waits_for_required_subtasks(self):
        item = wf.add_step(self.ticket, user=self.tech, label='Replace switch')
        sub = wf.add_subtask(item, user=self.tech, title='Label cables')
        wf.add_subtask(item, user=self.tech, title='Photo', required=False)
        with self.assertRaisesMessage(wf.WorkflowRuleError, 'open subtask'):
            wf.set_step_status(item, 'done', user=self.tech)
        wf.set_subtask_done(sub, True, user=self.tech)
        wf.set_step_status(item, 'done', user=self.tech)
        item.refresh_from_db()
        self.assertEqual(item.status, 'done')
        with self.assertRaises(wf.WorkflowRuleError):
            wf.set_subtask_done(sub, False, user=self.tech)

    def test_subtasks_copied_from_template_and_saved_back(self):
        t = self.approved('With subtasks', titles=('Prepare',), subtasks={'Prepare': ['Charge laptop', 'Badge']})
        wf.apply_template(self.ticket, t, user=self.tech)
        item = self.ticket.checklist_items.get()
        self.assertEqual([s.title for s in item.si_subtasks.all()], ['Charge laptop', 'Badge'])
        tpl = wf.template_from_ticket(self.ticket, user=self.tech, name='Saved')
        self.assertEqual(tpl.steps.get().subtasks, ['Charge laptop', 'Badge'])
        draft = wf.editable_version(t, user=self.admin)
        self.assertEqual(draft.steps.get().subtasks, ['Charge laptop', 'Badge'])

    def test_views_and_boundaries(self):
        item = wf.add_step(self.ticket, user=self.tech, label='Replace switch')
        url = reverse('service_intelligence:ticket_checklist_subtask', args=[self.ticket.ticket_number, item.pk])
        c = self.client_for(self.tech)
        c.post(url, {'action': 'add', 'title': 'Label cables'})
        sub = ChecklistSubtask.objects.get()
        c.post(url, {'action': 'done', 'subtask': sub.pk})
        sub.refresh_from_db()
        self.assertTrue(sub.is_done)
        r = c.get(reverse('service_intelligence:ticket_checklist', args=[self.ticket.ticket_number]))
        self.assertContains(r, 'Label cables')
        self.assertEqual(check_html(r.content.decode()), [], summarize(check_html(r.content.decode())))
        self.assertEqual(self.client_for(self.customer()).post(url, {'action': 'add', 'title': 'x'}).status_code,
                         404)
        scoped = self.scoped_tech()
        self.assertEqual(self.client_for(scoped, self.other_org).post(
            url, {'action': 'add', 'title': 'x'}).status_code, 404)
        other_item = wf.add_step(self._ticket(self.org), user=self.tech, label='Other')
        other_sub = wf.add_subtask(other_item, user=self.tech, title='Not this one')
        c.post(url, {'action': 'delete', 'subtask': other_sub.pk})
        self.assertTrue(ChecklistSubtask.objects.filter(pk=other_sub.pk).exists(),
                        'a subtask of another step is never reached through this step')

    def test_checklist_page_shows_recommendations(self):
        self.approved('Recommended net', keywords='network')
        r = self.client_for(self.tech).get(reverse('service_intelligence:ticket_checklist',
                                                   args=[self.ticket.ticket_number]))
        self.assertContains(r, 'Recommended templates')
        self.assertContains(r, 'subject mentions')
        self.assertNotContains(r, 'Propose a workflow', msg_prefix='AI is off')


@override_settings(REQUIRE_2FA=False, MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class MobileChecklistAPITests(_Base):

    def setUp(self):
        super().setUp()
        self.api = Client()
        self.token = self.login('tech_sii', 'pw')
        self.item = wf.add_step(self.ticket, user=self.tech, label='Check cable')
        self.sub = wf.add_subtask(self.item, user=self.tech, title='Photo of the port')

    def login(self, username, password):
        r = self.api.post('/api/mobile/v1/auth/login/', data=json.dumps({'username': username, 'password': password}),
                          content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()['token']

    def call(self, method, path, data=None, token=None):
        fn = getattr(self.api, method)
        kw = {'HTTP_AUTHORIZATION': f'Token {token or self.token}'}
        if data is not None:
            kw.update(data=json.dumps(data), content_type='application/json')
        return fn(f'/api/mobile/v1/tickets/{path}', **kw)

    def test_read_and_complete_with_rules(self):
        r = self.call('get', f'{self.ticket.pk}/checklist/')
        self.assertEqual(r.status_code, 200)
        step = r.json()['steps'][0]
        self.assertEqual(step['subtasks'][0]['title'], 'Photo of the port')
        r = self.call('post', f'{self.ticket.pk}/checklist/steps/{self.item.pk}/', {'action': 'done'})
        self.assertEqual(r.status_code, 400, 'open subtask')
        r = self.call('post', f'{self.ticket.pk}/checklist/subtasks/{self.sub.pk}/', {'done': True})
        self.assertEqual(r.status_code, 200)
        r = self.call('post', f'{self.ticket.pk}/checklist/steps/{self.item.pk}/', {'action': 'done', 'outcome': 'pass'})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()['steps'][0]['status'], 'done')
        r = self.call('post', f'{self.ticket.pk}/checklist/steps/{self.item.pk}/', {'action': 'skip'})
        self.assertEqual(r.status_code, 400)

    def test_apply_template(self):
        t = self.approved('Mobile tpl', titles=('One', 'Two'))
        r = self.call('post', f'{self.ticket.pk}/checklist/apply/', {'template_id': t.pk})
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(self.ticket.checklist_items.count(), 3)
        draft = ChecklistTemplate.objects.create(name='Draft only')
        self.assertEqual(self.call('post', f'{self.ticket.pk}/checklist/apply/',
                                   {'template_id': draft.pk}).status_code, 404)

    def test_boundaries(self):
        other = self._ticket(self.other_org)
        scoped = self.scoped_tech('scoped_api_sii')
        scoped.set_password('pw2')
        scoped.save()
        # The mobile API scopes by membership, like the mobile ticket detail.
        Membership.objects.get_or_create(user=scoped, organization=self.other_org,
                                         defaults={'role': Role.EDITOR, 'is_active': True})
        Membership.objects.filter(user=scoped).exclude(organization=self.other_org).delete()
        token = self.login('scoped_api_sii', 'pw2')
        self.assertEqual(self.call('get', f'{self.ticket.pk}/checklist/', token=token).status_code, 404)
        self.assertEqual(self.call('post', f'{self.ticket.pk}/checklist/steps/{self.item.pk}/', {'action': 'done'},
                                   token=token).status_code, 404)
        self.assertEqual(self.call('get', f'{other.pk}/checklist/', token=token).status_code, 200)
        cust = self.customer('cust_api_sii')
        self.assertEqual(self.call('get', f'{self.ticket.pk}/checklist/', token=self.login('cust_api_sii', 'pw'))
                         .status_code, 404)
        foreign = wf.add_step(other, user=self.admin, label='Foreign')
        self.assertEqual(self.call('post', f'{self.ticket.pk}/checklist/steps/{foreign.pk}/', {'action': 'done'})
                         .status_code, 404)
        self.assertIsNotNone(cust)


# --- 115.11 ----------------------------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ClosureReviewTests(_Base):

    def test_builtin_review(self):
        cust = self.customer()
        TicketComment.objects.create(ticket=self.ticket, author=self.tech, body='Looking into it.')
        TicketComment.objects.create(ticket=self.ticket, author=cust, body='Will the printer need a new driver?')
        review = closure_review.builtin_review(self.ticket)
        self.assertIn('Will the printer need a new driver?', review['unanswered_questions'])
        self.assertTrue(any('resolution summary' in m for m in review['missing_documentation']))
        TicketComment.objects.create(ticket=self.ticket, author=self.tech, body='No, the driver is current.')
        self.assertEqual(closure_review.builtin_review(self.ticket)['unanswered_questions'], [])

    def test_kb_opportunity_for_recurring_issue(self):
        for _ in range(2):
            self._ticket(self.org, subject='Network down again', resolved_at=timezone.now())
        review = closure_review.builtin_review(self.ticket)
        self.assertTrue(review['kb_opportunities'])

    def test_readiness_page_shows_review_and_no_ai_controls(self):
        r = self.client_for(self.tech).get(reverse('service_intelligence:quality_ticket',
                                                   args=[self.ticket.ticket_number]))
        self.assertContains(r, 'id="closure-review"')
        self.assertContains(r, 'No resolution summary')
        self.assertNotContains(r, 'Review with AI')
        r = self.client_for(self.tech).post(reverse('service_intelligence:closure_ai_review',
                                                    args=[self.ticket.ticket_number]))
        self.assertEqual(r.status_code, 404, 'AI is off')


# --- 115.12 ----------------------------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class KnowledgeTests(_Base):

    def test_success_rates_and_suggestions(self):
        t = self.approved('Reset', titles=('Verify identity', 'Reset password', 'Call back'))
        for n in range(4):
            tk = self._ticket(self.org, subject=f'Reset {n}', resolved_at=timezone.now())
            wf.apply_template(tk, t, user=self.tech)
            call_back = tk.checklist_items.get(label='Call back')
            wf.set_step_status(call_back, 'skipped', user=self.tech, reason='Customer said no need')
            wf.add_step(tk, user=self.tech, label='Unlock account')
        TicketClosureRecord.objects.create(ticket=tk, cycle_started_at=timezone.now())
        stats = knowledge.template_stats()
        row = next(s for s in stats if s['template'].pk == t.pk)
        self.assertEqual((row['uses'], row['resolved'], row['reopened'], row['success_rate']), (4, 4, 1, 75))
        kinds = {s['kind'] for s in knowledge.improvement_suggestions(stats)}
        self.assertIn('skipped', kinds)
        self.assertIn('missing', kinds)

    def test_duplicates_and_recurring(self):
        self.approved('Dup A', titles=('One', 'Two', 'Three'))
        self.approved('Dup B', titles=('One', 'Two', 'Three'))
        self.assertEqual(len(knowledge.duplicate_templates()), 1)
        for n in range(3):
            self._ticket(self.org, subject=f'Outlook crashes when opening {n}')
            self._ticket(self.other_org, subject=f'Outlook crashes when opening {n}')
        groups = knowledge.recurring_issues(self.admin)
        self.assertEqual({g['organization'].pk for g in groups}, {self.org.pk, self.other_org.pk})
        mgr = self.scoped_tech('mgr_kn_sii', 'service_manager')
        self.assertEqual({g['organization'].pk for g in knowledge.recurring_issues(mgr)}, {self.other_org.pk})

    def test_page(self):
        self.approved('Page tpl')
        r = self.client_for(self.tech).get(reverse('service_intelligence:knowledge'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Template success rates')
        self.assertEqual(check_html(r.content.decode()), [], summarize(check_html(r.content.decode())))
        self.assertEqual(self.client_for(self.customer()).get(reverse('service_intelligence:knowledge'))
                         .status_code, 404)
        self.assertEqual(self.client_for(self.tech).post(reverse('service_intelligence:knowledge'),
                                                         {'group': '99'}).status_code, 404)


# --- 115.17 ----------------------------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ProductPageAndHelpTests(_Base):

    def test_overview(self):
        r = self.client_for(self.tech).get(reverse('service_intelligence:overview'))
        self.assertEqual(r.status_code, 200)
        for _k, title, _t in __import__('service_intelligence.branding', fromlist=['x']).CAPABILITIES:
            self.assertContains(r, title)
        self.assertContains(r, 'OPTIONAL AI')
        self.assertEqual(check_html(r.content.decode()), [], summarize(check_html(r.content.decode())))
        self.assertEqual(self.client_for(self.customer()).get(reverse('service_intelligence:overview'))
                         .status_code, 404)

    def test_every_help_entry_points_at_a_guide_heading(self):
        from pathlib import Path
        from django.conf import settings
        text = (Path(settings.BASE_DIR) / 'docs' / 'SERVICE_INTELLIGENCE.md').read_text()
        headings = {si_help.anchor(line.lstrip('#').strip()) for line in text.splitlines() if line.startswith('#')}
        for key in si_help.HELP:
            e = si_help.entry(key)
            self.assertTrue(e['url'].endswith('#' + si_help.anchor(si_help.HELP[key][3])))
            self.assertIn(si_help.anchor(si_help.HELP[key][3]), headings, key)

    def test_help_on_capability_screens(self):
        c = self.client_for(self.tech)
        for url, key in ((reverse('service_intelligence:ticket_checklist', args=[self.ticket.ticket_number]),
                          'checklist'),
                         (reverse('service_intelligence:quality_ticket', args=[self.ticket.ticket_number]),
                          'closure_review'),
                         (reverse('psa:kb_browse'), 'kb'),
                         (reverse('psa:dispatch_board'), 'dispatch')):
            r = c.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertContains(r, f'data-si-help="{key}"', msg_prefix=url)
