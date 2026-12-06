"""116.10 customer support policies, 116.11 critical instructions on tickets,
116.12 policy checklists on tickets."""
from django.contrib.auth.models import User
from django.db import connection
from django.test import Client, RequestFactory, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role
from assets.models import Contact
from audit.models import AuditLog
from core.a11y_lint import check_html, summarize
from core.models import Organization
from customer360 import policies
from customer360.models import ContactRole, PolicyChecklistRule, PolicyInstructionAck, SupportPolicy
from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_for, _enable_psa_global, _make_msp_tech, _setup_seed
from service_intelligence import workflows as wf
from service_intelligence.models import ChecklistTemplate, ChecklistTemplateStep

CRITICAL = 'Never reboot the SQL01 server during business hours'


def _scoped_tech(username, org, role=Role.OWNER):
    user = _make_msp_tech(User.objects.create_user(username, f'{username}@msp.test', 'pw'))
    profile = user.profile
    profile.client_scope = 'selected'
    profile.save()
    profile.scope_organizations.add(org)
    Membership.objects.create(user=user, organization=org, role=role, is_active=True)
    return user


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PolicyTestBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.org = Organization.objects.create(name='Acme Policy', slug='acme-c360pol')
        cls.other = Organization.objects.create(name='Globex Policy', slug='globex-c360pol')
        _enable_psa_for(cls.org)
        _enable_psa_for(cls.other)
        cls.tech = _scoped_tech('c360pol-tech', cls.org)
        cls.admin = User.objects.create_superuser('c360pol-admin', 'a@msp.test', 'pw')
        cls.ann = Contact.objects.create(organization=cls.org, first_name='Ann', last_name='Authorized',
                                         email='ann@acme.test')
        cls.bob = Contact.objects.create(organization=cls.org, first_name='Bob', last_name='Bystander',
                                         email='bob@acme.test')
        ContactRole.objects.create(contact=cls.ann, role=ContactRole.AUTHORIZED_REQUESTOR)
        cls.ttype = TicketType.objects.order_by('pk').first()
        cls.other_type = TicketType.objects.exclude(pk=cls.ttype.pk).order_by('pk').first()
        cls.queue = Queue.objects.order_by('pk').first()

    def login(self, user, client=None):
        c = client or self.client
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.pk
        s.save()
        return c

    def url(self, name, *args, org=None):
        return reverse(f'customer360:{name}', args=[(org or self.org).pk, *args])

    def ticket(self, org=None, **kw):
        kw.setdefault('ticket_type', self.ttype)
        kw.setdefault('queue', self.queue)
        return Ticket.objects.create(
            organization=org or self.org, subject='Printer down', description='x',
            priority=TicketPriority.objects.order_by('pk').first(),
            status=TicketStatus.objects.get(slug='new'), **kw)

    def policy(self, org=None, **data):
        data.setdefault('technician_instructions', CRITICAL)
        data.setdefault('instructions_critical', True)
        return policies.save_version(org or self.org, data, self.admin)[0]

    def payload(self, **kw):
        data = {'technician_instructions': CRITICAL, 'instructions_critical': 'on',
                'requestor_rule': SupportPolicy.REQUESTORS_AUTHORIZED, 'support_hours': 'Mon–Fri 8–17',
                'change_approval': 'IT decision maker by e-mail', 'change_note': 'First version'}
        data.update(kw)
        return data

    def approved_template(self, name='Onboarding', steps=('Create account', 'Issue laptop')):
        t = ChecklistTemplate.objects.create(name=name, category='onboarding', created_by=self.admin)
        for n, title in enumerate(steps, 1):
            ChecklistTemplateStep.objects.create(template=t, order=n, title=title, required=True)
        wf.approve_template(t, user=self.admin)
        wf.set_template_active(t, True, user=self.admin)
        t.refresh_from_db()
        return t


class PolicyCrudAndVersioningTests(PolicyTestBase):

    def test_create_then_edit_creates_versions_and_keeps_history(self):
        self.login(self.tech)
        r = self.client.post(self.url('policy_edit'), self.payload())
        self.assertRedirects(r, self.url('policy_detail'), fetch_redirect_response=False)
        v1 = SupportPolicy.objects.get(organization=self.org)
        self.assertEqual((v1.version, v1.is_current, v1.created_by), (1, True, self.tech))
        self.assertTrue(AuditLog.objects.filter(object_type='support_policy', action='create',
                                                organization=self.org, object_id=v1.pk).exists())

        r = self.client.post(self.url('policy_edit'), self.payload(escalation='Call the owner',
                                                                   change_note='Escalation added'))
        self.assertEqual(r.status_code, 302)
        rows = list(SupportPolicy.objects.filter(organization=self.org).order_by('version'))
        self.assertEqual([(p.version, p.is_current) for p in rows], [(1, False), (2, True)])
        self.assertEqual(rows[0].escalation, '')
        self.assertEqual(rows[1].escalation, 'Call the owner')
        log = AuditLog.objects.filter(object_type='support_policy', action='update').latest('pk')
        self.assertEqual(log.user, self.tech)
        self.assertEqual(log.extra_data['fields'], ['escalation'])
        self.assertEqual(log.extra_data['previous_version'], 1)

        # Unchanged form: no new version.
        self.client.post(self.url('policy_edit'), self.payload(escalation='Call the owner'))
        self.assertEqual(SupportPolicy.objects.filter(organization=self.org).count(), 2)

        # History and an old version are readable.
        r = self.client.get(self.url('policy_detail') + '?version=1')
        self.assertContains(r, 'Version 1 (no longer current)')
        self.assertContains(r, 'Escalation added')
        self.assertEqual(self.client.get(self.url('policy_detail') + '?version=9').status_code, 404)

    def test_procedure_links_limited_to_the_customer(self):
        from docs.models import Document
        from processes.models import Process
        mine = Process.objects.create(organization=self.org, title='Acme onboarding', slug='acme-onb')
        theirs = Process.objects.create(organization=self.other, title='Globex onboarding', slug='globex-onb')
        foreign_doc = Document.objects.create(organization=self.other, title='Globex disposal', slug='globex-disp')
        self.login(self.tech)
        r = self.client.get(self.url('policy_edit'))
        self.assertContains(r, 'Acme onboarding')
        self.assertNotContains(r, 'Globex onboarding')
        r = self.client.post(self.url('policy_edit'), self.payload(onboarding_process=theirs.pk,
                                                                   disposal_document=foreign_doc.pk))
        self.assertEqual(r.status_code, 200)
        self.assertIn('onboarding_process', r.context['form'].errors)
        self.assertIn('disposal_document', r.context['form'].errors)
        self.assertFalse(SupportPolicy.objects.exists())
        self.client.post(self.url('policy_edit'), self.payload(onboarding_process=mine.pk))
        self.assertEqual(SupportPolicy.objects.get().onboarding_process, mine)

    def test_section_on_customer_page_and_verifiable(self):
        from customer360.verification import registration_for
        self.assertIsNotNone(registration_for(SupportPolicy))
        self.policy(sla_notes='Four-hour onsite for P1')
        self.login(self.admin)
        r = self.client.get(reverse('accounts:organization_detail', args=[self.org.pk]) + '?tab=policy')
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('c360-policy-heading', html)
        self.assertIn('Four-hour onsite for P1', html)
        self.assertIn('Ann Authorized', html)   # authorized requestors from 116.4 contact roles

    def test_sla_read_from_contract_and_overrides(self):
        code = TicketPriority.objects.order_by('pk').first().code
        self.org.sla_overrides = {code: {'response_minutes': 15, 'resolution_minutes': 120}}
        self.org.save()
        rows = {r['priority'].code: r for r in policies.sla_summary(self.org)['rows']}
        self.assertEqual(rows[code]['override'], (15, 120))
        self.assertIsNone(rows[code]['contract'])


class PolicyAccessTests(PolicyTestBase):

    def test_other_customer_is_404(self):
        self.policy(org=self.other)
        self.login(self.tech)
        for url in (self.url('policy_detail', org=self.other), self.url('policy_edit', org=self.other)):
            self.assertEqual(self.client.get(url).status_code, 404, url)
        self.assertEqual(self.client.post(self.url('policy_edit', org=self.other), self.payload()).status_code, 404)
        self.assertEqual(self.client.post(self.url('policy_rule_add', org=self.other), {}).status_code, 404)
        self.assertEqual(SupportPolicy.objects.filter(organization=self.other).count(), 1)

    def test_customer_user_gets_404(self):
        self.policy()
        customer = User.objects.create_user('c360pol-customer', password='pw')
        Membership.objects.create(user=customer, organization=self.org, role=Role.OWNER)
        self.login(customer)
        for url in (self.url('policy_detail'), self.url('policy_edit')):
            self.assertEqual(self.client.get(url).status_code, 404, url)
        self.assertEqual(self.client.get(reverse('customer360:policy_new_ticket_notice') + f'?client={self.org.pk}')
                         .status_code, 404)
        t = self.ticket()
        self.assertEqual(self.client.post(reverse('customer360:policy_ack', args=[t.ticket_number])).status_code, 404)

    def test_read_only_role_cannot_edit(self):
        self.policy()
        reader = _scoped_tech('c360pol-reader', self.org, role=Role.READONLY)
        self.login(reader)
        self.assertEqual(self.client.get(self.url('policy_detail')).status_code, 200)
        self.assertEqual(self.client.get(self.url('policy_edit')).status_code, 403)
        self.assertEqual(self.client.post(self.url('policy_edit'), self.payload()).status_code, 403)
        self.assertEqual(self.client.post(self.url('policy_rule_add'), {}).status_code, 403)
        self.assertEqual(SupportPolicy.objects.count(), 1)


class CriticalInstructionTests(PolicyTestBase):

    def test_ticket_page_alert_and_acknowledgment(self):
        self.policy()
        t = self.ticket(contact=self.ann)
        self.login(self.tech)
        page = reverse('psa:ticket_detail', args=[t.ticket_number])
        r = self.client.get(page)
        self.assertContains(r, 'Critical customer instructions')
        self.assertContains(r, CRITICAL)
        self.assertContains(r, 'Acknowledge</button>')
        self.assertNotContains(r, 'not an authorized requestor')
        r = self.client.post(reverse('customer360:policy_ack', args=[t.ticket_number]), {'next': page})
        self.assertRedirects(r, page, fetch_redirect_response=False)
        ack = PolicyInstructionAck.objects.get()
        self.assertEqual((ack.ticket, ack.user, ack.policy.version), (t, self.tech, 1))
        self.assertTrue(AuditLog.objects.filter(object_type='support_policy_ack', user=self.tech).exists())
        # Idempotent.
        self.client.post(reverse('customer360:policy_ack', args=[t.ticket_number]))
        self.assertEqual(PolicyInstructionAck.objects.count(), 1)
        r = self.client.get(page)
        self.assertContains(r, 'Acknowledged')
        self.assertNotContains(r, 'Acknowledge</button>')
        # A new version needs a new acknowledgment.
        self.policy(technician_instructions=CRITICAL + ' or weekends')
        self.assertContains(self.client.get(page), 'Acknowledge</button>')

    def test_ack_on_another_customers_ticket_is_404(self):
        self.policy(org=self.other)
        t = self.ticket(org=self.other)
        self.login(self.tech)
        self.assertEqual(self.client.post(reverse('customer360:policy_ack', args=[t.ticket_number])).status_code, 404)
        self.assertFalse(PolicyInstructionAck.objects.exists())

    def test_requester_not_authorized_notice(self):
        self.policy(technician_instructions='', instructions_critical=False,
                    requestor_rule=SupportPolicy.REQUESTORS_AUTHORIZED)
        self.login(self.tech)
        bob_ticket = self.ticket(contact=self.bob)
        r = self.client.get(reverse('psa:ticket_detail', args=[bob_ticket.ticket_number]))
        self.assertContains(r, 'is not an authorized requestor')
        self.assertContains(r, 'Bob Bystander')
        ann_ticket = self.ticket(contact=self.ann)
        self.assertNotContains(self.client.get(reverse('psa:ticket_detail', args=[ann_ticket.ticket_number])),
                               'is not an authorized requestor')
        # By e-mail when the ticket has no contact.
        by_mail = self.ticket(requester_email='ANN@acme.test')
        self.assertIsNone(policies.ticket_notice(by_mail, self.tech))
        stranger = self.ticket(requester_email='someone@else.test', requester_name='Some One')
        self.assertTrue(policies.ticket_notice(stranger, self.tech)['requester_not_authorized'])
        # "Anyone may request": no notice.
        self.policy(technician_instructions='', instructions_critical=False,
                    requestor_rule=SupportPolicy.REQUESTORS_ANYONE)
        self.assertIsNone(policies.ticket_notice(bob_ticket, self.tech))

    def test_notice_is_one_query(self):
        self.policy(requestor_rule=SupportPolicy.REQUESTORS_AUTHORIZED)
        t = self.ticket(contact=self.ann)
        with CaptureQueriesContext(connection) as ctx:
            notice = policies.ticket_notice(t, self.tech)
        self.assertEqual(len(ctx.captured_queries), 1)
        self.assertEqual(notice['critical'], CRITICAL)
        none = self.ticket(org=self.other)
        with CaptureQueriesContext(connection) as ctx:
            self.assertIsNone(policies.ticket_notice(none, self.tech))
        self.assertEqual(len(ctx.captured_queries), 1)
        # Read the way the ticket page reads it: no query without a policy.
        flagged = Ticket.objects.annotate(**policies.notice_flag_annotation())
        none = flagged.get(pk=none.pk)
        self.assertFalse(none.c360_policy_flag)
        with CaptureQueriesContext(connection) as ctx:
            self.assertIsNone(policies.ticket_notice(none, self.tech))
        self.assertEqual(len(ctx.captured_queries), 0)
        self.assertTrue(flagged.get(pk=t.pk).c360_policy_flag)
        # A policy with nothing to show is not flagged.
        self.policy(technician_instructions='Be nice', instructions_critical=False,
                    requestor_rule=SupportPolicy.REQUESTORS_ANYONE)
        self.assertFalse(flagged.get(pk=t.pk).c360_policy_flag)

    def test_new_ticket_form_shows_notice(self):
        self.policy(requestor_rule=SupportPolicy.REQUESTORS_AUTHORIZED)
        self.login(self.tech)
        r = self.client.get(reverse('psa:ticket_create') + f'?client={self.org.pk}')
        self.assertContains(r, 'id="c360-policy-notice"')
        self.assertContains(r, CRITICAL)
        self.assertContains(r, 'Only authorized requestors may request work')
        self.assertContains(r, 'Ann Authorized')
        frag = self.client.get(reverse('customer360:policy_new_ticket_notice') + f'?client={self.org.pk}')
        self.assertContains(frag, CRITICAL)
        self.assertEqual(check_html(frag.content.decode()), [])
        # A customer the technician may not file for: 404.
        self.assertEqual(self.client.get(reverse('customer360:policy_new_ticket_notice')
                                         + f'?client={self.other.pk}').status_code, 404)

    def test_mobile_api_detail_create_and_ack(self):
        from api_mobile.models import MobileAuthToken
        self.policy(requestor_rule=SupportPolicy.REQUESTORS_AUTHORIZED)
        t = self.ticket(contact=self.bob)
        token = MobileAuthToken.issue(self.tech)[0]
        c = Client()
        auth = {'HTTP_AUTHORIZATION': f'Token {token}'}
        body = c.get(f'/api/mobile/v1/tickets/{t.pk}/', **auth).json()
        sp = body['support_policy']
        self.assertEqual(sp['critical_instructions'], CRITICAL)
        self.assertTrue(sp['requester_not_authorized'])
        self.assertFalse(sp['acknowledged'])
        r = c.post(f'/api/mobile/v1/tickets/{t.pk}/policy-ack/', **auth)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['support_policy']['acknowledged'])
        self.assertTrue(PolicyInstructionAck.objects.filter(ticket=t, user=self.tech).exists())
        # Created through the API: the notice comes back with the new ticket.
        import json
        r = c.post('/api/mobile/v1/tickets/', data=json.dumps({'organization_id': self.org.pk, 'subject': 'New'}),
                   content_type='application/json', **auth)
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()['support_policy']['critical_instructions'], CRITICAL)

    def test_customer_users_never_see_it(self):
        self.policy(requestor_rule=SupportPolicy.REQUESTORS_AUTHORIZED)
        t = self.ticket(contact=self.bob, client_can_view=True)
        customer = User.objects.create_user('c360pol-portal', 'p@acme.test', 'pw')
        Membership.objects.create(user=customer, organization=self.org, role=Role.OWNER, is_active=True)
        c = self.login(customer, Client())
        for url in (reverse('portal:ticket_detail', args=[t.ticket_number]), reverse('portal:ticket_create'),
                    reverse('psa:ticket_detail', args=[t.ticket_number]),
                    reverse('psa:ticket_create') + f'?client={self.org.pk}'):
            r = c.get(url, follow=True)
            html = r.content.decode()
            self.assertNotIn(CRITICAL, html, url)
            self.assertNotIn('not an authorized requestor', html, url)
            self.assertNotIn('c360-policy-notice', html, url)
        from api_mobile.models import MobileAuthToken
        token = MobileAuthToken.issue(customer)[0]
        body = Client().get(f'/api/mobile/v1/tickets/{t.pk}/', HTTP_AUTHORIZATION=f'Token {token}').json()
        self.assertNotIn('support_policy', body)
        self.assertNotIn(CRITICAL, str(body))
        r = Client().post(f'/api/mobile/v1/tickets/{t.pk}/policy-ack/', HTTP_AUTHORIZATION=f'Token {token}')
        self.assertEqual(r.status_code, 404)

    def test_service_intelligence_panel_section(self):
        from django.template.loader import render_to_string
        from service_intelligence.panel import build_context, sections_for
        self.policy(change_approval='Owner approves by phone')
        t = self.ticket(contact=self.ann)
        req = RequestFactory().get('/')
        req.user = self.tech
        sections_for(req, t)   # the other sections' staff check loads the user's profile once
        with CaptureQueriesContext(connection) as ctx:
            keys = [s.key for s in sections_for(req, t)]
        self.assertIn('policy', keys)
        self.assertEqual(len(ctx.captured_queries), 0)   # visible() is query-free
        ctx = build_context(req, t, {'checklist_items': []})
        html = render_to_string('customer360/_policy_panel.html', ctx, request=req)
        self.assertIn(CRITICAL, html)
        self.assertIn('Owner approves by phone', html)
        self.assertIn('Acknowledge critical instructions', html)
        self.assertEqual(check_html(html), [], summarize(check_html(html)))
        customer = User.objects.create_user('c360pol-panel-cust', password='pw')
        req.user = customer
        self.assertNotIn('policy', [s.key for s in sections_for(req, t)])


class PolicyChecklistTests(PolicyTestBase):

    def rule(self, template, **kw):
        return PolicyChecklistRule.objects.create(organization=kw.pop('org', self.org), template=template,
                                                  template_family=template.family, template_name=template.name, **kw)

    def test_rule_added_from_the_policy_page(self):
        t = self.approved_template()
        draft = ChecklistTemplate.objects.create(name='Draft list', created_by=self.admin)
        self.login(self.tech)
        r = self.client.get(self.url('policy_detail'))
        self.assertContains(r, 'Onboarding (v1)')
        self.assertNotContains(r, 'Draft list')
        self.client.post(self.url('policy_rule_add'), {'template': draft.pk, 'ticket_type': self.ttype.pk})
        self.assertFalse(PolicyChecklistRule.objects.exists())
        self.client.post(self.url('policy_rule_add'), {'template': t.pk, 'ticket_type': self.ttype.pk})
        rule = PolicyChecklistRule.objects.get()
        self.assertEqual((rule.template_family, rule.ticket_type, rule.queue), (t.family, self.ttype, None))
        self.assertTrue(AuditLog.objects.filter(object_type='support_policy_rule', action='create').exists())
        # Duplicate refused.
        self.client.post(self.url('policy_rule_add'), {'template': t.pk, 'ticket_type': self.ttype.pk})
        self.assertEqual(PolicyChecklistRule.objects.count(), 1)
        self.client.post(self.url('policy_rule_delete', rule.pk))
        self.assertFalse(PolicyChecklistRule.objects.exists())
        self.assertTrue(AuditLog.objects.filter(object_type='support_policy_rule', action='delete').exists())

    def test_matching_new_ticket_gets_the_checklist_once(self):
        t = self.approved_template()
        self.rule(t, ticket_type=self.ttype)
        ticket = self.ticket()
        labels = list(ticket.checklist_items.order_by('sort_order').values_list('label', flat=True))
        self.assertEqual(labels, ['Create account', 'Issue laptop'])
        self.assertEqual(policies.apply_policy_checklists(ticket), [])   # idempotent
        self.assertEqual(ticket.checklist_items.count(), 2)
        self.assertTrue(AuditLog.objects.filter(object_type='support_policy_checklist',
                                                object_id=ticket.pk).exists())

    def test_rules_match_type_and_queue_only(self):
        t = self.approved_template()
        other_queue = Queue.objects.exclude(pk=self.queue.pk).first() or Queue.objects.create(name='Q2', slug='q2')
        self.rule(t, ticket_type=self.ttype, queue=self.queue)
        self.assertEqual(self.ticket(ticket_type=self.other_type).checklist_items.count(), 0)
        self.assertEqual(self.ticket(queue=other_queue).checklist_items.count(), 0)
        self.assertEqual(self.ticket(org=self.other).checklist_items.count(), 0)
        self.assertEqual(self.ticket().checklist_items.count(), 2)

    def test_type_or_queue_change_attaches_the_checklist(self):
        t = self.approved_template()
        self.rule(t, ticket_type=self.ttype)
        ticket = self.ticket(ticket_type=self.other_type)
        self.assertEqual(ticket.checklist_items.count(), 0)
        ticket.subject = 'Printer still down'
        ticket.save()                                          # nothing routed differently
        self.assertEqual(ticket.checklist_items.count(), 0)
        # Reloaded (as a view would) and retyped.
        ticket = Ticket.objects.get(pk=ticket.pk)
        ticket.ticket_type = self.ttype
        ticket.save()
        self.assertEqual(ticket.checklist_items.count(), 2)
        self.assertTrue(AuditLog.objects.filter(object_type='support_policy_checklist',
                                                object_id=ticket.pk).exists())
        # Back and forth again: the family is already there, nothing is added or removed.
        ticket.ticket_type = self.other_type
        ticket.save()
        ticket.ticket_type = self.ttype
        ticket.save(update_fields=['ticket_type'])
        self.assertEqual(ticket.checklist_items.count(), 2)

    def test_queue_change_with_update_fields_and_closed_tickets(self):
        t = self.approved_template()
        other_queue = Queue.objects.exclude(pk=self.queue.pk).first() or Queue.objects.create(name='Q2', slug='q2')
        self.rule(t, queue=self.queue)
        ticket = self.ticket(queue=other_queue)
        self.assertEqual(ticket.checklist_items.count(), 0)
        ticket.queue = self.queue
        ticket.save(update_fields=['subject'])                 # the queue was not written
        self.assertEqual(ticket.checklist_items.count(), 0)
        ticket.save(update_fields=['queue'])
        self.assertEqual(ticket.checklist_items.count(), 2)
        closed = self.ticket(queue=other_queue, closed_at=timezone.now())
        closed.queue = self.queue
        closed.save()
        self.assertEqual(closed.checklist_items.count(), 0)    # a closed ticket gets no new steps

    def test_deferred_load_never_counts_as_a_change(self):
        t = self.approved_template()
        self.rule(t, ticket_type=self.ttype)
        ticket = self.ticket(ticket_type=self.other_type)
        partial = Ticket.objects.only('id', 'subject').get(pk=ticket.pk)
        partial.subject = 'Renamed'
        from unittest import mock
        with mock.patch.object(policies, 'matching_rules', wraps=policies.matching_rules) as lookup:
            partial.save(update_fields=['subject'])
            partial.ticket_type_id = self.ttype.pk             # set after a deferred load: old value unknown
            partial.save()
        self.assertEqual(lookup.call_count, 0)
        self.assertEqual(ticket.checklist_items.count(), 0)

    def test_only_approved_active_versions_are_attached(self):
        t = self.approved_template()
        self.rule(t)
        wf.set_template_active(t, False, user=self.admin)
        self.assertEqual(self.ticket().checklist_items.count(), 0)
        wf.set_template_active(t, True, user=self.admin)
        # A new draft version is not used; the approved one still is.
        draft = wf.editable_version(t, user=self.admin)
        ChecklistTemplateStep.objects.create(template=draft, order=9, title='Draft-only step')
        labels = list(self.ticket().checklist_items.values_list('label', flat=True))
        self.assertNotIn('Draft-only step', labels)
        # Once approved, the newer version is followed.
        wf.approve_template(draft, user=self.admin)
        labels = list(self.ticket().checklist_items.values_list('label', flat=True))
        self.assertIn('Draft-only step', labels)

    def test_required_steps_block_closing(self):
        from psa.closeout import closeout_errors
        self.rule(self.approved_template())
        ticket = self.ticket()
        closed = TicketStatus.objects.filter(is_terminal=True).first()
        category = Ticket.CLOSURE_CATEGORIES[0][0]
        errors = closeout_errors(ticket, closed, 'Account created and laptop issued.', category)
        self.assertTrue(any('Required checklist items are incomplete' in e for e in errors), errors)
        for item in ticket.checklist_items.all():
            wf.set_step_status(item, 'done', user=self.tech)
        errors = closeout_errors(ticket, closed, 'Account created and laptop issued.', category)
        self.assertFalse(any('checklist' in e.lower() for e in errors), errors)

    def test_ticket_created_on_the_web_form_gets_the_checklist(self):
        self.rule(self.approved_template(), ticket_type=self.ttype)
        self.login(self.tech)
        r = self.client.post(reverse('psa:ticket_create'), {
            'client': self.org.pk, 'subject': 'New starter', 'queue': self.queue.pk,
            'status': TicketStatus.objects.get(slug='new').pk,
            'priority': TicketPriority.objects.order_by('pk').first().pk, 'ticket_type': self.ttype.pk})
        self.assertEqual(r.status_code, 302)
        ticket = Ticket.objects.get(subject='New starter')
        self.assertEqual(ticket.checklist_items.count(), 2)


class PolicyA11yTests(PolicyTestBase):

    def test_pages_have_labelled_controls(self):
        self.policy()
        PolicyChecklistRule.objects.create(organization=self.org, template_family=ChecklistTemplate().family,
                                           template_name='Gone template')
        self.login(self.tech)
        t = self.ticket(contact=self.bob)
        for url in (self.url('policy_detail'), self.url('policy_detail') + '?version=1', self.url('policy_edit'),
                    reverse('accounts:organization_detail', args=[self.org.pk]) + '?tab=policy'):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
            found = check_html(r.content.decode())
            self.assertEqual(found, [], f'{url}: {summarize(found)}')
        from django.template.loader import render_to_string
        html = render_to_string('customer360/_policy_ticket_alert.html',
                                {'n': policies.ticket_notice(t, self.tech)})
        self.assertEqual(check_html(html), [])


class PolicyPageBudgetTests(PolicyTestBase):

    def count(self, path):
        """Queries of a repeat visit. The lower of two counts: under a loaded
        full-suite run a fixed-lifetime cache (navigation decisions, page
        stamps) can expire between visits and one request pays the refill;
        a per-row query is paid on every visit, so it is still caught (see
        core.tests.test_page_budgets warm_count)."""
        self.client.get(path)
        counts = []
        for _ in range(2):
            with CaptureQueriesContext(connection) as ctx:
                r = self.client.get(path)
            self.assertEqual(r.status_code, 200)
            counts.append(len(ctx.captured_queries))
        return min(counts)

    def test_ticket_page_cost_of_a_policy_is_bounded(self):
        """No query without a policy (the flag rides on the ticket's own
        query); one bounded query with one, whatever it holds (critical text,
        the requester rule, acknowledgments)."""
        self.login(self.tech)
        t = self.ticket(contact=self.bob)
        path = reverse('psa:ticket_detail', args=[t.ticket_number])
        without = self.count(path)
        baseline = without
        PolicyChecklistRule.objects.create(organization=self.org, template_family=ChecklistTemplate().family,
                                           template_name='Unused')
        self.policy(technician_instructions='Not critical', instructions_critical=False)
        self.assertEqual(self.count(path), baseline)
        self.policy(requestor_rule=SupportPolicy.REQUESTORS_AUTHORIZED)
        PolicyInstructionAck.objects.create(organization=self.org, ticket=t,
                                            policy=SupportPolicy.objects.get(is_current=True), user=self.admin)
        with_policy = self.count(path)
        # +1 the notice, +1 the requester's name from the ticket's contact (only when shown).
        self.assertLessEqual(with_policy, without + 2)
