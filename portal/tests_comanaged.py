"""Co-managed IT access in the customer portal (roadmap 77.10).

A customer's own IT staff (customer accounts with the built-in "Co-managed
IT" add-on role) work that customer's tickets, assets and documentation while
the MSP has co-managed access on for the customer. Covered: customer
isolation by id, internal notes and internal documentation never shown, the
edit switches, billing / staff pages / vault reveals refused, MSP staff never
treated as co-managed, regular portal users unchanged, every action audited.
"""
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings

from accounts.models import Membership, Role, RoleTemplate
from assets.models import Asset
from audit.models import AuditLog
from core.models import Organization, SystemSetting
from docs.models import Document
from portal.comanaged import AUDIT_CHANNEL, ROLE_SEED_KEY
from portal.models import CoManagedAccess
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech, _setup_seed, grant_portal


def _login(user):
    c = Client()
    c.force_login(user)
    s = c.session
    s['2fa_prompted'] = True
    s.save()
    return c


def comanaged_role():
    return RoleTemplate.objects.get(seed_key=ROLE_SEED_KEY, organization__isnull=True)


class CoManagedRoleSeedTests(TestCase):
    def test_builtin_role_grants_the_fixed_safe_subset(self):
        role = comanaged_role()
        self.assertEqual(role.audience, 'customer')
        for flag in ('portal_comanaged_it', 'portal_tickets_view_org', 'portal_tickets_create',
                     'portal_tickets_reply'):
            self.assertTrue(getattr(role, flag), flag)
        for flag in ('portal_billing_contact', 'portal_approve_requests', 'portal_contract_sign',
                     'tickets_view_internal', 'docs_view_internal', 'vault_view_password', 'assets_view',
                     'org_manage_settings', 'org_manage_members', 'billing_send_invoices'):
            self.assertFalse(getattr(role, flag), flag)

    def test_no_simple_role_grants_it(self):
        for role in Role.values:
            self.assertFalse(Membership(role=role).get_permissions().portal_comanaged_it, role)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CoManagedPortalTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        from psa.models import (ClientPSASettings, Queue, Ticket, TicketComment, TicketPriority, TicketStatus,
                                TicketType)
        from vault.models import Password
        _setup_seed()
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.save()
        cls.org = Organization.objects.create(name='CoAcme', slug='cm-acme', organization_type='co_managed')
        cls.other = Organization.objects.create(name='CoOther', slug='cm-other', organization_type='co_managed')
        for o in (cls.org, cls.other):
            ClientPSASettings.objects.create(organization=o, portal_enabled=True, enabled=True)
            CoManagedAccess.objects.create(organization=o, enabled=True, allow_asset_edit=True,
                                           allow_doc_edit=True)
        role = comanaged_role()
        cls.it = User.objects.create_user('cm-it', 'it@acme.test', 'pw')
        cls.olga = User.objects.create_user('cm-olga', 'olga@other.test', 'pw')
        cls.plain = User.objects.create_user('cm-plain', 'plain@acme.test', 'pw')
        cls.tech = _make_msp_tech(User.objects.create_user('cm-tech', 'tech@msp.test', 'pw'))
        for u, o in ((cls.it, cls.org), (cls.olga, cls.other), (cls.tech, cls.org)):
            Membership.objects.create(user=u, organization=o, role=Role.READONLY).additional_roles.add(role)
        grant_portal(Membership.objects.create(user=cls.plain, organization=cls.org, role=Role.READONLY),
                     'customer_ticket_contributor')

        cls.asset = Asset.objects.create(organization=cls.org, name='acme-dc01', hostname='dc01.acme.local',
                                         notes='ASSET-NOTE-SECRET', purchase_cost=Decimal('999.00'),
                                         custom_fields={'bios_pw': 'CUSTOM-FIELD-SECRET'})
        cls.other_asset = Asset.objects.create(organization=cls.other, name='other-fw01')

        def doc(org, title, author, **kw):
            return Document.objects.create(organization=org, title=title, slug=title.lower().replace(' ', '-'),
                                           content_type='markdown', created_by=author, **kw)
        cls.shared_doc = doc(cls.org, 'Shared runbook', cls.tech, is_client_visible=True,
                             body='Public step\n\n:::internal\nINTERNAL-DOC-BLOCK\n:::\n')
        cls.internal_doc = doc(cls.org, 'MSP internal', cls.tech, body='INTERNAL-ONLY-DOC')
        cls.customer_doc = doc(cls.org, 'Our runbook', cls.it, body='Customer text')
        cls.draft_doc = doc(cls.org, 'Shared draft', cls.tech, is_client_visible=True, is_published=False)
        cls.other_doc = doc(cls.other, 'Other runbook', cls.olga, body='Other text')

        base = dict(queue=Queue.objects.filter(is_active=True).first(), priority=TicketPriority.objects.first(),
                    ticket_type=TicketType.objects.filter(is_active=True).first(),
                    status=TicketStatus.objects.get(slug='new'), visibility='client', client_can_view=True,
                    source='portal')
        cls.ticket = Ticket.objects.create(organization=cls.org, subject='Coworker printer', created_by=cls.plain,
                                           **base)
        cls.other_ticket = Ticket.objects.create(organization=cls.other, subject='Other outage',
                                                 created_by=cls.olga, **base)
        TicketComment.objects.create(ticket=cls.ticket, body='INTERNAL-NOTE-XYZ', is_internal=True)
        TicketComment.objects.create(ticket=cls.ticket, body='Public answer', is_internal=False)

        def pwd(org, title, **kw):
            p = Password(organization=org, title=title, **kw)
            p.set_password('cm-secret-value')
            p.save()
            return p
        cls.hidden_pwd = pwd(cls.org, 'MSP only', client_visible=False)
        cls.other_pwd = pwd(cls.other, 'Other shared', client_visible=True, client_access_mode='all_org')

    def setUp(self):
        self.c = _login(self.it)

    def _audits(self, user=None):
        return AuditLog.objects.filter(user=user or self.it, extra_data__channel=AUDIT_CHANNEL)

    # --- assets -------------------------------------------------------------------------

    def test_asset_list_and_detail_are_the_customers_own(self):
        r = self.c.get('/portal/co-managed/assets/')
        self.assertContains(r, 'acme-dc01')
        self.assertNotContains(r, 'other-fw01')
        r = self.c.get(f'/portal/co-managed/assets/{self.asset.pk}/')
        self.assertContains(r, 'dc01.acme.local')
        for secret in ('ASSET-NOTE-SECRET', 'CUSTOM-FIELD-SECRET', '999.00'):
            self.assertNotContains(r, secret)

    def test_other_customers_asset_by_id_is_404(self):
        pk = self.other_asset.pk
        self.assertEqual(self.c.get(f'/portal/co-managed/assets/{pk}/').status_code, 404)
        self.assertEqual(self.c.get(f'/portal/co-managed/assets/{pk}/edit/').status_code, 404)
        r = self.c.post(f'/portal/co-managed/assets/{pk}/edit/', {'name': 'pwned', 'asset_type': 'server'})
        self.assertEqual(r.status_code, 404)
        self.other_asset.refresh_from_db()
        self.assertEqual(self.other_asset.name, 'other-fw01')

    def test_edit_and_create_asset_audited(self):
        r = self.c.post(f'/portal/co-managed/assets/{self.asset.pk}/edit/',
                        {'name': 'acme-dc01', 'asset_type': 'server', 'hostname': 'dc01.new.local'})
        self.assertEqual(r.status_code, 302)
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.hostname, 'dc01.new.local')
        self.assertEqual(self.asset.notes, 'ASSET-NOTE-SECRET')  # not a form field
        entry = self._audits().get(action='update', object_id=self.asset.pk)
        self.assertIn('hostname', entry.extra_data['fields'])
        self.assertEqual(entry.organization_id, self.org.pk)
        r = self.c.post('/portal/co-managed/assets/new/', {'name': 'acme-sw01', 'asset_type': 'switch',
                                                           'organization': self.other.pk})
        self.assertEqual(r.status_code, 302)
        created = Asset.objects.get(name='acme-sw01')
        self.assertEqual(created.organization_id, self.org.pk)
        self.assertTrue(self._audits().filter(action='create', object_id=created.pk).exists())

    def test_asset_edit_switch_off_refuses_writes(self):
        CoManagedAccess.objects.filter(organization=self.org).update(allow_asset_edit=False)
        self.assertEqual(self.c.get(f'/portal/co-managed/assets/{self.asset.pk}/').status_code, 200)
        r = self.c.post(f'/portal/co-managed/assets/{self.asset.pk}/edit/', {'name': 'x', 'asset_type': 'server'})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.c.post('/portal/co-managed/assets/new/', {'name': 'y'}).status_code, 403)
        self.assertFalse(Asset.objects.filter(name__in=('x', 'y')).exists())
        self.assertTrue(self._audits().filter(success=False).exists())

    # --- documentation ------------------------------------------------------------------

    def test_documentation_follows_the_customer_rule(self):
        r = self.c.get('/portal/co-managed/docs/')
        self.assertContains(r, 'Shared runbook')
        self.assertContains(r, 'Our runbook')
        for hidden in ('MSP internal', 'Shared draft', 'Other runbook'):
            self.assertNotContains(r, hidden)
        r = self.c.get(f'/portal/co-managed/docs/{self.shared_doc.pk}/')
        self.assertContains(r, 'Public step')
        self.assertNotContains(r, 'INTERNAL-DOC-BLOCK')
        for d in (self.internal_doc, self.draft_doc, self.other_doc):
            self.assertEqual(self.c.get(f'/portal/co-managed/docs/{d.pk}/').status_code, 404, d.title)

    def test_global_kb_article_never_listed(self):
        g = Document.objects.create(organization=self.org, title='Global art', slug='global-art', is_global=True,
                                    is_client_visible=True, body='g', created_by=self.tech)
        self.assertNotContains(self.c.get('/portal/co-managed/docs/'), 'Global art')
        self.assertEqual(self.c.get(f'/portal/co-managed/docs/{g.pk}/').status_code, 404)

    def test_only_customer_written_documents_are_editable(self):
        r = self.c.post(f'/portal/co-managed/docs/{self.shared_doc.pk}/edit/', {'title': 'x', 'body': 'x'})
        self.assertEqual(r.status_code, 403)
        self.shared_doc.refresh_from_db()
        self.assertIn('INTERNAL-DOC-BLOCK', self.shared_doc.body)
        self.assertEqual(self.c.get(f'/portal/co-managed/docs/{self.shared_doc.pk}/edit/').status_code, 403)
        r = self.c.post(f'/portal/co-managed/docs/{self.customer_doc.pk}/edit/',
                        {'title': 'Our runbook', 'body': 'Updated text'})
        self.assertEqual(r.status_code, 302)
        self.customer_doc.refresh_from_db()
        self.assertEqual(self.customer_doc.body, 'Updated text')
        self.assertEqual(self.customer_doc.last_modified_by, self.it)
        self.assertTrue(self._audits().filter(action='update', object_id=self.customer_doc.pk).exists())
        self.assertEqual(self.c.post(f'/portal/co-managed/docs/{self.other_doc.pk}/edit/',
                                     {'title': 'x', 'body': 'x'}).status_code, 404)

    def test_create_document_in_own_organization(self):
        r = self.c.post('/portal/co-managed/docs/new/', {'title': 'Our runbook', 'body': 'New'})
        self.assertEqual(r.status_code, 302)
        doc = Document.objects.exclude(pk=self.customer_doc.pk).get(title='Our runbook')
        self.assertEqual((doc.organization_id, doc.created_by_id, doc.is_global), (self.org.pk, self.it.pk, False))
        self.assertNotEqual(doc.slug, self.customer_doc.slug)
        self.assertTrue(self._audits().filter(action='create', object_id=doc.pk).exists())

    def test_doc_edit_switch_off(self):
        CoManagedAccess.objects.filter(organization=self.org).update(allow_doc_edit=False)
        self.assertEqual(self.c.post('/portal/co-managed/docs/new/', {'title': 'x'}).status_code, 403)
        self.assertEqual(self.c.post(f'/portal/co-managed/docs/{self.customer_doc.pk}/edit/',
                                     {'title': 'x', 'body': 'x'}).status_code, 403)

    # --- switch, staff, regular portal users -----------------------------------------

    def test_switch_off_hides_pages_and_links(self):
        CoManagedAccess.objects.filter(organization=self.org).update(enabled=False)
        for path in ('/portal/co-managed/assets/', '/portal/co-managed/docs/',
                     f'/portal/co-managed/assets/{self.asset.pk}/'):
            self.assertEqual(self.c.get(path).status_code, 404, path)
        self.assertNotContains(self.c.get('/portal/'), '/portal/co-managed/assets/')

    def test_no_switch_row_means_off(self):
        CoManagedAccess.objects.filter(organization=self.org).delete()
        self.assertEqual(self.c.get('/portal/co-managed/assets/').status_code, 404)

    def test_nav_links_shown_when_on(self):
        r = self.c.get('/portal/')
        self.assertContains(r, '/portal/co-managed/assets/')
        self.assertContains(r, '/portal/co-managed/docs/')

    def test_msp_staff_with_membership_is_never_comanaged(self):
        c = _login(self.tech)
        self.assertEqual(c.get('/portal/co-managed/assets/').status_code, 404)

    def test_regular_portal_user_unchanged(self):
        c = _login(self.plain)
        self.assertEqual(c.get('/portal/co-managed/assets/').status_code, 404)
        self.assertEqual(c.get('/portal/co-managed/docs/').status_code, 404)
        r = c.get('/portal/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Coworker printer')  # their own ticket
        self.assertNotContains(r, '/portal/co-managed/')
        self.assertFalse(self._audits(self.plain).exists())

    def test_other_customers_comanaged_user_isolated(self):
        c = _login(self.olga)
        r = c.get('/portal/co-managed/assets/')
        self.assertContains(r, 'other-fw01')
        self.assertNotContains(r, 'acme-dc01')
        self.assertEqual(c.get(f'/portal/co-managed/assets/{self.asset.pk}/').status_code, 404)
        self.assertEqual(c.get(f'/portal/co-managed/docs/{self.customer_doc.pk}/').status_code, 404)

    # --- tickets ------------------------------------------------------------------------

    def test_organization_tickets_without_internal_notes(self):
        r = self.c.get('/portal/')
        self.assertContains(r, 'Coworker printer')
        self.assertNotContains(r, 'Other outage')
        r = self.c.get(f'/portal/t/{self.ticket.ticket_number}/')
        self.assertContains(r, 'Public answer')
        self.assertNotContains(r, 'INTERNAL-NOTE-XYZ')
        self.assertEqual(self.c.get(f'/portal/t/{self.other_ticket.ticket_number}/').status_code, 404)

    def test_reply_is_public_and_audited(self):
        from psa.models import TicketComment
        r = self.c.post(f'/portal/t/{self.ticket.ticket_number}/reply/', {'body': 'Rebooted it', 'is_internal': 'on'})
        self.assertIn(r.status_code, (200, 302))
        c = TicketComment.objects.get(ticket=self.ticket, body='Rebooted it')
        self.assertFalse(c.is_internal)
        self.assertTrue(self._audits().filter(action='update', extra_data__view='portal:post_reply').exists())

    def test_every_portal_request_is_audited(self):
        self.c.get(f'/portal/t/{self.ticket.ticket_number}/')
        self.assertTrue(self._audits().filter(action='read', extra_data__view='portal:ticket_detail').exists())

    # --- refused surfaces ----------------------------------------------------------------

    def test_billing_is_refused(self):
        self.assertIn(self.c.get('/portal/billing/').status_code, (403, 404))

    def test_staff_pages_and_api_never_reached(self):
        for path in ('/assets/', '/docs/', '/settings/', '/accounts/organizations/', '/api/assets/',
                     f'/accounts/organizations/{self.org.pk}/co-managed/'):
            r = self.c.get(path)
            self.assertEqual(r.status_code, 302, path)
            self.assertIn('/portal/', r['Location'], path)

    def test_vault_reveal_needs_the_vault_sharing_rule(self):
        for p in (self.hidden_pwd, self.other_pwd):
            r = self.c.post(f'/portal/vault/{p.pk}/reveal/')
            self.assertEqual(r.status_code, 404, p.title)
            self.assertNotIn(b'cm-secret-value', r.content)
        self.assertNotContains(self.c.get('/portal/vault/'), 'MSP only')
