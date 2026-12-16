"""Batch 2 (owner request 2026-12-09): the Needs attention panel on the Global
View and the selected-customer dashboard (core/dashboard_attention.py,
psa/attention.py), the ticket list filters it opens (?attention=, ?ascope=,
?due=today), the ticket preview, the saved-layout placement and the
figure-equals-list rule for every KPI and "View all" link."""
import json
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role
from core import dashboard_widgets as dw
from core.models import Organization
from core.tests.test_dashboard_roles import _role
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_global, _make_msp_tech, _setup_seed

User = get_user_model()


def _statuses():
    from psa.models import TicketStatus
    return (TicketStatus.objects.filter(is_terminal=False, pauses_sla=False).order_by('sort_order', 'pk').first(),
            TicketStatus.objects.filter(is_terminal=False, pauses_sla=True).order_by('sort_order', 'pk').first(),
            TicketStatus.objects.filter(is_terminal=True).order_by('sort_order', 'pk').first())


def _mk(org, subject, *, assigned=None, priority='P3', status=None, fr_done=True, due=None, **extra):
    """A ticket with exactly the SLA fields given (Ticket.save fills due dates
    on create, so they are set afterwards with update())."""
    from psa.models import Queue, Ticket, TicketPriority, TicketType
    running, _paused, _closed = _statuses()
    t = Ticket.objects.create(
        organization=org, subject=subject, queue=Queue.objects.first(),
        priority=TicketPriority.objects.get(code=priority), ticket_type=TicketType.objects.first(),
        status=status or running, assigned_to=assigned)
    now = timezone.now()
    fields = dict(first_response_at=(now - timedelta(hours=5)) if fr_done else None,
                  first_response_due_at=None, resolution_due_at=due)
    fields.update(extra)
    Ticket.objects.filter(pk=t.pk).update(**fields)
    t.refresh_from_db()
    return t


class _Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        from psa.models import PSAApproval, TicketReminder
        from service_intelligence.models import HeldReply, ReplyCheckRecord
        from tech_access.models import TechnicianGroup
        now = timezone.now()
        running, paused, closed = _statuses()
        cls.org_a = Organization.objects.create(name='Attn Alpha', slug='attn-alpha')
        cls.org_b = Organization.objects.create(name='Attn Bravo Secret', slug='attn-bravo')
        cls.root = User.objects.create_superuser('attn_root', 'r@x.com', 'pw')

        def staff(name, seed, orgs):
            u = _make_msp_tech(User.objects.create_user(name, f'{name}@x.com', 'pw'))
            u.profile.global_role_template = _role(seed)
            u.profile.save()
            for org in orgs:
                Membership.objects.create(user=u, organization=org, role=Role.EDITOR, role_template=_role(seed))
            return User.objects.get(pk=u.pk)

        cls.dispatcher = staff('attn_disp', 'service_manager', [cls.org_a, cls.org_b])
        cls.tech = staff('attn_tech', 'tech_l1', [cls.org_a, cls.org_b])
        # Restricted technician: client scope = Alpha only.
        cls.tech.profile.client_scope = 'selected'
        cls.tech.profile.save()
        cls.tech.profile.scope_organizations.set([cls.org_a])
        cls.tech2 = staff('attn_tech2', 'tech_l2', [cls.org_a, cls.org_b])
        cls.idle = staff('attn_idle', 'tech_l1', [cls.org_a])
        group = TechnicianGroup.objects.create(name='Attn Desk')
        group.members.add(cls.dispatcher, cls.tech)
        cls.customer = User.objects.create_user('attn_cust', 'c@x.com', 'pw')
        Membership.objects.create(user=cls.customer, organization=cls.org_a, role=Role.EDITOR,
                                  role_template=_role('customer_user'))

        a, t, t2 = cls.org_a, cls.tech, cls.tech2
        cls.t_breach = _mk(a, 'Breached P1', assigned=t, priority='P1', due=now - timedelta(hours=1))
        cls.t_risk = _mk(a, 'At risk soon', assigned=t, due=now + timedelta(minutes=30))
        cls.t_replied = _mk(a, 'Customer wrote back', assigned=t, due=now + timedelta(days=3),
                            last_client_response_at=now - timedelta(minutes=10))
        cls.t_unassigned = _mk(a, 'New nobody has', fr_done=False, due=now + timedelta(days=3))
        cls.t_urgent = _mk(a, 'High no SLA', assigned=t2, priority='P2')
        cls.t_escalated = _mk(a, 'Customer escalated', assigned=t2, due=now + timedelta(days=3),
                              escalated_at=now - timedelta(minutes=5))
        cls.t_paused = _mk(a, 'Paused breach', assigned=t, priority='P1', status=paused,
                           due=now - timedelta(hours=2))
        cls.t_closed = _mk(a, 'Closed breach', assigned=t, status=closed, due=now - timedelta(hours=2),
                           closed_at=now - timedelta(hours=1))
        cls.t_quiet = _mk(a, 'Quiet work', assigned=t, due=now + timedelta(days=3))
        cls.t_held = _mk(a, 'Held reply here', assigned=t2, due=now + timedelta(days=3))
        cls.t_appr = _mk(a, 'Approval waiting', assigned=t2, due=now + timedelta(days=3))
        cls.t_remind = _mk(a, 'Reminder due', assigned=t2, due=now + timedelta(days=3))
        cls.t_b = _mk(cls.org_b, 'Bravo breach secret', assigned=t2, due=now - timedelta(hours=3))
        rec = ReplyCheckRecord.objects.create(ticket=cls.t_held, user=t2, decision='held')
        HeldReply.objects.create(ticket=cls.t_held, author=t2, body='Please send me your password',
                                 check_record=rec)
        PSAApproval.objects.create(organization=a, kind='other', object_type='psa.ticket',
                                   object_id=cls.t_appr.pk, object_repr='Extra work',
                                   requested_by=t2, related_ticket=cls.t_appr)
        TicketReminder.objects.create(ticket=cls.t_remind, user=t, remind_at=now - timedelta(minutes=1))

    # -- helpers -------------------------------------------------------------
    def login(self, user, org=None):
        self.client.force_login(user)
        s = self.client.session
        s.pop('dash_landing_at', None)
        s['2fa_prompted'] = True
        if org is None:
            s.pop('current_organization_id', None)
            s['global_view_mode'] = True
        else:
            s['current_organization_id'] = org.pk
        s.save()

    def panel(self, key='g_attention', **params):
        # Every row (152.7 sends the rows that fit the cell; ?fit= asks for more).
        params.setdefault('fit', 25)
        url = reverse('core:dashboard_widget', args=[key])
        r = self.client.get(url, params)
        self.assertEqual(r.status_code, 200, r.content[:300])
        return r, r.context['w']

    def list_numbers(self, url):
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200, url)
        return [t.ticket_number for t in r.context['tickets']]

    def nums(self, rows):
        return [r['number'] for r in rows]


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AttentionReasonTests(_Base):
    def test_reasons_primary_secondary_and_exclusions(self):
        self.login(self.root)
        _r, w = self.panel(ascope='all')
        self.assertEqual(w['scope'], 'all')
        by = {r['number']: r for r in w['rows']}
        self.assertEqual(len(by), len(w['rows']), 'one row per ticket')
        # 152.7: a P1 is tier 1 (critical) even when its SLA is breached.
        self.assertEqual(by[self.t_breach.ticket_number]['reason'], 'critical')
        self.assertIn('sla_breached', [s['key'] for s in by[self.t_breach.ticket_number]['secondary']])
        self.assertEqual(by[self.t_risk.ticket_number]['reason'], 'sla_at_risk')
        self.assertEqual(by[self.t_replied.ticket_number]['reason'], 'customer_replied')
        self.assertEqual(by[self.t_unassigned.ticket_number]['reason'], 'unassigned')
        self.assertIn('first_response', [s['key'] for s in by[self.t_unassigned.ticket_number]['secondary']])
        self.assertEqual(by[self.t_urgent.ticket_number]['reason'], 'high')
        self.assertEqual(by[self.t_urgent.ticket_number]['deadline'], 'No SLA')
        self.assertEqual(by[self.t_escalated.ticket_number]['reason'], 'escalated')
        self.assertEqual(by[self.t_held.ticket_number]['reason'], 'held_reply')
        self.assertEqual(by[self.t_appr.ticket_number]['reason'], 'approval')
        # Paused clock, terminal status and quiet work: not here. The
        # reminder belongs to another technician: not the root's.
        for t in (self.t_paused, self.t_closed, self.t_quiet, self.t_remind):
            self.assertNotIn(t.ticket_number, by)
        # Breached in another customer: the superuser sees it.
        self.assertIn(self.t_b.ticket_number, by)

    def test_sort_is_deterministic_by_reason_rank(self):
        from psa.attention import RANK
        self.login(self.root)
        _r, w1 = self.panel(ascope='all')
        _r, w2 = self.panel(ascope='all')
        self.assertEqual(self.nums(w1['rows']), self.nums(w2['rows']))
        ranks = [RANK[r['reason']] for r in w1['rows']]
        self.assertEqual(ranks, sorted(ranks))
        # The breached P1 ranks as critical, ahead of the breached P3.
        nums = self.nums(w1['rows'])
        self.assertLess(nums.index(self.t_breach.ticket_number), nums.index(self.t_b.ticket_number))
        breached = [r['number'] for r in w1['rows'] if r['reason'] == 'sla_breached']
        self.assertEqual(breached, [self.t_b.ticket_number])

    def test_row_fields(self):
        self.login(self.root)
        _r, w = self.panel(ascope='all')
        row = next(r for r in w['rows'] if r['number'] == self.t_breach.ticket_number)
        self.assertEqual(row['customer'], 'Attn Alpha')
        self.assertEqual(row['priority'], 'P1')
        self.assertEqual(row['owner'], 'attn_tech')
        self.assertTrue(row['deadline'].endswith('overdue'))
        self.assertEqual(row['url'], reverse('psa:ticket_detail', args=[self.t_breach.ticket_number]))
        unassigned = next(r for r in w['rows'] if r['number'] == self.t_unassigned.ticket_number)
        self.assertEqual(unassigned['owner'], '')
        self.assertContains(_r, 'Unassigned')

    def test_paused_sla_clock_is_respected(self):
        # A paused ticket comes back only for an action owed now.
        self.login(self.root)
        from psa.models import Ticket
        Ticket.objects.filter(pk=self.t_paused.pk).update(escalated_at=timezone.now())
        _r, w = self.panel(ascope='all')
        row = next(r for r in w['rows'] if r['number'] == self.t_paused.ticket_number)
        self.assertEqual(row['reason'], 'escalated')
        self.assertEqual(row['deadline'], 'SLA paused')
        self.assertNotIn('sla_breached', [s['key'] for s in row['secondary']])
        self.assertNotIn('critical', [s['key'] for s in row['secondary']])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AttentionScopeTests(_Base):
    def test_administrator_defaults_to_all(self):
        self.login(self.root)
        _r, w = self.panel()
        self.assertEqual(w['scope'], 'all')
        self.assertEqual([s['key'] for s in w['scopes']], ['mine', 'team', 'all'])
        self.assertEqual(w['scope_label'], 'All clients')

    def test_dispatcher_defaults_to_team(self):
        self.login(self.dispatcher)
        _r, w = self.panel()
        self.assertEqual(w['scope'], 'team')
        nums = set(self.nums(w['rows']))
        # Team = the dispatcher, their access group (the technician) and
        # unassigned work; the other technician's tickets are under All.
        self.assertIn(self.t_breach.ticket_number, nums)
        self.assertIn(self.t_unassigned.ticket_number, nums)
        self.assertNotIn(self.t_urgent.ticket_number, nums)
        _r, w = self.panel(ascope='all')
        self.assertIn(self.t_urgent.ticket_number, set(self.nums(w['rows'])))

    def test_restricted_technician_sees_mine_only_in_scope(self):
        # A client-scoped technician has no Global View (CurrentOrganization
        # middleware opens their first client); the old global key is an
        # alias of the one panel, which shows that client only.
        self.login(self.tech)
        r = self.client.get(reverse('core:dashboard_widget', args=['g_attention']))
        if r.status_code == 200:
            self.assertNotIn(self.t_b.ticket_number, self.nums(r.context['w']['rows']))
        else:
            self.assertEqual(r.status_code, 404)
        self.login(self.tech, self.org_a)
        _r, w = self.panel('attention')
        self.assertEqual(w['scope'], 'mine')
        self.assertEqual(w['scopes'], [])
        self.assertEqual(w['scope_label'], 'Attn Alpha')
        self.assertNotIn(self.t_b.ticket_number, self.nums(w['rows']))
        # Asking for Bravo (outside the client scope) still shows Alpha.
        self.login(self.tech, self.org_b)
        _r, w = self.panel('attention', ascope='all')
        self.assertEqual(w['scope_label'], 'Attn Alpha')
        self.assertNotIn(self.t_b.ticket_number, self.nums(w['rows']))
        nums = set(self.nums(w['rows']))
        self.assertEqual(nums, {self.t_breach.ticket_number, self.t_risk.ticket_number,
                                self.t_replied.ticket_number, self.t_remind.ticket_number})
        remind = next(r for r in w['rows'] if r['number'] == self.t_remind.ticket_number)
        self.assertEqual(remind['reason'], 'followup')
        # Asking for All is ignored: technicians get Mine.
        _r, w = self.panel('attention', ascope='all')
        self.assertEqual(w['scope'], 'mine')
        self.assertNotIn(self.t_b.ticket_number, set(self.nums(w['rows'])))

    def test_customer_dashboard_panel_is_that_customer(self):
        self.login(self.root, self.org_b)
        _r, w = self.panel('attention', ascope='all')
        self.assertEqual(self.nums(w['rows']), [self.t_b.ticket_number])
        self.assertEqual(w['scope_label'], 'Attn Bravo Secret')
        self.assertIn(f'client={self.org_b.pk}', w['more_url'])
        # Phase 152: 'g_attention' is the old name of the one panel (an
        # alias), so it answers with this customer's panel too.
        r = self.client.get(reverse('core:dashboard_widget', args=['g_attention']), {'ascope': 'all'})
        self.assertEqual(self.nums(r.context['w']['rows']), [self.t_b.ticket_number])

    def test_portal_user_never_gets_the_panel(self):
        self.login(self.customer, self.org_a)
        for key in ('attention', 'g_attention'):
            self.assertEqual(self.client.get(reverse('core:dashboard_widget', args=[key])).status_code, 404)
        r = self.client.get(reverse('core:dashboard'))
        self.assertNotContains(r, 'data-key="attention"')
        self.assertEqual(self.client.get(
            reverse('psa:ticket_preview', args=[self.t_breach.ticket_number])).status_code, 404)
        # The list filter is only a filter: a customer user's list stays theirs.
        r = self.client.get(reverse('psa:ticket_list') + '?attention=any&ascope=all')
        self.assertEqual(r.status_code, 200)
        self.assertFalse([t for t in r.context['tickets'] if not t.client_can_view])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AttentionCountsMatchListTests(_Base):
    """Every action count and "View all" equals the rows of the list it opens."""

    def check(self, w):
        # (Per-reason counts were dropped by 152.7; when present they match.)
        for c in w.get('chips') or ():
            with self.subTest(chip=c['key']):
                self.assertEqual(len(self.list_numbers(c['url'])), c['count'])
        listed = self.list_numbers(w['more_url'])
        self.assertEqual(len(listed), w['total'])
        # Same order as the panel.
        self.assertEqual(listed[:len(w['rows'])], self.nums(w['rows']))

    def test_administrator_all(self):
        self.login(self.root)
        self.check(self.panel(ascope='all')[1])

    def test_dispatcher_team(self):
        self.login(self.dispatcher)
        self.check(self.panel(ascope='team')[1])

    def test_restricted_technician_mine(self):
        self.login(self.tech, self.org_a)
        self.check(self.panel('attention')[1])

    def test_customer_dashboard(self):
        self.login(self.root, self.org_a)
        self.check(self.panel('attention', ascope='all')[1])

    def test_customer_kpis_open_their_exact_list(self):
        self.login(self.dispatcher, self.org_a)
        for key in ('kpi_my_open', 'kpi_sla_risk', 'kpi_overdue', 'kpi_unassigned', 'kpi_escalated',
                    'kpi_due_today'):
            r = self.client.get(reverse('core:dashboard_widget', args=[key]))
            self.assertEqual(r.status_code, 200, key)
            k = r.context['w']
            with self.subTest(kpi=key):
                self.assertEqual(len(self.list_numbers(k['href'])), k['value'])

    def test_due_today_opens_due_today_not_every_open_ticket(self):
        from psa.models import Ticket
        from psa.my_work import end_of_today
        now = timezone.now()
        half = now + (end_of_today(now) - now) / 2
        Ticket.objects.filter(pk=self.t_quiet.pk).update(resolution_due_at=half)
        self.login(self.dispatcher, self.org_a)
        r = self.client.get(reverse('core:dashboard_widget', args=['kpi_due_today']))
        k = r.context['w']
        self.assertIn('due=today', k['href'])
        listed = self.list_numbers(k['href'])
        self.assertEqual(len(listed), k['value'])
        self.assertIn(self.t_quiet.ticket_number, listed)
        self.assertNotIn(self.t_replied.ticket_number, listed)   # due in three days
        self.assertLess(len(listed), len(self.list_numbers(
            reverse('psa:ticket_list') + f'?client={self.org_a.pk}&queue=open')))

    def test_global_kpis_open_their_exact_list(self):
        self.login(self.dispatcher)
        for key in ('g_kpi_open', 'g_kpi_unassigned', 'g_kpi_sla_risk', 'g_kpi_breached'):
            r = self.client.get(reverse('core:dashboard_widget', args=[key]))
            self.assertEqual(r.status_code, 200, key)
            k = r.context['w']
            with self.subTest(kpi=key):
                self.assertEqual(len(self.list_numbers(k['href'])), k['value'])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AttentionStatesTests(_Base):
    def test_empty_state(self):
        self.login(self.idle)
        r, w = self.panel()
        self.assertEqual(w['total'], 0)
        self.assertContains(r, 'Nothing needs you right now')
        self.assertContains(r, 'Shown here: tickets assigned to you')

    def test_one_failing_source_shows_a_warning_and_the_rest(self):
        self.login(self.root)
        with mock.patch('psa.attention._held_ids', side_effect=RuntimeError('boom')):
            r, w = self.panel(ascope='all')
        self.assertEqual(w['errors'], ['held replies'])
        self.assertContains(r, 'Could not check held replies')
        self.assertIn(self.t_breach.ticket_number, self.nums(w['rows']))
        self.assertNotIn(self.t_held.ticket_number, self.nums(w['rows']))

    def test_panel_failure_is_an_error_state_page_still_renders(self):
        self.login(self.root)
        with mock.patch('psa.attention.prepare', side_effect=RuntimeError('boom')):
            r = self.client.get(reverse('core:dashboard_widget', args=['g_attention']))
            self.assertEqual(r.status_code, 500)
            page = self.client.get(reverse('core:dashboard'))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'data-key="attention"')

    def test_query_count_does_not_grow_with_tickets(self):
        self.login(self.root)
        url = reverse('core:dashboard_widget', args=['g_attention'])
        self.client.get(url)
        with CaptureQueriesContext(connection) as ctx:
            self.client.get(url)
        n = len(ctx.captured_queries)
        now = timezone.now()
        for i in range(15):
            _mk(self.org_a, f'More breach {i}', assigned=self.tech, due=now - timedelta(minutes=i + 1))
        with CaptureQueriesContext(connection) as ctx:
            self.client.get(url)
        self.assertEqual(len(ctx.captured_queries), n)
        self.assertLessEqual(n, 40)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AttentionLayoutTests(_Base):
    def grid(self, r):
        return [p.key for p in r.context['grid']]

    def test_panel_on_both_dashboards(self):
        # Phase 152.3: the recommended grid puts Needs attention right of the
        # client map (10 of 24 columns), not first and full width.
        self.login(self.dispatcher, self.org_a)
        r = self.client.get(reverse('core:dashboard'))
        att = next(p for p in r.context['grid'] if p.key == 'attention')
        self.assertEqual((att.x, att.y, att.w, att.h), (14, 0, 10, 8))
        self.login(self.dispatcher)
        r = self.client.get(reverse('core:dashboard'))
        self.assertIn('attention', self.grid(r))

    def test_saved_v1_layout_gets_the_panel_first_and_keeps_its_arrangement(self):
        # A version 1 layout saved before the panel existed: the upgrade
        # still puts it first (as the old dashboard did) and keeps the rest.
        p = self.dispatcher.profile
        p.dashboard_layout = {'order': ['sla_overview', 'workload', 'unassigned_queue'],
                              'hidden': ['unassigned_queue'], 'sizes': {'sla_overview': 2}}
        p.dashboard_global_layout = {'order': ['g_monitors_down', 'g_top_clients'], 'hidden': [], 'sizes': {}}
        p.save()
        self.login(self.dispatcher, self.org_a)
        r = self.client.get(reverse('core:dashboard'))
        self.assertEqual(r.context['layout_source'], 'personal')
        grid = self.grid(r)
        self.assertEqual(grid[:3], ['attention', 'sla_overview', 'workload'])
        self.assertNotIn('unassigned_queue', grid)
        self.assertIn('unassigned_queue', [x.key for x in r.context['grid_hidden']])
        self.assertEqual(next(x.w for x in r.context['grid'] if x.key == 'sla_overview'), 16)
        self.login(self.dispatcher)
        self.assertEqual(self.grid(self.client.get(reverse('core:dashboard')))[:3],
                         ['attention', 'g_monitors_down', 'g_top_clients'])

    def test_a_layout_that_lists_the_panel_keeps_its_place(self):
        p = self.dispatcher.profile
        p.dashboard_layout = {'order': ['sla_overview', 'attention'], 'hidden': [], 'sizes': {}}
        p.save()
        self.login(self.dispatcher, self.org_a)
        self.assertEqual(self.grid(self.client.get(reverse('core:dashboard')))[:2], ['sla_overview', 'attention'])
        p.dashboard_layout = {'order': ['attention'], 'hidden': ['attention'], 'sizes': {}}
        p.save()
        self.assertNotIn('attention', self.grid(self.client.get(reverse('core:dashboard'))))

    def test_layout_save_accepts_the_panel(self):
        from core import dashboard_layout as dl
        self.login(self.dispatcher, self.org_a)
        layout = {'order': ['my_queue', 'attention'], 'hidden': [], 'sizes': {'attention': 3}}
        r = self.client.post(reverse('core:dashboard_layout_save'), json.dumps({'layout': layout}),
                             content_type='application/json')
        self.assertEqual(r.status_code, 200)
        self.dispatcher.profile.refresh_from_db()
        doc = dl.view_doc(self.dispatcher.profile.dashboard_layout_v2, 'org')
        shown = [w['key'] for w in sorted(doc['widgets'], key=lambda w: (w['y'], w['x'])) if w['visible']]
        self.assertEqual(shown[:2], ['my_queue', 'attention'])

    def test_presets(self):
        from core import dashboard_layout as dl
        for preset in (dw.PRESET_ADMIN, dw.PRESET_MANAGER, dw.PRESET_L1, dw.PRESET_L2, dw.PRESET_L3,
                       dw.PRESET_GLOBAL):
            doc = dl.recommended(preset, 'global' if preset == dw.PRESET_GLOBAL else 'org')
            self.assertIn('attention', [w['key'] for w in doc['widgets']], preset)
        self.assertNotIn('attention', [w['key'] for w in dl.recommended(dw.PRESET_CUSTOMER, 'org')['widgets']])
        self.assertIn('attention', dw.MSP_ONLY)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class TicketPreviewTests(_Base):
    def test_preview_shows_reason_and_facts(self):
        self.login(self.root)
        r = self.client.get(reverse('psa:ticket_preview', args=[self.t_breach.ticket_number]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Breached P1')
        self.assertContains(r, 'Restore service')
        self.assertContains(r, 'Attn Alpha')
        self.assertContains(r, reverse('psa:ticket_detail', args=[self.t_breach.ticket_number]))

    def test_preview_respects_client_scope(self):
        self.login(self.tech)
        self.assertEqual(self.client.get(
            reverse('psa:ticket_preview', args=[self.t_b.ticket_number])).status_code, 404)
        self.assertEqual(self.client.get(
            reverse('psa:ticket_preview', args=[self.t_quiet.ticket_number])).status_code, 200)

    def test_preview_changes_nothing(self):
        from psa.models import Ticket
        before = Ticket.objects.filter(pk=self.t_breach.pk).values().get()
        self.login(self.root)
        self.client.get(reverse('psa:ticket_preview', args=[self.t_breach.ticket_number]))
        self.assertEqual(Ticket.objects.filter(pk=self.t_breach.pk).values().get(), before)
