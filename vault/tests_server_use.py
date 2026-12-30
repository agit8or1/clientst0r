"""151.9 (WP-02c): background, server-use and export paths through the policy.

Scheduled breach scan and network-configuration collector through
vault.server_use (lockdown, classification, host-proof, one durable audit
row per job before any decryption, refusals audited and visible); password
export through decide(action='export'); Django admin and vault attachments;
disclose() requires an AccessRequest; license keys written with envelope v3
reveal correctly on every channel that reveals license keys (web, REST).

Synthetic customers, users and credentials only. The HaveIBeenPwned lookup
and the SSH transport are replaced (network), never the policy or the audit.
"""
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client, RequestFactory, TestCase, override_settings

from accounts.models import Membership, Role
from api.tests_view_permissions import TEST_MIDDLEWARE
from audit.models import AuditLog
from core.models import Organization
from vault import policy_state
from vault.models import Password, PasswordBreachCheck
from vault.models_security import VaultLockdown, VaultSuspension

SECRET = 'synthetic-server-use-151-9'


def _entry(org, title='Switch admin', secret=SECRET, **extra):
    p = Password(organization=org, title=title, username='admin', **extra)
    p.set_password(secret)
    p.save()
    return p


class _Base(TestCase):
    def setUp(self):
        cache.clear()
        policy_state.clear_snapshot_cache()
        self.org = Organization.objects.create(name='Server Use A', slug='su-a-151-9')
        self.org2 = Organization.objects.create(name='Server Use B', slug='su-b-151-9')

    def tearDown(self):
        policy_state.clear_snapshot_cache()

    def lockdown(self, **fields):
        row = VaultLockdown.objects.create(**fields)
        policy_state.clear_snapshot_cache()
        return row

    def server_use_rows(self):
        return AuditLog.objects.filter(extra_data__operation='vault_server_use')


class BreachScanServerUseTests(_Base):
    def setUp(self):
        super().setUp()
        self.ok = _entry(self.org, 'Ok entry')
        self.ok2 = _entry(self.org, 'Ok entry two')
        self.critical = _entry(self.org, 'Critical entry', classification='critical')
        self.host_proof = _entry(self.org, 'Host-proof entry', protection='host_proof')
        self.locked = _entry(self.org2, 'Locked customer entry')

    def scan(self):
        out = StringIO()
        with patch('vault.breach_checker.PasswordBreachChecker.check_password', return_value=(False, 0)) as check:
            call_command('check_password_breaches', '--force', stdout=out)
        return out.getvalue(), check

    def test_skips_refused_entries_and_writes_one_audit_row(self):
        self.lockdown(scope='customer', organization=self.org2)
        out, check = self.scan()
        checked = {c.password_id for c in PasswordBreachCheck.objects.all()}
        self.assertEqual(checked, {self.ok.pk, self.ok2.pk})
        self.assertEqual(check.call_count, 2)
        rows = self.server_use_rows()
        self.assertEqual(rows.count(), 1)
        data = rows.get().extra_data
        self.assertEqual((data['job'], data['channel'], data['counted'], data['permitted']),
                         ('breach_scan', 'system', False, 2))
        self.assertEqual(data['refused'], {'channel_not_allowed': 1, 'host_proof': 1, 'lockdown_active': 1})
        self.assertEqual(data['refused_ids']['lockdown_active'], [self.locked.pk])
        # Visible: the output names the refusals by code and id, never a title or secret.
        self.assertIn('lockdown_active', out)
        self.assertIn(str(self.host_proof.pk), out)
        for text in (out, str(data)):
            self.assertNotIn(SECRET, text)
            self.assertNotIn('Critical entry', text)

    def test_audit_row_is_written_before_any_decryption_and_its_failure_stops_the_job(self):
        from django.core.management.base import CommandError
        with patch('audit.guard._write', side_effect=RuntimeError('audit down')), \
                patch('vault.models.Password.get_password') as reader:
            with self.assertRaises(CommandError):
                self.scan()
        reader.assert_not_called()
        self.assertEqual(PasswordBreachCheck.objects.count(), 0)

    def test_install_lockdown_stops_the_scan(self):
        self.lockdown(scope='install')
        _out, check = self.scan()
        check.assert_not_called()
        self.assertEqual(self.server_use_rows().get().extra_data['permitted'], 0)

    def test_single_customer_run_is_filed_under_that_customer(self):
        out = StringIO()
        with patch('vault.breach_checker.PasswordBreachChecker.check_password', return_value=(True, 7)):
            call_command('check_password_breaches', '--force', '--password-id', str(self.ok.pk), stdout=out)
        self.assertEqual(self.server_use_rows().get().organization_id, self.org.pk)
        self.assertIn(f'vault entry {self.ok.pk}', out.getvalue())
        self.assertNotIn('Ok entry', out.getvalue())

    def test_lockdown_starting_mid_run_stops_the_next_read(self):
        from vault.server_use import ServerUse, ServerUseRefused
        use = ServerUse('t', description='test job')
        allowed = use.screen([self.ok, self.ok2])
        use.begin()
        self.assertEqual(use.read(allowed[0], allowed[0].get_password), SECRET)
        self.lockdown(scope='install')
        with self.assertRaises(ServerUseRefused):
            use.read(allowed[1], allowed[1].get_password)
        self.assertEqual(use.summary()['refused'], {'lockdown_active': 1})

    def test_read_without_begin_decrypts_nothing(self):
        from vault.server_use import ServerUse, ServerUseAuditError
        use = ServerUse('t', description='test job')
        use.screen([self.ok])
        with patch('vault.models.Password.get_password') as reader:
            with self.assertRaises(ServerUseAuditError):
                use.read(self.ok, reader)
        reader.assert_not_called()


class NetconfigServerUseTests(_Base):
    def setUp(self):
        super().setUp()
        from assets.models import Asset
        from netconfig.models import BackupTarget
        from netconfig.tests import PINNED_KEY
        self.asset = Asset.objects.create(organization=self.org, name='edge-sw-1519', asset_type='switch')
        self.cred = _entry(self.org)
        self.target = BackupTarget.objects.create(asset=self.asset, host='10.15.9.2', username='admin',
                                                  credential=self.cred, adapter='cisco_ios', **PINNED_KEY)

    def collect(self, user=None):
        from netconfig.collector import collect_target
        with patch('netconfig.collector.collect_over_ssh', return_value=('hostname edge\n', '')) as ssh:
            return collect_target(self.target, user=user), ssh

    def test_allowed_collection_is_audited_once_before_the_read(self):
        result, ssh = self.collect()
        self.assertTrue(result['ok'], result)
        self.assertEqual(ssh.call_args[0][1], SECRET)
        row = self.server_use_rows().get()
        self.assertEqual((row.organization_id, row.extra_data['job'], row.extra_data['target_id']),
                         (self.org.pk, 'netconfig_collect', self.target.pk))

    def test_refused_during_lockdown_visible_and_audited(self):
        self.lockdown(scope='customer', organization=self.org)
        with patch('vault.models.Password.get_password') as reader:
            result, ssh = self.collect()
        reader.assert_not_called()
        ssh.assert_not_called()
        self.assertFalse(result['ok'])
        self.target.refresh_from_db()
        self.assertIn('locked down', self.target.last_error)
        self.assertFalse(self.server_use_rows().exists())
        denied = AuditLog.objects.filter(action='vault_access_denied', object_id=self.cred.pk).get()
        self.assertEqual(denied.extra_data['code'], 'lockdown_active')

    def test_refused_when_server_use_not_allowed(self):
        Password.objects.filter(pk=self.cred.pk).update(policy_overrides={'server_use_allowed': False})
        self.target.credential.refresh_from_db()
        result, ssh = self.collect()
        ssh.assert_not_called()
        self.assertFalse(result['ok'])
        self.assertIn('classification does not allow', result['message'])

    def test_refused_for_host_proof(self):
        Password.objects.filter(pk=self.cred.pk).update(protection='host_proof')
        self.target.credential.refresh_from_db()
        result, ssh = self.collect()
        ssh.assert_not_called()
        self.assertIn('Host-proof', result['message'])

    def test_person_locked_down_or_suspended_cannot_collect_now(self):
        tech = User.objects.create_user('su-tech-1519', password='x')
        self.lockdown(scope='user', target_user=tech)
        result, ssh = self.collect(user=tech)
        ssh.assert_not_called()
        self.assertFalse(result['ok'])
        other = User.objects.create_user('su-tech2-1519', password='x')
        VaultSuspension.objects.create(user=other, rule_key='test', dedupe_key='su-test-1519', channels=[])
        policy_state.clear_snapshot_cache()
        result, ssh = self.collect(user=other)
        ssh.assert_not_called()
        self.assertIn('suspended', result['message'])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ExportPolicyTests(_Base):
    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_superuser('su-admin-1519', 'a@su.example.test', 'x' * 16)
        self.c = Client()
        self.c.force_login(self.admin)
        s = self.c.session
        s['2fa_prompted'] = True
        s.save()

    def export(self):
        import json
        resp = self.c.post('/core/settings/data-export/export/', {'type': 'passwords', 'format': 'json',
                                                                      'confirm_password': 'x' * 16})
        self.assertEqual(resp.status_code, 200, resp.content[:300])
        return json.loads(resp.content)

    def test_export_follows_classification_and_lockdown(self):
        ok = _entry(self.org, 'Exportable')
        privileged = _entry(self.org, 'Privileged entry', classification='privileged')
        locked = _entry(self.org, 'Locked entry', classification='sensitive')
        self.lockdown(scope='classification', classification='sensitive')
        data = self.export()
        self.assertEqual({p['id'] for p in data['passwords']}, {ok.pk})
        self.assertEqual(data['passwords_refused'], {'channel_not_allowed': [privileged.pk],
                                                     'lockdown_active': [locked.pk]})
        self.assertNotIn(SECRET, json_dump(data))

    def test_standard_entries_export_as_before(self):
        ok = _entry(self.org, 'Exportable')
        data = self.export()
        self.assertEqual([p['id'] for p in data['passwords']], [ok.pk])
        self.assertNotIn('passwords_refused', data)


def json_dump(data):
    import json
    return json.dumps(data, default=str)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AdminExposureTests(_Base):
    """G-19: the Django admin shows no secret, no other user's personal entry,
    and cannot move, reclassify, un-gate or delete entries."""

    def test_admin_change_page_and_list(self):
        admin = User.objects.create_superuser('su-admin2-1519', 'b@su.example.test', 'x' * 16)
        owner = User.objects.create_user('su-owner-1519', password='x')
        shared = _entry(self.org, 'Admin shared entry')
        shared.license_key = 'ADMIN-LIC-1519'
        shared.custom_fields = {'card_number': '4111111111111111'}
        shared.save()
        personal = _entry(self.org, 'Someone else personal', is_personal=True, personal_owner=owner)
        c = Client()
        c.force_login(admin)
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        listing = c.get('/admin/vault/password/')
        self.assertContains(listing, 'Admin shared entry')
        self.assertNotContains(listing, 'Someone else personal')
        self.assertEqual(c.get(f'/admin/vault/password/{personal.pk}/change/').status_code, 302)
        page = c.get(f'/admin/vault/password/{shared.pk}/change/')
        self.assertEqual(page.status_code, 200)
        body = page.content.decode()
        for value in (shared.encrypted_password, 'ADMIN-LIC-1519', '4111111111111111', SECRET):
            self.assertNotIn(value, body)
        self.assertNotIn('name="organization"', body)
        self.assertNotIn('name="requires_reveal_approval"', body)
        self.assertEqual(c.post(f'/admin/vault/password/{shared.pk}/delete/', {'post': 'yes'}).status_code, 403)
        self.assertTrue(Password.objects.filter(pk=shared.pk).exists())


class AttachmentTests(_Base):
    """G-20: a file on a vault entry needs reveal reach at its customer
    (personal entries: owner only) and no lockdown."""

    def test_download_rule(self):
        from core.media_views import _files_attachment
        from files.models import Attachment
        from accounts.models import RoleTemplate
        entry = _entry(self.org, 'With attachment')
        owner = User.objects.create_user('su-att-owner', password='x')
        Membership.objects.create(user=owner, organization=self.org, role=Role.OWNER, is_active=True)
        viewer = User.objects.create_user('su-att-viewer', password='x')
        tmpl = RoleTemplate.objects.create(name='su att view', vault_view=True, files_view=True)
        Membership.objects.create(user=viewer, organization=self.org, role=Role.READONLY, role_template=tmpl,
                                  is_active=True)
        att = Attachment(organization=self.org, entity_type='password', entity_id=entry.pk)
        self.assertTrue(_files_attachment(owner, att))
        self.assertFalse(_files_attachment(viewer, att))  # vault_view without reveal permission
        self.lockdown(scope='customer', organization=self.org)
        self.assertFalse(_files_attachment(owner, att))
        att_other = Attachment(organization=self.org2, entity_type='password', entity_id=entry.pk)
        self.assertFalse(_files_attachment(owner, att_other))


class DiscloseRequiresAccessTests(_Base):
    def test_disclose_without_access_is_refused_before_anything(self):
        from vault.disclosure import disclose
        entry = _entry(self.org)
        req = RequestFactory().post('/')
        req.user = User.objects.create_user('su-disc-1519', password='x')
        with patch('vault.models.Password.get_password') as reader:
            with self.assertRaises(TypeError):
                disclose(req, entry, description='x', channel='web', reveal=reader)
            with self.assertRaises(ValueError):
                disclose(req, entry, description='x', channel='web', reveal=reader, access=None)
        reader.assert_not_called()
        self.assertFalse(AuditLog.objects.filter(object_id=entry.pk, action='reveal').exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class LicenseKeyV3ChannelTests(TestCase):
    """WP-05a follow-up: a license key written under envelope v3 reveals in
    clear on the web and REST channels (the only ones that reveal license keys;
    mobile, extension, portal and GraphQL never return one)."""

    LICENSE = 'V3-LIC-1519-ABCD-EFGH'

    def setUp(self):
        cache.clear()
        self._root_key()
        self.org = Organization.objects.create(name='Lic V3', slug='lic-v3-1519')
        self.user = User.objects.create_user('lic-v3-owner', password='x' * 16)
        Membership.objects.create(user=self.user, organization=self.org, role=Role.OWNER, is_active=True)
        self.entry = Password(organization=self.org, title='Licensed app', password_type='software_license')
        self.entry.set_password(SECRET)
        self.entry.license_key = self.LICENSE
        self.entry.save()
        from vault.crypto import is_v3
        fresh = Password.objects.get(pk=self.entry.pk)
        self.assertTrue(is_v3(fresh.license_key))  # the attribute holds the v3 value, not the clear text

    def _root_key(self):
        import shutil
        import tempfile
        from pathlib import Path
        from vault import keystore as ks
        from vault.crypto import keys
        from vault.models_keystore import VaultCryptoState
        tmp = Path(tempfile.mkdtemp(prefix='cs0r-lic-'))
        self.addCleanup(shutil.rmtree, tmp, True)
        path = tmp / 'vault' / 'root.key'
        o = override_settings(VAULT_ROOT_KEY_FILE=str(path), VAULT_ROOT_KEY_CONTAINER=False)
        o.enable()
        self.addCleanup(o.disable)
        ks.clear_cache()
        keys.clear_caches()
        self.addCleanup(ks.clear_cache)
        self.addCleanup(keys.clear_caches)
        ks.write_new_file(path, ks.new_key_file())
        ks.record_refs(ks.load(), created_by='test')
        state = VaultCryptoState.load()
        state.envelope_writes = True
        state.save()

    def test_web(self):
        c = Client()
        c.force_login(self.user)
        s = c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.pk
        s.save()
        resp = c.post(f'/vault/{self.entry.pk}/reveal/?field=license_key')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()['license_key'], self.LICENSE)

    def test_rest_reveal_and_detail(self):
        from api.models import APIKey
        _, plain = APIKey.create_key(self.org, self.user, 'lic', role=Role.OWNER, resource_scopes=None)
        c = Client(HTTP_AUTHORIZATION=f'Bearer {plain}')
        resp = c.post(f'/api/passwords/{self.entry.pk}/reveal/')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()['license_key'], self.LICENSE)
        resp = c.get(f'/api/passwords/{self.entry.pk}/?reveal=true')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()['license_key'], self.LICENSE)
        masked = c.get(f'/api/passwords/{self.entry.pk}/')
        self.assertEqual(masked.json()['license_key'], '**********')
