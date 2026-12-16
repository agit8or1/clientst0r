"""Phase 152.7-152.10 (dashboard redesign, package D3): the operational widgets
in core/dashboard_ops.py — Needs attention ranking, grouping, scope and the
"View all" count; Client health from the stored health snapshots; Today's
schedule from the real appointment sources in the viewer's timezone; the
widget library; customer scoping for scoped technicians and portal users; and
query counts that do not grow with the data."""
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.db import connection
from django.template.loader import render_to_string
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core import dashboard_ops as ops
from core.models import Organization
from core.tests.test_dashboard_attention import _Base, _mk
from psa.tests._base import TEST_MIDDLEWARE


class _OpsBase(_Base):
    def req(self, user, org=None, key=None):
        """A request that went through the middleware (current customer,
        staff flags), for calling the builders directly."""
        self.login(user, org)
        if key is None:
            key = 'attention' if org is not None else 'g_attention'
        r = self.client.get(reverse('core:dashboard_widget', args=[key]))
        return r.wsgi_request

    def counted(self, request, fn, *args):
        """Queries `fn` runs inside a request context, as on a real page
        (core.middleware binds accounts.authz_cache, whose per-request memo
        holds the settings row and the technician-access rows)."""
        from accounts import authz_cache
        token = authz_cache.bind_request(request)
        try:
            with CaptureQueriesContext(connection) as ctx:
                fn(request, *args)
        finally:
            authz_cache.unbind(token)
        return len(ctx.captured_queries)

    def att(self, user, org=None, size=None, settings=None):
        request = self.req(user, org)
        self.assertTrue(ops.gate_attention(request))
        return ops.build_attention(request, org, size, settings)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AttentionRankingTests(_OpsBase):
    def test_tiers_never_let_routine_work_outrank_a_critical_ticket(self):
        from psa import attention as att
        from psa.models import PSAApproval
        now = timezone.now()
        a = self.org_a
        p1 = _mk(a, 'Mail server down P1', assigned=self.tech2, priority='P1', due=now + timedelta(days=2))
        low = _mk(a, 'Low priority unassigned', priority='P4', due=now + timedelta(days=5))
        routine = _mk(a, 'Routine approval', assigned=self.tech2, priority='P4', due=now + timedelta(days=5))
        PSAApproval.objects.create(organization=a, kind='other', object_type='psa.ticket', object_id=routine.pk,
                                   object_repr='Routine', requested_by=self.tech2, related_ticket=routine)
        w = self.att(self.root, size={'rows': 50}, settings={'scope': 'all'})
        order = [r['number'] for r in w['rows']]
        tiers = [r['tier'] for r in w['rows']]
        self.assertEqual(tiers, sorted(tiers), 'rows follow the urgency tiers')
        by = {r['number']: r for r in w['rows']}
        self.assertEqual(by[p1.ticket_number]['reason'], 'critical')
        self.assertEqual(by[self.t_breach.ticket_number]['reason'], 'critical')   # breached P1: critical first
        self.assertIn('sla_breached', [s['key'] for s in by[self.t_breach.ticket_number]['secondary']])
        self.assertEqual(by[routine.ticket_number]['reason'], 'approval')
        self.assertEqual(by[low.ticket_number]['reason'], 'unassigned')
        self.assertEqual(by[self.t_urgent.ticket_number]['reason'], 'high')
        for routine_num in (routine.ticket_number, low.ticket_number, self.t_appr.ticket_number):
            self.assertLess(order.index(p1.ticket_number), order.index(routine_num))
        # Tier 1 < 2 < 3 < 4 < 5 < 6 < 7 < 8, as in the owner's order.
        self.assertEqual([att.TIER[k] for k in att.ORDER], sorted(att.TIER[k] for k in att.ORDER))
        self.assertLess(att.RANK['critical'], att.RANK['sla_breached'])
        self.assertLess(att.RANK['high'], att.RANK['approval'])
        self.assertLess(att.RANK['customer_replied'], att.RANK['approval'])

    def test_open_site_outage_is_critical_whatever_the_priority(self):
        from psa.routing.models import AlertIncident
        t = _mk(self.org_a, 'Site offline', assigned=self.tech2, priority='P4',
                due=timezone.now() + timedelta(days=4))
        AlertIncident.objects.create(organization=self.org_a, site_key='hq', site_name='HQ', ticket=t,
                                     status='open', member_count=4)
        w = self.att(self.root, size={'rows': 50}, settings={'scope': 'all'})
        self.assertEqual(w['rows'][0]['reason'], 'critical')
        row = next(r for r in w['rows'] if r['number'] == t.ticket_number)
        self.assertEqual(row['reason'], 'critical')
        AlertIncident.objects.filter(ticket=t).update(status='resolved')
        w = self.att(self.root, size={'rows': 50}, settings={'scope': 'all'})
        self.assertNotIn(t.ticket_number, [r['number'] for r in w['rows']])

    def test_view_all_count_equals_the_destination_queue(self):
        for user, org, settings in ((self.root, None, {'scope': 'all'}), (self.dispatcher, None, {'scope': 'team'}),
                                    (self.tech, self.org_a, None), (self.root, self.org_a, {'scope': 'all'})):
            with self.subTest(user=user.username, org=getattr(org, 'name', None)):
                w = self.att(user, org, settings=settings)
                listed = self.list_numbers(w['more_url'])
                self.assertEqual(len(listed), w['total'])
                self.assertTrue(w['total'])
                # The rows shown are the head of that queue, in its order.
                shown = [r['number'] for r in w['rows']]
                self.assertEqual([n for n in listed if n in shown], shown)

    def test_size_aware_row_count(self):
        self.assertEqual(len(self.att(self.root, settings={'scope': 'all'})['rows']), ops.ATTENTION_ROWS)
        self.assertEqual(len(self.att(self.root, size={'rows': 2}, settings={'scope': 'all'})['rows']), 2)
        self.assertEqual(len(self.att(self.root, size={'w': 10, 'h': 16}, settings={'scope': 'all'})['rows']),
                         min(10, self.att(self.root, size={'rows': 50}, settings={'scope': 'all'})['total']))
        self.assertEqual(ops.fit_rows({'rows': 999}, 5, 15), 15)
        self.assertEqual(ops.fit_rows({'rows': 'x'}, 5), 5)
        self.assertEqual(ops.fit_rows(None, 3), 3)

    def test_recorded_duplicates_and_children_are_grouped(self):
        from psa.models import Ticket
        now = timezone.now()
        parent = _mk(self.org_a, 'Outage parent', assigned=self.tech2, priority='P1', due=now + timedelta(days=1))
        child = _mk(self.org_a, 'Outage child', assigned=self.tech2, priority='P1', due=now + timedelta(days=1))
        dup = _mk(self.org_a, 'Same outage again', assigned=self.tech2, priority='P1', due=now + timedelta(days=1))
        Ticket.objects.filter(pk=child.pk).update(parent_ticket=parent)
        Ticket.objects.filter(pk=dup.pk).update(duplicate_of=parent)
        w = self.att(self.root, size={'rows': 50}, settings={'scope': 'all'})
        nums = [r['number'] for r in w['rows']]
        group = {parent.ticket_number, child.ticket_number, dup.ticket_number}
        self.assertEqual(len(group & set(nums)), 1, 'one row for the incident')
        row = next(r for r in w['rows'] if r['number'] in group)
        self.assertEqual(row['related'], 2)
        # Same subject alone groups nothing.
        _mk(self.org_a, 'Outage parent', assigned=self.tech2, priority='P1', due=now + timedelta(days=1))
        w = self.att(self.root, size={'rows': 50}, settings={'scope': 'all'})
        self.assertEqual(sum(1 for r in w['rows'] if r['subject'] == 'Outage parent'), 2)
        # The queue still counts every ticket.
        self.assertEqual(len(self.list_numbers(w['more_url'])), w['total'])

    def test_scope_setting_is_limited_to_what_the_viewer_is_offered(self):
        w = self.att(self.dispatcher, settings={'scope': 'mine'})
        self.assertEqual(w['scope'], 'mine')
        w = self.att(self.dispatcher, settings={'scope': 'bogus'})
        self.assertEqual(w['scope'], 'team')
        w = self.att(self.tech, self.org_a, settings={'scope': 'all'})
        self.assertEqual(w['scope'], 'mine')
        self.assertEqual(w['scopes'], [])

    def test_scoped_technician_never_sees_another_customer(self):
        from django.core.exceptions import PermissionDenied
        w = self.att(self.tech, self.org_a, size={'rows': 50}, settings={'scope': 'all'})
        self.assertNotIn(self.t_b.ticket_number, [r['number'] for r in w['rows']])
        self.assertNotIn('Bravo', render_to_string('core/dashboard/_w_attention.html', {'w': w}))
        w = self.att(self.tech, None, size={'rows': 50}, settings={'scope': 'all'})
        self.assertNotIn(self.t_b.ticket_number, [r['number'] for r in w['rows']])
        # Bravo (a membership outside the client scope) and a customer the
        # technician has no link to: every builder refuses them, whoever
        # calls it (the middleware never selects them either).
        outside = Organization.objects.create(name='Attn Outside', slug='attn-outside')
        request = self.req(self.tech, self.org_b)
        self.assertNotEqual(getattr(request, 'current_organization', None), self.org_b)
        for org in (self.org_b, outside):
            for e in ops.CORE + tuple(ops.LIBRARY):
                with self.assertRaises(PermissionDenied, msg=e['key']):
                    e['build'](request, org, None, {})

    def test_portal_user_gets_no_operational_widget(self):
        request = self.req(self.customer, self.org_a)
        for gate in (ops.gate_attention, ops.gate_health):
            self.assertFalse(gate(request), gate.__name__)
        # 152.9 (owner 2026-12-16): customer users get their own Today's
        # schedule (CustomerScheduleTests), never the staff one.
        self.assertTrue(ops.gate_schedule(request))
        for e in ops.LIBRARY:
            with self.subTest(key=e['key']):
                self.assertFalse(e['gate'](request))

    def test_template_renders_compact_rows_without_inline_style(self):
        w = self.att(self.root, settings={'scope': 'all'})
        html = render_to_string('core/dashboard/_w_attention.html', {'w': w})
        self.assertIn('View all', html)
        self.assertIn(f'>{w["total"]}<', html)
        self.assertNotIn('style=', html)
        self.assertNotIn('<script', html)
        self.assertNotIn('att-head', html, 'no table headings')

    def test_query_count_does_not_grow_with_tickets(self):
        def count():
            return self.counted(self.req(self.root), ops.build_attention, None, {'rows': 5}, {'scope': 'all'})
        n = count()
        now = timezone.now()
        for i in range(12):
            _mk(self.org_a, f'More P1 {i}', assigned=self.tech, priority='P1', due=now - timedelta(minutes=i + 1))
        self.assertEqual(count(), n)


def _snapshot(client, overall_dims, date=None):
    """A stored snapshot with the given {dimension: value} (None = unknown)."""
    from health_score.models import CustomerHealthSnapshot, HealthScoreConfig
    cfg = HealthScoreConfig()
    dims = {}
    for key, value in overall_dims.items():
        status = cfg.status_for(value)
        dims[key] = {'key': key, 'label': key.title(), 'value': value, 'status': status, 'weight': 10,
                     'signals': [{'key': f'{key}_sig', 'label': f'{key.title()} signal', 'value': value,
                                  'status': status, 'weight': 1}],
                     'signals_scored': 1 if value is not None else 0, 'signals_total': 1}
    from health_score import scoring
    overall, status, known, total = scoring.overall_from(dims, cfg)
    return CustomerHealthSnapshot.objects.create(
        client=client, date=date or timezone.localdate(), overall=overall, status=status,
        known_dimensions=known, total_dimensions=total, dimensions=dims)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ClientHealthTests(_OpsBase):
    def setUp(self):
        _snapshot(self.org_a, {'technical': 40, 'security': 30}, timezone.localdate() - timedelta(days=1))
        _snapshot(self.org_a, {'technical': 45, 'security': 35})    # latest
        _snapshot(self.org_b, {'technical': 90, 'security': 95})
        self.org_c = Organization.objects.create(name='Attn Charlie', slug='attn-charlie')

    def test_lowest_first_same_score_as_the_health_pages(self):
        from health_score import present, scoring
        request = self.req(self.root)
        self.assertTrue(ops.gate_health(request))
        w = ops.build_health(request, None, {'rows': 10})
        names = [r['name'] for r in w['rows']]
        self.assertLess(names.index('Attn Alpha'), names.index('Attn Bravo Secret'))
        self.assertGreater(names.index('Attn Charlie'), names.index('Attn Bravo Secret'), 'no score: last')
        for org in (self.org_a, self.org_b):
            p = present.present(scoring.latest_snapshot(org), self.root, org)
            row = next(r for r in w['rows'] if r['pk'] == org.pk)
            self.assertEqual(row['value'], int(round(p['overall'])))
            self.assertEqual(row['status'], p['status'])
            self.assertEqual(row['url'], reverse('health_score:detail', args=[org.pk]))
        charlie = next(r for r in w['rows'] if r['pk'] == self.org_c.pk)
        self.assertIsNone(charlie['value'])
        self.assertFalse(charlie['computed'])
        self.assertEqual(charlie['status'], 'unknown')
        html = render_to_string('core/dashboard/_w_health.html', {'w': w})
        self.assertIn('Not calculated', html)
        self.assertNotIn('style=', html)

    def test_default_three_rows_and_size(self):
        request = self.req(self.root)
        self.assertLessEqual(len(ops.build_health(request, None)['rows']), ops.HEALTH_ROWS)
        self.assertEqual(len(ops.build_health(request, None, {'rows': 1})['rows']), 1)

    def test_scoped_technician_sees_only_reachable_clients(self):
        request = self.req(self.tech, self.org_a)
        self.assertTrue(ops.gate_health(request))
        w = ops.build_health(request, self.org_a)
        self.assertEqual(w['mode'], 'client')
        self.assertEqual(w['client'], 'Attn Alpha')
        # Global build for the same user: only Alpha.
        w = ops.build_health(request, None, {'rows': 20})
        self.assertEqual({r['name'] for r in w['rows']}, {'Attn Alpha'})

    def test_customer_view_lists_dimensions_lowest_first(self):
        request = self.req(self.root, self.org_a)
        w = ops.build_health(request, self.org_a, {'rows': 5})
        self.assertEqual([d['key'] for d in w['rows']], ['security', 'technical'])
        self.assertEqual(w['overall'], w['head']['value'])

    def test_query_count_does_not_grow_with_clients(self):
        def count(user):
            return self.counted(self.req(user), ops.build_health, None, {'rows': 3})
        n_root = count(self.root)
        n_disp = count(self.dispatcher)
        for i in range(8):
            o = Organization.objects.create(name=f'Health more {i}', slug=f'health-more-{i}')
            _snapshot(o, {'technical': 50 + i})
        self.assertEqual(count(self.root), n_root)
        self.assertEqual(count(self.dispatcher), n_disp)


def _tz_with_local_hour(hour=9):
    """A fixed-offset zone where it is about `hour` o'clock now, so a test's
    'later today' never crosses midnight."""
    now = timezone.now()
    offset = (hour - now.hour) % 24
    if offset > 12:
        offset -= 24
    # Etc/GMT signs are inverted: Etc/GMT-3 is UTC+3.
    name = 'UTC' if offset == 0 else f'Etc/GMT{"-" if offset > 0 else "+"}{abs(offset)}'
    return name, ZoneInfo(name)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class TodayScheduleTests(_OpsBase):
    def setUp(self):
        from psa.models import Ticket, TicketAppointment
        from scheduling.models import ScheduledTask, TaskAssignment
        self.tz_name, self.tz = _tz_with_local_hour(9)
        for u in (self.tech, self.dispatcher, self.root):
            u.profile.timezone = self.tz_name
            u.profile.save()
        now = timezone.now()

        def appt(ticket, tech, start_h, mode='remote', status='scheduled'):
            return TicketAppointment.objects.create(
                organization=ticket.organization, ticket=ticket, technician=tech, mode=mode, status=status,
                start=now + timedelta(hours=start_h), end=now + timedelta(hours=start_h + 1))
        self.a_visit = appt(self.t_quiet, self.tech, 3, mode='onsite')
        self.a_remote = appt(self.t_risk, self.tech, 1)
        self.a_cancelled = appt(self.t_replied, self.tech, 2, status='cancelled')
        self.a_other = appt(self.t_urgent, self.tech2, 4)
        self.a_bravo = appt(self.t_b, self.tech, 5)
        self.a_tomorrow = appt(self.t_held, self.tech, 30)
        Ticket.objects.filter(pk=self.t_quiet.pk).update(resolution_due_at=now + timedelta(hours=6))
        self.task = ScheduledTask.objects.create(organization=self.org_a, title='Patch window prep',
                                                 due_date=now + timedelta(hours=2, minutes=30))
        TaskAssignment.objects.create(task=self.task, user=self.tech)
        self.task_b = ScheduledTask.objects.create(organization=self.org_b, title='Bravo secret task',
                                                   due_date=now + timedelta(hours=2))
        TaskAssignment.objects.create(task=self.task_b, user=self.tech)

    def test_scoped_technician_today_in_their_timezone(self):
        request = self.req(self.tech, self.org_a)
        self.assertTrue(ops.gate_schedule(request))
        w = ops.build_schedule(request, self.org_a, {'rows': 20})
        titles = [r['title'] for r in w['rows']]
        self.assertEqual(w['scope'], 'mine')
        self.assertEqual(w['tz_name'], self.tz_name)
        self.assertIn(self.t_risk.subject, titles)
        self.assertIn(self.t_quiet.subject, titles)        # onsite visit (and its deadline)
        self.assertIn('Patch window prep', titles)
        self.assertNotIn(self.t_replied.subject, titles, 'cancelled excluded')
        self.assertNotIn(self.t_urgent.subject, titles, "another technician's")
        self.assertNotIn(self.t_held.subject, titles, 'tomorrow')
        self.assertNotIn(self.t_b.subject, titles, 'other customer')
        self.assertNotIn('Bravo secret task', titles)
        starts = [r['start'] for r in w['rows']]
        self.assertEqual(starts, sorted(starts))
        # The first appointment (t_risk's own SLA deadline may come earlier).
        first = next(r for r in w['rows'] if not r['deadline'])
        self.assertEqual(first['title'], self.t_risk.subject)
        self.assertEqual(first['start_hm'], self.a_remote.start.astimezone(self.tz).strftime('%H:%M'))
        visit = next(r for r in w['rows'] if r['kind'] == 'visit')
        self.assertEqual(visit['label'], 'Onsite visit')
        deadlines = [r for r in w['rows'] if r['deadline']]
        self.assertEqual({r['kind'] for r in deadlines}, {'deadline', 'task'})
        html = render_to_string('core/dashboard/_w_today.html', {'w': w})
        self.assertIn('dw-is-deadline', html)
        self.assertIn('Due', html)
        self.assertNotIn('style=', html)
        self.assertEqual(first['url'], reverse('psa:ticket_detail', args=[self.t_risk.ticket_number]))

    def test_global_view_has_no_other_customer_for_a_scoped_technician(self):
        request = self.req(self.tech, self.org_a)
        w = ops.build_schedule(request, None, {'rows': 20})
        titles = [r['title'] for r in w['rows']]
        self.assertNotIn(self.t_b.subject, titles)
        self.assertNotIn('Bravo secret task', titles)

    def test_dispatcher_everyone_and_three_rows_default(self):
        request = self.req(self.dispatcher)
        w = ops.build_schedule(request, None, settings={'scope': 'all'})
        self.assertEqual(w['scope'], 'all')
        self.assertEqual(len(w['rows']), ops.SCHEDULE_ROWS)
        self.assertGreater(w['more'], 0)
        w = ops.build_schedule(request, None, {'rows': 20}, {'scope': 'all'})
        titles = [r['title'] for r in w['rows']]
        self.assertIn(self.t_urgent.subject, titles)
        self.assertIn(self.t_b.subject, titles)
        task_row = next(r for r in w['rows'] if r['kind'] == 'task' and r['title'] == 'Patch window prep')
        self.assertIn(reverse('accounts:switch_organization', args=[self.org_a.pk]), task_row['url'])
        self.assertTrue(w['calendar_url'])

    def test_empty_today_names_the_next_item(self):
        from psa.models import TicketAppointment
        from scheduling.models import ScheduledTask
        from psa.models import Ticket
        TicketAppointment.objects.exclude(pk=self.a_tomorrow.pk).delete()
        ScheduledTask.objects.all().delete()
        Ticket.objects.update(resolution_due_at=None, first_response_due_at=None)
        request = self.req(self.tech, self.org_a)
        w = ops.build_schedule(request, self.org_a)
        self.assertEqual(w['rows'], [])
        self.assertIsNotNone(w['next'])
        self.assertEqual(w['next']['title'], self.t_held.subject)
        html = render_to_string('core/dashboard/_w_today.html', {'w': w})
        self.assertIn('Nothing else scheduled today', html)

    def test_query_count_does_not_grow_with_appointments(self):
        from psa.models import TicketAppointment

        def count():
            return self.counted(self.req(self.dispatcher), ops.build_schedule, None, {'rows': 20},
                                {'scope': 'all'})
        n = count()
        now = timezone.now()
        for i in range(6):
            TicketAppointment.objects.create(organization=self.org_a, ticket=self.t_quiet, technician=self.tech,
                                             start=now + timedelta(minutes=10 + i), end=now + timedelta(hours=2))
        self.assertEqual(count(), n)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CustomerScheduleTests(_OpsBase):
    """152.9 for customer users (owner 2026-12-16): only their own
    organization's appointments and visits on the tickets they may see (own
    tickets, or the organization's with portal_tickets_view_org), never
    internal tasks, alert-routing maintenance, SLA deadlines, technician names,
    dispatch notes or another customer; staff behaviour unchanged."""

    def setUp(self):
        from accounts.models import Membership, Role
        from django.contrib.auth.models import User
        from psa.models import TicketAppointment
        from psa.routing.models import AlertMaintenanceWindow
        from scheduling.models import ScheduledTask
        from core.tests.test_dashboard_roles import _role
        self.tz_name, self.tz = _tz_with_local_hour(9)
        self.cadmin = User.objects.create_user('attn_cadmin', 'cadmin@x.com', 'pw')
        Membership.objects.create(user=self.cadmin, organization=self.org_a, role=Role.EDITOR,
                                  role_template=_role('customer_admin'))
        # The dispatcher too: with the default zone, "now + 2 h" is tomorrow
        # after 22:00 UTC and the staff test lost its task and deadline rows.
        for u in (self.customer, self.cadmin, self.dispatcher):
            u.profile.timezone = self.tz_name
            u.profile.save()
        self.tech.first_name, self.tech.last_name = 'Tara', 'Techname'
        self.tech.save()
        now = timezone.now()
        self.own = _mk(self.org_a, 'Customer own printer visit', client_can_view=True, created_by=self.customer,
                       due=now + timedelta(hours=2))
        self.coworker = _mk(self.org_a, 'Coworker laptop call', client_can_view=True)
        self.internal = _mk(self.org_a, 'Internal only server work', client_can_view=False)
        self.bravo = _mk(self.org_b, 'Bravo shared visit', client_can_view=True)

        def appt(ticket, start_h, mode='remote', status='scheduled'):
            return TicketAppointment.objects.create(
                organization=ticket.organization, ticket=ticket, technician=self.tech, mode=mode, status=status,
                notes='dispatch secret note', start=now + timedelta(hours=start_h),
                end=now + timedelta(hours=start_h + 1))
        self.a_own = appt(self.own, 1, mode='onsite')
        self.a_coworker = appt(self.coworker, 2)
        appt(self.internal, 3)
        appt(self.bravo, 1)
        appt(self.coworker, 4, status='cancelled')
        ScheduledTask.objects.create(organization=self.org_a, title='Internal patch task',
                                     due_date=now + timedelta(hours=2))
        AlertMaintenanceWindow.objects.create(organization=self.org_a, reason='Routing suppression secret',
                                              starts_at=now + timedelta(hours=1), ends_at=now + timedelta(hours=2))

    def sched(self, user, settings=None, size=None):
        request = self.req(user, self.org_a, key='schedule')
        self.assertTrue(ops.gate_schedule(request))
        w = ops.build_schedule(request, self.org_a, size or {'rows': 20}, settings or {})
        return request, w

    def test_own_tickets_only_user_sees_their_own_and_no_toggle(self):
        _r, w = self.sched(self.customer, {'scope': 'all'})
        titles = [r['title'] for r in w['rows']]
        self.assertEqual(titles, [self.own.subject])
        self.assertEqual(w['scope'], 'mine')
        self.assertEqual(w['scopes'], [])
        self.assertTrue(w['customer_view'])
        self.assertEqual(w['tz_name'], self.tz_name)
        row = w['rows'][0]
        self.assertEqual(row['label'], 'Onsite visit')
        self.assertFalse(row['deadline'])
        self.assertEqual(row['who'], '')
        self.assertEqual(row['start_hm'], self.a_own.start.astimezone(self.tz).strftime('%H:%M'))

    def test_organization_wide_user_gets_everyone_and_mine(self):
        _r, w = self.sched(self.cadmin)
        self.assertEqual(w['scope'], 'all')
        self.assertEqual([s['key'] for s in w['scopes']], ['mine', 'all'])
        titles = [r['title'] for r in w['rows']]
        self.assertEqual(titles, [self.own.subject, self.coworker.subject])
        _r, w = self.sched(self.cadmin, {'scope': 'mine'})
        self.assertEqual(w['rows'], [])     # none of these tickets is theirs

    def test_no_internal_or_other_customer_item_ever(self):
        _r, w = self.sched(self.cadmin)
        html = render_to_string('core/dashboard/_w_today.html', {'w': w})
        for secret in ('Internal only server work', 'Bravo shared visit', 'Internal patch task',
                       'Routing suppression secret', 'dispatch secret note', 'Techname', 'Due',
                       'Attn Bravo Secret'):
            self.assertNotIn(secret, html)
        self.assertNotIn('style=', html)
        self.assertEqual({r['kind'] for r in w['rows']}, {'visit', 'appointment'})
        self.assertEqual(w['calendar_url'], '')

    def test_another_customer_is_refused(self):
        from django.core.exceptions import PermissionDenied
        request = self.req(self.customer, self.org_a, key='schedule')
        with self.assertRaises(PermissionDenied):
            ops.build_schedule(request, self.org_b, None, {})

    def test_links_open_the_ticket_page_the_customer_may_open(self):
        # Not a portal user (org_a has no portal): the customer-ruled ticket
        # page (psa.views._scoped_ticket_qs), never a staff-only list.
        _r, w = self.sched(self.customer)
        url = w['rows'][0]['url']
        self.assertEqual(url, reverse('psa:ticket_detail', args=[self.own.ticket_number]))
        self.login(self.customer, self.org_a)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.get(reverse('psa:ticket_detail',
                                                 args=[self.coworker.ticket_number])).status_code, 404)

    def test_widget_endpoint_and_friendly_empty_state(self):
        from psa.models import TicketAppointment
        TicketAppointment.objects.all().delete()
        self.login(self.customer, self.org_a)
        r = self.client.get(reverse('core:dashboard_widget', args=['schedule']))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'No visits, appointments or planned maintenance for your tickets today.')
        self.assertNotContains(r, 'Nothing else scheduled today')

    def test_staff_schedule_unchanged(self):
        request = self.req(self.dispatcher, self.org_a, key='schedule')
        w = ops.build_schedule(request, self.org_a, {'rows': 20}, {'scope': 'all'})
        kinds = {r['kind'] for r in w['rows']}
        self.assertTrue({'task', 'deadline'} <= kinds)
        self.assertNotIn('customer_view', w)
        self.assertIn('Internal only server work', [r['title'] for r in w['rows']])

    def test_default_customer_layout_has_schedule_with_tasks_fallback(self):
        from core import dashboard_layout as dl
        from core import dashboard_widgets as dw
        doc = dl.recommended(dw.PRESET_CUSTOMER, 'org')
        self.assertIn('schedule', [w['key'] for w in doc['widgets']])
        self.assertEqual(doc['fallbacks'].get('schedule'), ['tasks'])
        self.assertIn('schedule', dw._PRESETS[dw.PRESET_CUSTOMER])
        self.assertNotIn('schedule', dw.MSP_ONLY)
        # No PSA access → Upcoming tasks takes the cell.
        filled = dl.fill(doc['widgets'], lambda k: k != 'schedule', doc['fallbacks'])
        self.assertIn('tasks', [w['key'] for w in filled])

    def test_query_count_does_not_grow_with_appointments(self):
        from psa.models import TicketAppointment

        def count():
            request = self.req(self.cadmin, self.org_a, key='schedule')
            return self.counted(request, ops.build_schedule, self.org_a, {'rows': 20}, {})
        n = count()
        now = timezone.now()
        for i in range(6):
            TicketAppointment.objects.create(organization=self.org_a, ticket=self.coworker, technician=self.tech,
                                             start=now + timedelta(minutes=10 + i), end=now + timedelta(hours=2))
        self.assertEqual(count(), n)
        self.assertLessEqual(n, 25)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class WidgetLibraryTests(_OpsBase):
    def test_contract_names_exist(self):
        for name in ('gate_attention', 'build_attention', 'gate_health', 'build_health', 'gate_schedule',
                     'build_schedule', 'LIBRARY'):
            self.assertTrue(hasattr(ops, name), name)
        keys = set()
        for e in list(ops.CORE) + ops.LIBRARY:
            for f in ('key', 'label', 'gate', 'build', 'template', 'min_w', 'min_h', 'default_w', 'default_h'):
                self.assertIn(f, e)
            self.assertNotIn(e['key'], keys)
            keys.add(e['key'])
            self.assertLessEqual(e['min_w'], e['default_w'])
            self.assertLessEqual(e['min_h'], e['default_h'])
        self.assertEqual([e['key'] for e in ops.CORE], ['attention', 'health', 'schedule'])

    def test_every_library_widget_builds_and_renders_for_both_views(self):
        for org in (None, self.org_a):
            request = self.req(self.root, org)
            for e in ops.LIBRARY:
                with self.subTest(key=e['key'], org=getattr(org, 'name', None)):
                    if not e['gate'](request):
                        continue
                    ctx = e['build'](request, org, {'rows': 4}, {})
                    self.assertIsInstance(ctx, dict)
                    html = render_to_string(e['template'], {'w': ctx})
                    self.assertNotIn('style=', html)
                    self.assertNotIn('<script', html)

    def test_my_tickets_count_equals_its_list(self):
        request = self.req(self.tech, self.org_a)
        w = ops.build_my_tickets(request, self.org_a, {'rows': 2})
        self.assertEqual(len(self.list_numbers(w['more_url'])), w['total'])
        self.assertLessEqual(len(w['rows']), 2)

    def test_library_rows_stay_inside_the_scoped_technicians_customers(self):
        request = self.req(self.tech, self.org_a)
        for e in ops.LIBRARY:
            if not e['gate'](request):
                continue
            with self.subTest(key=e['key']):
                for org in (None, self.org_a):
                    html = render_to_string(e['template'], {'w': e['build'](request, org, {'rows': 20}, {})})
                    self.assertNotIn('Bravo', html)

    def test_workload_is_for_dispatchers(self):
        self.assertFalse(ops.gate_workload(self.req(self.tech, self.org_a)))
        self.assertTrue(ops.gate_workload(self.req(self.dispatcher)))

    def test_render_context_fails_closed(self):
        request = self.req(self.customer, self.org_a)
        self.assertIsNone(ops.render_context('attention', request, self.org_a))
        self.assertIsNone(ops.render_context('nope', request, self.org_a))
        request = self.req(self.root)
        self.assertIsNotNone(ops.render_context('attention', request, None, settings={'scope': 'x'}))

