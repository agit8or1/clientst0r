"""116.20 roadmap item conversions: ticket, project, opportunity, purchase
requisition and customer approval (customer360.roadmap_conversions)."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from accounts.models import Membership, Role
from audit.models import AuditLog
from core.a11y_lint import check_html
from core.models import SystemSetting
from crm.models import Opportunity
from customer360.models import TechnologyRoadmapItem
from customer360.tests.test_finance_roadmap import FinanceTestBase
from psa.models import PSAApproval, Project, PurchaseRequisition, Ticket
from psa.tests._base import _setup_seed

KINDS = ('ticket', 'project', 'opportunity', 'requisition', 'approval')
MODELS = {'ticket': Ticket, 'project': Project, 'opportunity': Opportunity,
          'requisition': PurchaseRequisition, 'approval': PSAApproval}
BUTTONS = {'ticket': 'Create ticket', 'project': 'Create project', 'opportunity': 'Create opportunity',
           'requisition': 'Create requisition', 'approval': 'Ask customer to approve'}


class ConversionBase(FinanceTestBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        _setup_seed()  # ticket queues, statuses, priorities and types
        s = SystemSetting.get_settings()
        s.psa_portal_customer_approvals_enabled = True
        s.save()

    def setting(self, **kw):
        s = SystemSetting.get_settings()
        for k, v in kw.items():
            setattr(s, k, v)
        s.save()

    def item(self, **kw):
        kw.setdefault('title', 'Replace SRV-OLD')
        kw.setdefault('description', 'Windows Server 2012 R2 is out of support.')
        kw.setdefault('estimated_cost', Decimal('8400.00'))
        kw.setdefault('currency', 'EUR')
        kw.setdefault('priority', 'high')
        kw.setdefault('target_year', self.today.year + 1)
        kw.setdefault('target_quarter', 2)
        return self.make_item(**kw)

    def convert(self, kind, item, org=None):
        return self.client.post(self.url(f'roadmap_to_{kind}', org, item.pk))


class ConversionCreatesTargetTests(ConversionBase):

    def test_ticket(self):
        item = self.item(source_finding='end_of_support', source_asset=self.server)
        self.login(self.owner)
        self.assertEqual(self.client.get(self.url('roadmap_to_ticket', None, item.pk)).status_code, 405)
        self.assertFalse(Ticket.objects.exists())  # never without a POST
        self.assertEqual(self.convert('ticket', item).status_code, 302)
        item.refresh_from_db()
        t = item.ticket
        self.assertEqual((t.organization, t.subject, t.priority.code, t.status.slug, t.related_asset, t.created_by),
                         (self.org, 'Replace SRV-OLD', 'P2', 'new', self.server, self.owner))
        self.assertFalse(t.client_can_view)
        self.assertIsNotNone(t.resolution_due_at)  # Ticket.save sets SLA due dates
        self.assertIn(f'roadmap item #{item.pk}', t.description)
        self.assertIsNotNone(item.converted_to_ticket_at)
        self.assertEqual(list(t.c360_roadmap_items.all()), [item])

    def test_project(self):
        item = self.item(target_year=2027, target_quarter=3)
        self.login(self.owner)
        self.convert('project', item)
        item.refresh_from_db()
        p = item.project
        self.assertEqual((p.organization, p.client_org, p.name, p.status, p.owner, p.due_date, p.budget_amount),
                         (self.org, self.org, 'Replace SRV-OLD', 'planning', self.owner, date(2027, 9, 30),
                          Decimal('8400.00')))
        self.assertIn(f'roadmap item #{item.pk}', p.description)
        self.assertEqual(list(p.c360_roadmap_items.all()), [item])

    def test_opportunity(self):
        item = self.item(target_date=date(2027, 5, 15))
        self.login(self.owner)
        self.convert('opportunity', item)
        item.refresh_from_db()
        o = item.opportunity
        self.assertEqual((o.organization, o.client_org, o.name, o.stage, o.estimated_value, o.expected_close_date,
                          o.assigned_to),
                         (self.org, self.org, 'Replace SRV-OLD', 'discovery', Decimal('8400.00'), date(2027, 5, 15),
                          self.owner))
        self.assertEqual(list(o.c360_roadmap_items.all()), [item])

    def test_requisition(self):
        item = self.item()
        self.login(self.owner)
        self.convert('ticket', item)
        self.convert('requisition', item)
        item.refresh_from_db()
        pr = item.requisition
        self.assertTrue(pr.pr_number.startswith('PR-'))
        self.assertEqual((pr.organization, pr.client_org, pr.title, pr.status, pr.requested_by, pr.currency,
                          pr.subtotal, pr.source_ticket),
                         (self.org, self.org, 'Replace SRV-OLD', 'draft', self.owner, 'EUR', Decimal('8400.00'),
                          item.ticket))
        self.assertEqual(pr.line_items.count(), 1)
        self.assertEqual(list(pr.c360_roadmap_items.all()), [item])

    def test_approval(self):
        item = self.item()
        self.login(self.owner)
        self.convert('approval', item)
        item.refresh_from_db()
        a = item.approval
        self.assertEqual((a.organization, a.object_type, a.object_id, a.status, a.is_client_approval,
                          a.requested_by),
                         (self.org, 'customer360.TechnologyRoadmapItem', item.pk, 'pending', True, self.owner))
        self.assertIn('Estimated cost: €8,400.00', a.request_comment)
        self.assertEqual(list(a.c360_roadmap_items.all()), [item])

    def test_each_conversion_is_audited_and_shown(self):
        item = self.item()
        self.login(self.owner)
        for kind in KINDS:
            self.convert(kind, item)
        item.refresh_from_db()
        for kind in KINDS:
            target = getattr(item, kind)
            self.assertTrue(AuditLog.objects.filter(object_type='roadmap_item', object_id=item.pk,
                                                    extra_data__conversion=kind).exists(), kind)
            self.assertTrue(AuditLog.objects.filter(object_id=target.pk, action='create',
                                                    extra_data__roadmap_item_id=item.pk).exists(), kind)
        r = self.client.get(self.url('roadmap_detail', None, item.pk))
        self.assertContains(r, item.ticket.ticket_number)
        self.assertContains(r, item.requisition.pr_number)
        for href in (f'/psa/t/{item.ticket.ticket_number}/', f'/psa/projects/{item.project.pk}/',
                     f'/crm/opportunities/{item.opportunity.pk}/'):
            self.assertContains(r, href)
        for label in BUTTONS.values():
            self.assertNotContains(r, label)
        self.assertEqual(check_html(r.content.decode()), [])


class IdempotencyTests(ConversionBase):

    def test_second_conversion_links_to_the_existing_target(self):
        item = self.item()
        self.login(self.owner)
        for kind in KINDS:
            self.convert(kind, item)
            item.refresh_from_db()
            first = getattr(item, f'{kind}_id')
            self.assertEqual(self.convert(kind, item).status_code, 302)
            item.refresh_from_db()
            self.assertEqual(getattr(item, f'{kind}_id'), first, kind)
            self.assertEqual(MODELS[kind].objects.count(), 1, kind)

    def test_opportunity_link_selects_the_customer_first(self):
        # CRM pages show the selected customer's records only: with another
        # customer selected, a plain link would 404.
        from django.test import RequestFactory

        from customer360 import roadmap_conversions as conv
        item = self.item()
        self.login(self.owner)
        self.convert('opportunity', item)
        item.refresh_from_db()
        from django.urls import reverse
        plain = reverse('crm:opportunity_detail', args=[item.opportunity_id])
        req = RequestFactory().get('/')
        req.user = self.owner
        req.current_organization = self.org
        self.assertTrue(conv.links(req, item)['opportunity'].endswith(plain))
        req.current_organization = self.other
        link = conv.links(req, item)['opportunity']
        self.assertTrue(link.startswith(f'/accounts/switch/{self.org.pk}/?next='), link)
        self.login(self.owner, org=self.other)
        r = self.client.get(link)
        self.assertEqual((r.status_code, r['Location']), (302, plain))
        self.assertEqual(self.client.get(plain).status_code, 200)

    def test_archived_item_is_not_converted(self):
        item = self.item(archived=True)
        self.login(self.owner)
        for kind in KINDS:
            self.assertEqual(self.convert(kind, item).status_code, 302)
            self.assertFalse(MODELS[kind].objects.exists(), kind)


class PermissionTests(ConversionBase):

    def assert_refused(self, item, kinds, status):
        for kind in kinds:
            self.assertEqual(self.convert(kind, item).status_code, status, kind)
            self.assertFalse(MODELS[kind].objects.exists(), kind)

    def test_read_only_role_refused(self):
        item = self.item()
        self.login(self.reader)
        self.assert_refused(item, KINDS, 403)
        r = self.client.get(self.url('roadmap_detail', None, item.pk))
        for label in BUTTONS.values():
            self.assertNotContains(r, label)

    def test_target_module_or_setting_off_refused_and_no_button(self):
        item = self.item()
        self.setting(crm_enabled=False, projects_enabled=False, procurement_enabled=False,
                     psa_portal_customer_approvals_enabled=False)
        self.login(self.owner)
        self.assert_refused(item, ('project', 'opportunity', 'requisition', 'approval'), 403)
        r = self.client.get(self.url('roadmap_detail', None, item.pk))
        self.assertContains(r, BUTTONS['ticket'])
        for kind in ('project', 'opportunity', 'requisition', 'approval'):
            self.assertNotContains(r, BUTTONS[kind])

    def test_psa_off_refuses_psa_targets(self):
        item = self.item()
        self.setting(psa_enabled=False)
        self.login(self.owner)
        self.assert_refused(item, ('ticket', 'project', 'requisition', 'approval'), 403)
        self.assertEqual(self.convert('opportunity', item).status_code, 302)  # CRM does not need PSA

    def test_without_target_role_permission(self):
        from accounts.models import RoleTemplate
        tmpl = RoleTemplate.objects.create(name='C360 conv no targets', assets_view=True, assets_edit=True,
                                           tickets_create=False, crm_manage_pipeline=False,
                                           procurement_create_pr=False)
        user = User.objects.create_user('c360conv-limited', password='pw')
        from psa.tests._base import _make_msp_tech
        _make_msp_tech(user)
        user.profile.client_scope = 'selected'
        user.profile.save()
        user.profile.scope_organizations.add(self.org)
        Membership.objects.create(user=user, organization=self.org, role=Role.EDITOR, role_template=tmpl)
        item = self.item()
        self.login(user)
        self.assert_refused(item, ('ticket', 'opportunity', 'requisition'), 403)
        r = self.client.get(self.url('roadmap_detail', None, item.pk))
        for kind in ('ticket', 'opportunity', 'requisition'):
            self.assertNotContains(r, BUTTONS[kind])

    def test_other_customer_is_404(self):
        item = self.item(org=self.other)
        self.login(self.owner)
        self.assert_refused(item, KINDS, 404)  # outside this user's reach
        for kind in KINDS:  # another customer's item through this customer's URL
            self.assertEqual(self.client.post(self.url(f'roadmap_to_{kind}', self.org, item.pk)).status_code, 404)
        self.assertEqual(TechnologyRoadmapItem.objects.get(pk=item.pk).ticket_id, None)

    def test_customer_user_is_404(self):
        item = self.item()
        customer = User.objects.create_user('c360conv-cust', password='pw')
        Membership.objects.create(user=customer, organization=self.org, role=Role.OWNER)
        self.login(customer)
        self.assert_refused(item, KINDS, 404)


class CustomerDecisionTests(ConversionBase):

    def portal_decide(self, item, decision):
        from psa.models import ClientPSASettings
        ClientPSASettings.objects.update_or_create(organization=self.org, defaults={'portal_enabled': True})
        approver = User.objects.create_user(f'c360conv-ap-{decision}', password='pw')
        m = Membership.objects.create(user=approver, organization=self.org, role=Role.READONLY, is_org_admin=True)
        from psa.tests._base import grant_portal
        grant_portal(m, 'customer_request_approver')  # 51.79: approving is an explicit grant
        c = Client()
        c.force_login(approver)
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        listing = c.get('/portal/approvals/')
        self.assertContains(listing, 'Technology roadmap: Replace SRV-OLD')
        c.post(f'/portal/approvals/{item.approval_id}/decide/', {'decision': decision})
        item.refresh_from_db()
        item.approval.refresh_from_db()
        return approver

    def test_customer_approval_moves_a_proposed_item_to_approved(self):
        item = self.item()
        self.login(self.owner)
        self.convert('approval', item)
        item.refresh_from_db()
        approver = self.portal_decide(item, 'approve')
        self.assertEqual((item.approval.status, item.approval.decided_by, item.status),
                         ('approved', approver, TechnologyRoadmapItem.STATUS_APPROVED))
        self.assertTrue(AuditLog.objects.filter(object_type='roadmap_item', object_id=item.pk,
                                                extra_data__customer_decision='approved').exists())

    def test_customer_denial_declines_the_item(self):
        item = self.item()
        self.login(self.owner)
        self.convert('approval', item)
        item.refresh_from_db()
        self.portal_decide(item, 'deny')
        self.assertEqual((item.approval.status, item.status), ('denied', TechnologyRoadmapItem.STATUS_DECLINED))

    def test_after_a_denial_the_customer_can_be_asked_again(self):
        item = self.item()
        self.login(self.owner)
        self.convert('approval', item)
        item.refresh_from_db()
        first = item.approval
        self.portal_decide(item, 'deny')
        self.login(self.owner)
        page = self.client.get(self.url('roadmap_detail', None, item.pk))
        self.assertContains(page, 'Ask customer again')
        self.convert('approval', item)
        item.refresh_from_db()
        self.assertNotEqual(item.approval_id, first.pk)
        self.assertEqual((item.approval.status, item.status), ('pending', TechnologyRoadmapItem.STATUS_PROPOSED))
        first.refresh_from_db()
        self.assertEqual(first.status, 'denied')  # the earlier request stays in the history
        self.portal_decide(item, 'approve')
        self.assertEqual(item.status, TechnologyRoadmapItem.STATUS_APPROVED)

    def test_a_pending_approval_is_not_asked_again(self):
        item = self.item()
        self.login(self.owner)
        self.convert('approval', item)
        self.convert('approval', item)
        self.assertEqual(PSAApproval.objects.filter(object_id=item.pk,
                                                    object_type='customer360.TechnologyRoadmapItem').count(), 1)
        self.assertNotContains(self.client.get(self.url('roadmap_detail', None, item.pk)), 'Ask customer')

    def test_staff_cannot_decide_it(self):
        item = self.item()
        self.login(self.owner)
        self.convert('approval', item)
        item.refresh_from_db()
        self.client.post(f'/psa/approvals/{item.approval_id}/decide/', {'decision': 'approve'})
        item.approval.refresh_from_db()
        self.assertEqual(item.approval.status, 'pending')


class OriginLinkTests(ConversionBase):
    """116.20: the pages of a converted item's targets link back to it."""

    def test_target_pages_link_back_to_the_roadmap_item(self):
        from django.urls import reverse
        item = self.item()
        self.login(self.owner)
        for kind in ('ticket', 'project', 'opportunity', 'requisition', 'quote'):
            self.assertEqual(self.convert(kind, item).status_code, 302, kind)
        item.refresh_from_db()
        back = self.url('roadmap_detail', None, item.pk)
        pages = {
            'ticket': reverse('psa:ticket_detail', args=[item.ticket.ticket_number]),
            'project': reverse('psa:project_detail', args=[item.project_id]),
            'opportunity': reverse('crm:opportunity_detail', args=[item.opportunity_id]),
            'requisition': reverse('psa:requisition_detail', args=[item.requisition_id]),
            'quote': reverse('psa:quote_detail', args=[item.quote_id]),
        }
        for kind, path in pages.items():
            r = self.client.get(path)
            self.assertEqual(r.status_code, 200, kind)
            self.assertContains(r, 'From the technology roadmap', msg_prefix=kind)
            self.assertContains(r, f'href="{back}"', msg_prefix=kind)

    def test_no_link_for_archived_items_or_viewers_outside_customer_360(self):
        from django.test import RequestFactory

        from customer360.templatetags.customer360_roadmap import origin_links
        item = self.item()
        self.login(self.owner)
        self.convert('ticket', item)
        item.refresh_from_db()
        def req(user):  # a new request each time: access checks are memoized per request
            r = RequestFactory().get('/')
            r.user = user
            return r
        self.assertEqual(len(origin_links(req(self.owner), item.ticket)), 1)
        customer = User.objects.create_user('c360orig-cust', password='pw')
        Membership.objects.create(user=customer, organization=self.org, role=Role.OWNER)
        self.assertEqual(origin_links(req(customer), item.ticket), [])
        TechnologyRoadmapItem.objects.filter(pk=item.pk).update(archived=True)
        self.assertEqual(origin_links(req(self.owner), Ticket.objects.get(pk=item.ticket_id)), [])


class ConversionPageBudgetTests(ConversionBase):

    def count(self, url):
        self.client.get(url)
        counts = []
        for _ in range(2):
            with CaptureQueriesContext(connection) as ctx:
                r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
            counts.append(len(ctx.captured_queries))
        return min(counts)

    def test_detail_does_not_grow_with_conversions(self):
        self.login(self.owner, self.org)
        plain = self.item(title='Plain')
        converted = self.item()
        for kind in KINDS:
            self.convert(kind, converted)
        before = self.count(self.url('roadmap_detail', None, plain.pk))
        after = self.count(self.url('roadmap_detail', None, converted.pk))
        self.assertLessEqual(after, before)
        list_url = self.url('roadmap_list')
        base = self.count(list_url)
        for n in range(4):
            extra = self.item(title=f'Extra {n}')
            for kind in KINDS:
                self.convert(kind, extra)
        self.assertEqual(self.count(list_url), base)
