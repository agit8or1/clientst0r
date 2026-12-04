"""116.15 cloud services and 116.16 line-of-business applications."""
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.db import connection
from django.test import RequestFactory, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role, RoleTemplate
from assets.models import Asset, Contact, Relationship, Service, Vendor
from audit.models import AuditLog
from core.a11y_lint import check_html
from core.models import Organization
from customer360 import cloud
from customer360 import verification as V
from customer360.models import BusinessApplication, CloudService, CustomerVendorAccount
from docs.models import Document
from licensing.models import LicenseAssignment, LicenseSubscription, SoftwareProduct
from locations.models import Location
from monitoring.models import Expiration, Rack, RackDevice
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech
from vault.models import Password

SECRET = 'Cl0ud-S3cret-Never-Shown'


def _scoped_tech(username, org, role=Role.OWNER, role_template=None):
    user = _make_msp_tech(User.objects.create_user(username, f'{username}@x.test', 'pw'))
    profile = user.profile
    profile.client_scope = 'selected'
    profile.save()
    profile.scope_organizations.add(org)
    Membership.objects.create(user=user, organization=org, role=role, role_template=role_template)
    return user


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CloudTestBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Acme', slug='acme-c360c')
        cls.other = Organization.objects.create(name='Globex', slug='globex-c360c')
        cls.tech = _scoped_tech('c360c-tech', cls.org)
        cls.vendor = Vendor.objects.create(name='Microsoft', slug='microsoft-c360c', category='software')
        cls.vacct = CustomerVendorAccount.objects.create(organization=cls.org, vendor=cls.vendor, account_number='MS-1')
        cls.other_vacct = CustomerVendorAccount.objects.create(organization=cls.other, vendor=cls.vendor)
        cls.contact = Contact.objects.create(organization=cls.org, first_name='Ann', last_name='Admin')
        cls.other_contact = Contact.objects.create(organization=cls.other, first_name='Ole', last_name='Other')
        cls.product = SoftwareProduct.objects.create(vendor='Microsoft', name='M365 Business Premium')
        cls.sub = LicenseSubscription.objects.create(organization=cls.org, product=cls.product, quantity_purchased=10)
        cls.other_sub = LicenseSubscription.objects.create(organization=cls.other, product=cls.product,
                                                           quantity_purchased=5)
        cls.doc = Document.objects.create(organization=cls.org, title='Tenant runbook', slug='tenant-runbook')
        cls.other_doc = Document.objects.create(organization=cls.other, title='Globex runbook', slug='globex-runbook')
        cls.kb = Document.objects.create(organization=None, is_global=True, title='Reset MFA', slug='reset-mfa')
        cls.secret = Password.objects.create(organization=cls.org, title='Global admin', username='admin@acme.test')
        cls.secret.set_password(SECRET)
        cls.secret.save()
        cls.other_secret = Password.objects.create(organization=cls.other, title='Globex admin')
        cls.server = Asset.objects.create(organization=cls.org, name='SRV-APP', asset_type='server')
        cls.dbserver = Asset.objects.create(organization=cls.org, name='SRV-SQL', asset_type='server')
        cls.other_asset = Asset.objects.create(organization=cls.other, name='GLX-SRV', asset_type='server')
        cls.location = Location.objects.create(organization=cls.org, name='HQ')

    def login(self, user, org=None):
        self.client.force_login(user)
        s = self.client.session
        s['2fa_prompted'] = True
        if org is not None:
            s['current_organization_id'] = org.pk
        s.save()

    def url(self, name, org=None, *args):
        return reverse(f'customer360:{name}', args=[(org or self.org).pk, *args])

    def cloud_payload(self, **kw):
        data = {'platform': 'm365', 'name': 'Acme tenant', 'is_active': 'on', 'auth_method': 'sso',
                'backup_coverage': 'partial', 'renewal_notice_days': 30,
                'admin_portal_url': 'https://admin.microsoft.com'}
        data.update(kw)
        return data

    def app_payload(self, **kw):
        data = {'name': 'Practice Manager', 'purpose': 'Case files', 'criticality': 'high', 'hosting': 'on_prem',
                'version': '12.1'}
        data.update(kw)
        return data

    def make_cloud(self, org=None, **kw):
        kw.setdefault('platform', 'm365')
        kw.setdefault('name', 'Tenant')
        return CloudService.objects.create(organization=org or self.org, **kw)

    def make_app(self, name, org=None, **kw):
        svc = Service.objects.create(organization=org or self.org, name=name)
        return BusinessApplication.objects.create(service=svc, **kw)


class CloudCrudTests(CloudTestBase):

    def test_create_with_links_and_audit(self):
        idp = self.make_cloud(platform='idp', name='Okta')
        self.login(self.tech)
        r = self.client.post(self.url('cloud_create'), self.cloud_payload(
            vendor_account=self.vacct.pk, reseller=self.vacct.pk, admin_contacts=[self.contact.pk],
            admin_users=[self.tech.pk], depends_on=[idp.pk], license_subscriptions=[self.sub.pk],
            documents=[self.doc.pk], credential=self.secret.pk, tenant_identifier='acme.onmicrosoft.com',
            data_residency='EU', billing_cycle='annual'))
        self.assertEqual(r.status_code, 302, getattr(r, 'context', None) and r.context['form'].errors)
        svc = CloudService.objects.get(name='Acme tenant')
        self.assertEqual(svc.organization, self.org)
        self.assertEqual(svc.created_by, self.tech)
        self.assertEqual(list(svc.depends_on.all()), [idp])
        self.assertEqual(list(svc.license_subscriptions.all()), [self.sub])
        self.assertEqual(list(svc.admin_users.all()), [self.tech])
        self.assertEqual(svc.credential, self.secret)
        log = AuditLog.objects.get(action='create', object_type='cloud_service', object_id=svc.pk)
        self.assertEqual(log.organization, self.org)
        r = self.client.get(self.url('cloud_detail', None, svc.pk))
        self.assertContains(r, 'acme.onmicrosoft.com')
        self.assertContains(r, 'Okta')
        self.assertContains(r, 'Tenant runbook')

    def test_edit_records_changed_fields_and_archive_is_soft(self):
        svc = self.make_cloud(name='Old name')
        self.login(self.tech)
        r = self.client.post(self.url('cloud_edit', None, svc.pk), self.cloud_payload(name='New name'))
        self.assertEqual(r.status_code, 302)
        svc.refresh_from_db()
        self.assertEqual(svc.name, 'New name')
        log = AuditLog.objects.get(action='update', object_type='cloud_service', object_id=svc.pk)
        self.assertIn('name', log.extra_data['changed'])
        self.assertEqual(log.extra_data['before']['name'], 'Old name')
        self.client.post(self.url('cloud_archive', None, svc.pk))
        svc.refresh_from_db()
        self.assertTrue(svc.archived)
        self.assertTrue(AuditLog.objects.filter(action='delete', object_type='cloud_service').exists())
        detail = self.url('cloud_detail', None, svc.pk)
        self.assertNotContains(self.client.get(self.url('cloud_list')), f'href="{detail}"')
        self.assertContains(self.client.get(self.url('cloud_list') + '?archived=1'), f'href="{detail}"')
        self.client.post(self.url('cloud_archive', None, svc.pk), {'restore': '1'})
        svc.refresh_from_db()
        self.assertFalse(svc.archived)
        self.assertEqual(self.client.get(self.url('cloud_archive', None, svc.pk)).status_code, 405)

    def test_portal_url_must_be_http(self):
        self.login(self.tech)
        for bad in ('javascript:alert(1)', 'ftp://x.test/', 'data:text/html,hi'):
            r = self.client.post(self.url('cloud_create'), self.cloud_payload(admin_portal_url=bad))
            self.assertIn('admin_portal_url', r.context['form'].errors, bad)
        self.assertFalse(CloudService.objects.exists())


class ApplicationCrudTests(CloudTestBase):

    def test_create_makes_a_service_with_profile(self):
        cs = self.make_cloud(platform='azure', name='Azure sub')
        self.login(self.tech)
        r = self.client.post(self.url('app_create'), self.app_payload(
            technical_owner=self.tech.pk, business_owner=self.contact.pk, vendor_account=self.vacct.pk,
            cloud_service=cs.pk, server_assets=[self.server.pk], database_assets=[self.dbserver.pk],
            locations=[self.location.pk], license_subscription=self.sub.pk, support_contacts=[self.contact.pk],
            documents=[self.doc.pk], kb_articles=[self.kb.pk], recovery_procedure=self.doc.pk,
            credentials=[self.secret.pk], known_issues='Slow on Mondays'))
        self.assertEqual(r.status_code, 302, getattr(r, 'context', None) and r.context['form'].errors)
        app = BusinessApplication.objects.get()
        svc = app.service
        self.assertEqual((svc.organization, svc.name, svc.description, svc.criticality, svc.owner),
                         (self.org, 'Practice Manager', 'Case files', 'high', self.tech))
        self.assertEqual(list(app.server_assets.all()), [self.server])
        self.assertEqual(list(app.kb_articles.all()), [self.kb])
        self.assertEqual(list(app.credentials.all()), [self.secret])
        self.assertTrue(AuditLog.objects.filter(action='create', object_type='business_application',
                                                object_id=app.pk, organization=self.org).exists())
        r = self.client.get(self.url('app_detail', None, app.pk))
        for text in ('Practice Manager', '12.1', 'SRV-SQL', 'Reset MFA', 'Slow on Mondays', 'Azure sub'):
            self.assertContains(r, text)

    def test_profile_an_existing_service(self):
        existing = Service.objects.create(organization=self.org, name='Payroll', description='Pay people')
        self.login(self.tech)
        r = self.client.post(self.url('app_create'), {'existing_service': existing.pk, 'name': '', 'purpose': '',
                                                      'criticality': 'critical', 'hosting': 'saas'})
        self.assertEqual(r.status_code, 302, getattr(r, 'context', None) and r.context['form'].errors)
        app = BusinessApplication.objects.get()
        self.assertEqual(app.service, existing)
        existing.refresh_from_db()
        self.assertEqual((existing.name, existing.description, existing.criticality),
                         ('Payroll', 'Pay people', 'critical'))
        self.assertEqual(Service.objects.filter(organization=self.org).count(), 1)

    def test_edit_updates_service_and_audits(self):
        app = self.make_app('ERP')
        self.login(self.tech)
        r = self.client.post(self.url('app_edit', None, app.pk), self.app_payload(name='ERP 2', version='2'))
        self.assertEqual(r.status_code, 302, getattr(r, 'context', None) and r.context['form'].errors)
        app.refresh_from_db()
        self.assertEqual((app.service.name, app.version), ('ERP 2', '2'))
        log = AuditLog.objects.get(action='update', object_type='business_application')
        self.assertIn('name', log.extra_data['changed'])
        self.assertIn('version', log.extra_data['changed'])

    def test_duplicate_service_name_refused(self):
        Service.objects.create(organization=self.org, name='Practice Manager')
        self.login(self.tech)
        r = self.client.post(self.url('app_create'), self.app_payload())
        self.assertEqual(r.status_code, 200)
        self.assertIn('name', r.context['form'].errors)
        self.assertFalse(BusinessApplication.objects.exists())

    def test_archive_keeps_the_service(self):
        app = self.make_app('CRM')
        self.login(self.tech)
        self.client.post(self.url('app_archive', None, app.pk))
        app.refresh_from_db()
        self.assertTrue(app.archived)
        self.assertTrue(Service.objects.filter(pk=app.service_id).exists())
        self.assertTrue(AuditLog.objects.filter(action='delete', object_type='business_application').exists())


class AccessTests(CloudTestBase):

    def test_other_customer_is_404(self):
        svc = self.make_cloud(org=self.other)
        app = self.make_app('Globex app', org=self.other)
        self.login(self.tech)
        gets = [self.url('cloud_list', self.other), self.url('cloud_create', self.other),
                self.url('cloud_detail', self.other, svc.pk), self.url('cloud_edit', self.other, svc.pk),
                self.url('app_list', self.other), self.url('app_create', self.other),
                self.url('app_detail', self.other, app.pk), self.url('app_edit', self.other, app.pk),
                self.url('app_impact', self.other, app.pk),
                # another customer's record through this customer's URL
                self.url('cloud_detail', None, svc.pk), self.url('app_detail', None, app.pk),
                self.url('app_impact', None, app.pk)]
        for url in gets:
            self.assertEqual(self.client.get(url).status_code, 404, url)
        for url in (self.url('cloud_archive', self.other, svc.pk), self.url('app_archive', self.other, app.pk),
                    self.url('cloud_edit', None, svc.pk), self.url('app_archive', None, app.pk)):
            self.assertEqual(self.client.post(url, {}).status_code, 404, url)
        for obj in (svc, app):
            r = self.client.post(reverse('customer360:verify', args=[V.model_key(obj), obj.pk]),
                                 {'action': 'verify', 'source': 'manual'})
            self.assertEqual(r.status_code, 404)
        svc.refresh_from_db()
        app.refresh_from_db()
        self.assertFalse(svc.archived or app.archived)

    def test_customer_user_gets_404(self):
        svc = self.make_cloud()
        app = self.make_app('ERP')
        customer = User.objects.create_user('c360c-customer', password='pw')
        Membership.objects.create(user=customer, organization=self.org, role=Role.OWNER)
        self.login(customer)
        for url in (self.url('cloud_list'), self.url('cloud_create'), self.url('cloud_detail', None, svc.pk),
                    self.url('app_list'), self.url('app_detail', None, app.pk), self.url('app_impact', None, app.pk)):
            self.assertEqual(self.client.get(url).status_code, 404, url)

    def test_read_only_role_cannot_edit(self):
        svc = self.make_cloud()
        app = self.make_app('ERP')
        reader = _scoped_tech('c360c-reader', self.org, role=Role.READONLY)
        self.login(reader)
        self.assertEqual(self.client.get(self.url('cloud_detail', None, svc.pk)).status_code, 200)
        self.assertEqual(self.client.get(self.url('app_detail', None, app.pk)).status_code, 200)
        for url in (self.url('cloud_create'), self.url('cloud_edit', None, svc.pk), self.url('app_create'),
                    self.url('app_edit', None, app.pk)):
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.assertEqual(self.client.post(self.url('cloud_archive', None, svc.pk)).status_code, 403)
        self.assertEqual(self.client.post(self.url('app_archive', None, app.pk)).status_code, 403)

    def test_cloud_choices_limited_to_this_customer(self):
        from integrations.models import M365Connection
        theirs = self.make_cloud(org=self.other, name='Globex tenant')
        conn = M365Connection.objects.create(organization=self.other, name='Globex', tenant_id='glx')
        self.login(self.tech)
        r = self.client.get(self.url('cloud_create'))
        form = r.context['form']
        self.assertNotIn(theirs, form.fields['depends_on'].queryset)
        self.assertNotIn(self.other_sub, form.fields['license_subscriptions'].queryset)
        self.assertNotIn(self.other_contact, form.fields['admin_contacts'].queryset)
        r = self.client.post(self.url('cloud_create'), self.cloud_payload(
            vendor_account=self.other_vacct.pk, reseller=self.other_vacct.pk, admin_contacts=[self.other_contact.pk],
            depends_on=[theirs.pk], license_subscriptions=[self.other_sub.pk], documents=[self.other_doc.pk],
            credential=self.other_secret.pk, m365_connection=conn.pk))
        self.assertEqual(r.status_code, 200)
        errors = r.context['form'].errors
        for field in ('vendor_account', 'reseller', 'admin_contacts', 'depends_on', 'license_subscriptions',
                      'documents', 'credential', 'm365_connection'):
            self.assertIn(field, errors, field)
        self.assertFalse(CloudService.objects.filter(organization=self.org).exists())

    def test_application_choices_limited_to_this_customer(self):
        their_app = self.make_app('Globex app', org=self.other)
        their_cloud = self.make_cloud(org=self.other)
        their_service = Service.objects.create(organization=self.other, name='Globex service')
        self.login(self.tech)
        r = self.client.post(self.url('app_create'), self.app_payload(
            existing_service=their_service.pk, server_assets=[self.other_asset.pk],
            database_assets=[self.other_asset.pk], depends_on=[their_app.pk], cloud_service=their_cloud.pk,
            license_subscription=self.other_sub.pk, support_contacts=[self.other_contact.pk],
            documents=[self.other_doc.pk], recovery_procedure=self.other_doc.pk, credentials=[self.other_secret.pk],
            vendor_account=self.other_vacct.pk, business_owner=self.other_contact.pk))
        self.assertEqual(r.status_code, 200)
        errors = r.context['form'].errors
        for field in ('existing_service', 'server_assets', 'database_assets', 'depends_on', 'cloud_service',
                      'license_subscription', 'support_contacts', 'documents', 'recovery_procedure', 'credentials',
                      'vendor_account', 'business_owner'):
            self.assertIn(field, errors, field)
        self.assertFalse(BusinessApplication.objects.filter(service__organization=self.org).exists())


class CredentialTests(CloudTestBase):

    def novault_user(self):
        tpl = RoleTemplate.objects.create(name='No vault c360c', vault_view=False, vault_view_password=False,
                                          assets_view=True, assets_edit=True)
        return _scoped_tech('c360c-novault', self.org, role=Role.ADMIN, role_template=tpl)

    def test_detail_shows_title_never_secret(self):
        svc = self.make_cloud(credential=self.secret)
        app = self.make_app('ERP')
        app.credentials.add(self.secret)
        self.login(self.tech)
        for url in (self.url('cloud_detail', None, svc.pk), self.url('app_detail', None, app.pk),
                    self.url('cloud_edit', None, svc.pk), self.url('app_edit', None, app.pk)):
            body = self.client.get(url).content.decode()
            self.assertIn('Global admin', body, url)
            self.assertNotIn(SECRET, body, url)
            self.assertNotIn('admin@acme.test', body, url)

    def test_vault_visibility_respected_and_hidden_links_kept(self):
        svc = self.make_cloud(credential=self.secret)
        app = self.make_app('ERP')
        app.credentials.add(self.secret)
        user = self.novault_user()
        self.login(user)
        r = self.client.get(self.url('cloud_detail', None, svc.pk))
        self.assertNotContains(r, 'Global admin')
        self.assertContains(r, 'you do not have access')
        r = self.client.get(self.url('app_detail', None, app.pk))
        self.assertNotContains(r, 'Global admin')
        self.assertContains(r, '1 linked vault entry you do not have access to')
        r = self.client.get(self.url('app_edit', None, app.pk))
        self.assertNotContains(r, 'Global admin')
        self.client.post(self.url('cloud_edit', None, svc.pk), self.cloud_payload())
        self.client.post(self.url('app_edit', None, app.pk), self.app_payload(name='ERP'))
        svc.refresh_from_db()
        self.assertEqual(svc.credential_id, self.secret.pk)
        self.assertEqual(list(app.credentials.values_list('pk', flat=True)), [self.secret.pk])


class RenewalTests(CloudTestBase):

    def test_one_expiration_row_that_follows_the_service(self):
        self.login(self.tech)
        due = timezone.localdate() + timedelta(days=10)
        self.client.post(self.url('cloud_create'), self.cloud_payload(renewal_date=due.isoformat()))
        svc = CloudService.objects.get()
        exp = Expiration.objects.get()
        self.assertEqual((exp.organization, exp.expiration_type, exp.warning_days), (self.org, 'license', 30))
        self.assertEqual(svc.expiration_id, exp.pk)
        later = due + timedelta(days=30)
        for _ in range(2):  # saving twice never makes a second row
            self.client.post(self.url('cloud_edit', None, svc.pk),
                             self.cloud_payload(renewal_date=later.isoformat(), auto_renew='on'))
        self.assertEqual(Expiration.objects.count(), 1)
        exp.refresh_from_db()
        self.assertEqual(timezone.localtime(exp.expires_at).date(), later)
        self.assertTrue(exp.auto_renew)
        self.client.get(reverse('accounts:switch_organization', args=[self.org.pk]))
        r = self.client.get(reverse('monitoring:expiration_list'))
        self.assertEqual(r.content.decode().count('Acme tenant (Microsoft 365) renewal'), 1)
        self.client.post(self.url('cloud_archive', None, svc.pk))
        self.assertEqual(Expiration.objects.count(), 0)
        self.client.post(self.url('cloud_archive', None, svc.pk), {'restore': '1'})
        self.assertEqual(Expiration.objects.count(), 1)
        self.client.post(self.url('cloud_edit', None, svc.pk), self.cloud_payload(is_active=''))
        self.assertEqual(Expiration.objects.count(), 0)

    def test_no_date_no_row(self):
        self.login(self.tech)
        self.client.post(self.url('cloud_create'), self.cloud_payload())
        self.assertEqual(Expiration.objects.count(), 0)

    def test_expiry_email_sent_once(self):
        from core.models import SystemSetting
        from monitoring import expiry_notifications as en
        soon = self.make_cloud(name='Soon', renewal_date=timezone.localdate() + timedelta(days=5))
        cloud.sync_renewal(soon)
        far = self.make_cloud(name='Far', renewal_date=timezone.localdate() + timedelta(days=300))
        cloud.sync_renewal(far)
        settings = SystemSetting.get_settings()
        due = en.collect_cloud_service_due(settings)
        self.assertEqual(len(due), 1)
        self.assertIn(f'/customers/360/{self.org.pk}/cloud/{soon.pk}/', due[0].path)
        self.assertEqual(en.collect_vendor_contract_due(settings), [])
        with mock.patch.object(en, 'get_smtp_connection', return_value=object()), \
                mock.patch.object(en, 'notification_recipients', return_value=['ops@x.test']), \
                mock.patch.object(en, 'send_to_recipients', return_value=1) as send:
            first = en.check_cloud_service_renewals(settings)
            second = en.check_cloud_service_renewals(settings)
        self.assertEqual(first['notified'], 1)
        self.assertEqual((second['notified'], second['skipped']), (0, 1))
        self.assertEqual(send.call_count, 1)


class LicenseFigureTests(CloudTestBase):

    def page(self, svc):
        self.login(self.tech)
        return self.client.get(self.url('cloud_detail', None, svc.pk))

    def test_no_usage_data_means_no_counts_and_no_hint(self):
        svc = self.make_cloud()
        svc.license_subscriptions.add(self.sub)
        figures = cloud.service_license_figures(svc)
        self.assertEqual(len(figures), 1)
        self.assertEqual((figures[0]['purchased'], figures[0]['assigned'], figures[0]['available']), (10, None, None))
        self.assertEqual(cloud.license_hints(figures), [])
        r = self.page(svc)
        self.assertContains(r, 'No usage data')
        self.assertNotContains(r, 'Unused seats')

    def test_vendor_consumption_gives_counts_and_unused_hint_with_basis(self):
        synced = timezone.now() - timedelta(days=5)
        self.sub.source, self.sub.vendor_consumed, self.sub.last_synced_at = 'm365', 7, synced
        self.sub.vendor_subscription_id = 'sku-1'
        self.sub.save()
        svc = self.make_cloud()
        svc.license_subscriptions.add(self.sub)
        figures = cloud.service_license_figures(svc)
        self.assertEqual((figures[0]['assigned'], figures[0]['available']), (7, 3))
        self.assertTrue(figures[0]['stale'])
        hints = cloud.license_hints(figures)
        self.assertEqual([h['kind'] for h in hints], ['unused'])
        self.assertIn('3 of 10', hints[0]['text'])
        self.assertEqual(hints[0]['as_of'], synced)
        r = self.page(svc)
        self.assertContains(r, 'Synced from Microsoft 365')
        self.assertContains(r, 'Unused seats')
        self.assertContains(r, 'Stale')

    def test_assignments_count_and_redundancy(self):
        LicenseAssignment.objects.create(subscription=self.sub, assigned_to='ann@acme.test', contact=self.contact)
        second = LicenseSubscription.objects.create(organization=self.org, product=self.product, quantity_purchased=2)
        svc = self.make_cloud()
        svc.license_subscriptions.add(self.sub, second)
        figures = {f['subscription'].pk: f for f in cloud.service_license_figures(svc)}
        self.assertEqual((figures[self.sub.pk]['assigned'], figures[self.sub.pk]['available']), (1, 9))
        self.assertIsNone(figures[second.pk]['assigned'])
        kinds = sorted(h['kind'] for h in cloud.license_hints(list(figures.values())))
        self.assertEqual(kinds, ['redundant', 'unused'])
        # Cancelled subscriptions give no hints.
        second.status = 'cancelled'
        second.save()
        kinds = [h['kind'] for h in cloud.license_hints(cloud.service_license_figures(svc))]
        self.assertEqual(kinds, ['unused'])

    def test_other_customers_subscription_never_counted(self):
        svc = self.make_cloud()
        svc.license_subscriptions.add(self.other_sub)  # bypassing the form
        self.assertEqual(cloud.service_license_figures(svc), [])


class ImpactTests(CloudTestBase):

    def test_impact_from_recorded_links_only(self):
        core_app = self.make_app('SQL platform')
        core_app.server_assets.add(self.server)
        core_app.database_assets.add(self.dbserver)
        core_app.locations.add(self.location)
        middle = self.make_app('Practice Manager', license_subscription=self.sub)
        middle.depends_on.add(core_app)
        top = self.make_app('Billing portal')
        top.depends_on.add(middle)
        core_app.depends_on.add(top)  # a cycle must not loop
        archived = self.make_app('Old reports', archived=True)
        archived.depends_on.add(core_app)
        LicenseAssignment.objects.create(subscription=self.sub, assigned_to='ann@acme.test', contact=self.contact)
        LicenseAssignment.objects.create(subscription=self.other_sub, assigned_to='ole@globex.test')
        desktop = Asset.objects.create(organization=self.org, name='Reception PC', asset_type='workstation')
        Relationship.objects.create(organization=self.org, source_type='asset', source_id=desktop.pk,
                                    target_type='service', target_id=core_app.service_id, relation_type='depends')
        site = Location.objects.create(organization=self.org, name='Datacenter')
        rack = Rack.objects.create(organization=self.org, name='R1', site=site)
        RackDevice.objects.create(rack=rack, name='srv', start_unit=1, asset=self.server)

        data = cloud.impact(core_app)
        deps = {d['app'].service.name: d for d in data['dependent_apps']}
        self.assertEqual(set(deps), {'Practice Manager', 'Billing portal'})
        self.assertEqual(deps['Billing portal']['depth'], 2)
        self.assertEqual(deps['Billing portal']['via'], 'Practice Manager')
        self.assertEqual(data['dependent_assets'], [desktop])
        self.assertEqual(data['servers'], [self.server])
        self.assertEqual(data['databases'], [self.dbserver])
        self.assertEqual(data['sites'], [self.location])
        self.assertEqual(data['hosting_sites'], [site])
        self.assertEqual(data['user_count'], 1)
        self.assertEqual([u.assigned_to for u in data['users']], ['ann@acme.test'])
        self.assertEqual(data['needs_apps'], [top])

        self.login(self.tech)
        r = self.client.get(self.url('app_impact', None, core_app.pk))
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        for text in ('Practice Manager', 'through Practice Manager', 'Reception PC', 'Datacenter', 'ann@acme.test'):
            self.assertIn(text, body)
        self.assertNotIn('ole@globex.test', body)
        self.assertNotIn('Old reports', body)
        self.assertEqual(check_html(body), [])

    def test_nothing_recorded_says_so(self):
        app = self.make_app('Standalone')
        data = cloud.impact(app)
        self.assertEqual((data['dependent_apps'], data['dependent_assets'], data['users'], data['user_count']),
                         ([], [], [], 0))
        self.assertFalse(data['has_license_link'])
        self.login(self.tech)
        self.assertContains(self.client.get(self.url('app_impact', None, app.pk)),
                            'No license subscription linked')


class VerificationTests(CloudTestBase):

    def test_both_models_verifiable_with_audit(self):
        svc = self.make_cloud()
        app = self.make_app('ERP')
        self.login(self.tech)
        for obj in (svc, app):
            self.assertIsNotNone(V.registration_for(obj))
            r = self.client.post(reverse('customer360:verify', args=[V.model_key(obj), obj.pk]),
                                 {'action': 'verify', 'source': 'manual'})
            self.assertEqual(r.status_code, 302)
            self.assertEqual(V.verification_for(obj).status, 'verified')
        self.assertEqual(AuditLog.objects.filter(object_type='verification', organization=self.org).count(), 2)
        self.assertContains(self.client.get(self.url('app_detail', None, app.pk)), 'data-verification=')


class SectionTests(CloudTestBase):

    def request(self, user):
        req = RequestFactory().get('/')
        req.user = user
        req.is_staff_user = True
        req.current_organization = self.org
        return req

    def test_visibility_is_cheap(self):
        from accounts import authz_cache
        reader = _scoped_tech('c360c-sec-reader', self.org, role=Role.READONLY)
        req = self.request(reader)
        token = authz_cache.bind_request(req)
        try:
            self.assertFalse(cloud.section_visible(req, self.org))  # nothing recorded, may not add
            self.make_cloud()
            with CaptureQueriesContext(connection) as ctx:
                self.assertTrue(cloud.section_visible(req, self.org))
            self.assertLessEqual(len(ctx.captured_queries), 1, [q['sql'] for q in ctx.captured_queries])
        finally:
            authz_cache.unbind(token)
        self.assertTrue(cloud.section_visible(self.request(self.tech), self.org))

    def test_hidden_from_customer_users_and_outsiders(self):
        self.make_cloud()
        outsider = _scoped_tech('c360c-outsider', self.other)
        self.assertFalse(cloud.section_visible(self.request(outsider), self.org))
        self.assertEqual(cloud.section_context(self.request(outsider), self.org), {})
        customer = User.objects.create_user('c360c-sec-customer', password='pw')
        Membership.objects.create(user=customer, organization=self.org, role=Role.OWNER)
        req = self.request(customer)
        req.is_staff_user = False
        self.assertFalse(cloud.section_visible(req, self.org))

    def test_section_on_the_customer_page(self):
        self.make_cloud(name='Acme tenant', renewal_date=timezone.localdate() + timedelta(days=3))
        self.make_app('Practice Manager')
        self.make_cloud(org=self.other, name='HIDDEN tenant')
        self.login(self.tech, self.org)
        r = self.client.get(reverse('accounts:organization_detail', args=[self.org.pk]) + '?tab=cloud')
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('data-key="cloud"', html)
        pane = html[html.index('id="cw-pane-'):]
        self.assertIn('Acme tenant', pane)
        self.assertIn('Practice Manager', pane)
        self.assertIn('Renewals due', pane)
        self.assertNotIn('HIDDEN', pane)
        self.assertEqual(check_html(pane), [])


class A11yTests(CloudTestBase):

    def test_pages_have_labelled_controls(self):
        svc = self.make_cloud(credential=self.secret, renewal_date=timezone.localdate())
        svc.license_subscriptions.add(self.sub)
        app = self.make_app('ERP', license_subscription=self.sub, cloud_service=svc)
        self.login(self.tech)
        for url in (self.url('cloud_list'), self.url('cloud_create'), self.url('cloud_detail', None, svc.pk),
                    self.url('cloud_edit', None, svc.pk), self.url('app_list'), self.url('app_create'),
                    self.url('app_detail', None, app.pk), self.url('app_edit', None, app.pk),
                    self.url('app_impact', None, app.pk)):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertEqual(check_html(r.content.decode()), [], url)
