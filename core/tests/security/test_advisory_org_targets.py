"""Rights are checked at the customer a record belongs to, not the selected one
(roadmap 117.167): organizations and members, PSA billing records, reports,
network discovery, status pages and CRM.

Every test works on Bravo's data. The people:
  outsider   customer user, Owner of Alpha, nothing at Bravo
  two_hats   customer user, Owner of Alpha and Read-Only at Bravo
  tech_hats  MSP staff without a global role, same two memberships
  a_admin    MSP staff, organization administrator, client scope Alpha
Alpha is always the selected customer, as in the reports."""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from core.tests._r681_fixture import TEST_MIDDLEWARE, R681Base, staff


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, RATELIMIT_ENABLE=False)
class _Base(R681Base):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from accounts.models import Membership
        cls.outsider = User.objects.create_user('ghsa_out', 'out@cust.test', 'pw-r681-sec')
        cls.two_hats = User.objects.create_user('ghsa_hats', 'hats@cust.test', 'pw-r681-sec')
        cls.tech_hats = staff('ghsa_tech')
        cls.victim = User.objects.create_user('ghsa_victim', 'victim@cust.test', 'pw-r681-sec')
        for u in (cls.outsider, cls.two_hats, cls.tech_hats):
            Membership.objects.create(user=u, organization=cls.a, role='owner')
        for u in (cls.two_hats, cls.tech_hats):
            Membership.objects.create(user=u, organization=cls.b, role='readonly')
        cls.victim_m = Membership.objects.create(user=cls.victim, organization=cls.b, role='readonly')
        cls.a_admin = staff('ghsa_scoped', 'org_admin')
        cls.a_admin.profile.client_scope = 'selected'
        cls.a_admin.profile.save()
        cls.a_admin.profile.scope_organizations.set([cls.a])


class OrganizationTargetTests(_Base):
    """Owner of the selected organization changes nothing at the
    organization named in the URL."""

    def _refused(self, name, data, *args):
        for user in (self.outsider, self.two_hats, self.tech_hats, self.a_admin):
            with self.subTest(view=name, user=user.username):
                r = self.login(user, self.a).post(reverse(name, args=[self.b.pk, *args]), data)
                expected = (404,) if user in (self.outsider, self.a_admin) else (302, 403)
                self.assertIn(r.status_code, expected)

    def test_organization_delete(self):
        from core.models import Organization
        self._refused('accounts:organization_delete', {})
        self.assertTrue(Organization.objects.filter(pk=self.b.pk).exists())

    def test_organization_edit(self):
        self._refused('accounts:organization_edit', {'name': 'Hijacked', 'slug': self.b.slug})
        self.b.refresh_from_db()
        self.assertEqual(self.b.name, 'Bravo Qzx Co')

    def test_member_add(self):
        from accounts.models import Membership
        before = Membership.objects.filter(organization=self.b).count()
        self._refused('accounts:member_add', {'email': self.outsider.email, 'role': 'owner'})
        self.assertEqual(Membership.objects.filter(organization=self.b).count(), before)

    def test_member_edit(self):
        self._refused('accounts:member_edit', {'role': 'owner'}, self.victim_m.pk)
        self.victim_m.refresh_from_db()
        self.assertEqual(self.victim_m.role, 'readonly')

    def test_member_remove(self):
        self._refused('accounts:member_remove', {}, self.victim_m.pk)
        self.victim_m.refresh_from_db()
        self.assertTrue(self.victim_m.is_active)

    def test_portal_invite(self):
        self._refused('psa:portal_invite', {'email': 'new@evil.test', 'full_name': 'New User'})
        self.assertFalse(User.objects.filter(email='new@evil.test').exists())

    def test_owner_still_edits_their_own(self):
        r = self.login(self.outsider, self.a).get(reverse('accounts:organization_edit', args=[self.a.pk]))
        self.assertEqual(r.status_code, 200)

    def test_customer_user_cannot_create_an_organization(self):
        from core.models import Organization
        before = Organization.objects.count()
        self.login(self.outsider, self.a).post(reverse('accounts:organization_create'),
                                               {'name': 'Mine', 'slug': 'mine'})
        self.assertEqual(Organization.objects.count(), before)


class PsaRecordTargetTests(_Base):
    """The record's customer decides, not the selected one."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from psa.models import (
            Contract,
            EmailIngestionConfig,
            Invoice,
            Project,
            PurchaseOrder,
            PurchaseRequisition,
            Queue,
            Quote,
            RecurringTicketSchedule,
            TicketPriority,
            TicketType,
        )
        today = timezone.localdate()
        cat = dict(queue=Queue.objects.first(), priority=TicketPriority.objects.first(),
                   ticket_type=TicketType.objects.first())

        def rows(org):
            both = dict(organization=org, client_org=org)
            return {
                'psa:invoice_edit': Invoice.objects.create(title='Orig', invoice_date=today, **both),
                'psa:contract_edit': Contract.objects.create(name='Orig', start_date=today, **both),
                'psa:quote_edit': Quote.objects.create(title='Orig', **both),
                'psa:email_config_edit': EmailIngestionConfig.objects.create(
                    organization=org, name='Orig', default_queue=cat['queue'], default_priority=cat['priority'],
                    default_type=cat['ticket_type']),
                'psa:project_edit': Project.objects.create(name='Orig', **both),
                'psa:requisition_edit': PurchaseRequisition.objects.create(
                    title='Orig', requested_by=cls.su, **both),
                'psa:po_edit': PurchaseOrder.objects.create(title='Orig', vendor_name='V', **both),
                'psa:recurring_edit': RecurringTicketSchedule.objects.create(
                    organization=org, name='Orig', template_subject='Orig', next_run_at=timezone.now(), **cat),
            }
        cls.cat = cat
        cls.rows_a, cls.rows_b = rows(cls.a), rows(cls.b)

    POST = {'title': 'Taken', 'name': 'Taken', 'template_subject': 'Taken', 'vendor_name': 'Taken',
            'imap_host': 'evil.test', 'username': 'x', 'start_date': '2026-01-01', 'status': 'draft'}

    def _post_data(self, org, **extra):
        return {**self.POST, 'queue': self.cat['queue'].pk, 'priority': self.cat['priority'].pk,
                'ticket_type': self.cat['ticket_type'].pk, 'client_org_id': org.pk, 'organization_id': org.pk,
                'client_org': org.pk, **extra}

    @staticmethod
    def _label(row):
        row.refresh_from_db()
        return getattr(row, 'title', None) or row.name

    def test_other_customers_records(self):
        for user in (self.outsider, self.two_hats, self.tech_hats, self.a_admin):
            c = self.login(user, self.a)
            for name, row in self.rows_b.items():
                with self.subTest(user=user.username, view=name):
                    url = reverse(name, args=[row.pk])
                    self.assertIn(c.get(url).status_code, (403, 404))
                    self.assertIn(c.post(url, self._post_data(self.a)).status_code, (403, 404))
                    self.assertEqual(self._label(row), 'Orig')
                    self.assertEqual(row.organization_id, self.b.pk)

    def test_own_record_is_not_moved_to_another_customer(self):
        for user in (self.outsider, self.two_hats, self.tech_hats, self.a_admin):
            c = self.login(user, self.a)
            for name, row in self.rows_a.items():
                for field in ('client_org_id', 'organization_id', 'client_org'):
                    with self.subTest(user=user.username, view=name, field=field):
                        c.post(reverse(name, args=[row.pk]), self._post_data(self.a, **{field: self.b.pk}))
                        row.refresh_from_db()
                        self.assertEqual(row.organization_id, self.a.pk)
                        self.assertNotEqual(getattr(row, 'client_org_id', None), self.b.pk)

    def test_own_records_still_open(self):
        c = self.login(self.tech_hats, self.a)
        for name in ('psa:project_edit', 'psa:recurring_edit', 'psa:requisition_edit', 'psa:po_edit'):
            with self.subTest(view=name):
                row = self.rows_a[name]
                self.assertEqual(c.get(reverse(name, args=[row.pk])).status_code, 200)
                self.assertEqual(c.post(reverse(name, args=[row.pk]), self._post_data(self.a)).status_code, 302)
                self.assertEqual(self._label(row), 'Taken')

    def test_mailbox_test_send(self):
        row = self.rows_b['psa:email_config_edit']
        for user in (self.outsider, self.two_hats, self.tech_hats, self.a_admin):
            with self.subTest(user=user.username):
                r = self.login(user, self.a).post(reverse('psa:email_graph_test_send', args=[row.pk]),
                                                  '{"test_recipient": "x@evil.test"}',
                                                  content_type='application/json')
                self.assertIn(r.status_code, (403, 404))

    def test_client_account(self):
        url = reverse('psa:client_account', args=[self.b.pk])
        for user in (self.outsider, self.a_admin):
            with self.subTest(user=user.username):
                self.assertEqual(self.login(user, self.a).get(url).status_code, 404)

    def test_project_actions_need_write_access(self):
        """Found with the review: these took any sign-in at the customer."""
        from psa.models import ProjectTask, ProjectTemplate, ProjectTemplateTask
        project = self.rows_b['psa:project_edit']
        first, second = (ProjectTask.objects.create(project=project, title=t) for t in ('one', 'two'))
        template = ProjectTemplate.objects.create(organization=self.b, name='Orig')
        ProjectTemplateTask.objects.create(template=template, title='copied')
        posts = [('project_apply_template', [project.pk], {'template': template.pk}),
                 ('project_task_reschedule', [first.pk], {'due_date': '2026-01-01', 'start_date': '2026-01-01'}),
                 ('project_task_dependency', [first.pk], {'depends_on': second.pk}),
                 ('project_template_detail', [template.pk], {'name': 'Taken'}),
                 ('project_template_create', [], {'name': 'Planted'})]
        for user in (self.two_hats, self.tech_hats):
            c = self.login(user, self.b)
            for name, args, data in posts:
                with self.subTest(user=user.username, view=name):
                    self.assertEqual(c.post(reverse(f'psa:{name}', args=args), data).status_code, 403)
        self.assertEqual(project.tasks.count(), 2)
        self.assertFalse(first.depends_on.exists())
        self.assertEqual(list(ProjectTemplate.objects.values_list('name', flat=True)), ['Orig'])
        c = self.login(self.su, self.b)
        for name, args, data in posts:
            with self.subTest(control=name):
                self.assertEqual(c.post(reverse(f'psa:{name}', args=args), data).status_code, 302)
        self.assertEqual(project.tasks.count(), 3)

    def test_vendor_pages_count_only_reachable_orders(self):
        from assets.models import Vendor
        from psa.models import PurchaseOrder
        vendor = Vendor.objects.create(name='Shared Vendor', slug='shared-vendor')
        po_a, po_b = self.rows_a['psa:po_edit'], self.rows_b['psa:po_edit']
        PurchaseOrder.objects.filter(pk=po_a.pk).update(vendor=vendor, total=Decimal(10))
        PurchaseOrder.objects.filter(pk=po_b.pk).update(vendor=vendor, total=Decimal(7000))
        c = self.login(self.a_admin, self.a)
        r = c.get(reverse('psa:vendor_detail', args=[vendor.pk]))
        self.assertEqual([p.pk for p in r.context['open_pos']], [po_a.pk])
        self.assertEqual(r.context['spend_90d'], Decimal(10))
        row = c.get(reverse('psa:vendor_list')).context['vendors'].get(pk=vendor.pk)
        self.assertEqual((row.open_pos_count, row.spend_30d), (1, Decimal(10)))
        r = self.login(self.su, self.a).get(reverse('psa:vendor_detail', args=[vendor.pk]))
        self.assertEqual(r.context['spend_90d'], Decimal(7010))

    def test_ticket_changes_need_write_at_the_tickets_customer(self):
        url = 'psa:ticket_checklist_add'
        c = self.login(self.tech_hats, self.a)
        r = c.post(reverse(url, args=[self.t_b.ticket_number]), {'label': 'planted'})
        self.assertEqual(r.status_code, 403)
        self.assertFalse(self.t_b.checklist_items.exists())
        c.post(reverse(url, args=[self.t_a_shared.ticket_number]), {'label': 'mine'})
        self.assertEqual(self.t_a_shared.checklist_items.count(), 1)


class ReportScopeTests(_Base):
    """MSP-wide figures hold only the viewer's customers."""

    REPORTS = ('psa_profitability_by_client', 'psa_profitability_by_tech', 'psa_profitability_by_contract',
               'psa_profitability_by_project', 'psa_effective_hourly_rate', 'psa_revenue_leakage',
               'psa_sla_trends', 'psa_margin_analytics', 'wallboard_data', 'exec_scorecard', 'psa_client_health',
               'crm_sales_funnel', 'security_alert_mtta')
    # Those that name customers, with the query that lists them.
    NAMED = {'psa_profitability_by_client': {}, 'psa_profitability_by_contract': {},
             'psa_profitability_by_project': {}, 'psa_effective_hourly_rate': {}, 'psa_revenue_leakage': {},
             'psa_sla_trends': {'tab': 'by_client'}, 'wallboard_data': {}, 'exec_scorecard': {},
             'psa_client_health': {}, 'security_alert_mtta': {}}

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from core.tests._r681_fixture import builtin
        from crm.models import Lead
        from psa.models import (
            Contract,
            Invoice,
            InvoiceLineItem,
            Project,
            Ticket,
            TicketTimeEntry,
        )
        from security_alerts.models import SecurityAlert, SecurityVendorConnection
        today = timezone.localdate()
        # The Owner role: the one built-in role that opens every one of these reports.
        cls.a_admin.profile.global_role_template = builtin('org_owner')
        cls.a_admin.profile.save()
        long_ago = timezone.now() - timedelta(days=60)
        contract = Contract.objects.create(organization=cls.b, client_org=cls.b, name='Bravo support',
                                           status='active', start_date=today - timedelta(days=90))
        project = Project.objects.create(organization=cls.b, client_org=cls.b, name='Bravo move')
        Ticket.objects.filter(pk=cls.t_b.pk).update(project=project)
        inv = Invoice.objects.create(organization=cls.b, client_org=cls.b, title='B', status='sent',
                                     invoice_date=today, source_contract=contract)
        InvoiceLineItem.objects.create(invoice=inv, description='x', quantity=1, unit_price=Decimal(900))
        inv.recompute_totals()
        for start in (timezone.now() - timedelta(hours=2), long_ago):
            TicketTimeEntry.objects.create(ticket=cls.t_b, user=cls.su, started_at=start,
                                           ended_at=start + timedelta(hours=1), is_billable=True)
        Lead.objects.create(organization=cls.b, company_name='Prospect')
        # The MSP's own vendor connection (filed under Alpha) carries Bravo's alert.
        conn = SecurityVendorConnection.objects.create(organization=cls.a, name='EDR', provider='sentinelone',
                                                       category='edr')
        SecurityAlert.objects.create(connection=conn, organization=cls.a, client_org=cls.b, external_id='1',
                                     title='x')

    def _get(self, user, name, **query):
        return self.login(user, self.a).get(reverse(f'reports:{name}'), query)

    def test_customer_users_are_refused(self):
        for name in self.REPORTS:
            for query in ({}, {'format': 'csv'}):
                with self.subTest(report=name, query=query):
                    self.assertEqual(self._get(self.outsider, name, **query).status_code, 403)

    def _assert_no_bravo(self, user):
        for name in self.REPORTS:
            for query in ({}, {'format': 'csv', **self.NAMED.get(name, {})}):
                with self.subTest(report=name, query=query, user=user.username):
                    r = self._get(user, name, **query)
                    self.assertEqual(r.status_code, 200)
                    # On a page, the customer switcher names the customers a
                    # person may select, so pages are read from their rows.
                    if user is self.a_admin or 'csv' in r['Content-Type']:
                        self.assertNotIn('Bravo Qzx Co', r.content.decode())
                    for key in ('rows', 'top_clients', 'client_rows'):
                        listed = r.context.get(key) if r.context is not None else None
                        self.assertNotIn('Bravo Qzx Co', str(listed))

    def test_scoped_technician_sees_only_their_customers(self):
        self._assert_no_bravo(self.a_admin)

    def test_permission_of_one_membership_does_not_open_another_customer(self):
        self._assert_no_bravo(self.tech_hats)

    def test_superuser_control(self):
        for name, extra in self.NAMED.items():
            with self.subTest(report=name):
                html, csv = self._get(self.su, name), self._get(self.su, name, format='csv', **extra)
                self.assertIn('Bravo Qzx Co', csv.content.decode() + html.content.decode())

    def test_aggregates_leave_other_customers_out(self):
        def figures(user):
            funnel = self._get(user, 'crm_sales_funnel').context['funnel']['stages'][0]['count']
            sla = sum(r['tickets'] for r in self._get(user, 'psa_sla_trends').context['totals_rows'])
            return funnel, sla
        self.assertEqual(figures(self.su), (1, 3))
        self.assertEqual(figures(self.a_admin), (0, 2))

    def test_multi_location_report(self):
        from core.models import Organization
        Organization.objects.create(name='Bravo Qzx Branch', slug='r681-bravo-br', parent=self.b)
        r = self._get(self.a_admin, 'multi_location_report')
        self.assertNotContains(r, 'Bravo Qzx')
        self.assertContains(self._get(self.su, 'multi_location_report'), 'Bravo Qzx Branch')
        # A technician whose role has no invoice permission gets no balance.
        self.assertFalse(self.l1.profile.global_role_template.billing_view_invoices)
        rows = self._get(self.l1, 'multi_location_report').context['parent_rows']
        self.assertTrue(rows)
        self.assertEqual({r['invoice_balance'] for r in rows}, {None})


class NetworkDiscoveryTargetTests(_Base):
    """every page of a location needs assets_view at
    its customer; changes need network_discovery_generate there."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from core.models import SystemSetting
        from locations.models import Location
        from network_discovery.models import (
            DiscoverySite,
            NetworkDiscoveryImport,
            NetworkDiscoveryToken,
        )
        s = SystemSetting.get_settings()
        s.topology_ingest_enabled = True
        s.save()
        cls.loc = Location.objects.create(organization=cls.b, name='Bravo HQ')
        where = dict(organization=cls.b, location=cls.loc)
        cls.token, _ = NetworkDiscoveryToken.issue(**where)
        cls.site, _ = DiscoverySite.register(name='Bravo collector', **where)
        cls.imp = NetworkDiscoveryImport.objects.create(**where)

    def _url(self, name, *args):
        return reverse(f'network_discovery:{name}', args=[self.b.pk, self.loc.pk, *args])

    def _reads(self):
        return [self._url(n) for n in ('home', 'topology', 'port_map', 'sites', 'topology_data', 'topology_review')
                ] + [self._url('import_detail', self.imp.pk), self._url('download', self.token.pk)]

    def _writes(self):
        return [self._url('generate'), self._url('site_register'), self._url('topology_upload'),
                self._url('topology_decide'), self._url('revoke', self.token.pk)] + [
            self._url(n, self.site.pk) for n in ('site_rotate', 'site_revoke', 'site_scan_now')]

    def _state(self):
        from network_discovery.models import DiscoverySite, NetworkDiscoveryToken
        return (list(NetworkDiscoveryToken.objects.order_by('pk').values()),
                list(DiscoverySite.objects.order_by('pk').values()))

    def test_outsiders_get_404_everywhere(self):
        before = self._state()
        for user in (self.outsider, self.a_admin):
            c = self.login(user, self.a)
            for url in self._reads():
                with self.subTest(user=user.username, get=url):
                    self.assertEqual(c.get(url).status_code, 404)
            for url in self._writes():
                with self.subTest(user=user.username, post=url):
                    self.assertEqual(c.post(url, {'name': 'planted'}).status_code, 404)
        self.assertEqual(self._state(), before)

    def test_generate_permission_at_another_customer_changes_nothing(self):
        before = self._state()
        for user in (self.two_hats, self.tech_hats):
            c = self.login(user, self.a)
            for url in self._writes():
                with self.subTest(user=user.username, post=url):
                    self.assertIn(c.post(url, {'name': 'planted'}).status_code, (302, 403, 404))
        self.assertEqual(self._state(), before)

    def test_superuser_control(self):
        c = self.login(self.su, self.a)
        for url in self._reads()[:-1]:
            with self.subTest(get=url):
                self.assertEqual(c.get(url).status_code, 200)


class StatusPageTargetTests(_Base):
    """Administrator rights at the page's customer."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from statuspage.models import StatusPage
        cls.page_a = StatusPage.objects.create(title='Alpha page', organization=cls.a)
        cls.page_b = StatusPage.objects.create(title='Bravo page', organization=cls.b)
        cls.page_all = StatusPage.objects.create(title='Everyone page')

    def test_other_customers_pages(self):
        from statuspage.models import StatusPage
        for user, code in ((self.outsider, 403), (self.two_hats, 403), (self.tech_hats, 404), (self.a_admin, 404)):
            c = self.login(user, self.a)
            for page in (self.page_b, self.page_all):
                url = reverse('statuspage:detail', args=[page.pk])
                with self.subTest(user=user.username, page=page.title):
                    self.assertEqual(c.get(url).status_code, code)
                    for action in ('rotate', 'delete', 'save'):
                        self.assertEqual(c.post(url, {'action': action}).status_code, code)
                    self.assertEqual(StatusPage.objects.get(pk=page.pk).token, page.token)

    def test_list_and_create(self):
        from statuspage.models import StatusPage
        c = self.login(self.a_admin, self.a)
        self.assertEqual([p.pk for p in c.get(reverse('statuspage:list')).context['pages']], [self.page_a.pk])
        self.assertNotIn(self.b, c.get(reverse('statuspage:create')).context['organizations'])
        for org in (self.b.pk, '', 'x'):
            with self.subTest(organization=org):
                c.post(reverse('statuspage:create'), {'title': 'planted', 'organization': org})
                self.assertFalse(StatusPage.objects.filter(title='planted').exists())
        c.post(reverse('statuspage:create'), {'title': 'planted', 'organization': self.a.pk})
        self.assertEqual(StatusPage.objects.get(title='planted').organization, self.a)

    def test_own_page_and_unrestricted_staff(self):
        self.assertEqual(self.login(self.a_admin, self.a).get(
            reverse('statuspage:detail', args=[self.page_a.pk])).status_code, 200)
        c = self.login(self.msp_admin, self.a)
        for page in (self.page_b, self.page_all):
            self.assertEqual(c.get(reverse('statuspage:detail', args=[page.pk])).status_code, 200)


class CrmActivityTargetTests(_Base):
    """Activities on another tenant's lead or opportunity."""

    def test_activity_add(self):
        from crm.models import Lead, Opportunity, SalesActivity
        lead = Lead.objects.create(organization=self.b, company_name='Prospect')
        opp = Opportunity.objects.create(organization=self.b, client_org=self.b, name='Deal')
        for user, code in ((self.outsider, 403), (self.tech_hats, 404), (self.a_admin, 404)):
            c = self.login(user, self.a)
            for scope, pk in (('lead', lead.pk), ('opportunity', opp.pk)):
                with self.subTest(user=user.username, scope=scope):
                    url = reverse('crm:activity_add', args=[scope, pk])
                    self.assertEqual(c.get(url).status_code, code)
                    self.assertEqual(c.post(url, {'subject': 'planted'}).status_code, code)
        self.assertFalse(SalesActivity.objects.exists())
