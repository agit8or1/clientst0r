"""21.1: photos and files captured offline on a ticket, replayed from the
device queue to psa/offline_sync.py ticket_offline_attach.

The replay is idempotent (client_id), validated with the upload rules, checked
for scope / customer / write role / tickets_edit like the upload form, bound to
the signed-in session, keeps the capture time apart from the upload time, and is
audited."""
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings
from django.utils import timezone

from accounts.models import Membership, Role
from audit.models import AuditLog
from core.models import SystemSetting
from psa.models import FieldSyncReceipt, Ticket, TicketAttachment, TicketStatus
from psa.tests._base import TEST_MIDDLEWARE
from psa.tests.test_offline_sync import _OfflineBase

JPEG = b'\xff\xd8\xff\xe0\x00\x10JFIF\x00' + b'\x00' * 64 + b'\xff\xd9'
CID = 'photo000000000001'


class _EvidenceBase(_OfflineBase):

    def _url(self, ticket=None):
        return f'/psa/t/{(ticket or self.ticket).ticket_number}/attach/offline/'

    def _post(self, client=None, *, file=None, ticket=None, **data):
        client = client or self.client
        payload = {'client_id': CID, 'is_internal': '1', 'note': 'Rack 4 before the swap',
                   'occurred_at': (timezone.now() - timedelta(hours=2)).isoformat()}
        if 'offline_binding' not in data:
            user = User.objects.get(pk=client.session.get('_auth_user_id'))
            payload['offline_binding'] = self._binding(client, user)
        payload.update(data)
        payload['file'] = file if file is not None else SimpleUploadedFile('rack.jpg', JPEG, content_type='image/jpeg')
        return client.post(self._url(ticket), payload, HTTP_ACCEPT='application/json')

    def _attachments(self):
        return TicketAttachment.objects.filter(ticket=self.ticket)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class OfflineEvidenceReplayTests(_EvidenceBase):

    def test_attached_with_captured_at_note_and_audit(self):
        captured = timezone.now() - timedelta(hours=2)
        r = self._post(occurred_at=captured.isoformat())
        self.assertEqual(r.status_code, 201, r.content)
        att = self._attachments().get()
        self.assertEqual(r.json()['attachment_id'], att.pk)
        self.assertEqual((att.filename, att.content_type, att.is_internal, att.uploaded_by),
                         ('rack.jpg', 'image/jpeg', True, self.tech))
        self.assertEqual(att.note, 'Rack 4 before the swap')
        self.assertEqual(att.client_id, CID)
        # captured_at kept separately from the upload time (created_at).
        self.assertLess(abs((att.captured_at - captured).total_seconds()), 1)
        self.assertGreater(att.created_at - att.captured_at, timedelta(hours=1))
        receipt = FieldSyncReceipt.objects.get(user=self.tech, client_id=CID)
        self.assertEqual((receipt.action, receipt.object_id), ('attachment_added', att.pk))
        log = AuditLog.objects.filter(object_type='psa.TicketAttachment', object_id=att.pk).get()
        self.assertEqual(log.extra_data['event'], 'offline_evidence')
        self.assertEqual(log.extra_data['client_id'], CID)
        self.assertNotIn('Rack 4', str(log.extra_data))   # the note is not copied into the audit row

    def test_replay_never_creates_a_duplicate(self):
        first = self._post()
        self.assertEqual(first.status_code, 201)
        for _ in range(3):
            again = self._post()
            self.assertEqual(again.status_code, 200, again.content)
            self.assertTrue(again.json()['already_synced'])
            self.assertEqual(again.json()['attachment_id'], first.json()['attachment_id'])
        self.assertEqual(self._attachments().count(), 1)
        self.assertEqual(AuditLog.objects.filter(object_type='psa.TicketAttachment').count(), 1)

    def test_replay_answers_already_synced_even_after_the_binding_expired(self):
        self.assertEqual(self._post().status_code, 201)
        r = self._post(offline_binding='garbage')
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['already_synced'])

    def test_client_id_of_another_kind_of_item_is_not_reused(self):
        FieldSyncReceipt.objects.create(user=self.tech, client_id=CID, action='comment_posted', object_id=1)
        r = self._post()
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()['code'], 'client_id_reused')
        self.assertFalse(self._attachments().exists())

    def test_same_key_from_another_user_is_a_separate_item(self):
        self.assertEqual(self._post().status_code, 201)
        other = User.objects.create_user('offtech2', 'ot2@x.com', 'pw')
        from psa.tests._base import _make_msp_tech
        _make_msp_tech(other)
        Membership.objects.update_or_create(user=other, organization=self.org,
                                            defaults={'role': Role.OWNER, 'is_active': True})
        r = self._post(client=self._login(other))
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(self._attachments().count(), 2)

    def test_captured_at_outside_the_window_is_not_kept(self):
        for when in (timezone.now() + timedelta(hours=1), timezone.now() - timedelta(days=10), 'nonsense'):
            cid = f'photo-window-{abs(hash(str(when))) % 10**8:08d}'
            r = self._post(client_id=cid, occurred_at=when.isoformat() if hasattr(when, 'isoformat') else when)
            self.assertEqual(r.status_code, 201, r.content)
            self.assertIsNone(TicketAttachment.objects.get(pk=r.json()['attachment_id']).captured_at)

    def test_closed_ticket_still_accepts_evidence_like_the_upload_form(self):
        Ticket.objects.filter(pk=self.ticket.pk).update(status=TicketStatus.objects.filter(is_terminal=True).first())
        self.assertEqual(self._post().status_code, 201)

    def test_failed_store_frees_the_key_for_the_retry(self):
        with mock.patch('psa.views.ticket_actions.AuditLog.log', side_effect=RuntimeError('db')), \
                self.assertRaises(RuntimeError):
            self._post()
        self.assertFalse(FieldSyncReceipt.objects.filter(client_id=CID).exists())
        self.assertFalse(self._attachments().exists())
        self.assertEqual(self._post().status_code, 201)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class OfflineEvidenceValidationTests(_EvidenceBase):

    def assertRefused(self, r, status=400):
        self.assertEqual(r.status_code, status, r.content)
        self.assertFalse(self._attachments().exists())
        self.assertFalse(FieldSyncReceipt.objects.filter(client_id=CID).exists())

    def test_client_id_required_and_shaped(self):
        self.assertRefused(self._post(client_id=''))
        self.assertRefused(self._post(client_id='bad id!'))

    def test_blocked_type(self):
        r = self._post(file=SimpleUploadedFile('tool.exe', b'MZ' + b'\x00' * 64))
        self.assertRefused(r)
        self.assertEqual(r.json()['code'], 'invalid_file')

    def test_double_extension(self):
        self.assertRefused(self._post(file=SimpleUploadedFile('invoice.html.pdf', b'%PDF-1.4 x')))

    def test_content_must_match_type(self):
        self.assertRefused(self._post(file=SimpleUploadedFile('fake.jpg', b'not a jpeg at all')))

    def test_size_limit(self):
        with mock.patch('psa.views.ticket_actions.ATTACHMENT_MAX_BYTES', 16):
            r = self._post()
        self.assertRefused(r)
        self.assertIn('too large', r.json()['message'])

    def test_exactly_one_file(self):
        user = User.objects.get(pk=self.client.session.get('_auth_user_id'))
        r = self.client.post(self._url(), {'client_id': CID, 'offline_binding': self._binding(self.client, user)},
                             HTTP_ACCEPT='application/json')
        self.assertRefused(r)

    def test_note_is_bounded(self):
        r = self._post(note='n' * 900)
        self.assertEqual(r.status_code, 201)
        self.assertEqual(len(self._attachments().get().note), 500)

    def test_csrf_enforced(self):
        c = Client(enforce_csrf_checks=True)
        c.force_login(self.tech)
        s = c.session
        s['current_organization_id'] = self.org.id
        s.save()
        r = c.post(self._url(), {'client_id': CID, 'file': SimpleUploadedFile('rack.jpg', JPEG)})
        self.assertEqual(r.status_code, 403)
        self.assertFalse(self._attachments().exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class OfflineEvidenceAccessTests(_EvidenceBase):

    def assertNothing(self):
        self.assertFalse(TicketAttachment.objects.exists())
        self.assertFalse(FieldSyncReceipt.objects.filter(client_id=CID).exists())

    def test_other_customers_ticket_is_404(self):
        other_ticket = Ticket.objects.create(
            organization=self.other_org, subject='Other', queue=self.ticket.queue, status=self.ticket.status,
            priority=self.ticket.priority, ticket_type=self.ticket.ticket_type)
        p = self.tech.profile
        p.client_scope = 'selected'
        p.save()
        p.scope_organizations.set([self.org])
        r = self._post(ticket=other_ticket)
        self.assertEqual(r.status_code, 404, r.content)
        self.assertEqual(r.json()['code'], 'no_access')
        self.assertNotIn('Other', r.content.decode())
        self.assertNothing()

    def test_out_of_scope_customer(self):
        p = self.tech.profile
        p.client_scope = 'selected'
        p.save()
        p.scope_organizations.set([self.other_org])
        r = self._post()
        self.assertEqual(r.status_code, 404)
        self.assertNothing()

    def test_lost_tickets_edit(self):
        with mock.patch('psa.views._org_perm', return_value=False):
            r = self._post()
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()['code'], 'no_permission')
        self.assertNothing()

    def test_read_only_role(self):
        viewer = User.objects.create_user('offviewer', 'ov@x.com', 'pw')
        Membership.objects.update_or_create(user=viewer, organization=self.org,
                                            defaults={'role': Role.READONLY, 'is_active': True})
        r = self._post(client=self._login(viewer))
        self.assertIn(r.status_code, (403, 404))
        self.assertNothing()

    def test_customer_user_refused(self):
        cust = User.objects.create_user('offcust2', 'oc2@x.com', 'pw')
        Membership.objects.update_or_create(user=cust, organization=self.org,
                                            defaults={'role': Role.OWNER, 'is_active': True})
        r = self._post(client=self._login(cust))
        self.assertEqual(r.status_code, 403)
        self.assertNothing()

    def test_offline_access_off_refuses(self):
        SystemSetting.objects.filter(pk=SystemSetting.get_settings().pk).update(offline_mode='off')
        from django.core.cache import cache
        cache.clear()
        r = self._post()
        self.assertIn(r.status_code, (403, 409))
        self.assertNothing()

    def test_binding_of_another_user_refused(self):
        other = User.objects.create_user('offtech3', 'ot3@x.com', 'pw')
        other_client = self._login(other)
        r = self._post(offline_binding=self._binding(other_client, other))
        self.assertIn(r.status_code, (403, 409))
        self.assertNothing()


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class OfflineEvidencePageTests(_EvidenceBase):

    def test_ticket_page_and_field_copy_carry_the_server_limits(self):
        for path in (f'/psa/t/{self.ticket.ticket_number}/', f'/psa/t/{self.ticket.ticket_number}/offline-copy/'):
            html = self.client.get(path).content.decode()
            self.assertIn(f'data-offline-evidence-url="{self._url()}"', html, path)
            self.assertIn('data-max-bytes="26214400"', html)
            self.assertIn('jpg', html)
            self.assertIn('js/ticket_offline_evidence.js', html)

    def test_upload_form_keeps_a_note(self):
        r = self.client.post(f'/psa/t/{self.ticket.ticket_number}/attach/',
                             {'file': SimpleUploadedFile('a.jpg', JPEG), 'note': 'front door'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self._attachments().get().note, 'front door')
