"""Roadmap 117.50: the remaining sensitive web operations (vault reveals,
permission and role changes, integration settings, exports) write their
audit entry first through the shared audit guard. When it cannot be
written the operation is refused with the 117.10 503 and has no effect:
nothing changes, no secret is decrypted or shown, no file leaves."""
from unittest import mock

from django.contrib.auth.models import User
from django.db import DatabaseError
from django.db.models.signals import post_delete
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role, RoleTemplate
from api.tests_view_permissions import TEST_MIDDLEWARE, _password
from audit import health
from audit.guard import UNAVAILABLE_MESSAGE, AuditUnavailable, required_audit_scope
from audit.models import AuditLog
from core.models import Organization
from vault.models import Password, VaultRevealRequest

SECRET = 's3cret-value'


def _broken_audit():
    """Every audit write made through the shared guard fails, as in 117.10's
    tests, including the entries written inside an audited change."""
    class _Both:
        def __enter__(self):
            self.a = mock.patch('audit.guard._write', side_effect=DatabaseError('disk I/O error'))
            self.b = mock.patch('audit.guard._store', side_effect=DatabaseError('disk I/O error'))
            self.a.start()
            self.b.start()
            return self

        def __exit__(self, *exc):
            self.b.stop()
            self.a.stop()
            return False
    return _Both()


def _login(client, user, org):
    client.force_login(user)
    s = client.session
    s['2fa_prompted'] = True
    s['current_organization_id'] = org.id
    s.save()


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, AUDIT_ALERT_SYNC=True)
class _Base(TestCase):
    def setUp(self):
        health.reset_for_tests()
        self.addCleanup(health.reset_for_tests)
        mail = mock.patch('core.superuser_alerts.email_superusers', return_value=0)
        mail.start()
        self.addCleanup(mail.stop)
        self.org = Organization.objects.create(name='AF-A', slug='af-a')
        self.user = User.objects.create_user('af-owner', password='pw', is_superuser=True, is_staff=True,
                                             email='af@example.com')
        Membership.objects.create(user=self.user, organization=self.org, role=Role.OWNER, is_active=True)
        self.c = Client()
        _login(self.c, self.user, self.org)

    def assertRefused(self, response):
        self.assertEqual(response.status_code, 503)
        self.assertIn(UNAVAILABLE_MESSAGE.split('.')[0], response.content.decode())


class GuardScopeTests(_Base):
    def test_swallowed_failure_still_rolls_back(self):
        with _broken_audit():
            with self.assertRaises(AuditUnavailable):
                with required_audit_scope('test'):
                    Organization.objects.create(name='AF-ghost', slug='af-ghost')
                    try:
                        AuditLog.log(user=self.user, action='update', description='swallowed')
                    except Exception:
                        pass
        self.assertFalse(Organization.objects.filter(slug='af-ghost').exists())

    def test_outside_a_scope_writes_are_unchanged(self):
        with mock.patch('audit.guard._store', side_effect=DatabaseError('x')):
            AuditLog.log(user=self.user, action='update', description='outside')
        self.assertTrue(AuditLog.objects.filter(description='outside').exists())


class VaultRevealTests(_Base):
    def setUp(self):
        super().setUp()
        self.pw = _password(self.org, 'af-pw')

    def test_web_reveal_refused_without_decrypting(self):
        with _broken_audit(), mock.patch.object(Password, 'get_password', autospec=True,
                                                return_value=SECRET) as dec:
            r = self.c.post(reverse('vault:password_reveal', args=[self.pw.pk]))
        self.assertEqual(r.status_code, 503)
        self.assertNotIn(SECRET, r.content.decode())
        dec.assert_not_called()

    def test_web_reveal_audit_written_before_decryption(self):
        seen = []

        def _decrypt(pw):
            seen.append(AuditLog.objects.filter(action='reveal', object_id=pw.pk,
                                                extra_data__channel='web').exists())
            return SECRET
        with mock.patch.object(Password, 'get_password', autospec=True, side_effect=_decrypt):
            r = self.c.post(reverse('vault:password_reveal', args=[self.pw.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['password'], SECRET)
        self.assertEqual(seen, [True])
        entry = AuditLog.objects.filter(action='reveal', object_id=self.pw.pk).latest('id')
        self.assertTrue(entry.extra_data.get('correlation_id'))

    def test_decrypt_failure_rolls_back_the_reveal_entry(self):
        with mock.patch.object(Password, 'get_password', autospec=True, side_effect=ValueError('bad key')):
            r = self.c.post(reverse('vault:password_reveal', args=[self.pw.pk]))
        self.assertEqual(r.status_code, 500)
        self.assertFalse(AuditLog.objects.filter(action='reveal', object_id=self.pw.pk).exists())

    def test_otp_and_qr_refused_without_decrypting(self):
        otp = _password(self.org, 'af-otp', password_type='otp')
        otp.set_otp_secret('JBSWY3DPEHPK3PXP')
        otp.save()
        with _broken_audit(), mock.patch.object(Password, 'get_otp_secret', autospec=True,
                                                return_value='JBSWY3DPEHPK3PXP') as dec:
            r1 = self.c.get(reverse('vault:generate_otp', args=[otp.pk]))
            r2 = self.c.get(reverse('vault:password_qrcode', args=[otp.pk]))
        self.assertEqual(r1.status_code, 503)
        self.assertNotIn('"otp"', r1.content.decode())
        self.assertEqual(r2.status_code, 503)
        self.assertNotEqual(r2['Content-Type'], 'image/png')
        dec.assert_not_called()

    def test_break_glass_and_request_refused_with_no_effect(self):
        self.pw.requires_reveal_approval = True
        self.pw.save()
        with _broken_audit():
            r1 = self.c.post(reverse('vault:password_break_glass', args=[self.pw.pk]),
                             {'justification': 'Production outage, the on-call engineer needs it now.'})
            r2 = self.c.post(reverse('vault:password_request_reveal', args=[self.pw.pk]),
                             {'justification': 'Need it'})
        self.assertRefused(r1)
        self.assertRefused(r2)
        self.assertFalse(VaultRevealRequest.objects.exists())

    def test_reveal_decision_refused_with_no_effect(self):
        self.pw.requires_reveal_approval = True
        self.pw.save()
        requester = User.objects.create_user('af-req', password='pw')
        req = VaultRevealRequest.objects.create(password=self.pw, requester=requester, justification='x')
        with _broken_audit():
            r = self.c.post(reverse('vault:reveal_request_decide', args=[req.pk]), {'decision': 'approve'})
        self.assertRefused(r)
        req.refresh_from_db()
        self.assertEqual(req.status, 'pending')

    def test_break_glass_audited_first_normally(self):
        self.pw.requires_reveal_approval = True
        self.pw.save()
        r = self.c.post(reverse('vault:password_break_glass', args=[self.pw.pk]),
                        {'justification': 'Production outage, the on-call engineer needs it now.'})
        self.assertEqual(r.status_code, 200)
        entry = AuditLog.objects.get(action='vault_break_glass')
        req = VaultRevealRequest.objects.get()
        self.assertEqual(req.status, 'approved')
        self.assertTrue(entry.extra_data.get('correlation_id'))
        self.assertEqual(entry.extra_data.get('operation'), 'vault_break_glass')


class PermissionChangeTests(_Base):
    def test_role_create_refused_with_no_effect(self):
        with _broken_audit():
            r = self.c.post(reverse('accounts:role_create'),
                            {'name': 'AF role', 'audience': 'customer', 'tickets_view': 'on', 'action': 'save'})
        self.assertRefused(r)
        self.assertFalse(RoleTemplate.objects.filter(name='AF role').exists())

    def test_role_edit_and_delete_refused_with_no_effect(self):
        role = RoleTemplate.objects.create(name='AF edit', organization=self.org, tickets_view=True)
        with _broken_audit():
            r = self.c.post(reverse('accounts:role_edit', args=[role.pk]),
                            {'name': 'AF renamed', 'audience': 'any', 'action': 'save'})
            self.assertRefused(r)
            r = self.c.post(reverse('accounts:role_delete', args=[role.pk]))
            self.assertEqual(r.status_code, 503)
        role.refresh_from_db()
        self.assertEqual(role.name, 'AF edit')
        self.assertTrue(role.tickets_view)

    def test_role_create_normal_has_correlation_id(self):
        r = self.c.post(reverse('accounts:role_create'),
                        {'name': 'AF ok', 'audience': 'customer', 'tickets_view': 'on', 'action': 'save'})
        self.assertEqual(r.status_code, 302)
        entry = AuditLog.objects.get(extra_data__event='role.created', object_repr='AF ok')
        self.assertTrue(entry.extra_data.get('correlation_id'))

    def test_access_group_delete_refused(self):
        from tech_access.models import TechnicianGroup
        g = TechnicianGroup.objects.create(name='AF group')
        with _broken_audit():
            r = self.c.post(reverse('accounts:access_group_delete', args=[g.pk]))
        self.assertRefused(r)
        self.assertTrue(TechnicianGroup.objects.filter(pk=g.pk).exists())

    def test_technician_preset_change_refused(self):
        from tech_access import catalog
        from tech_access.models import AccessPreset
        caps = {k: catalog.OFF for k in catalog.OPTIONAL}
        caps['ai_draft'] = catalog.ALLOWED
        preset = AccessPreset.objects.create(name='AF desk', capabilities=caps)
        with _broken_audit():
            r = self.c.post('/settings/security/technician-access/',
                            {'action': 'save_preset', 'preset': preset.pk, 'cap_ai_draft': catalog.OFF})
        self.assertRefused(r)
        preset.refresh_from_db()
        self.assertEqual(preset.capabilities['ai_draft'], catalog.ALLOWED)


class IntegrationSettingsTests(_Base):
    def setUp(self):
        super().setUp()
        from integrations.models import UnifiConnection
        self.conn = UnifiConnection.objects.create(organization=self.org, name='AF UniFi',
                                                   host='https://unifi.example.test')

    def test_delete_refused_with_no_effect(self):
        from integrations.models import UnifiConnection
        with _broken_audit():
            r = self.c.post(reverse('integrations:unifi_delete', args=[self.conn.pk]))
        self.assertRefused(r)
        self.assertTrue(UnifiConnection.objects.filter(pk=self.conn.pk).exists())

    def test_delete_audited_before_the_row_goes(self):
        from integrations.models import UnifiConnection
        seen = []

        def _check(sender, instance, **kw):
            seen.append(AuditLog.objects.filter(extra_data__event='integration.deleted',
                                                object_id=instance.pk).exists())
        post_delete.connect(_check, sender=UnifiConnection, dispatch_uid='af-check')
        self.addCleanup(post_delete.disconnect, sender=UnifiConnection, dispatch_uid='af-check')
        r = self.c.post(reverse('integrations:unifi_delete', args=[self.conn.pk]))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(seen, [True])
        entry = AuditLog.objects.get(extra_data__event='integration.deleted')
        self.assertEqual(entry.object_type, 'integrations.UnifiConnection')
        self.assertTrue(entry.extra_data.get('correlation_id'))

    def test_changed_fields_recorded_by_name_only(self):
        from integrations import settings_audit
        self.conn.host = 'https://unifi2.example.test'
        with required_audit_scope('test'):
            self.conn.save()
        entry = AuditLog.objects.get(extra_data__event='integration.updated')
        self.assertIn('host', entry.extra_data['changed_fields'])
        self.assertNotIn('unifi2', str(entry.extra_data))
        self.assertEqual(entry.extra_data['operation'], settings_audit.OPERATION)

    def test_saves_outside_an_audited_change_not_recorded(self):
        self.conn.host = 'https://unifi3.example.test'
        self.conn.save()
        self.assertFalse(AuditLog.objects.filter(extra_data__event='integration.updated').exists())


class ExportTests(_Base):
    def test_data_export_refused_without_a_file(self):
        with _broken_audit():
            r = self.c.post(reverse('core:export_data'), {'format': 'json', 'type': 'contacts',
                                                           'confirm_password': 'pw'})
        self.assertRefused(r)
        self.assertNotIn('attachment', r.get('Content-Disposition', ''))

    def test_report_csv_refused(self):
        with _broken_audit():
            r = self.c.get('/reports/psa/profitability-by-client/?format=csv')
        self.assertRefused(r)
        self.assertNotEqual(r['Content-Type'].split(';')[0], 'text/csv')

    def test_export_normal_and_audited(self):
        r = self.c.post(reverse('core:export_data'), {'format': 'json', 'type': 'contacts',
                                                           'confirm_password': 'pw'})
        self.assertEqual(r.status_code, 200)
        self.assertIn('attachment', r['Content-Disposition'])
        entry = AuditLog.objects.filter(action='export', extra_data__operation='data_export').latest('id')
        self.assertTrue(entry.extra_data.get('correlation_id'))
        self.assertIn('clientst0r_export_contacts', entry.extra_data['filename'])

    def test_report_page_without_export_not_recorded_as_export(self):
        r = self.c.get('/reports/psa/profitability-by-client/')
        self.assertEqual(r.status_code, 200)
        self.assertFalse(AuditLog.objects.filter(action='export').exists())
