"""Office editor in the customer portal (62.6): portal/office_views.py.

No real editor runs: office.tests.FakeProvider stands in, as in office/tests.py.
"""
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings
from django.urls import reverse

from accounts.models import Membership, Role
from core.models import SystemSetting
from core.portal_surface import PORTAL, SHARED, classify_path
from office import creation, policy, sessions, targets
from office.models import EditSession, OrganizationOfficePolicy
from office.tests import OfficeTestBase, blank
from psa.tests._base import TEST_MIDDLEWARE, _setup_seed


def _login(user):
    c = Client()
    c.force_login(user)
    s = c.session
    s['2fa_prompted'] = True
    s.save()
    return c


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PortalOfficeTests(OfficeTestBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from psa.models import ClientPSASettings, Queue, Ticket, TicketPriority, TicketStatus, TicketType
        _setup_seed()
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.save()
        for o in (cls.org, cls.other_org):
            ClientPSASettings.objects.create(organization=o, portal_enabled=True, enabled=True)
        cls.pat = User.objects.create_user('po-pat', 'pat@a.test', 'pw')
        cls.sam = User.objects.create_user('po-sam', 'sam@a.test', 'pw')
        cls.olga = User.objects.create_user('po-olga', 'olga@b.test', 'pw')
        for u, o in ((cls.pat, cls.org), (cls.sam, cls.org), (cls.olga, cls.other_org)):
            Membership.objects.create(user=u, organization=o, role=Role.READONLY, is_active=True)
        base = dict(queue=Queue.objects.filter(is_active=True).first(),
                    priority=TicketPriority.objects.first(),
                    ticket_type=TicketType.objects.filter(is_active=True).first(),
                    status=TicketStatus.objects.get(slug='new'),
                    visibility='client', client_can_view=True, source='portal')
        cls.ticket = Ticket.objects.create(organization=cls.org, subject='Budget', created_by=cls.pat,
                                           **base)

    def setUp(self):
        super().setUp()
        self.make_instance()
        self.use_fake_provider()
        # Files are written here, under OfficeTestBase's temporary MEDIA_ROOT.
        from psa.models import TicketAttachment

        def att(uploaded_by, name='Budget.docx', **kw):
            data = blank('docx')
            return TicketAttachment.objects.create(
                ticket=self.ticket, uploaded_by=uploaded_by, filename=name,
                file=SimpleUploadedFile(name, data), size_bytes=len(data),
                content_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                **kw)
        self.own = att(self.pat)
        self.staffs = att(self.su, name='Quote.docx')
        self.internal = att(self.pat, name='Internal.docx', is_internal=True)

    def set_access(self, value, org=None):
        OrganizationOfficePolicy.objects.update_or_create(organization=org or self.org,
                                                          defaults={'portal_access': value})

    def open(self, client, att, mode='view'):
        resp = client.post(reverse('portal:office_open', args=[att.pk]), {'mode': mode})
        if resp.status_code == 302 and '/files/edit/' not in resp['Location']:
            from django.contrib.messages import get_messages
            self.last_messages = [str(m) for m in get_messages(resp.wsgi_request)]
        return resp

    # -- rules ---------------------------------------------------------------

    def test_off_by_default(self):
        c = _login(self.pat)
        page = c.get(reverse('portal:ticket_detail', args=[self.ticket.ticket_number]))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'data-office-open')
        self.assertEqual(self.open(c, self.own).status_code, 404)
        self.assertFalse(EditSession.objects.exists())

    def test_view_opens_read_only_in_the_portal_editor(self):
        self.set_access('view')
        c = _login(self.pat)
        page = c.get(reverse('portal:ticket_detail', args=[self.ticket.ticket_number]))
        self.assertContains(page, 'data-office-open="view"')
        self.assertNotContains(page, 'data-office-open="edit"')
        self.assertNotContains(page, 'onclick')
        self.assertEqual(self.open(c, self.own, 'edit').status_code, 404)
        resp = self.open(c, self.own)
        self.assertEqual(resp.status_code, 302, getattr(self, 'last_messages', None))
        self.assertIn('/files/edit/', resp['Location'], getattr(self, 'last_messages', None))
        session = EditSession.objects.get()
        self.assertEqual((session.mode, session.user_id), ('view', self.pat.pk))
        self.assertRedirects(resp, reverse('portal:office_editor', args=[session.pk]),
                             fetch_redirect_response=False)
        editor = c.get(resp['Location'])
        self.assertEqual(editor.status_code, 200)
        self.assertContains(editor, 'Read-only')
        self.assertContains(editor, reverse('portal:ticket_detail', args=[self.ticket.ticket_number]))
        self.assertNotContains(editor, '/office/f/')   # no staff page links
        self.assertContains(editor, reverse('portal:office_close', args=[session.pk]))

    def test_edit_own_file_on_an_open_ticket_only(self):
        self.set_access('edit_own')
        c = _login(self.pat)
        page = c.get(reverse('portal:ticket_detail', args=[self.ticket.ticket_number]))
        self.assertContains(page, 'data-office-open="edit"')
        self.assertEqual(self.open(c, self.staffs, 'edit').status_code, 404)   # not theirs
        self.assertEqual(self.open(c, self.staffs).status_code, 302)           # but viewable
        resp = self.open(c, self.own, 'edit')
        self.assertEqual(resp.status_code, 302)
        session = EditSession.objects.get(mode='edit')
        self.assertTrue(sessions.still_allowed(session))
        # Customers never add new files to a ticket from the editor.
        self.assertFalse(creation.can_copy(targets.TicketAttachmentTarget(self.own), self.pat))
        # The setting narrowed: the session no longer passes the save check.
        self.set_access('view')
        self.assertFalse(sessions.still_allowed(session))
        # A closed ticket is read-only again.
        self.set_access('edit_own')
        from psa.models import TicketStatus
        closed = TicketStatus.objects.filter(is_terminal=True).first()
        if closed is not None:
            type(self.ticket).objects.filter(pk=self.ticket.pk).update(status=closed)
            self.assertFalse(targets.TicketAttachmentTarget(
                type(self.own).objects.get(pk=self.own.pk)).can_edit(self.pat))

    def test_internal_other_users_and_other_customers_get_404(self):
        self.set_access('edit_own')
        self.set_access('edit_own', self.other_org)
        c = _login(self.pat)
        self.assertEqual(self.open(c, self.internal).status_code, 404)
        olga = _login(self.olga)
        self.assertEqual(self.open(olga, self.own).status_code, 404)
        # Another user's open session is not theirs to see or close.
        self.open(c, self.own, 'edit')
        session = EditSession.objects.get()
        self.assertEqual(olga.get(reverse('portal:office_editor', args=[session.pk])).status_code,
                         404)
        self.assertEqual(olga.post(reverse('portal:office_close', args=[session.pk])).status_code,
                         404)
        self.assertEqual(olga.get(reverse('office:editor_status', args=[session.pk])).status_code,
                         404)
        sam = _login(self.sam)
        self.assertEqual(self.open(sam, self.own, 'edit').status_code, 404)

    def test_session_helpers_and_close_stay_on_the_portal(self):
        self.set_access('view')
        c = _login(self.pat)
        self.open(c, self.own)
        session = EditSession.objects.get()
        self.assertEqual(classify_path(reverse('portal:office_editor', args=[session.pk])), PORTAL)
        status_url = reverse('office:editor_status', args=[session.pk])
        self.assertEqual(classify_path(status_url), SHARED)
        resp = c.get(status_url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['mode'], 'view')
        # Staff pages still send the customer back to the portal.
        staff = c.get(reverse('office:target_detail', args=['tkt', self.own.pk]))
        self.assertEqual(staff.status_code, 302)
        self.assertIn('/portal/', staff['Location'])
        resp = c.post(reverse('portal:office_close', args=[session.pk]))
        self.assertRedirects(resp, reverse('portal:ticket_detail', args=[self.ticket.ticket_number]),
                             fetch_redirect_response=False)

    def test_portal_access_off_ends_customer_sessions(self):
        self.set_access('view')
        c = _login(self.pat)
        self.open(c, self.own)
        self.client.force_login(self.su)   # MSP side; customer owners stay on the portal
        s = self.client.session
        s['current_organization_id'] = self.org.pk
        s.save()
        self.client.post(reverse('office:org_policy'), {'office_enabled': 'on',
                                                        'portal_access': 'off'})
        self.assertEqual(policy.portal_access(self.org), 'off')
        self.assertFalse(EditSession.objects.filter(state__in=EditSession.LIVE_STATES).exists())

    def test_staff_rules_unchanged(self):
        staff_target = targets.TicketAttachmentTarget(self.own)
        self.assertTrue(staff_target.can_edit(self.su))
        self.assertFalse(policy.portal_may_open(self.pat, staff_target))   # off by default
