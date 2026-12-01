"""Vault access rules: CRUD pages (31.3), the access-denied page (31.3) and the
"N access rules apply" badge on the entry page (31.4)."""
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role, RoleTemplate
from audit.models import AuditLog
from core.models import Organization
from vault.models import Password, VaultAccessRule
from vault.tests_extension_gate import TEST_MIDDLEWARE


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AccessRuleUITests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Rules UI', slug='rules-ui')
        tpl = RoleTemplate.objects.create(
            name='rules ui admin', vault_view=True, vault_view_password=True,
            vault_manage_access_rules=True)
        cls.admin = User.objects.create_user('rules-ui-admin', password='pw')
        Membership.objects.create(user=cls.admin, organization=cls.org, role=Role.ADMIN,
                                  role_template=tpl)
        cls.entry = Password.objects.create(organization=cls.org, title='Firewall login',
                                            username='root')
        cls.entry.set_password('pw-value')
        cls.entry.save()

    def setUp(self):
        cache.clear()
        self.c = Client()
        self.c.force_login(self.admin)
        s = self.c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.id
        s.save()

    def test_create_edit_delete_round_trip_is_audited(self):
        r = self.c.post(reverse('vault:access_rule_create'), {
            'name': 'Office only', 'effect': 'deny', 'scope': 'organization',
            'priority': '50', 'is_active': 'on', 'blocked_countries': 'cn, ru'})
        self.assertRedirects(r, reverse('vault:access_rule_list'))
        rule = VaultAccessRule.objects.get(name='Office only')
        self.assertEqual(rule.organization, self.org)
        self.assertEqual(rule.effect, 'deny')
        self.assertEqual(rule.priority, 50)
        self.assertEqual(sorted(rule.blocked_countries), ['CN', 'RU'])
        self.assertContains(self.c.get(reverse('vault:access_rule_list')), 'Office only')

        self.c.post(reverse('vault:access_rule_edit', args=[rule.pk]), {
            'name': 'Office only v2', 'effect': 'deny', 'scope': 'organization',
            'priority': '60', 'is_active': 'on'})
        rule.refresh_from_db()
        self.assertEqual((rule.name, rule.priority), ('Office only v2', 60))

        # GET on delete asks for confirmation and removes nothing.
        self.assertEqual(self.c.get(reverse('vault:access_rule_delete', args=[rule.pk])).status_code, 200)
        self.assertTrue(VaultAccessRule.objects.filter(pk=rule.pk).exists())
        self.c.post(reverse('vault:access_rule_delete', args=[rule.pk]))
        self.assertFalse(VaultAccessRule.objects.filter(pk=rule.pk).exists())
        actions = set(AuditLog.objects.filter(object_type='vault.VaultAccessRule')
                      .values_list('action', flat=True))
        self.assertTrue({'create', 'update', 'delete'} <= actions)

    def test_invalid_rules_are_refused(self):
        before = VaultAccessRule.objects.count()
        for data in ({'name': '', 'scope': 'organization'},
                     {'name': 'No target', 'scope': 'item'},
                     {'name': 'Backwards', 'scope': 'organization',
                      'allowed_hour_start': '17:00', 'allowed_hour_end': '09:00'}):
            r = self.c.post(reverse('vault:access_rule_create'), data)
            self.assertEqual(r.status_code, 200)  # form shown again with the error
        self.assertEqual(VaultAccessRule.objects.count(), before)

    def test_user_without_the_permission_is_refused(self):
        plain = User.objects.create_user('rules-ui-plain', password='pw')
        tpl = RoleTemplate.objects.create(name='rules ui viewer', vault_view=True,
                                          vault_manage_access_rules=False)
        Membership.objects.create(user=plain, organization=self.org, role=Role.READONLY,
                                  role_template=tpl)
        c = Client()
        c.force_login(plain)
        s = c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.id
        s.save()
        self.assertEqual(c.get(reverse('vault:access_rule_list')).status_code, 403)
        self.assertEqual(c.get(reverse('vault:access_rule_create')).status_code, 403)

    @patch('vault.access_rules._country_for_ip', return_value='CN')
    def test_blocked_entry_shows_access_denied_page(self, _cc):
        rule = VaultAccessRule.objects.create(
            organization=self.org, name='Block CN', scope='organization', effect='deny',
            blocked_countries=['CN'])
        r = self.c.get(reverse('vault:password_detail', args=[self.entry.pk]))
        self.assertEqual(r.status_code, 403)
        self.assertTemplateUsed(r, 'vault/access_denied.html')
        self.assertContains(r, 'Access blocked by access rule', status_code=403)
        self.assertContains(r, f'Rule #{rule.pk}', status_code=403)

    def test_badge_counts_only_active_rules_that_apply(self):
        url = reverse('vault:password_detail', args=[self.entry.pk])
        r0 = self.c.get(url)
        self.assertEqual(r0.context['applicable_rule_count'], 0)
        self.assertNotContains(r0, 'rules apply')
        self.assertNotContains(r0, 'rule applies')
        VaultAccessRule.objects.create(organization=self.org, name='Org wide', scope='organization',
                                       effect='allow')
        VaultAccessRule.objects.create(organization=self.org, name='This entry', scope='item',
                                       effect='allow', target_password=self.entry)
        other = Password.objects.create(organization=self.org, title='Other entry')
        VaultAccessRule.objects.create(organization=self.org, name='Other entry rule', scope='item',
                                       effect='allow', target_password=other)
        VaultAccessRule.objects.create(organization=self.org, name='Switched off', scope='organization',
                                       effect='allow', is_active=False)
        r = self.c.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['applicable_rule_count'], 2)
        self.assertContains(r, '2 access rules apply')
