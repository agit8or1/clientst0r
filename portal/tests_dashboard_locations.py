"""Unified portal dashboard (77.1) and location permissions (77.3)."""

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings

from accounts.models import Membership, Role
from assets.models import Asset, Relationship
from audit.models import AuditLog
from core.models import Organization, SystemSetting
from locations.models import Location
from portal.models import CoManagedAccess, PortalLocationScope
from portal.tests_comanaged import comanaged_role
from psa.tests._base import TEST_MIDDLEWARE, _setup_seed, grant_portal


def _login(user):
    c = Client()
    c.force_login(user)
    s = c.session
    s['2fa_prompted'] = True
    s.save()
    return c


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DashboardLocationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from psa.models import (
            ClientPSASettings,
            Queue,
            Ticket,
            TicketPriority,
            TicketStatus,
            TicketType,
        )
        _setup_seed()
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.save()
        cls.a = Organization.objects.create(name='Loc A', slug='loc-a')
        cls.b = Organization.objects.create(name='Loc B', slug='loc-b')
        for o in (cls.a, cls.b):
            ClientPSASettings.objects.create(organization=o, portal_enabled=True, enabled=True)
        cls.hq = Location.objects.create(organization=cls.a, name='HQ')
        cls.branch = Location.objects.create(organization=cls.a, name='Branch')
        cls.b_loc = Location.objects.create(organization=cls.b, name='B-Site')
        mk = lambda n, o: User.objects.create_user(n, f'{n}@x.test', 'pw')
        cls.free = mk('loc-free', cls.a)
        cls.hq_user = mk('loc-hq', cls.a)
        cls.bu = mk('loc-b', cls.b)
        cls.admin = User.objects.create_superuser('loc-admin', 'la@msp.test', 'pw')
        cls.m_free = grant_portal(Membership.objects.create(user=cls.free, organization=cls.a, role=Role.READONLY),
                                  'customer_ticket_contributor', 'customer_org_ticket_viewer')
        cls.m_hq = grant_portal(Membership.objects.create(user=cls.hq_user, organization=cls.a, role=Role.READONLY),
                                'customer_ticket_contributor', 'customer_org_ticket_viewer')
        grant_portal(Membership.objects.create(user=cls.bu, organization=cls.b, role=Role.READONLY),
                     'customer_ticket_contributor', 'customer_org_ticket_viewer')
        scope = PortalLocationScope.objects.create(membership=cls.m_hq)
        scope.locations.set([cls.hq])

        base = dict(queue=Queue.objects.filter(is_active=True).first(), priority=TicketPriority.objects.first(),
                    ticket_type=TicketType.objects.filter(is_active=True).first(),
                    status=TicketStatus.objects.get(slug='new'), visibility='client', client_can_view=True,
                    source='portal')
        mkt = lambda subj, org, site=None: Ticket.objects.create(
            organization=org, subject=subj, site=site, created_by=cls.free, **base)
        cls.t_hq = mkt('HQ-PRINTER', cls.a, cls.hq)
        cls.t_branch = mkt('BRANCH-WIFI', cls.a, cls.branch)
        cls.t_none = mkt('UNPLACED-ISSUE', cls.a)
        cls.t_b = mkt('OTHER-CUSTOMER-TICKET', cls.b, cls.b_loc)

    def _ticket(self, subject, site, by):
        from psa.models import Ticket
        fields = ('queue', 'priority', 'ticket_type', 'status', 'visibility', 'client_can_view', 'source')
        return Ticket.objects.create(organization=self.a, subject=subject, site=site, created_by=by,
                                     **{k: getattr(self.t_none, k) for k in fields})

    # --- dashboard ---------------------------------------------------------------------------

    def test_dashboard_shows_own_customer_only_and_no_billing_or_assets_without_permission(self):
        r = _login(self.free).get('/portal/home/')
        self.assertContains(r, 'HQ-PRINTER')
        self.assertContains(r, 'Open tickets: 3')
        self.assertNotContains(r, 'OTHER-CUSTOMER-TICKET')
        self.assertNotContains(r, 'Invoices due')
        self.assertNotContains(r, 'Assets and warranty')
        self.assertContains(r, 'No business review has been published yet.')

    def test_billing_contact_sees_invoices_widget_and_comanaged_sees_assets(self):
        from accounts.models import RoleTemplate
        billing = RoleTemplate.objects.get(seed_key='customer_billing_contact', organization__isnull=True)
        u = User.objects.create_user('loc-bill', 'bill@x.test', 'pw')
        Membership.objects.create(user=u, organization=self.a, role=Role.READONLY).additional_roles.add(billing)
        self.assertContains(_login(u).get('/portal/home/'), 'Invoices due')
        CoManagedAccess.objects.create(organization=self.a, enabled=True)
        cm = User.objects.create_user('loc-cm', 'cm@x.test', 'pw')
        Membership.objects.create(user=cm, organization=self.a, role=Role.READONLY).additional_roles.add(
            comanaged_role())
        Asset.objects.create(organization=self.a, name='a-asset')
        Asset.objects.create(organization=self.b, name='b-asset')
        r = _login(cm).get('/portal/home/')
        self.assertContains(r, 'Assets and warranty')
        self.assertContains(r, '1 assets')

    def test_unauthenticated_and_non_portal_users_get_no_dashboard(self):
        self.assertNotEqual(Client().get('/portal/home/').status_code, 200)
        nobody = User.objects.create_user('loc-nobody', 'n@x.test', 'pw')
        self.assertEqual(_login(nobody).get('/portal/home/').status_code, 404)

    # --- locations ---------------------------------------------------------------------------

    def test_unrestricted_member_sees_every_ticket_of_the_customer(self):
        r = _login(self.free).get('/portal/')
        for s in ('HQ-PRINTER', 'BRANCH-WIFI', 'UNPLACED-ISSUE'):
            self.assertContains(r, s)
        self.assertNotContains(r, 'OTHER-CUSTOMER-TICKET')

    def test_restricted_member_sees_only_their_locations_tickets(self):
        c = _login(self.hq_user)
        r = c.get('/portal/')
        self.assertContains(r, 'HQ-PRINTER')
        self.assertNotContains(r, 'BRANCH-WIFI')
        self.assertNotContains(r, 'UNPLACED-ISSUE')  # safe default: no location, not shown
        self.assertEqual(c.get(f'/portal/t/{self.t_hq.ticket_number}/').status_code, 200)
        for t in (self.t_branch, self.t_none, self.t_b):
            self.assertEqual(c.get(f'/portal/t/{t.ticket_number}/').status_code, 404)
        self.assertContains(c.get('/portal/home/'), 'Open tickets: 1')

    def test_restricted_member_still_sees_tickets_they_opened_without_a_site(self):
        # Owner decision 2026-12-24: a location limit never hides the member's own tickets.
        mine = self._ticket('MY-UNPLACED', None, self.hq_user)
        c = _login(self.hq_user)
        r = c.get('/portal/')
        self.assertContains(r, 'MY-UNPLACED')
        self.assertNotContains(r, 'UNPLACED-ISSUE')
        self.assertEqual(c.get(f'/portal/t/{mine.ticket_number}/').status_code, 200)
        self.assertEqual(c.get(f'/portal/t/{self.t_none.ticket_number}/').status_code, 404)

    def test_a_scope_with_no_locations_means_every_location(self):
        PortalLocationScope.objects.filter(membership=self.m_hq).first().locations.clear()
        Membership.objects.get(pk=self.m_hq.pk)
        self.assertContains(_login(self.hq_user).get('/portal/'), 'BRANCH-WIFI')

    def test_a_foreign_location_in_a_scope_grants_nothing(self):
        from portal import locations as pl
        scope = PortalLocationScope.objects.get(membership=self.m_hq)
        scope.locations.set([self.b_loc])
        m = Membership.objects.get(pk=self.m_hq.pk)
        self.assertEqual(pl.allowed_location_ids(m), set())
        self.assertNotContains(_login(self.hq_user).get('/portal/'), 'HQ-PRINTER')
        self.assertNotContains(_login(self.hq_user).get('/portal/'), 'OTHER-CUSTOMER-TICKET')

    def test_restricted_comanaged_user_sees_assets_at_their_locations_only(self):
        CoManagedAccess.objects.create(organization=self.a, enabled=True, allow_asset_edit=True, allow_doc_edit=True)
        u = User.objects.create_user('loc-cm2', 'cm2@x.test', 'pw')
        m = Membership.objects.create(user=u, organization=self.a, role=Role.READONLY)
        m.additional_roles.add(comanaged_role())
        PortalLocationScope.objects.create(membership=m).locations.set([self.hq])
        hq_asset = Asset.objects.create(organization=self.a, name='HQ-SWITCH')
        Asset.objects.create(organization=self.a, name='UNPLACED-NAS')
        branch_asset = Asset.objects.create(organization=self.a, name='BRANCH-FW')
        Relationship.objects.create(organization=self.a, source_type='asset', source_id=hq_asset.pk,
                                    target_type='location', target_id=self.hq.pk)
        Relationship.objects.create(organization=self.a, source_type='asset', source_id=branch_asset.pk,
                                    target_type='location', target_id=self.branch.pk)
        c = _login(u)
        r = c.get('/portal/co-managed/assets/')
        self.assertContains(r, 'HQ-SWITCH')
        self.assertNotContains(r, 'BRANCH-FW')
        self.assertNotContains(r, 'UNPLACED-NAS')
        self.assertEqual(c.get(f'/portal/co-managed/assets/{branch_asset.pk}/').status_code, 404)
        self.assertEqual(c.get('/portal/co-managed/assets/new/').status_code, 403)
        self.assertEqual(c.get('/portal/co-managed/docs/new/').status_code, 403)

    # --- admin page --------------------------------------------------------------------------

    def test_admin_sets_locations_and_foreign_locations_are_ignored(self):
        c = _login(self.admin)
        url = f'/accounts/roles/portal-access/{self.m_free.pk}/locations/'
        r = c.post(url, {'locations': [str(self.branch.pk), str(self.b_loc.pk)]})
        self.assertEqual(r.status_code, 302)
        scope = PortalLocationScope.objects.get(membership=self.m_free)
        self.assertEqual(set(scope.locations.values_list('pk', flat=True)), {self.branch.pk})
        self.assertTrue(AuditLog.objects.filter(extra_data__event='membership.portal_locations_changed').exists())
        # Another person's HQ ticket is now outside the limit; the member's own stay visible.
        theirs = self._ticket('HQ-OTHERS', self.hq, self.hq_user)
        r = _login(self.free).get('/portal/')
        self.assertNotContains(r, theirs.subject)
        self.assertContains(r, 'HQ-PRINTER')

    def test_customer_user_cannot_set_locations(self):
        r = _login(self.free).post(f'/accounts/roles/portal-access/{self.m_hq.pk}/locations/', {'locations': []})
        self.assertNotEqual(r.status_code, 200)
        self.assertEqual(PortalLocationScope.objects.get(membership=self.m_hq).locations.count(), 1)
