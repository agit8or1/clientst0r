"""Workflow Intelligence (115.7 / 115.8): checklist steps, branching,
templates and versions, permissions and pages."""
from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.core.files.base import ContentFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role
from audit.models import AuditLog
from core.a11y_lint import check_html, summarize
from core.models import Organization
from psa.closeout import closeout_errors
from psa.models import (Queue, Ticket, TicketAttachment, TicketChecklistItem, TicketPriority, TicketStatus,
                        TicketType)
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_global, _make_msp_tech, _setup_seed
from service_intelligence import workflows as wf
from service_intelligence.models import ChecklistTemplate, ChecklistTemplateStep
from service_intelligence.workflow_examples import EXAMPLES
from service_intelligence.workflows_panel import panel_context


def _msgs(resp):
    return [str(m) for m in get_messages(resp.wsgi_request)]


class _Base(TestCase):

    def setUp(self):
        _setup_seed()
        _enable_psa_global()
        self.org = Organization.objects.create(name='Acme', slug='acme-siwf')
        self.other_org = Organization.objects.create(name='Other', slug='other-siwf')
        self.tech = self._tech('tech_siwf')
        self.admin = User.objects.create_superuser('admin_siwf', 'admin@msp.test', 'pw')
        self.ticket = self._ticket(self.org)

    def _tech(self, username):
        user = _make_msp_tech(User.objects.create_user(username, password='pw', email=f'{username}@msp.test'))
        Membership.objects.create(user=user, organization=self.org, role=Role.OWNER, is_active=True)
        return user

    def _ticket(self, org, **kw):
        return Ticket.objects.create(
            organization=org, subject='Network down', description='x',
            queue=Queue.objects.first(), priority=TicketPriority.objects.first(),
            ticket_type=TicketType.objects.first(), status=TicketStatus.objects.get(slug='new'), **kw)

    def step(self, label, ticket=None, **kw):
        return wf.add_step(ticket or self.ticket, user=self.tech, label=label, **kw)

    def reload(self, *items):
        for i in items:
            i.refresh_from_db()

    def approved(self, name='Network', steps=None):
        """An approved, active template; `steps` = [(key, title, after, branch, required)]."""
        t = ChecklistTemplate.objects.create(name=name, category='network', created_by=self.tech)
        made = {}
        for n, (key, title, after, branch, required) in enumerate(steps or [('a', 'Step A', None, '', True)], 1):
            made[key] = ChecklistTemplateStep.objects.create(
                template=t, order=n, title=title, depends_on=made.get(after), branch_on=branch, required=required)
        wf.approve_template(t, user=self.admin)
        wf.set_template_active(t, True, user=self.admin)
        t.refresh_from_db()
        return t


GATEWAY = [
    ('scope', 'Scope', None, '', True),
    ('gw', 'Ping gateway', 'scope', '', True),
    ('dns1', 'Resolve names', 'gw', 'pass', True),
    ('dns2', 'Flush DNS cache', 'dns1', '', True),
    ('cable', 'Check cabling', 'gw', 'fail', True),
    ('port', 'Check switch port', 'cable', '', True),
    ('confirm', 'Confirm with user', None, '', True),
]


class StepRuleTests(_Base):

    def test_legacy_rows_keep_working(self):
        done = TicketChecklistItem.objects.create(ticket=self.ticket, label='Old done', is_completed=True)
        self.assertEqual(done.status, 'done')
        TicketChecklistItem.objects.create(ticket=self.ticket, label='Old open', is_required=True)
        self.assertTrue(self.ticket.has_outstanding_checklist)
        item = TicketChecklistItem.objects.get(label='Old open')
        self.assertTrue(item.complete(user=self.tech))
        item.refresh_from_db()
        self.assertEqual(item.status, 'done')
        self.assertFalse(self.ticket.has_outstanding_checklist)

    def test_dependency_must_be_settled_first(self):
        first = self.step('Back up config')
        second = self.step('Upgrade firmware', depends_on=first)
        with self.assertRaisesMessage(wf.WorkflowRuleError, 'Finish "Back up config" first'):
            wf.set_step_status(second, 'done', user=self.tech)
        wf.set_step_status(first, 'done', user=self.tech)
        wf.set_step_status(second, 'done', user=self.tech)
        self.reload(second)
        self.assertEqual(second.status, 'done')
        self.assertTrue(second.is_completed)
        self.assertEqual(second.completed_by, self.tech)

    def test_evidence_required(self):
        item = self.step('Photo of rack', requires_evidence=True)
        with self.assertRaisesMessage(wf.WorkflowRuleError, 'needs evidence'):
            wf.set_step_status(item, 'done', user=self.tech)
        wf.set_step_status(item, 'done', user=self.tech, evidence_note='Rack photo taken, cabling tidy.')
        self.reload(item)
        self.assertEqual(item.status, 'done')

    def test_evidence_attachment_must_be_same_ticket(self):
        other = self._ticket(self.org)
        att = TicketAttachment.objects.create(ticket=other, filename='x.txt', file=ContentFile(b'x', name='x.txt'))
        item = self.step('Photo', requires_evidence=True)
        with self.assertRaisesMessage(wf.WorkflowRuleError, 'another ticket'):
            wf.set_step_status(item, 'done', user=self.tech, evidence_attachment=att)
        mine = TicketAttachment.objects.create(ticket=self.ticket, filename='y.txt',
                                               file=ContentFile(b'y', name='y.txt'))
        wf.set_step_status(item, 'done', user=self.tech, evidence_attachment=mine)

    def test_customer_ack_and_approval(self):
        item = self.step('Customer sign-off', requires_customer_ack=True, requires_approval=True)
        with self.assertRaisesMessage(wf.WorkflowRuleError, 'acknowledgment'):
            wf.set_step_status(item, 'done', user=self.tech)
        with self.assertRaisesMessage(wf.WorkflowRuleError, 'approval'):
            wf.set_step_status(item, 'done', user=self.tech, customer_acknowledged=True)
        item.refresh_from_db()
        wf.approve_step(item, user=self.admin)
        with self.assertRaisesMessage(wf.WorkflowRuleError, 'acknowledgment'):  # the refused call saved nothing
            wf.set_step_status(item, 'done', user=self.tech)
        wf.set_step_status(item, 'done', user=self.tech, customer_acknowledged=True)
        self.reload(item)
        self.assertTrue(item.customer_acknowledged)
        self.assertEqual(item.approved_by, self.admin)

    def test_skip_fail_and_na_need_reasons(self):
        a, b, c = self.step('A'), self.step('B'), self.step('C')
        for item, status in ((a, 'skipped'), (b, 'failed'), (c, 'not_applicable')):
            with self.assertRaises(wf.WorkflowRuleError):
                wf.set_step_status(item, status, user=self.tech)
            wf.set_step_status(item, status, user=self.tech, reason='Customer declined')
        self.reload(a, b, c)
        self.assertEqual(a.skip_reason, 'Customer declined')
        self.assertEqual(b.failure_reason, 'Customer declined')
        self.assertEqual(b.outcome, 'fail')
        self.assertFalse(self.ticket.has_outstanding_checklist)

    def test_changes_are_audited(self):
        item = self.step('Audited')
        wf.set_step_status(item, 'done', user=self.tech)
        self.assertTrue(AuditLog.objects.filter(object_type='psa.TicketChecklistItem', object_id=item.pk,
                                                description__contains='set to done').exists())

    def test_delete_releases_branch(self):
        gw = self.step('Gateway')
        branch = self.step('DNS', depends_on=gw, branch_on='pass')
        self.assertTrue(branch.awaiting_branch)
        wf.delete_step(gw, user=self.tech)
        branch.refresh_from_db()
        self.assertFalse(branch.awaiting_branch)
        self.assertIsNone(branch.depends_on)
        self.assertTrue(self.ticket.has_outstanding_checklist)


class BranchingTests(_Base):

    def setUp(self):
        super().setUp()
        self.template = self.approved(steps=GATEWAY)
        wf.apply_template(self.ticket, self.template, user=self.tech)
        self.items = {i.label: i for i in self.ticket.checklist_items.all()}

    def get(self, label):
        return TicketChecklistItem.objects.get(ticket=self.ticket, label=label)

    def test_branches_wait_and_do_not_block(self):
        self.assertTrue(self.get('Resolve names').awaiting_branch)
        self.assertTrue(self.get('Flush DNS cache').awaiting_branch)   # below an undecided branch
        self.assertTrue(self.get('Check switch port').awaiting_branch)
        outstanding = set(self.ticket.checklist_items.filter(TicketChecklistItem.outstanding_q())
                          .values_list('label', flat=True))
        self.assertEqual(outstanding, {'Scope', 'Ping gateway', 'Confirm with user'})
        with self.assertRaisesMessage(wf.WorkflowRuleError, 'waits for the outcome'):
            wf.set_step_status(self.get('Resolve names'), 'done', user=self.tech)

    def test_pass_takes_dns_branch_and_closes_cabling_branch(self):
        wf.set_step_status(self.get('Scope'), 'done', user=self.tech)
        wf.set_step_status(self.get('Ping gateway'), 'done', user=self.tech, outcome='pass')
        self.assertEqual(self.get('Check cabling').status, 'not_applicable')
        self.assertTrue(self.get('Check cabling').na_by_branch)
        self.assertEqual(self.get('Check switch port').status, 'not_applicable')  # whole branch
        self.assertEqual(self.get('Resolve names').status, 'pending')
        self.assertFalse(self.get('Flush DNS cache').awaiting_branch)
        with self.assertRaisesMessage(wf.WorkflowRuleError, 'not taken'):
            wf.set_step_status(self.get('Check cabling'), 'done', user=self.tech)
        for label in ('Resolve names', 'Flush DNS cache', 'Confirm with user'):
            wf.set_step_status(self.get(label), 'done', user=self.tech)
        self.assertFalse(self.ticket.has_outstanding_checklist)
        closed = TicketStatus.objects.filter(is_terminal=True).first()
        errors = closeout_errors(self.ticket, closed, 'Fixed DNS', 'resolved', check_time=False)
        self.assertFalse([e for e in errors if 'checklist' in e], errors)

    def test_fail_takes_cabling_branch_and_reopen_restores(self):
        wf.set_step_status(self.get('Scope'), 'done', user=self.tech)
        wf.set_step_status(self.get('Ping gateway'), 'failed', user=self.tech, reason='No reply')
        self.assertEqual(self.get('Resolve names').status, 'not_applicable')
        self.assertEqual(self.get('Flush DNS cache').status, 'not_applicable')
        self.assertEqual(self.get('Check cabling').status, 'pending')
        self.assertTrue(self.ticket.has_outstanding_checklist)
        wf.set_step_status(self.get('Ping gateway'), 'pending', user=self.tech)
        for label in ('Resolve names', 'Flush DNS cache', 'Check cabling', 'Check switch port'):
            item = self.get(label)
            self.assertEqual(item.status, 'pending', label)
            self.assertTrue(item.awaiting_branch, label)
            self.assertFalse(item.na_by_branch, label)

    def test_closing_blocked_while_branch_open(self):
        wf.set_step_status(self.get('Scope'), 'done', user=self.tech)
        wf.set_step_status(self.get('Ping gateway'), 'done', user=self.tech, outcome='pass')
        wf.set_step_status(self.get('Confirm with user'), 'done', user=self.tech)
        closed = TicketStatus.objects.filter(is_terminal=True).first()
        errors = closeout_errors(self.ticket, closed, 'x', 'resolved', check_time=False)
        self.assertTrue(any('Resolve names' in e for e in errors), errors)
        self.assertFalse(any('Check cabling' in e for e in errors), errors)

    def test_flow_tree(self):
        items = list(self.ticket.checklist_items.select_related('depends_on'))
        tree = wf.flow_tree(items)
        self.assertEqual([n['item'].label for n in tree], ['Scope', 'Confirm with user'])
        gw = tree[0]['then'][0]
        self.assertEqual(gw['item'].label, 'Ping gateway')
        self.assertEqual([n['item'].label for n in gw['if_pass']], ['Resolve names'])
        self.assertEqual([n['item'].label for n in gw['if_fail']], ['Check cabling'])
        self.assertEqual(wf.progress(items)['total'], 3)


class TemplateVersionTests(_Base):

    def test_only_approved_active_templates_apply(self):
        t = ChecklistTemplate.objects.create(name='Draft', created_by=self.tech)
        ChecklistTemplateStep.objects.create(template=t, title='x')
        with self.assertRaises(wf.WorkflowRuleError):
            wf.apply_template(self.ticket, t, user=self.tech)

    def test_ticket_keeps_its_version(self):
        v1 = self.approved(name='Remote')
        wf.apply_template(self.ticket, v1, user=self.tech)
        v2 = wf.editable_version(v1, user=self.admin)
        self.assertNotEqual(v2.pk, v1.pk)
        self.assertEqual((v2.version, v2.status), (2, 'draft'))
        step = v2.steps.get()
        step.title = 'Step A (revised)'
        step.save()
        self.assertEqual(wf.editable_version(v1, user=self.admin).pk, v2.pk)  # one draft at a time
        wf.approve_template(v2, user=self.admin)
        v1.refresh_from_db()
        v2.refresh_from_db()
        self.assertEqual(v1.status, 'retired')
        self.assertTrue(v2.is_applicable)  # inherits the active switch
        item = self.ticket.checklist_items.get()
        self.assertEqual((item.label, item.source_template_id, item.source_template_version), ('Step A', v1.pk, 1))
        other = self._ticket(self.org)
        wf.apply_template(other, v2, user=self.tech)
        self.assertEqual(other.checklist_items.get().source_template_version, 2)

    def test_template_from_ticket_and_copy_keep_branches(self):
        gw = self.step('Gateway')
        self.step('DNS', depends_on=gw, branch_on='pass')
        t = wf.template_from_ticket(self.ticket, user=self.tech, name='From ticket', category='network')
        self.assertEqual(t.status, 'draft')
        dns = t.steps.get(title='DNS')
        self.assertEqual((dns.depends_on.title, dns.branch_on), ('Gateway', 'pass'))
        target = self._ticket(self.org)
        wf.copy_from_ticket(target, self.ticket, user=self.tech)
        copied = target.checklist_items.get(label='DNS')
        self.assertEqual((copied.depends_on.label, copied.branch_on, copied.status), ('Gateway', 'pass', 'pending'))
        self.assertTrue(copied.awaiting_branch)

    def test_copy_refuses_other_customer(self):
        self.step('A')
        foreign = self._ticket(self.other_org)
        with self.assertRaisesMessage(wf.WorkflowRuleError, 'same customer'):
            wf.copy_from_ticket(foreign, self.ticket, user=self.admin)

    def test_approval_needs_administrator(self):
        from core.tests._r681_fixture import staff
        l1 = staff('l1_siwf', 'tech_l1')
        manager = staff('mgr_siwf', 'service_manager')
        t = ChecklistTemplate.objects.create(name='Mine', created_by=l1)
        ChecklistTemplateStep.objects.create(template=t, title='x')
        self.assertTrue(wf.can_create_templates(l1))
        self.assertTrue(wf.can_edit_template(l1, t))
        with self.assertRaises(wf.WorkflowRuleError):
            wf.approve_template(t, user=l1)
        other = ChecklistTemplate.objects.create(name='Theirs', created_by=manager)
        self.assertFalse(wf.can_edit_template(l1, other))
        self.assertFalse(wf.can_approve_step(l1, self.ticket))
        self.assertTrue(wf.can_approve_step(manager, self.ticket))
        wf.approve_template(t, user=manager)
        self.assertEqual(t.status, 'approved')

    def test_template_step_cycle_refused(self):
        t = ChecklistTemplate.objects.create(name='Loop')
        a = ChecklistTemplateStep.objects.create(template=t, title='a')
        b = ChecklistTemplateStep.objects.create(template=t, title='b', depends_on=a)
        with self.assertRaisesMessage(wf.WorkflowRuleError, 'loop'):
            wf.validate_template_step(t, a, b, '')

    def test_examples_seeded_as_inactive_drafts(self):
        names = [e['name'] for e in EXAMPLES]
        rows = ChecklistTemplate.objects.filter(name__in=names)
        self.assertEqual(rows.count(), len(names))
        self.assertFalse(rows.exclude(status='draft').exists())
        self.assertFalse(rows.filter(is_active=True).exists())
        net = rows.get(name='Example: Network troubleshooting')
        self.assertEqual(set(net.steps.exclude(branch_on='').values_list('branch_on', flat=True)), {'pass', 'fail'})


class KBStepsTests(_Base):

    def _doc(self, body, content_type='html', org=None, is_global=True):
        from docs.models import Document
        return Document.objects.create(title='VPN setup', slug=f'vpn-{Document.objects.count()}', body=body,
                                       content_type=content_type, is_global=is_global, organization=org,
                                       is_published=True)

    def test_html_list_items(self):
        doc = self._doc('<p>Intro</p><ol><li>Install the client</li><li>Import <b>profile</b></li></ol>'
                        '<ul><li>Test login</li></ul>')
        self.assertEqual(wf.kb_steps(doc), ['Install the client', 'Import profile', 'Test login'])

    def test_markdown_lines(self):
        doc = self._doc('# VPN\n\n1. Install the client\n2) Import **profile**\n- Test login\nplain line\n',
                        content_type='markdown')
        self.assertEqual(wf.kb_steps(doc), ['Install the client', 'Import profile', 'Test login'])

    def test_other_customers_article_refused(self):
        doc = self._doc('1. x', content_type='markdown', org=self.other_org, is_global=False)
        with self.assertRaises(wf.WorkflowRuleError):
            wf.add_steps_from_kb(self.ticket, doc, ['x'], user=self.tech)
        mine = self._doc('1. x', content_type='markdown', org=self.org, is_global=False)
        made = wf.add_steps_from_kb(self.ticket, mine, ['x', ' ', 'y'], user=self.tech)
        self.assertEqual([i.label for i in made], ['x', 'y'])
        self.assertEqual(made[0].kb_article_id, mine.pk)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ViewTests(_Base):

    def client_for(self, user):
        c = Client()
        c.force_login(user)
        s = c.session
        s['current_organization_id'] = self.org.id
        s['2fa_prompted'] = True
        s.save()
        return c

    def url(self, name, *args):
        return reverse(f'service_intelligence:{name}', args=args)

    def assert_a11y(self, response):
        self.assertEqual(response.status_code, 200)
        found = check_html(response.content.decode())
        self.assertEqual(found, [], summarize(found))

    def test_checklist_and_flow_pages(self):
        t = self.approved(steps=GATEWAY)
        wf.apply_template(self.ticket, t, user=self.tech)
        c = self.client_for(self.tech)
        r = c.get(self.url('ticket_checklist', self.ticket.ticket_number))
        self.assert_a11y(r)
        self.assertContains(r, '0 of 3')
        self.assertContains(r, 'Ping gateway')
        r = c.get(self.url('ticket_checklist', self.ticket.ticket_number) + '?view=flow')
        self.assert_a11y(r)
        self.assertContains(r, 'If passed')
        self.assertContains(r, 'If failed')

    def test_template_pages(self):
        t = self.approved(steps=GATEWAY)
        c = self.client_for(self.admin)
        for path in (self.url('workflow_template_list'), self.url('workflow_template_create'),
                     self.url('workflow_template_detail', t.pk)):
            self.assert_a11y(c.get(path))
        draft = wf.editable_version(t, user=self.admin)
        self.assert_a11y(c.get(self.url('workflow_template_edit', draft.pk)))
        self.assert_a11y(c.get(self.url('workflow_template_step_new', draft.pk)))
        step = draft.steps.first()
        self.assert_a11y(c.get(self.url('workflow_template_step_edit', draft.pk, step.pk)))

    def test_template_flow_view(self):
        # 115.8: the template page shows the same IF/THEN process flow as a ticket.
        t = self.approved(steps=GATEWAY)
        c = self.client_for(self.tech)
        r = c.get(self.url('workflow_template_detail', t.pk) + '?view=flow')
        self.assert_a11y(r)
        self.assertContains(r, 'Process flow')
        self.assertContains(r, 'If passed')
        self.assertContains(r, 'If failed')
        self.assertContains(r, 'Ping gateway')
        self.assertNotContains(r, 'Pending')       # templates have no step status
        r = c.get(self.url('workflow_template_detail', t.pk))
        self.assertNotContains(r, 'If passed')

    def test_editing_approved_template_starts_new_version(self):
        t = self.approved()
        c = self.client_for(self.admin)
        self.assertEqual(c.get(self.url('workflow_template_step_new', t.pk)).status_code, 403)
        r = c.post(self.url('workflow_template_new_version', t.pk))
        draft = ChecklistTemplate.objects.get(family=t.family, version=2)
        self.assertRedirects(r, self.url('workflow_template_detail', draft.pk), fetch_redirect_response=False)
        r = c.post(self.url('workflow_template_step_new', draft.pk), {'title': 'New step', 'required': 'on'})
        self.assertEqual(draft.steps.count(), 2)
        c.post(self.url('workflow_template_status', draft.pk), {'action': 'approve'})
        draft.refresh_from_db()
        self.assertEqual(draft.status, 'approved')

    def test_technician_cannot_approve_templates(self):
        from core.tests._r681_fixture import staff
        l1 = staff('l1v_siwf', 'tech_l1')
        t = ChecklistTemplate.objects.create(name='Mine', created_by=l1)
        ChecklistTemplateStep.objects.create(template=t, title='x')
        c = self.client_for(l1)
        r = c.post(self.url('workflow_template_status', t.pk), {'action': 'approve'})
        t.refresh_from_db()
        self.assertEqual(t.status, 'draft')
        # Refused by the PSA write rule (no write role at a customer) or by
        # the approval rule; either way nothing is approved.
        self.assertNotIn('Approved v1.', _msgs(r))
        wf_msgs = [m for m in _msgs(r) if 'approve' in m.lower()]
        self.assertTrue(wf_msgs == [] or wf_msgs == ['Only an administrator can approve templates.'], wf_msgs)

    def test_step_actions_through_the_page(self):
        first = self.step('First')
        second = self.step('Second', depends_on=first, requires_evidence=True)
        c = self.client_for(self.tech)
        act = self.url('ticket_checklist_step_action', self.ticket.ticket_number, second.pk)
        r = c.post(act, {'action': 'done', 'evidence_note': 'ok'})
        self.assertTrue(any('Finish "First" first' in m for m in _msgs(r)))
        c.post(self.url('ticket_checklist_step_action', self.ticket.ticket_number, first.pk), {'action': 'done'})
        r = c.post(act, {'action': 'done', 'evidence_note': '', 'outcome': 'pass'})
        self.assertTrue(any('needs evidence' in m for m in _msgs(r)))
        c.post(act, {'action': 'done', 'evidence_note': 'Logs attached', 'outcome': 'pass', 'actual_minutes': '7'})
        second.refresh_from_db()
        self.assertEqual((second.status, second.outcome, second.actual_minutes), ('done', 'pass', 7))

    def test_legacy_toggle_respects_rules(self):
        first = self.step('First')
        second = self.step('Second', depends_on=first)
        c = self.client_for(self.tech)
        r = c.post(reverse('psa:ticket_checklist_toggle', args=[self.ticket.ticket_number, second.pk]))
        second.refresh_from_db()
        self.assertFalse(second.is_completed)
        self.assertTrue(any('Finish "First" first' in m for m in _msgs(r)))
        c.post(reverse('psa:ticket_checklist_toggle', args=[self.ticket.ticket_number, first.pk]))
        first.refresh_from_db()
        self.assertEqual(first.status, 'done')

    def test_apply_copy_and_kb_views(self):
        t = self.approved()
        c = self.client_for(self.tech)
        c.post(self.url('ticket_checklist_apply', self.ticket.ticket_number), {'template': t.pk})
        self.assertEqual(self.ticket.checklist_items.count(), 1)
        target = self._ticket(self.org)
        c.post(self.url('ticket_checklist_copy', target.ticket_number), {'source_ticket': self.ticket.ticket_number})
        self.assertEqual(target.checklist_items.count(), 1)
        from docs.models import Document
        doc = Document.objects.create(title='Runbook', slug='runbook-siwf', body='1. One\n2. Two',
                                      content_type='markdown', is_global=True, is_published=True)
        r = c.get(self.url('ticket_checklist_from_kb', target.ticket_number) + f'?article={doc.pk}')
        self.assert_a11y(r)
        self.assertContains(r, 'value="Two"')
        c.post(self.url('ticket_checklist_from_kb', target.ticket_number),
               {'article': doc.pk, 'step_0': 'One', 'include_0': '1', 'step_1': 'Two (edited)', 'include_1': '1',
                'is_required': '1'})
        self.assertTrue(target.checklist_items.filter(label='Two (edited)', kb_article=doc).exists())

    def test_copy_across_customers_refused(self):
        self.step('Secret procedure')
        foreign = self._ticket(self.other_org)
        c = self.client_for(self.admin)
        r = c.post(self.url('ticket_checklist_copy', foreign.ticket_number),
                   {'source_ticket': self.ticket.ticket_number})
        self.assertFalse(foreign.checklist_items.exists())
        self.assertTrue(any('No ticket with that number' in m for m in _msgs(r)))

    def test_apply_unapproved_template_refused(self):
        t = ChecklistTemplate.objects.create(name='Draft only')
        ChecklistTemplateStep.objects.create(template=t, title='x')
        c = self.client_for(self.tech)
        c.post(self.url('ticket_checklist_apply', self.ticket.ticket_number), {'template': t.pk})
        self.assertFalse(self.ticket.checklist_items.exists())

    def test_out_of_scope_ticket_is_404(self):
        from core.tests._r681_fixture import staff
        scoped = staff('scoped_siwf', 'tech_l2')
        scoped.profile.client_scope = 'selected'
        scoped.profile.save()
        scoped.profile.scope_organizations.add(self.other_org)
        c = self.client_for(scoped)
        self.assertEqual(c.get(self.url('ticket_checklist', self.ticket.ticket_number)).status_code, 404)
        self.assertEqual(c.post(self.url('ticket_checklist_step_add', self.ticket.ticket_number),
                                {'label': 'x'}).status_code, 404)
        self.assertFalse(self.ticket.checklist_items.exists())

    def test_customer_user_forbidden(self):
        cust = User.objects.create_user('cust_siwf', password='pw')
        Membership.objects.create(user=cust, organization=self.org, role=Role.EDITOR, is_active=True)
        self.ticket.client_can_view = True
        self.ticket.save()
        c = self.client_for(cust)
        self.assertEqual(c.get(self.url('ticket_checklist', self.ticket.ticket_number)).status_code, 403)
        self.assertEqual(c.get(self.url('workflow_template_list')).status_code, 403)

    def test_ticket_page_shows_progress_and_link(self):
        first = self.step('First')
        self.step('Branch', depends_on=first, branch_on='pass')
        c = self.client_for(self.tech)
        r = c.get(reverse('psa:ticket_detail', args=[self.ticket.ticket_number]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, '0 of 1 done')
        self.assertContains(r, '1 required open')
        self.assertContains(r, self.url('ticket_checklist', self.ticket.ticket_number))


class PanelTests(_Base):

    def test_panel_context(self):
        from django.template.loader import render_to_string
        from django.test import RequestFactory
        first = self.step('First')
        self.step('Branch', depends_on=first, branch_on='fail')
        req = RequestFactory().get('/')
        req.user = self.tech
        ctx = panel_context(req, self.ticket)
        self.assertEqual(ctx['progress']['total'], 1)
        self.assertEqual([i.label for i in ctx['next_steps']], ['First'])
        html = render_to_string('service_intelligence/_panel_workflows.html', {'wf': ctx})
        self.assertIn('0 of 1', html)
        self.assertEqual(check_html(html), [])
        cust = User.objects.create_user('cust_panel', password='pw')
        req.user = cust
        self.assertIsNone(panel_context(req, self.ticket))
