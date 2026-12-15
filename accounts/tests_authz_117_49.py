"""117.4 / 117.41 / 117.49: record checks found by reviewing the record-id URLs
the authorization inventory could not recognise, and record scope on
diagrams and Office file targets.

Every test proves another customer's record (or a record outside a member's
own-records scope) is refused, and that the legitimate holder still gets in.
"""
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, UserType
from accounts.tests_authz_explicit_grants import PW, member, role, staff
from accounts.tests_roles_access import TEST_MIDDLEWARE
from core.models import Organization

User = get_user_model()


def _client(user, org=None):
    c = Client()
    c.force_login(user)
    s = c.session
    if org is not None:
        s['current_organization_id'] = org.pk
    s['2fa_prompted'] = True
    s.save()
    return c


class _Orgs(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.a = Organization.objects.create(name='E1 Cust A', slug='e1-a')
        cls.b = Organization.objects.create(name='E1 Cust B', slug='e1-b')
        cls.root = User.objects.create_superuser('e1_root', 'e1root@example.com', PW)


# --------------------------------------------------------------------------- diagrams (117.4 / 117.41)

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DiagramRecordScopeTests(_Orgs):
    KEYS = ('docs_view', 'docs_create', 'docs_edit', 'docs_delete')

    def setUp(self):
        from docs.models import Diagram
        rt = role('E1 diagrams', *self.KEYS)
        self.own = User.objects.create_user('e1_dg_own', 'dgown@example.com', PW)
        Membership.objects.create(user=self.own, organization=self.a, role='editor', role_template=rt,
                                  is_active=True, record_scope='own')
        self.full = User.objects.create_user('e1_dg_full', 'dgfull@example.com', PW)
        Membership.objects.create(user=self.full, organization=self.a, role='editor', role_template=rt,
                                  is_active=True)
        self.mine = Diagram.objects.create(organization=self.a, title='e1-dg-mine', slug='e1-dg-mine',
                                           diagram_xml='<x/>', created_by=self.own)
        self.other = Diagram.objects.create(organization=self.a, title='e1-dg-other', slug='e1-dg-other',
                                            diagram_xml='<x/>', created_by=self.full)
        self.foreign = Diagram.objects.create(organization=self.b, title='e1-dg-foreign', slug='e1-dg-foreign',
                                              diagram_xml='<x/>', created_by=self.root)

    def test_list_shows_own_records_only(self):
        r = _client(self.own, self.a).get(reverse('docs:diagram_list'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'e1-dg-mine')
        self.assertNotContains(r, 'e1-dg-other')
        self.assertNotContains(r, 'e1-dg-foreign')
        r = _client(self.full, self.a).get(reverse('docs:diagram_list'))
        self.assertContains(r, 'e1-dg-other')
        self.assertNotContains(r, 'e1-dg-foreign')

    def test_detail_matches_the_list(self):
        c = _client(self.own, self.a)
        self.assertEqual(c.get(reverse('docs:diagram_detail', args=[self.mine.slug])).status_code, 200)
        self.assertEqual(c.get(reverse('docs:diagram_detail', args=[self.other.slug])).status_code, 404)
        self.assertEqual(c.get(reverse('docs:diagram_detail', args=[self.foreign.slug])).status_code, 404)

    def test_edit_save_delete_on_own_records_only(self):
        c = _client(self.own, self.a)
        self.assertEqual(c.get(reverse('docs:diagram_edit', args=[self.mine.slug])).status_code, 200)
        self.assertIn(c.get(reverse('docs:diagram_edit', args=[self.other.slug])).status_code, (403, 404))
        self.assertEqual(c.get(reverse('docs:diagram_edit', args=[self.foreign.slug])).status_code, 404)
        r = c.post(reverse('docs:diagram_save', args=[self.other.pk]), '{"diagram_xml": "<y/>"}',
                   content_type='application/json')
        self.assertIn(r.status_code, (403, 404))
        r = c.post(reverse('docs:diagram_save', args=[self.foreign.pk]), '{"diagram_xml": "<y/>"}',
                   content_type='application/json')
        self.assertEqual(r.status_code, 404)
        r = c.post(reverse('docs:diagram_save', args=[self.mine.pk]), '{"diagram_xml": "<y/>"}',
                   content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content[:300])
        self.assertIn(c.post(reverse('docs:diagram_delete', args=[self.other.slug])).status_code, (403, 404))
        self.assertEqual(c.post(reverse('docs:diagram_delete', args=[self.foreign.slug])).status_code, 404)
        self.other.refresh_from_db()
        self.assertEqual(self.other.diagram_xml, '<x/>')
        self.assertEqual(c.post(reverse('docs:diagram_delete', args=[self.mine.slug])).status_code, 302)

    def test_full_member_keeps_every_record(self):
        c = _client(self.full, self.a)
        self.assertEqual(c.get(reverse('docs:diagram_edit', args=[self.mine.slug])).status_code, 200)
        self.assertEqual(c.get(reverse('docs:diagram_detail', args=[self.foreign.slug])).status_code, 404)

    def test_stored_export_follows_the_list(self):
        from core.media_views import _diagram
        self.assertTrue(_diagram(self.own, self.mine))
        self.assertFalse(_diagram(self.own, self.other))
        self.assertFalse(_diagram(self.own, self.foreign))
        self.assertTrue(_diagram(self.full, self.other))


# --------------------------------------------------------------------------- Office targets (117.41)

class OfficeTargetRecordScopeTests(_Orgs):
    KEYS = ('assets_view', 'docs_view', 'docs_create', 'files_view', 'files_upload', 'org_manage_settings')

    def setUp(self):
        from assets.models import Asset
        from files.models import Attachment
        from office.models import OfficeFile
        rt = role('E1 office', *self.KEYS)
        self.own = User.objects.create_user('e1_of_own', 'ofown@example.com', PW)
        Membership.objects.create(user=self.own, organization=self.a, role='editor', role_template=rt,
                                  is_active=True, record_scope='own')
        self.full = User.objects.create_user('e1_of_full', 'offull@example.com', PW)
        Membership.objects.create(user=self.full, organization=self.a, role='editor', role_template=rt,
                                  is_active=True)
        self.asset_mine = Asset.objects.create(organization=self.a, name='e1-of-mine', asset_type='server',
                                               created_by=self.own)
        self.asset_other = Asset.objects.create(organization=self.a, name='e1-of-other', asset_type='server',
                                                created_by=self.full)
        self.asset_b = Asset.objects.create(organization=self.b, name='e1-of-b', asset_type='server')

        def att(asset, org):
            return Attachment.objects.create(organization=org, entity_type='asset', entity_id=asset.pk,
                                             file='', original_filename='f.docx', file_size=0,
                                             content_type='application/octet-stream', uploaded_by=self.root)
        self.att_mine, self.att_other = att(self.asset_mine, self.a), att(self.asset_other, self.a)
        self.att_b = att(self.asset_b, self.b)
        self.of_mine = OfficeFile.objects.create(purpose='template', organization=self.a, name='e1-mine.docx', created_by=self.own)
        self.of_other = OfficeFile.objects.create(purpose='template', organization=self.a, name='e1-other.docx', created_by=self.full)
        self.of_b = OfficeFile.objects.create(purpose='template', organization=self.b, name='e1-b.docx', created_by=self.root)

    def test_attachment_edit_on_reachable_records_only(self):
        from office.targets import AttachmentTarget
        self.assertTrue(AttachmentTarget(self.att_mine).can_edit(self.own))
        self.assertFalse(AttachmentTarget(self.att_other).can_edit(self.own))
        self.assertFalse(AttachmentTarget(self.att_b).can_edit(self.own))
        self.assertTrue(AttachmentTarget(self.att_other).can_edit(self.full))
        self.assertFalse(AttachmentTarget(self.att_b).can_edit(self.full))

    def test_new_attachment_on_reachable_records_only(self):
        from office import creation
        self.assertTrue(creation.can_create_attachment(self.own, self.a, 'asset', self.asset_mine.pk))
        self.assertFalse(creation.can_create_attachment(self.own, self.a, 'asset', self.asset_other.pk))
        self.assertFalse(creation.can_create_attachment(self.own, self.b, 'asset', self.asset_b.pk))
        self.assertTrue(creation.can_create_attachment(self.full, self.a, 'asset', self.asset_other.pk))
        self.assertTrue(creation.can_create_document(self.own, self.a))
        self.assertFalse(creation.can_create_document(self.own, self.b))

    def test_office_file_view_and_edit(self):
        from office.targets import OfficeFileTarget
        self.assertTrue(OfficeFileTarget(self.of_mine).can_view(self.own))
        self.assertTrue(OfficeFileTarget(self.of_mine).can_edit(self.own))
        self.assertFalse(OfficeFileTarget(self.of_other).can_view(self.own))
        self.assertFalse(OfficeFileTarget(self.of_other).can_edit(self.own))
        self.assertFalse(OfficeFileTarget(self.of_b).can_view(self.own))
        self.assertTrue(OfficeFileTarget(self.of_other).can_edit(self.full))
        self.assertFalse(OfficeFileTarget(self.of_b).can_view(self.full))


# --------------------------------------------------------------------------- stored files (117.4 / 117.49)

class MediaRuleScopeTests(_Orgs):
    """Location images, expense receipts and customer logos no longer open for
    any MSP staff member: only within the technician's reach."""

    def setUp(self):
        from locations.models import Location
        self.viewer = role('E1 media', 'assets_view', 'tickets_view')
        self.tech = staff('e1_media_tech')
        member(self.tech, self.a, self.viewer)
        self.loc_a = Location.objects.create(organization=self.a, name='E1 Site A')
        self.loc_b = Location.objects.create(organization=self.b, name='E1 Site B')

    def test_location_images(self):
        from core.media_views import _location
        self.assertTrue(_location(self.tech, self.loc_a))
        self.assertFalse(_location(self.tech, self.loc_b))
        self.loc_b.associated_organizations.add(self.a)
        self.assertTrue(_location(self.tech, self.loc_b))
        self.assertTrue(_location(self.root, self.loc_b))

    def test_customer_logo(self):
        from core.media_views import _organization_logo
        self.assertTrue(_organization_logo(self.tech, self.a))
        self.assertFalse(_organization_logo(self.tech, self.b))
        self.assertTrue(_organization_logo(self.root, self.b))

    def test_expense_receipt(self):
        from core.media_views import _ticket_expense_receipt
        from psa.models import TicketExpense
        from psa.tests._base import _setup_seed
        _setup_seed()
        t_a, t_b = _ticket(self.a), _ticket(self.b)
        e_a = TicketExpense.objects.create(ticket=t_a, user=self.root, amount='1.00', description='a',
                                          incurred_on=timezone.now().date())
        e_b = TicketExpense.objects.create(ticket=t_b, user=self.root, amount='1.00', description='b',
                                          incurred_on=timezone.now().date())
        self.assertTrue(_ticket_expense_receipt(self.tech, e_a))
        self.assertFalse(_ticket_expense_receipt(self.tech, e_b))
        self.assertTrue(_ticket_expense_receipt(self.root, e_b))


def _ticket(org, subject='E1 ticket'):
    from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
    return Ticket.objects.create(
        organization=org, subject=subject, queue=Queue.objects.first(),
        priority=TicketPriority.objects.first(), ticket_type=TicketType.objects.first(),
        status=TicketStatus.objects.filter(is_terminal=False).first())


# --------------------------------------------------------------------------- PSA records (117.49)

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PsaRecordReviewTests(_Orgs):
    def setUp(self):
        from psa.tests._base import _enable_psa_for, _enable_psa_global, _setup_seed
        _setup_seed()
        _enable_psa_global()
        _enable_psa_for(self.a)
        _enable_psa_for(self.b)
        self.rt = role('E1 psa', 'tickets_view', 'tickets_edit', 'tickets_create', 'files_upload')
        self.tech = staff('e1_psa_tech')
        Membership.objects.create(user=self.tech, organization=self.a, role='editor', role_template=self.rt,
                                  is_active=True)  # editor: passes @require_write, so the record check decides
        self.t_a, self.t_b = _ticket(self.a, 'E1 A ticket'), _ticket(self.b, 'E1 B ticket')

    def _entry(self, ticket):
        from psa.models import TicketTimeEntry
        return TicketTimeEntry.objects.create(ticket=ticket, user=self.root, started_at=timezone.now())

    def test_time_entry_history_needs_the_ticket(self):
        c = _client(self.tech, self.a)
        self.assertEqual(c.get(reverse('psa:time_entry_history', args=[self._entry(self.t_a).pk])).status_code, 200)
        self.assertEqual(c.get(reverse('psa:time_entry_history', args=[self._entry(self.t_b).pk])).status_code, 404)

    def test_deleted_entry_trail_needs_every_customer(self):
        from psa.models import TimeEntryAuditEvent
        ev = TimeEntryAuditEvent.objects.create(entry=None, entry_ref=987654, action='submitted', actor=self.root)
        self.assertEqual(_client(self.tech, self.a).get(
            reverse('psa:time_entry_history', args=[ev.entry_ref])).status_code, 404)
        self.assertEqual(_client(self.root).get(
            reverse('psa:time_entry_history', args=[ev.entry_ref])).status_code, 200)

    def _no_customer_tech(self):
        """A client-scoped technician with no reachable customer: no customer
        is selected and there is no Global View."""
        u = staff('e1_psa_nobody', global_role=self.rt, client_scope='selected')
        return u

    def test_project_tasks_without_a_selected_customer(self):
        from psa.models import Project, ProjectTask
        project = Project.objects.create(organization=self.b, name='E1 B project', client_org=self.b)
        task = ProjectTask.objects.create(project=project, title='E1 B task')
        other = ProjectTask.objects.create(project=project, title='E1 B task 2')
        c = _client(self._no_customer_tech())
        self.assertEqual(c.post(reverse('psa:project_task_reschedule', args=[task.pk]),
                                {'start_date': '2027-01-01'}).status_code, 404)
        self.assertEqual(c.post(reverse('psa:project_task_dependency', args=[task.pk]),
                                {'depends_on': other.pk}).status_code, 404)
        # Delete also passes @require_write first (403 without a customer).
        self.assertIn(c.post(reverse('psa:project_task_delete', args=[task.pk])).status_code, (403, 404))
        self.assertTrue(ProjectTask.objects.filter(pk=task.pk).exists())
        # A member of customer A with A selected still cannot reach B's task.
        self.assertEqual(_client(self.tech, self.a).post(
            reverse('psa:project_task_delete', args=[task.pk])).status_code, 404)
        self.assertTrue(ProjectTask.objects.filter(pk=task.pk).exists())

    def test_kb_unlink_without_a_selected_customer(self):
        from docs.models import Document
        from psa.models import TicketKBLink
        art = Document.objects.create(organization=self.a, title='E1 KB', slug='e1-kb', body='x',
                                      is_global=True, is_published=True)
        link = TicketKBLink.objects.create(ticket=self.t_b, article=art, linked_by=self.root)
        r = _client(self._no_customer_tech()).post(
            reverse('psa:ticket_kb_unlink', args=[self.t_b.ticket_number, link.pk]))
        self.assertIn(r.status_code, (403, 404))  # @require_write may refuse first
        r = _client(self.tech, self.a).post(reverse('psa:ticket_kb_unlink', args=[self.t_b.ticket_number, link.pk]))
        self.assertEqual(r.status_code, 404)
        self.assertTrue(TicketKBLink.objects.filter(pk=link.pk).exists())

    def test_saved_template_keeps_only_global_kb_links(self):
        from docs.models import Document
        from psa.models import TicketChecklistItem
        from service_intelligence.workflows import template_from_ticket
        private = Document.objects.create(organization=self.a, title='E1 private', slug='e1-private', body='x',
                                          is_published=True)
        shared = Document.objects.create(organization=self.a, title='E1 shared', slug='e1-shared', body='x',
                                         is_global=True, is_published=True)
        TicketChecklistItem.objects.create(ticket=self.t_a, label='one', kb_article=private)
        TicketChecklistItem.objects.create(ticket=self.t_a, label='two', kb_article=shared)
        tpl = template_from_ticket(self.t_a, user=self.root, name='E1 tpl')
        links = dict(tpl.steps.values_list('title', 'kb_article_id'))
        self.assertIsNone(links['one'])
        self.assertEqual(links['two'], shared.pk)


# --------------------------------------------------------------------------- onboarding (117.49)

class OnboardingSessionCustomerTests(_Orgs):
    def setUp(self):
        from onboarding.models import OnboardingSession as S
        rt = role('E1 onboarding', 'manage_customer_onboarding')
        self.tenant = Organization.objects.create(name='E1 MSP', slug='e1-msp',
                                                  organization_type=Organization.TYPE_INTERNAL)
        self.tech = staff('e1_ob_tech')
        member(self.tech, self.tenant, rt)
        self.foreign = S.objects.create(organization=self.tenant, client=self.b, kind=S.ADD_USERS)
        self.unbound = S.objects.create(organization=self.tenant, client=None, kind=S.NEW_CUSTOMER)

    def test_session_for_another_customer_is_refused(self):
        from django.http import Http404
        from onboarding import access
        self.assertFalse(access.can_open(self.tech, self.foreign))
        self.assertFalse(access.sessions_for(self.tech).filter(pk=self.foreign.pk).exists())
        with self.assertRaises(Http404):
            access.session_for_user(self.tech, self.foreign.pk)
        # A session not yet about a customer stays with its organization.
        self.assertTrue(access.can_open(self.tech, self.unbound))
        self.assertEqual(access.session_for_user(self.tech, self.unbound.pk), self.unbound)
        self.assertTrue(access.can_open(self.root, self.foreign))

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_http_is_a_404(self):
        c = _client(self.tech, self.tenant)
        self.assertEqual(c.get(reverse('onboarding:session', args=[self.foreign.pk])).status_code, 404)
        self.assertEqual(c.post(reverse('onboarding:cancel', args=[self.foreign.pk])).status_code, 404)


# --------------------------------------------------------------------------- customer groups (117.49)

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CustomerGroupReachTests(_Orgs):
    def setUp(self):
        from docs.models import CustomerGroup
        rt = role('E1 kb', 'kb_edit_articles', 'docs_view')
        self.scoped = staff('e1_cg_scoped', global_role=rt, client_scope='selected')
        self.scoped.profile.scope_organizations.set([self.a])
        self.everyone = staff('e1_cg_all', global_role=rt)
        self.group = CustomerGroup.objects.create(name='E1 group')
        self.group.organizations.set([self.a, self.b])

    def test_scoped_technician_cannot_manage_groups(self):
        c = _client(self.scoped, self.a)
        self.assertEqual(c.get(reverse('docs:customer_group_edit', args=[self.group.pk])).status_code, 403)
        self.assertEqual(c.post(reverse('docs:customer_group_delete', args=[self.group.pk])).status_code, 403)
        self.assertTrue(type(self.group).objects.filter(pk=self.group.pk).exists())

    def test_every_customer_reach_manages_groups(self):
        c = _client(self.everyone, self.a)
        self.assertEqual(c.get(reverse('docs:customer_group_edit', args=[self.group.pk])).status_code, 200)
