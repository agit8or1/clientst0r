"""Maintenance fixes for vault authorization gaps (51.146–51.148).

* 51.147: a personal (My Vault) entry is visible only to its owner in every
  view, picker, panel, export, notification and API — superusers included.
* 51.148: the REST API refuses to move an entry to another organization.
* 51.146: the Bitwarden import never writes secret-bearing data to the
  plaintext `notes` / `custom_fields` columns; previously imported values are
  moved by `manage.py vault_reencrypt_bitwarden_imports` (dry run default).
"""
import json
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role
from api.models import APIKey, APIKeyScope
from core.models import Organization
from vault.models import Password, PasswordFolder
from vault.permissions import is_visible_personal, personal_scope, visible_passwords
from vault.tests_extension_gate import TEST_MIDDLEWARE

PERSONAL_TITLE = 'zz-personal-entry-title-51147'
SHARED_TITLE = 'zz-shared-entry-title-51147'


def _login(client, user, org=None):
    client.force_login(user)
    s = client.session
    s['2fa_prompted'] = True
    if org is not None:
        s['current_organization_id'] = org.id
    s.save()


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False,
                   HIBP_CHECK_ON_SAVE=False, HIBP_ENABLED=False)
class PersonalEntryIsolationTests(TestCase):
    """Isolation matrix: owner, same-customer owner-role member, superuser
    (customer view and global view) against another user's personal entry."""

    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Gap Org', slug='gap-org-51147')
        cls.owner = User.objects.create_user('gap-owner', password='pw', email='owner@gap.example')
        cls.member = User.objects.create_user('gap-member', password='pw', email='member@gap.example')
        cls.su = User.objects.create_superuser('gap-su', 'su@gap.example', 'pw')
        for u in (cls.owner, cls.member):
            Membership.objects.create(user=u, organization=cls.org, role=Role.OWNER, is_active=True)
        cls.personal = Password(organization=cls.org, title=PERSONAL_TITLE, username='personal-user',
                                url='https://personal.example', notes='personal plain note',
                                is_personal=True, personal_owner=cls.owner)
        cls.personal.set_password('personal-secret-1')
        cls.personal.set_otp_secret('JBSWY3DPEHPK3PXPJBSWY3DP')
        cls.personal.save()
        cls.shared = Password(organization=cls.org, title=SHARED_TITLE)
        cls.shared.set_password('shared-secret-1')
        cls.shared.save()
        cls.orphan = Password(organization=cls.org, title='zz-orphan-personal', is_personal=True)
        cls.orphan.set_password('x')
        cls.orphan.save()

    def setUp(self):
        cache.clear()
        self.c = Client()

    # -- helper ---------------------------------------------------------------
    def test_visible_passwords_only_own_personal(self):
        self.assertEqual(set(visible_passwords(self.owner).values_list('title', flat=True)),
                         {PERSONAL_TITLE, SHARED_TITLE})
        for user in (self.member, self.su):
            titles = set(visible_passwords(user).values_list('title', flat=True))
            self.assertNotIn(PERSONAL_TITLE, titles, user.username)
            self.assertNotIn('zz-orphan-personal', titles, user.username)
            self.assertIn(SHARED_TITLE, titles, user.username)
        self.assertTrue(is_visible_personal(self.owner, self.personal))
        self.assertFalse(is_visible_personal(self.member, self.personal))
        self.assertFalse(is_visible_personal(self.su, self.personal))
        self.assertTrue(is_visible_personal(self.member, self.shared))
        self.assertFalse(personal_scope(self.owner).filter(pk=self.orphan.pk).exists())

    # -- web ------------------------------------------------------------------
    def _web_paths(self):
        pk = self.personal.pk
        return [
            ('get', reverse('vault:password_detail', args=[pk])),
            ('get', reverse('vault:password_edit', args=[pk])),
            ('get', reverse('vault:password_delete', args=[pk])),
            ('post', reverse('vault:password_reveal', args=[pk])),
            ('post', reverse('vault:password_reveal', args=[pk]) + '?field=secure_notes'),
            ('get', reverse('vault:generate_otp', args=[pk])),
            ('get', reverse('vault:password_qrcode', args=[pk])),
            ('post', reverse('vault:password_test_breach', args=[pk])),
            ('post', reverse('vault:password_request_reveal', args=[pk])),
            ('post', reverse('vault:password_break_glass', args=[pk])),
        ]

    def _assert_hidden(self, user, org):
        _login(self.c, user, org)
        for method, path in self._web_paths():
            with self.subTest(user=user.username, org=bool(org), path=path):
                resp = getattr(self.c, method)(path)
                self.assertIn(resp.status_code, (403, 404))
                body = resp.content.decode(errors='replace')
                self.assertNotIn(PERSONAL_TITLE, body)
                self.assertNotIn('personal-secret-1', body)
                self.assertNotIn('personal plain note', body)
        rows = self.c.get(reverse('vault:password_list_datatables')).json()['data']
        text = json.dumps(rows)
        self.assertNotIn(PERSONAL_TITLE, text)
        self.assertIn(SHARED_TITLE, text)
        self.assertTrue(Password.objects.filter(pk=self.personal.pk).exists())

    def test_member_of_same_customer_cannot_reach_it(self):
        self._assert_hidden(self.member, self.org)

    def test_superuser_customer_view_cannot_reach_it(self):
        self._assert_hidden(self.su, self.org)

    def test_superuser_global_view_cannot_reach_it(self):
        self._assert_hidden(self.su, None)

    def test_owner_still_reaches_it(self):
        _login(self.c, self.owner, self.org)
        self.assertEqual(self.c.get(reverse('vault:password_detail', args=[self.personal.pk])).status_code, 200)
        rows = json.dumps(self.c.get(reverse('vault:password_list_datatables')).json()['data'])
        self.assertIn(PERSONAL_TITLE, rows)

    # -- REST / GraphQL --------------------------------------------------------
    def test_rest_api_hides_it_from_others(self):
        _, key = APIKey.create_key(organization=self.org, user=self.member, name='gap',
                                   role=Role.OWNER, scope=APIKeyScope.SINGLE)
        c = Client(HTTP_AUTHORIZATION=f'Bearer {key}')
        listing = c.get('/api/passwords/').content.decode()
        self.assertNotIn(PERSONAL_TITLE, listing)
        self.assertEqual(c.get(f'/api/passwords/{self.personal.pk}/').status_code, 404)

    # -- other consumers -------------------------------------------------------
    def test_kpi_panel_and_pickers_hide_it(self):
        from core.kpi_registry import r_passwords
        request = RequestFactory().get('/')
        request.user = self.member
        self.assertNotIn(PERSONAL_TITLE, set(r_passwords(request, self.org).values_list('title', flat=True)))

        from datetime import timedelta
        from django.utils import timezone
        from core.dashboard_panels import _expiring_rows
        Password.objects.filter(pk__in=[self.personal.pk, self.shared.pk]).update(
            expires_at=timezone.now() + timedelta(days=3))
        titles = ' '.join(r.title for r in _expiring_rows(self.org, self.member))
        self.assertNotIn(PERSONAL_TITLE, titles)
        self.assertIn(SHARED_TITLE, titles)
        self.assertIn(PERSONAL_TITLE, ' '.join(r.title for r in _expiring_rows(self.org, self.owner)))

    def test_admin_export_leaves_personal_entries_out(self):
        _login(self.c, self.su, self.org)
        resp = self.c.post(reverse('core:export_data'), {'type': 'passwords', 'format': 'json', 'confirm_password': 'pw'})
        body = resp.content.decode(errors='replace')
        self.assertIn(SHARED_TITLE, body)
        self.assertNotIn(PERSONAL_TITLE, body)

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_expiry_email_goes_to_owner_only(self):
        from datetime import timedelta
        from django.utils import timezone
        from core.models import SystemSetting
        from core.management.commands.run_scheduler import Command
        s = SystemSetting.get_settings()
        s.notify_on_password_expiry = True
        s.save()
        Password.objects.filter(pk__in=[self.personal.pk, self.shared.pk]).update(
            expires_at=timezone.now() + timedelta(days=1), expiry_notification_sent=False)
        cmd = Command(stdout=StringIO())
        with patch('core.mailer.get_smtp_connection', return_value=mail.get_connection()):
            cmd.run_vault_password_expiry()
        for message in mail.outbox:
            if PERSONAL_TITLE in message.body:
                self.assertEqual(message.to, ['owner@gap.example'])
        self.assertTrue(any(PERSONAL_TITLE in m.body for m in mail.outbox))
        self.assertFalse(any(PERSONAL_TITLE in m.body and m.to != ['owner@gap.example'] for m in mail.outbox))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False,
                   HIBP_CHECK_ON_SAVE=False, HIBP_ENABLED=False)
class RestMoveRefusedTests(TestCase):
    def setUp(self):
        self.org_a = Organization.objects.create(name='Move A', slug='move-a-51148')
        self.org_b = Organization.objects.create(name='Move B', slug='move-b-51148')
        self.user = User.objects.create_user('move-user', password='pw')
        Membership.objects.create(user=self.user, organization=self.org_a, role=Role.OWNER, is_active=True)
        Membership.objects.create(user=self.user, organization=self.org_b, role=Role.OWNER, is_active=True)
        self.pw = Password(organization=self.org_a, title='move-me')
        self.pw.set_password('move-secret-1')
        self.pw.save()
        _, key = APIKey.create_key(organization=self.org_a, user=self.user, name='mv',
                                   role=Role.OWNER, scope=APIKeyScope.ALL)
        self.c = Client(HTTP_AUTHORIZATION=f'Bearer {key}')

    def _patch(self, data):
        return self.c.patch(f'/api/passwords/{self.pw.pk}/', data=json.dumps(data),
                            content_type='application/json')

    def test_move_refused_even_with_edit_in_both(self):
        resp = self._patch({'organization': self.org_b.pk, 'title': 'moved'})
        self.assertEqual(resp.status_code, 400)
        self.assertIn('organization', resp.json())
        self.pw.refresh_from_db()
        self.assertEqual(self.pw.organization_id, self.org_a.pk)
        self.assertEqual(self.pw.title, 'move-me')
        self.assertEqual(self.pw.get_password(), 'move-secret-1')

    def test_move_refused_with_view_only_target(self):
        from accounts.models import RoleTemplate
        view_only = RoleTemplate.objects.create(name='view-only', organization=self.org_b, vault_view=True,
                                                vault_edit=False, vault_create=False, api_access=True)
        Membership.objects.filter(user=self.user, organization=self.org_b).update(role_template=view_only)
        self.assertEqual(self._patch({'organization': self.org_b.pk}).status_code, 400)
        self.pw.refresh_from_db()
        self.assertEqual(self.pw.organization_id, self.org_a.pk)

    def test_same_organization_and_ordinary_edits_still_work(self):
        resp = self._patch({'organization': self.org_a.pk, 'title': 'renamed'})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.pw.refresh_from_db()
        self.assertEqual(self.pw.title, 'renamed')


BW_EXPORT = {
    'folders': [{'id': 'f1', 'name': 'Ops'}],
    'items': [
        {'type': 1, 'name': 'bw-login', 'folderId': 'f1', 'notes': 'login note recovery-1111',
         'login': {'username': 'admin', 'password': 'bw-login-pass', 'uris': [{'uri': 'https://bw.example'}]},
         'fields': [{'name': 'Region', 'value': 'eu', 'type': 0},
                    {'name': 'Backup PIN', 'value': 'hidden-pin-2222', 'type': 1},
                    {'name': 'Admin', 'value': True, 'type': 2}]},
        {'type': 2, 'name': 'bw-note', 'notes': 'secure note body 3333', 'secureNote': {'type': 0}},
        {'type': 3, 'name': 'bw-card', 'notes': '',
         'card': {'cardholderName': 'Pat Doe', 'brand': 'Visa', 'number': '4111111111111111',
                  'expMonth': '04', 'expYear': '2030', 'code': '987'}},
        {'type': 4, 'name': 'bw-identity', 'notes': 'identity note',
         'identity': {'firstName': 'Pat', 'ssn': '123-45-6789', 'passportNumber': 'P7654321'}},
    ],
}
SECRET_STRINGS = ('recovery-1111', 'hidden-pin-2222', 'secure note body 3333', '4111111111111111',
                  '987', 'Pat Doe', '123-45-6789', 'P7654321', 'identity note')


@override_settings(HIBP_CHECK_ON_SAVE=False, HIBP_ENABLED=False)
class BitwardenImportEncryptionTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='BW Org', slug='bw-org-51146')
        self.user = User.objects.create_superuser('bw-su', 'bw@x.example', 'pw')

    def _import(self, update=False):
        from vault.bitwarden_import import import_bitwarden_json
        stats = import_bitwarden_json(json.dumps(BW_EXPORT), self.org, self.user, update_existing=update)
        self.assertEqual(stats['errors'], [])
        return stats

    def _plaintext_columns(self):
        rows = Password.objects.filter(organization=self.org).values_list('notes', 'custom_fields')
        return json.dumps([[n, c] for n, c in rows])

    def test_no_secret_in_plaintext_columns(self):
        self.assertEqual(self._import()['passwords_created'], 4)
        plain = self._plaintext_columns()
        for secret in SECRET_STRINGS:
            self.assertNotIn(secret, plain, secret)
        login = Password.objects.get(title='bw-login')
        self.assertEqual(login.custom_fields, {'Region': 'eu', 'Admin': 'Yes'})
        self.assertIn('login note recovery-1111', login.get_secure_notes())
        self.assertIn('Backup PIN: hidden-pin-2222', login.get_secure_notes())
        card = Password.objects.get(title='bw-card')
        self.assertEqual(card.custom_fields, {'Brand': 'Visa'})
        self.assertIn('Card Number: 4111111111111111', card.get_secure_notes())
        self.assertIn('CVV: 987', card.get_secure_notes())
        self.assertEqual(card.get_password(), '987')
        ident = Password.objects.get(title='bw-identity')
        self.assertIn('Ssn: 123-45-6789', ident.get_secure_notes())
        self.assertIn('secure note body 3333', Password.objects.get(title='bw-note').get_secure_notes())

    def test_update_existing_moves_old_plaintext_copies(self):
        self._import()
        # Simulate rows written by the old importer.
        login = Password.objects.get(title='bw-login')
        login.notes = 'login note recovery-1111'
        login.custom_fields = {'Region': 'eu', 'Backup PIN': 'hidden-pin-2222'}
        login.save()
        card = Password.objects.get(title='bw-card')
        card.custom_fields = {'Brand': 'Visa', 'Card Number': '4111111111111111', 'CVV': '987'}
        card.save()
        self._import(update=True)
        plain = self._plaintext_columns()
        for secret in SECRET_STRINGS:
            self.assertNotIn(secret, plain, secret)


@override_settings(HIBP_CHECK_ON_SAVE=False, HIBP_ENABLED=False)
class ReencryptBitwardenImportsCommandTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='Re Org', slug='re-org-51146')
        folder = PasswordFolder.objects.create(organization=self.org, name='Old import',
                                               description='Imported from Bitwarden on 2026-01-02')
        self.card = Password(organization=self.org, title='old-card', password_type='credit_card',
                             notes='card plain note 4444',
                             custom_fields={'Brand': 'Visa', 'Card Number': '4111111111111111', 'CVV': '987',
                                            'hibp_scan_frequency': 24})
        self.card.set_password('987')
        self.card.save()
        self.note = Password(organization=self.org, title='old-note', folder=folder,
                             notes='old secure note 5555', password_type='other')
        self.note.set_password('***')
        self.note.save()
        self.manual = Password(organization=self.org, title='manual', notes='ordinary manual note',
                               custom_fields={'hibp_scan_frequency': 24})
        self.manual.set_password('m-1')
        self.manual.set_secure_notes('kept secure')
        self.manual.save()

    def _run(self, *args):
        out = StringIO()
        call_command('vault_reencrypt_bitwarden_imports', *args, stdout=out)
        return out.getvalue()

    def test_dry_run_changes_nothing_and_prints_counts_only(self):
        before = list(Password.objects.order_by('pk').values('notes', 'custom_fields', 'encrypted_notes'))
        out = self._run()
        self.assertIn('Dry run', out)
        self.assertIn('2 entries', out)
        self.assertIn('2 custom field value(s), 2 plaintext note(s)', out)
        for value in ('4111111111111111', '987', '4444', '5555', 'old-card', 'old-note'):
            self.assertNotIn(value, out)
        after = list(Password.objects.order_by('pk').values('notes', 'custom_fields', 'encrypted_notes'))
        self.assertEqual(before, after)

    def test_apply_moves_values_into_secure_notes(self):
        out = self._run('--apply')
        self.assertIn('Moved: 2 entries', out)
        self.assertNotIn('4111111111111111', out)
        self.card.refresh_from_db()
        self.assertEqual(self.card.notes, '')
        self.assertEqual(self.card.custom_fields, {'Brand': 'Visa', 'hibp_scan_frequency': 24})
        body = self.card.get_secure_notes()
        self.assertIn('card plain note 4444', body)
        self.assertIn('Card Number: 4111111111111111', body)
        self.assertIn('CVV: 987', body)
        self.note.refresh_from_db()
        self.assertEqual(self.note.notes, '')
        self.assertIn('old secure note 5555', self.note.get_secure_notes())
        self.manual.refresh_from_db()
        self.assertEqual(self.manual.notes, 'ordinary manual note')
        self.assertEqual(self.manual.get_secure_notes(), 'kept secure')
        # Idempotent.
        self.assertIn('Moved: 0 entries', self._run('--apply'))

    def test_created_by_window_selects_unmarked_imports(self):
        user = User.objects.create_user('re-importer', password='pw')
        loose = Password(organization=self.org, title='loose-note', notes='loose note 6666', created_by=user)
        loose.set_password('***')
        loose.save()
        self._run('--apply')
        loose.refresh_from_db()
        self.assertEqual(loose.notes, 'loose note 6666')
        self._run('--apply', '--created-by', 're-importer', '--created-after', '2000-01-01')
        loose.refresh_from_db()
        self.assertEqual(loose.notes, '')
        self.assertIn('loose note 6666', loose.get_secure_notes())
