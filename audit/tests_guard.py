"""C03 / roadmap 117.10-117.11: sensitive operations need a durable audit
entry first and are refused when it cannot be written; ordinary reads
continue and the failure is reported (log, administrator e-mail, system
warning, catch-up entry); entries carry a correlation id; secrets are
redacted centrally."""
from unittest import mock

from django.contrib.auth.models import User
from django.db import DatabaseError
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role
from api.models import APIKey
from api.tests_view_permissions import TEST_MIDDLEWARE, _password
from assets.models import Asset
from audit import health
from audit.guard import AuditUnavailable, audit_or_report, require_audit
from audit.models import AuditLog
from core.models import Organization


def _login(client, user, org):
    client.force_login(user)
    s = client.session
    s['2fa_prompted'] = True
    s['current_organization_id'] = org.id
    s.save()


def _broken_audit():
    """Every audit.guard write fails as if the database refused it."""
    return mock.patch('audit.guard._write', side_effect=DatabaseError('disk I/O error'))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, AUDIT_ALERT_SYNC=True)
class _Base(TestCase):
    def setUp(self):
        health.reset_for_tests()
        self.addCleanup(health.reset_for_tests)
        self.org = Organization.objects.create(name='AG-A', slug='ag-a')
        self.user = User.objects.create_user('ag-owner', password='pw', is_superuser=True,
                                             email='ag@example.com')
        Membership.objects.create(user=self.user, organization=self.org, role=Role.OWNER, is_active=True)
        self.key, raw = APIKey.create_key(organization=self.org, user=self.user, name='k', role=Role.OWNER)
        self.api = Client(HTTP_AUTHORIZATION=f'Bearer {raw}')
        self.pw = _password(self.org, 'ag-pw')
        self.asset = Asset.objects.create(organization=self.org, name='ag-asset', asset_type='server')

    def web(self):
        c = Client()
        _login(c, self.user, self.org)
        return c


class SensitiveOperationsFailClosedTests(_Base):
    def test_api_write_refused(self):
        with _broken_audit():
            r = self.api.post('/api/assets/', {'name': 'new', 'asset_type': 'server'},
                              content_type='application/json')
            self.assertEqual(r.status_code, 503)
            self.assertEqual(self.api.delete(f'/api/assets/{self.asset.pk}/').status_code, 503)
        self.assertFalse(Asset.objects.filter(name='new').exists())
        self.assertTrue(Asset.objects.filter(pk=self.asset.pk).exists())

    def test_credential_disclosure_refused(self):
        with _broken_audit():
            for r in (self.api.get(f'/api/passwords/{self.pw.pk}/?reveal=true'),
                      self.api.post(f'/api/passwords/{self.pw.pk}/reveal/')):
                self.assertEqual(r.status_code, 503)
                self.assertNotIn('s3cret-value', r.content.decode())

    def test_otp_refused(self):
        otp = _password(self.org, 'ag-otp', password_type='otp')
        otp.set_otp_secret('JBSWY3DPEHPK3PXP')
        otp.save()
        with _broken_audit():
            r = self.api.get(f'/api/passwords/{otp.pk}/otp/')
        self.assertIn(r.status_code, (503,))
        self.assertNotIn('"otp"', r.content.decode())

    def test_key_creation_refused(self):
        with _broken_audit():
            self.web().post(reverse('api:apikey_create'), {'name': 'ag-new', 'role': Role.READONLY,
                                                                  'resource_tickets': 'read'})
        self.assertFalse(APIKey.objects.filter(name='ag-new').exists())

    def test_key_rotation_refused(self):
        with _broken_audit():
            r = self.web().post(reverse('api:apikey_rotate', args=[self.key.pk]), {'grace': '0'})
        self.assertNotIn(b'cst_live_', r.content)
        self.key.refresh_from_db()
        self.assertTrue(self.key.is_active)
        self.assertIsNone(self.key.rotated_at)
        self.assertEqual(APIKey.objects.count(), 1)

    def test_key_revoke_and_delete_refused(self):
        with _broken_audit():
            r = self.web().post(reverse('api:apikey_toggle', args=[self.key.pk]))
            self.assertEqual(r.status_code, 503)
            self.web().post(reverse('api:apikey_delete', args=[self.key.pk]))
        self.key.refresh_from_db()
        self.assertTrue(self.key.is_active)

    def test_key_network_rule_change_refused(self):
        from api import key_lifecycle
        from api_access.models import ApiAccessRule
        with _broken_audit():
            with self.assertRaises(AuditUnavailable):
                key_lifecycle.set_sources(self.key, ['198.51.100.0/24'], self.user)
        self.assertFalse(ApiAccessRule.objects.filter(api_key=self.key).exists())

    def test_audit_export_refused(self):
        with _broken_audit():
            r = self.web().get(reverse('audit:audit_log_list') + '?export=csv')
        self.assertEqual(r.status_code, 503)

    def test_require_audit_rolls_back_with_caller(self):
        from django.db import transaction
        before = AuditLog.objects.count()
        with self.assertRaises(RuntimeError):
            with transaction.atomic():
                require_audit('x', user=self.user, action='update', description='inside')
                raise RuntimeError('the change failed')
        self.assertEqual(AuditLog.objects.count(), before)


class LowRiskReadsContinueTests(_Base):
    def test_read_continues_and_failure_is_reported(self):
        with _broken_audit(), mock.patch('core.superuser_alerts.email_superusers', return_value=1) as mail, \
                self.assertLogs('audit', level='CRITICAL') as logs:
            r = self.api.get('/api/assets/')
            self.assertEqual(r.status_code, 200)
            self.api.get('/api/assets/')
        self.assertTrue(any('Audit log write failed' in line for line in logs.output))
        self.assertEqual(mail.call_count, 1)  # rate-limited
        # The next successful write (here the request log itself) records
        # the gap in the audit log.
        AuditLog.log(user=self.user, action='read', description='after recovery')
        gaps = AuditLog.objects.filter(action=health.FAILURE_ACTION)
        self.assertGreaterEqual(sum(g.extra_data['failed_writes'] for g in gaps), 2)
        self.assertFalse(any(g.success for g in gaps))
        self.assertEqual(health.pending(), 0)
        from core.system_warnings import collect_system_warnings
        self.assertTrue(any(w['id'].startswith('audit_write_failed') for w in collect_system_warnings('info')))

    def test_metadata_read_continues(self):
        with _broken_audit():
            r = self.api.get(f'/api/passwords/{self.pw.pk}/')
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('s3cret-value', r.content.decode())

    def test_refused_sensitive_operation_counted_as_critical(self):
        with _broken_audit(), mock.patch('core.superuser_alerts.email_superusers', return_value=1):
            self.api.post(f'/api/passwords/{self.pw.pk}/reveal/')
        AuditLog.log(user=self.user, action='read')
        from core.system_warnings import collect_system_warnings
        w = [w for w in collect_system_warnings('info') if w['id'].startswith('audit_write_failed')]
        self.assertEqual(w[0]['severity'], 'critical')

    def test_middleware_failure_reported_not_raised(self):
        with mock.patch('audit.models.AuditLog.log', side_effect=DatabaseError('locked')), \
                mock.patch('core.superuser_alerts.email_superusers', return_value=0):
            r = self.web().get(f'/api/assets/{self.asset.pk}/')  # a detail read the middleware logs
        self.assertEqual(r.status_code, 200)
        self.assertGreaterEqual(health.pending(), 1)
        AuditLog.objects.create(action='read')
        self.assertTrue(AuditLog.objects.filter(action=health.FAILURE_ACTION).exists())

    def test_audit_or_report_returns_none(self):
        with _broken_audit():
            self.assertIsNone(audit_or_report('x', user=self.user, action='read'))
        self.assertEqual(health.pending(), 1)


class AuditEventContentTests(_Base):
    def test_api_entry_has_actor_customer_operation_result_and_correlation_id(self):
        r = self.api.get('/api/assets/')
        entry = AuditLog.objects.filter(action='api_call').latest('id')
        self.assertEqual(entry.user, self.user)
        self.assertEqual(entry.username, self.user.username)
        self.assertEqual(entry.organization, self.org)
        self.assertTrue(entry.success)
        self.assertIsNotNone(entry.timestamp)
        self.assertEqual(entry.extra_data['operation'], 'api_call')
        self.assertEqual(entry.extra_data['api_key_id'], self.key.pk)
        self.assertEqual(entry.extra_data['correlation_id'], r['X-Request-ID'])

    def test_central_redaction(self):
        raw = 'cst_live_' + 'ab' * 32
        row = AuditLog.log(user=self.user, action='update', description=f'used {raw}',
                           extra_data={'token': 'tok-123', 'api_key_prefix': raw[:12], 'password_id': 7,
                                       'nested': {'client_secret': 'cs', 'list': [{'smtp_password': 'p'}]},
                                       'otp': True, 'header': 'Bearer abcdefghij0123456789xyz'})
        row.refresh_from_db()
        self.assertNotIn(raw, row.description)
        self.assertIn(raw[:12], row.description)
        self.assertEqual(row.extra_data['token'], '***REDACTED***')
        self.assertEqual(row.extra_data['api_key_prefix'], raw[:12])
        self.assertEqual(row.extra_data['password_id'], 7)
        self.assertEqual(row.extra_data['nested']['client_secret'], '***REDACTED***')
        self.assertEqual(row.extra_data['nested']['list'][0]['smtp_password'], '***REDACTED***')
        self.assertIs(row.extra_data['otp'], True)
        self.assertNotIn('abcdefghij0123456789xyz', row.extra_data['header'])

    def test_sealed_rows_not_rewritten(self):
        from audit import chain
        AuditLog.log(user=self.user, action='update', description='x')
        chain.seal()
        ok, problems = chain.verify()
        self.assertTrue(ok, problems)
        row = AuditLog.objects.latest('id')
        row.save()  # an update never re-redacts or changes the sealed content
        ok, problems = chain.verify()
        self.assertTrue(ok, problems)


class AuditIntegrityTests(_Base):
    def test_prune_refused_when_it_cannot_be_recorded(self):
        import tempfile
        from datetime import timedelta
        from django.utils import timezone
        from audit import chain
        AuditLog.log(user=self.user, action='update', description='old')
        AuditLog.objects.update(timestamp=timezone.now() - timedelta(days=400))
        chain.seal()
        before = AuditLog.objects.count()
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch('audit.chain.archive_dir', return_value=__import__('pathlib').Path(tmp)), \
                _broken_audit():
            with self.assertRaises(chain.PruneRefused):
                chain.prune_before(timezone.now() - timedelta(days=30))
        self.assertEqual(AuditLog.objects.count(), before)

    def test_admin_cannot_delete_or_change_entries(self):
        from django.contrib.admin.sites import site
        admin = site._registry[AuditLog]
        request = mock.Mock(user=self.user)
        self.assertFalse(admin.has_delete_permission(request))
        self.assertFalse(admin.has_change_permission(request))
        self.assertFalse(admin.has_add_permission(request))


@override_settings(SECURE_SSL_REDIRECT=False)
class SignInOutcomeTests(TestCase):
    """The sign-in form answers 200 both for a wrong password and for the
    next step, so the entry's outcome comes from the authentication itself."""

    def setUp(self):
        self.user = User.objects.create_user('outcome-user', 'o@example.test', 'pw-Outcome-1!')

    def _sign_in(self, password):
        AuditLog.objects.all().delete()
        self.client.post(reverse('two_factor:login'), {
            'auth-username': self.user.username, 'auth-password': password,
            'login_view-current_step': 'auth'})
        return AuditLog.objects.filter(action__in=('login', 'login_failed')).first()

    def test_wrong_password_is_a_failed_sign_in(self):
        row = self._sign_in('wrong')
        self.assertEqual((row.action, row.success), ('login_failed', False))
        self.assertNotIn('wrong', str(row.extra_data))

    def test_right_password_is_a_sign_in(self):
        row = self._sign_in('pw-Outcome-1!')
        self.assertEqual((row.action, row.success, row.user), ('login', True, self.user))
