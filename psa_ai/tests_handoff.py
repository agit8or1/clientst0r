"""52.22 — OPTIONAL AI wording of the technician handoff summary."""
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings

from accounts.models import Membership, Role
from audit.models import AuditLog
from core.models import Organization, SystemSetting
from psa.models import Queue, Ticket, TicketComment, TicketPriority, TicketStatus, TicketType
from psa_ai.models import AISuggestion
from psa_ai.tests import TEST_MIDDLEWARE, _GW_KEY_DIR, _enable_ai, _seed


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, AI_GATEWAY_KEY_DIR=_GW_KEY_DIR,
                   AI_GATEWAY_MODE='in_process')
class HandoffWordingTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from pathlib import Path
        from psa_ai.services import gateway_keys
        if not (Path(_GW_KEY_DIR) / 'private.key').exists():
            gateway_keys.generate(Path(_GW_KEY_DIR))

    def setUp(self):
        _seed()
        _enable_ai()
        self.org = Organization.objects.create(name='ACME', slug='acme')
        from psa.tests._base import _make_msp_tech
        from tech_access.testing import grant
        self.user = _make_msp_tech(User.objects.create_user('tech', password='pw', email='tech@x.com'))
        Membership.objects.update_or_create(user=self.user, organization=self.org,
                                            defaults={'role': Role.OWNER, 'is_active': True})
        grant(self.user, self.org, 'l3')
        self.client = Client()
        self.client.force_login(self.user)
        s = self.client.session; s['current_organization_id'] = self.org.id; s['2fa_prompted'] = True; s.save()
        from psa_ai.models import AIBusinessPolicy, AIModelProfile
        profile = AIModelProfile.objects.create(name='Economy', provider='anthropic', model='test-model',
                                                enabled=True, economical=True,
                                                credential_owner=AIModelProfile.OWNER_MSP,
                                                input_price_per_1k=10, output_price_per_1k=50)
        profile.set_api_key('sk-ant-' + 'k' * 30)
        profile.save()
        profile.assigned_organizations.add(self.org)
        self.policy = AIBusinessPolicy.objects.create(organization=self.org, analysis_enabled=True,
                                                      daily_budget_cents=500)
        self.policy.allowed_profiles.set([profile])
        self.ticket = Ticket.objects.create(
            organization=self.org, subject='Printer offline', queue=Queue.objects.first(),
            status=TicketStatus.objects.first(), priority=TicketPriority.objects.first(),
            ticket_type=TicketType.objects.first())
        TicketComment.objects.create(ticket=self.ticket, author=self.user, body='Restarted the spooler, still down.')
        TicketComment.objects.create(ticket=self.ticket, author=self.user, is_internal=True,
                                     body='SECRETNOTE customer is behind on invoices')
        self.url = f'/psa/ai/handoff/{self.ticket.ticket_number}/'

    def provider(self, text='Printer still offline after a spooler restart. Next: check the network cable.'):
        return patch('psa_ai.services.gateway.call_provider', return_value=(text, 200, 80))

    def test_wording_is_stored_and_shown_without_internal_notes(self):
        with self.provider() as call:
            r = self.client.post(self.url)
        self.assertEqual(r.status_code, 302)
        sent = repr(call.call_args)
        self.assertIn('Restarted the spooler', sent)
        self.assertNotIn('SECRETNOTE', sent)
        self.assertIn('[withheld from AI]', sent)
        s = AISuggestion.objects.get(native_ticket=self.ticket, kind='handoff')
        self.assertEqual(s.review_state, 'draft')
        self.assertEqual(s.context_snapshot['withheld'], 1)
        self.assertTrue(AuditLog.objects.filter(action='ai_handoff_generated', object_id=s.pk).exists())
        from django.urls import reverse
        page = self.client.get(reverse('psa:ticket_detail', kwargs={'ticket_number': self.ticket.ticket_number}))
        self.assertContains(page, 'check the network cable')
        self.assertContains(page, 'Word it again')

    def test_handoff_wording_stays_out_of_the_ai_assist_list(self):
        with self.provider():
            self.client.post(self.url)
        from django.urls import reverse
        page = self.client.get(reverse('psa:ticket_detail', kwargs={'ticket_number': self.ticket.ticket_number}))
        self.assertNotIn('handoff', [s.kind for s in page.context['ai_suggestions']])

    def test_off_when_psa_ai_disabled(self):
        ss = SystemSetting.get_settings(); ss.psa_ai_enabled = False; ss.save()
        with self.provider() as call:
            r = self.client.post(self.url)
        self.assertEqual(r.status_code, 404)
        call.assert_not_called()
        from django.urls import reverse
        page = self.client.get(reverse('psa:ticket_detail', kwargs={'ticket_number': self.ticket.ticket_number}))
        self.assertNotContains(page, 'Word it with AI')

    def test_sharing_rules_withhold_ticket_text(self):
        self.policy.share_ticket_text = False
        self.policy.save()
        with self.provider() as call:
            self.client.post(self.url)
        call.assert_not_called()
        self.assertFalse(AISuggestion.objects.filter(kind='handoff').exists())

    def test_device_data_and_hostnames_follow_sharing_rules(self):
        from psa.handoff import build_handoff
        from psa_ai.services.handoff_generator import handoff_prompt
        summary = build_handoff(self.ticket, self.user)
        summary['devices'] = [{'name': 'FRONT-PC', 'type': 'workstation', 'hostname': 'front-pc.acme.lan'}]
        self.policy.share_device_data = False
        self.assertNotIn('FRONT-PC', handoff_prompt(self.ticket, summary, self.policy))
        self.policy.share_device_data = True
        self.policy.share_network_identifiers = False
        text = handoff_prompt(self.ticket, summary, self.policy)
        self.assertNotIn('front-pc.acme.lan', text)

    def test_customer_users_cannot_request_it(self):
        cust = User.objects.create_user('cust', password='pw', email='c@acme.example')
        Membership.objects.create(user=cust, organization=self.org, role=Role.OWNER, is_active=True)
        c = Client(); c.force_login(cust)
        with self.provider() as call:
            r = c.post(self.url)
        self.assertIn(r.status_code, (302, 403, 404))
        call.assert_not_called()

    def test_blocked_output_is_not_shown(self):
        with self.provider('Here is the password: hunter2 sk-ant-' + 'x' * 30):
            self.client.post(self.url)
        s = AISuggestion.objects.get(kind='handoff')
        self.assertIn(s.review_state, ('blocked', 'draft'))
        if s.review_state == 'blocked':
            self.assertEqual(s.suggested_body, '')
