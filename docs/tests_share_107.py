"""107.2: document share links (time-limited, revocable, read-only, hashed token, password, view limit, audit,
redaction, rate limit, customer isolation) and the document attachments panel."""
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role
from audit.models import AuditLog
from core.models import Organization
from docs import share
from docs.models import Document, DocumentShareLink
from docs.share_models import MAX_FAILED_PASSWORDS
from docs.tests import _TEST_MIDDLEWARE
from files.models import Attachment
from psa.tests._base import _make_msp_tech

BODY = ('Visible runbook text.\n\n:::internal\nINTERNALNOTE tech only\n:::\n\n'
        'The admin password: hunter2222 stays with the vault.\n\n'
        '[Open the entry](/vault/passwords/5/) for the rest.\n')


def _login(client, user, org):
    client.force_login(user)
    s = client.session
    s['2fa_prompted'] = True
    s['current_organization_id'] = org.pk
    s.save()


def _staff(name, org, role=Role.OWNER):
    user = _make_msp_tech(User.objects.create_user(name, password='pw'))
    Membership.objects.create(user=user, organization=org, role=role)
    return user


@override_settings(MIDDLEWARE=_TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ShareBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Share A', slug='share-a')
        cls.other = Organization.objects.create(name='Share B', slug='share-b')
        cls.staff = _staff('share-staff', cls.org)
        cls.reader = _staff('share-reader', cls.org, Role.READONLY)
        cls.other_staff = _staff('share-other', cls.other)
        cls.customer = User.objects.create_user('share-customer', password='pw')
        Membership.objects.create(user=cls.customer, organization=cls.org, role=Role.EDITOR)
        cls.doc = Document.objects.create(organization=cls.org, title='Runbook', slug='runbook', body=BODY,
                                          content_type='markdown', created_by=cls.staff)

    def setUp(self):
        cache.clear()

    def staff_client(self, user=None, org=None):
        c = Client()
        _login(c, user or self.staff, org or self.org)
        return c

    def make_link(self, **kw):
        link, raw = share.create_link(self.staff, self.doc, **kw)
        return link, raw

    def public(self, raw):
        return Client().get(reverse('doc_share:view', args=[raw]))


class CreateAndViewTests(ShareBase):
    def test_create_shows_url_once_and_stores_only_a_hash(self):
        resp = self.staff_client().post(reverse('docs:document_shares', args=[self.doc.pk]),
                                        {'hours': '24', 'label': 'Acme IT', 'password': 'longenough1'})
        self.assertEqual(resp.status_code, 200)
        url = resp.context['new_url']
        raw = url.rsplit('/', 2)[-2]
        link = DocumentShareLink.objects.get()
        self.assertEqual(link.token_hash, share.hash_token(raw))
        self.assertNotIn(raw, link.token_hash)
        self.assertNotEqual(link.password_hash, 'longenough1')
        self.assertTrue(link.password_hash.startswith(('pbkdf2', 'argon2', 'bcrypt', 'scrypt')))
        self.assertEqual(link.organization, self.org)
        again = self.staff_client().get(reverse('docs:document_shares', args=[self.doc.pk]))
        self.assertNotContains(again, raw)
        self.assertContains(again, link.token_prefix)
        entry = AuditLog.objects.get(object_type='docs.DocumentShareLink', action='create')
        self.assertNotIn(raw, entry.description + str(entry.extra_data))

    def test_public_page_is_read_only_redacted_and_counted(self):
        link, raw = self.make_link()
        resp = self.public(raw)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Visible runbook text')
        for hidden in ('INTERNALNOTE', 'hunter2222', '/vault/'):
            self.assertNotContains(resp, hidden)
        self.assertContains(resp, 'Open the entry')
        self.assertIn('no-store', resp['Cache-Control'])
        self.assertEqual(resp['Referrer-Policy'], 'no-referrer')
        self.assertIn('noindex', resp['X-Robots-Tag'])
        link.refresh_from_db()
        self.assertEqual(link.view_count, 1)
        self.assertIsNotNone(link.last_viewed_at)
        log = AuditLog.objects.get(object_type='docs.DocumentShareLink', action='read')
        self.assertNotIn(raw, log.path + log.description)
        self.assertEqual(Client().post(reverse('doc_share:view', args=[raw])).status_code, 302)

    def test_version_link_shows_that_version_only(self):
        self.doc.body = 'Changed text'
        self.doc.save()
        v1 = self.doc.versions.get(version_number=1)
        _, raw = self.make_link(version=v1)
        resp = self.public(raw)
        self.assertContains(resp, 'Visible runbook text')
        self.assertNotContains(resp, 'Changed text')
        _, raw_now = self.make_link()
        self.assertContains(self.public(raw_now), 'Changed text')

    def test_dead_links_all_answer_alike(self):
        expired, raw_expired = self.make_link()
        DocumentShareLink.objects.filter(pk=expired.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
        revoked, raw_revoked = self.make_link()
        share.revoke_link(revoked, self.staff)
        _used, raw_used = self.make_link(max_views=1)
        self.assertEqual(self.public(raw_used).status_code, 200)
        bodies = set()
        for raw in (raw_expired, raw_revoked, raw_used, 'x' * 43, 'a' * 500):
            resp = self.public(raw)
            self.assertEqual(resp.status_code, 404, raw[:8])
            bodies.add(resp.content)
        self.assertEqual(len(bodies), 1)

    def test_document_leaving_live_state_ends_the_link(self):
        _, raw = self.make_link()
        Document.objects.filter(pk=self.doc.pk).update(is_archived=True)
        self.assertEqual(self.public(raw).status_code, 404)
        Document.objects.filter(pk=self.doc.pk).update(is_archived=False, is_published=False)
        self.assertEqual(self.public(raw).status_code, 404)

    def test_view_limit_is_enforced(self):
        _, raw = self.make_link(max_views=2)
        self.assertEqual([self.public(raw).status_code for _ in range(3)], [200, 200, 404])

    def test_rate_limit(self):
        codes = [self.public('z' * 43).status_code for _ in range(70)]
        self.assertIn(429, codes)
        self.assertEqual(codes[0], 404)


class PasswordTests(ShareBase):
    def test_password_gate_and_unlock(self):
        link, raw = self.make_link(password='correct horse')
        c = Client()
        url = reverse('doc_share:view', args=[raw])
        gate = c.get(url)
        self.assertContains(gate, 'password')
        self.assertNotContains(gate, 'Visible runbook')
        link.refresh_from_db()
        self.assertEqual(link.view_count, 0)
        wrong = c.post(url, {'password': 'nope nope nope'})
        self.assertEqual(wrong.status_code, 401)
        self.assertNotContains(wrong, 'Visible runbook', status_code=401)
        ok = c.post(url, {'password': 'correct horse'})
        self.assertEqual(ok.status_code, 302)
        self.assertContains(c.get(url), 'Visible runbook')
        self.assertNotContains(Client().get(url), 'Visible runbook')

    def test_too_many_wrong_passwords_lock_the_link(self):
        link, raw = self.make_link(password='correct horse')
        url = reverse('doc_share:view', args=[raw])
        for _ in range(MAX_FAILED_PASSWORDS):
            cache.clear()
            Client().post(url, {'password': 'wrong wrong'})
        link.refresh_from_db()
        self.assertEqual(link.status(), 'locked')
        cache.clear()
        c = Client()
        self.assertEqual(c.post(url, {'password': 'correct horse'}).status_code, 404)
        self.assertEqual(c.get(url).status_code, 404)
        self.assertTrue(AuditLog.objects.filter(object_type='docs.DocumentShareLink', success=False).exists())


class StaffAccessTests(ShareBase):
    def url(self, name='docs:document_shares', *extra):
        return reverse(name, args=[self.doc.pk, *extra])

    def test_revoke_stops_the_link_and_is_audited(self):
        link, raw = self.make_link()
        resp = self.staff_client().post(self.url('docs:document_share_revoke', link.pk))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.public(raw).status_code, 404)
        self.assertTrue(AuditLog.objects.filter(object_type='docs.DocumentShareLink', action='update').exists())

    def test_only_people_who_may_edit_can_share(self):
        for user in (self.reader, self.customer):
            c = self.staff_client(user)
            self.assertIn(c.get(self.url()).status_code, (403, 404), user.username)
            self.assertIn(c.post(self.url(), {'hours': '1'}).status_code, (403, 404), user.username)
        self.assertEqual(DocumentShareLink.objects.count(), 0)

    def test_other_customer_staff_cannot_see_create_or_revoke(self):
        link, _raw = self.make_link()
        c = self.staff_client(self.other_staff, self.other)
        self.assertEqual(c.get(self.url()).status_code, 404)
        self.assertEqual(c.post(self.url(), {'hours': '1'}).status_code, 404)
        self.assertEqual(c.post(self.url('docs:document_share_revoke', link.pk)).status_code, 404)
        link.refresh_from_db()
        self.assertIsNone(link.revoked_at)

    def test_revoke_needs_the_links_own_document(self):
        other_doc = Document.objects.create(organization=self.org, title='Other', slug='other', body='x',
                                            content_type='markdown')
        link, _ = self.make_link()
        resp = self.staff_client().post(reverse('docs:document_share_revoke', args=[other_doc.pk, link.pk]))
        self.assertEqual(resp.status_code, 404)

    def test_revoke_is_post_only(self):
        link, _ = self.make_link()
        self.assertEqual(self.staff_client().get(self.url('docs:document_share_revoke', link.pk)).status_code, 405)

    def test_not_shareable_documents(self):
        cases = {
            'global': {'is_global': True}, 'template': {'is_template': True},
            'draft': {'is_published': False}, 'archived': {'is_archived': True},
            'file': {'content_type': 'file'},
        }
        for name, kw in cases.items():
            doc = Document.objects.create(organization=self.org, title=name, slug=f'n-{name}', body='b',
                                          content_type=kw.pop('content_type', 'markdown'), **kw)
            resp = self.staff_client().post(reverse('docs:document_shares', args=[doc.pk]), {'hours': '24'})
            self.assertEqual(resp.status_code, 200, name)
            self.assertTrue(resp.context['blocker'], name)
        self.assertEqual(DocumentShareLink.objects.count(), 0)

    def test_input_is_validated(self):
        c = self.staff_client()
        for bad in ({'password': 'short'}, {'max_views': '0'}, {'max_views': 'x'}, {'version': '99'}):
            c.post(self.url(), {'hours': '24', **bad})
        self.assertEqual(DocumentShareLink.objects.count(), 0)

    def test_lifetime_is_capped(self):
        link, _ = share.create_link(self.staff, self.doc, hours=24 * 3650)
        self.assertLessEqual(link.expires_at - timezone.now(), timedelta(hours=share.MAX_HOURS, minutes=1))

    def test_share_button_only_for_those_who_may_share(self):
        self.assertContains(self.staff_client().get(reverse('docs:document_detail', args=['runbook'])),
                            reverse('docs:document_shares', args=[self.doc.pk]))
        self.assertNotContains(self.staff_client(self.reader).get(reverse('docs:document_detail', args=['runbook'])),
                               reverse('docs:document_shares', args=[self.doc.pk]))


class AttachmentTests(ShareBase):
    def upload(self, client, name='notes.txt', data=b'hello', doc=None):
        doc = doc or self.doc
        return client.post(reverse('docs:document_attachment_upload', args=[doc.pk]),
                           {'file': SimpleUploadedFile(name, data, content_type='text/plain'),
                            'description': 'Site notes'})

    def test_upload_list_download_delete(self):
        c = self.staff_client()
        resp = self.upload(c)
        self.assertEqual(resp.status_code, 302)
        att = Attachment.objects.get(entity_type='document', entity_id=self.doc.pk)
        self.assertEqual((att.organization, att.original_filename, att.uploaded_by), (self.org, 'notes.txt', self.staff))
        detail = c.get(reverse('docs:document_detail', args=['runbook']))
        self.assertContains(detail, 'notes.txt')
        self.assertContains(detail, reverse('files:serve_attachment', args=[att.pk]))
        self.assertEqual(c.get(reverse('files:serve_attachment', args=[att.pk])).status_code, 200)
        self.assertTrue(AuditLog.objects.filter(object_type='files.Attachment', action='create').exists())
        gone = c.post(reverse('docs:document_attachment_delete', args=[self.doc.pk, att.pk]))
        self.assertEqual(gone.status_code, 302)
        self.assertFalse(Attachment.objects.exists())
        self.assertTrue(AuditLog.objects.filter(object_type='files.Attachment', action='delete').exists())

    def test_upload_rules_apply(self):
        c = self.staff_client()
        self.upload(c, 'run.exe', b'MZ')
        self.upload(c, 'fake.png', b'not a png')
        self.upload(c, 'a.js.txt', b'x')
        self.upload(c, 'big.txt', b'x' * (25 * 1024 * 1024 + 1))
        self.assertFalse(Attachment.objects.exists())

    def test_permissions(self):
        for user in (self.reader, self.customer):
            c = self.staff_client(user)
            self.assertIn(self.upload(c).status_code, (403, 404), user.username)
        self.assertFalse(Attachment.objects.exists())

    def test_other_customer_cannot_attach_download_or_delete(self):
        c = self.staff_client()
        self.upload(c)
        att = Attachment.objects.get()
        o = self.staff_client(self.other_staff, self.other)
        self.assertEqual(self.upload(o).status_code, 404)
        self.assertEqual(o.get(reverse('files:serve_attachment', args=[att.pk])).status_code, 404)
        self.assertEqual(o.post(reverse('docs:document_attachment_delete', args=[self.doc.pk, att.pk])).status_code, 404)
        self.assertEqual(Attachment.objects.count(), 1)

    def test_delete_checks_the_documents_own_attachment(self):
        other_doc = Document.objects.create(organization=self.org, title='O', slug='o', body='x',
                                            content_type='markdown')
        c = self.staff_client()
        self.upload(c)
        att = Attachment.objects.get()
        resp = c.post(reverse('docs:document_attachment_delete', args=[other_doc.pk, att.pk]))
        self.assertEqual(resp.status_code, 404)

    def test_shared_page_never_lists_attachments(self):
        self.upload(self.staff_client())
        _, raw = self.make_link()
        self.assertNotContains(self.public(raw), 'notes.txt')
