"""Data export asks for the password again and is never cached; opened Secure
Notes leave an audit entry; issuing API keys is limited per hour."""
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from api.models import APIKey
from audit.models import AuditLog
from core.models import Organization, SecureNote
from psa.tests._base import TEST_MIDDLEWARE

PW = 'pw-export-157!'


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class _Base(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.org = Organization.objects.create(name='Export Co', slug='export-157')
        self.su = User.objects.create_user('export-157', password=PW, is_staff=True, is_superuser=True)
        self.c = Client()
        self.c.force_login(self.su)
        s = self.c.session
        s['current_organization_id'] = self.org.pk
        s.save()


class ExportConfirmationTests(_Base):
    def export(self, **post):
        return self.c.post(reverse('core:export_data'), {'type': 'contacts', 'format': 'json', **post})

    def test_without_or_with_a_wrong_password_nothing_leaves(self):
        for post in ({}, {'confirm_password': 'wrong'}):
            r = self.export(**post)
            self.assertRedirects(r, reverse('core:settings_data_export'), fetch_redirect_response=False)
            self.assertNotIn('Content-Disposition', r)
        self.assertFalse(AuditLog.objects.filter(action='export').exists())
        self.assertEqual(AuditLog.objects.filter(action='login_failed', user=self.su).count(), 1)
        self.assertContains(self.c.get(reverse('core:settings_data_export')), 'Nothing was exported.')

    def test_with_the_password_and_shortly_after(self):
        for post in ({'confirm_password': PW}, {}):
            r = self.export(**post)
            self.assertIn('attachment', r['Content-Disposition'])
            self.assertIn('no-store', r['Cache-Control'])

    def test_an_old_confirmation_does_not_count(self):
        self.export(confirm_password=PW)
        s = self.c.session
        s['tech_access_reauth_at'] -= 301
        s.save()
        self.assertEqual(self.export().status_code, 302)

    def test_the_form_posts_the_fields_the_view_reads(self):
        html = self.c.get(reverse('core:settings_data_export')).content.decode()
        for name in ('type', 'format', 'confirm_password', 'confirm_otp'):
            self.assertIn(f'name="{name}"', html)
        self.assertIn(f'action="{reverse("core:export_data")}"', html)


class SecureNoteAuditTests(_Base):
    def note(self, **kw):
        n = SecureNote(sender=self.su, organization=self.org, title='Router code', **kw)
        n.set_content('hidden-157')
        token = n.generate_access_token() if kw.get('link_only') else None
        n.save()
        return n, token

    def open_link(self, token):
        return Client().post(reverse('core:secure_note_view_link', args=[token]))

    def rows(self, note):
        return AuditLog.objects.filter(object_type='secure_note', object_id=note.pk, action='read',
                                       extra_data__operation='secure_note_view')

    def test_recipient_view(self):
        reader = User.objects.create_user('reader-157', password=PW)
        note, _ = self.note()
        note.recipients.add(reader)
        c = Client()
        c.force_login(reader)
        self.assertContains(c.get(reverse('core:secure_note_detail', args=[note.pk])), 'hidden-157')
        row = self.rows(note).get()
        self.assertEqual((row.user, row.extra_data['via']), (reader, 'recipient'))

    def test_link_view_leaves_neither_the_link_nor_the_title(self):
        note, token = self.note(link_only=True, read_once=True)
        self.assertContains(self.open_link(token), 'hidden-157')
        row = self.rows(note).get()
        stored = ' '.join(map(str, (row.path, row.description, row.object_repr, row.extra_data)))
        self.assertNotIn(token, stored)
        self.assertNotIn('Router code', stored)
        self.assertIsNone(row.user)

    def test_without_an_audit_entry_nothing_is_shown_or_used_up(self):
        note, token = self.note(link_only=True, read_once=True)
        with mock.patch('audit.models.AuditLog.log', side_effect=RuntimeError('down')):
            r = self.open_link(token)
        self.assertEqual(r.status_code, 503)
        self.assertNotContains(r, 'hidden-157', status_code=503)
        note.refresh_from_db()
        self.assertEqual((note.is_deleted, note.read_count), (False, 0))
        self.assertContains(self.open_link(token), 'hidden-157')


class ApiKeyIssueLimitTests(_Base):
    def test_rotation_stops_at_the_hourly_limit(self):
        with mock.patch('api.key_lifecycle.rotate') as rotate:
            rotate.side_effect = lambda key, user, grace, request=None: (key, 'x')
            key, _ = APIKey.create_key(organization=self.org, user=self.su, name='k', role='owner')
            for _ in range(21):
                r = self.c.post(reverse('api:apikey_rotate', args=[key.pk]), {'grace': '24'})
        self.assertEqual(rotate.call_count, 20)
        self.assertEqual(r.status_code, 302)
