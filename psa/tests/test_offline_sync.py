"""21.1: ticket replies and internal notes queued offline and replayed on
reconnect (psa/offline_sync.py). The replay runs every normal check again:
scope and customer boundary, tickets_edit, closed ticket, stale activity and
the Service Intelligence communication rules (held replies are never sent)."""
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from accounts.models import Membership, Role
from core.models import Organization
from psa.models import (FieldSyncReceipt, Queue, Ticket, TicketComment, TicketDraft, TicketPriority,
                        TicketStatus, TicketType)
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_for, _enable_psa_global, _make_msp_tech, _setup_seed


class _OfflineBase(TestCase):

    def setUp(self):
        _enable_psa_global()
        _setup_seed()
        self.org = Organization.objects.create(name='Acme', slug='acme-off')
        self.other_org = Organization.objects.create(name='Other', slug='other-off')
        _enable_psa_for(self.org)
        _enable_psa_for(self.other_org)
        self.tech = _make_msp_tech(User.objects.create_user('offtech', 'ot@x.com', 'pw'))
        Membership.objects.update_or_create(user=self.tech, organization=self.org,
                                            defaults={'role': Role.OWNER, 'is_active': True})
        self.client = self._login(self.tech)
        self.ticket = Ticket.objects.create(
            organization=self.org, subject='Printer down', queue=Queue.objects.first(),
            status=TicketStatus.objects.filter(is_terminal=False).first(),
            priority=TicketPriority.objects.first(), ticket_type=TicketType.objects.first(),
            assigned_to=self.tech, requester_email='req@acme.test', client_can_view=True)

    def _login(self, user):
        c = Client()
        c.force_login(user)
        s = c.session
        s['current_organization_id'] = self.org.id
        s.save()
        return c

    def _url(self, ticket=None):
        return f'/psa/t/{(ticket or self.ticket).ticket_number}/comment/offline/'

    def _post(self, client=None, **data):
        payload = {'client_id': 'reply0000000001', 'body': 'Replaced the toner.', 'is_internal': '0',
                   'occurred_at': (timezone.now() - timedelta(minutes=20)).isoformat()}
        payload.update(data)
        return (client or self.client).post(self._url(), payload, HTTP_ACCEPT='application/json')

    def _comments(self):
        return TicketComment.objects.filter(ticket=self.ticket, is_system=False)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class OfflineCommentReplayTests(_OfflineBase):

    def test_reply_posted_and_replay_is_idempotent(self):
        r = self._post()
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()['outcome'], 'posted')
        c = self._comments().get()
        self.assertFalse(c.is_internal)
        self.assertEqual(c.author, self.tech)
        receipt = FieldSyncReceipt.objects.get(user=self.tech, client_id='reply0000000001')
        self.assertEqual((receipt.action, receipt.object_id), ('comment_posted', c.pk))
        r = self._post()
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['already_synced'])
        self.assertEqual(self._comments().count(), 1)

    def test_internal_note(self):
        r = self._post(client_id='note00000000001', body='Toner part ordered.', is_internal='1')
        self.assertEqual(r.status_code, 201)
        self.assertTrue(self._comments().get().is_internal)

    def test_client_id_required(self):
        r = self._post(client_id='')
        self.assertEqual(r.status_code, 400)
        self.assertFalse(self._comments().exists())

    def test_closed_ticket_is_a_conflict(self):
        Ticket.objects.filter(pk=self.ticket.pk).update(closed_at=timezone.now())
        r = self._post()
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()['code'], 'closed')
        self.assertTrue(r.json()['conflict'])
        self.assertFalse(self._comments().exists())
        self.assertFalse(FieldSyncReceipt.objects.exists())

    def test_terminal_status_is_a_conflict(self):
        Ticket.objects.filter(pk=self.ticket.pk).update(status=TicketStatus.objects.filter(is_terminal=True).first())
        r = self._post()
        self.assertEqual(r.status_code, 409)
        self.assertFalse(self._comments().exists())

    def test_out_of_scope_customer_is_404(self):
        p = self.tech.profile
        p.client_scope = 'selected'
        p.save()
        p.scope_organizations.set([self.other_org])
        r = self._post()
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()['code'], 'no_access')
        self.assertFalse(self._comments().exists())

    def test_lost_permission_is_403(self):
        with mock.patch('psa.views._org_perm', return_value=False):
            r = self._post()
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()['code'], 'no_permission')
        self.assertFalse(self._comments().exists())
        self.assertFalse(FieldSyncReceipt.objects.exists())

    def test_customer_user_refused(self):
        cust = User.objects.create_user('offcust', 'oc@x.com', 'pw')
        Membership.objects.update_or_create(user=cust, organization=self.org,
                                            defaults={'role': Role.OWNER, 'is_active': True})
        r = self._post(client=self._login(cust))
        self.assertIn(r.status_code, (403, 404))
        self.assertFalse(self._comments().exists())

    def test_anonymous_refused(self):
        r = Client().post(self._url(), {'client_id': 'reply0000000001', 'body': 'x'})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(self._comments().exists())

    def test_stale_activity_is_a_conflict_and_text_kept_as_draft(self):
        colleague = _make_msp_tech(User.objects.create_user('colleague', 'co@x.com', 'pw'))
        seen = TicketComment.objects.create(ticket=self.ticket, author=self.tech, body='Looking at it.')
        TicketComment.objects.create(ticket=self.ticket, author=colleague, body='Customer called again.')
        r = self._post(last_seen_comment_id=str(seen.pk))
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()['code'], 'not_posted')
        self.assertIn('new entr', r.json()['message'])
        self.assertEqual(self._comments().count(), 2)
        self.assertEqual(TicketDraft.objects.get(user=self.tech, ticket=self.ticket).body, 'Replaced the toner.')
        self.assertFalse(FieldSyncReceipt.objects.exists())

    def test_secure_message_and_acknowledgement_not_replayed(self):
        r = self._post(secure_message='hunter2', si_acknowledge='1', send_email='')
        self.assertEqual(r.status_code, 201)
        self.assertIsNone(self._comments().get().secure_note)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class OfflineHeldReplyTests(_OfflineBase):
    """115.1 / 115.3: a queued public reply that needs supervisor approval is
    held, never sent, and replaying it does not hold it twice."""

    def test_held_reply_goes_through_the_hold(self):
        from service_intelligence.models import CommunicationRule, HeldReply
        rule = CommunicationRule(name='cred', rule_key='credential_request', level='supervisor_approval',
                                 scope='installation', parameters={})
        rule.full_clean()
        rule.save()
        r = self._post(body='Please send me your password.', send_email='1')
        self.assertEqual(r.status_code, 202, r.content)
        self.assertEqual(r.json()['outcome'], 'held')
        self.assertFalse(self._comments().filter(is_internal=False).exists())
        held = HeldReply.objects.get()
        self.assertEqual(held.status, 'pending')
        self.assertEqual(held.author, self.tech)
        r = self._post(body='Please send me your password.', send_email='1')
        self.assertTrue(r.json()['already_synced'])
        self.assertEqual(HeldReply.objects.count(), 1)
        self.assertFalse(self._comments().filter(is_internal=False).exists())

    def test_internal_note_is_not_held(self):
        from service_intelligence.models import CommunicationRule, HeldReply
        rule = CommunicationRule(name='cred', rule_key='credential_request', level='supervisor_approval',
                                 scope='installation', parameters={})
        rule.full_clean()
        rule.save()
        r = self._post(client_id='note00000000002', body='Asked for the password by phone.', is_internal='1')
        self.assertEqual(r.status_code, 201)
        self.assertFalse(HeldReply.objects.exists())
