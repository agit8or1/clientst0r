"""116.43 Customer IT roadmap and budget (customer360.it_budget,
customer360.views_it_budget, reports.it_roadmap_section, portal switch)."""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role
from assets.models import Asset
from audit.models import AuditLog
from core.models import Organization, SystemSetting
from customer360 import it_budget
from customer360.it_budget import Line, build_plan
from customer360.models import (PortalExposure, StandardEntry, TechnologyCategory, TechnologyRoadmapItem,
                                TechnologyStandard)
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech


def _scoped_tech(username, org, role=Role.OWNER):
    user = _make_msp_tech(User.objects.create_user(username, f'{username}@x.test', 'pw'))
    profile = user.profile
    profile.client_scope = 'selected'
    profile.save()
    profile.scope_organizations.add(org)
    Membership.objects.create(user=user, organization=org, role=role)
    return user


class BuildPlanTests(TestCase):
    """The budget arithmetic: Decimal only, unknown costs stay unknown."""

    def test_totals_by_category_year_and_quarter(self):
        years = [2027, 2028, 2029]
        lines = [
            Line('Server', 'hardware', 2027, 2, Decimal('5000.00'), None, 'USD'),
            Line('Backup SaaS', 'cloud', 2027, 3, Decimal('200.00'), Decimal('1200.00'), 'USD'),
            Line('Unknown', 'security', 2028, None, None, None, 'USD'),
            Line('Someday', 'hardware', None, None, Decimal('99.00'), None, 'USD'),
            Line('Far away', 'hardware', 2035, 1, Decimal('1.00'), None, 'USD'),
        ]
        [plan] = build_plan(lines, years)
        self.assertEqual(plan['currency'], 'USD')
        by_year = {t['year']: t for t in plan['totals']}
        self.assertEqual(by_year[2027]['one_time'], Decimal('5200.00'))
        # Recurring from Q3 2027: half of the year, then full years.
        self.assertEqual(by_year[2027]['recurring'], Decimal('600.00'))
        self.assertEqual(by_year[2028]['recurring'], Decimal('1200.00'))
        self.assertEqual(by_year[2029]['recurring'], Decimal('1200.00'))
        self.assertEqual(by_year[2028]['missing'], 1)
        self.assertEqual(plan['unscheduled'], 1)
        self.assertEqual(plan['later'], 1)
        self.assertEqual(plan['missing'], 1)
        self.assertIsInstance(plan['grand_total'], Decimal)
        self.assertEqual(plan['grand_total'], Decimal('5200.00') + Decimal('3000.00'))
        q2027 = plan['quarters'][0]
        self.assertEqual(q2027['year'], 2027)
        self.assertIn('5,000', q2027['cells'][1])
        cats = [r['category'] for r in plan['rows']]
        self.assertEqual(cats, ['hardware', 'cloud'])

    def test_currencies_are_never_added_together(self):
        plans = build_plan([Line('A', 'hardware', 2027, 1, Decimal('10'), None, 'USD'),
                            Line('B', 'hardware', 2027, 1, Decimal('20'), None, 'EUR')], [2027])
        self.assertEqual(sorted(p['currency'] for p in plans), ['EUR', 'USD'])
        for p in plans:
            self.assertIn(p['grand_total'], (Decimal('10'), Decimal('20')))

    def test_item_recurring_annual(self):
        item = TechnologyRoadmapItem(recurring_cost=Decimal('10.50'), recurring_period='monthly')
        self.assertEqual(item.recurring_annual, Decimal('126.00'))
        item.recurring_period = 'annual'
        self.assertEqual(item.recurring_annual, Decimal('10.50'))
        self.assertFalse(TechnologyRoadmapItem().has_estimate)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ITBudgetBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.psa_default_currency = 'USD'
        s.save()
        cls.today = timezone.localdate()
        cls.org = Organization.objects.create(name='Acme', slug='acme-itb')
        cls.other = Organization.objects.create(name='Globex', slug='globex-itb')
        cls.owner = _scoped_tech('itb-owner', cls.org)
        cls.reader = _scoped_tech('itb-reader', cls.org, role=Role.READONLY)
        cls.outsider = _scoped_tech('itb-outsider', cls.other)
        cls.customer = User.objects.create_user('itb-customer', 'c@x.test', 'pw')
        Membership.objects.create(user=cls.customer, organization=cls.org, role=Role.OWNER)
        # End of life next year with a recorded purchase cost.
        cls.server = Asset.objects.create(organization=cls.org, name='SRV-EOL', asset_type='server',
                                          vendor_end_of_life=date(cls.today.year + 1, 5, 10),
                                          purchase_cost=Decimal('4200.00'))
        # Warranty already ended, no cost on record.
        cls.switch = Asset.objects.create(organization=cls.org, name='SW-NOCOST', asset_type='switch',
                                          warranty_expiry=cls.today - timedelta(days=30))
        # Outside the horizon: no suggestion.
        Asset.objects.create(organization=cls.org, name='FAR-FUTURE', asset_type='server',
                             vendor_end_of_life=date(cls.today.year + 9, 1, 1))
        cls.foreign = Asset.objects.create(organization=cls.other, name='GLOBEX-SECRET', asset_type='server',
                                           vendor_end_of_life=cls.today - timedelta(days=1),
                                           purchase_cost=Decimal('999.00'))

    def login(self, user, org=None):
        self.client.force_login(user)
        s = self.client.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = (org or self.org).pk
        s.save()

    def url(self, name, org=None):
        return reverse(f'customer360:{name}', args=[(org or self.org).pk])

    def request(self, user):
        req = RequestFactory().get('/')
        req.user = user
        return req


class SuggestionTests(ITBudgetBase):

    def test_lifecycle_suggestions_with_and_without_estimate(self):
        suggestions, _notes = it_budget.suggestions_for(self.request(self.owner), self.org, it_budget.horizon())
        by_key = {s.key: s for s in suggestions}
        eol = by_key[f'lifecycle:{self.server.pk}']
        self.assertEqual(eol.one_time, Decimal('4200.00'))
        self.assertEqual(eol.basis, 'original purchase cost of the asset')
        self.assertEqual((eol.year, eol.quarter), (self.today.year + 1, 2))
        self.assertFalse(eol.overdue)
        sw = by_key[f'lifecycle:{self.switch.pk}']
        self.assertIsNone(sw.one_time)
        self.assertFalse(sw.has_estimate)
        self.assertTrue(sw.overdue)
        self.assertEqual(sw.year, self.today.year)
        names = {s.title for s in suggestions}
        self.assertFalse(any('FAR-FUTURE' in n or 'GLOBEX' in n for n in names))

    def test_standard_budget_is_preferred_and_gap_suggested(self):
        laptops = TechnologyCategory.objects.get(slug='desktops-laptops')
        std = TechnologyStandard.objects.create(category=laptops, budget_amount=Decimal('1500.00'),
                                                budget_unit='per device')
        StandardEntry.objects.create(standard=std, kind='preferred', manufacturer_name='Dell')
        StandardEntry.objects.create(standard=std, kind='prohibited', manufacturer_name='Acer')
        acer = Asset.objects.create(organization=self.org, name='LT-ACER', asset_type='laptop', manufacturer='Acer')
        dell = Asset.objects.create(organization=self.org, name='LT-DELL', asset_type='laptop', manufacturer='Dell',
                                    warranty_expiry=self.today + timedelta(days=200),
                                    purchase_cost=Decimal('900.00'))
        suggestions, _ = it_budget.suggestions_for(self.request(self.owner), self.org, it_budget.horizon())
        by_key = {s.key: s for s in suggestions}
        gap = by_key[f'standard:{acer.pk}']
        self.assertEqual(gap.kind, 'standard_gap')
        self.assertEqual(gap.one_time, Decimal('1500.00'))
        self.assertEqual(gap.priority, 'high')
        self.assertEqual(gap.source_model, 'customer360.technologystandard')
        replace = by_key[f'lifecycle:{dell.pk}']
        self.assertEqual(replace.one_time, Decimal('1500.00'))
        self.assertIn('standard budget', replace.basis)

    def test_risk_findings_need_the_module_and_permission(self):
        from threat_exposure.models import Finding
        f = Finding.objects.create(organization=self.org, dedup_key='itb1', title='Admin accounts without MFA',
                                   category='identity', severity='high', status='confirmed',
                                   estimated_one_time_cost=Decimal('500.00'),
                                   estimated_monthly_cost=Decimal('40.00'))
        Finding.objects.create(organization=self.org, dedup_key='itb2', title='Accepted one', category='identity',
                               severity='high', status='accepted_risk')
        admin = User.objects.create_superuser('itb-admin', 'a@x.test', 'pw')
        keys = {s.key for s in it_budget.suggestions_for(self.request(admin), self.org, it_budget.horizon())[0]}
        self.assertNotIn(f'risk:{f.pk}', keys)  # module off
        s = SystemSetting.get_settings()
        s.threat_exposure_enabled = True
        s.save()
        suggestions = it_budget.suggestions_for(self.request(admin), self.org, it_budget.horizon())[0]
        risk = [x for x in suggestions if x.kind == 'risk_finding']
        self.assertEqual([x.key for x in risk], [f'risk:{f.pk}'])
        self.assertEqual(risk[0].recurring_annual, Decimal('480.00'))
        self.assertEqual(risk[0].category, 'security')
        # A technician without threat_view_details sees no risk suggestions.
        from accounts.models import RoleTemplate
        rt = RoleTemplate.objects.create(name='ITB assets only', assets_view=True, threat_view_details=False)
        tech = _scoped_tech('itb-norisk', self.org)
        Membership.objects.filter(user=tech, organization=self.org).update(role_template=rt)
        self.assertFalse(it_budget.can_see_risks(self.request(tech), self.org))
        keys = {x.key for x in it_budget.suggestions_for(self.request(tech), self.org, it_budget.horizon())[0]}
        self.assertNotIn(f'risk:{f.pk}', keys)
        self.assertIn(f'lifecycle:{self.server.pk}', keys)

    def test_accepted_or_linked_asset_is_not_suggested_again(self):
        TechnologyRoadmapItem.objects.create(organization=self.org, title='Already planned',
                                             source_asset=self.server, source_finding='end_of_life')
        keys = {s.key for s in it_budget.suggestions_for(self.request(self.owner), self.org,
                                                         it_budget.horizon())[0]}
        self.assertNotIn(f'lifecycle:{self.server.pk}', keys)
        self.assertIn(f'lifecycle:{self.switch.pk}', keys)


class PageTests(ITBudgetBase):

    def test_page_shows_plan_suggestions_and_missing_counts(self):
        TechnologyRoadmapItem.objects.create(organization=self.org, title='Firewall', category='security',
                                             status='approved', target_year=self.today.year, target_quarter=4,
                                             estimated_cost=Decimal('3000.00'), recurring_cost=Decimal('50.00'),
                                             currency='USD')
        TechnologyRoadmapItem.objects.create(organization=self.org, title='Mystery project', status='planned',
                                             target_year=self.today.year, currency='USD')
        TechnologyRoadmapItem.objects.create(organization=self.org, title='Parked idea', status='deferred',
                                             target_year=self.today.year, estimated_cost=Decimal('77777.00'),
                                             currency='USD')
        self.login(self.owner)
        r = self.client.get(self.url('it_budget'))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('Firewall', html)
        self.assertIn('3,000', html)
        self.assertIn(f'data-missing="{self.today.year}">1<', html)
        self.assertIn('Parked idea', html)
        self.assertIn('(not counted)', html)
        self.assertNotIn('77,777', html.split('itb-items-heading')[0])
        self.assertIn('SRV-EOL', html)
        self.assertIn('No estimate', html)
        self.assertIn(reverse('customer360:it_budget_accept', args=[self.org.pk]), html)
        self.assertNotIn('GLOBEX-SECRET', html)

    def test_read_only_sees_no_accept_or_export(self):
        self.login(self.reader)
        r = self.client.get(self.url('it_budget'))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, reverse('customer360:it_budget_accept', args=[self.org.pk]))

    def test_other_customer_and_customer_users_get_404(self):
        self.login(self.outsider, self.other)
        self.assertEqual(self.client.get(self.url('it_budget')).status_code, 404)
        self.assertEqual(self.client.get(self.url('it_budget_export')).status_code, 404)
        self.assertEqual(self.client.post(self.url('it_budget_accept'),
                                          {'key': f'lifecycle:{self.server.pk}'}).status_code, 404)
        self.login(self.customer)
        self.assertEqual(self.client.get(self.url('it_budget')).status_code, 404)

    def test_customer360_card_links_to_the_page(self):
        TechnologyRoadmapItem.objects.create(organization=self.org, title='Firewall', status='approved',
                                             target_year=self.today.year, estimated_cost=Decimal('3000.00'),
                                             currency='USD')
        self.login(self.owner)
        r = self.client.get(reverse('accounts:organization_detail', args=[self.org.pk]) + '?tab=lifecycle')
        self.assertContains(r, 'data-c360-card="it-budget"')
        self.assertContains(r, self.url('it_budget'))
        self.assertContains(r, '3,000')


class AcceptTests(ITBudgetBase):

    def test_accept_creates_linked_proposed_item_and_audits(self):
        self.login(self.owner)
        r = self.client.post(self.url('it_budget_accept'), {'key': f'lifecycle:{self.server.pk}'})
        item = TechnologyRoadmapItem.objects.get(organization=self.org, source_key=f'lifecycle:{self.server.pk}')
        self.assertRedirects(r, reverse('customer360:roadmap_detail', args=[self.org.pk, item.pk]),
                             fetch_redirect_response=False)
        self.assertEqual(item.status, 'proposed')
        self.assertEqual(item.source_kind, 'lifecycle')
        self.assertEqual(item.estimated_cost, Decimal('4200.00'))
        self.assertEqual(item.source_asset, self.server)
        self.assertEqual(item.source_content_type.model, 'asset')
        self.assertEqual(item.source_object_id, self.server.pk)
        self.assertEqual(item.currency, 'USD')
        self.assertIn('original purchase cost', item.description)
        self.assertTrue(AuditLog.objects.filter(object_type='roadmap_item', object_id=item.pk, action='create',
                                                organization=self.org).exists())
        detail = self.client.get(reverse('customer360:roadmap_detail', args=[self.org.pk, item.pk]))
        self.assertContains(detail, 'data-c360-source="lifecycle"')
        self.assertContains(detail, reverse('assets:asset_detail', args=[self.server.pk]))
        # Accepting again creates nothing.
        self.client.post(self.url('it_budget_accept'), {'key': f'lifecycle:{self.server.pk}'})
        self.assertEqual(TechnologyRoadmapItem.objects.filter(source_key=f'lifecycle:{self.server.pk}').count(), 1)

    def test_unknown_cost_stays_unknown(self):
        self.login(self.owner)
        self.client.post(self.url('it_budget_accept'), {'key': f'lifecycle:{self.switch.pk}'})
        item = TechnologyRoadmapItem.objects.get(source_key=f'lifecycle:{self.switch.pk}')
        self.assertIsNone(item.estimated_cost)
        self.assertIsNone(item.recurring_cost)
        self.assertIn('No cost estimate on record', item.description)

    def test_foreign_or_forged_keys_create_nothing(self):
        self.login(self.owner)
        for key in (f'lifecycle:{self.foreign.pk}', 'risk:1', 'nonsense', ''):
            r = self.client.post(self.url('it_budget_accept'), {'key': key})
            self.assertEqual(r.status_code, 302)
        self.assertFalse(TechnologyRoadmapItem.objects.exists())

    def test_read_only_may_not_accept_and_get_is_refused(self):
        self.login(self.reader)
        r = self.client.post(self.url('it_budget_accept'), {'key': f'lifecycle:{self.server.pk}'})
        self.assertEqual(r.status_code, 403)
        self.login(self.owner)
        self.assertEqual(self.client.get(self.url('it_budget_accept')).status_code, 405)
        self.assertFalse(TechnologyRoadmapItem.objects.exists())

    def test_source_link_ignores_another_customers_record(self):
        from django.contrib.contenttypes.models import ContentType
        item = TechnologyRoadmapItem.objects.create(
            organization=self.org, title='Forged', source_kind='lifecycle', source_key='lifecycle:x',
            source_content_type=ContentType.objects.get_for_model(Asset), source_object_id=self.foreign.pk)
        self.assertIsNone(it_budget.source_link(self.request(self.owner), item))


class FormTests(ITBudgetBase):

    def test_recurring_cost_and_owner_saved_and_audited(self):
        item = TechnologyRoadmapItem.objects.create(organization=self.org, title='M365', currency='USD')
        self.login(self.owner)
        r = self.client.post(reverse('customer360:roadmap_edit', args=[self.org.pk, item.pk]), {
            'title': 'M365', 'category': 'licensing', 'priority': 'medium', 'status': 'in_progress',
            'owner': self.owner.pk, 'target_year': self.today.year, 'target_quarter': 1,
            'recurring_cost': '22.00', 'recurring_period': 'monthly'})
        self.assertEqual(r.status_code, 302, getattr(r, 'context', None) and r.context['form'].errors)
        item.refresh_from_db()
        self.assertEqual(item.recurring_cost, Decimal('22.00'))
        self.assertEqual(item.owner, self.owner)
        self.assertEqual(item.status, 'in_progress')
        entry = AuditLog.objects.filter(object_type='roadmap_item', object_id=item.pk, action='update').latest('pk')
        self.assertIn('recurring_cost', entry.extra_data['changed'])

    def test_owner_must_see_the_customer(self):
        item = TechnologyRoadmapItem.objects.create(organization=self.org, title='M365', currency='USD')
        self.login(self.owner)
        r = self.client.post(reverse('customer360:roadmap_edit', args=[self.org.pk, item.pk]), {
            'title': 'M365', 'category': 'licensing', 'priority': 'medium', 'status': 'planned',
            'owner': self.outsider.pk, 'recurring_period': 'monthly'})
        self.assertEqual(r.status_code, 200)
        item.refresh_from_db()
        self.assertIsNone(item.owner)


class ExportTests(ITBudgetBase):

    def test_csv_export_is_formula_safe_and_audited(self):
        TechnologyRoadmapItem.objects.create(organization=self.org, title='=HYPERLINK("x")', status='approved',
                                             target_year=self.today.year, estimated_cost=Decimal('10.00'),
                                             currency='USD')
        self.login(self.owner)
        r = self.client.get(self.url('it_budget_export'))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r['Content-Type'].startswith('text/csv'))
        body = r.content.decode()
        self.assertIn('Type,Title,Category', body)
        self.assertIn("'=HYPERLINK", body)
        self.assertIn('Suggestion', body)
        self.assertNotIn('GLOBEX-SECRET', body)
        self.assertTrue(AuditLog.objects.filter(action='export', organization=self.org).exists())

    def test_export_needs_reports_export(self):
        from accounts.models import RoleTemplate
        from accounts.permission_utils import has_perm_for_org
        rt = RoleTemplate.objects.create(name='ITB view without export', assets_view=True, reports_export=False)
        viewer = _scoped_tech('itb-noexport', self.org)
        Membership.objects.filter(user=viewer, organization=self.org).update(role_template=rt)
        self.assertFalse(has_perm_for_org(viewer, self.org, 'reports_export'))
        self.login(viewer)
        self.assertEqual(self.client.get(self.url('it_budget')).status_code, 200)
        self.assertNotContains(self.client.get(self.url('it_budget')), self.url('it_budget_export'))
        self.assertEqual(self.client.get(self.url('it_budget_export')).status_code, 403)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ReportSectionTests(ITBudgetBase):

    def test_section_registered_with_business_review(self):
        from reports.it_roadmap_section import section
        from threat_exposure import report_builder as rb
        self.assertIs(rb.PROVIDERS.get('it_roadmap'), section)
        self.assertIn('it_roadmap', rb.allowed_sections('qbr', rb.CUSTOMER))

    def test_section_content_by_audience(self):
        from reports.it_roadmap_section import section
        self.assertIsNone(section(self.org, audience='customer'))
        TechnologyRoadmapItem.objects.create(organization=self.org, title='Firewall', status='approved',
                                             target_year=self.today.year, estimated_cost=Decimal('3000.00'),
                                             owner=self.owner, currency='USD')
        TechnologyRoadmapItem.objects.create(organization=self.other, title='GLOBEX-SECRET', status='approved',
                                             target_year=self.today.year, currency='USD')
        customer = section(self.org, audience='customer')
        self.assertEqual(customer['header'], ['Initiative', 'Target', 'Status', 'One-time', 'Recurring'])
        self.assertEqual(customer['rows'][0][0], 'Firewall')
        self.assertTrue(any('3,000' in str(v) for _k, v in customer['kv']))
        internal = section(self.org, audience='internal')
        self.assertIn('Owner', internal['header'])
        self.assertNotIn('GLOBEX-SECRET', str(internal))

    def test_qbr_build_includes_the_section(self):
        from threat_exposure import report_builder as rb
        TechnologyRoadmapItem.objects.create(organization=self.org, title='Firewall', status='approved',
                                             target_year=self.today.year, estimated_cost=Decimal('3000.00'),
                                             currency='USD')
        s = SystemSetting.get_settings()
        s.threat_exposure_enabled = True
        s.save()
        content = rb.build(self.org, report_type='qbr', audience=rb.CUSTOMER, sections=['cover', 'it_roadmap'])
        sec = next(x for x in content['sections'] if x['key'] == 'it_roadmap')
        self.assertFalse(sec.get('not_available'))
        self.assertEqual(sec['tables'][0]['rows'][0][0], 'Firewall')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PortalBudgetTests(ITBudgetBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from psa.models import ClientPSASettings
        for o in (cls.org, cls.other):
            ClientPSASettings.objects.create(organization=o, portal_enabled=True)
        cls.portal_user = User.objects.create_user('itb-portal', 'p@acme.test', 'pw')
        Membership.objects.create(user=cls.portal_user, organization=cls.org, role=Role.READONLY, is_active=True)
        TechnologyRoadmapItem.objects.create(organization=cls.org, title='Replace SRV-EOL', status='approved',
                                             target_year=cls.today.year, estimated_cost=Decimal('12345.00'),
                                             currency='USD')

    def portal(self):
        c = Client()
        c.force_login(self.portal_user)
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        return c

    def test_costs_only_with_the_budget_switch(self):
        exp = PortalExposure.objects.create(organization=self.org, show_roadmap=True)
        r = self.portal().get('/portal/profile/')
        self.assertContains(r, 'Replace SRV-EOL')
        self.assertNotContains(r, '12,345')
        self.assertNotContains(r, 'IT budget plan')
        exp.show_roadmap_budget = True
        exp.save()
        r = self.portal().get('/portal/profile/')
        self.assertContains(r, 'IT budget plan')
        self.assertContains(r, '12,345')
