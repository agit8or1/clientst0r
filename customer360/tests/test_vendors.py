"""116.5 vendor catalog categories and customer vendor accounts."""
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.db import connection
from django.test import RequestFactory, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role, RoleTemplate
from assets.models import Asset, Contact, Service, Vendor
from audit.models import AuditLog
from core.a11y_lint import check_html
from core.models import Organization
from customer360.models import CustomerVendorAccount
from locations.models import WAN, Location
from monitoring.models import Expiration
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech
from vault.models import Password

SECRET = 'S3cr3t-Value-Never-Shown'


def _scoped_tech(username, org, role=Role.OWNER, role_template=None):
    user = _make_msp_tech(User.objects.create_user(username, f'{username}@x.test', 'pw'))
    profile = user.profile
    profile.client_scope = 'selected'
    profile.save()
    profile.scope_organizations.add(org)
    Membership.objects.create(user=user, organization=org, role=role, role_template=role_template)
    return user


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class VendorAccountTestBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Acme', slug='acme-c360v')
        cls.other = Organization.objects.create(name='Globex', slug='globex-c360v')
        cls.isp = Vendor.objects.create(name='FastNet', slug='fastnet', category='isp')
        cls.registrar = Vendor.objects.create(name='RegCo', slug='regco', category='registrar')
        cls.tech = _scoped_tech('c360v-tech', cls.org)
        cls.contact = Contact.objects.create(organization=cls.org, first_name='Ann', last_name='Admin')
        cls.other_contact = Contact.objects.create(organization=cls.other, first_name='Ole', last_name='Other')
        cls.location = Location.objects.create(organization=cls.org, name='HQ')
        cls.other_location = Location.objects.create(organization=cls.other, name='Plant')
        cls.asset = Asset.objects.create(organization=cls.org, name='FW-1', asset_type='firewall')
        cls.service = Service.objects.create(organization=cls.org, name='Internet')
        cls.secret = Password.objects.create(organization=cls.org, title='FastNet portal', username='acme-admin')
        cls.secret.set_password(SECRET)
        cls.secret.save()
        cls.other_secret = Password.objects.create(organization=cls.other, title='Globex portal')

    def login(self, user):
        self.client.force_login(user)
        s = self.client.session
        s['2fa_prompted'] = True
        s.save()

    def url(self, name, org=None, *args):
        return reverse(f'customer360:{name}', args=[(org or self.org).pk, *args])

    def payload(self, **kw):
        data = {
            'vendor': self.isp.pk, 'account_number': 'ACC-1', 'services_provided': 'Fiber 1G',
            'is_active': 'on', 'billing_responsibility': 'customer', 'renewal_notice_days': 30,
            'portal_url': 'https://portal.fastnet.test', 'support_phone': '555-0100',
        }
        data.update(kw)
        return data

    def make_account(self, org=None, **kw):
        kw.setdefault('vendor', self.isp)
        return CustomerVendorAccount.objects.create(organization=org or self.org, **kw)


class CrudTests(VendorAccountTestBase):

    def test_create_with_links_and_audit(self):
        self.login(self.tech)
        r = self.client.post(self.url('vendor_account_create'), self.payload(
            primary_contact=self.contact.pk, authorized_contacts=[self.contact.pk],
            locations=[self.location.pk], assets=[self.asset.pk], services=[self.service.pk],
            credential=self.secret.pk))
        self.assertEqual(r.status_code, 302, getattr(r, 'context', None) and r.context['form'].errors)
        acct = CustomerVendorAccount.objects.get()
        self.assertEqual(acct.organization, self.org)
        self.assertEqual(acct.created_by, self.tech)
        self.assertEqual(list(acct.locations.all()), [self.location])
        self.assertEqual(list(acct.assets.all()), [self.asset])
        self.assertEqual(list(acct.services.all()), [self.service])
        self.assertEqual(acct.credential, self.secret)
        self.assertTrue(AuditLog.objects.filter(action='create', object_type='customer_vendor_account',
                                                object_id=acct.pk, organization=self.org).exists())

    def test_list_detail_edit(self):
        acct = self.make_account(account_number='ACC-9')
        self.login(self.tech)
        r = self.client.get(self.url('vendor_account_list'))
        self.assertContains(r, 'FastNet')
        r = self.client.get(self.url('vendor_account_detail', None, acct.pk))
        self.assertContains(r, 'ACC-9')
        r = self.client.post(self.url('vendor_account_edit', None, acct.pk),
                             self.payload(account_number='ACC-10'))
        self.assertEqual(r.status_code, 302)
        acct.refresh_from_db()
        self.assertEqual(acct.account_number, 'ACC-10')
        log = AuditLog.objects.get(action='update', object_type='customer_vendor_account', object_id=acct.pk)
        self.assertIn('account_number', log.extra_data['changed'])

    def test_archive_is_soft_and_restorable(self):
        acct = self.make_account()
        self.login(self.tech)
        r = self.client.post(self.url('vendor_account_archive', None, acct.pk))
        self.assertEqual(r.status_code, 302)
        acct.refresh_from_db()
        self.assertTrue(acct.archived)
        self.assertEqual(acct.archived_by, self.tech)
        self.assertTrue(AuditLog.objects.filter(action='delete', object_type='customer_vendor_account',
                                                object_id=acct.pk).exists())
        detail = self.url('vendor_account_detail', None, acct.pk)
        self.assertNotContains(self.client.get(self.url('vendor_account_list')), f'href="{detail}"')
        self.assertContains(self.client.get(self.url('vendor_account_list') + '?archived=1'), f'href="{detail}"')
        self.client.post(self.url('vendor_account_archive', None, acct.pk), {'restore': '1'})
        acct.refresh_from_db()
        self.assertFalse(acct.archived)

    def test_archive_needs_post(self):
        acct = self.make_account()
        self.login(self.tech)
        self.assertEqual(self.client.get(self.url('vendor_account_archive', None, acct.pk)).status_code, 405)

    def test_third_party_billing_needs_a_name(self):
        self.login(self.tech)
        r = self.client.post(self.url('vendor_account_create'), self.payload(billing_responsibility='third_party'))
        self.assertEqual(r.status_code, 200)
        self.assertIn('billing_party', r.context['form'].errors)

    def test_end_before_start_refused(self):
        self.login(self.tech)
        r = self.client.post(self.url('vendor_account_create'), self.payload(
            contract_start='2027-01-10', contract_end='2027-01-01'))
        self.assertIn('contract_end', r.context['form'].errors)


class AccessTests(VendorAccountTestBase):

    def test_other_customer_is_404_for_view_and_edit(self):
        acct = self.make_account(org=self.other)
        self.login(self.tech)
        for url in (self.url('vendor_account_list', self.other),
                    self.url('vendor_account_create', self.other),
                    self.url('vendor_account_detail', self.other, acct.pk),
                    self.url('vendor_account_edit', self.other, acct.pk)):
            self.assertEqual(self.client.get(url).status_code, 404, url)
        self.assertEqual(self.client.post(self.url('vendor_account_archive', self.other, acct.pk)).status_code, 404)
        self.assertEqual(self.client.post(self.url('vendor_account_edit', self.other, acct.pk),
                                          self.payload()).status_code, 404)
        # Another customer's account through this customer's URL: 404 too.
        self.assertEqual(self.client.get(self.url('vendor_account_detail', self.org, acct.pk)).status_code, 404)
        acct.refresh_from_db()
        self.assertFalse(acct.archived)

    def test_customer_user_gets_404(self):
        acct = self.make_account()
        customer = User.objects.create_user('c360v-customer', password='pw')
        Membership.objects.create(user=customer, organization=self.org, role=Role.OWNER)
        self.login(customer)
        for url in (self.url('vendor_account_list'), self.url('vendor_account_create'),
                    self.url('vendor_account_detail', None, acct.pk), reverse('customer360:vendor_catalog')):
            self.assertEqual(self.client.get(url).status_code, 404, url)

    def test_read_only_role_cannot_edit(self):
        acct = self.make_account()
        reader = _scoped_tech('c360v-reader', self.org, role=Role.READONLY)
        self.login(reader)
        self.assertEqual(self.client.get(self.url('vendor_account_detail', None, acct.pk)).status_code, 200)
        self.assertEqual(self.client.get(self.url('vendor_account_create')).status_code, 403)
        self.assertEqual(self.client.post(self.url('vendor_account_archive', None, acct.pk)).status_code, 403)

    def test_foreign_links_refused(self):
        self.login(self.tech)
        r = self.client.post(self.url('vendor_account_create'), self.payload(
            primary_contact=self.other_contact.pk, locations=[self.other_location.pk],
            credential=self.other_secret.pk))
        self.assertEqual(r.status_code, 200)
        errors = r.context['form'].errors
        for field in ('primary_contact', 'locations', 'credential'):
            self.assertIn(field, errors)
        self.assertFalse(CustomerVendorAccount.objects.exists())

    def test_catalog_lists_only_visible_customers(self):
        mine = self.make_account(account_number='MINE')
        theirs = self.make_account(org=self.other, account_number='THEIRS')
        self.login(self.tech)
        r = self.client.get(reverse('customer360:vendor_catalog'))
        self.assertContains(r, 'MINE')
        self.assertContains(r, self.url('vendor_account_detail', None, mine.pk))
        self.assertNotContains(r, self.url('vendor_account_detail', self.other, theirs.pk))
        self.assertNotContains(r, 'THEIRS')


class CredentialTests(VendorAccountTestBase):

    def test_detail_shows_title_never_secret(self):
        acct = self.make_account(credential=self.secret)
        self.login(self.tech)
        r = self.client.get(self.url('vendor_account_detail', None, acct.pk))
        self.assertContains(r, 'FastNet portal')
        body = r.content.decode()
        self.assertNotIn(SECRET, body)
        self.assertNotIn('acme-admin', body)

    def test_vault_access_respected(self):
        acct = self.make_account(credential=self.secret)
        tpl = RoleTemplate.objects.create(name='No vault', vault_view=False, vault_view_password=False,
                                          assets_view=True, assets_edit=True)
        novault = _scoped_tech('c360v-novault', self.org, role=Role.ADMIN, role_template=tpl)
        self.login(novault)
        r = self.client.get(self.url('vendor_account_detail', None, acct.pk))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'FastNet portal')
        self.assertContains(r, 'you do not have access')
        # The edit form leaves the hidden reference alone instead of clearing it.
        r = self.client.get(self.url('vendor_account_edit', None, acct.pk))
        self.assertNotIn('credential', r.context['form'].fields)
        self.assertNotContains(r, 'FastNet portal')
        self.client.post(self.url('vendor_account_edit', None, acct.pk), self.payload())
        acct.refresh_from_db()
        self.assertEqual(acct.credential_id, self.secret.pk)


class RenewalTests(VendorAccountTestBase):

    def test_renewal_appears_once_and_follows_the_account(self):
        self.login(self.tech)
        end = timezone.localdate() + timedelta(days=10)
        self.client.post(self.url('vendor_account_create'), self.payload(contract_end=end.isoformat()))
        acct = CustomerVendorAccount.objects.get()
        self.assertEqual(Expiration.objects.count(), 1)
        exp = Expiration.objects.get()
        self.assertEqual((exp.organization, exp.expiration_type, exp.warning_days), (self.org, 'contract', 30))
        self.assertEqual(acct.expiration_id, exp.pk)

        later = end + timedelta(days=5)
        self.client.post(self.url('vendor_account_edit', None, acct.pk),
                         self.payload(contract_end=later.isoformat(), auto_renew='on'))
        self.assertEqual(Expiration.objects.count(), 1)
        exp.refresh_from_db()
        self.assertEqual(timezone.localtime(exp.expires_at).date(), later)
        self.assertTrue(exp.auto_renew)

        # Shown in the existing Expirations list, once.
        self.client.get(reverse('accounts:switch_organization', args=[self.org.pk]))
        r = self.client.get(reverse('monitoring:expiration_list'))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content.decode().count('FastNet contract'), 1)

        self.client.post(self.url('vendor_account_archive', None, acct.pk))
        self.assertEqual(Expiration.objects.count(), 0)
        self.client.post(self.url('vendor_account_archive', None, acct.pk), {'restore': '1'})
        self.assertEqual(Expiration.objects.count(), 1)

    def test_no_end_date_no_row(self):
        self.login(self.tech)
        self.client.post(self.url('vendor_account_create'), self.payload())
        self.assertEqual(Expiration.objects.count(), 0)

    def test_expiry_email_sent_once(self):
        from core.models import SystemSetting
        from customer360.vendor_accounts import sync_renewal
        from monitoring import expiry_notifications as en
        acct = self.make_account(contract_end=timezone.localdate() + timedelta(days=5))
        sync_renewal(acct)
        far = self.make_account(vendor=self.registrar, contract_end=timezone.localdate() + timedelta(days=200))
        sync_renewal(far)
        settings = SystemSetting.get_settings()
        due = en.collect_vendor_contract_due(settings)
        self.assertEqual(len(due), 1)
        self.assertIn(f'/customers/360/{self.org.pk}/vendors/{acct.pk}/', due[0].path)
        with mock.patch.object(en, 'get_smtp_connection', return_value=object()), \
                mock.patch.object(en, 'notification_recipients', return_value=['ops@x.test']), \
                mock.patch.object(en, 'send_to_recipients', return_value=1) as send:
            first = en.check_vendor_contract_expiry(settings)
            second = en.check_vendor_contract_expiry(settings)
        self.assertEqual(first['notified'], 1)
        self.assertEqual((second['notified'], second['skipped']), (0, 1))
        self.assertEqual(send.call_count, 1)


class WanLinkTests(VendorAccountTestBase):

    def test_wan_form_offers_only_this_customers_isp_accounts(self):
        from locations.forms import WANForm
        mine = self.make_account(account_number='ISP-MINE')
        self.make_account(vendor=self.registrar, account_number='REG-MINE')
        self.make_account(org=self.other, account_number='ISP-THEIRS')
        archived = self.make_account(account_number='ISP-OLD')
        archived.archived = True
        archived.save()
        form = WANForm(organization=self.org, location=self.location, user=self.tech)
        self.assertEqual(list(form.fields['vendor_account'].queryset), [mine])
        # Not offered to a customer user.
        customer = User.objects.create_user('c360v-wan-customer', password='pw')
        Membership.objects.create(user=customer, organization=self.org, role=Role.OWNER)
        self.assertNotIn('vendor_account', WANForm(organization=self.org, location=self.location,
                                                   user=customer).fields)

    def test_wan_link_saves_and_fills_isp_name(self):
        mine = self.make_account(account_number='ISP-MINE')
        theirs = self.make_account(org=self.other, account_number='ISP-THEIRS')
        self.login(self.tech)
        self.client.get(reverse('accounts:switch_organization', args=[self.org.pk]))
        url = reverse('locations:wan_create', args=[self.location.pk])
        base = {'name': 'Primary', 'wan_type': 'internet', 'status': 'active', 'isp_name': '',
                'monitor_interval_minutes': 5}
        r = self.client.post(url, dict(base, vendor_account=theirs.pk))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(WAN.objects.exists())
        r = self.client.post(url, dict(base, vendor_account=mine.pk))
        self.assertEqual(r.status_code, 302, r.context and r.context['form'].errors)
        wan = WAN.objects.get()
        self.assertEqual(wan.vendor_account, mine)
        self.assertEqual(wan.isp_name, 'FastNet')
        self.assertEqual(wan.isp_account_number, 'ISP-MINE')


class ValidationAndA11yTests(VendorAccountTestBase):

    def test_portal_url_must_be_http(self):
        self.login(self.tech)
        for bad in ('javascript:alert(1)', 'ftp://files.test/x', 'data:text/html,hi', 'not a url'):
            r = self.client.post(self.url('vendor_account_create'), self.payload(portal_url=bad))
            self.assertIn('portal_url', r.context['form'].errors, bad)
        self.assertFalse(CustomerVendorAccount.objects.exists())

    def test_catalog_vendor_urls_must_be_http(self):
        from assets.forms import VendorForm
        form = VendorForm(data={'name': 'X', 'slug': 'x', 'website': 'ftp://x.test', 'support_url':
                                'javascript:alert(1)', 'default_lead_time_days': 7, 'category': 'isp'})
        self.assertFalse(form.is_valid())
        self.assertIn('website', form.errors)
        self.assertIn('support_url', form.errors)

    def test_pages_have_labelled_controls(self):
        acct = self.make_account(credential=self.secret, contract_end=timezone.localdate())
        self.login(self.tech)
        for url in (self.url('vendor_account_list'), self.url('vendor_account_create'),
                    self.url('vendor_account_detail', None, acct.pk), self.url('vendor_account_edit', None, acct.pk),
                    reverse('customer360:vendor_catalog')):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertEqual(check_html(r.content.decode()), [], url)


class SectionTests(VendorAccountTestBase):

    def request(self, user):
        req = RequestFactory().get('/')
        req.user = user
        req.is_staff_user = True
        req.current_organization = self.org
        return req

    def test_section_context_and_template(self):
        from django.template.loader import render_to_string
        from accounts import authz_cache
        from customer360.vendors_section import section_context
        self.make_account(account_number='ACC-S', contract_end=timezone.localdate() + timedelta(days=3))
        self.make_account(vendor=self.registrar)
        self.make_account(org=self.other, account_number='HIDDEN')
        req = self.request(self.tech)
        token = authz_cache.bind_request(req)
        try:
            section_context(req, self.org)  # warm the request's authorization memo
            with CaptureQueriesContext(connection) as ctx:
                data = section_context(req, self.org)
            self.assertLessEqual(len(ctx.captured_queries), 2, [q['sql'] for q in ctx.captured_queries])
        finally:
            authz_cache.unbind(token)
        self.assertEqual(data['vendor_account_count'], 2)
        self.assertEqual(len(data['vendor_renewals_due']), 1)
        html = render_to_string('customer360/_section_vendors.html', data)
        self.assertIn('ACC-S', html)
        self.assertNotIn('HIDDEN', html)
        self.assertEqual(check_html(html), [])

    def test_section_hidden_from_others(self):
        from customer360.vendors_section import section_context
        outsider = _scoped_tech('c360v-outsider', self.other)
        self.assertIsNone(section_context(self.request(outsider), self.org))
        customer = User.objects.create_user('c360v-sec-customer', password='pw')
        Membership.objects.create(user=customer, organization=self.org, role=Role.OWNER)
        req = self.request(customer)
        req.is_staff_user = False
        self.assertIsNone(section_context(req, self.org))
