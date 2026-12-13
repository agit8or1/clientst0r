"""Roadmap 64.8: registry permission flags that were defined but not checked
now have call sites. For each: a staff member whose role lacks the flag is
refused, one whose role holds it passes, and nothing else changed for
customer users."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client, RequestFactory, TestCase, override_settings

from accounts import permission_registry as reg
from accounts.models import Membership, RoleTemplate
from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_global, _make_msp_tech, _setup_seed

BASE_FLAGS = dict(tickets_view=True, org_view_members=True)


def _staff(username, **flags):
    # is_staff: @require_admin / @require_write let Django staff through, so
    # the role flag under test is what decides.
    u = _make_msp_tech(User.objects.create_user(username, f'{username}@msp.example', 'pw', is_staff=True))
    u.profile.global_role_template = RoleTemplate.objects.create(name=f'role {username}', **{**BASE_FLAGS, **flags})
    u.profile.save()
    return u


def _client(user, org=None):
    c = Client()
    c.force_login(user)
    s = c.session
    s['2fa_prompted'] = True
    if org is not None:
        s['current_organization_id'] = org.pk
    s.save()
    return c


class RegistryStatusTests(TestCase):
    ENFORCED_NOW = ('tickets_view_internal', 'netconfig_view_configs', 'docs_view_internal',
                    'vault_approve_reveal', 'integrations_view_synced_psa', 'crm_approve_commissions',
                    'quotes_view', 'quotes_edit', 'quotes_send', 'quotes_approve_discount',
                    'billing_approve_invoices', 'billing_issue_credit', 'billing_manage_charges',
                    'reports_export', 'vehicles_view', 'vehicles_manage', 'scheduling_manage_wallboard',
                    'timesheets_approve', 'resourcing_view_payroll')

    def test_flags_marked_enforced(self):
        for key in self.ENFORCED_NOW:
            self.assertEqual(reg.get(key).status, reg.ENFORCED, key)

    def test_only_featureless_flags_remain(self):
        left = {p.key for p in reg.PERMISSIONS if p.status != reg.ENFORCED}
        # vault_security_view/admin (151.2) are stored now; the vault security pages that check them
        # arrive with 151.9/151.10, and they are off on every role until then.
        self.assertEqual(left, {'portal_contract_review', 'vault_export', 'vault_security_view', 'vault_security_admin'})


class InternalNotesTests(TestCase):
    def setUp(self):
        _setup_seed()
        from psa.models import Queue, Ticket, TicketComment, TicketPriority, TicketStatus, TicketType
        self.org = Organization.objects.create(name='Int', slug='e648-int')
        self.ticket = Ticket.objects.create(
            organization=self.org, subject='T', queue=Queue.objects.first(),
            priority=TicketPriority.objects.first(), ticket_type=TicketType.objects.first(),
            status=TicketStatus.objects.filter(slug='new').first())
        self.note = TicketComment.objects.create(ticket=self.ticket, body='secret plan', is_internal=True)
        self.reply = TicketComment.objects.create(ticket=self.ticket, body='hello', is_internal=False)

    def test_staff_without_flag_does_not_see_internal(self):
        from psa.visibility import can_see_internal, user_can_see_comment, visible_comments
        sales = _staff('e648-sales')
        self.assertFalse(can_see_internal(sales, self.ticket))
        self.assertEqual(list(visible_comments(self.ticket, sales)), [self.reply])
        self.assertFalse(user_can_see_comment(sales, self.ticket, self.note))

    def test_staff_with_flag_sees_internal(self):
        from psa.visibility import visible_comments
        tech = _staff('e648-tech', tickets_view_internal=True)
        self.assertEqual(set(visible_comments(self.ticket, tech)), {self.reply, self.note})

    def test_staff_without_any_role_sees_no_internal_notes(self):
        # 117.3: the Django staff flag alone is no grant.
        from psa.visibility import can_see_internal
        legacy = User.objects.create_user('e648-legacy', 'l@msp.example', 'pw', is_staff=True)
        self.assertFalse(can_see_internal(legacy, self.ticket))

    def test_customer_never(self):
        from psa.visibility import can_see_internal
        cust = User.objects.create_user('e648-cust', 'c@x.example', 'pw')
        role = RoleTemplate.objects.create(name='cust internal', tickets_view=True, tickets_view_internal=True)
        Membership.objects.create(user=cust, organization=self.org, role_template=role, is_active=True)
        self.assertFalse(can_see_internal(cust, self.ticket))


class DocsInternalTests(TestCase):
    def setUp(self):
        from docs.models import Document
        self.org = Organization.objects.create(name='Doc', slug='e648-doc')
        self.other = Organization.objects.create(name='Doc2', slug='e648-doc2')
        staff = _staff('e648-writer', docs_view=True)
        self.doc = Document.objects.create(organization=self.org, title='Runbook', slug='runbook-e648',
                                           body='Hello\n\n:::internal\nroot pw hint\n:::\n', content_type='markdown',
                                           is_client_visible=False, created_by=staff)
        self.doc2 = Document.objects.create(organization=self.other, title='Other', slug='other-e648',
                                            body='x', is_client_visible=False, created_by=staff)

    def _customer(self, internal):
        u = User.objects.create_user(f'e648-c{int(internal)}', f'c{int(internal)}@x.example', 'pw')
        role = RoleTemplate.objects.create(name=f'cust docs {internal}', docs_view=True,
                                           docs_view_internal=internal)
        Membership.objects.create(user=u, organization=self.org, role_template=role, is_active=True)
        return u

    def test_without_flag_hidden(self):
        from docs.models import Document
        from docs.permissions import customer_may_see, visible_documents
        u = self._customer(False)
        self.assertFalse(customer_may_see(u, self.doc))
        self.assertFalse(visible_documents(Document.objects.all(), u).filter(pk=self.doc.pk).exists())

    def test_with_flag_visible_with_internal_blocks_only_at_that_customer(self):
        from docs.models import Document
        from docs.permissions import body_html_for, customer_may_see, visible_documents
        u = self._customer(True)
        self.assertTrue(customer_may_see(u, self.doc))
        self.assertIn('root pw hint', body_html_for(u, self.doc))
        self.assertFalse(customer_may_see(u, self.doc2))
        ids = set(visible_documents(Document.objects.all(), u).values_list('pk', flat=True))
        self.assertIn(self.doc.pk, ids)
        self.assertNotIn(self.doc2.pk, ids)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class StaffSectionTests(TestCase):
    """Vehicles, wallboard settings, timesheet review, payroll, report exports,
    synced PSA data."""

    def setUp(self):
        _setup_seed()
        _enable_psa_global()
        from core.models import SystemSetting
        ss = SystemSetting.get_settings()
        for f in ('vehicles_enabled', 'scheduling_enabled', 'quotes_enabled'):
            if hasattr(ss, f):
                setattr(ss, f, True)
        ss.save()
        self.org = Organization.objects.create(name='Sec', slug='e648-sec')

    def test_vehicles_read_and_write(self):
        none = _staff('e648-v0')
        viewer = _staff('e648-v1', vehicles_view=True)
        manager = _staff('e648-v2', vehicles_view=True, vehicles_manage=True)
        self.assertEqual(_client(none).get('/vehicles/vehicles/').status_code, 403)
        self.assertNotEqual(_client(viewer).get('/vehicles/vehicles/').status_code, 403)
        self.assertEqual(_client(viewer).post('/vehicles/vehicles/create/', {}).status_code, 403)
        self.assertNotEqual(_client(manager).post('/vehicles/vehicles/create/', {}).status_code, 403)

    def test_vehicles_customer_user_refused(self):
        cust = User.objects.create_user('e648-vc', 'vc@x.example', 'pw')
        Membership.objects.create(user=cust, organization=self.org,
                                  role_template=RoleTemplate.objects.create(name='c', tickets_view=True),
                                  is_active=True)
        self.assertEqual(_client(cust, self.org).get('/vehicles/vehicles/').status_code, 403)

    def test_wallboard_settings(self):
        self.assertEqual(_client(_staff('e648-w0', org_manage_settings=True)).get('/scheduling/wallboard/').status_code,
                         403)
        ok = _staff('e648-w1', org_manage_settings=True, scheduling_manage_wallboard=True)
        self.assertNotEqual(_client(ok).get('/scheduling/wallboard/').status_code, 403)

    def test_timesheet_review(self):
        leave_only = _staff('e648-t0', resourcing_approve_leave=True)
        resp = _client(leave_only).get('/psa/timesheet-approvals/')
        self.assertTrue(resp.status_code in (302, 403), resp.status_code)
        approver = _staff('e648-t1', timesheets_approve=True)
        self.assertEqual(_client(approver).get('/psa/timesheet-approvals/').status_code, 200)

    def test_payroll(self):
        team_only = User.objects.create_user('e648-p0', 'p0@msp.example', 'pw', is_staff=True)
        _make_msp_tech(team_only)
        team_only.profile.global_role_template = RoleTemplate.objects.create(name='team', resourcing_view_team=True)
        team_only.profile.save()
        self.assertEqual(_client(team_only).get('/field-ops/timeclock/').status_code, 403)
        self.assertEqual(_client(team_only).get('/field-ops/timeclock/payroll-export.csv').status_code, 403)
        self.assertEqual(_client(team_only).get('/psa/timesheet-approvals/payroll-export/').status_code, 403)
        payroll = User.objects.create_user('e648-p1', 'p1@msp.example', 'pw', is_staff=True)
        _make_msp_tech(payroll)
        payroll.profile.global_role_template = RoleTemplate.objects.create(
            name='payroll', resourcing_view_team=True, resourcing_view_payroll=True)
        payroll.profile.save()
        self.assertEqual(_client(payroll).get('/field-ops/timeclock/').status_code, 200)
        self.assertEqual(_client(payroll).get('/psa/timesheet-approvals/payroll-export/').status_code, 200)

    def test_report_export(self):
        viewer = _staff('e648-r0', reports_view_financial=True, reports_view_dashboards=True, billing_view_aging=True)
        c = _client(viewer)
        self.assertNotEqual(c.get('/reports/ar-aging/').status_code, 403)
        self.assertEqual(c.get('/reports/ar-aging/?format=csv').status_code, 403)
        self.assertEqual(c.get('/reports/generated/1/download/').status_code, 403)
        exporter = _staff('e648-r1', reports_view_financial=True, reports_view_dashboards=True, billing_view_aging=True,
                          reports_export=True)
        self.assertNotEqual(_client(exporter).get('/reports/ar-aging/?format=csv').status_code, 403)

    def test_synced_psa(self):
        plain = _staff('e648-s0', integrations_view=True)
        self.assertEqual(_client(plain, self.org).get('/integrations/companies/').status_code, 403)
        ok = _staff('e648-s1', integrations_view=True, integrations_view_synced_psa=True)
        self.assertEqual(_client(ok, self.org).get('/integrations/companies/').status_code, 200)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CommercialFlagTests(TestCase):
    def setUp(self):
        _setup_seed()
        _enable_psa_global()
        from core.models import SystemSetting
        ss = SystemSetting.get_settings()
        if hasattr(ss, 'quotes_enabled'):
            ss.quotes_enabled = True
        ss.save()
        self.org = Organization.objects.create(name='Com', slug='e648-com')

    def test_quotes_view_scopes_list_and_detail(self):
        from psa.models import Quote
        q = Quote.objects.create(organization=self.org, client_org=self.org, title='Firewall')
        blind = _staff('e648-q0', crm_view=True)
        c = _client(blind, self.org)
        self.assertEqual(c.get(f'/psa/quotes/{q.pk}/').status_code, 404)
        self.assertNotIn(q, list(_client(blind).get('/psa/quotes/').context['quotes']))
        seer = _staff('e648-q1', quotes_view=True)
        self.assertEqual(_client(seer, self.org).get(f'/psa/quotes/{q.pk}/').status_code, 200)

    def test_quotes_edit_and_send(self):
        from psa.models import Quote
        q = Quote.objects.create(organization=self.org, client_org=self.org, title='Firewall')
        pipeline_only = _staff('e648-q2', quotes_view=True, crm_manage_pipeline=True, assets_create=True)
        c = _client(pipeline_only, self.org)
        self.assertEqual(c.get(f'/psa/quotes/{q.pk}/edit/').status_code, 403)
        self.assertEqual(c.post(f'/psa/quotes/{q.pk}/email/', {'to': 'a@b.example'}).status_code, 403)
        editor = _staff('e648-q3', quotes_view=True, quotes_edit=True, crm_manage_pipeline=True, assets_create=True)
        self.assertEqual(_client(editor, self.org).get(f'/psa/quotes/{q.pk}/edit/').status_code, 200)

    def test_quote_approval_needs_discount_flag(self):
        from psa.models import PSAApproval, Quote
        q = Quote.objects.create(organization=self.org, client_org=self.org, title='Firewall')
        requester = _staff('e648-qa0', quotes_view=True)
        appr = PSAApproval.objects.create(organization=self.org, kind='quote', object_type='psa.Quote',
                                          object_id=q.pk, object_repr='Quote', requested_by=requester)
        mgr = _staff('e648-qa1', quotes_view=True, org_manage_settings=True)
        resp = _client(mgr, self.org).post(f'/psa/approvals/{appr.pk}/decide/', {'decision': 'approve'})
        self.assertEqual(resp.status_code, 403)
        appr.refresh_from_db()
        self.assertEqual(appr.status, 'pending')

    def _invoice(self, **kw):
        from psa.models import Invoice
        return Invoice.objects.create(organization=self.org, client_org=self.org, title='MS',
                                      invoice_date=date.today(), currency='USD', **kw)

    def test_invoice_approval_and_credit_memo(self):
        inv = self._invoice(status='draft', requires_approval=True)
        sender = _staff('e648-b0', billing_view_invoices=True, billing_send_invoices=True, org_manage_settings=True)
        c = _client(sender, self.org)
        self.assertEqual(c.post(f'/psa/invoices/{inv.pk}/approve/').status_code, 403)
        inv.refresh_from_db()
        self.assertTrue(inv.requires_approval)
        sent = self._invoice(status='sent')
        self.assertEqual(c.post(f'/psa/invoices/{sent.pk}/credit-memo/', {'reason': 'x'}).status_code, 403)

    def test_charge_add_needs_manage_charges(self):
        from psa.models import Charge
        sender = _staff('e648-b1', billing_view_invoices=True, billing_send_invoices=True, assets_create=True)
        resp = _client(sender, self.org).post(f'/psa/clients/{self.org.pk}/charge/',
                                              {'description': 'x', 'amount': '10'})
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(Charge.objects.exists())


class ApproverHelperTests(TestCase):
    def test_vault_reveal_needs_approval_flag(self):
        from vault.models import Password, VaultRevealRequest
        from vault.views import _can_decide_vault_reveal
        org = Organization.objects.create(name='V', slug='e648-v')
        pw = Password.objects.create(organization=org, title='Root')
        requester = User.objects.create_user('e648-req', 'r@x.example', 'pw')
        req = VaultRevealRequest.objects.create(password=pw, requester=requester, justification='x')
        meta = type('M', (), {'is_staff_user': True})()
        revealer = _staff('e648-vr0', vault_view=True, vault_view_password=True)
        self.assertEqual(_can_decide_vault_reveal(revealer, req, meta), (False, 'not_allowed'))
        approver = _staff('e648-vr1', vault_view=True, vault_view_password=True, vault_approve_reveal=True)
        self.assertEqual(_can_decide_vault_reveal(approver, req, meta), (True, 'allowed_as_staff'))

    def test_netconfig_needs_config_flag(self):
        from netconfig.views import _may_read_config
        org = Organization.objects.create(name='N', slug='e648-n')
        asset = type('A', (), {'organization': org, 'organization_id': org.pk})()
        rf = RequestFactory()
        req = rf.get('/')
        req.user = _staff('e648-n0', assets_view=True)
        self.assertFalse(_may_read_config(req, asset))
        req.user = _staff('e648-n1', assets_view=True, netconfig_view_configs=True)
        self.assertTrue(_may_read_config(req, asset))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CommissionFlagTests(TestCase):
    def test_forecast_without_approve_flag_refused(self):
        from crm.models import Commission, Opportunity
        msp = Organization.objects.create(name='M', slug='e648-m')
        rep = _staff('e648-rep', crm_view=True)
        opp = Opportunity.objects.create(organization=msp, client_org=msp, name='Deal',
                                         estimated_value=Decimal('1000'), stage='closed_won', assigned_to=rep)
        com = Commission.objects.create(opportunity=opp, user=rep, amount=Decimal('100'))
        forecaster = _staff('e648-f0', crm_view=True, crm_view_forecast=True, crm_manage_pipeline=True)
        resp = _client(forecaster, msp).post(f'/crm/commissions/{com.pk}/decide/', {'action': 'approve'})
        self.assertEqual(resp.status_code, 403)
        approver = _staff('e648-f1', crm_view=True, crm_view_forecast=True, crm_approve_commissions=True,
                          crm_manage_pipeline=True)
        _client(approver, msp).post(f'/crm/commissions/{com.pk}/decide/', {'action': 'approve'})
        com.refresh_from_db()
        self.assertEqual(com.status, 'approved')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ReportExportButtonTests(TestCase):
    """64.8: report pages show their CSV / PDF / spreadsheet buttons only to staff whose role holds
    reports_export (the `can_export_reports` template flag), and the server still refuses the export."""
    VIEW = dict(reports_view_financial=True, reports_view_dashboards=True, billing_view_aging=True)

    def setUp(self):
        _setup_seed()

    def test_buttons_hidden_without_the_flag_and_server_refuses(self):
        c = _client(_staff('e648-rb0', **self.VIEW))
        r = c.get('/reports/ar-aging/')
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'format=csv')
        self.assertFalse(r.context['can_export_reports']())
        self.assertEqual(c.get('/reports/ar-aging/?format=csv').status_code, 403)
        self.assertEqual(c.get('/reports/generated/1/download/').status_code, 403)

    def test_buttons_shown_with_the_flag(self):
        c = _client(_staff('e648-rb1', reports_export=True, **self.VIEW))
        r = c.get('/reports/ar-aging/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'format=csv')
        self.assertNotEqual(c.get('/reports/ar-aging/?format=csv').status_code, 403)

    def test_every_report_export_link_is_behind_the_flag(self):
        """A new report template with an export link must use the flag too."""
        import pathlib
        import re
        from django.conf import settings
        pat = re.compile(r'format=(csv|pdf|xlsx|xls)\b|reports:generated_download')
        bare = []
        for path in sorted(pathlib.Path(settings.BASE_DIR, 'templates', 'reports').glob('*.html')):
            lines = path.read_text().split('\n')
            for n, line in enumerate(lines):
                if not line.lstrip().startswith('<a'):
                    continue
                tag = '\n'.join(lines[n:n + 3]).split('>', 1)[0]
                if pat.search(tag) and lines[n - 1].strip() != '{% if can_export_reports %}':
                    bare.append(f'{path.name}:{n + 1}')
        self.assertEqual(bare, [])


class ReservedFlagTests(TestCase):
    """64.8: portal_contract_review and vault_export guard features that do not exist; the registry marks them
    reserved (unimplemented), so the role editor does not present them as enforced."""

    def test_both_flags_reserved(self):
        for key in ('portal_contract_review', 'vault_export'):
            self.assertEqual(reg.get(key).status, reg.UNIMPLEMENTED, key)

    def test_no_portal_page_lists_contracts(self):
        """If someone builds a customer contract page, this fails: enforce portal_contract_review on it
        (accounts.contract_access 'portal_view') and mark the flag enforced."""
        from django.urls import get_resolver
        names = []

        def walk(resolver, ns=''):
            for p in resolver.url_patterns:
                if hasattr(p, 'url_patterns'):
                    walk(p, (ns + ':' + p.namespace) if p.namespace else ns)
                elif p.name:
                    names.append(f'{ns.strip(":")}:{p.name}')
        walk(get_resolver())
        self.assertEqual([n for n in names if n.startswith('portal:') and 'contract' in n.lower()], [])
        import pathlib
        from django.conf import settings
        callers = []
        for path in pathlib.Path(settings.BASE_DIR).rglob('*.py'):
            sp = str(path)
            if '/venv/' in sp or '/tests' in sp or '/migrations/' in sp or sp.endswith('contract_access.py'):
                continue
            if "'portal_view'" in path.read_text(errors='ignore'):
                callers.append(sp)
        self.assertEqual(callers, [])
