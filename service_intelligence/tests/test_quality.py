"""115.11 Quality Intelligence: closure requirements and audited overrides."""
import json
from datetime import timedelta
from types import SimpleNamespace

from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.base import ContentFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role, RoleTemplate
from audit.models import AuditLog
from core.models import Organization
from psa.closeout import closeout_errors
from psa.models import (
    Queue, Ticket, TicketAttachment, TicketChecklistItem, TicketComment, TicketPriority, TicketStatus,
    TicketTimeEntry, TicketType,
)
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_global, _make_msp_tech, _setup_seed
from service_intelligence import quality
from service_intelligence.models import ClosureOverride, ClosureRequirementPolicy, TicketClosureRecord
from service_intelligence.models.quality import REQUIREMENT_KEYS
from service_intelligence.quality_panel import panel_context

LONG_SUMMARY = 'Replaced the failed switch power supply and verified all ports.'


def _policy(requirement, scope='installation', **kw):
    return ClosureRequirementPolicy.objects.create(requirement=requirement, scope=scope, **kw)


class _Fixture:
    def make_world(self):
        _setup_seed()
        _enable_psa_global()
        self.org = Organization.objects.create(name='QualCo', slug='qual-co')
        self.other_org = Organization.objects.create(name='OtherCo', slug='other-co')
        self.tech_tpl = RoleTemplate.objects.create(
            name='QI Tech', is_system_template=False, tickets_view=True, tickets_create=True,
            tickets_edit=True, tickets_close=True, tickets_view_internal=True,
            docs_view=True, docs_create=True, files_upload=True)
        self.sup_tpl = RoleTemplate.objects.create(
            name='QI Supervisor', is_system_template=False, tickets_view=True, tickets_create=True,
            tickets_edit=True, tickets_close=True, tickets_view_internal=True, tickets_assign=True,
            psa_manage_workflow_rules=True, docs_view=True, docs_create=True, files_upload=True)
        self.tech = self._staff('qi_tech', self.tech_tpl, [self.org])
        self.supervisor = self._staff('qi_sup', self.sup_tpl, [self.org])
        self.queue = Queue.objects.first()
        self.priority = TicketPriority.objects.order_by('sort_order').first()
        self.ttype = TicketType.objects.exclude(slug='change').first()
        self.open_status = TicketStatus.objects.get(slug='new')
        self.closed = TicketStatus.objects.filter(slug='closed').first()
        self.ticket = self._ticket(self.org)

    def _staff(self, username, tpl, orgs):
        user = _make_msp_tech(User.objects.create_user(username, f'{username}@x.com', 'pw'))
        # Bounded to these customers (technician client scope "selected").
        profile = user.profile
        profile.client_scope = 'selected'
        profile.save()
        profile.scope_organizations.add(*orgs)
        for org in orgs:
            Membership.objects.create(user=user, organization=org, role=Role.EDITOR, role_template=tpl,
                                      is_active=True)
        return user

    def _ticket(self, org, **kw):
        defaults = dict(organization=org, subject='Switch down', queue=self.queue, priority=self.priority,
                        ticket_type=self.ttype, status=self.open_status)
        defaults.update(kw)
        return Ticket.objects.create(**defaults)

    def login(self, user):
        client = Client()
        client.force_login(user)
        session = client.session
        session['2fa_prompted'] = True
        session['current_organization_id'] = self.org.id
        session.save()
        return client

    def keys(self, ticket=None, summary=LONG_SUMMARY):
        return [p['key'] for p in quality.closure_problems(ticket or self.ticket, summary=summary)]


class DefaultInstallTests(_Fixture, TestCase):

    def setUp(self):
        self.make_world()

    def test_no_policy_rows_after_migrate(self):
        self.assertFalse(ClosureRequirementPolicy.objects.exists())

    def test_nothing_applies_and_closeout_is_unchanged(self):
        self.assertEqual(quality.closure_problems(self.ticket), [])
        self.assertEqual(quality.resolve_policy(self.ticket), {})
        self.assertEqual(closeout_errors(self.ticket, self.closed, 'Done.', 'fixed'), [])
        self.assertEqual(closeout_errors(self.ticket, self.closed, '', 'fixed'),
                         ['A resolution summary is required to close a ticket.'])

    def test_panel_says_nothing_applies(self):
        request = SimpleNamespace(user=self.tech)
        ctx = panel_context(request, self.ticket)['si_quality']
        self.assertFalse(ctx['applies'])
        self.assertTrue(ctx['ready'])


class RequirementChecksTests(_Fixture, TestCase):
    """Each requirement detects missing and satisfied."""

    def setUp(self):
        self.make_world()

    def _only(self, key):
        ClosureRequirementPolicy.objects.all().delete()
        _policy(key)

    def test_checklist_complete(self):
        self._only('checklist_complete')
        item = TicketChecklistItem.objects.create(ticket=self.ticket, label='Backup', is_required=True)
        self.assertEqual(self.keys(), ['checklist_complete'])
        item.is_completed = True
        item.save()
        self.assertEqual(self.keys(), [])

    def test_root_cause(self):
        self._only('root_cause_documented')
        self.assertEqual(self.keys(), ['root_cause_documented'])
        TicketClosureRecord.objects.create(ticket=self.ticket, root_cause='PSU capacitor failure')
        self.assertEqual(self.keys(), [])

    def test_resolution(self):
        self._only('resolution_documented')
        self.assertEqual(self.keys(summary='Fixed.'), ['resolution_documented'])
        self.assertEqual(self.keys(summary=LONG_SUMMARY), [])
        # Without a submitted summary the ticket's stored one is read.
        self.ticket.resolution_summary = LONG_SUMMARY
        self.ticket.save()
        self.assertEqual(self.keys(summary=None), [])

    def test_evidence(self):
        self._only('evidence_attached')
        self.assertEqual(self.keys(), ['evidence_attached'])
        TicketAttachment.objects.create(ticket=self.ticket, filename='photo.png',
                                        file=ContentFile(b'x', name='photo.png'))
        self.assertEqual(self.keys(), [])

    def test_customer_notified(self):
        self._only('customer_notified')
        TicketComment.objects.create(ticket=self.ticket, author=self.tech, body='Internal', is_internal=True)
        TicketComment.objects.create(ticket=self.ticket, author=self.tech, body='Status', is_system=True)
        customer = User.objects.create_user('qi_cust', 'c@x.com', 'pw')
        TicketComment.objects.create(ticket=self.ticket, author=customer, body='Any news?')
        self.assertEqual(self.keys(), ['customer_notified'])
        TicketComment.objects.create(ticket=self.ticket, author=self.tech, body='We replaced the PSU.')
        self.assertEqual(self.keys(), [])

    def test_customer_notified_must_follow_work_start(self):
        self._only('customer_notified')
        reply = TicketComment.objects.create(ticket=self.ticket, author=self.tech, body='On it.')
        TicketTimeEntry.objects.create(ticket=self.ticket, user=self.tech,
                                       started_at=reply.created_at + timedelta(minutes=5),
                                       ended_at=reply.created_at + timedelta(minutes=35), duration_minutes=30)
        self.assertEqual(self.keys(), ['customer_notified'])

    def test_customer_confirmed(self):
        self._only('customer_confirmed')
        self.assertEqual(self.keys(), ['customer_confirmed'])
        TicketClosureRecord.objects.create(ticket=self.ticket, customer_confirmed_at=timezone.now(),
                                           customer_confirmation_note='Jane by phone')
        self.assertEqual(self.keys(), [])

    def test_supervisor_approval(self):
        self._only('supervisor_approval')
        self.assertEqual(self.keys(), ['supervisor_approval'])
        TicketClosureRecord.objects.create(ticket=self.ticket, supervisor_approved_at=timezone.now(),
                                           supervisor_approved_by=self.supervisor)
        self.assertEqual(self.keys(), [])

    def test_documentation(self):
        self._only('documentation_updated')
        self.assertEqual(self.keys(), ['documentation_updated'])
        record = TicketClosureRecord.objects.create(ticket=self.ticket, documentation_updated_at=timezone.now())
        self.assertEqual(self.keys(), ['documentation_updated'], 'a note is required with the checkbox')
        record.documentation_note = 'Updated the switch runbook'
        record.save()
        self.assertEqual(self.keys(), [])

    def test_post_resolution_test(self):
        self._only('post_resolution_test')
        record = TicketClosureRecord.objects.create(ticket=self.ticket, post_test_at=timezone.now(),
                                                    post_test_passed=False, post_test_note='ping fails')
        self.assertEqual(self.keys(), ['post_resolution_test'])
        record.post_test_passed = True
        record.save()
        self.assertEqual(self.keys(), [])

    def test_time_entries(self):
        self._only('time_entries_present')
        self.assertEqual(self.keys(), ['time_entries_present'])
        now = timezone.now()
        TicketTimeEntry.objects.create(ticket=self.ticket, user=self.tech, started_at=now - timedelta(hours=1),
                                       ended_at=now, duration_minutes=60)
        self.assertEqual(self.keys(), [])

    def test_every_key_has_a_check(self):
        for key in REQUIREMENT_KEYS:
            self.assertIn(key, quality.DETAILS)
            self.assertIn(key, quality.TITLES)


class PrecedenceTests(_Fixture, TestCase):

    def setUp(self):
        self.make_world()

    def test_installation_rule_applies(self):
        _policy('root_cause_documented')
        resolved = quality.resolve_policy(self.ticket)['root_cause_documented']
        self.assertTrue(resolved['enabled'])
        self.assertEqual(resolved['source'], 'installation')

    def test_customer_relaxes_installation_rule(self):
        _policy('root_cause_documented')
        _policy('root_cause_documented', scope='customer', organization=self.org, enabled=False)
        self.assertEqual(self.keys(), [])
        self.assertEqual(quality.resolve_policy(self.ticket)['root_cause_documented']['source'], 'customer')
        other = self._ticket(self.other_org)
        self.assertEqual(self.keys(other), ['root_cause_documented'])

    def test_specific_scope_adds_requirement(self):
        _policy('evidence_attached', scope='priority', priority=self.priority)
        self.assertEqual(self.keys(), ['evidence_attached'])
        other_priority = TicketPriority.objects.exclude(pk=self.priority.pk).first()
        self.assertEqual(self.keys(self._ticket(self.org, priority=other_priority)), [])

    def test_most_specific_wins(self):
        _policy('root_cause_documented', scope='priority', priority=self.priority)
        _policy('root_cause_documented', scope='ticket_type', ticket_type=self.ttype, enabled=False)
        self.assertEqual(self.keys(), [])  # category beats priority
        _policy('root_cause_documented', scope='queue', queue=self.queue)
        self.assertEqual(self.keys(), ['root_cause_documented'])  # queue beats category
        _policy('root_cause_documented', scope='customer', organization=self.org, enabled=False)
        self.assertEqual(self.keys(), [])  # customer beats queue
        self.assertEqual(quality.resolve_policy(self.ticket)['root_cause_documented']['source'], 'customer')

    def test_mandatory_installation_rule_cannot_be_relaxed(self):
        _policy('root_cause_documented', mandatory=True)
        relax = _policy('root_cause_documented', scope='customer', organization=self.org, enabled=False)
        self.assertEqual(self.keys(), ['root_cause_documented'])
        resolved = quality.resolve_policy(self.ticket)['root_cause_documented']
        self.assertTrue(resolved['mandatory'])
        self.assertEqual(resolved['source'], 'installation')
        self.assertEqual(resolved['overruled'], [relax])

    def test_validation(self):
        bad = ClosureRequirementPolicy(requirement='root_cause_documented', scope='customer',
                                       organization=self.org, mandatory=True)
        with self.assertRaises(ValidationError):
            bad.full_clean()
        with self.assertRaises(ValidationError):
            ClosureRequirementPolicy(requirement='root_cause_documented', scope='queue').full_clean()
        with self.assertRaises(ValidationError):
            ClosureRequirementPolicy(requirement='nope', scope='installation').full_clean()


class OverrideTests(_Fixture, TestCase):

    def setUp(self):
        self.make_world()
        _policy('root_cause_documented')
        _policy('customer_confirmed')

    def test_permission_and_reason_required(self):
        with self.assertRaises(PermissionDenied):
            quality.record_override(self.ticket, self.tech, ['root_cause_documented'], 'Customer unreachable')
        with self.assertRaises(ValueError):
            quality.record_override(self.ticket, self.supervisor, ['root_cause_documented'], '  ')
        with self.assertRaises(ValueError):
            quality.record_override(self.ticket, self.supervisor, [], 'Customer unreachable for days')
        with self.assertRaises(ValueError):
            quality.record_override(self.ticket, self.supervisor, ['checklist_complete'], 'Not applicable here')
        self.assertFalse(ClosureOverride.objects.exists())

    def test_override_is_audited_and_counts(self):
        quality.record_override(self.ticket, self.supervisor, ['customer_confirmed'],
                                'Customer site closed for the holidays')
        self.assertEqual(self.keys(), ['root_cause_documented'])
        row = ClosureOverride.objects.get()
        self.assertEqual(row.user, self.supervisor)
        self.assertEqual(row.requirements, ['customer_confirmed'])
        log = AuditLog.objects.filter(object_type='psa.Ticket', object_id=self.ticket.pk,
                                      extra_data__event='closure_override').get()
        self.assertEqual(log.user, self.supervisor)
        self.assertIn('holidays', log.extra_data['reason'])

    def test_reopen_ends_overrides_and_approvals(self):
        _policy('supervisor_approval')
        quality.record_override(self.ticket, self.supervisor, ['customer_confirmed', 'root_cause_documented'],
                                'Emergency change, documented later')
        TicketClosureRecord.objects.update_or_create(
            ticket=self.ticket, defaults={'supervisor_approved_at': timezone.now(),
                                          'supervisor_approved_by': self.supervisor})
        self.assertEqual(self.keys(), [])
        self.ticket.status = self.closed
        self.ticket.resolution_summary = LONG_SUMMARY
        self.ticket.closure_category = 'fixed'
        self.ticket.save()
        self.ticket.status = TicketStatus.objects.get(slug='in-progress')
        self.ticket.save(update_fields=['status', 'updated_at'])
        self.assertIsNotNone(TicketClosureRecord.objects.get(ticket=self.ticket).cycle_started_at)
        self.assertEqual(sorted(self.keys()),
                         ['customer_confirmed', 'root_cause_documented', 'supervisor_approval'])

    def test_supervisor_cannot_approve_own_ticket(self):
        self.ticket.assigned_to = self.supervisor
        self.ticket.save()
        self.assertFalse(quality.can_approve(self.supervisor, self.ticket))
        self.ticket.assigned_to = self.tech
        self.ticket.save()
        self.assertTrue(quality.can_approve(self.supervisor, self.ticket))
        self.assertFalse(quality.can_approve(self.tech, self.ticket))

    def test_override_permission_is_per_customer(self):
        other_ticket = self._ticket(self.other_org)
        self.assertFalse(quality.can_override(self.supervisor, other_ticket))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ClosePathTests(_Fixture, TestCase):
    """Every close path is refused while a requirement is unmet."""

    def setUp(self):
        self.make_world()
        _policy('root_cause_documented')
        self.client = self.login(self.tech)

    def _assert_open(self, ticket=None):
        ticket = ticket or self.ticket
        ticket.refresh_from_db()
        self.assertFalse(ticket.status.is_terminal)
        self.assertIsNone(ticket.closed_at)

    def _close(self, client=None):
        return (client or self.client).post(
            reverse('psa:ticket_quick_action', args=[self.ticket.ticket_number]),
            {'action': 'close', 'resolution_summary': LONG_SUMMARY, 'closure_category': 'fixed'})

    def test_close_button_refused_then_allowed_after_override(self):
        r = self._close()
        msgs = [str(m) for m in get_messages(r.wsgi_request)]
        self.assertTrue(any('Root cause documented' in m for m in msgs), msgs)
        self._assert_open()
        quality.record_override(self.ticket, self.supervisor, ['root_cause_documented'],
                                'Vendor RMA pending; cause unknown')
        self._close()
        self.ticket.refresh_from_db()
        self.assertTrue(self.ticket.status.is_terminal)

    def test_close_button_allowed_once_met(self):
        TicketClosureRecord.objects.create(ticket=self.ticket, root_cause='Failed PSU')
        self._close()
        self.ticket.refresh_from_db()
        self.assertTrue(self.ticket.status.is_terminal)

    def test_status_menu_refused(self):
        resolved = TicketStatus.objects.filter(is_terminal=True).exclude(pk=self.closed.pk).first() or self.closed
        self.client.post(reverse('psa:ticket_quick_action', args=[self.ticket.ticket_number]),
                         {'action': 'set_status', 'status': resolved.pk,
                          'resolution_summary': LONG_SUMMARY, 'closure_category': 'fixed'})
        self._assert_open()

    def test_refused_close_lists_requirements_on_ticket_page(self):
        r = self._close()
        page = self.client.get(r.url)
        self.assertContains(page, 'data-si-closure="missing"')
        self.assertContains(page, reverse('service_intelligence:quality_ticket', args=[self.ticket.ticket_number]))

    def test_merge_refused(self):
        target = self._ticket(self.org, subject='Original')
        self.client.post(reverse('psa:ticket_merge', args=[self.ticket.ticket_number]),
                         {'target': target.ticket_number})
        self._assert_open()
        self.assertIsNone(self.ticket.duplicate_of_id)

    def test_ai_action_refused(self):
        from psa_ai.services.action_applier import InvalidPayload, _set_status
        self.ticket.resolution_summary = LONG_SUMMARY
        self.ticket.closure_category = 'fixed'
        self.ticket.save()
        suggestion = SimpleNamespace(native_ticket_id=self.ticket.pk, native_ticket=self.ticket,
                                     action_payload={'target_slug': self.closed.slug})
        with self.assertRaises(InvalidPayload) as ctx:
            _set_status(suggestion, self.tech)
        self.assertIn('Root cause', str(ctx.exception))
        self._assert_open()

    def test_change_verify_refused(self):
        from psa.models import ChangeRequest
        change_type, _ = TicketType.objects.get_or_create(slug='change', defaults={'name': 'Change'})
        sup = User.objects.create_superuser('qi_chg', 'chg@x.com', 'pw')
        _make_msp_tech(sup)
        ticket = self._ticket(self.org, ticket_type=change_type)
        cr = ChangeRequest.objects.get(ticket=ticket)
        cr.implementation_status = 'implementing'
        cr.save()
        client = self.login(sup)
        client.post(f'/psa/t/{ticket.ticket_number}/change/verify/', {'outcome_summary': LONG_SUMMARY})
        cr.refresh_from_db()
        self.assertEqual(cr.implementation_status, 'implementing')
        self._assert_open(ticket)


@override_settings(REQUIRE_2FA=False, MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False,
                   REST_FRAMEWORK=dict(django_settings.REST_FRAMEWORK, DEFAULT_THROTTLE_CLASSES=[]))
class MobileClosePathTests(_Fixture, TestCase):

    def setUp(self):
        self.make_world()
        _policy('root_cause_documented')
        self.api = Client()
        resp = self.api.post('/api/mobile/v1/auth/login/', data=json.dumps(
            {'username': 'qi_tech', 'password': 'pw'}), content_type='application/json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.token = resp.json()['token']

    def test_mobile_close_refused(self):
        resp = self.api.patch(
            f'/api/mobile/v1/tickets/{self.ticket.id}/',
            data=json.dumps({'status_id': self.closed.id, 'resolution_summary': LONG_SUMMARY,
                             'closure_category': 'fixed'}),
            content_type='application/json', HTTP_AUTHORIZATION=f'Token {self.token}')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('Root cause', resp.json()['detail'])
        self.ticket.refresh_from_db()
        self.assertFalse(self.ticket.status.is_terminal)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ReadinessViewTests(_Fixture, TestCase):

    def setUp(self):
        self.make_world()
        _policy('root_cause_documented')
        _policy('customer_confirmed')
        _policy('supervisor_approval')
        self.url = reverse('service_intelligence:quality_ticket', args=[self.ticket.ticket_number])

    def test_page_lists_requirements_and_hides_override_for_tech(self):
        r = self.login(self.tech).get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'data-state="missing"', count=3)
        self.assertNotContains(r, 'name="reason"')
        r = self.login(self.supervisor).get(self.url)
        self.assertContains(r, 'name="reason"')

    def test_tech_cannot_override(self):
        r = self.login(self.tech).post(self.url, {'action': 'override', 'requirements': ['customer_confirmed'],
                                                  'reason': 'Customer unreachable for a week'})
        self.assertEqual(r.status_code, 403)
        self.assertFalse(ClosureOverride.objects.exists())

    def test_override_needs_reason(self):
        client = self.login(self.supervisor)
        client.post(self.url, {'action': 'override', 'requirements': ['customer_confirmed'], 'reason': ''})
        self.assertFalse(ClosureOverride.objects.exists())
        client.post(self.url, {'action': 'override', 'requirements': ['customer_confirmed'],
                               'reason': 'Customer unreachable for a week'})
        self.assertEqual(ClosureOverride.objects.get().requirements, ['customer_confirmed'])
        self.assertTrue(AuditLog.objects.filter(extra_data__event='closure_override').exists())

    def test_tech_records_root_cause_and_confirmation(self):
        client = self.login(self.tech)
        client.post(self.url, {'action': 'root_cause', 'root_cause': 'Failed PSU'})
        client.post(self.url, {'action': 'customer_confirmed', 'note': 'Jane confirmed by phone'})
        self.assertEqual(self.keys(), ['supervisor_approval'])
        self.assertTrue(AuditLog.objects.filter(extra_data__event='closure_root_cause').exists())

    def test_approval_needs_permission(self):
        r = self.login(self.tech).post(self.url, {'action': 'supervisor_approval'})
        self.assertEqual(r.status_code, 403)
        self.login(self.supervisor).post(self.url, {'action': 'supervisor_approval', 'note': 'ok'})
        self.assertNotIn('supervisor_approval', self.keys())

    def test_other_customers_ticket_is_not_reachable(self):
        other = self._ticket(self.other_org)
        url = reverse('service_intelligence:quality_ticket', args=[other.ticket_number])
        client = self.login(self.supervisor)
        self.assertEqual(client.get(url).status_code, 404)
        self.assertEqual(client.post(url, {'action': 'override', 'requirements': ['customer_confirmed'],
                                           'reason': 'Customer unreachable for a week'}).status_code, 404)
        self.assertFalse(ClosureOverride.objects.exists())

    def test_customer_user_is_refused(self):
        customer = User.objects.create_user('qi_customer', 'cu@x.com', 'pw')
        Membership.objects.create(user=customer, organization=self.org, role=Role.OWNER, is_active=True)
        self.ticket.client_can_view = True
        self.ticket.save()
        self.assertEqual(self.login(customer).get(self.url).status_code, 403)

    def test_panel_context(self):
        request = SimpleNamespace(user=self.supervisor)
        ctx = panel_context(request, self.ticket)['si_quality']
        self.assertTrue(ctx['applies'])
        self.assertEqual(len(ctx['missing']), 3)
        self.assertTrue(ctx['can_override'])
        customer = User.objects.create_user('qi_customer2', 'cu2@x.com', 'pw')
        self.assertIsNone(panel_context(SimpleNamespace(user=customer), self.ticket)['si_quality'])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PolicyAdminViewTests(_Fixture, TestCase):

    def setUp(self):
        self.make_world()
        self.url = reverse('service_intelligence:quality_policies')
        self.admin = User.objects.create_superuser('qi_admin', 'adm@x.com', 'pw')
        _make_msp_tech(self.admin)

    def test_tech_without_permission_is_refused(self):
        self.assertEqual(self.login(self.tech).get(self.url).status_code, 403)
        self.assertEqual(self.login(self.tech).post(self.url, {
            'requirement': 'root_cause_documented', 'scope': 'installation', 'enabled': 'on'}).status_code, 403)
        self.assertFalse(ClosureRequirementPolicy.objects.exists())

    def test_admin_creates_edits_deletes_with_audit(self):
        client = self.login(self.admin)
        self.assertEqual(client.get(self.url).status_code, 200)
        client.post(self.url, {'requirement': 'root_cause_documented', 'scope': 'installation',
                               'enabled': 'on', 'mandatory': 'on', 'guidance': 'Say why it broke'})
        policy = ClosureRequirementPolicy.objects.get()
        self.assertTrue(policy.mandatory)
        self.assertEqual(policy.created_by, self.admin)
        # Duplicate refused.
        client.post(self.url, {'requirement': 'root_cause_documented', 'scope': 'installation', 'enabled': 'on'})
        self.assertEqual(ClosureRequirementPolicy.objects.count(), 1)
        client.post(reverse('service_intelligence:quality_policy_edit', args=[policy.pk]),
                    {'requirement': 'root_cause_documented', 'scope': 'installation', 'enabled': 'on'})
        policy.refresh_from_db()
        self.assertFalse(policy.mandatory)
        client.post(reverse('service_intelligence:quality_policy_delete', args=[policy.pk]))
        self.assertFalse(ClosureRequirementPolicy.objects.exists())
        events = set(AuditLog.objects.filter(object_type='service_intelligence.ClosureRequirementPolicy')
                     .values_list('action', flat=True))
        self.assertEqual(events, {'create', 'update', 'delete'})

    def test_customer_scope_needs_target(self):
        self.login(self.admin).post(self.url, {'requirement': 'evidence_attached', 'scope': 'customer',
                                               'enabled': 'on'})
        self.assertFalse(ClosureRequirementPolicy.objects.exists())

    def test_customer_scoped_manager_only_manages_own_customers(self):
        # A supervisor whose reach is one customer: customer rules there only.
        client = self.login(self.supervisor)
        r = client.post(self.url, {'requirement': 'evidence_attached', 'scope': 'installation', 'enabled': 'on'})
        self.assertEqual(r.status_code, 403)
        client.post(self.url, {'requirement': 'evidence_attached', 'scope': 'customer',
                               'organization': self.other_org.pk, 'enabled': 'on'})
        self.assertFalse(ClosureRequirementPolicy.objects.exists())
        client.post(self.url, {'requirement': 'evidence_attached', 'scope': 'customer',
                               'organization': self.org.pk, 'enabled': 'on'})
        self.assertTrue(ClosureRequirementPolicy.objects.filter(organization=self.org).exists())

    def test_preview_shows_source(self):
        _policy('root_cause_documented')
        _policy('root_cause_documented', scope='customer', organization=self.org, enabled=False)
        r = self.login(self.admin).get(reverse('service_intelligence:quality_preview'),
                                       {'ticket': self.ticket.ticket_number})
        self.assertContains(r, 'data-source="customer"')
        self.assertContains(r, 'data-enabled="0"')

    def test_pages_have_labelled_controls(self):
        from core.a11y_lint import check_html
        _policy('root_cause_documented')
        _policy('customer_confirmed')
        _policy('post_resolution_test')
        _policy('documentation_updated')
        _policy('supervisor_approval')
        client = self.login(self.admin)
        pages = [self.url, reverse('service_intelligence:quality_preview') + f'?ticket={self.ticket.ticket_number}',
                 reverse('service_intelligence:quality_ticket', args=[self.ticket.ticket_number]),
                 reverse('service_intelligence:quality_policy_edit',
                         args=[ClosureRequirementPolicy.objects.first().pk])]
        for url in pages:
            r = client.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertEqual(check_html(r.content.decode()), [], url)


class AutomaticCloseCheckTests(_Fixture, TestCase):
    """115.18: psa.closeout.automatic_close_problems, the check every
    automatic close runs (follow-up, alert recovery, Connect incident)."""

    def setUp(self):
        self.make_world()

    def _check(self, **kw):
        from psa.closeout import automatic_close_problems
        kw.setdefault('source', 'followup')
        return automatic_close_problems(self.ticket, summary=LONG_SUMMARY, **kw)

    def _blocked_logs(self):
        return AuditLog.objects.filter(object_id=self.ticket.pk, extra_data__event='automatic_close_blocked')

    def _notes(self):
        return TicketComment.objects.filter(ticket=self.ticket, body__startswith='Not closed automatically')

    def test_no_requirements_allows_and_records_nothing(self):
        self.assertEqual(self._check(), [])
        self.assertFalse(self._blocked_logs().exists())
        self.assertFalse(self._notes().exists())

    def test_met_requirement_allows(self):
        _policy('resolution_documented')
        self.assertEqual(self._check(), [])

    def test_unmet_requirement_blocks_and_records_once_per_cycle(self):
        _policy('root_cause_documented')
        self.assertEqual([p['key'] for p in self._check()], ['root_cause_documented'])
        self.assertEqual([p['key'] for p in self._check()], ['root_cause_documented'])
        self.assertEqual(self._blocked_logs().count(), 1)
        self.assertEqual(self._notes().count(), 1)
        self.assertTrue(self._notes()[0].is_internal)
        # A different automatic source is recorded on its own.
        self._check(source='alert_recovery')
        self.assertEqual(self._blocked_logs().count(), 2)
        # A new closure cycle (reopen) records again, once.
        AuditLog.objects.filter(pk__in=list(self._blocked_logs().values_list('pk', flat=True))).update(
            timestamp=timezone.now() - timedelta(minutes=5))
        TicketClosureRecord.objects.update_or_create(
            ticket=self.ticket, defaults={'cycle_started_at': timezone.now() - timedelta(minutes=1)})
        self._check()
        self._check()
        self.assertEqual(self._blocked_logs().filter(extra_data__source='followup').count(), 2)
        self.assertEqual(self._notes().count(), 3)  # followup, alert_recovery, followup again

    def test_note_false_audits_without_a_note(self):
        _policy('root_cause_documented')
        self.assertTrue(self._check(note=False))
        self.assertEqual(self._blocked_logs().count(), 1)
        self.assertFalse(self._notes().exists())

    def test_override_lets_it_through(self):
        _policy('root_cause_documented')
        ClosureOverride.objects.create(ticket=self.ticket, user=self.supervisor,
                                       requirements=['root_cause_documented'], reason='Known cause, see KB.')
        self.assertEqual(self._check(), [])

    def test_fails_closed_when_requirements_cannot_be_checked(self):
        from unittest import mock
        _policy('root_cause_documented')
        with mock.patch.object(quality, 'closure_problems', side_effect=RuntimeError('db')):
            problems = self._check()
        self.assertEqual([p['key'] for p in problems], ['unavailable'])
        self.assertEqual(self._blocked_logs().count(), 1)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class BlockedAutomaticCloseListTests(_Fixture, TestCase):
    """115.18: the list of open tickets an automatic close left open."""

    def setUp(self):
        self.make_world()
        self.url = reverse('service_intelligence:quality_blocked')
        _policy('root_cause_documented')

    def _block(self, ticket, source='followup'):
        from psa.closeout import automatic_close_problems
        return automatic_close_problems(ticket, source=source, summary=LONG_SUMMARY)

    def _rows(self, user):
        r = self.login(user).get(self.url)
        self.assertEqual(r.status_code, 200)
        return [(row['ticket'].ticket_number, row['source']) for row in r.context['rows']]

    def test_lists_blocked_open_tickets_in_scope_only(self):
        other = self._ticket(self.other_org, subject='Elsewhere')
        self.assertTrue(self._block(self.ticket))
        self._block(self.ticket, source='alert_recovery')
        self._block(other)
        rows = self._rows(self.tech)
        self.assertEqual(sorted(rows), sorted([(self.ticket.ticket_number, 'customer follow-up auto-close'),
                                               (self.ticket.ticket_number, 'monitoring alert recovery')]))
        r = self.login(self.tech).get(self.url)
        self.assertContains(r, 'Root cause')
        self.assertNotContains(r, other.ticket_number)

    def test_closed_or_reopened_tickets_drop_off(self):
        self._block(self.ticket)
        self.assertEqual(len(self._rows(self.tech)), 1)
        AuditLog.objects.filter(extra_data__event='automatic_close_blocked').update(
            timestamp=timezone.now() - timedelta(minutes=5))
        TicketClosureRecord.objects.update_or_create(
            ticket=self.ticket, defaults={'cycle_started_at': timezone.now() - timedelta(minutes=1)})
        self.assertEqual(self._rows(self.tech), [])
        self._block(self.ticket)  # blocked again in the new cycle
        self.assertEqual(len(self._rows(self.tech)), 1)
        if self.closed is not None:
            self.ticket.status = self.closed
            self.ticket.save(update_fields=['status'])
            self.assertEqual(self._rows(self.tech), [])

    def test_customer_users_are_refused(self):
        customer = User.objects.create_user('qi_cust', 'c@x.com', 'pw')
        Membership.objects.create(user=customer, organization=self.org, role=Role.READONLY, is_active=True)
        self.assertEqual(self.login(customer).get(self.url).status_code, 403)
