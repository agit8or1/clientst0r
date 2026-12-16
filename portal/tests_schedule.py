"""Phase 152.9 for portal users (owner 2026-12-16): today's schedule on the
portal home (portal.views._today_schedule, portal.schedule).

Two portal-enabled customers; a standard contact (own tickets only), a
customer administrator (organization's tickets), and a contact of the other
customer. Appointments on own / coworker / internal-only / other-customer
tickets, a cancelled one, internal scheduled tasks, alert-routing maintenance
and status-page maintenance."""
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role, RoleTemplate
from core.models import Organization, SystemSetting
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech, _setup_seed


def _tz_with_local_hour(hour=9):
    now = timezone.now()
    offset = (hour - now.hour) % 24
    if offset > 12:
        offset -= 24
    name = 'UTC' if offset == 0 else f'Etc/GMT{"-" if offset > 0 else "+"}{abs(offset)}'
    return name, ZoneInfo(name)


def _role(seed):
    from accounts.role_seeds import seed_builtin_roles
    row = RoleTemplate.objects.filter(seed_key=seed, organization__isnull=True).first()
    if row is None:
        seed_builtin_roles(RoleTemplate)
        row = RoleTemplate.objects.get(seed_key=seed, organization__isnull=True)
    return row


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PortalTodayScheduleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from psa.models import ClientPSASettings, Queue, Ticket, TicketPriority, TicketStatus, TicketType
        _setup_seed()
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.save()
        cls.a = Organization.objects.create(name='Sched Acme', slug='ps-acme')
        cls.b = Organization.objects.create(name='Sched Beta Secret', slug='ps-beta')
        for o in (cls.a, cls.b):
            ClientPSASettings.objects.create(organization=o, portal_enabled=True, enabled=True)
        cls.tz_name, cls.tz = _tz_with_local_hour(9)

        def member(name, org, seed):
            u = User.objects.create_user(f'ps-{name}', f'{name}@{org.slug}.test', 'pw')
            u.profile.timezone = cls.tz_name
            u.profile.save()
            Membership.objects.create(user=u, organization=org, role=Role.READONLY, role_template=_role(seed))
            return u

        cls.std = member('std', cls.a, 'customer_user')
        cls.admin = member('admin', cls.a, 'customer_admin')
        cls.bob = member('bob', cls.b, 'customer_admin')
        cls.tech = _make_msp_tech(User.objects.create_user('ps-tech', 'tech@msp.test', 'pw',
                                                           first_name='Tara', last_name='Techname'))
        base = dict(queue=Queue.objects.filter(is_active=True).first(),
                    priority=TicketPriority.objects.first(), ticket_type=TicketType.objects.first(),
                    status=TicketStatus.objects.filter(is_terminal=False).first(), assigned_to=cls.tech)
        cls.own = Ticket.objects.create(organization=cls.a, subject='Std own printer visit', client_can_view=True,
                                        created_by=cls.std, **base)
        cls.admin_own = Ticket.objects.create(organization=cls.a, subject='Admin own firewall call',
                                              client_can_view=True, requester_email='admin@ps-acme.test', **base)
        cls.internal = Ticket.objects.create(organization=cls.a, subject='Internal only server work',
                                             client_can_view=False, **base)
        cls.beta = Ticket.objects.create(organization=cls.b, subject='Beta shared visit', client_can_view=True,
                                         created_by=cls.bob, **base)

    def setUp(self):
        from psa.models import TicketAppointment
        from psa.routing.models import AlertMaintenanceWindow
        from scheduling.models import ScheduledTask
        from statuspage.models import MaintenanceWindow, StatusPage
        now = timezone.now()

        def appt(ticket, start_h, mode='remote', status='scheduled'):
            return TicketAppointment.objects.create(
                organization=ticket.organization, ticket=ticket, technician=self.tech, mode=mode, status=status,
                notes='dispatch secret note', start=now + timedelta(hours=start_h),
                end=now + timedelta(hours=start_h + 1))
        self.a_own = appt(self.own, 1, mode='onsite')
        self.a_admin = appt(self.admin_own, 2)
        appt(self.internal, 1)
        appt(self.beta, 1)
        appt(self.own, 3, status='cancelled')
        ScheduledTask.objects.create(organization=self.a, title='Internal patch task',
                                     due_date=now + timedelta(hours=2))
        AlertMaintenanceWindow.objects.create(organization=self.a, reason='Routing suppression secret',
                                              starts_at=now + timedelta(hours=1), ends_at=now + timedelta(hours=2))
        page_a = StatusPage.objects.create(title='Acme status', organization=self.a, is_enabled=True,
                                           visibility=StatusPage.VISIBILITY_PORTAL)
        page_b = StatusPage.objects.create(title='Beta status', organization=self.b, is_enabled=True,
                                           visibility=StatusPage.VISIBILITY_PORTAL)
        self.maint = MaintenanceWindow.objects.create(page=page_a, title='Firewall upgrade tonight',
                                                      starts_at=now + timedelta(hours=1, minutes=30),
                                                      ends_at=now + timedelta(hours=2))
        MaintenanceWindow.objects.create(page=page_a, title='Called off work', is_cancelled=True,
                                         starts_at=now + timedelta(hours=1), ends_at=now + timedelta(hours=2))
        MaintenanceWindow.objects.create(page=page_b, title='Beta maintenance secret',
                                         starts_at=now + timedelta(hours=1), ends_at=now + timedelta(hours=2))

    def home(self, user, **params):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        r = c.get(reverse('portal:ticket_list'), params)
        self.assertEqual(r.status_code, 200)
        return r, r.context['schedule']

    def titles(self, w):
        return [r['title'] for r in w['rows']]

    def test_own_tickets_user_sees_own_visit_and_maintenance_no_toggle(self):
        r, w = self.home(self.std, sched='all')
        self.assertEqual(w['scope'], 'mine')
        self.assertEqual(w['scopes'], [])
        self.assertEqual(self.titles(w), [self.own.subject, 'Firewall upgrade tonight'])
        self.assertEqual(w['tz_name'], self.tz_name)
        self.assertEqual(w['rows'][0]['start_hm'], self.a_own.start.astimezone(self.tz).strftime('%H:%M'))
        self.assertContains(r, "Today's schedule")
        self.assertNotContains(r, 'Whose tickets')

    def test_organization_wide_user_toggles_mine_and_everyone(self):
        r, w = self.home(self.admin)
        self.assertEqual(w['scope'], 'all')
        self.assertEqual(self.titles(w), [self.own.subject, 'Firewall upgrade tonight', self.admin_own.subject])
        self.assertContains(r, 'href="?sched=mine"')
        _r, w = self.home(self.admin, sched='mine', status='open')
        self.assertEqual(self.titles(w), ['Firewall upgrade tonight', self.admin_own.subject])
        self.assertEqual([s['href'] for s in w['scopes']], ['?sched=mine&status=open', '?sched=all&status=open'])

    def test_never_internal_or_another_customer(self):
        for user in (self.std, self.admin):
            r, w = self.home(user)
            body = r.content.decode()
            sched = body[body.index('portal-sched'):body.index('</section>')]
            for secret in ('Internal only server work', 'Beta shared visit', 'Beta maintenance secret',
                           'Internal patch task', 'Routing suppression secret', 'dispatch secret note',
                           'Techname', 'Called off work', 'Sched Beta Secret'):
                self.assertNotIn(secret, sched, (user.username, secret))
            self.assertNotIn('style=', sched)
        _r, w = self.home(self.bob)
        self.assertEqual(sorted(self.titles(w)), ['Beta maintenance secret', self.beta.subject])

    def test_links_are_portal_pages_the_user_can_open(self):
        c = Client()
        c.force_login(self.std)
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        w = c.get(reverse('portal:ticket_list')).context['schedule']
        urls = [r['url'] for r in w['rows']]
        self.assertEqual(urls, [reverse('portal:ticket_detail', args=[self.own.ticket_number]),
                                reverse('portal:status')])
        for url in urls:
            self.assertTrue(url.startswith('/portal/'))
            self.assertEqual(c.get(url).status_code, 200, url)

    def test_friendly_empty_state_names_the_next_visit(self):
        from psa.models import TicketAppointment
        from statuspage.models import MaintenanceWindow
        MaintenanceWindow.objects.all().delete()
        TicketAppointment.objects.all().delete()
        r, w = self.home(self.std)
        self.assertContains(r, 'No visits, appointments or planned maintenance on your tickets today.')
        self.assertIsNone(w['next'])
        later = timezone.now() + timedelta(days=2)
        TicketAppointment.objects.create(organization=self.a, ticket=self.own, technician=self.tech,
                                         start=later, end=later + timedelta(hours=1))
        r, w = self.home(self.std)
        self.assertEqual(w['next']['title'], self.own.subject)
        self.assertContains(r, 'Next:')

    def test_query_count_does_not_grow_with_appointments(self):
        from psa.models import TicketAppointment
        from portal import schedule as ps
        from portal.views import portal_tickets
        from types import SimpleNamespace
        m = Membership.objects.get(user=self.admin)

        def count():
            req = SimpleNamespace(user=self.admin, portal_membership=m)
            with CaptureQueriesContext(connection) as ctx:
                ps.build(self.admin, [m], portal_tickets(req), scope='all', offered=('mine', 'all'),
                         ticket_url=lambda n: n, maintenance_orgs=[self.a], maintenance_url='/portal/status/')
            return len(ctx.captured_queries)
        count()  # warm the per-process caches (role permissions, settings)
        n = count()
        now = timezone.now()
        for i in range(6):
            TicketAppointment.objects.create(organization=self.a, ticket=self.own, technician=self.tech,
                                             start=now + timedelta(minutes=10 + i), end=now + timedelta(hours=2))
        self.assertEqual(count(), n)
        self.assertLessEqual(n, 10)

    def test_portal_user_never_reaches_the_staff_dashboard(self):
        c = Client()
        c.force_login(self.std)
        r = c.get(reverse('core:dashboard_widget', args=['schedule']))
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r['Location'].endswith(reverse('portal:ticket_list')))
