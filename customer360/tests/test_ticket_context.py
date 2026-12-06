"""116.24 Customer context on the ticket (Service Intelligence panel section)
and documentation update proposals raised from a ticket."""
from datetime import timedelta

from django.contrib.auth.models import User
from django.db import connection
from django.template.loader import render_to_string
from django.test import RequestFactory, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role
from assets.models import Asset, Relationship, Service, Vendor
from audit.models import AuditLog
from core.a11y_lint import check_html, summarize
from core.models import Organization
from customer360 import doc_proposals, policies, ticket_context
from customer360.models import (BusinessApplication, CustomerProfile, CustomerVendorAccount,
                                DocumentationProposal, StandardEntry, StandardOverride, TechnologyCategory,
                                TechnologyStandard)
from docs.models import Document
from psa.models import (PSAApproval, Problem, Queue, Ticket, TicketAffectedAsset, TicketComment, TicketKBLink,
                        TicketPriority, TicketStatus, TicketType)
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_for, _enable_psa_global, _make_msp_tech, _setup_seed
from service_intelligence.panel import build_context, sections_for

SECRET = 'GLOBEX-ONLY'


def _scoped_tech(username, orgs, role=Role.OWNER):
    user = _make_msp_tech(User.objects.create_user(username, f'{username}@msp.test', 'pw'))
    profile = user.profile
    profile.client_scope = 'selected'
    profile.save()
    for org in orgs:
        profile.scope_organizations.add(org)
        Membership.objects.create(user=user, organization=org, role=role, is_active=True)
    return user


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class TicketContextBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.org = Organization.objects.create(name='Acme Context', slug='acme-c360ctx')
        cls.other = Organization.objects.create(name='Globex Context', slug='globex-c360ctx')
        _enable_psa_for(cls.org)
        _enable_psa_for(cls.other)
        cls.tech = _scoped_tech('c360ctx-tech', [cls.org])
        cls.reviewer = _scoped_tech('c360ctx-reviewer', [cls.org])
        cls.readonly = _scoped_tech('c360ctx-readonly', [cls.org], role=Role.READONLY)
        cls.outsider = _scoped_tech('c360ctx-outsider', [cls.other])
        cls.customer = User.objects.create_user('c360ctx-cust', 'cust@acme.test', 'pw')
        Membership.objects.create(user=cls.customer, organization=cls.org, role=Role.OWNER, is_active=True)

        cls.laptop = Asset.objects.create(organization=cls.org, name='ACME-LT-01', asset_type='laptop',
                                          manufacturer='Acer', model='Aspire 5')
        cls.server = Asset.objects.create(organization=cls.org, name='ACME-SQL01', asset_type='server')
        cls.other_asset = Asset.objects.create(organization=cls.other, name=f'{SECRET}-SRV', asset_type='server')

        cls.vendor = Vendor.objects.create(name='Acer Support', slug='acer-c360ctx', category='hardware')
        cls.vacct = CustomerVendorAccount.objects.create(organization=cls.org, vendor=cls.vendor,
                                                         account_number='ACME-ACER-1', support_phone='555-0100')
        cls.vacct.assets.add(cls.laptop)
        unrelated = Vendor.objects.create(name='Unrelated Vendor', slug='unrel-c360ctx', category='isp')
        CustomerVendorAccount.objects.create(organization=cls.org, vendor=unrelated, account_number='NOT-LINKED')
        other_acct = CustomerVendorAccount.objects.create(organization=cls.other, vendor=cls.vendor,
                                                          account_number=f'{SECRET}-ACCT')
        other_acct.assets.add(cls.other_asset)

        svc = Service.objects.create(organization=cls.org, name='Payroll', criticality='critical')
        cls.app = BusinessApplication.objects.create(service=svc)
        cls.app.server_assets.add(cls.server)
        cls.dep_service = Service.objects.create(organization=cls.org, name='File shares', criticality='high')
        Relationship.objects.create(organization=cls.org, source_type='service', source_id=cls.dep_service.pk,
                                    target_type='asset', target_id=cls.server.pk, relation_type='depends')
        cls.doc = Document.objects.create(organization=cls.org, title='SQL01 runbook', slug='sql01-runbook-ctx')
        Relationship.objects.create(organization=cls.org, source_type='asset', source_id=cls.server.pk,
                                    target_type='document', target_id=cls.doc.pk)
        cls.app_doc = Document.objects.create(organization=cls.org, title='Payroll guide', slug='payroll-guide-ctx')
        cls.app.documents.add(cls.app_doc)
        cls.other_doc = Document.objects.create(organization=cls.other, title=f'{SECRET} runbook',
                                                slug='globex-runbook-ctx')

        laptops = TechnologyCategory.objects.get(slug='desktops-laptops')
        std = TechnologyStandard.objects.create(category=laptops)
        StandardEntry.objects.create(standard=std, kind='preferred', manufacturer_name='Dell')
        StandardEntry.objects.create(standard=std, kind='prohibited', manufacturer_name='Acer')

        cls.problem = Problem.objects.create(organization=cls.org, title='Printer spooler crash',
                                             status='known_error', root_cause='Driver', workaround='Restart spooler')
        Problem.objects.create(organization=cls.org, title='Closed old issue', status='closed')
        Problem.objects.create(organization=cls.other, title=f'{SECRET} outage', status='investigating')
        CustomerProfile.objects.create(organization=cls.org, dba='Acme Dental', industry='Healthcare',
                                       special_instructions='Front desk opens at 7')
        CustomerProfile.objects.create(organization=cls.other, dba=f'{SECRET} DBA')

    def login(self, user):
        self.client.force_login(user)
        s = self.client.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.pk
        s.save()

    def ticket(self, org=None, assets=(), **kw):
        org = org or self.org
        t = Ticket.objects.create(organization=org, subject='SQL slow', description='x',
                                  priority=TicketPriority.objects.order_by('pk').first(),
                                  status=TicketStatus.objects.get(slug='new'),
                                  queue=Queue.objects.order_by('pk').first(),
                                  ticket_type=TicketType.objects.order_by('pk').first(), **kw)
        for a in assets:
            TicketAffectedAsset.objects.create(ticket=t, asset=a)
        return t

    def request(self, user):
        req = RequestFactory().get('/')
        req.user = user
        return req

    def context(self, user, ticket):
        return ticket_context.build(self.request(user), ticket)

    def panel_html(self, user, ticket):
        req = self.request(user)
        ctx = build_context(req, ticket, {'checklist_items': []})
        return render_to_string('customer360/_ticket_context_panel.html', ctx, request=req)


class TicketContextPanelTests(TicketContextBase):

    def test_groups_for_affected_assets(self):
        t = self.ticket(assets=[self.laptop, self.server])
        self.problem.related_tickets.add(t)
        c = self.context(self.tech, t)
        self.assertFalse(c['denied'])
        self.assertEqual(c['profile']['profile'].dba, 'Acme Dental')
        self.assertEqual([r['account'] for r in c['vendors']['rows']], [self.vacct])
        self.assertEqual(c['services']['applications'], [self.app])
        self.assertEqual(c['services']['services'], [self.dep_service])
        self.assertEqual(c['known_issues']['rows'][0], self.problem)
        self.assertTrue(c['known_issues']['rows'][0].on_ticket)
        self.assertEqual({d.pk for d in c['documents']['rows']}, {self.doc.pk, self.app_doc.pk})
        rows = {r['asset'].pk: r for r in c['standards']['rows']}
        self.assertEqual([d.kind for d in rows[self.laptop.pk]['deviations']], ['prohibited'])
        self.assertEqual([s.category.slug for s in rows[self.laptop.pk]['applies']], ['desktops-laptops'])

    def test_rendered_section(self):
        t = self.ticket(assets=[self.laptop, self.server])
        from statuspage.models import MaintenanceWindow, StatusPage
        sp = StatusPage.objects.create(title='Acme status', organization=self.org)
        MaintenanceWindow.objects.create(page=sp, title='Firewall upgrade', starts_at=timezone.now() + timedelta(days=1),
                                         ends_at=timezone.now() + timedelta(days=1, hours=2))
        html = self.panel_html(self.tech, t)
        for text in ('Acme Dental', 'Front desk opens at 7', 'Acer Support', '555-0100', 'Payroll', 'File shares',
                     'Printer spooler crash', 'Restart spooler', 'SQL01 runbook', 'Payroll guide', 'Prohibited',
                     'Firewall upgrade', 'Propose documentation update', '#si-section-policy'):
            self.assertIn(text, html)
        self.assertNotIn('NOT-LINKED', html)
        self.assertNotIn('Closed old issue', html)
        self.assertEqual(check_html(html), [], summarize(check_html(html)))

    def test_approved_deviation_is_marked(self):
        t = self.ticket(assets=[self.laptop])
        laptops = TechnologyCategory.objects.get(slug='desktops-laptops')
        from customer360 import standards as engine
        key = engine.asset_ref(self.laptop).key
        StandardOverride.objects.create(organization=self.org, category=laptops, subject_type='quote', subject_id=1,
                                        product_key=key, finding_kind='prohibited', justification='Legacy',
                                        approved_by_name='Pat Manager')
        html = self.panel_html(self.tech, t)
        self.assertIn('Approved deviation by Pat Manager', html)

    def test_without_affected_assets_shows_critical_services(self):
        t = self.ticket()
        c = self.context(self.tech, t)
        self.assertTrue(c['services']['fallback'])
        self.assertEqual([s.name for s in c['services']['services']], ['Payroll', 'File shares'])
        self.assertEqual(c['vendors']['rows'], [])
        self.assertEqual(c['documents']['rows'], [])

    def test_kb_links_already_on_ticket_are_not_repeated(self):
        t = self.ticket(assets=[self.server])
        TicketKBLink.objects.create(ticket=t, article=self.doc)
        c = self.context(self.tech, t)
        self.assertNotIn(self.doc.pk, [d.pk for d in c['documents']['rows']])

    def test_section_registered_and_query_free_visibility(self):
        t = self.ticket()
        req = self.request(self.tech)
        sections_for(req, t)
        with CaptureQueriesContext(connection) as ctx:
            keys = [s.key for s in sections_for(req, t)]
        self.assertIn('customer_context', keys)
        self.assertEqual(len(ctx.captured_queries), 0)

    def test_works_with_ai_off(self):
        from core.ai_gate import ai_features_enabled
        self.assertFalse(ai_features_enabled())
        self.login(self.tech)
        t = self.ticket(assets=[self.server])
        r = self.client.get(reverse('service_intelligence:ticket_panel', args=[t.ticket_number]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Customer context')
        self.assertContains(r, 'SQL01 runbook')


class TicketContextAccessTests(TicketContextBase):

    def test_other_customers_data_never_shown(self):
        t = self.ticket(assets=[self.laptop, self.server])
        html = self.panel_html(self.tech, t)
        self.assertNotIn(SECRET, html)

    def test_customer_user_never_sees_section_or_panel(self):
        t = self.ticket()
        req = self.request(self.customer)
        self.assertNotIn('customer_context', [s.key for s in sections_for(req, t)])
        self.assertIsNone(ticket_context.panel_context(req, t, {})['c360_ticket_ctx'])
        self.login(self.customer)
        r = self.client.get(reverse('service_intelligence:ticket_panel', args=[t.ticket_number]))
        self.assertEqual(r.status_code, 404)

    def test_out_of_scope_staff_denied(self):
        t = self.ticket(assets=[self.server])
        self.assertTrue(self.context(self.outsider, t)['denied'])
        self.login(self.outsider)
        r = self.client.get(reverse('service_intelligence:ticket_panel', args=[t.ticket_number]))
        self.assertEqual(r.status_code, 404)

    def test_groups_follow_module_permissions(self):
        from accounts.permission_utils import has_perm_for_org
        t = self.ticket(assets=[self.server])
        c = self.context(self.readonly, t)
        self.assertFalse(c['denied'])
        for group, perm in (('known_issues', 'problem_view'), ('documents', 'docs_view'),
                            ('vendors', 'assets_view'), ('standards', 'assets_view')):
            held = has_perm_for_org(self.readonly, self.org, perm)
            self.assertEqual(c[group] is not None, held, f'{group} vs {perm}')


class TicketContextBudgetTests(TicketContextBase):

    def count(self, user, ticket):
        req = self.request(user)
        ticket_context.build(req, ticket)   # warm the per-request permission memo and content types
        req = self.request(user)
        with CaptureQueriesContext(connection) as ctx:
            ticket_context.build(req, ticket)
        return len(ctx.captured_queries)

    def test_query_count_flat_as_rows_grow(self):
        t = self.ticket(assets=[self.laptop, self.server])
        before = self.count(self.tech, t)
        for n in range(8):
            a = Asset.objects.create(organization=self.org, name=f'ACME-WS-{n}', asset_type='laptop',
                                     manufacturer='Acer')
            TicketAffectedAsset.objects.create(ticket=t, asset=a)
            v = Vendor.objects.create(name=f'V{n}', slug=f'v{n}-c360ctx', category='hardware')
            CustomerVendorAccount.objects.create(organization=self.org, vendor=v).assets.add(a)
            s = Service.objects.create(organization=self.org, name=f'Svc {n}', criticality='high')
            BusinessApplication.objects.create(service=s).server_assets.add(a)
            d = Document.objects.create(organization=self.org, title=f'Doc {n}', slug=f'doc-{n}-c360ctx')
            Relationship.objects.create(organization=self.org, source_type='asset', source_id=a.pk,
                                        target_type='document', target_id=d.pk)
            Problem.objects.create(organization=self.org, title=f'Problem {n}', status='investigating')
            DocumentationProposal.objects.create(organization=self.org, ticket=t, target_label='x', summary='s',
                                                 proposed_change='c')
        self.assertEqual(self.count(self.tech, t), before)

    def test_ticket_page_unchanged_by_section(self):
        """The section loads with the panel: the ticket page itself reads none of it."""
        self.login(self.tech)
        t = self.ticket(assets=[self.server])
        path = reverse('psa:ticket_detail', args=[t.ticket_number])
        self.client.get(path)
        with CaptureQueriesContext(connection) as ctx:
            r = self.client.get(path)
        self.assertEqual(r.status_code, 200)
        sqls = ' '.join(q['sql'] for q in ctx.captured_queries)
        for table in ('c360_doc_proposals', 'customer360_business_applications', 'customer360_vendor_accounts'):
            self.assertNotIn(f'"{table}"', sqls)


class DocProposalTests(TicketContextBase):

    def create_url(self, t):
        return reverse('customer360:doc_proposal_create', args=[t.ticket_number])

    def propose(self, t, target='new', **kw):
        data = {'target': target, 'summary': 'Add SQL restart steps', 'proposed_change': 'Stop service, wait 30s',
                'reason': 'Found while fixing'}
        data.update(kw)
        return self.client.post(self.create_url(t), data)

    def test_form_offers_ticket_records_and_prefills_resolution(self):
        policies.save_version(self.org, {'technician_instructions': 'Call first'}, self.reviewer)
        t = self.ticket(assets=[self.laptop, self.server], resolution_summary='Restarted SQL agent')
        self.login(self.tech)
        r = self.client.get(self.create_url(t))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        for text in ('Restarted SQL agent', 'Customer profile', 'Support policy (v1)', 'Vendor account: Acer Support',
                     'Business application: Payroll', 'Document: SQL01 runbook', 'New documentation'):
            self.assertIn(text, html)
        self.assertNotIn(SECRET, html)
        self.assertEqual(check_html(html), [], summarize(check_html(html)))

    def test_create_links_both_ways_and_audits(self):
        t = self.ticket(assets=[self.server])
        self.login(self.tech)
        r = self.propose(t, target=f'docs.document:{self.doc.pk}')
        p = DocumentationProposal.objects.get()
        self.assertRedirects(r, reverse('customer360:doc_proposal_detail', args=[p.pk]),
                             fetch_redirect_response=False)
        self.assertEqual((p.ticket, p.target_key, p.target_id, p.status, p.created_by),
                         (t, 'docs.document', self.doc.pk, 'pending', self.tech))
        self.assertEqual((p.approval.related_ticket, p.approval.object_type, p.approval.object_id, p.approval.status),
                         (t, 'customer360.DocumentationProposal', p.pk, 'pending'))
        self.assertTrue(TicketComment.objects.filter(ticket=t, is_system=True, is_internal=True,
                                                     body__contains=f'#{p.pk}').exists())
        self.assertTrue(AuditLog.objects.filter(object_type='documentation_proposal', object_id=p.pk,
                                                action='create', user=self.tech).exists())
        # The ticket lists it; the proposal page links the ticket and the record.
        self.assertIn(p, self.context(self.tech, t)['proposals'])
        r = self.client.get(reverse('customer360:doc_proposal_detail', args=[p.pk]))
        self.assertContains(r, reverse('psa:ticket_detail', args=[t.ticket_number]))
        self.assertContains(r, reverse('docs:document_detail', args=[self.doc.slug]))
        self.assertEqual(check_html(r.content.decode()), [])
        r = self.client.get(reverse('customer360:doc_proposal_list', args=[self.org.pk]) +
                            f'?status=all&target=docs.document&target_id={self.doc.pk}')
        self.assertContains(r, 'Add SQL restart steps')

    def test_record_page_links_its_pending_proposals(self):
        from customer360.verification import verification_for, verifications_for
        t = self.ticket(assets=[self.server])
        self.login(self.tech)
        detail = reverse('customer360:app_detail', args=[self.org.pk, self.app.pk])
        self.assertNotContains(self.client.get(detail), 'pending proposal')
        self.propose(t, target=f'customer360.businessapplication:{self.app.pk}')
        self.propose(t, target=f'customer360.businessapplication:{self.app.pk}', summary='Second')
        self.assertEqual(verification_for(self.app).pending_proposals, 2)
        self.assertEqual(verifications_for([self.app])[self.app.pk].pending_proposals, 2)
        r = self.client.get(detail)
        self.assertContains(r, '2 pending proposals')
        link = (reverse('customer360:doc_proposal_list', args=[self.org.pk]) +
                f'?status=pending&amp;target=customer360.businessapplication&amp;target_id={self.app.pk}')
        self.assertContains(r, link)
        self.assertEqual(check_html(r.content.decode()), [])
        # Decided proposals drop off.
        p = DocumentationProposal.objects.order_by('pk').first()
        p.status = DocumentationProposal.STATUS_REJECTED
        p.save(update_fields=['status'])
        self.assertContains(self.client.get(detail), '1 pending proposal<')

    def test_vendor_account_and_document_pages_link_pending_proposals(self):
        t = self.ticket(assets=[self.server, self.laptop])
        self.login(self.tech)
        vendor_page = reverse('customer360:vendor_account_detail', args=[self.org.pk, self.vacct.pk])
        doc_page = reverse('docs:document_detail', args=[self.doc.slug])
        self.assertNotContains(self.client.get(vendor_page), 'pending proposal')
        self.assertNotContains(self.client.get(doc_page), 'pending proposal')
        self.propose(t, target=f'customer360.customervendoraccount:{self.vacct.pk}')
        self.propose(t, target=f'docs.document:{self.doc.pk}')
        self.propose(t, target=f'docs.document:{self.doc.pk}', summary='Second')
        base = reverse('customer360:doc_proposal_list', args=[self.org.pk])
        r = self.client.get(vendor_page)
        self.assertContains(r, '1 pending proposal<')
        self.assertContains(r, f'{base}?status=pending&amp;target=customer360.customervendoraccount'
                               f'&amp;target_id={self.vacct.pk}')
        self.assertEqual(check_html(r.content.decode()), [])
        r = self.client.get(doc_page)
        self.assertContains(r, '2 pending proposals')
        self.assertContains(r, f'{base}?status=pending&amp;target=docs.document&amp;target_id={self.doc.pk}')
        # Only staff who can read this customer's proposals get the link.
        for user in (self.customer, self.outsider):
            self.assertIsNone(doc_proposals.pending_link(self.request(user), self.doc), user)
        self.assertEqual(doc_proposals.pending_link(self.request(self.tech), self.doc)['count'], 2)
        # Decided proposals drop off.
        DocumentationProposal.objects.filter(target_key='customer360.customervendoraccount').update(
            status=DocumentationProposal.STATUS_APPROVED)
        self.assertNotContains(self.client.get(vendor_page), 'pending proposal')

    def test_other_customers_record_refused(self):
        t = self.ticket()
        self.login(self.tech)
        r = self.propose(t, target=f'docs.document:{self.other_doc.pk}')
        self.assertEqual(r.status_code, 200)
        self.assertFalse(DocumentationProposal.objects.exists())
        with self.assertRaises(ValueError):
            doc_proposals.create(self.request(self.tech), t, target_key='docs.document',
                                 target_id=self.other_doc.pk, summary='s', proposed_change='c')
        with self.assertRaises(ValueError):
            doc_proposals.resolve_target(self.org, 'auth.user', self.tech.pk)

    def _proposal(self, t=None, target_key='', target_id=None):
        t = t or self.ticket()
        req = self.request(self.tech)
        req.META['REMOTE_ADDR'] = '127.0.0.1'
        return doc_proposals.create(req, t, target_key=target_key, target_id=target_id, summary='Update hours',
                                    proposed_change='Opens 7am')

    def test_approve_records_reviewer_and_applies_nothing(self):
        p = self._proposal(target_key='customer360.customerprofile',
                           target_id=CustomerProfile.objects.get(organization=self.org).pk)
        self.login(self.reviewer)
        r = self.client.post(reverse('customer360:doc_proposal_review', args=[p.pk]),
                             {'decision': 'approve', 'note': 'Looks right'})
        self.assertEqual(r.status_code, 302)
        p.refresh_from_db()
        self.assertEqual((p.status, p.reviewed_by, p.review_note), ('approved', self.reviewer, 'Looks right'))
        self.assertEqual((p.approval.status, p.approval.decided_by), ('approved', self.reviewer))
        self.assertEqual(CustomerProfile.objects.get(organization=self.org).special_instructions,
                         'Front desk opens at 7')
        self.assertTrue(AuditLog.objects.filter(object_type='documentation_proposal', object_id=p.pk,
                                                action='update', user=self.reviewer,
                                                extra_data__decision='approved').exists())
        self.assertTrue(TicketComment.objects.filter(ticket=p.ticket, body__contains='approved').exists())

    def test_reject(self):
        p = self._proposal()
        self.login(self.reviewer)
        self.client.post(reverse('customer360:doc_proposal_review', args=[p.pk]), {'decision': 'reject'})
        p.refresh_from_db()
        self.assertEqual((p.status, p.approval.status), ('rejected', 'denied'))

    def test_proposer_cannot_review_own_but_can_withdraw(self):
        p = self._proposal()
        self.login(self.tech)
        r = self.client.post(reverse('customer360:doc_proposal_review', args=[p.pk]), {'decision': 'approve'})
        self.assertEqual(r.status_code, 403)
        self.client.post(reverse('customer360:doc_proposal_withdraw', args=[p.pk]))
        p.refresh_from_db()
        self.assertEqual((p.status, p.approval.status), ('withdrawn', 'cancelled'))

    def test_reviewer_needs_record_edit_permission(self):
        from accounts.permission_utils import has_perm_for_org
        p = self._proposal(target_key='docs.document', target_id=self.doc.pk)
        self.assertFalse(has_perm_for_org(self.readonly, self.org, 'docs_edit'))
        self.login(self.readonly)
        r = self.client.post(reverse('customer360:doc_proposal_review', args=[p.pk]), {'decision': 'approve'})
        self.assertEqual(r.status_code, 403)
        p.refresh_from_db()
        self.assertEqual(p.status, 'pending')

    def test_decided_once(self):
        p = self._proposal()
        self.login(self.reviewer)
        url = reverse('customer360:doc_proposal_review', args=[p.pk])
        self.client.post(url, {'decision': 'approve'})
        self.client.post(url, {'decision': 'reject'})
        p.refresh_from_db()
        self.assertEqual(p.status, 'approved')

    def test_approvals_queue_applies_the_same_rules(self):
        p = self._proposal()
        decide = reverse('psa:approval_decide', args=[p.approval_id])
        self.login(self.tech)   # the proposer
        self.client.post(decide, {'decision': 'approve'})
        p.refresh_from_db()
        self.assertEqual(p.status, 'pending')
        self.login(self.readonly)   # no docs_create
        self.client.post(decide, {'decision': 'approve'})
        p.refresh_from_db()
        self.assertEqual(p.status, 'pending')
        self.login(self.reviewer)
        r = self.client.get(reverse('psa:approval_list'))
        self.assertContains(r, reverse('customer360:doc_proposal_detail', args=[p.pk]))
        self.client.post(decide, {'decision': 'deny', 'comment': 'Not needed'})
        p.refresh_from_db()
        self.assertEqual((p.status, p.reviewed_by, p.review_note, p.approval.status),
                         ('rejected', self.reviewer, 'Not needed', 'denied'))

    def test_customer_users_and_outsiders_get_404(self):
        t = self.ticket()
        p = self._proposal(t)
        for user in (self.customer, self.outsider):
            self.login(user)
            for url in (self.create_url(t), reverse('customer360:doc_proposal_detail', args=[p.pk]),
                        reverse('customer360:doc_proposal_list', args=[self.org.pk])):
                self.assertEqual(self.client.get(url).status_code, 404, (user.username, url))
            self.assertEqual(self.client.post(reverse('customer360:doc_proposal_review', args=[p.pk]),
                                              {'decision': 'approve'}).status_code, 404)
        self.assertEqual(DocumentationProposal.objects.get().status, 'pending')
        self.assertEqual(PSAApproval.objects.get(pk=p.approval_id).status, 'pending')
