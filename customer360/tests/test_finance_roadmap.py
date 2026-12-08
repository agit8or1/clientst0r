"""116.19 contracts, licensing and financial section; 116.20 lifecycle and roadmap."""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import connection
from django.test import RequestFactory, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role, RoleTemplate
from assets.models import Asset, Vendor
from audit.models import AuditLog
from core.a11y_lint import check_html
from core.models import Organization, SystemSetting
from customer360 import finance, lifecycle, roadmap_section
from customer360.models import CustomerVendorAccount, TechnologyBudgetLine, TechnologyRoadmapItem
from licensing.models import LicenseSubscription, SoftwareProduct
from psa.models import Contract, Quote
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech


def _scoped_tech(username, org, role=Role.OWNER):
    user = _make_msp_tech(User.objects.create_user(username, f'{username}@x.test', 'pw'))
    profile = user.profile
    profile.client_scope = 'selected'
    profile.save()
    profile.scope_organizations.add(org)
    Membership.objects.create(user=user, organization=org, role=role)
    return user


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class FinanceTestBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.psa_default_currency = 'EUR'
        s.save()
        cls.org = Organization.objects.create(name='Acme', slug='acme-c360f')
        cls.other = Organization.objects.create(name='Globex', slug='globex-c360f')
        # Owner: assets_edit + reports_view_financial + crm_manage_pipeline.
        cls.owner = _scoped_tech('c360f-owner', cls.org)
        # Editor: assets_edit + crm_manage_pipeline, no financial permission.
        cls.editor = _scoped_tech('c360f-editor', cls.org, role=Role.EDITOR)
        cls.reader = _scoped_tech('c360f-reader', cls.org, role=Role.READONLY)
        today = timezone.localdate()
        cls.today = today
        cls.vendor = Vendor.objects.create(name='Dell', slug='dell-c360f', category='hardware')
        cls.vacct = CustomerVendorAccount.objects.create(
            organization=cls.org, vendor=cls.vendor, account_number='DELL-7', contract_start=today - timedelta(days=300),
            contract_end=today + timedelta(days=20))
        CustomerVendorAccount.objects.create(organization=cls.other, vendor=cls.vendor, account_number='GLX-HIDDEN',
                                             contract_end=today + timedelta(days=5))
        cls.product = SoftwareProduct.objects.create(vendor='Microsoft', name='M365 Business Premium')
        cls.sub = LicenseSubscription.objects.create(organization=cls.org, product=cls.product, quantity_purchased=25,
                                                     renewal_date=today + timedelta(days=40))
        cls.contract = Contract.objects.create(organization=cls.org, client_org=cls.org, name='Managed services 2026',
                                               contract_type='managed_services', status='active',
                                               start_date=today - timedelta(days=100),
                                               end_date=today + timedelta(days=60))
        Contract.objects.create(organization=cls.other, client_org=cls.other, name='GLOBEX-HIDDEN contract',
                                status='active', start_date=today)
        cls.server = Asset.objects.create(organization=cls.org, name='SRV-OLD', asset_type='server',
                                          warranty_expiry=today - timedelta(days=10),
                                          vendor_end_of_support=today - timedelta(days=5),
                                          os_name='Windows Server 2012 R2')
        cls.laptop = Asset.objects.create(organization=cls.org, name='LT-SOON', asset_type='laptop',
                                          warranty_expiry=today + timedelta(days=30), os_name='Windows 11 Pro')
        cls.other_asset = Asset.objects.create(organization=cls.other, name='GLX-SRV', asset_type='server',
                                               warranty_expiry=today - timedelta(days=3))

    def login(self, user, org=None):
        self.client.force_login(user)
        s = self.client.session
        s['2fa_prompted'] = True
        if org is not None:
            s['current_organization_id'] = org.pk
        s.save()

    def url(self, name, org=None, *args):
        return reverse(f'customer360:{name}', args=[(org or self.org).pk, *args])

    def page(self, tab):
        return reverse('accounts:organization_detail', args=[self.org.pk]) + f'?tab={tab}'

    def pane(self, response):
        html = response.content.decode()
        return html[html.index('id="cw-pane-'):]

    def make_item(self, org=None, **kw):
        kw.setdefault('title', 'Replace server')
        return TechnologyRoadmapItem.objects.create(organization=org or self.org, **kw)

    def make_line(self, org=None, **kw):
        kw.setdefault('title', 'Firewall refresh')
        kw.setdefault('amount', Decimal('1200.00'))
        kw.setdefault('fiscal_year', self.today.year)
        return TechnologyBudgetLine.objects.create(organization=org or self.org, **kw)


class FinanceSectionTests(FinanceTestBase):

    def test_section_reads_existing_records(self):
        self.make_line(title='Switch stack', amount=Decimal('4999.50'), status='approved', currency='EUR')
        self.login(self.owner, self.org)
        r = self.client.get(self.page('finance'))
        self.assertEqual(r.status_code, 200)
        self.assertIn('data-key="finance"', r.content.decode())
        pane = self.pane(r)
        for text in ('Managed services 2026', 'M365 Business Premium', 'SRV-OLD', 'LT-SOON', 'Dell (DELL-7)',
                     'Switch stack', '€4,999.50'):
            self.assertIn(text, pane)
        self.assertIn('Ending or renewing within 90 days', pane)
        self.assertIn(reverse('psa:contract_detail', args=[self.contract.pk]), pane)
        self.assertIn(reverse('customer360:vendor_account_detail', args=[self.org.pk, self.vacct.pk]), pane)
        for hidden in ('GLOBEX-HIDDEN', 'GLX-HIDDEN', 'GLX-SRV'):
            self.assertNotIn(hidden, pane)
        self.assertEqual(check_html(pane), [])

    def test_contract_documents_listed_with_their_own_rule(self):
        from contracts.models import ContractDocument
        ContractDocument.objects.create(organization=self.org, reference='CT-C360F-1', title='Master services agreement',
                                        status='signed', expiration_date=self.today + timedelta(days=10))
        ContractDocument.objects.create(organization=self.other, reference='CT-C360F-2', title='Globex MSA HIDDEN')
        req = RequestFactory().get('/')
        req.user = self.owner
        data = finance.section_context(req, self.org)
        self.assertEqual([d.title for d in data['contract_documents']['rows']], ['Master services agreement'])
        self.assertTrue(any('Master services agreement' in r['what'] for r in data['renewals']))

    def test_without_financial_permission_no_budget_anywhere(self):
        line = self.make_line(title='SECRET budget line', amount=Decimal('777.00'))
        item = self.make_item(estimated_cost=Decimal('10'))
        self.login(self.editor, self.org)
        r = self.client.get(self.page('finance'))
        self.assertEqual(r.status_code, 200)
        pane = self.pane(r)
        self.assertIn('Managed services 2026', pane)
        self.assertNotIn('SECRET', pane)
        self.assertNotIn('777', pane)
        self.assertNotIn('data-c360-budget', pane)
        for url in (self.url('budget_list'), self.url('budget_create'), self.url('budget_edit', None, line.pk)):
            self.assertEqual(self.client.get(url).status_code, 404, url)
        for url in (self.url('budget_archive', None, line.pk), self.url('roadmap_to_budget', None, item.pk)):
            self.assertEqual(self.client.post(url).status_code, 404, url)
        r = self.client.get(self.url('roadmap_detail', None, item.pk))
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('Add to budget', r.content.decode())
        self.assertNotIn('SECRET', r.content.decode())
        self.assertFalse(TechnologyBudgetLine.objects.filter(roadmap_item=item).exists())
        line.refresh_from_db()
        self.assertFalse(line.archived)

    def test_visibility_is_cheap(self):
        from accounts import authz_cache
        req = RequestFactory().get('/')
        req.user = self.reader
        req.is_staff_user = True
        token = authz_cache.bind_request(req)
        try:
            finance.section_visible(req, self.org)  # warm the permission memo
            with CaptureQueriesContext(connection) as ctx:
                self.assertTrue(finance.section_visible(req, self.org))
                self.assertTrue(roadmap_section.section_visible(req, self.org))
            self.assertLessEqual(len(ctx.captured_queries), 2, [q['sql'] for q in ctx.captured_queries])
            self.assertFalse(finance.section_visible(req, Organization.objects.create(name='Empty', slug='e-c360f')))
        finally:
            authz_cache.unbind(token)

    def test_hidden_from_customer_users_and_outsiders(self):
        customer = User.objects.create_user('c360f-customer', password='pw')
        Membership.objects.create(user=customer, organization=self.org, role=Role.OWNER)
        outsider = _scoped_tech('c360f-outsider', self.other)
        for user in (customer, outsider):
            req = RequestFactory().get('/')
            req.user = user
            self.assertFalse(finance.section_visible(req, self.org))
            self.assertFalse(roadmap_section.section_visible(req, self.org))
            self.assertEqual(finance.section_context(req, self.org), {})
            self.assertEqual(roadmap_section.section_context(req, self.org), {})


class BudgetCrudTests(FinanceTestBase):

    def payload(self, **kw):
        data = {'title': 'Laptop refresh', 'kind': 'capital_item', 'category': 'hardware', 'amount': '15000.00',
                'fiscal_year': str(self.today.year + 1), 'fiscal_quarter': '2', 'status': 'planned'}
        data.update(kw)
        return data

    def test_create_edit_archive_with_audit(self):
        item = self.make_item()
        self.login(self.owner)
        r = self.client.post(self.url('budget_create'), self.payload(roadmap_item=item.pk))
        self.assertEqual(r.status_code, 302, getattr(r, 'context', None) and r.context['form'].errors)
        line = TechnologyBudgetLine.objects.get(title='Laptop refresh')
        self.assertEqual(line.organization, self.org)
        self.assertEqual(line.amount, Decimal('15000.00'))
        self.assertEqual(line.currency, 'EUR')
        self.assertEqual(line.roadmap_item, item)
        self.assertTrue(AuditLog.objects.filter(action='create', object_type='budget_line', object_id=line.pk,
                                                organization=self.org).exists())
        r = self.client.post(self.url('budget_edit', None, line.pk), self.payload(status='approved', amount='14000'))
        self.assertEqual(r.status_code, 302)
        line.refresh_from_db()
        self.assertEqual(line.status, 'approved')
        log = AuditLog.objects.get(action='update', object_type='budget_line', object_id=line.pk)
        self.assertIn('amount', log.extra_data['changed'])
        self.assertIn('status', log.extra_data['changed'])
        r = self.client.get(self.url('budget_list'))
        self.assertContains(r, '€14,000.00')
        self.client.post(self.url('budget_archive', None, line.pk))
        line.refresh_from_db()
        self.assertTrue(line.archived)
        self.assertTrue(AuditLog.objects.filter(action='delete', object_type='budget_line', object_id=line.pk).exists())

    def test_negative_amount_refused(self):
        self.login(self.owner)
        r = self.client.post(self.url('budget_create'), self.payload(amount='-5'))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(TechnologyBudgetLine.objects.exists())

    def test_links_limited_to_this_customer(self):
        other_quote = Quote.objects.create(organization=self.other, client_org=self.other, title='Globex quote')
        other_item = self.make_item(org=self.other, title='Globex item')
        self.login(self.owner)
        for field, value in (('quote', other_quote.pk), ('roadmap_item', other_item.pk)):
            r = self.client.post(self.url('budget_create'), self.payload(**{field: value}))
            self.assertEqual(r.status_code, 200, field)
            self.assertIn(field, r.context['form'].errors)
        self.assertFalse(TechnologyBudgetLine.objects.exists())

    def test_totals_are_decimal_by_year_and_status(self):
        lines = [self.make_line(amount=Decimal('0.10'), status='planned'),
                 self.make_line(amount=Decimal('0.20'), status='approved'),
                 self.make_line(amount=Decimal('5.00'), status='cancelled')]
        lines[0].currency = lines[1].currency = lines[2].currency = 'EUR'
        totals = finance.budget_totals(lines)
        self.assertEqual(len(totals), 1)
        self.assertEqual(totals[0]['total'], Decimal('0.30'))

    def test_financial_permission_without_assets_edit_reads_only(self):
        line = self.make_line(title='Readable line')
        tpl = RoleTemplate.objects.create(name='Finance reader c360f', reports_view_financial=True,
                                          assets_view=True, assets_edit=False)
        user = _make_msp_tech(User.objects.create_user('c360f-fin', password='pw'))
        user.profile.client_scope = 'selected'
        user.profile.save()
        user.profile.scope_organizations.add(self.org)
        Membership.objects.create(user=user, organization=self.org, role=Role.READONLY, role_template=tpl)
        self.login(user)
        r = self.client.get(self.url('budget_list'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Readable line')
        self.assertNotContains(r, 'Add budget line')
        self.assertEqual(self.client.get(self.url('budget_create')).status_code, 403)
        self.assertEqual(self.client.get(self.url('budget_edit', None, line.pk)).status_code, 403)
        self.assertEqual(self.client.post(self.url('budget_archive', None, line.pk)).status_code, 403)

    def test_read_only_role_has_no_budget(self):
        line = self.make_line()
        self.login(self.reader)
        self.assertEqual(self.client.get(self.url('budget_list')).status_code, 404)
        self.assertEqual(self.client.get(self.url('budget_edit', None, line.pk)).status_code, 404)


class LifecycleTests(FinanceTestBase):

    def kinds(self, asset):
        return {f.kind for f in lifecycle.asset_findings(asset, self.today)}

    def test_findings_from_asset_fields(self):
        self.assertEqual(self.kinds(self.server), {'warranty_expired', 'end_of_support', 'unsupported_os'})
        self.assertEqual(self.kinds(self.laptop), {'warranty_expiring'})
        eol = Asset.objects.create(organization=self.org, name='FW', vendor_end_of_life=self.today - timedelta(days=1))
        self.assertEqual(self.kinds(eol), {'end_of_life'})
        estimated = Asset.objects.create(organization=self.org, name='NAS', purchase_date=date(2022, 1, 1),
                                         lifespan_years=4)
        kinds = self.kinds(estimated)
        self.assertTrue(kinds & {'end_of_life', 'end_of_life_soon'}, kinds)
        replaced = Asset.objects.create(organization=self.org, name='Gone', warranty_expiry=self.today - timedelta(days=1),
                                        replaced_by=self.laptop)
        self.assertEqual(self.kinds(replaced), set())

    def test_age_only_when_age_warnings_are_on(self):
        old = Asset.objects.create(organization=self.org, name='Old PC', purchase_date=self.today - timedelta(days=2600))
        self.assertEqual(self.kinds(old), set())
        s = SystemSetting.get_settings()
        s.asset_age_warnings_enabled = True
        s.asset_age_critical_years = 5
        s.save()
        self.assertEqual(self.kinds(old), {'age'})

    def test_unsupported_os_matching(self):
        def os_of(name, version=''):
            return lifecycle.unsupported_os(Asset(os_name=name, os_version=version), self.today)
        self.assertEqual(os_of('Windows 7 Professional')[0], 'Windows 7')
        self.assertEqual(os_of('Ubuntu', '18.04.6 LTS')[0], 'Ubuntu 18.04')
        self.assertIsNone(os_of('Windows 11 Pro'))
        self.assertIsNone(os_of('Windows Server 2022', '10.0.20348'))
        self.assertIsNone(os_of('Ubuntu 22.04'))
        self.assertIsNone(os_of(''))
        # Only a release whose end of support has passed.
        self.assertIsNone(lifecycle.unsupported_os(Asset(os_name='Windows 10'), date(2025, 1, 1)))

    def test_current_releases_are_known_but_raise_no_finding_before_their_date(self):
        cases = (('Windows Server 2016 Standard', '', 'Windows Server 2016', date(2027, 1, 12)),
                 ('Windows Server 2019', '10.0.17763', 'Windows Server 2019', date(2029, 1, 9)),
                 ('Windows Server 2022', '10.0.20348', 'Windows Server 2022', date(2031, 10, 14)),
                 ('Ubuntu', '22.04.5 LTS', 'Ubuntu 22.04', date(2027, 4, 30)),
                 ('Ubuntu 24.04 LTS', '', 'Ubuntu 24.04', date(2029, 4, 30)),
                 ('Debian GNU/Linux', '11 (bullseye)', 'Debian 11', date(2026, 8, 31)),
                 ('Debian GNU/Linux', '12', 'Debian 12', date(2028, 6, 30)))
        for name, version, label, end in cases:
            asset = Asset(os_name=name, os_version=version)
            self.assertEqual(lifecycle.os_release(asset), (label, end), name)
            day_before = end - timedelta(days=1)
            self.assertIsNone(lifecycle.unsupported_os(asset, day_before), name)
            self.assertIsNone(lifecycle.unsupported_os(asset, end), name)          # the last day is still supported
            self.assertEqual(lifecycle.unsupported_os(asset, end + timedelta(days=1)), (label, end), name)
            # The lifecycle findings report it only once the date has passed.
            self.assertNotIn('unsupported_os', {f.kind for f in lifecycle.asset_findings(asset, day_before)})
            self.assertIn('unsupported_os',
                          {f.kind for f in lifecycle.asset_findings(asset, end + timedelta(days=1))})

    def test_releases_without_a_fixed_date_stay_unknown(self):
        for name, version in (('Windows 11', '23H2'), ('Windows 11 Pro', ''), ('macOS', '14.5'),
                              ('Windows', '10.0.26100')):
            self.assertIsNone(lifecycle.os_release(Asset(os_name=name, os_version=version)), name)
        # Specific patterns win: 2012 R2 is not 2012, 2016 is not 2012/2019.
        self.assertEqual(lifecycle.os_release(Asset(os_name='Windows Server 2012 R2'))[0], 'Windows Server 2012 R2')
        self.assertEqual(lifecycle.os_release(Asset(os_name='Windows Server', os_version='2016'))[0],
                         'Windows Server 2016')
        self.assertEqual(lifecycle.os_release(Asset(os_name='Debian', os_version='10.13'))[0], 'Debian 10')

    def test_scores_come_from_the_lifecycle_report_logic(self):
        f = lifecycle.asset_findings(self.server, self.today)[0]
        self.assertEqual(f.score, self.server.lifecycle_score())

    def test_findings_page_is_per_customer(self):
        self.login(self.editor)
        r = self.client.get(self.url('lifecycle_findings'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'SRV-OLD')
        self.assertContains(r, 'Windows Server 2012')
        self.assertNotContains(r, 'GLX-SRV')
        self.assertContains(r, f'?finding=unsupported_os&amp;asset={self.server.pk}')


class RoadmapCrudTests(FinanceTestBase):

    def payload(self, **kw):
        data = {'title': 'Move to Windows 11', 'description': 'Fleet upgrade', 'category': 'software',
                'priority': 'high', 'status': 'proposed', 'target_year': str(self.today.year + 1),
                'target_quarter': '1', 'estimated_cost': '2500.00'}
        data.update(kw)
        return data

    def test_create_from_finding_edit_archive_with_audit(self):
        self.login(self.editor)
        r = self.client.get(self.url('roadmap_create') + f'?finding=unsupported_os&asset={self.server.pk}')
        self.assertEqual(r.status_code, 200)
        form = r.context['form']
        self.assertEqual(form.initial['source_finding'], 'unsupported_os')
        self.assertEqual(form.initial['source_asset'], self.server.pk)
        r = self.client.post(self.url('roadmap_create'), self.payload(
            assets=[self.server.pk], source_finding='unsupported_os', source_asset=self.server.pk))
        self.assertEqual(r.status_code, 302, getattr(r, 'context', None) and r.context['form'].errors)
        item = TechnologyRoadmapItem.objects.get(title='Move to Windows 11')
        self.assertEqual(item.organization, self.org)
        self.assertEqual(list(item.assets.all()), [self.server])
        self.assertEqual(item.currency, 'EUR')
        self.assertEqual(item.target_label, f'Q1 {self.today.year + 1}')
        self.assertTrue(AuditLog.objects.filter(action='create', object_type='roadmap_item', object_id=item.pk).exists())
        r = self.client.get(self.url('roadmap_detail', None, item.pk))
        self.assertContains(r, 'Unsupported operating system')
        r = self.client.get(self.url('lifecycle_findings'))
        self.assertContains(r, reverse('customer360:roadmap_detail', args=[self.org.pk, item.pk]))
        r = self.client.post(self.url('roadmap_edit', None, item.pk), self.payload(
            status='approved', assets=[self.server.pk], source_finding='unsupported_os', source_asset=self.server.pk))
        self.assertEqual(r.status_code, 302)
        log = AuditLog.objects.get(action='update', object_type='roadmap_item', object_id=item.pk)
        self.assertEqual(log.extra_data['changed'], ['status'])
        self.client.post(self.url('roadmap_archive', None, item.pk))
        item.refresh_from_db()
        self.assertTrue(item.archived)

    def test_choices_limited_to_this_customer(self):
        self.login(self.editor)
        r = self.client.post(self.url('roadmap_create'), self.payload(assets=[self.other_asset.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertIn('assets', r.context['form'].errors)
        r = self.client.post(self.url('roadmap_create'), self.payload(source_finding='age',
                                                                      source_asset=self.other_asset.pk))
        self.assertIn('source_asset', r.context['form'].errors)
        # A finding on another customer's asset is not pre-filled.
        r = self.client.get(self.url('roadmap_create') + f'?finding=warranty_expired&asset={self.other_asset.pk}')
        self.assertNotIn('source_asset', r.context['form'].initial)
        self.assertFalse(TechnologyRoadmapItem.objects.exists())

    def test_read_only_role_cannot_edit(self):
        item = self.make_item()
        self.login(self.reader)
        self.assertEqual(self.client.get(self.url('roadmap_detail', None, item.pk)).status_code, 200)
        for url in (self.url('roadmap_create'), self.url('roadmap_edit', None, item.pk)):
            self.assertEqual(self.client.get(url).status_code, 403, url)
        for url in (self.url('roadmap_archive', None, item.pk), self.url('roadmap_to_quote', None, item.pk)):
            self.assertEqual(self.client.post(url).status_code, 403, url)
        self.assertFalse(Quote.objects.exists())


class ConversionTests(FinanceTestBase):

    def test_to_quote_links_both_ways_and_audits(self):
        item = self.make_item(title='Replace SRV-OLD', estimated_cost=Decimal('8400.00'), currency='EUR')
        self.login(self.editor)
        self.assertEqual(self.client.get(self.url('roadmap_to_quote', None, item.pk)).status_code, 405)
        self.assertFalse(Quote.objects.exists())  # never converted without a POST
        r = self.client.post(self.url('roadmap_to_quote', None, item.pk))
        self.assertEqual(r.status_code, 302)
        item.refresh_from_db()
        quote = item.quote
        self.assertIsNotNone(quote)
        self.assertEqual((quote.organization, quote.client_org, quote.status), (self.org, self.org, 'draft'))
        self.assertEqual(quote.subtotal, Decimal('8400.00'))
        self.assertIn(f'roadmap item #{item.pk}', quote.description)
        self.assertEqual(list(quote.c360_roadmap_items.all()), [item])
        self.assertTrue(AuditLog.objects.filter(object_type='roadmap_item', object_id=item.pk,
                                                extra_data__conversion='quote').exists())
        self.assertTrue(AuditLog.objects.filter(object_type='quote', object_id=quote.pk, action='create').exists())
        # A second POST does not make another quote.
        self.client.post(self.url('roadmap_to_quote', None, item.pk))
        self.assertEqual(Quote.objects.count(), 1)
        r = self.client.get(self.url('roadmap_detail', None, item.pk))
        self.assertContains(r, quote.quote_number)
        self.assertNotContains(r, 'Create draft quote')

    def test_to_budget_links_both_ways_and_audits(self):
        item = self.make_item(title='Firewall', estimated_cost=Decimal('3200.00'), category='network',
                              target_year=self.today.year + 1, target_quarter=3, currency='EUR')
        self.login(self.owner)
        r = self.client.post(self.url('roadmap_to_budget', None, item.pk))
        self.assertEqual(r.status_code, 302)
        line = TechnologyBudgetLine.objects.get()
        self.assertEqual((line.roadmap_item, line.organization, line.amount, line.category, line.fiscal_year,
                          line.fiscal_quarter, line.status),
                         (item, self.org, Decimal('3200.00'), 'network', self.today.year + 1, 3, 'planned'))
        self.assertEqual(list(item.budget_lines.all()), [line])
        self.assertTrue(AuditLog.objects.filter(object_type='roadmap_item', object_id=item.pk,
                                                extra_data__conversion='budget_line').exists())
        self.assertTrue(AuditLog.objects.filter(object_type='budget_line', object_id=line.pk, action='create').exists())
        self.client.post(self.url('roadmap_to_budget', None, item.pk))
        self.assertEqual(TechnologyBudgetLine.objects.count(), 1)
        r = self.client.get(self.url('roadmap_detail', None, item.pk))
        self.assertContains(r, '€3,200.00')

    def test_quote_needs_psa(self):
        item = self.make_item()
        s = SystemSetting.get_settings()
        s.psa_enabled = False
        s.save()
        self.login(self.editor)
        self.assertEqual(self.client.post(self.url('roadmap_to_quote', None, item.pk)).status_code, 403)
        self.assertFalse(Quote.objects.exists())


class IsolationTests(FinanceTestBase):

    def test_other_customer_is_404(self):
        item = self.make_item(org=self.other)
        line = self.make_line(org=self.other)
        self.login(self.owner)
        gets = [self.url('budget_list', self.other), self.url('budget_create', self.other),
                self.url('lifecycle_findings', self.other), self.url('roadmap_list', self.other),
                self.url('roadmap_create', self.other), self.url('roadmap_detail', self.other, item.pk),
                # another customer's record through this customer's URL
                self.url('roadmap_detail', None, item.pk), self.url('roadmap_edit', None, item.pk),
                self.url('budget_edit', None, line.pk)]
        for url in gets:
            self.assertEqual(self.client.get(url).status_code, 404, url)
        for url in (self.url('roadmap_to_quote', None, item.pk), self.url('roadmap_to_budget', None, item.pk),
                    self.url('roadmap_archive', None, item.pk), self.url('budget_archive', None, line.pk)):
            self.assertEqual(self.client.post(url).status_code, 404, url)
        self.assertFalse(Quote.objects.exists())
        self.assertEqual(TechnologyBudgetLine.objects.count(), 1)

    def test_customer_user_gets_404(self):
        item = self.make_item()
        customer = User.objects.create_user('c360f-cust', password='pw')
        Membership.objects.create(user=customer, organization=self.org, role=Role.OWNER)
        self.login(customer)
        for url in (self.url('budget_list'), self.url('lifecycle_findings'), self.url('roadmap_list'),
                    self.url('roadmap_create'), self.url('roadmap_detail', None, item.pk)):
            self.assertEqual(self.client.get(url).status_code, 404, url)
        self.assertEqual(self.client.post(self.url('roadmap_to_quote', None, item.pk)).status_code, 404)


class RoadmapSectionTests(FinanceTestBase):

    def test_section_on_the_customer_page(self):
        self.make_item(title='Replace firewall', target_year=self.today.year + 1, target_quarter=2,
                       estimated_cost=Decimal('900'), currency='EUR')
        self.make_item(org=self.other, title='HIDDEN item')
        self.login(self.editor, self.org)
        r = self.client.get(self.page('lifecycle'))
        self.assertEqual(r.status_code, 200)
        self.assertIn('data-key="lifecycle"', r.content.decode())
        pane = self.pane(r)
        self.assertIn('Replace firewall', pane)
        self.assertIn('SRV-OLD', pane)
        self.assertIn('Add to roadmap', pane)
        self.assertNotIn('HIDDEN', pane)
        self.assertNotIn('GLX-SRV', pane)
        self.assertEqual(check_html(pane), [])


class A11yTests(FinanceTestBase):

    def test_pages_have_labelled_controls(self):
        item = self.make_item(source_finding='warranty_expired', source_asset=self.server)
        item.assets.add(self.server)
        line = self.make_line(roadmap_item=item)
        self.login(self.owner)
        for url in (self.url('budget_list'), self.url('budget_create'), self.url('budget_edit', None, line.pk),
                    self.url('lifecycle_findings'), self.url('roadmap_list'), self.url('roadmap_create'),
                    self.url('roadmap_detail', None, item.pk), self.url('roadmap_edit', None, item.pk)):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertEqual(check_html(r.content.decode()), [], url)


class PageBudgetTests(FinanceTestBase):
    """Query counts stay flat as the customer's rows grow."""

    def count(self, url):
        """Lower of two warm counts: a fixed-lifetime cache can expire
        between visits under a loaded run (see core.tests.test_page_budgets
        warm_count); a per-row query is paid on every visit."""
        self.client.get(url)  # warm caches
        counts = []
        for _ in range(2):
            with CaptureQueriesContext(connection) as ctx:
                r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
            counts.append(len(ctx.captured_queries))
        return min(counts)

    def test_pages_are_independent_of_row_count(self):
        self.login(self.owner, self.org)
        urls = [self.page('finance'), self.page('lifecycle'), self.url('budget_list'), self.url('roadmap_list'),
                self.url('lifecycle_findings')]
        self.make_item()
        self.make_line()
        before = {u: self.count(u) for u in urls}
        for n in range(6):
            self.make_item(title=f'Item {n}', quote=Quote.objects.create(organization=self.org, client_org=self.org,
                                                                         title=f'Q{n}'))
            self.make_line(title=f'Line {n}', roadmap_item=TechnologyRoadmapItem.objects.first())
            Asset.objects.create(organization=self.org, name=f'PC-{n}', warranty_expiry=self.today - timedelta(days=n + 1),
                                 os_name='Windows 7')
            LicenseSubscription.objects.create(organization=self.org, product=self.product, quantity_purchased=n + 1)
        for u in urls:
            self.assertEqual(self.count(u), before[u], u)
            self.assertLessEqual(before[u], 90, u)
