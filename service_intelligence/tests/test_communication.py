"""Communication Intelligence (roadmap 115.1 reply rules, 115.3 preferences).

Deterministic checks (true and false positives), inheritance and precedence
including mandatory installation rules, every enforcement level on the ticket
page and the mobile API, held replies (never sent until approved), the
audited exception path, internal notes, the no-rules default, the customer
boundary on the preview and preferences, and the accessibility lint.
"""
from __future__ import annotations

import json

from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role
from assets.models import Contact
from audit.models import AuditLog
from core.models import Organization, SystemSetting
from core.tests._r681_fixture import TEST_MIDDLEWARE
from psa.models import Queue, TicketComment, TicketDraft, TicketPriority, TicketType
from psa.tests._base import _make_msp_tech, _setup_seed
from service_intelligence import communication as comm
from service_intelligence.models import (
    CommunicationPreference, CommunicationRule, HeldReply, ReplyCheckRecord,
)
from tech_access.testing import grant, make_ticket


def main(response):
    """The page's own content, without the site header (customer switcher)."""
    html = response.content.decode()
    return html[html.index('<main'):]


def run(key, text, params=None, closing=False):
    checker = comm.CHECKERS[key]
    return checker.run(text, checker.clean_params(params or {}), comm.CheckContext(closing=closing))


class DeterministicCheckTests(SimpleTestCase):

    def test_credential_request(self):
        for text in ('Please send me your password so I can log in.',
                     'Can you tell me the MFA code from your phone?',
                     'Could you give me the code from your authenticator app?',
                     'Let me know your login details and I will sort it out.',
                     "What's your PIN?"):
            self.assertTrue(run('credential_request', text), text)
        for text in ('We will never ask for your password.',
                     'Never send your password to anyone, including us.',
                     'Please reset your password using the link we sent.',
                     'Let me know when you have changed your password.',
                     'Can you share your screen?'):
            self.assertEqual(run('credential_request', text), [], text)

    def test_credential_request_extra_terms(self):
        self.assertEqual(run('credential_request', 'Please send me your badge number.'), [])
        self.assertTrue(run('credential_request', 'Please send me your badge number.',
                            {'values': 'badge number'}))

    def test_secret_in_reply(self):
        for text in ('Your password is Summer2024!', 'PIN: 4821', 'Use key AKIAABCDEFGHIJKLMNOP for it',
                     '-----BEGIN RSA PRIVATE KEY-----\nabc', 'Connect to https://bob:hunter2@host.example/x',
                     'token = ghp_abcdefghijklmnopqrstuvwxyz123456',
                     'Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123456789'):
            self.assertTrue(run('secret_in_reply', text), text)
        for text in ('Your password is the one you chose.', 'The password is expired.',
                     'Passwords must be 12 characters long.', 'Your password is required at sign-in.',
                     'I reset the token cache and it works now.'):
            self.assertEqual(run('secret_in_reply', text), [], text)

    def test_secret_finding_never_quotes_the_secret(self):
        message = run('secret_in_reply', 'Your password is Summer2024!')[0]
        self.assertNotIn('Summer2024', message)

    def test_missing_next_steps(self):
        self.assertTrue(run('missing_next_steps', 'Fixed the printer.'))
        for text in ('Fixed it. I will check again tomorrow.', 'Done.\n1. Restart\n2. Test it',
                     'Did that help?', 'Please restart the PC and let me know.'):
            self.assertEqual(run('missing_next_steps', text), [], text)
        self.assertEqual(run('missing_next_steps', 'Fixed the printer.', closing=True), [])
        self.assertEqual(run('missing_next_steps', 'Fixed the printer.', {'words': 10}), [])

    def test_length_limits(self):
        self.assertTrue(run('too_long', 'word ' * 11, {'words': 10}))
        self.assertEqual(run('too_long', 'word ' * 10, {'words': 10}), [])
        self.assertTrue(run('too_short', 'Done.', {'words': 3}))
        self.assertEqual(run('too_short', 'It is done now.', {'words': 3}), [])

    def test_banned_phrase(self):
        found = run('banned_phrase', 'As per my last email, see above.',
                    {'values': 'as per my last email => as mentioned earlier\nobviously'})
        self.assertEqual(len(found), 1)
        self.assertIn('as mentioned earlier', found[0])
        self.assertEqual(run('banned_phrase', 'Not obviousness.', {'values': 'obvious'}), [])

    def test_unexplained_acronyms(self):
        params = {'values': 'DNS = Domain Name System\nMFA'}
        self.assertEqual(len(run('unexplained_acronyms', 'Your DNS and MFA were wrong.', params)), 2)
        self.assertEqual(run('unexplained_acronyms',
                             'The Domain Name System (DNS) was wrong. MFA (two-step sign-in) is on.', params), [])
        self.assertEqual(run('unexplained_acronyms', 'Nothing here, dns lowercase.', params), [])

    def test_parameters_are_validated(self):
        with self.assertRaises(ValueError):
            comm.CHECKERS['too_long'].clean_params({'words': 'many'})
        with self.assertRaises(ValueError):
            comm.CHECKERS['banned_phrase'].clean_params({'values': ''})

    def test_findings_are_concerns_not_judgments(self):
        texts = (run('credential_request', 'Send me your password')
                 + run('missing_next_steps', 'Fixed.') + run('too_short', 'ok', {'words': 5}))
        for msg in texts:
            self.assertRegex(msg, r'\bmay\b')
            for word in ('rude', 'lazy', 'attitude', 'unprofessional'):
                self.assertNotIn(word, msg.lower())

    def test_decide_order(self):
        F = lambda level: comm.Finding(1, 'x', 'x', level, 'm', 's')  # noqa: E731
        self.assertEqual(comm.decide([]), 'clean')
        self.assertEqual(comm.decide([F('info'), F('warn')]), 'sent')
        self.assertEqual(comm.decide([F('acknowledge')]), 'needs_ack')
        self.assertEqual(comm.decide([F('acknowledge')], acknowledged=True), 'acknowledged')
        self.assertEqual(comm.decide([F('supervisor_approval'), F('correct')]), 'blocked')
        self.assertEqual(comm.decide([F('supervisor_approval'), F('acknowledge')]), 'held')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class Base(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.save()
        cls.org = Organization.objects.create(name='Acme Dental', slug='acme-si')
        cls.other = Organization.objects.create(name='Bravo Law', slug='bravo-si')
        cls.contact = Contact.objects.create(organization=cls.org, first_name='Cara', last_name='Contact',
                                             email='cara@acme.test')
        cls.tech = cls._tech('si_tech')
        cls.peer = cls._tech('si_peer')
        cls.admin = _make_msp_tech(User.objects.create_superuser('si_admin', 'adm@x.test', 'pw'))
        cls.ticket = make_ticket(cls.org, assigned_to=cls.tech, contact=cls.contact,
                                 requester_email='cara@acme.test', client_can_view=True)

    @classmethod
    def _tech(cls, name, orgs=None):
        user = _make_msp_tech(User.objects.create_user(name, f'{name}@msp.test', 'pw'))
        for org in orgs or [cls.org]:
            Membership.objects.create(user=user, organization=org, role=Role.OWNER, is_active=True)
        return user

    def rule(self, key, level, scope='installation', params=None, **kw):
        r = CommunicationRule(name=f'{key} {scope}', rule_key=key, level=level, scope=scope,
                              parameters=params or {}, **kw)
        r.full_clean()
        r.save()
        return r

    def login(self, user):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.pk
        s.save()
        return c


class InheritanceTests(Base):

    def keys(self, user=None, ticket=None):
        return {(er.rule.rule_key, er.rule.level) for er in comm.effective_rules(ticket or self.ticket,
                                                                                    user or self.tech)}

    def test_no_rules_by_default(self):
        self.assertEqual(comm.effective_rules(self.ticket, self.tech), [])

    def test_most_specific_scope_wins(self):
        self.rule('too_long', 'info', params={'words': 300})
        self.assertEqual(self.keys(), {('too_long', 'info')})
        self.rule('too_long', 'warn', scope='queue', queue=self.ticket.queue, params={'words': 200})
        self.assertEqual(self.keys(), {('too_long', 'warn')})
        self.rule('too_long', 'acknowledge', scope='technician', technician=self.tech, params={'words': 100})
        self.assertEqual(self.keys(), {('too_long', 'acknowledge')})
        self.rule('too_long', 'correct', scope='customer', organization=self.org, params={'words': 150})
        self.assertEqual(self.keys(), {('too_long', 'correct')})
        self.rule('too_long', 'info', scope='contact', contact=self.contact, params={'words': 50})
        self.assertEqual(self.keys(), {('too_long', 'info')})
        # Another technician is unaffected by the technician rule.
        other_ticket = make_ticket(self.other)
        self.assertEqual(self.keys(user=self.peer, ticket=other_ticket), {('too_long', 'warn')})

    def test_more_specific_rule_can_switch_off(self):
        self.rule('too_short', 'warn')
        self.rule('too_short', 'disabled', scope='customer', organization=self.org)
        self.assertEqual(self.keys(), set())

    def test_mandatory_installation_rule_cannot_be_relaxed(self):
        self.rule('secret_in_reply', 'correct', mandatory=True)
        self.rule('secret_in_reply', 'disabled', scope='customer', organization=self.org)
        self.rule('secret_in_reply', 'info', scope='contact', contact=self.contact)
        self.assertIn(('secret_in_reply', 'correct'), self.keys())
        findings = comm.check_reply(self.ticket, self.tech, 'Your password is Summer2024!')
        self.assertEqual(comm.decide(findings), 'blocked')
        sources = [er.source for er in comm.effective_rules(self.ticket, self.tech)]
        self.assertTrue(any('mandatory' in s for s in sources))

    def test_mandatory_only_at_installation_scope(self):
        with self.assertRaises(ValidationError):
            self.rule('too_long', 'warn', scope='customer', organization=self.org, mandatory=True,
                      params={'words': 10})

    def test_scope_needs_its_target_only(self):
        with self.assertRaises(ValidationError):
            self.rule('too_long', 'warn', scope='customer', params={'words': 10})
        with self.assertRaises(ValidationError):
            self.rule('too_long', 'warn', scope='customer', organization=self.org, technician=self.tech,
                      params={'words': 10})

    def test_role_priority_and_category_scopes(self):
        from accounts.models import RoleTemplate
        role = RoleTemplate.objects.filter(organization__isnull=True).first()
        profile = self.tech.profile
        profile.global_role_template = role
        profile.save()
        self.rule('too_short', 'info', scope='priority', priority=self.ticket.priority)
        self.rule('banned_phrase', 'warn', scope='ticket_type', ticket_type=self.ticket.ticket_type,
                  params={'values': 'asap'})
        self.rule('too_long', 'warn', scope='role', role=role, params={'words': 5})
        tech = User.objects.get(pk=self.tech.pk)
        self.assertEqual({k for k, _l in self.keys(user=tech)}, {'too_short', 'banned_phrase', 'too_long'})
        self.assertEqual({k for k, _l in self.keys(user=self.peer)}, {'too_short', 'banned_phrase'})

    def test_explain_shows_overridden_rules_and_sources(self):
        base = self.rule('too_long', 'warn', params={'words': 300})
        self.rule('too_long', 'info', scope='customer', organization=self.org, params={'words': 100})
        out = comm.explain_rules(comm.target_for(organization=self.org))
        statuses = {row['rule'].pk: row for row in out['rows']}
        self.assertEqual(statuses[base.pk]['status'], 'overridden')
        self.assertIn('Customer: Acme Dental', statuses[base.pk]['overridden_by'])
        self.assertEqual([er.source for er in out['effective']], ['Customer: Acme Dental'])


class RoleScopeTests(Base):
    """115.1: a role rule applies to every role a technician works under at the
    ticket's customer, not only the global role."""

    def setUp(self):
        from accounts.models import RoleTemplate
        self.role = RoleTemplate.objects.create(name='Field technicians')
        self.rule('too_long', 'warn', scope='role', role=self.role, params={'words': 5})

    def keys(self, user, ticket=None):
        return {er.rule.rule_key for er in comm.effective_rules(ticket or self.ticket, user)}

    def test_access_group_role_applies_only_at_its_customers(self):
        from tech_access.models import TechnicianGroup
        group = TechnicianGroup.objects.create(name='Acme field team', role_template=self.role,
                                                all_customers=False)
        group.customers.set([self.org])
        group.members.add(self.peer)
        peer = User.objects.get(pk=self.peer.pk)
        self.assertEqual(self.keys(peer), {'too_long'})
        self.assertEqual(self.keys(peer, make_ticket(self.other)), set())
        # An all-customers group applies everywhere.
        group.customers.clear()
        group.all_customers = True
        group.save()
        self.assertEqual(self.keys(User.objects.get(pk=self.peer.pk), make_ticket(self.other)), {'too_long'})

    def test_membership_role_counts_without_a_global_role(self):
        m = Membership.objects.get(user=self.peer, organization=self.org)
        m.role_template = self.role
        m.save()
        self.assertEqual(self.keys(User.objects.get(pk=self.peer.pk)), {'too_long'})
        # With a global role, the global role decides (as for permissions).
        from accounts.models import RoleTemplate
        other_role = RoleTemplate.objects.create(name='Desk')
        profile = self.peer.profile
        profile.global_role_template = other_role
        profile.save()
        self.assertEqual(self.keys(User.objects.get(pk=self.peer.pk)), set())

    def test_other_technicians_unaffected(self):
        self.assertEqual(self.keys(self.tech), set())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class RuleFormContactListTests(Base):
    """115.1: the rule form lists one customer's contacts."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.other_contact = Contact.objects.create(organization=cls.other, first_name='Otto', last_name='Other')

    def test_new_rule_lists_no_contacts_until_a_customer_is_chosen(self):
        r = self.login(self.admin).get(reverse('service_intelligence:communication_rule_create'))
        self.assertEqual(list(r.context['form'].fields['contact'].queryset), [])
        self.assertNotContains(r, 'Otto')
        self.assertContains(r, 'rule_contacts.js')

    def test_edit_lists_only_the_rule_contacts_customer(self):
        rule = self.rule('too_long', 'warn', scope='contact', contact=self.contact, params={'words': 10})
        r = self.login(self.admin).get(reverse('service_intelligence:communication_rule_edit', args=[rule.pk]))
        form = r.context['form']
        self.assertEqual(list(form.fields['contact'].queryset), [self.contact])
        self.assertEqual(form.initial['contact_customer'], self.org.pk)

    def test_contact_must_belong_to_the_chosen_customer(self):
        c = self.login(self.admin)
        url = reverse('service_intelligence:communication_rule_create')
        base = {'name': 'Short', 'rule_key': 'too_long', 'level': 'warn', 'scope': 'contact',
                'words': '10', 'is_active': 'on'}
        r = c.post(url, {**base, 'contact_customer': self.org.pk, 'contact': self.other_contact.pk})
        self.assertEqual(r.status_code, 200)
        self.assertIn('contact', r.context['form'].errors)
        r = c.post(url, {**base})
        self.assertIn('contact_customer', r.context['form'].errors)
        r = c.post(url, {**base, 'contact_customer': self.org.pk, 'contact': self.contact.pk})
        self.assertEqual(r.status_code, 302)
        # Without the customer (scripts off), the contact's own customer is used.
        r = c.post(url, {**base, 'name': 'Otto rule', 'contact': self.other_contact.pk})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(CommunicationRule.objects.filter(scope='contact').count(), 2)

    def test_contacts_endpoint_is_rules_admin_only(self):
        url = reverse('service_intelligence:communication_rule_contacts')
        self.assertEqual(self.login(self.tech).get(url, {'customer': self.org.pk}).status_code, 404)
        data = self.login(self.admin).get(url, {'customer': self.org.pk}).json()
        self.assertEqual(data['contacts'], [{'id': self.contact.pk, 'name': 'Cara Contact'}])
        self.assertEqual(self.login(self.admin).get(url, {'customer': 'x'}).json(), {'contacts': []})


class PreferenceTests(Base):

    def test_contact_overrides_customer_field_by_field(self):
        self.assertEqual(comm.effective_preferences(self.ticket), {})
        CommunicationPreference.objects.create(organization=self.org, technical_level='technical',
                                               preferred_length='short', notes='No acronyms')
        CommunicationPreference.objects.create(organization=self.org, contact=self.contact,
                                               technical_level='simple')
        prefs = comm.effective_preferences(self.ticket)
        self.assertEqual(prefs['technical_level'], {'value': 'simple', 'label': 'Simple, non-technical',
                                                    'source': 'contact'})
        self.assertEqual(prefs['preferred_length']['source'], 'customer')
        self.assertEqual(prefs['notes']['value'], 'No acronyms')

    def test_contact_must_belong_to_customer(self):
        p = CommunicationPreference(organization=self.other, contact=self.contact)
        with self.assertRaises(ValidationError):
            p.full_clean()

    def test_preference_shown_in_composer(self):
        CommunicationPreference.objects.create(organization=self.org, format='step_by_step')
        r = self.login(self.tech).get(reverse('psa:ticket_detail', args=[self.ticket.ticket_number]))
        self.assertContains(r, 'Communication preference:')
        self.assertContains(r, 'Step by step')
        self.assertContains(r, 'data-si-check')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class TicketPageGateTests(Base):

    def post(self, client=None, **data):
        data.setdefault('body', 'Fixed the printer.')
        return (client or self.login(self.tech)).post(
            reverse('psa:ticket_post_comment', args=[self.ticket.ticket_number]), data)

    def public(self):
        return TicketComment.objects.filter(ticket=self.ticket, is_internal=False, is_system=False)

    def test_no_rules_unchanged(self):
        r = self.post()
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.public().count(), 1)
        self.assertFalse(ReplyCheckRecord.objects.exists())

    def test_info_and_warn_are_shown_and_sent(self):
        self.rule('missing_next_steps', 'warn')
        r = self.post()
        self.assertEqual(self.public().count(), 1)
        rec = ReplyCheckRecord.objects.get()
        self.assertEqual(rec.decision, 'sent')
        self.assertEqual(rec.comment, self.public().get())
        self.assertEqual(rec.channel, 'web')
        self.assertEqual(r.status_code, 302)

    def test_acknowledge_required(self):
        self.rule('missing_next_steps', 'acknowledge')
        c = self.login(self.tech)
        self.post(c)
        self.assertEqual(self.public().count(), 0)
        self.assertEqual(TicketDraft.objects.get(user=self.tech, ticket=self.ticket).body, 'Fixed the printer.')
        page = c.get(reverse('psa:ticket_detail', args=[self.ticket.ticket_number]))
        self.assertContains(page, 'may not tell the customer what happens next')
        self.post(c, si_acknowledge='1')
        self.assertEqual(self.public().count(), 1)
        self.assertEqual(set(ReplyCheckRecord.objects.values_list('decision', flat=True)),
                         {'needs_ack', 'acknowledged'})

    def test_correct_blocks_until_the_text_passes(self):
        self.rule('secret_in_reply', 'correct')
        c = self.login(self.tech)
        self.post(c, body='Your new password is Summer2024!')
        self.post(c, body='Your new password is Summer2024!', si_acknowledge='1')
        self.assertEqual(self.public().count(), 0)
        self.post(c, body='I sent your new password as a secure message. Please sign in and change it.')
        self.assertEqual(self.public().count(), 1)
        self.assertTrue(ReplyCheckRecord.objects.filter(decision='blocked', resolved_at__isnull=False).exists())

    def test_correct_records_corrected_when_later_reply_has_findings_below_warn(self):
        self.rule('secret_in_reply', 'correct')
        self.rule('too_short', 'info', params={'words': 50})
        c = self.login(self.tech)
        self.post(c, body='Password: Summer2024!')
        self.post(c, body='I sent it as a secure message.')
        self.assertEqual(ReplyCheckRecord.objects.order_by('-pk').first().decision, 'corrected')

    def test_supervisor_approval_holds_and_never_sends(self):
        self.rule('credential_request', 'supervisor_approval')
        self.post(body='Please send me your password.', send_email='1')
        self.assertEqual(self.public().count(), 0)
        held = HeldReply.objects.get()
        self.assertEqual(held.status, 'pending')
        self.assertTrue(held.send_email)
        self.assertEqual(held.check_record.decision, 'held')
        # Acknowledging or re-posting does not release it.
        self.post(body='Please send me your password.', si_acknowledge='1')
        self.assertEqual(self.public().count(), 0)

    def test_held_reply_approved_by_another_authorized_user(self):
        self.rule('credential_request', 'supervisor_approval')
        self.post(body='Please send me your password.')
        held = HeldReply.objects.get()
        # The author cannot approve their own reply.
        r = self.login(self.tech).post(reverse('service_intelligence:communication_held_approve',
                                               args=[held.pk]))
        self.assertEqual(self.public().count(), 0)
        self.assertEqual(r.status_code, 302)
        # A technician without review_others at the customer cannot see it.
        r = self.login(self.peer).post(reverse('service_intelligence:communication_held_approve',
                                               args=[held.pk]))
        self.assertEqual(r.status_code, 404)
        self.assertEqual(self.public().count(), 0)
        # A technician who may work other technicians' tickets there can.
        grant(self.peer, self.org, 'l3')
        from tech_access.resolver import decide
        self.assertTrue(decide(self.peer, self.org, 'review_others').allowed)
        self.login(self.peer).post(reverse('service_intelligence:communication_held_approve', args=[held.pk]))
        comment = self.public().get()
        self.assertEqual(comment.author, self.tech)
        held.refresh_from_db()
        self.assertEqual((held.status, held.decided_by, held.comment), ('sent', self.peer, comment))
        rec = ReplyCheckRecord.objects.get(pk=held.check_record_id)
        self.assertEqual((rec.decision, rec.approved_by), ('approved', self.peer))
        self.assertTrue(AuditLog.objects.filter(extra_data__event='communication_approved').exists())
        # Approving twice does not post twice.
        self.login(self.admin).post(reverse('service_intelligence:communication_held_approve', args=[held.pk]))
        self.assertEqual(self.public().count(), 1)

    def test_reject_and_withdraw(self):
        self.rule('credential_request', 'supervisor_approval')
        self.post(body='Please send me your password.')
        held = HeldReply.objects.get()
        admin = self.login(self.admin)
        admin.post(reverse('service_intelligence:communication_held_reject', args=[held.pk]), {'note': ''})
        held.refresh_from_db()
        self.assertEqual(held.status, 'pending')  # a reason is required
        admin.post(reverse('service_intelligence:communication_held_reject', args=[held.pk]),
                   {'note': 'Ask them to reset it instead'})
        held.refresh_from_db()
        self.assertEqual(held.status, 'rejected')
        self.assertEqual(self.public().count(), 0)
        self.post(body='Please send me your password.')
        held2 = HeldReply.objects.get(status='pending')
        self.login(self.tech).post(reverse('service_intelligence:communication_held_withdraw', args=[held2.pk]))
        held2.refresh_from_db()
        self.assertEqual(held2.status, 'withdrawn')
        self.assertEqual(TicketDraft.objects.get(user=self.tech, ticket=self.ticket).body,
                         'Please send me your password.')
        self.assertEqual(self.public().count(), 0)

    def test_exception_needs_permission_and_reason_and_is_audited(self):
        self.rule('credential_request', 'correct')
        body = 'Please send me your password.'
        self.post(body=body, si_exception_reason='Customer asked for this on the phone, approved by CEO')
        self.assertEqual(self.public().count(), 0)  # technicians cannot use the exception
        _make_msp_tech(self.admin)
        Membership.objects.create(user=self.admin, organization=self.org, role=Role.OWNER, is_active=True)
        admin = self.login(self.admin)
        self.post(admin, body=body, si_exception_reason='short')
        self.assertEqual(self.public().count(), 0)
        self.post(admin, body=body, si_exception_reason='Customer is locked out, verified by phone call')
        self.assertEqual(self.public().count(), 1)
        rec = ReplyCheckRecord.objects.get(decision='exception')
        self.assertEqual(rec.exception_by, self.admin)
        self.assertIn('locked out', rec.exception_reason)
        self.assertTrue(AuditLog.objects.filter(extra_data__event='communication_exception',
                                                user=self.admin).exists())

    def test_internal_notes_are_not_checked(self):
        self.rule('missing_next_steps', 'correct')
        self.rule('credential_request', 'supervisor_approval', mandatory=True)
        self.post(body='Asked them to send me your password. Fixed.', is_internal='1')
        self.assertEqual(TicketComment.objects.filter(ticket=self.ticket, is_internal=True,
                                                      is_system=False).count(), 1)
        self.assertFalse(ReplyCheckRecord.objects.exists())
        self.assertFalse(HeldReply.objects.exists())

    def test_customer_users_are_not_checked(self):
        self.rule('missing_next_steps', 'correct')
        cust = User.objects.create_user('si_customer', 'c@acme.test', 'pw')
        Membership.objects.create(user=cust, organization=self.org, role=Role.EDITOR, is_active=True)
        self.post(self.login(cust), body='Thanks.')
        self.assertFalse(ReplyCheckRecord.objects.exists())

    def test_mandatory_rule_whose_check_cannot_run_fails_closed(self):
        def broken(text, params, ctx):
            raise comm.CheckUnavailable('provider timeout')
        comm.register(comm.Checker('test_ai_tone', 'Tone review (test)', 'test', broken, ai=True))
        try:
            self.rule('test_ai_tone', 'warn', mandatory=True)
            self.post(body='Restarted it. I will check again tomorrow.')
            self.assertEqual(self.public().count(), 0)
            held = HeldReply.objects.get()
            self.assertTrue(held.check_record.findings[0]['unavailable'])
            self.assertIn('provider timeout', held.check_record.findings[0]['message'])
        finally:
            comm.CHECKERS.pop('test_ai_tone', None)

    def test_optional_rule_whose_check_cannot_run_is_reported_not_blocking(self):
        def broken(text, params, ctx):
            raise RuntimeError('boom')
        comm.register(comm.Checker('test_ai_optional', 'Optional review (test)', 'test', broken, ai=True))
        try:
            self.rule('test_ai_optional', 'warn')
            self.post(body='Restarted it. I will check again tomorrow.')
            self.assertEqual(self.public().count(), 1)
            self.assertEqual(ReplyCheckRecord.objects.get().findings[0]['level'], 'info')
        finally:
            comm.CHECKERS.pop('test_ai_optional', None)

    def test_check_endpoint(self):
        self.rule('missing_next_steps', 'acknowledge')
        c = self.login(self.tech)
        url = reverse('service_intelligence:communication_check', args=[self.ticket.ticket_number])
        data = c.post(url, {'body': 'Fixed.'}).json()
        self.assertEqual(data['decision'], 'needs_ack')
        self.assertEqual(len(data['findings']), 1)
        self.assertEqual(c.post(url, {'body': 'Fixed. Please let me know.'}).json()['decision'], 'clean')
        self.assertFalse(ReplyCheckRecord.objects.exists())  # checking never records or sends

    def test_held_reply_listed_for_approvers_and_in_the_panel(self):
        from django.test import RequestFactory
        from service_intelligence.communication_panel import panel_context
        self.rule('credential_request', 'supervisor_approval')
        r = self.post(body='Please send me your password.')
        held = HeldReply.objects.get()
        page = self.login(self.admin).get(reverse('service_intelligence:communication_held'))
        self.assertContains(page, self.ticket.ticket_number)
        self.assertContains(page, reverse('service_intelligence:communication_held_detail', args=[held.pk]))
        req = RequestFactory().get('/')
        req.user = self.admin
        self.assertEqual(panel_context(req, self.ticket)['held_count'], 1)
        self.assertEqual(r.status_code, 302)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False,
                   REST_FRAMEWORK=dict(django_settings.REST_FRAMEWORK, DEFAULT_THROTTLE_CLASSES=[]))
class MobileApiGateTests(Base):

    def setUp(self):
        from api_mobile.models import MobileAuthToken
        self.client = Client()
        token = MobileAuthToken.issue(self.tech)
        self.token = token[0]

    def post(self, **payload):
        return self.client.post(f'/api/mobile/v1/tickets/{self.ticket.pk}/comments/', json.dumps(payload),
                                content_type='application/json', HTTP_AUTHORIZATION=f'Token {self.token}')

    def public(self):
        return TicketComment.objects.filter(ticket=self.ticket, is_internal=False)

    def test_no_rules_unchanged(self):
        r = self.post(body='Fixed.')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertNotIn('communication_findings', r.json())

    def test_levels(self):
        self.rule('missing_next_steps', 'warn')
        r = self.post(body='Fixed.')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(len(r.json()['communication_findings']), 1)

        self.rule('too_short', 'acknowledge', params={'words': 3})
        r = self.post(body='Fixed.')
        self.assertEqual(r.status_code, 409, r.content)
        self.assertTrue(r.json()['acknowledge_required'])
        self.assertEqual(self.post(body='Fixed.', acknowledge=True).status_code, 201)

        self.rule('banned_phrase', 'correct', params={'values': 'asap'})
        self.assertEqual(self.post(body='Will do it asap. Please wait.').status_code, 422)

        self.rule('credential_request', 'supervisor_approval')
        r = self.post(body='Please send me your password, I will fix it.')
        self.assertEqual(r.status_code, 202, r.content)
        held = HeldReply.objects.get(pk=r.json()['held_reply_id'])
        self.assertEqual(held.check_record.channel, 'api')
        self.assertEqual(self.public().filter(body__icontains='password').count(), 0)

        r = self.post(body='Will do it asap. Please wait.', exception_reason='Customer insisted on the wording')
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.public().filter(body__icontains='asap').count(), 0)

    def test_internal_notes_unaffected(self):
        self.rule('missing_next_steps', 'correct')
        r = self.post(body='Fixed.', is_internal=True)
        self.assertEqual(r.status_code, 201, r.content)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class BoundaryAndPermissionTests(Base):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.scoped = cls._tech('si_scoped')
        p = cls.scoped.profile
        p.client_scope = 'selected'
        p.save()
        p.scope_organizations.set([cls.org])
        cls.other_contact = Contact.objects.create(organization=cls.other, first_name='Otto', last_name='Other')
        cls.other_ticket = make_ticket(cls.other, subject='Bravo ticket')

    def test_rules_pages_are_superuser_only(self):
        c = self.login(self.tech)
        self.assertEqual(c.get(reverse('service_intelligence:communication_rules')).status_code, 404)
        self.assertEqual(c.post(reverse('service_intelligence:communication_rule_create'),
                                {'name': 'x'}).status_code, 404)
        self.assertEqual(self.login(self.admin).get(
            reverse('service_intelligence:communication_rules')).status_code, 200)

    def test_rule_form_saves_and_audits(self):
        c = self.login(self.admin)
        r = c.post(reverse('service_intelligence:communication_rule_create'), {
            'name': 'No ASAP', 'rule_key': 'banned_phrase', 'level': 'warn', 'scope': 'customer',
            'organization': self.org.pk, 'values': 'asap\nobviously', 'is_active': 'on'})
        self.assertEqual(r.status_code, 302, r.content[:2000])
        rule = CommunicationRule.objects.get()
        self.assertEqual(rule.parameters['values'], ['asap', 'obviously'])
        self.assertTrue(AuditLog.objects.filter(object_type='service_intelligence.CommunicationRule').exists())
        r = c.post(reverse('service_intelligence:communication_rule_create'), {
            'name': 'Bad', 'rule_key': 'too_long', 'level': 'warn', 'scope': 'customer',
            'organization': self.org.pk, 'mandatory': 'on', 'words': '10'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(CommunicationRule.objects.count(), 1)

    def test_preview_respects_the_customer_boundary(self):
        self.rule('too_long', 'warn', scope='customer', organization=self.other, params={'words': 10})
        c = self.login(self.scoped)
        url = reverse('service_intelligence:communication_preview')
        r = c.get(url, {'customer': self.other.pk})
        self.assertContains(r, 'outside your access')
        self.assertNotContains(r, 'Customer: Bravo Law')
        r = c.get(url, {'ticket': self.other_ticket.ticket_number})
        self.assertContains(r, 'No ticket with that number')
        r = c.get(url, {'technician': self.tech.pk})
        self.assertContains(r, 'only your own rules')
        r = c.get(url, {'customer': self.org.pk})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('Bravo Law', main(r))
        self.assertIn('Acme Dental', main(r))
        admin = self.login(self.admin).get(url, {'customer': self.other.pk})
        self.assertContains(admin, 'Customer: Bravo Law')

    def test_preview_shows_sources(self):
        self.rule('too_long', 'warn', params={'words': 300})
        self.rule('too_long', 'acknowledge', scope='contact', contact=self.contact, params={'words': 100})
        r = self.login(self.tech).get(reverse('service_intelligence:communication_preview'),
                                      {'ticket': self.ticket.ticket_number})
        self.assertContains(r, 'Contact: Cara Contact')
        self.assertContains(r, 'overridden by Contact: Cara Contact')

    def test_preferences_respect_the_customer_boundary(self):
        c = self.login(self.scoped)
        self.assertEqual(c.get(reverse('service_intelligence:communication_preference_edit',
                                       args=[self.other.pk])).status_code, 404)
        self.assertEqual(c.post(reverse('service_intelligence:communication_preference_edit',
                                        args=[self.other.pk]), {'technical_level': 'simple'}).status_code, 404)
        r = c.get(reverse('service_intelligence:communication_preferences'))
        self.assertIn('Acme Dental', main(r))
        self.assertNotIn('Bravo Law', main(r))
        # A contact of another customer cannot be reached through this customer.
        r = c.get(reverse('service_intelligence:communication_preference_edit', args=[self.org.pk]),
                  {'contact': self.other_contact.pk})
        self.assertEqual(r.status_code, 404)
        c.post(reverse('service_intelligence:communication_preference_edit', args=[self.org.pk]),
               {'technical_level': 'simple', 'contact': self.contact.pk})
        self.assertEqual(CommunicationPreference.objects.get(contact=self.contact).technical_level, 'simple')
        self.assertFalse(CommunicationPreference.objects.filter(organization=self.other).exists())

    def test_customer_users_get_no_pages(self):
        cust = User.objects.create_user('si_cust2', 'c2@acme.test', 'pw')
        Membership.objects.create(user=cust, organization=self.org, role=Role.ADMIN, is_active=True)
        c = self.login(cust)
        for name, args in (('communication_preferences', []), ('communication_preview', []),
                           ('communication_held', []), ('communication_preference_edit', [self.org.pk])):
            self.assertEqual(c.get(reverse(f'service_intelligence:{name}', args=args)).status_code, 404, name)
        self.assertEqual(c.post(reverse('service_intelligence:communication_check',
                                        args=[self.ticket.ticket_number]), {'body': 'x'}).status_code, 404)

    def test_check_endpoint_outside_scope_is_404(self):
        r = self.login(self.scoped).post(reverse('service_intelligence:communication_check',
                                                 args=[self.other_ticket.ticket_number]), {'body': 'x'})
        self.assertEqual(r.status_code, 404)

    def test_panel_context(self):
        from django.test import RequestFactory
        from service_intelligence.communication_panel import panel_context
        self.rule('too_long', 'warn', params={'words': 300})
        CommunicationPreference.objects.create(organization=self.org, technical_level='simple')
        req = RequestFactory().get('/')
        req.user = self.tech
        ctx = panel_context(req, self.ticket)
        self.assertTrue(ctx['visible'])
        self.assertEqual(ctx['rules'][0]['source'], 'Installation (everyone)')
        self.assertEqual(ctx['preferences']['technical_level']['value'], 'simple')
        from django.template.loader import render_to_string
        html = render_to_string('service_intelligence/_panel_communication.html', {'si_communication': ctx})
        self.assertIn('Reply too long', html)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AccessibilityTests(Base):

    def test_pages_have_labelled_controls(self):
        from core.a11y_lint import check_html, summarize
        rule = self.rule('too_long', 'warn', params={'words': 300})
        self.rule('credential_request', 'supervisor_approval')
        tech = self.login(self.tech)
        tech.post(reverse('psa:ticket_post_comment', args=[self.ticket.ticket_number]),
                  {'body': 'Please send me your password.'})
        held = HeldReply.objects.get()
        admin = self.login(self.admin)
        pages = [
            (admin, reverse('service_intelligence:communication_rules')),
            (admin, reverse('service_intelligence:communication_rule_create')),
            (admin, reverse('service_intelligence:communication_rule_edit', args=[rule.pk])),
            (admin, reverse('service_intelligence:communication_preferences')),
            (admin, reverse('service_intelligence:communication_preference_edit', args=[self.org.pk])),
            (admin, reverse('service_intelligence:communication_preference_edit', args=[self.org.pk])
             + f'?contact={self.contact.pk}'),
            (admin, reverse('service_intelligence:communication_preview') + f'?customer={self.org.pk}'),
            (admin, reverse('service_intelligence:communication_held')),
            (admin, reverse('service_intelligence:communication_held_detail', args=[held.pk])),
            (tech, reverse('service_intelligence:communication_held_detail', args=[held.pk])),
            (tech, reverse('psa:ticket_detail', args=[self.ticket.ticket_number])),
        ]
        for client, url in pages:
            with self.subTest(url=url):
                r = client.get(url)
                self.assertEqual(r.status_code, 200)
                html = r.content.decode()
                if url.startswith('/psa/'):
                    # The ticket page: only the part this feature adds.
                    start = html.index('<div class="si-comm')
                    html = html[start:html.index('Check reply', start) + 40] + '</button></div>'
                findings = check_html(html)
                self.assertEqual(findings, [], summarize(findings))
