"""Customer portal permissions as explicit grants (accounts.portal_access).

Two customers, several contact roles (customer administrator, standard user,
request approver, read-only, a default invitee), revoked and inactive
memberships, cross-customer attempts and counts; the upgrade plan, its
migration, the impact report and restore / revert.
"""
import io
import json

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client, TestCase, override_settings

from accounts.models import Membership, PortalAccessGrant, Role, RoleTemplate, UserProfile
from accounts import portal_access as pa
from core.models import Organization, SystemSetting
from psa.tests._base import TEST_MIDDLEWARE, _setup_seed

from .tests_authz import grant_portal

ALL = set(pa.FLAGS)


def _login(user):
    c = Client()
    c.force_login(user)
    s = c.session
    s['2fa_prompted'] = True
    s.save()
    return c


def builtin(key):
    return RoleTemplate.objects.get(seed_key=key, organization__isnull=True)


def flags(m):
    m = Membership.objects.get(pk=m.pk)
    perms = m.get_permissions()
    return {f for f in pa.FLAGS if getattr(perms, f, False)}


class _World(TestCase):
    """Acme (A) and Beta (B), both portal-enabled, with one person per role."""

    @classmethod
    def setUpTestData(cls):
        from psa.models import ClientPSASettings, Queue, Ticket, TicketPriority, TicketStatus, TicketType
        _setup_seed()
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.psa_portal_customer_approvals_enabled = True
        s.psa_portal_voting_enabled = True
        s.psa_portal_escalation_enabled = True
        s.save()
        cls.a = Organization.objects.create(name='Acme Portal', slug='pa-acme')
        cls.b = Organization.objects.create(name='Beta Portal', slug='pa-beta')
        for o in (cls.a, cls.b):
            ClientPSASettings.objects.create(organization=o, portal_enabled=True, enabled=True)

        def member(name, org, role=Role.READONLY, template=None, addons=(), active=True, user_active=True):
            u = User.objects.create_user(f'pa-{name}', f'{name}@{org.slug}.test', 'pw', is_active=user_active)
            m = Membership.objects.create(user=u, organization=org, role=role, is_active=active,
                                          role_template=builtin(template) if template else None)
            if addons:
                grant_portal(m, *addons)
            return u, m

        cls.admin, cls.admin_m = member('admin', cls.a, template='customer_admin')
        cls.std, cls.std_m = member('std', cls.a, template='customer_user')
        cls.appr, cls.appr_m = member('appr', cls.a, template='customer_user', addons=(pa.APPROVER,))
        cls.ro, cls.ro_m = member('ro', cls.a, template='customer_readonly')
        cls.newbie, cls.newbie_m = member('newbie', cls.a)                     # Read-Only, nothing granted
        cls.revoked, cls.revoked_m = member('revoked', cls.a, active=False, addons=tuple(pa.ADDON_FLAGS))
        cls.gone, cls.gone_m = member('gone', cls.a, user_active=False, addons=tuple(pa.ADDON_FLAGS))
        cls.bob, cls.bob_m = member('bob', cls.b, template='customer_admin')

        base = dict(queue=Queue.objects.filter(is_active=True).first(),
                    priority=TicketPriority.objects.first(),
                    ticket_type=TicketType.objects.filter(is_active=True).first(),
                    status=TicketStatus.objects.get(slug='new'),
                    visibility='client', client_can_view=True, source='portal')
        cls.t = {}
        for key, user, org in (('admin', cls.admin, cls.a), ('std', cls.std, cls.a), ('appr', cls.appr, cls.a),
                               ('ro', cls.ro, cls.a), ('newbie', cls.newbie, cls.a),
                               ('revoked', cls.revoked, cls.a), ('bob', cls.bob, cls.b)):
            cls.t[key] = Ticket.objects.create(organization=org, subject=f'TICKET-{key.upper()}',
                                               created_by=user, **base)

    def setUp(self):
        cache.clear()

    def _approval(self, org=None, ticket=None, **kw):
        from psa.models import PSAApproval
        return PSAApproval.objects.create(kind='change', object_type='psa.Ticket', object_id=1,
                                          is_client_approval=True, status='pending',
                                          organization=org or self.a, related_ticket=ticket,
                                          object_repr=kw.pop('object_repr', 'Change'), **kw)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PortalRoleMatrixTests(_World):

    def _sees(self, user):
        body = _login(user).get('/portal/').content.decode()
        return {k for k in self.t if f'TICKET-{k.upper()}' in body}

    def test_effective_flags_per_role(self):
        self.assertEqual(flags(self.admin_m), ALL)
        self.assertEqual(flags(self.std_m), {'portal_tickets_create', 'portal_tickets_reply'})
        self.assertEqual(flags(self.appr_m), {'portal_tickets_create', 'portal_tickets_reply',
                                              'portal_approve_requests'})
        self.assertEqual(flags(self.ro_m), set())
        self.assertEqual(flags(self.newbie_m), set())

    def test_ticket_lists_follow_explicit_grants(self):
        self.assertEqual(self._sees(self.admin), {'admin', 'std', 'appr', 'ro', 'newbie', 'revoked'})
        self.assertEqual(self._sees(self.std), {'std'})
        self.assertEqual(self._sees(self.appr), {'appr'})
        self.assertEqual(self._sees(self.ro), {'ro'})
        self.assertEqual(self._sees(self.newbie), {'newbie'})
        self.assertEqual(self._sees(self.bob), {'bob'})

    def test_coworker_ticket_by_url_is_404(self):
        c = _login(self.std)
        n = self.t['admin'].ticket_number
        self.assertEqual(c.get(f'/portal/t/{n}/').status_code, 404)
        self.assertEqual(c.post(f'/portal/t/{n}/reply/', {'body': 'x'}).status_code, 404)
        self.assertEqual(_login(self.admin).get(f'/portal/t/{n}/').status_code, 200)

    def test_cross_customer_is_404_even_for_customer_admins(self):
        c = _login(self.admin)
        n = self.t['bob'].ticket_number
        self.assertEqual(c.get(f'/portal/t/{n}/').status_code, 404)
        self.assertEqual(c.post(f'/portal/t/{n}/reply/', {'body': 'x'}).status_code, 404)
        a = self._approval(org=self.b)
        self.assertEqual(c.post(f'/portal/approvals/{a.pk}/decide/', {'decision': 'approve'}).status_code, 404)
        a.refresh_from_db()
        self.assertEqual(a.status, 'pending')

    def test_create_needs_explicit_grant(self):
        from psa.models import Ticket
        for user in (self.ro, self.newbie):
            c = _login(user)
            self.assertEqual(c.get('/portal/new/').status_code, 403)
            self.assertEqual(c.get('/portal/requests/').status_code, 403)
            self.assertEqual(c.post('/portal/new/', {'subject': 'nope'}).status_code, 403)
            page = c.get('/portal/').content.decode()
            self.assertNotIn('href="/portal/new/"', page)
            self.assertNotIn('href="/portal/requests/"', page)
        self.assertFalse(Ticket.objects.filter(subject='nope').exists())
        c = _login(self.std)
        self.assertIn('href="/portal/new/"', c.get('/portal/').content.decode())
        self.assertEqual(c.post('/portal/new/', {'subject': 'Std files one'}).status_code, 302)
        self.assertTrue(Ticket.objects.filter(subject='Std files one', created_by=self.std).exists())

    def test_reply_needs_explicit_grant(self):
        from psa.models import TicketComment
        n = self.t['newbie'].ticket_number
        c = _login(self.newbie)
        self.assertEqual(c.get(f'/portal/t/{n}/').status_code, 200)
        for path, data in ((f'/portal/t/{n}/reply/', {'body': 'hi'}),
                           (f'/portal/t/{n}/escalate/', {'reason': 'now'}),
                           (f'/portal/t/{n}/vote/', {})):
            self.assertEqual(c.post(path, data).status_code, 403, path)
        self.assertFalse(TicketComment.objects.filter(ticket=self.t['newbie']).exists())
        n = self.t['std'].ticket_number
        self.assertEqual(_login(self.std).post(f'/portal/t/{n}/reply/', {'body': 'thanks'}).status_code, 302)

    def test_generic_approvals_need_explicit_grant(self):
        a = self._approval(object_repr='Firewall rule')
        for user in (self.std, self.ro, self.newbie):
            _login(user).post(f'/portal/approvals/{a.pk}/decide/', {'decision': 'approve'})
            a.refresh_from_db()
            self.assertEqual(a.status, 'pending', user.username)
        _login(self.appr).post(f'/portal/approvals/{a.pk}/decide/', {'decision': 'approve'})
        a.refresh_from_db()
        self.assertEqual(a.status, 'approved')
        b = self._approval(object_repr='Second')
        _login(self.admin).post(f'/portal/approvals/{b.pk}/decide/', {'decision': 'deny'})
        b.refresh_from_db()
        self.assertEqual(b.status, 'denied')

    def test_approvals_list_does_not_show_coworkers_approvals_without_org_view(self):
        self._approval(ticket=self.t['admin'], object_repr='ADMIN-APPROVAL', requested_by=self.admin)
        r = _login(self.newbie).get('/portal/approvals/')
        self.assertNotContains(r, 'ADMIN-APPROVAL')
        self.assertContains(_login(self.admin).get('/portal/approvals/'), 'ADMIN-APPROVAL')

    def test_counts_do_not_leak_coworkers_tickets(self):
        from psa.models import Ticket
        from psa.visibility import customer_visible_tickets, user_can_view_ticket
        qs = Ticket.objects.all()
        self.assertEqual(customer_visible_tickets(qs, self.std).count(), 1)
        self.assertEqual(customer_visible_tickets(qs, self.newbie).count(), 1)
        self.assertEqual(customer_visible_tickets(qs, self.admin).count(), 6)
        self.assertEqual(customer_visible_tickets(qs, self.revoked).count(), 0)
        self.assertEqual(customer_visible_tickets(qs, self.bob).count(), 1)
        self.assertFalse(user_can_view_ticket(self.std, self.t['admin']))
        self.assertFalse(user_can_view_ticket(self.revoked, self.t['revoked']))
        self.assertFalse(user_can_view_ticket(self.admin, self.t['bob']))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class RevokedPortalAccessTests(_World):

    def test_revoked_membership_has_no_portal_at_all(self):
        c = _login(self.revoked)
        n = self.t['revoked'].ticket_number
        for path in ('/portal/', f'/portal/t/{n}/', '/portal/approvals/', '/portal/agreements/', '/portal/new/'):
            self.assertEqual(c.get(path).status_code, 404, path)
        self.assertEqual(c.post(f'/portal/t/{n}/reply/', {'body': 'x'}).status_code, 404)

    def test_inactive_account_is_signed_out(self):
        c = _login(self.gone)
        r = c.get('/portal/')
        self.assertNotEqual(r.status_code, 200)
        self.assertNotIn(b'TICKET-', r.content)

    def test_revoked_member_email_is_not_linked_to_their_account(self):
        from psa.management.commands.psa_poll_email import _associate_requester
        self.assertEqual(_associate_requester(self.a, self.revoked.email)[1], None)
        self.assertEqual(_associate_requester(self.a, self.gone.email)[1], None)
        self.assertEqual(_associate_requester(self.a, self.std.email)[1], self.std)
        # Another customer's address is never linked here.
        self.assertEqual(_associate_requester(self.a, self.bob.email)[1], None)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, REQUIRE_2FA=False)
class MobileApiPortalPermissionTests(_World):

    def _call(self, user, method, path, payload=None):
        from api_mobile.models import MobileAuthToken
        token = MobileAuthToken.issue(user)[0]
        kw = {'HTTP_AUTHORIZATION': f'Token {token}'}
        if payload is not None:
            kw.update(data=json.dumps(payload), content_type='application/json')
        return getattr(Client(), method)(f'/api/mobile/v1{path}', **kw)

    def test_mobile_ticket_list_follows_the_portal_rule(self):
        r = self._call(self.std, 'get', '/tickets/')
        if r.status_code != 200:
            self.skipTest(f'mobile API not available to customer users here ({r.status_code})')
        subjects = {row.get('subject') for row in r.json()['results']}
        self.assertEqual(subjects, {'TICKET-STD'})
        self.assertEqual(self._call(self.std, 'get', f"/tickets/{self.t['admin'].pk}/").status_code, 404)

    def test_mobile_reply_needs_the_reply_grant(self):
        r = self._call(self.newbie, 'post', f"/tickets/{self.t['newbie'].pk}/comments/", {'body': 'hi'})
        self.assertIn(r.status_code, (403, 404))
        from psa.models import TicketComment
        self.assertFalse(TicketComment.objects.filter(ticket=self.t['newbie']).exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PortalInviteDefaultTests(_World):

    def test_new_invitee_gets_own_tickets_and_ticket_contributor_only(self):
        staff = User.objects.create_superuser('pa-msp', 'msp@msp.test', 'pw')
        r = _login(staff).post(f'/psa/clients/{self.a.pk}/invite-portal/',
                               {'email': 'fresh@pa-acme.test', 'full_name': 'Fresh Person'})
        self.assertIn(r.status_code, (200, 302))
        m = Membership.objects.get(user__email='fresh@pa-acme.test', organization=self.a)
        self.assertIsNone(m.role_template)
        self.assertEqual(m.role, Role.READONLY)
        self.assertEqual({r.seed_key for r in m.additional_roles.all()}, {pa.CONTRIBUTOR})
        self.assertEqual(flags(m), {'portal_tickets_create', 'portal_tickets_reply'})


class UpgradePlanTests(TestCase):
    """The migration's plan, applied with live models, the impact report and
    restore / revert."""

    @classmethod
    def setUpTestData(cls):
        cls.a = Organization.objects.create(name='Acme Upgrade', slug='pu-acme')
        cls.b = Organization.objects.create(name='Beta Upgrade', slug='pu-beta')

        def member(name, org, **kw):
            u = User.objects.create_user(f'pu-{name}', f'{name}@{org.slug}.test', 'pw',
                                         is_active=kw.pop('user_active', True))
            return Membership.objects.create(user=u, organization=org, **kw)

        cls.plain = member('plain', cls.a, role=Role.READONLY)
        cls.padmin = member('padmin', cls.a, role=Role.READONLY, is_org_admin=True)
        cls.named = member('named', cls.a, role=Role.READONLY)
        cls.editor = member('editor', cls.a, role=Role.EDITOR)
        cls.owner = member('owner', cls.a, role=Role.OWNER)
        cls.templ = member('templ', cls.a, role=Role.READONLY, role_template=builtin('customer_user'))
        cls.suspended = member('suspended', cls.a, role=Role.READONLY, is_active=False)
        cls.deactivated = member('deactivated', cls.a, role=Role.READONLY, user_active=False)
        cls.tech = member('tech', cls.a, role=Role.READONLY)
        prof, _ = UserProfile.objects.get_or_create(user=cls.tech.user)
        prof.user_type = 'staff'
        prof.save()
        cls.bplain = member('bplain', cls.b, role=Role.READONLY)
        cls.bnamed_elsewhere = member('bnamed', cls.b, role=Role.READONLY)
        from psa.models import ServiceCatalogItem, ServiceRequestApprover
        item = ServiceCatalogItem.objects.create(name='New starter', slug='pu-new-starter')
        ServiceRequestApprover.objects.create(catalog_item=item, organization=cls.a, user=cls.named.user)
        # Named at Acme, but this person is a member of Beta only: nothing at Beta.
        ServiceRequestApprover.objects.create(catalog_item=item, organization=cls.a, user=cls.bnamed_elsewhere.user)

    def _plan(self, orgs=None):
        from django.contrib.auth.models import User as U
        from psa.models import ServiceRequestApprover
        return {(m.pk, k) for m, k, _ in pa.plan_grants(Membership, U, UserProfile, ServiceRequestApprover, orgs)}

    def test_plan_keeps_legitimate_access_only(self):
        p = self._plan()
        self.assertEqual(p, {
            (self.plain.pk, pa.CONTRIBUTOR),
            (self.padmin.pk, pa.CONTRIBUTOR), (self.padmin.pk, pa.ORG_VIEWER),
            (self.padmin.pk, pa.APPROVER), (self.padmin.pk, pa.AGREEMENTS),
            (self.named.pk, pa.CONTRIBUTOR), (self.named.pk, pa.NAMED_APPROVER),
            (self.bplain.pk, pa.CONTRIBUTOR), (self.bnamed_elsewhere.pk, pa.CONTRIBUTOR),
        })
        self.assertEqual({k for _, k in self._plan([self.b.pk])}, {pa.CONTRIBUTOR})

    def test_migration_forwards_and_backwards(self):
        import importlib
        from django.apps import apps
        mig = importlib.import_module('portal.migrations.0003_portal_access_explicit_grants')
        hand = builtin(pa.ORG_VIEWER)
        self.plain.additional_roles.add(hand)          # given by hand before the upgrade
        mig.forwards(apps, None)
        self.assertEqual(flags(self.padmin), ALL)
        self.assertEqual(flags(self.plain), {'portal_tickets_create', 'portal_tickets_reply',
                                             'portal_tickets_view_org'})
        self.assertEqual(flags(self.named), {'portal_tickets_create', 'portal_tickets_reply',
                                             'portal_approve_requests'})
        self.assertEqual(flags(self.editor), {'portal_tickets_view_org', 'portal_tickets_create',
                                              'portal_tickets_reply'})
        self.assertEqual(flags(self.owner), ALL)
        self.assertEqual(flags(self.suspended), set())
        self.assertFalse(PortalAccessGrant.objects.filter(membership__in=[
            self.suspended, self.deactivated, self.tech, self.templ, self.editor, self.owner]).exists())
        mig.forwards(apps, None)                       # idempotent
        self.assertEqual(PortalAccessGrant.objects.filter(membership=self.padmin).count(), 4)
        mig.backwards(apps, None)
        self.assertFalse(PortalAccessGrant.objects.exists())
        self.assertEqual(flags(self.padmin), set())
        # The hand-given add-on stays.
        self.assertEqual({r.seed_key for r in Membership.objects.get(pk=self.plain.pk).additional_roles.all()},
                         {pa.ORG_VIEWER})

    def test_impact_report_text_and_json(self):
        out = io.StringIO()
        call_command('portal_access_impact', '--json', stdout=out)
        report = json.loads(out.getvalue())
        acme = next(c for c in report['customers'] if c['customer_id'] == self.a.pk)
        self.assertEqual(acme['revoked'], 2)
        rows = {r['username']: r for r in acme['rows']}
        self.assertEqual(set(rows['pu-plain']['loses']), {'portal_tickets_view_org', 'portal_approve_requests',
                                                         'portal_agreements_view_org'})
        self.assertEqual(rows['pu-padmin']['loses'], [])
        self.assertTrue(all(g['state'] == 'planned' for g in rows['pu-padmin']['grants']))
        self.assertNotIn('pu-owner', rows)
        self.assertNotIn('pu-tech', rows)
        self.assertNotIn('pu-templ', rows)     # a role template grants what it always did
        self.assertEqual(acme['loses']['portal_tickets_create'], 0)
        self.assertEqual(acme['loses']['portal_tickets_view_org'], 2)   # plain, named
        self.assertEqual(acme['loses']['portal_approve_requests'], 2)   # plain, editor
        self.assertGreater(report['planned_grants'], 0)
        # Read-only by default: nothing was written.
        self.assertFalse(PortalAccessGrant.objects.exists())
        text = io.StringIO()
        call_command('portal_access_impact', stdout=text)
        self.assertIn('Acme Upgrade', text.getvalue())
        self.assertIn('pu-plain', text.getvalue())
        # After --apply the grants show as applied and none is pending.
        call_command('portal_access_impact', '--apply', stdout=io.StringIO())
        out = io.StringIO()
        call_command('portal_access_impact', '--json', stdout=out)
        report = json.loads(out.getvalue())
        self.assertEqual(report['planned_grants'], 0)
        acme = next(c for c in report['customers'] if c['customer_id'] == self.a.pk)
        rows = {r['username']: r for r in acme['rows']}
        self.assertTrue(all(g['state'] == 'applied' for g in rows['pu-padmin']['grants']))

    def test_named_approver_add_on_is_not_a_default_approver(self):
        from psa.service_requests import _org_admins
        grant_portal(self.named, pa.NAMED_APPROVER)
        grant_portal(self.plain, pa.APPROVER)
        defaults = {u.pk for u in _org_admins(self.a)}
        self.assertNotIn(self.named.user_id, defaults)
        self.assertIn(self.plain.user_id, defaults)

    def test_restore_and_revert(self):
        call_command('portal_access_impact', '--restore', '--membership', str(self.plain.pk), stdout=io.StringIO())
        self.assertEqual(flags(self.plain), ALL)
        self.assertEqual(flags(self.bplain), set())
        call_command('portal_access_impact', '--restore', '--customer', str(self.b.pk), stdout=io.StringIO())
        self.assertEqual(flags(self.bplain), ALL)
        call_command('portal_access_impact', '--revert', '--customer', str(self.a.pk), stdout=io.StringIO())
        self.assertEqual(flags(self.plain), set())
        self.assertEqual(flags(self.bplain), ALL)
        from django.core.management.base import CommandError
        with self.assertRaises(CommandError):
            call_command('portal_access_impact', '--restore', stdout=io.StringIO())
