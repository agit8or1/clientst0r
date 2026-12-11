"""
117.40: the Django admin-site flag (`is_staff`) no longer makes an account MSP
staff for internal content (internal notes, internal attachments,
internal-only documentation); only superusers and User Type Staff are.

117.42: the PSA quote, invoice and contract forms admit MSP staff by the
form's own permission (quotes_edit, billing_send_invoices) instead of the
generic create-permission gate of `@require_write`.
"""
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role, RoleTemplate
from core.models import Organization
from psa.models import (
    Contract, Queue, Ticket, TicketAttachment, TicketComment, TicketPriority, TicketStatus, TicketType,
)
from psa.tests._base import (
    TEST_MIDDLEWARE, _enable_psa_for, _enable_psa_global, _make_msp_tech, _setup_seed,
)


def _role(name, *keys, audience='internal'):
    role = RoleTemplate(name=name, organization=None, audience=audience)
    for f in RoleTemplate.permission_field_names():
        setattr(role, f, f in keys)
    role.save()
    return role


def _login(client, user, org=None):
    client.force_login(user)
    s = client.session
    s['2fa_prompted'] = True
    if org is not None:
        s['current_organization_id'] = org.pk
    s.save()


class DjangoStaffFlagIsNotMspStaffTests(TestCase):
    """117.40"""

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        cls.org = Organization.objects.create(name='Flag Co', slug='flag-co')
        cls.ticket = Ticket.objects.create(
            organization=cls.org, subject='Shared', client_can_view=True,
            queue=Queue.objects.first(), priority=TicketPriority.objects.first(),
            ticket_type=TicketType.objects.first(), status=TicketStatus.objects.filter(slug='new').first())
        TicketComment.objects.create(ticket=cls.ticket, body='Public reply')
        cls.internal_note = TicketComment.objects.create(ticket=cls.ticket, body='Internal', is_internal=True)
        cls.internal_att = TicketAttachment.objects.create(
            ticket=cls.ticket, is_internal=True, file=SimpleUploadedFile('secret.txt', b'x'))
        # Django admin-site flag only, with an Admin membership (the simple
        # Admin role carries tickets_view_internal).
        cls.flag_only = User.objects.create_user('flag-only', password='pw', is_staff=True)
        Membership.objects.create(user=cls.flag_only, organization=cls.org, role=Role.ADMIN, is_active=True)
        # User Type Staff with the same membership.
        cls.tech = _make_msp_tech(User.objects.create_user('flag-tech', password='pw'), explicit_role=False)
        Membership.objects.create(user=cls.tech, organization=cls.org, role=Role.ADMIN, is_active=True)
        cls.superuser = User.objects.create_superuser('flag-su', 'su@x.test', 'pw')

    def test_classification(self):
        from psa.visibility import is_msp_staff, msp_staff_q
        from accounts.permission_utils import is_msp_staff as acc_is_msp_staff
        from core.media_views import is_msp_staff as media_is_msp_staff
        self.assertFalse(is_msp_staff(self.flag_only))
        self.assertFalse(acc_is_msp_staff(self.flag_only))
        self.assertFalse(media_is_msp_staff(self.flag_only))
        self.assertTrue(is_msp_staff(self.tech))
        self.assertTrue(is_msp_staff(self.superuser))
        staff = set(User.objects.filter(msp_staff_q()).values_list('username', flat=True))
        self.assertIn('flag-tech', staff)
        self.assertIn('flag-su', staff)
        self.assertNotIn('flag-only', staff)

    def test_internal_notes_and_attachments_refused_for_flag_only(self):
        from psa.visibility import can_see_internal, visible_attachments, visible_comments
        self.assertFalse(can_see_internal(self.flag_only, self.ticket))
        self.assertNotIn(self.internal_note, list(visible_comments(self.ticket, self.flag_only)))
        self.assertNotIn(self.internal_att, list(visible_attachments(self.ticket, self.flag_only)))
        from core.media_views import _ticket_attachment
        self.assertFalse(_ticket_attachment(self.flag_only, self.internal_att))

    def test_internal_notes_allowed_for_user_type_staff(self):
        from psa.visibility import can_see_internal, visible_comments
        self.assertTrue(can_see_internal(self.tech, self.ticket))
        self.assertIn(self.internal_note, list(visible_comments(self.ticket, self.tech)))
        self.assertTrue(can_see_internal(self.superuser, self.ticket))

    def test_internal_documentation(self):
        from docs.models import Document
        from docs.permissions import customer_may_see, is_customer_user
        doc = Document.objects.create(
            organization=self.org, title='Runbook', slug='flag-runbook', body='Internal runbook',
            content_type='markdown', is_published=True, created_by=self.tech)
        self.assertTrue(is_customer_user(self.flag_only))
        self.assertFalse(customer_may_see(self.flag_only, doc))
        self.assertTrue(customer_may_see(self.tech, doc))
        self.assertTrue(customer_may_see(self.superuser, doc))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class FormOwnPermissionGateTests(TestCase):
    """117.42"""

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.org = Organization.objects.create(name='Gate Co', slug='gate-co')
        cls.other = Organization.objects.create(name='Gate Other', slug='gate-other')
        for org in (cls.org, cls.other):
            _enable_psa_for(org)
        finance = _role('117.42 finance only', 'billing_view_invoices', 'billing_send_invoices')
        sales = _role('117.42 quotes only', 'quotes_view', 'quotes_edit', 'crm_manage_pipeline', 'crm_view')
        tickets = _role('117.42 tickets only', 'tickets_view')
        cls.finance = _make_msp_tech(User.objects.create_user('g-finance', password='pw'), global_role=finance)
        cls.sales = _make_msp_tech(User.objects.create_user('g-sales', password='pw'), global_role=sales)
        cls.ticketer = _make_msp_tech(User.objects.create_user('g-tickets', password='pw'), global_role=tickets)
        # No global role: a writer membership here, a ticket-only one there.
        cls.split = _make_msp_tech(User.objects.create_user('g-split', password='pw'), explicit_role=False)
        Membership.objects.create(user=cls.split, organization=cls.org, is_active=True,
                                  role_template=_role('117.42 docs writer', 'docs_view', 'docs_create'))
        Membership.objects.create(user=cls.split, organization=cls.other, is_active=True,
                                  role_template=tickets)
        cls.customer_editor = User.objects.create_user('g-cust-editor', password='pw')
        Membership.objects.create(user=cls.customer_editor, organization=cls.org, role=Role.EDITOR,
                                  is_active=True)
        cls.customer_reader = User.objects.create_user('g-cust-reader', password='pw')
        Membership.objects.create(user=cls.customer_reader, organization=cls.org, role=Role.READONLY,
                                  is_active=True)

    def _get(self, user, name):
        c = Client()
        _login(c, user, self.org)
        return c.get(reverse(name))

    def test_finance_only_role_opens_invoice_and_contract_forms(self):
        self.assertEqual(self._get(self.finance, 'psa:invoice_create').status_code, 200)
        self.assertEqual(self._get(self.finance, 'psa:contract_create').status_code, 200)

    def test_finance_only_role_saves_a_contract(self):
        c = Client()
        _login(c, self.finance, self.org)
        resp = c.post(reverse('psa:contract_create'), {
            'name': 'Finance contract', 'client_org': str(self.org.pk), 'client_org_id': str(self.org.pk)})
        self.assertEqual(resp.status_code, 302, getattr(resp, 'content', b'')[:300])
        self.assertTrue(Contract.objects.filter(name='Finance contract', organization=self.org).exists())

    def test_finance_only_role_still_refused_quotes(self):
        # The quote form's own permission (quotes_edit) decides.
        self.assertEqual(self._get(self.finance, 'psa:quote_create').status_code, 403)

    def test_quotes_role_opens_quote_form_only(self):
        self.assertEqual(self._get(self.sales, 'psa:quote_create').status_code, 200)
        self.assertEqual(self._get(self.sales, 'psa:invoice_create').status_code, 403)

    def test_role_without_form_permission_refused(self):
        for name in ('psa:quote_create', 'psa:invoice_create', 'psa:contract_create'):
            self.assertEqual(self._get(self.ticketer, name).status_code, 403, name)

    def test_contract_saved_only_where_the_permission_is_held(self):
        # The gate passes at the selected customer (a docs writer membership
        # there); saving the contract for another customer the technician
        # reaches with tickets only is refused.
        c = Client()
        _login(c, self.split, self.org)
        self.assertEqual(c.get(reverse('psa:contract_create')).status_code, 200)
        resp = c.post(reverse('psa:contract_create'), {
            'name': 'Elsewhere', 'client_org': str(self.other.pk), 'client_org_id': str(self.other.pk)})
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(Contract.objects.filter(name='Elsewhere').exists())
        resp = c.post(reverse('psa:contract_create'), {
            'name': 'Here', 'client_org': str(self.org.pk), 'client_org_id': str(self.org.pk)})
        self.assertEqual(resp.status_code, 302)

    def test_customer_users_keep_the_write_membership_rule(self):
        self.assertEqual(self._get(self.customer_editor, 'psa:contract_create').status_code, 200)
        self.assertEqual(self._get(self.customer_reader, 'psa:contract_create').status_code, 403)
        # Quotes stay MSP-staff only.
        self.assertEqual(self._get(self.customer_editor, 'psa:quote_create').status_code, 403)
