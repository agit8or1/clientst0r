"""Phase 96.1: default administrator password warning and install readiness."""
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from core import readiness
from core.models import ReadinessResult
from core.tests._r681_fixture import TEST_MIDDLEWARE


def _client(user):
    c = Client()
    c.force_login(user)
    s = c.session
    s['2fa_prompted'] = True
    s['global_view_mode'] = True
    s.save()
    return c


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DefaultPasswordTests(TestCase):
    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_superuser('admin', 'a@example.com', readiness.INSTALLER_PASSWORD)

    def test_detected_and_remembered_per_password(self):
        self.assertTrue(readiness.default_password_in_use(self.admin))
        row = ReadinessResult.objects.get(key=f'default_password:{self.admin.pk}')
        self.assertTrue(row.data['in_use'])
        self.assertNotIn(readiness.INSTALLER_PASSWORD, str(row.data))
        # A second call (fresh cache) uses the stored row, not a new hash.
        cache.clear()
        with mock.patch('core.readiness.check_password') as cp:
            self.assertTrue(readiness.default_password_in_use(self.admin))
            cp.assert_not_called()

    def test_password_change_clears_it(self):
        self.assertTrue(readiness.default_password_in_use(self.admin))
        self.admin.set_password('A-much-better-passphrase-91')
        self.admin.save()
        self.assertFalse(readiness.default_password_in_use(self.admin))

    def test_only_superusers(self):
        u = User.objects.create_user('tech', password=readiness.INSTALLER_PASSWORD)
        self.assertFalse(readiness.default_password_in_use(u))

    def test_banner_shown_and_gone_after_change(self):
        c = _client(self.admin)
        r = c.get(reverse('core:settings_home'))
        self.assertContains(r, 'data-default-password-warning')
        self.admin.set_password('A-much-better-passphrase-91')
        self.admin.save()
        c = _client(self.admin)
        r = c.get(reverse('core:settings_home'))
        self.assertNotContains(r, 'data-default-password-warning')

    def test_system_warning(self):
        from core.system_warnings import _warnings_from_default_password
        rows = _warnings_from_default_password()
        self.assertEqual(rows[0]['id'], 'default_admin_password')
        self.assertEqual(rows[0]['severity'], 'high')
        self.assertIn('admin', rows[0]['detail'])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ReadinessRunTests(TestCase):
    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_superuser('boss', 'b@example.com', 'A-much-better-passphrase-91')

    def test_run_stores_and_settings_home_shows_it(self):
        c = _client(self.admin)
        r = c.get(reverse('core:settings_home'))
        self.assertContains(r, 'Run the check')
        with mock.patch('core.readiness._check_app_version',
                        return_value=readiness._check('app_version', True, 'Application version', 'x')):
            r = c.post(reverse('core:readiness_run'))
        self.assertRedirects(r, reverse('core:settings_home'), fetch_redirect_response=False)
        checks, at = readiness.latest()
        self.assertIsNotNone(at)
        ids = {ch['id'] for ch in checks}
        self.assertTrue({'default_password', 'superuser_2fa', 'site_url', 'mail', 'backup_destination',
                         'scheduler', 'migrations', 'disk', 'app_version'} <= ids)
        by = {ch['id']: ch for ch in checks}
        self.assertTrue(by['default_password']['ok'])
        self.assertFalse(by['superuser_2fa']['ok'])  # no authenticator in the test
        self.assertEqual(by['superuser_2fa']['action_url'], reverse('accounts:two_factor_setup'))
        self.assertTrue(by['migrations']['ok'])
        r = c.get(reverse('core:settings_home'))
        self.assertContains(r, 'data-readiness-check="scheduler"')

    def test_non_superuser_refused(self):
        u = User.objects.create_user('tech', password='x-Long-passphrase-1')
        c = _client(u)
        r = c.post(reverse('core:readiness_run'))
        self.assertEqual(r.status_code, 403)
        self.assertFalse(ReadinessResult.objects.filter(key='install').exists())

    def test_get_not_allowed(self):
        r = _client(self.admin).get(reverse('core:readiness_run'))
        self.assertEqual(r.status_code, 405)

    def test_broken_check_does_not_hide_others(self):
        with mock.patch('core.upgrade.preflight.check_disk', side_effect=OSError('boom')), \
                mock.patch('core.readiness._check_app_version',
                           return_value=readiness._check('app_version', True, 'Application version', 'x')):
            checks = readiness.run_checks()
        by = {ch['id']: ch for ch in checks}
        self.assertFalse(by['disk']['ok'])
        self.assertIn('could not run', by['disk']['detail'])
        self.assertIn('site_url', by)


class BackupAgeReadinessTests(TestCase):
    """96.1: the readiness list reports how old the last backup is (through the
    off-host backup health, which applies the configured alert_after_days)."""

    def _check(self, state, detail):
        with mock.patch('core.offhost_backup.service.health', return_value={'state': state, 'detail': detail}):
            checks = readiness.run_checks()
        return next(c for c in checks if c['id'] == 'offhost_backup')

    def test_stale_backup_is_a_high_severity_problem_with_a_link(self):
        c = self._check('stale', 'Last successful off-host backup: 2026-11-01 02:00.')
        self.assertFalse(c['ok'])
        self.assertEqual(c['severity'], 'high')
        self.assertIn('2026-11-01', c['detail'])
        self.assertEqual(c['action_url'], reverse('core:offhost_backup'))

    def test_recent_backup_passes(self):
        c = self._check('ok', 'Last backup 2026-12-03 02:00, last verified 2026-12-02 03:00.')
        self.assertTrue(c['ok'])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ExternalBackupStatementTests(TestCase):
    """Owner request 2026-12-19: an install backed up by other means can record
    that, and the missing off-host backup warning is set aside (94.10)."""

    def setUp(self):
        from django.contrib.auth.models import User
        self.admin = User.objects.create_superuser('ext-root', 'er@example.com', 'pw-Root-1234!')
        self.staff = User.objects.create_user('ext-tech', 'et@example.com', 'pw-Tech-1234!', is_staff=True)
        self.url = reverse('core:offhost_backup')

    def _check(self, state='not_configured'):
        with mock.patch('core.offhost_backup.service.health',
                        return_value={'state': state, 'detail': 'No off-host backup destination is configured.'}):
            return readiness._check_offhost_backup()

    def _client(self, user):
        from django.test import Client
        c = Client()
        c.force_login(user)
        return c

    def test_warns_until_recorded_then_shows_the_statement(self):
        c = self._check()
        self.assertFalse(c['ok'])
        self.assertIn('keys.env', c['detail'])
        r = self._client(self.admin).post(self.url, {'action': 'external_backups', 'confirm_keys': 'on',
                                                     'external_backup_note': 'Nightly VM snapshots to the DR site'})
        self.assertEqual(r.status_code, 302)
        for state in ('not_configured', 'disabled'):
            c = self._check(state)
            self.assertTrue(c['ok'], state)
            self.assertIn('Nightly VM snapshots to the DR site', c['detail'])
            self.assertIn('recorded by ext-root', c['detail'])
            self.assertIn('Clientst0r does not check those backups', c['detail'])
        from audit.models import AuditLog
        self.assertTrue(AuditLog.objects.filter(description__icontains='outside Clientst0r').exists())

    def test_a_failing_configured_destination_still_warns(self):
        from django.utils import timezone
        from core.models import OffhostBackupConfig
        cfg = OffhostBackupConfig.get()
        cfg.external_backup_note, cfg.external_backup_acknowledged_at = 'other product', timezone.now()
        cfg.save()
        for state in ('stale', 'verify_failed', 'not_ready', 'unverified'):
            self.assertFalse(self._check(state)['ok'], state)

    def test_note_and_keys_confirmation_required(self):
        from core.models import OffhostBackupConfig
        c = self._client(self.admin)
        c.post(self.url, {'action': 'external_backups', 'external_backup_note': 'Nightly snapshots'})
        c.post(self.url, {'action': 'external_backups', 'confirm_keys': 'on', 'external_backup_note': ' x '})
        self.assertIsNone(OffhostBackupConfig.get().external_backup_acknowledged_at)
        self.assertFalse(self._check()['ok'])

    def test_withdraw_brings_the_warning_back(self):
        c = self._client(self.admin)
        c.post(self.url, {'action': 'external_backups', 'confirm_keys': 'on', 'external_backup_note': 'Veeam nightly'})
        self.assertTrue(self._check()['ok'])
        c.post(self.url, {'action': 'external_backups', 'withdraw': '1'})
        self.assertFalse(self._check()['ok'])

    def test_only_superusers_can_record(self):
        from core.models import OffhostBackupConfig
        self._client(self.staff).post(self.url, {'action': 'external_backups', 'confirm_keys': 'on',
                                                 'external_backup_note': 'Nightly snapshots'})
        self.assertIsNone(OffhostBackupConfig.get().external_backup_acknowledged_at)

    def test_page_offers_the_form_while_off(self):
        r = self._client(self.admin).get(self.url)
        self.assertContains(r, 'name="external_backup_note"')


def _stored(checks):
    ReadinessResult.objects.update_or_create(key='install', defaults={'data': {'checks': checks}})


def _item(cid, severity='medium', ok=False, detail='Needs work.'):
    return {'id': cid, 'ok': ok, 'severity': 'ok' if ok else severity, 'title': cid.title(),
            'detail': detail, 'action_url': '', 'action_label': ''}


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class StoredReadinessRefreshTests(TestCase):
    """Owner report 2026-12-20: the statement was recorded but the settings
    center still warned, because it shows the list stored by the last full
    check. Recording or withdrawing re-runs the off-host check in that list."""

    def setUp(self):
        self.admin = User.objects.create_superuser('rf-root', 'rf@example.com', 'pw-Root-1234!')
        _stored([_item('mail'), _item('offhost_backup', detail='No off-host backup destination is configured.')])
        self.url = reverse('core:offhost_backup')

    def _offhost(self):
        checks, _at = readiness.latest()
        return next(c for c in checks if c['id'] == 'offhost_backup')

    def test_recording_and_withdrawing_update_the_stored_list(self):
        c = _client(self.admin)
        before = ReadinessResult.objects.get(key='install').checked_at
        with mock.patch('core.offhost_backup.service.health',
                        return_value={'state': 'not_configured', 'detail': 'No off-host backup destination is configured.'}):
            c.post(self.url, {'action': 'external_backups', 'confirm_keys': 'on',
                              'external_backup_note': 'Nightly VM Backups'})
            self.assertTrue(self._offhost()['ok'])
            self.assertIn('Nightly VM Backups', self._offhost()['detail'])
            r = c.get(reverse('core:settings_home'))
            self.assertNotContains(r, 'No off-host backup destination is configured.')
            c.post(self.url, {'action': 'external_backups', 'withdraw': '1'})
            self.assertFalse(self._offhost()['ok'])
        # The other items and the time of the full check are kept.
        self.assertFalse(next(x for x in readiness.latest()[0] if x['id'] == 'mail')['ok'])
        self.assertEqual(ReadinessResult.objects.get(key='install').checked_at, before)

    def test_nothing_stored_nothing_written(self):
        ReadinessResult.objects.filter(key='install').delete()
        self.assertIsNone(readiness.refresh_check('offhost_backup'))
        self.assertFalse(ReadinessResult.objects.filter(key='install').exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ReadinessDismissTests(TestCase):
    """Owner request 2026-12-20: readiness items can be dismissed, and the
    section folds away when nothing needs attention."""

    def setUp(self):
        self.admin = User.objects.create_superuser('ds-root', 'ds@example.com', 'pw-Root-1234!')
        self.staff = User.objects.create_user('ds-tech', 'dt@example.com', 'pw-Tech-1234!', is_staff=True)
        _stored([_item('mail'), _item('scheduler', 'high'), _item('default_password', 'critical'),
                 _item('disk', ok=True)])
        self.url = reverse('core:readiness_dismiss')

    def _summary(self):
        return readiness.summary(readiness.annotate(readiness.latest()[0]))

    def test_dismiss_with_reason_stops_counting_and_is_audited(self):
        from audit.models import AuditLog
        self.assertEqual(self._summary()['open'], 3)
        r = _client(self.admin).post(self.url, {'check': 'mail', 'reason': 'Mail goes through the relay host'})
        self.assertEqual(r.status_code, 302)
        s = self._summary()
        self.assertEqual((s['open'], s['dismissed']), (2, 1))
        page = _client(self.admin).get(reverse('core:settings_home'))
        self.assertContains(page, 'Dismissed by ds-root: Mail goes through the relay host')
        self.assertContains(page, 'Undo dismiss')
        self.assertTrue(AuditLog.objects.filter(object_type='readiness',
                                                extra_data__event='readiness_dismissed').exists())

    def test_reason_required_and_critical_refused(self):
        c = _client(self.admin)
        c.post(self.url, {'check': 'mail', 'reason': ' '})
        c.post(self.url, {'check': 'default_password', 'reason': 'not now please'})
        c.post(self.url, {'check': 'disk', 'reason': 'passing already'})
        c.post(self.url, {'check': 'nonexistent', 'reason': 'no such item'})
        self.assertEqual(readiness.dismissals(), {})
        self.assertEqual(self._summary()['open'], 3)

    def test_only_superusers(self):
        r = _client(self.staff).post(self.url, {'check': 'mail', 'reason': 'Mail goes elsewhere'})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(readiness.dismissals(), {})

    def test_get_refused(self):
        self.assertEqual(_client(self.admin).get(self.url).status_code, 405)

    def test_undo_and_ends_when_the_check_passes(self):
        c = _client(self.admin)
        c.post(self.url, {'check': 'mail', 'reason': 'relay host'})
        c.post(self.url, {'check': 'scheduler', 'reason': 'external cron'})
        c.post(self.url, {'check': 'mail', 'restore': '1'})
        self.assertEqual(set(readiness.dismissals()), {'scheduler'})
        # The check passes once: the dismissal ends, so a later failure warns again.
        readiness._drop_passed_dismissals([_item('scheduler', ok=True)])
        self.assertEqual(readiness.dismissals(), {})

    def test_section_folds_when_nothing_needs_attention(self):
        c = _client(self.admin)
        page = c.get(reverse('core:settings_home')).content.decode()
        self.assertRegex(page, r'<details class="card-body py-2 readiness-card" open>')
        _stored([_item('mail'), _item('disk', ok=True)])
        c.post(self.url, {'check': 'mail', 'reason': 'relay host'})
        page = c.get(reverse('core:settings_home')).content.decode()
        self.assertIn('<details class="card-body py-2 readiness-card">', page)
        self.assertIn('1 dismissed', page)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class StaleStoredOffhostTests(TestCase):
    """Release check 2026-12-20 on a copy of production: a statement recorded
    before v3.17.913 left the stored list warning after the upgrade. The list
    re-runs the off-host check once when its settings changed later."""

    def setUp(self):
        self.admin = User.objects.create_superuser('st-root', 'st@example.com', 'pw-Root-1234!')

    def test_statement_recorded_after_the_stored_list_is_shown(self):
        from datetime import timedelta
        from django.utils import timezone
        from core.models import OffhostBackupConfig
        _stored([_item('mail'), _item('offhost_backup', detail='No off-host backup destination is configured.')])
        ReadinessResult.objects.filter(key='install').update(checked_at=timezone.now() - timedelta(days=1))
        cfg = OffhostBackupConfig.get()
        cfg.external_backup_note, cfg.external_backup_acknowledged_at = 'Nightly VM Backups', timezone.now()
        cfg.external_backup_acknowledged_by = self.admin
        cfg.save()
        health = {'state': 'not_configured', 'detail': 'No off-host backup destination is configured.'}
        with mock.patch('core.offhost_backup.service.health', return_value=health) as h:
            checks, _at = readiness.latest()
            off = next(c for c in checks if c['id'] == 'offhost_backup')
            self.assertTrue(off['ok'])
            self.assertIn('Nightly VM Backups', off['detail'])
            # Once refreshed, later reads do not re-run it.
            readiness.latest()
            readiness.latest()
            self.assertEqual(h.call_count, 1)
            page = _client(self.admin).get(reverse('core:settings_home'))
            self.assertNotContains(page, 'No off-host backup destination is configured.')

    def test_unchanged_settings_do_not_rerun(self):
        from core.models import OffhostBackupConfig
        OffhostBackupConfig.get()
        _stored([_item('offhost_backup')])
        with mock.patch('core.offhost_backup.service.health') as h:
            readiness.latest()
        self.assertEqual(h.call_count, 0)
