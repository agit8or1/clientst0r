"""Co-managed IT access, the MSP side (roadmap 77.10): the per-customer
switch and who holds the Co-managed IT role, with audit and delegation."""
from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings

from accounts.models import Membership, Role, RoleTemplate
from audit.models import AuditLog
from core.models import Organization, SystemSetting
from portal.comanaged import ROLE_SEED_KEY
from portal.models import CoManagedAccess
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech


def _login(user):
    c = Client()
    c.force_login(user)
    s = c.session
    s['2fa_prompted'] = True
    s.save()
    return c


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CoManagedManageTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        from psa.models import ClientPSASettings
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.save()
        cls.org = Organization.objects.create(name='CmMsp', slug='cm-msp', organization_type='co_managed')
        cls.other = Organization.objects.create(name='CmOther', slug='cm-msp-other')
        ClientPSASettings.objects.create(organization=cls.org, portal_enabled=True, enabled=True)
        cls.admin = User.objects.create_superuser('cm-admin', 'admin@msp.test', 'pw')
        cls.cust = User.objects.create_user('cm-cust', 'cust@acme.test', 'pw')
        cls.cust_m = Membership.objects.create(user=cls.cust, organization=cls.org, role=Role.READONLY)
        cls.tech = _make_msp_tech(User.objects.create_user('cm-tech2', 'tech@msp.test', 'pw'))
        cls.tech_m = Membership.objects.create(user=cls.tech, organization=cls.org, role=Role.READONLY)
        cls.role = RoleTemplate.objects.get(seed_key=ROLE_SEED_KEY, organization__isnull=True)
        cls.url = f'/accounts/organizations/{cls.org.pk}/co-managed/'

    def test_off_by_default_and_page_lists_customer_members_only(self):
        self.assertFalse(CoManagedAccess.objects.filter(organization=self.org).exists())
        r = _login(self.admin).get(self.url)
        self.assertContains(r, 'cm-cust')
        self.assertNotContains(r, 'cm-tech2')

    def test_switch_is_audited(self):
        c = _login(self.admin)
        r = c.post(self.url, {'action': 'settings', 'enabled': 'on', 'allow_doc_edit': 'on'})
        self.assertEqual(r.status_code, 302)
        a = CoManagedAccess.objects.get(organization=self.org)
        self.assertEqual((a.enabled, a.allow_asset_edit, a.allow_doc_edit), (True, False, True))
        entry = AuditLog.objects.get(extra_data__event='comanaged.access_changed')
        self.assertEqual(entry.extra_data['after'], {'enabled': True, 'allow_doc_edit': True})
        self.assertEqual(entry.organization_id, self.org.pk)
        c.post(self.url, {'action': 'settings'})
        a.refresh_from_db()
        self.assertFalse(a.enabled)
        self.assertEqual(AuditLog.objects.filter(extra_data__event='comanaged.access_changed').count(), 2)

    def test_grant_and_revoke_role(self):
        c = _login(self.admin)
        c.post(self.url, {'action': 'grant', 'membership_id': self.cust_m.pk})
        self.assertTrue(self.cust_m.additional_roles.filter(pk=self.role.pk).exists())
        self.assertTrue(AuditLog.objects.filter(extra_data__event='comanaged.member_granted',
                                                object_id=self.cust_m.pk).exists())
        c.post(self.url, {'action': 'revoke', 'membership_id': self.cust_m.pk})
        self.assertFalse(self.cust_m.additional_roles.filter(pk=self.role.pk).exists())
        self.assertTrue(AuditLog.objects.filter(extra_data__event='comanaged.member_revoked').exists())

    def test_never_granted_to_msp_staff_or_another_customers_member(self):
        c = _login(self.admin)
        self.assertEqual(c.post(self.url, {'action': 'grant', 'membership_id': self.tech_m.pk}).status_code, 404)
        olga = User.objects.create_user('cm-olga2', 'o@other.test', 'pw')
        om = Membership.objects.create(user=olga, organization=self.other, role=Role.READONLY)
        self.assertEqual(c.post(self.url, {'action': 'grant', 'membership_id': om.pk}).status_code, 404)
        self.assertFalse(self.tech_m.additional_roles.exists())
        self.assertFalse(om.additional_roles.exists())

    def test_technician_without_settings_permission_gets_404(self):
        # The technician's membership is the simple Read-Only role: no
        # organization settings or member management here.
        c = _login(self.tech)
        self.assertEqual(c.get(self.url).status_code, 404)
        self.assertEqual(c.post(self.url, {'action': 'settings', 'enabled': 'on'}).status_code, 404)
        self.assertFalse(CoManagedAccess.objects.filter(organization=self.org).exists())

    def test_customer_user_cannot_manage(self):
        r = _login(self.cust).post(self.url, {'action': 'settings', 'enabled': 'on'})
        self.assertNotEqual(r.status_code, 200)
        self.assertFalse(CoManagedAccess.objects.filter(organization=self.org).exists())

    def test_customer_detail_links_the_page(self):
        r = _login(self.admin).get(f'/accounts/organizations/{self.org.pk}/')
        self.assertContains(r, self.url)
