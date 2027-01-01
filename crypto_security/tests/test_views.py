from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from audit.models import AuditLog
from core.models import SystemSetting
from crypto_security import access
from crypto_security.ingest import Fact, store
from crypto_security.models import (
    CollectionAuthorization,
    CryptoSecuritySettings,
    ScopeSwitch,
)
from psa.tests._base import TEST_MIDDLEWARE

from .test_authorization import AuthorizationTests, turn_on


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PageTests(TestCase):
    draft, approved = AuthorizationTests.draft, AuthorizationTests.approved

    @classmethod
    def setUpTestData(cls):
        AuthorizationTests.setUpTestData.__func__(cls)
        cls.root = User.objects.create_superuser('root', password='pw-root-1')
        cls.plain = User.objects.create_user('plain', password='x')

    def setUp(self):
        turn_on(self.org)
        self.client.force_login(self.root)

    def url(self, name, *args):
        return reverse(f'crypto_security:{name}', args=args)

    def every_page(self):
        row = self.draft(assets=[self.asset])
        return [self.url('overview'), self.url('settings'), self.url('customer', self.org.pk),
                self.url('inventory', self.org.pk), self.url('scope_list', self.org.pk),
                self.url('scope_new', self.org.pk), self.url('scope_detail', self.org.pk, row.pk)]

    def test_pages_open_and_are_gone_while_the_module_is_off(self):
        pages = self.every_page()
        for page in pages:
            self.assertEqual(self.client.get(page).status_code, 200, page)
        row = SystemSetting.get_settings()
        row.crypto_security_enabled = False
        row.save()
        for page in pages:
            self.assertEqual(self.client.get(page).status_code, 404, page)

    def test_people_without_permission_get_nothing(self):
        pages = self.every_page()
        self.client.force_login(self.plain)
        for page in pages:
            self.assertIn(self.client.get(page).status_code, (403, 404), page)
        self.client.logout()
        for page in pages:
            self.assertEqual(self.client.get(page).status_code, 302, page)

    def test_a_scope_of_another_customer_is_not_found(self):
        row = self.draft(assets=[self.asset])
        self.assertEqual(self.client.get(self.url('scope_detail', self.other.pk, row.pk)).status_code, 404)

    def form(self, **kwargs):
        return {'source': 'import', 'assets': [self.asset.pk], 'categories': ['vpn'], 'justification': 'Review',
                'effective_from': '2026-01-01T00:00', 'expires_at': '2026-06-01T00:00',
                'min_interval_minutes': 1440, 'retention_days': 365, **kwargs}

    def test_create_approve_with_password_and_revoke(self):
        self.client.post(self.url('scope_new', self.org.pk), self.form())
        row = CollectionAuthorization.objects.get()
        self.assertEqual((row.status, row.requested_by), ('draft', self.root))
        decide = self.url('scope_decide', self.org.pk, row.pk)
        for wrong in ({}, {'confirm_password': 'nope'}):
            self.client.post(decide, {'action': 'approve', **wrong})
            row.refresh_from_db()
            self.assertEqual(row.status, 'draft')
        self.client.post(decide, {'action': 'approve', 'confirm_password': 'pw-root-1'})
        row.refresh_from_db()
        self.assertEqual(row.status, 'approved')
        self.client.post(decide, {'action': 'revoke'})
        row.refresh_from_db()
        self.assertEqual(row.status, 'revoked')
        self.assertEqual(AuditLog.objects.filter(
            object_type='crypto_security.CollectionAuthorization').count(), 3)

    def test_assets_of_another_customer_cannot_be_chosen(self):
        for extra in ({'assets': [self.foreign.pk]}, {'assets': []}, {'categories': ['anything']}):
            self.assertEqual(self.client.post(self.url('scope_new', self.org.pk), self.form(**extra)).status_code, 200)
        self.assertFalse(CollectionAuthorization.objects.exists())

    def test_emergency_stop_is_one_click_and_lifting_needs_the_password(self):
        url = self.url('emergency_stop')
        self.client.post(url, {'action': 'stop', 'reason': 'test'})
        self.assertIsNotNone(CryptoSecuritySettings.get().suspended_at)
        self.client.post(url, {'action': 'resume'})
        self.assertIsNotNone(CryptoSecuritySettings.get().suspended_at)
        self.client.post(url, {'action': 'resume', 'confirm_password': 'pw-root-1'})
        self.assertIsNone(CryptoSecuritySettings.get().suspended_at)
        self.assertEqual(self.client.get(url).status_code, 405)

    def test_some_switches_need_their_own_permission(self):
        conf = CryptoSecuritySettings.get()
        data = {'max_authorization_days': conf.max_authorization_days, 'max_exception_days': conf.max_exception_days,
                'digest_hour': conf.digest_hour, 'escalate_days': conf.escalate_days or 0,
                'auto_ticket_level': conf.auto_ticket_level, 'confirm_password': 'pw-root-1'}   # every switch off
        names = ('integrations_enabled', 'scheduled_assessments_enabled')
        with mock.patch.object(access, 'can_manage_install', side_effect=lambda _u, perm: perm == access.SETTINGS_PERM):
            self.client.post(self.url('settings'), data)
        conf = CryptoSecuritySettings.get()
        self.assertFalse(conf.reports_enabled)
        self.assertEqual([getattr(conf, name) for name in names], [True, True])
        self.client.post(self.url('settings'), data)
        conf = CryptoSecuritySettings.get()
        self.assertEqual([getattr(conf, name) for name in names], [False, False])

    def test_customer_switch(self):
        self.client.post(self.url('customer_switch', self.org.pk), {'enabled': '0'})
        self.assertFalse(ScopeSwitch.objects.get(organization=self.org).enabled)

    def test_inventory_shows_the_result_and_escapes_names(self):
        self.approved(all_assets=True)
        store(self.org, [Fact('vpn', 'RSA-1024', 'signature', 'enabled', 'high', self.asset, '<script>x</script>'),
                         Fact('vpn', 'Mystery', 'signature', 'enabled', 'high', self.asset, 'b')], source='import')
        page = self.client.get(self.url('inventory', self.org.pk))
        self.assertContains(page, 'Not allowed')
        self.assertContains(page, 'The name is not recognized.')
        self.assertNotContains(page, '<script>x</script>')
        self.assertNotContains(self.client.get(self.url('inventory', self.other.pk)), 'RSA-1024')
