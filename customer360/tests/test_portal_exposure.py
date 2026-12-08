"""116.26: Customer 360 profile sections in the customer portal
(customer360.portal_exposure)."""
from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.urls import reverse

from accounts.models import Membership, Role
from assets.models import Asset, Contact
from audit.models import AuditLog
from customer360.models import (BackupPlan, ContactRole, DocumentationProposal, PortalExposure, PortalSubmission,
                                RecordVerification, TechnologyRoadmapItem)
from psa.tests._base import TEST_MIDDLEWARE
from vault.models import Password

from .test_governance import C360GovBase, web


def portal(user):
    c = Client()
    c.force_login(user)
    s = c.session
    s['2fa_prompted'] = True
    s.save()
    return c


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class C360PortalExposureTests(C360GovBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from core.models import SystemSetting
        from psa.models import ClientPSASettings
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.save()
        for o in (cls.org, cls.other):
            ClientPSASettings.objects.create(organization=o, portal_enabled=True)
        cls.portal_user = User.objects.create_user('c360p-user', 'p@acme.test', 'pw', first_name='Paula')
        Membership.objects.create(user=cls.portal_user, organization=cls.org, role=Role.READONLY, is_active=True)
        cls.other_user = User.objects.create_user('c360p-other', 'o@x.test', 'pw')
        Membership.objects.create(user=cls.other_user, organization=cls.other, role=Role.READONLY, is_active=True)
        cls.asset = Asset.objects.create(organization=cls.org, name='FS01', asset_type='server',
                                         serial_number='SERIAL-NEVER-SHOWN', notes='INTERNAL-NOTE-NEVER-SHOWN')
        cls.contact = Contact.objects.create(organization=cls.org, first_name='Ann', last_name='Owner',
                                             email='ann@acme.test')
        cls.role = ContactRole.objects.create(organization=cls.org, contact=cls.contact, role=ContactRole.BILLING)
        cls.foreign_contact = Contact.objects.create(organization=cls.other, first_name='Fo', last_name='Reign')
        TechnologyRoadmapItem.objects.create(organization=cls.org, title='Replace FS01', estimated_cost=12345)
        BackupPlan.objects.create(organization=cls.org, name='Nightly image', offsite=True)
        Password.objects.create(organization=cls.org, title='VAULT-TITLE-NEVER-SHOWN', username='u')

    def enable(self, **flags):
        exp, _ = PortalExposure.objects.get_or_create(organization=self.org)
        for k, v in flags.items():
            setattr(exp, k, v)
        exp.save()
        return exp

    def test_off_by_default(self):
        self.assertEqual(portal(self.portal_user).get('/portal/profile/').status_code, 404)
        self.assertNotContains(portal(self.portal_user).get('/portal/kb/'), 'Our IT profile')

    def test_only_enabled_sections_with_safe_fields(self):
        self.enable(show_inventory=True, show_roadmap=True, show_backup_summary=True)
        r = portal(self.portal_user).get('/portal/profile/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Cache-Control'], 'no-store, private')
        self.assertContains(r, 'FS01')
        self.assertContains(r, 'Replace FS01')
        self.assertContains(r, 'Nightly image')
        for secret in ('SERIAL-NEVER-SHOWN', 'INTERNAL-NOTE-NEVER-SHOWN', '12345', 'VAULT-TITLE-NEVER-SHOWN',
                       'ann@acme.test'):
            self.assertNotContains(r, secret)
        self.assertNotContains(r, 'Contacts</h2>')
        self.assertContains(portal(self.portal_user).get('/portal/kb/'), 'Our IT profile')
        # Another customer's portal user sees nothing of it.
        self.assertEqual(portal(self.other_user).get('/portal/profile/').status_code, 404)

    def test_contact_confirmation_verifies_the_roles(self):
        self.enable(verify_contacts=True)
        r = portal(self.portal_user).get('/portal/profile/')
        self.assertContains(r, 'ann@acme.test')
        portal(self.portal_user).post(reverse('portal:c360_contact_confirm', args=[self.contact.pk]))
        rv = RecordVerification.objects.get(object_id=self.role.pk)
        self.assertEqual(rv.status, 'verified')
        self.assertTrue(PortalSubmission.objects.filter(kind='contact_ok', contact=self.contact).exists())
        r = portal(self.portal_user).post(reverse('portal:c360_contact_confirm', args=[self.foreign_contact.pk]))
        self.assertEqual(r.status_code, 404)

    def test_corrections_become_documentation_proposals_for_staff_review(self):
        self.enable(submit_corrections=True)
        portal(self.portal_user).post(reverse('portal:c360_submit'), {
            'kind': 'doc_fix', 'summary': 'Wrong phone number', 'body': 'Reception is now 555-0100.'})
        sub = PortalSubmission.objects.get(kind='doc_fix')
        proposal = DocumentationProposal.objects.get(pk=sub.proposal_id)
        self.assertEqual(proposal.organization, self.org)
        self.assertEqual(proposal.status, 'pending')
        self.assertEqual(proposal.approval.kind, 'change')
        self.assertFalse(proposal.approval.is_client_approval)
        self.assertTrue(AuditLog.objects.filter(object_type='portal_submission', organization=self.org).exists())
        # A kind that is not switched on is refused.
        r = portal(self.portal_user).post(reverse('portal:c360_submit'), {
            'kind': 'purchasing', 'summary': 'x', 'body': 'y'})
        self.assertEqual(r.status_code, 404)

    def test_staff_settings_page(self):
        url = reverse('customer360:portal_exposure', args=[self.org.pk])
        # Customer users never get the staff page (404, or sent to their portal).
        r = web(self.customer, self.org).get(url)
        self.assertIn(r.status_code, (302, 404))
        self.assertNotIn(b'Portal profile sections', r.content)
        self.assertEqual(web(self.tech, self.org).get(url).status_code, 403)
        self.assertEqual(web(self.manager, self.org).get(reverse('customer360:portal_exposure',
                                                                 args=[self.other.pk])).status_code, 404)
        r = web(self.manager, self.org).post(url, {'show_inventory': '1', 'verify_contacts': '1'})
        self.assertEqual(r.status_code, 302)
        exp = PortalExposure.objects.get(organization=self.org)
        self.assertEqual(exp.enabled(), ['show_inventory', 'verify_contacts'])
        self.assertTrue(AuditLog.objects.filter(object_type='portal_exposure').exists())
