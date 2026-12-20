"""Sensitive metadata of standard vault entries — roadmap 151.17.

Real models and views on SQLite with synthetic data: the install policy, sealed
columns with clear attributes, blind indexes per customer, search that matches
encrypted values only exactly and never by ciphertext, the mobile API without
notes search, the conversion command (dry run, apply, decrypt), the policy page
(permission, step-up, audit) and the key rotation of the metadata layer.
"""
from __future__ import annotations

from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role, RoleTemplate
from audit.models import AuditLog
from core.models import Organization
from vault import metadata
from vault import raw_columns
from vault.models import Password
from vault.models_metadata import VaultMetadataPolicy
from vault.tests_extension_gate import TEST_MIDDLEWARE

USERNAME = 'Synthetic-DB-Admin-151'
HOST = 'db151.internal.example.test'
NOTES = 'synthetic metadata notes rack-151'


def set_policy(notes=False, fields=()):
    VaultMetadataPolicy.objects.update_or_create(pk=1, defaults={'notes_encrypted': notes,
                                                                 'encrypted_fields': list(fields)})
    from vault.generation import bump_policy_generation
    bump_policy_generation()
    metadata.clear_cache()


def stored(entry, field):
    return raw_columns.stored_value(Password, entry.pk, field)


class _Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Meta Clinic', slug='meta-151-17-a')
        cls.other = Organization.objects.create(name='Meta Other', slug='meta-151-17-b')

    def setUp(self):
        metadata.clear_cache()

    def tearDown(self):
        metadata.clear_cache()

    def entry(self, org=None, **kw):
        p = Password(organization=org or self.org, title=kw.pop('title', 'DB server'), username=USERNAME,
                     notes=NOTES, database_host=HOST, password_type='database', **kw)
        p.set_password('synthetic-secret-151-17')
        p.save()
        return p


class PolicyStorageTests(_Base):
    def test_default_stores_in_clear_without_index(self):
        p = self.entry()
        self.assertEqual(stored(p, 'username'), USERNAME)
        self.assertEqual(p.username_bidx, '')

    def test_encrypted_columns_are_sealed_and_read_back_in_clear(self):
        set_policy(notes=True, fields=('username', 'database_host'))
        p = self.entry()
        for field, value in (('username', USERNAME), ('notes', NOTES), ('database_host', HOST)):
            raw = stored(p, field)
            self.assertTrue(raw.startswith('enc2$'), field)
            self.assertNotIn(value, raw)
        fresh = Password.objects.get(pk=p.pk)
        self.assertEqual((fresh.username, fresh.notes, fresh.database_host), (USERNAME, NOTES, HOST))
        self.assertEqual(len(fresh.username_bidx), 32)
        self.assertEqual(fresh.database_name_bidx, '')            # empty value, no index
        # update() and bulk_update() seal too
        Password.objects.filter(pk=p.pk).update(username='changed-151')
        self.assertTrue(stored(p, 'username').startswith('enc2$'))
        fresh.notes = 'bulk 151'
        Password.objects.bulk_update([fresh], ['notes'])
        self.assertTrue(stored(p, 'notes').startswith('enc2$'))
        self.assertEqual(Password.objects.get(pk=p.pk).notes, 'bulk 151')

    def test_index_is_per_customer_and_normalised(self):
        set_policy(fields=('username',))
        a, b = self.entry(), self.entry(org=self.other)
        self.assertNotEqual(a.username_bidx, b.username_bidx)
        self.assertEqual(metadata.blind_index(self.org.pk, 'username', '  ' + USERNAME.upper() + ' '), a.username_bidx)
        self.assertNotEqual(metadata.blind_index(self.org.pk, 'ssh_host', USERNAME), a.username_bidx)

    def test_update_fields_save_keeps_the_index_current(self):
        set_policy(fields=('username',))
        p = self.entry()
        p.username = 'renamed-151'
        p.save(update_fields=['username'])
        self.assertEqual(Password.objects.get(pk=p.pk).username_bidx,
                         metadata.blind_index(self.org.pk, 'username', 'renamed-151'))

    def test_policy_change_applies_on_the_next_read_of_the_generation(self):
        p = self.entry()
        self.assertEqual(metadata.encrypted_fields(), frozenset())
        VaultMetadataPolicy.objects.update_or_create(pk=1, defaults={'encrypted_fields': ['username']})
        from vault.generation import bump_policy_generation
        bump_policy_generation()   # what the policy page does; no cache clear needed
        p.save()
        self.assertTrue(stored(p, 'username').startswith('enc2$'))


class SearchTests(_Base):
    def test_exact_match_through_the_index_and_no_partial_match(self):
        set_policy(notes=True, fields=('username',))
        p = self.entry()
        q = Password.objects.filter(metadata.search_q(USERNAME.lower(), ('title', 'username', 'notes')))
        self.assertEqual(list(q), [p])
        self.assertFalse(Password.objects.filter(metadata.search_q('Synthetic-DB', ('username',))).exists())
        self.assertFalse(Password.objects.filter(metadata.search_q('rack-151', ('notes',))).exists())

    def test_ciphertext_is_never_matched_by_substring(self):
        set_policy(notes=True, fields=('username',))
        p = self.entry()
        chunk = stored(p, 'username')[10:16]
        self.assertFalse(Password.objects.filter(metadata.search_q(chunk, ('username', 'notes'))).exists())
        self.assertFalse(Password.objects.filter(metadata.search_q('enc2$', ('username', 'notes'))).exists())
        # after relaxing the policy (rows not converted yet) the ciphertext still does not match
        set_policy()
        self.assertFalse(Password.objects.filter(metadata.search_q(chunk, ('username', 'notes'))).exists())

    def test_plaintext_rows_still_match_by_substring(self):
        p = self.entry()
        self.assertEqual(list(Password.objects.filter(metadata.search_q('DB-Admin', ('username',)))), [p])

    def test_index_does_not_match_across_customers(self):
        set_policy(fields=('username',))
        self.entry()
        other = self.entry(org=self.other)
        got = Password.objects.filter(metadata.search_q(USERNAME, ('username',), organization_ids=[self.other.pk]))
        self.assertEqual(list(got), [other])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SearchSurfaceTests(_Base):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.role = RoleTemplate.objects.create(name='meta full', vault_view=True, vault_view_password=True,
                                               vault_create=True, vault_edit=True)
        cls.tech = User.objects.create_user('meta-tech', 'meta-tech@example.test', 'pw-meta-151!')
        Membership.objects.create(user=cls.tech, organization=cls.org, role=Role.ADMIN, role_template=cls.role)

    def _client(self):
        c = Client()
        c.force_login(self.tech)
        s = c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.pk
        s.save()
        return c

    def test_vault_list_search_uses_the_index(self):
        set_policy(notes=True, fields=('username',))
        self.entry()
        c = self._client()
        url = reverse('vault:password_list_datatables')
        got = c.get(url, {'search[value]': USERNAME, 'draw': 1, 'start': 0, 'length': 10}).json()
        self.assertEqual(got['recordsFiltered'], 1)
        for term in ('rack-151', 'Synthetic-DB'):
            got = c.get(url, {'search[value]': term, 'draw': 1, 'start': 0, 'length': 10}).json()
            self.assertEqual(got['recordsFiltered'], 0, term)

    def test_global_search_finds_exact_username_only(self):
        set_policy(notes=True, fields=('username',))
        p = self.entry(title='Unrelated title 151')
        from django.test import RequestFactory
        from core.search_views import SearchScope
        req = RequestFactory().get('/search/')
        req.user = self.tech
        req.current_organization = self.org
        scope = SearchScope(req)
        self.assertEqual(list(scope.passwords(USERNAME)), [p])
        self.assertEqual(list(scope.passwords('rack-151')), [])

    def test_mobile_search_no_longer_matches_notes(self):
        self.entry(title='Mobile title 151')
        from rest_framework.test import APIRequestFactory, force_authenticate
        from api_mobile import views_vault
        factory = APIRequestFactory()
        for term, expected in (('rack-151', 0), ('Mobile title', 1), (USERNAME, 1)):
            req = factory.get('/api/mobile/vault/', {'search': term})
            force_authenticate(req, user=self.tech)
            resp = views_vault.vault_list_view(req)
            self.assertEqual(resp.status_code, 200, getattr(resp, 'data', None))
            self.assertEqual(resp.data['count'], expected, term)


class CommandTests(_Base):
    def test_dry_run_counts_apply_converts_and_decrypt_all_reverts(self):
        a, b = self.entry(), self.entry(org=self.other)
        set_policy(notes=True, fields=('username', 'database_host'))
        out = StringIO()
        call_command('vault_protect_metadata', stdout=out)
        self.assertIn('dry run: 2 entries checked, 2 to change', out.getvalue())
        self.assertEqual(stored(a, 'username'), USERNAME)             # dry run changed nothing
        out = StringIO()
        call_command('vault_protect_metadata', '--apply', stdout=out)
        for p in (a, b):
            for field in ('username', 'notes', 'database_host'):
                self.assertTrue(stored(p, field).startswith('enc2$'), field)
            fresh = Password.objects.get(pk=p.pk)
            self.assertEqual((fresh.username, fresh.notes, fresh.database_host), (USERNAME, NOTES, HOST))
            self.assertEqual(fresh.username_bidx, metadata.blind_index(p.organization_id, 'username', USERNAME))
        self.assertNotIn(USERNAME, out.getvalue())
        self.assertTrue(AuditLog.objects.filter(extra_data__operation='vault_protect_metadata').exists())
        # idempotent
        out = StringIO()
        call_command('vault_protect_metadata', stdout=out)
        self.assertIn('0 to change', out.getvalue())
        # back to clear
        call_command('vault_protect_metadata', '--apply', '--decrypt-all', stdout=StringIO())
        self.assertEqual(stored(a, 'username'), USERNAME)
        self.assertEqual(Password.objects.get(pk=a.pk).username_bidx, '')

    def test_host_proof_entries_are_skipped(self):
        p = self.entry()
        Password.objects.filter(pk=p.pk).update(protection='host_proof')
        set_policy(fields=('username',))
        out = StringIO()
        call_command('vault_protect_metadata', '--apply', stdout=out)
        self.assertIn('0 entries checked', out.getvalue())

    def test_report_counts_encrypted_and_clear(self):
        set_policy(notes=True, fields=('username',))
        self.entry()
        from vault.metadata_report import build_report
        rep = build_report()
        self.assertEqual((rep['clear']['username'], rep['encrypted']['username']), (0, 1))
        self.assertEqual((rep['clear']['database_host'], rep['encrypted']['notes']), (1, 1))
        self.assertEqual(rep['policy_encrypted_fields'], ['notes', 'username'])


class KeyRotationTests(_Base):
    def test_rotate_encryption_key_reseals_metadata_and_recomputes_indexes(self):
        import base64
        import os
        set_policy(notes=True, fields=('username',))
        p = self.entry()
        old_raw = stored(p, 'username')
        new_key = base64.b64encode(os.urandom(32)).decode()
        call_command('rotate_encryption_key', '--new-key', new_key, stdout=StringIO())
        from vault import encryption as v1
        with v1.using_master_keys(new_key, [new_key]):
            fresh = Password.objects.get(pk=p.pk)
            self.assertEqual((fresh.username, fresh.notes), (USERNAME, NOTES))
            self.assertEqual(fresh.username_bidx, metadata.blind_index(self.org.pk, 'username', USERNAME))
            self.assertEqual(list(Password.objects.filter(metadata.search_q(USERNAME, ('username',)))), [fresh])
        self.assertNotEqual(stored(p, 'username'), old_raw)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PolicyPageTests(_Base):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.admin = User.objects.create_superuser('meta-admin', 'meta-admin@example.test', 'pw-meta-admin-151!')
        cls.tech = User.objects.create_user('meta-tech2', 'meta-tech2@example.test', 'pw-meta-151!')

    def _client(self, user, step_up=True):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        if step_up:
            s['tech_access_reauth_at'] = int(timezone.now().timestamp())
        s.save()
        return c

    def test_admin_with_step_up_saves_and_it_is_audited(self):
        c = self._client(self.admin)
        self.assertEqual(c.get(reverse('vault:metadata_policy')).status_code, 200)
        r = c.post(reverse('vault:metadata_policy'), {'notes_encrypted': 'on',
                                                      'encrypted_fields': ['username', 'bogus']})
        self.assertEqual(r.status_code, 302)
        row = VaultMetadataPolicy.objects.get(pk=1)
        self.assertEqual((row.notes_encrypted, row.encrypted_fields), (True, ['username']))
        self.assertTrue(AuditLog.objects.filter(extra_data__operation='vault_metadata_policy').exists())
        self.assertEqual(metadata.encrypted_fields(), frozenset({'notes', 'username'}))

    def test_without_step_up_nothing_changes(self):
        c = self._client(self.admin, step_up=False)
        c.post(reverse('vault:metadata_policy'), {'notes_encrypted': 'on'})
        self.assertFalse(VaultMetadataPolicy.objects.exists())

    def test_non_admin_is_refused(self):
        c = self._client(self.tech)
        self.assertEqual(c.get(reverse('vault:metadata_policy')).status_code, 403)
        self.assertEqual(c.post(reverse('vault:metadata_policy'), {'notes_encrypted': 'on'}).status_code, 403)
        self.assertFalse(VaultMetadataPolicy.objects.exists())


class CredentialHistoryTests(TestCase):
    """No model keeps earlier secrets or metadata of a vault entry, so there is
    no credential history to encrypt (151.17). The only earlier copies are the
    151.18 rollback rows, which hold ciphertext. This fails if a history model
    appears without being added to the metadata protection."""

    def test_no_vault_model_stores_history(self):
        from django.apps import apps
        names = [m.__name__.lower() for m in apps.get_app_config('vault').get_models()]
        self.assertFalse([n for n in names if 'history' in n or 'version' in n and 'conversion' not in n], names)
