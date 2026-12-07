"""Field Service Intelligence (115.9): onsite visit preparation from a
dispatch appointment, the visit sheet, phone photo evidence, stale offline
changes, checklist progress on the dispatch board, the panel section and
accessibility. No AI."""
import re
from collections import Counter
from datetime import datetime, timedelta, timezone as dt_timezone

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import Client, RequestFactory, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role
from assets.models import Contact
from audit.models import AuditLog
from core.a11y_lint import check_html, summarize
from core.models import Organization
from locations.models import Location
from psa.models import (Queue, Ticket, TicketAppointment, TicketAttachment, TicketChecklistItem, TicketPriority,
                        TicketStatus, TicketType)
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_global, _make_msp_tech, _setup_seed
from service_intelligence import field, field_panel
from service_intelligence import workflows as wf
from service_intelligence.models import ChecklistTemplate, ChecklistTemplateStep, VisitPreparation
from vault.models import Password

JPEG = b'\xff\xd8\xff\xe0\x00\x10JFIF\x00' + b'\x00' * 64 + b'\xff\xd9'
JSON = {'HTTP_ACCEPT': 'application/json', 'HTTP_X_REQUESTED_WITH': 'XMLHttpRequest'}

ONSITE_STEPS = [
    # (key, title, phase, requires_evidence, requires_ack, after)
    ('review', 'Review site notes', 'pre', False, False, None),
    ('pack', 'Pack the replacement switch', 'pre', False, False, 'review'),
    ('arrive', 'Check in with the site contact', 'onsite', False, False, None),
    ('photo', 'Photo of the rack after the work', 'onsite', True, False, 'arrive'),
    ('verify', 'Customer confirms the network works', 'onsite', False, True, 'photo'),
    ('writeup', 'Write up the visit', 'post', False, False, None),
]


class _Base(TestCase):

    def setUp(self):
        _setup_seed()
        _enable_psa_global()
        self.org = Organization.objects.create(name='Acme Field', slug='acme-sifield')
        self.other_org = Organization.objects.create(name='Other Field', slug='other-sifield')
        self.tech = self._tech('tech_sifield')
        self.admin = User.objects.create_superuser('admin_sifield', 'admin@msp.test', 'pw')
        self.site = Location.objects.create(organization=self.org, name='Head office', street_address='1 Main St',
                                            city='Springfield', postal_code='12345', phone='555-0100')
        self.contact = Contact.objects.create(organization=self.org, first_name='Dana', last_name='Site',
                                              phone='555-0199', email='dana@acme.test')
        self.ticket = self._ticket(self.org, site=self.site, contact=self.contact)
        self.appt = self._appt(self.ticket)
        self.template = self.onsite_template()

    def scoped_tech(self, username):
        """An MSP technician whose client scope is the other customer only."""
        from core.tests._r681_fixture import staff
        user = staff(username, 'tech_l2')
        user.profile.client_scope = 'selected'
        user.profile.save()
        user.profile.scope_organizations.add(self.other_org)
        return user

    def l2_tech(self, username):
        """An L2 technician: works tickets, does not administer templates."""
        from core.tests._r681_fixture import staff
        user = staff(username, 'tech_l2')
        self.assertTrue(wf.can_work_ticket(user, self.ticket))
        self.assertFalse(wf.can_manage_templates(user))
        return user

    def _tech(self, username, org=None):
        user = _make_msp_tech(User.objects.create_user(username, password='pw', email=f'{username}@msp.test'))
        Membership.objects.create(user=user, organization=org or self.org, role=Role.OWNER, is_active=True)
        return user

    def _ticket(self, org, **kw):
        return Ticket.objects.create(
            organization=org, subject='Switch failed in the comms room', description='x',
            queue=Queue.objects.first(), priority=TicketPriority.objects.first(),
            ticket_type=TicketType.objects.first(), status=TicketStatus.objects.get(slug='new'), **kw)

    def _appt(self, ticket, mode='onsite', start=None, tech=None, **kw):
        start = start or timezone.now() + timedelta(days=1)
        return TicketAppointment.objects.create(organization=ticket.organization, ticket=ticket,
                                                technician=tech or self.tech, start=start,
                                                end=start + timedelta(hours=2), mode=mode,
                                                site=self.site if mode == 'onsite' else None, **kw)

    def onsite_template(self, name='Switch replacement visit', category='onsite', approve=True):
        t = ChecklistTemplate.objects.create(name=name, category=category, created_by=self.admin)
        made = {}
        for n, (key, title, phase, ev, ack, after) in enumerate(ONSITE_STEPS, 1):
            made[key] = ChecklistTemplateStep.objects.create(
                template=t, order=n, title=title, phase=phase, requires_evidence=ev, requires_customer_ack=ack,
                depends_on=made.get(after))
        if approve:
            wf.approve_template(t, user=self.admin)
            wf.set_template_active(t, True, user=self.admin)
            t.refresh_from_db()
        return t

    def prepare(self, user=None, appointment=None, template='default'):
        tpl = self.template if template == 'default' else template
        return field.prepare_visit(self.ticket, appointment or self.appt, tpl, user=user or self.tech)

    def client_for(self, user, org=None):
        c = Client()
        c.force_login(user)
        s = c.session
        s['current_organization_id'] = (org or self.org).id
        s['2fa_prompted'] = True
        s.save()
        return c

    def url(self, name, *args):
        return reverse(f'service_intelligence:{name}', args=args)

    def assert_a11y(self, response):
        self.assertEqual(response.status_code, 200)
        found = check_html(response.content.decode())
        self.assertEqual(found, [], summarize(found))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PrepareTests(_Base):

    def test_prepare_applies_onsite_template_with_phases(self):
        prep, added = self.prepare()
        self.assertEqual(prep.appointment, self.appt)
        self.assertEqual(prep.template_version, self.template.version)
        self.assertEqual(prep.site_contact, self.contact)
        self.assertEqual(len(added), len(ONSITE_STEPS))
        phases = dict(self.ticket.checklist_items.values_list('label', 'phase'))
        self.assertEqual(phases['Review site notes'], 'pre')
        self.assertEqual(phases['Customer confirms the network works'], 'onsite')
        self.assertEqual(phases['Write up the visit'], 'post')
        self.assertTrue(AuditLog.objects.filter(object_type='service_intelligence.VisitPreparation',
                                                object_id=prep.pk).exists())
        # Preparing again returns the same preparation and adds nothing.
        again, added2 = self.prepare()
        self.assertEqual((again.pk, added2), (prep.pk, []))
        self.assertEqual(self.ticket.checklist_items.count(), len(ONSITE_STEPS))

    def test_template_already_on_the_ticket_is_not_applied_twice(self):
        wf.apply_template(self.ticket, self.template, user=self.tech)
        second = self._appt(self.ticket, start=timezone.now() + timedelta(days=3))
        prep, added = self.prepare(appointment=second)
        self.assertEqual(added, [])
        self.assertEqual(self.ticket.checklist_items.count(), len(ONSITE_STEPS))
        self.assertEqual(prep.template, self.template)

    def test_only_onsite_appointments(self):
        remote = self._appt(self.ticket, mode='remote')
        with self.assertRaisesMessage(wf.WorkflowRuleError, 'Only an onsite appointment'):
            self.prepare(appointment=remote)
        cancelled = self._appt(self.ticket, status=TicketAppointment.STATUS_CANCELLED)
        with self.assertRaisesMessage(wf.WorkflowRuleError, 'returned to the queue'):
            self.prepare(appointment=cancelled)
        other = self._appt(self._ticket(self.org))
        with self.assertRaisesMessage(wf.WorkflowRuleError, 'not on this ticket'):
            self.prepare(appointment=other)

    def test_only_onsite_templates(self):
        network = self.onsite_template(name='Network', category='network')
        self.assertNotIn(network, list(field.onsite_templates(self.tech)))
        with self.assertRaisesMessage(wf.WorkflowRuleError, 'approved onsite template'):
            self.prepare(template=network)
        r = self.client_for(self.tech).post(self.url('visit_prepare', self.ticket.ticket_number, self.appt.pk),
                                            {'template': network.pk})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(VisitPreparation.objects.exists())
        self.assertFalse(self.ticket.checklist_items.exists())

    def test_example_drafts_only_for_template_administrators(self):
        example = ChecklistTemplate.objects.get(name='Example: Onsite visit', is_example=True)
        self.assertEqual(example.status, 'draft')
        # The seeded example got its visit phases from migration 0005.
        self.assertEqual(set(example.steps.values_list('phase', flat=True)), {'pre', 'onsite', 'post'})
        l2 = self.l2_tech('l2_sifield')
        self.assertNotIn(example, list(field.onsite_templates(l2)))
        self.assertIn(self.template, list(field.onsite_templates(l2)))
        with self.assertRaisesMessage(wf.WorkflowRuleError, 'approved onsite template'):
            self.prepare(user=l2, template=example)
        with self.assertRaisesMessage(wf.WorkflowRuleError, 'approved, active template'):
            wf.apply_template(self.ticket, example, user=l2, allow_example=True)
        r = self.client_for(l2).post(self.url('visit_prepare', self.ticket.ticket_number, self.appt.pk),
                                     {'template': example.pk})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(VisitPreparation.objects.exists())
        self.assertIn(example, list(field.onsite_templates(self.admin)))
        prep, added = self.prepare(user=self.admin, template=example)
        self.assertEqual(len(added), example.steps.count())
        self.assertEqual(prep.template, example)

    def test_prepare_page_permission_and_customer_boundary(self):
        url = self.url('visit_prepare', self.ticket.ticket_number, self.appt.pk)
        # A technician of another customer does not see the ticket at all.
        outsider = self.scoped_tech('outsider_sifield')
        self.assertEqual(self.client_for(outsider, self.other_org).get(url).status_code, 404)
        self.assertEqual(self.client_for(outsider, self.other_org).post(
            url, {'template': self.template.pk}).status_code, 404)
        # A customer user is refused.
        customer = User.objects.create_user('cust_sifield', 'c@acme.test', 'pw')
        Membership.objects.create(user=customer, organization=self.org, role=Role.ADMIN, is_active=True)
        self.assertIn(self.client_for(customer).get(url).status_code, (403, 404))
        # A technician with read-only access to the customer can't prepare.
        reader = _make_msp_tech(User.objects.create_user('reader_sifield', password='pw'))
        Membership.objects.create(user=reader, organization=self.org, role=Role.READONLY, is_active=True)
        self.assertFalse(field.can_prepare(reader, self.ticket))
        self.assertEqual(self.client_for(reader).post(url, {'template': self.template.pk}).status_code, 403)
        self.assertFalse(VisitPreparation.objects.exists())
        # An appointment of another ticket is not found through this ticket.
        other_ticket = self._ticket(self.org)
        other_appt = self._appt(other_ticket)
        r = self.client_for(self.tech).get(self.url('visit_prepare', self.ticket.ticket_number, other_appt.pk))
        self.assertEqual(r.status_code, 404)
        # The technician who may work the ticket prepares it and lands on the edit page.
        r = self.client_for(self.tech).post(url, {'template': self.template.pk})
        prep = VisitPreparation.objects.get()
        self.assertRedirects(r, self.url('visit_edit', self.ticket.ticket_number, prep.pk),
                             fetch_redirect_response=False)

    def test_preparation_refuses_credentials_and_foreign_links(self):
        prep, _ = self.prepare()
        base = dict(user=self.tech, expected_version=prep.version)
        with self.assertRaisesMessage(wf.WorkflowRuleError, 'link the vault entry'):
            field.update_preparation(prep, access_requirements='Alarm panel password: hunter22', **base)
        foreign = Password.objects.create(organization=self.other_org, title='Other alarm')
        with self.assertRaisesMessage(wf.WorkflowRuleError, 'not available'):
            field.update_preparation(prep, access_entry_ids=[foreign.pk], **base)
        foreign_contact = Contact.objects.create(organization=self.other_org, first_name='X', last_name='Y')
        with self.assertRaisesMessage(wf.WorkflowRuleError, "customer's contacts"):
            field.update_preparation(prep, site_contact_id=foreign_contact.pk, **base)
        prep.refresh_from_db()
        self.assertEqual(prep.version, 1)
        field.update_preparation(prep, access_requirements='Badge at reception; ask for Dana.',
                                 tools='Crimper\nLaptop', parts=[{'description': '24-port switch', 'quantity': 1}],
                                 **base)
        prep.refresh_from_db()
        self.assertEqual(prep.version, 2)
        self.assertEqual(prep.tool_lines, ['Crimper', 'Laptop'])
        self.assertEqual([p.description for p in prep.parts.all()], ['24-port switch'])
        # A save from the older copy is refused.
        with self.assertRaises(field.StaleChange):
            field.update_preparation(prep, tools='Nothing', **base)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SheetTests(_Base):

    def setUp(self):
        super().setUp()
        self.prep, _ = self.prepare()
        self.vault = Password.objects.create(organization=self.org, title='Comms room door code',
                                             username='frontdesk-user-xyz')
        self.vault.set_password('Secr3t-Door-4411')
        self.vault.save()
        field.update_preparation(self.prep, user=self.tech, expected_version=1,
                                 access_requirements='Badge at reception.', access_entry_ids=[self.vault.pk],
                                 tools='Crimper', parts=[{'description': 'Replacement switch', 'quantity': 1}])
        self.sheet_url = self.url('visit_sheet', self.ticket.ticket_number, self.prep.pk)

    def test_sheet_groups_steps_by_phase_and_never_shows_credentials(self):
        r = self.client_for(self.tech).get(self.sheet_url)
        self.assert_a11y(r)
        html = r.content.decode()
        positions = [html.index(h) for h in ('Before the visit', 'On site', 'After the visit')]
        self.assertEqual(positions, sorted(positions))
        self.assertLess(html.index('Pack the replacement switch'), html.index('Check in with the site contact'))
        self.assertLess(html.index('Customer confirms the network works'), html.index('Write up the visit'))
        for text in ('Head office', '1 Main St', 'Dana Site', 'tel:555-0199', 'Badge at reception.', 'Crimper',
                     'Replacement switch'):
            self.assertIn(text, html)
        # The vault entry is a link to the vault — no username, password or secret on the sheet.
        self.assertIn(reverse('vault:password_detail', args=[self.vault.pk]), html)
        self.assertIn('Comms room door code', html)
        self.assertNotIn('frontdesk-user-xyz', html)
        self.assertNotIn('Secr3t-Door-4411', html)
        self.assertNotIn(self.vault.encrypted_password, html)

    def test_vault_link_hidden_without_vault_permission(self):
        Password.objects.filter(pk=self.vault.pk).update(organization=self.other_org)
        html = self.client_for(self.tech).get(self.sheet_url).content.decode()
        self.assertNotIn('Comms room door code', html)
        self.assertNotIn(reverse('vault:password_detail', args=[self.vault.pk]), html)

    def test_arrival_in_the_technicians_time_zone(self):
        profile = self.tech.profile
        profile.timezone = 'America/New_York'
        profile.save()
        start = datetime(2030, 1, 9, 15, 0, tzinfo=dt_timezone.utc)
        TicketAppointment.objects.filter(pk=self.appt.pk).update(start=start, end=start + timedelta(hours=1))
        html = self.client_for(self.admin).get(self.sheet_url).content.decode()
        self.assertIn('10:00', html)
        self.assertIn('America/New_York', html)
        self.appt.refresh_from_db()
        self.assertEqual(field.arrival(self.appt)['start'].hour, 10)

    def test_step_completion_and_closed_rules_from_the_sheet(self):
        item = self.ticket.checklist_items.get(label='Review site notes')
        c = self.client_for(self.tech)
        url = self.url('visit_step', self.ticket.ticket_number, self.prep.pk, item.pk)
        r = c.post(url, {'action': 'done', 'expected': field.step_token(item)}, **JSON)
        self.assertEqual(r.status_code, 200, r.content)
        body = r.json()
        self.assertTrue(body['ok'])
        self.assertEqual(body['item']['status'], 'done')
        item.refresh_from_db()
        self.assertEqual(body['tokens'][str(item.pk)], field.step_token(item))
        self.assertEqual(body['progress']['done'], 1)
        # Dependency rule from the step engine still applies.
        photo = self.ticket.checklist_items.get(label='Photo of the rack after the work')
        r = c.post(self.url('visit_step', self.ticket.ticket_number, self.prep.pk, photo.pk),
                   {'action': 'done', 'expected': field.step_token(photo)}, **JSON)
        self.assertEqual(r.status_code, 400)
        self.assertIn('first', r.json()['message'])
        # Without JSON: back to the sheet with a message.
        pack = self.ticket.checklist_items.get(label='Pack the replacement switch')
        r = c.post(self.url('visit_step', self.ticket.ticket_number, self.prep.pk, pack.pk), {'action': 'done'})
        self.assertRedirects(r, self.sheet_url + f'#step-{pack.pk}', fetch_redirect_response=False)

    def test_stale_offline_update_is_refused(self):
        item = self.ticket.checklist_items.get(label='Review site notes')
        token = field.step_token(item)          # what the phone saw
        other = self._tech('other_sifield')
        wf.set_step_status(item, 'skipped', user=other, reason='Already reviewed by the dispatcher')
        r = self.client_for(self.tech).post(self.url('visit_step', self.ticket.ticket_number, self.prep.pk, item.pk),
                                            {'action': 'reopen', 'expected': token}, **JSON)
        self.assertEqual(r.status_code, 409)
        self.assertTrue(r.json()['conflict'])
        self.assertIn('changed by someone else', r.json()['message'])
        item.refresh_from_db()
        self.assertEqual(item.status, 'skipped')
        self.assertEqual(r.json()['item']['token'], field.step_token(item))

    def test_offline_replay_keeps_permission_checks(self):
        item = self.ticket.checklist_items.get(label='Review site notes')
        url = self.url('visit_step', self.ticket.ticket_number, self.prep.pk, item.pk)
        reader = _make_msp_tech(User.objects.create_user('reader2_sifield', password='pw'))
        Membership.objects.create(user=reader, organization=self.org, role=Role.READONLY, is_active=True)
        r = self.client_for(reader).post(url, {'action': 'done', 'expected': field.step_token(item)}, **JSON)
        self.assertEqual(r.status_code, 403)
        outsider = self.scoped_tech('outsider2_sifield')
        r = self.client_for(outsider, self.other_org).post(url, {'action': 'done'}, **JSON)
        self.assertEqual(r.status_code, 404)
        item.refresh_from_db()
        self.assertEqual(item.status, 'pending')

    def test_photo_upload_from_the_sheet_becomes_step_evidence(self):
        html = self.client_for(self.tech).get(self.sheet_url).content.decode()
        photo_item = self.ticket.checklist_items.get(label='Photo of the rack after the work')
        form = re.search(r'<form[^>]*data-photo-form.*?</form>', html, re.S).group(0)
        self.assertIn(f'action="{reverse("psa:ticket_attach", args=[self.ticket.ticket_number])}"', form)
        self.assertIn('capture="environment"', form)
        self.assertIn(f'name="evidence_for" value="{photo_item.pk}"', form)
        self.assertIn('js/visit_sheet', html)
        upload = SimpleUploadedFile('rack.jpg', JPEG, content_type='image/jpeg')
        r = self.client_for(self.tech).post(reverse('psa:ticket_attach', args=[self.ticket.ticket_number]), {
            'file': upload, 'is_internal': '1', 'evidence_for': photo_item.pk,
            'next': self.sheet_url + f'#step-{photo_item.pk}'})
        self.assertRedirects(r, self.sheet_url + f'#step-{photo_item.pk}', fetch_redirect_response=False)
        att = TicketAttachment.objects.get(ticket=self.ticket)
        photo_item.refresh_from_db()
        self.assertEqual(photo_item.evidence_attachment, att)
        # Another site is never a return target.
        upload = SimpleUploadedFile('rack2.jpg', JPEG, content_type='image/jpeg')
        r = self.client_for(self.tech).post(reverse('psa:ticket_attach', args=[self.ticket.ticket_number]), {
            'file': upload, 'next': 'https://evil.example/x'})
        self.assertRedirects(r, reverse('psa:ticket_detail', args=[self.ticket.ticket_number]),
                             fetch_redirect_response=False)
        upload = SimpleUploadedFile('rack3.jpg', JPEG, content_type='image/jpeg')
        r = self.client_for(self.tech).post(reverse('psa:ticket_attach', args=[self.ticket.ticket_number]), {
            'file': upload, 'next': '//evil.example/x'})
        self.assertRedirects(r, reverse('psa:ticket_detail', args=[self.ticket.ticket_number]),
                             fetch_redirect_response=False)

    def test_pages_are_accessible(self):
        c = self.client_for(self.tech)
        self.assert_a11y(c.get(self.url('visit_edit', self.ticket.ticket_number, self.prep.pk)))
        second = self._appt(self.ticket, start=timezone.now() + timedelta(days=4))
        self.assert_a11y(c.get(self.url('visit_prepare', self.ticket.ticket_number, second.pk)))
        self.assert_a11y(self.client_for(self.admin).get(
            self.url('visit_prepare', self.ticket.ticket_number, second.pk)))

    def test_edit_page_saves_and_refuses_stale_copy(self):
        c = self.client_for(self.tech)
        url = self.url('visit_edit', self.ticket.ticket_number, self.prep.pk)
        self.prep.refresh_from_db()
        data = {'version': self.prep.version, 'site_contact': self.contact.pk, 'access_requirements': 'Ring the bell',
                'tools': 'Ladder', 'notes': '', 'access_entries': [self.vault.pk], 'part_count': '2',
                'part-0-description': 'Patch cables', 'part-0-quantity': '4', 'part-1-description': '',
                'part-1-quantity': '1'}
        r = c.post(url, data)
        self.assertRedirects(r, self.sheet_url, fetch_redirect_response=False)
        self.prep.refresh_from_db()
        self.assertEqual((self.prep.access_requirements, self.prep.tools), ('Ring the bell', 'Ladder'))
        self.assertEqual([(p.description, p.quantity) for p in self.prep.parts.all()], [('Patch cables', 4)])
        data['tools'] = 'Overwritten'
        r = c.post(url, data)   # same (now old) version
        self.assertEqual(r.status_code, 302)
        self.prep.refresh_from_db()
        self.assertEqual(self.prep.tools, 'Ladder')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DispatchProgressTests(_Base):

    def _board(self, client):
        day = timezone.localdate(self.appt.start)
        return client.get(reverse('psa:dispatch_board'), {'view': 'twoweeks', 'date': day.isoformat()})

    def _measured(self, client):
        """(response, queries) of the cheaper of two visits: fixed-lifetime caches
        (navigation decisions, recent-page stamp) may refill once in between —
        the same rule as core.tests.test_page_budgets.warm_count."""
        out = []
        for _ in range(2):
            with CaptureQueriesContext(connection) as ctx:
                r = self._board(client)
            out.append((r, [q['sql'] for q in ctx.captured_queries]))
        return min(out, key=lambda x: len(x[1]))

    def _with_steps(self, n_done, n_total):
        t = self._ticket(self.org, assigned_to=self.tech)
        a = self._appt(t, start=self.appt.start + timedelta(hours=3 * (TicketAppointment.objects.count())))
        for i in range(n_total):
            TicketChecklistItem.objects.create(ticket=t, label=f'S{i}', is_completed=i < n_done)
        return t, a

    def test_progress_on_cards_and_quick_view_with_constant_queries(self):
        c = self.client_for(self.admin)
        prep, _ = self.prepare()
        item = self.ticket.checklist_items.get(label='Review site notes')
        wf.set_step_status(item, 'done', user=self.tech)
        self._with_steps(0, 3)
        self._board(c)  # warm caches
        r, a = self._measured(c)
        html = r.content.decode()
        self.assertIn(f'1/{len(ONSITE_STEPS)}</span>', html)
        self.assertIn('0/3</span>', html)
        data = r.context['board_json']
        self.assertEqual(data['appointments'][self.appt.pk]['steps'], [1, len(ONSITE_STEPS)])
        self.assertEqual(data['appointments'][self.appt.pk]['prep'], prep.pk)
        self.assertIn('visit_prepare', data['urls'])
        for done, total in ((2, 2), (1, 4), (3, 5)):
            self._with_steps(done, total)
        r, b = self._measured(c)
        html = r.content.decode()
        for text in ('0/3</span>', '2/2</span>', '1/4</span>', '3/5</span>'):
            self.assertIn(text, html)
        # Board reads only: per-request stamps and cache refills (sessions, recent
        # pages, navigation decisions, savepoints of their writes) don't grow with cards.
        def reads(queries):
            return Counter(re.sub(r"IN \([^)]*\)", 'IN (?)', re.sub(r"'[^']*'|\b\d+\b", '?', q))[:300]
                           for q in queries
                           if q.startswith('SELECT') and ('"psa_' in q or '"si_' in q))
        ra, rb = reads(a), reads(b)
        self.assertEqual(ra, rb, f'board reads grew with the cards: {rb - ra}')

    def test_not_applicable_and_awaiting_steps_are_not_counted(self):
        t, a = self._with_steps(1, 2)
        TicketChecklistItem.objects.create(ticket=t, label='NA', status='not_applicable', is_completed=True)
        TicketChecklistItem.objects.create(ticket=t, label='Waiting', awaiting_branch=True)
        r = self._board(self.client_for(self.admin))
        self.assertEqual(r.context['board_json']['appointments'][a.pk]['steps'], [1, 2])

    def test_no_badge_without_steps(self):
        r = self._board(self.client_for(self.admin))
        self.assertEqual(r.context['board_json']['appointments'][self.appt.pk]['steps'], [0, 0])
        self.assertNotIn('dc-steps', r.content.decode())

    def test_checklist_change_is_seen_by_board_polling(self):
        c = self.client_for(self.admin)
        since = (timezone.now() + timedelta(seconds=1)).isoformat()
        item = TicketChecklistItem.objects.create(ticket=self.ticket, label='x')
        TicketChecklistItem.objects.filter(pk=item.pk).update(updated_at=timezone.now() + timedelta(seconds=5))
        r = c.get(reverse('psa:dispatch_changes'), {'since': since})
        self.assertTrue(r.json()['changed'])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PanelTests(_Base):

    def _request(self, user):
        request = RequestFactory().get('/')
        request.user = user
        return request

    def _fresh(self):
        return Ticket.objects.get(pk=self.ticket.pk)

    def test_visible_to_staff_only_without_queries(self):
        ticket = self._fresh()
        request = self._request(self.tech)
        self.tech.profile  # loaded, as on a real request
        with CaptureQueriesContext(connection) as ctx:
            self.assertTrue(field_panel.visible(request, ticket))
        self.assertEqual(len(ctx), 0, [q['sql'] for q in ctx])
        customer = User.objects.create_user('cust2_sifield', 'c2@acme.test', 'pw')
        Membership.objects.create(user=customer, organization=self.org, role=Role.ADMIN, is_active=True)
        self.assertFalse(field_panel.visible(self._request(customer), self._fresh()))
        self.assertEqual(field_panel.panel_context(self._request(customer), self._fresh(), {}), {'si_field': None})

    def test_context_lists_onsite_appointments_in_one_query(self):
        ticket = self._fresh()
        request = self._request(self.tech)
        self.tech.profile
        with CaptureQueriesContext(connection) as ctx:
            context = field_panel.panel_context(request, ticket, {'is_msp_staff': True})['si_field']
        self.assertLessEqual(len(ctx), 1, [q['sql'] for q in ctx])
        self.assertEqual(len(context['rows']), 1)
        self.assertIn(f'/visit/prepare/{self.appt.pk}/', context['rows'][0]['prepare_url'])
        html = render_to_string('service_intelligence/_panel_field.html', {'si_field': context})
        self.assertIn(context['rows'][0]['prepare_url'], html)
        self.assertIn('Prepare visit', html)

    def test_no_visit_planned_without_onsite_appointment(self):
        TicketAppointment.objects.filter(pk=self.appt.pk).update(mode='remote')
        ctx = field_panel.panel_context(self._request(self.tech), self._fresh(), {})['si_field']
        self.assertEqual(ctx['rows'], [])
        self.assertIn('No onsite visit planned',
                      render_to_string('service_intelligence/_panel_field.html', {'si_field': ctx}))
        TicketAppointment.objects.filter(pk=self.appt.pk).update(mode='onsite', status='cancelled')
        self.assertEqual(field_panel.panel_context(self._request(self.tech), self._fresh(), {})['si_field']['rows'],
                         [])

    def test_prepared_visit_stays_listed_and_links_the_sheet(self):
        prep, _ = self.prepare()
        TicketAppointment.objects.filter(pk=self.appt.pk).update(mode='remote')
        row = field_panel.panel_context(self._request(self.tech), self._fresh(), {})['si_field']['rows'][0]
        self.assertEqual(row['prep'], prep)
        self.assertEqual(row['sheet_url'], self.url('visit_sheet', self.ticket.ticket_number, prep.pk))
        self.assertEqual(row['prepare_url'], '')

    def test_section_is_registered(self):
        from service_intelligence.panel import _REGISTRY
        section = _REGISTRY['field']
        self.assertEqual(section.title, 'Visit preparation')
        self.assertTrue(section.visible(self._request(self.tech), self._fresh()))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SheetSiteTests(_Base):
    """116.13 → 115.9: the visit sheet reads the location's Customer 360 site sheet."""

    def setUp(self):
        super().setUp()
        from customer360.models import LocationFacility
        self.prep, _ = self.prepare()
        self.sheet_url = self.url('visit_sheet', self.ticket.ticket_number, self.prep.pk)
        self.facility = LocationFacility.objects.create(
            organization=self.org, location=self.site, building_access='Sign in at the lobby desk.',
            parking='Visitor bays behind the building.', emergency_procedures='Muster point: car park B.')
        self.onsite = Contact.objects.create(organization=self.org, first_name='Riley', last_name='Facilities',
                                             phone='555-0222')
        self.facility.onsite_contacts.add(self.onsite)
        self.code = Password.objects.create(organization=self.org, title='Lockbox code', username='lockbox-user')
        self.code.set_password('Lockbox-9911')
        self.code.save()
        self.facility.access_codes.add(self.code)

    def test_sheet_shows_site_details_and_vault_links_only(self):
        r = self.client_for(self.tech).get(self.sheet_url)
        self.assert_a11y(r)
        html = r.content.decode()
        for text in ('Sign in at the lobby desk.', 'Visitor bays behind the building.', 'Muster point: car park B.',
                     'Riley Facilities', 'tel:555-0222', 'Lockbox code',
                     reverse('customer360:site_sheet', args=[self.org.pk, self.site.pk]),
                     reverse('vault:password_detail', args=[self.code.pk])):
            self.assertIn(text, html)
        self.assertNotIn('Lockbox-9911', html)
        self.assertNotIn('lockbox-user', html)

    def test_no_facility_still_links_the_site_sheet(self):
        self.facility.delete()
        html = self.client_for(self.tech).get(self.sheet_url).content.decode()
        self.assertIn('Nothing recorded for this site yet.', html)
        self.assertIn(reverse('customer360:site_sheet', args=[self.org.pk, self.site.pk]), html)

    def test_location_of_another_customer_is_not_read(self):
        from customer360.sites import visit_summary
        other_site = Location.objects.create(organization=self.other_org, name='Elsewhere')
        request = RequestFactory().get('/')
        request.user = self.admin
        self.assertIsNone(visit_summary(request, self.org, other_site))
        self.assertIsNotNone(visit_summary(request, self.org, self.site))

    def test_customer_user_gets_no_site_summary(self):
        from customer360.sites import visit_summary
        customer = User.objects.create_user('cust_sifield', password='pw')
        Membership.objects.create(user=customer, organization=self.org, role=Role.OWNER, is_active=True)
        request = RequestFactory().get('/')
        request.user = customer
        self.assertIsNone(visit_summary(request, self.org, self.site))
