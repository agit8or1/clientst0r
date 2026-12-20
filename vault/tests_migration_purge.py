"""151.18: purge of the kept legacy copies after finalize (administrator
started, dry run first, typed confirmation PURGE <count>, audited, refused
before finalize + 7 days, a passing complete verification and a passing
restore test from the last 24 hours). Real SQLite, synthetic secrets.
"""
from datetime import timedelta
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditLog
from vault import migration_tools as mt
from vault.models_rotation import VaultLegacyCiphertext, VaultMigrationRun
from vault.tests_envelope import PW
from vault.tests_extension_gate import TEST_MIDDLEWARE
from vault.tests_migration_tools import _Base


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PurgeTests(_Base, TestCase):
    def finalize_aged(self, days=8):
        self.legacy_data(2)
        self.migrate_all()
        self.assertTrue(mt.verify(label='test').report['complete'])
        run = mt.finalize(label='test')
        VaultMigrationRun.objects.filter(pk=run.pk).update(at=timezone.now() - timedelta(days=days))
        return run

    def restore_ok(self):
        VaultMigrationRun.objects.create(stage='restore_test', ok=True, by_label='test',
                                         backup={'kind': 'file', 'name': 'b.tar', 'sha256': 'x'},
                                         finished_at=timezone.now())

    def test_refused_before_finalize(self):
        self.legacy_data(1)
        self.migrate_all()
        mt.verify(label='test')
        self.restore_ok()
        self.assertIn('not finalized', ' '.join(mt.purge_problems()))
        run = mt.purge_dry_run(label='test')
        self.assertFalse(run.ok)
        with self.assertRaises(mt.MigrationRefused):
            mt.purge_legacy_copies(confirm='PURGE 2', label='test')
        self.assertTrue(VaultLegacyCiphertext.objects.exists())

    def test_refused_within_seven_days_and_without_restore_test(self):
        self.finalize_aged(days=2)
        # The preflight's restore test is older than 24 hours now.
        VaultMigrationRun.objects.filter(stage='restore_test').update(at=timezone.now() - timedelta(days=2))
        problems = ' '.join(mt.purge_problems())
        self.assertIn('7 days', problems)
        self.assertIn('restore test', problems)

    def test_dry_run_then_typed_count_deletes_and_values_still_read(self):
        self.finalize_aged()
        self.restore_ok()
        self.assertEqual(mt.purge_problems(), [])
        total = VaultLegacyCiphertext.objects.count()
        self.assertGreater(total, 0)
        with self.assertRaisesRegex(mt.MigrationRefused, 'dry run'):
            mt.purge_legacy_copies(confirm=f'PURGE {total}', label='test')   # no dry run yet
        dry = mt.purge_dry_run(label='test')
        self.assertTrue(dry.ok)
        self.assertEqual(dry.report['counts']['total'], total)
        self.assertEqual(VaultLegacyCiphertext.objects.count(), total)       # the dry run deletes nothing
        with self.assertRaisesRegex(mt.MigrationRefused, 'type PURGE'):
            mt.purge_legacy_copies(confirm=f'PURGE {total + 1}', label='test')
        run = mt.purge_legacy_copies(confirm=f'PURGE {total}', label='test')
        self.assertTrue(run.ok)
        self.assertEqual(run.report['deleted'], total)
        self.assertFalse(VaultLegacyCiphertext.objects.exists())
        self.assert_values()                                                 # v3 values still read
        events = set(AuditLog.objects.filter(object_type=mt.AUDIT_OBJECT_TYPE)
                     .values_list('extra_data__event', flat=True))
        self.assertTrue({'vault_migration_purge_dry_run', 'vault_migration_purge_started',
                         'vault_migration_purge_finished', 'vault_migration_purge_refused'} <= events)
        for row in AuditLog.objects.filter(object_type=mt.AUDIT_OBJECT_TYPE):
            self.assertNotIn(PW, str(row.extra_data) + row.description)

    def test_dry_run_count_must_match_now(self):
        self.finalize_aged()
        self.restore_ok()
        mt.purge_dry_run(label='test')
        VaultLegacyCiphertext.objects.order_by('pk').first().delete()
        total = VaultLegacyCiphertext.objects.count()
        with self.assertRaisesRegex(mt.MigrationRefused, 'dry run'):
            mt.purge_legacy_copies(confirm=f'PURGE {total}', label='test')

    def test_console(self):
        self.finalize_aged()
        self.restore_ok()
        out = StringIO()
        call_command('vault_migrate', 'purge-legacy', '--dry-run', stdout=out)
        total = VaultLegacyCiphertext.objects.count()
        self.assertIn(f'PURGE {total}', out.getvalue())
        with self.assertRaises(CommandError):
            call_command('vault_migrate', 'purge-legacy', '--confirm', 'PURGE', stdout=StringIO())
        call_command('vault_migrate', 'purge-legacy', '--confirm', f'PURGE {total}', stdout=StringIO())
        self.assertFalse(VaultLegacyCiphertext.objects.exists())

    def test_page_needs_admin_step_up_and_phrase(self):
        self.finalize_aged()
        self.restore_ok()
        admin = User.objects.create_superuser('purge-admin', 'p@example.test', 'purge-admin-pw')
        c = Client()
        c.force_login(admin)
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        url = reverse('vault:migration')
        page = c.get(url)
        total = VaultLegacyCiphertext.objects.count()
        self.assertContains(page, f'PURGE {total}')
        c.post(url, {'action': 'purge_dry_run'})                              # identity not confirmed
        self.assertFalse(VaultMigrationRun.objects.filter(stage='purge').exists())
        c.post(url, {'action': 'purge_dry_run', 'confirm_password': 'purge-admin-pw'})
        self.assertTrue(VaultMigrationRun.objects.filter(stage='purge', ok=True).exists())
        c.post(url, {'action': 'purge', 'confirm_word': 'PURGE', 'confirm_password': 'purge-admin-pw'})
        self.assertEqual(VaultLegacyCiphertext.objects.count(), total)
        c.post(url, {'action': 'purge', 'confirm_word': f'PURGE {total}', 'confirm_password': 'purge-admin-pw'})
        self.assertFalse(VaultLegacyCiphertext.objects.exists())
