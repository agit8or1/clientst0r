"""21.1: ticket replies and internal notes queued offline and replayed on
reconnect (psa/offline_sync.py). The replay runs every normal check again:
scope and customer boundary, tickets_edit, closed ticket, stale activity and
the Service Intelligence communication rules (held replies are never sent)."""
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.test import Client, RequestFactory, TestCase, override_settings
from django.utils import timezone

from accounts.models import Membership, Role
from core import offline_pages
from core.models import Organization, SystemSetting
from psa.models import (FieldSyncReceipt, Queue, Ticket, TicketComment, TicketDraft, TicketPriority,
                        TicketStatus, TicketType)
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_for, _enable_psa_global, _make_msp_tech, _setup_seed


class _OfflineBase(TestCase):

    def setUp(self):
        _enable_psa_global()
        _setup_seed()
        SystemSetting.objects.filter(pk=SystemSetting.get_settings().pk).update(
            offline_mode='all', offline_retention_hours=24)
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

    @staticmethod
    def _binding(client, user):
        """The binding token the page would hand this client's session."""
        req = RequestFactory().get('/')
        req.user = user
        req.session = client.session
        req.COOKIES = dict((k, v.value) for k, v in client.cookies.items())
        return offline_pages.issue_binding(req)

    def _url(self, ticket=None):
        return f'/psa/t/{(ticket or self.ticket).ticket_number}/comment/offline/'

    def _post(self, client=None, **data):
        payload = {'client_id': 'reply0000000001', 'body': 'Replaced the toner.', 'is_internal': '0',
                   'occurred_at': (timezone.now() - timedelta(minutes=20)).isoformat()}
        client = client or self.client
        if 'offline_binding' not in data:
            user = User.objects.get(pk=client.session.get('_auth_user_id'))
            payload['offline_binding'] = self._binding(client, user)
        payload.update(data)
        return client.post(self._url(), payload, HTTP_ACCEPT='application/json')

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


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class OfflineBindingTests(_OfflineBase):
    """Hardening of 21.1: a queued item is replayed only with a binding that
    verifies for the signed-in user and session, within the retention
    period, while offline access is on for the browser."""

    def test_no_binding_is_never_replayed(self):
        r = self._post(offline_binding='')
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()['code'], 'unverified')
        self.assertFalse(self._comments().exists())
        self.assertFalse(FieldSyncReceipt.objects.exists())

    def test_forged_binding_refused(self):
        good = self._binding(self.client, self.tech)
        value, _, sig = good.rpartition(':')
        for forged in (f'{self.tech.pk}:deadbeef:abc:xyz', value + ':' + sig[::-1], 'x' * 40):
            r = self._post(offline_binding=forged)
            self.assertEqual(r.status_code, 403, forged)
            self.assertEqual(r.json()['code'], 'unverified')
        self.assertFalse(self._comments().exists())

    def test_other_users_binding_refused(self):
        other = _make_msp_tech(User.objects.create_user('offtech2', 'ot2@x.com', 'pw'))
        Membership.objects.update_or_create(user=other, organization=self.org,
                                            defaults={'role': Role.OWNER, 'is_active': True})
        theirs = self._binding(self._login(other), other)
        r = self._post(offline_binding=theirs)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()['code'], 'wrong_user')
        self.assertFalse(self._comments().exists())

    def test_expired_binding_refused(self):
        import time
        with mock.patch('django.core.signing.time.time', return_value=time.time() - 25 * 3600):
            old = self._binding(self.client, self.tech)
        r = self._post(offline_binding=old)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()['code'], 'expired')
        self.assertFalse(self._comments().exists())
        # A longer retention accepts the same item.
        SystemSetting.objects.update(offline_retention_hours=48)
        self.assertEqual(self._post(offline_binding=old).status_code, 201)

    def test_earlier_sign_in_needs_send_by_hand(self):
        earlier = self._binding(self.client, self.tech)
        fresh = self._login(self.tech)          # signing in again: a new session
        r = self._post(client=fresh, offline_binding=earlier)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()['code'], 'earlier_session')
        self.assertFalse(self._comments().exists())
        r = self._post(client=fresh, offline_binding=earlier, offline_confirm='1')
        self.assertEqual(r.status_code, 201)
        self.assertEqual(self._comments().count(), 1)

    def test_offline_turned_off_refuses_replay(self):
        SystemSetting.objects.update(offline_mode='off')
        r = self._post()
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()['code'], 'offline_disabled')
        self.assertFalse(self._comments().exists())

    def test_receipt_answers_before_binding(self):
        """A retry of an item already posted answers already_synced even when
        its binding has since gone stale (the device must not show a posted
        reply as refused)."""
        self.assertEqual(self._post().status_code, 201)
        SystemSetting.objects.update(offline_mode='off')
        r = self._post()
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['already_synced'])
        self.assertEqual(self._comments().count(), 1)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class OfflineTwoTabsTests(_OfflineBase):
    """Two tabs syncing the same queue at once: the receipt is claimed before
    posting, so only one delivery posts."""

    def test_second_delivery_while_first_is_pending(self):
        FieldSyncReceipt.objects.create(user=self.tech, client_id='reply0000000001', action='comment_pending')
        r = self._post()
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['already_synced'])
        self.assertFalse(self._comments().exists())

    def test_claim_race_after_both_passed_the_precheck(self):
        """Both tabs found no receipt; the second tab's claim hits the unique
        constraint and answers already_synced without posting."""
        from psa import offline_sync
        self.assertEqual(self._post().status_code, 201)
        real_filter = FieldSyncReceipt.objects.filter

        class _NoReceiptYet:
            def first(self):
                return None

        def filter_(*a, **kw):
            if kw.get('client_id') == 'reply0000000001' and 'action' not in kw:
                return _NoReceiptYet()
            return real_filter(*a, **kw)
        with mock.patch.object(offline_sync.FieldSyncReceipt.objects, 'filter', side_effect=filter_):
            r = self._post()
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['already_synced'])
        self.assertEqual(r.json()['outcome'], 'pending')
        self.assertEqual(self._comments().count(), 1)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class OfflineFieldActionBindingTests(_OfflineBase):
    """Field actions (check-in) replayed from the queue carry the binding."""

    def _check_in(self, **extra):
        data = {'client_id': 'checkin00000001', 'occurred_at': timezone.now().isoformat()}
        data.update(extra)
        return self.client.post(f'/psa/t/{self.ticket.ticket_number}/visit/check-in/', data,
                                HTTP_ACCEPT='application/json')

    def test_live_post_needs_no_binding(self):
        self.assertEqual(self._check_in().status_code, 200)

    def test_replay_with_forged_binding_refused(self):
        r = self._check_in(offline_replay='1', offline_binding='nope')
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()['code'], 'unverified')
        from psa.models import SiteVisit
        self.assertFalse(SiteVisit.objects.exists())

    def test_replay_with_binding_accepted(self):
        r = self._check_in(offline_replay='1', offline_binding=self._binding(self.client, self.tech))
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.json()['ok'])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class OfflineTicketCopyTests(_OfflineBase):
    """The reduced ticket copy kept offline holds only what field work needs."""

    def _copy(self, client=None):
        return (client or self.client).get(f'/psa/t/{self.ticket.ticket_number}/offline-copy/')

    def test_copy_holds_only_field_data(self):
        colleague = _make_msp_tech(User.objects.create_user('colleague2', 'co2@x.com', 'pw'))
        TicketComment.objects.create(ticket=self.ticket, author=self.tech, body='MY-OWN-NOTE', is_internal=True)
        TicketComment.objects.create(ticket=self.ticket, author=colleague, body='COLLEAGUE-NOTE', is_internal=True)
        TicketComment.objects.create(ticket=self.ticket, author=colleague, body='PUBLIC-REPLY')
        TicketComment.objects.create(ticket=self.ticket, body='SYSTEM-ENTRY', is_system=True)
        from vault.models import Password
        Password.objects.create(organization=self.org, title='VAULT-TITLE-XYZ', username='u')
        r = self._copy()
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn('MY-OWN-NOTE', body)
        self.assertIn('PUBLIC-REPLY', body)
        self.assertNotIn('COLLEAGUE-NOTE', body)
        self.assertNotIn('SYSTEM-ENTRY', body)
        self.assertNotIn('VAULT-TITLE-XYZ', body)
        self.assertIn('id="composerForm"', body)
        self.assertEqual(r[offline_pages.CACHE_HEADER], '1')
        self.assertEqual(r[offline_pages.COPY_FOR_HEADER], f'/psa/t/{self.ticket.ticket_number}/')
        # The stale-reply marker counts every comment the technician can see.
        last = TicketComment.objects.filter(ticket=self.ticket).order_by('-pk').first()
        self.assertIn(f'name="last_seen_comment_id" value="{last.pk}"', body)

    def test_ticket_page_points_at_the_copy_and_is_not_kept_itself(self):
        r = self.client.get(f'/psa/t/{self.ticket.ticket_number}/')
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(offline_pages.CACHE_HEADER, r)
        self.assertEqual(r[offline_pages.COPY_HEADER], f'/psa/t/{self.ticket.ticket_number}/offline-copy/')

    def test_copy_404_when_off_or_out_of_scope(self):
        SystemSetting.objects.update(offline_mode='off')
        self.assertEqual(self._copy().status_code, 404)
        SystemSetting.objects.update(offline_mode='all')
        p = self.tech.profile
        p.client_scope = 'selected'
        p.save()
        p.scope_organizations.set([self.other_org])
        self.assertEqual(self._copy().status_code, 404)
