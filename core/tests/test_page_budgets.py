"""Page cost budgets: how many queries the busiest pages may run.

Each page has a ceiling (measured count plus a little headroom) for a
superuser and for an MSP technician, so a new feature that adds a query per
row, per membership or per widget fails here instead of quietly slowing every
page load. A ceiling that is now too low after a deliberate addition is
raised in the same change, with the reason.

The scaling tests are the stronger guard: the ticket list, the ticket page and
a technician's pages must run the same number of queries whatever the number
of rows (tickets, time entries, charges) or customer memberships.

The rendered-HTML cache for the sidebar sections and the settings workspace
(core.nav_cache.group_html / settings_menu_html) is checked against a render
with the cache off, cold and warm, for every kind of user.
"""
import re
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, RoleTemplate
from core import nav_cache
from core.models import Organization
from core.tests.test_navbar_grouping import ALL_FLAGS, TEST_MIDDLEWARE

User = get_user_model()

# Ceilings per page: (superuser, MSP technician). Measured on v3.17.754 +
# the second performance pass, with a few queries of headroom. 113.7 added
# My Work, the client workspace, the dispatch board, the palette (full and
# the per-page star check) and global search, measured on the fixture below
# (several technicians, tickets with work, assets, agreements with approved
# time), and lowered the ticket page after the per-request memo of the
# technician-access rows (tech_access/request_cache.py).
# 117.1 (v3.17.890): the technician column is measured for a technician
# with an explicit global role (every permission, every customer) instead of
# the role-less technician whose memberships used to act everywhere; the
# role's row is read and its wider features drawn (+1 to +4 per page, a
# constant: QueriesDoNotGrowWithRowsTests still holds).
BUDGETS = {
    # 51.125 (v3.17.NEXT): lowered where duplicate reads were removed (the
    # audit trail's client, request-memoized settings, the dashboard profile
    # and "My open tickets" count, the network links, the forecast's block
    # balances, the ledger accounts, the dispatch technician list), by the
    # reduction measured on this fixture (superuser / technician, the
    # technician exactly as PageQueryBudgetTests logs in):
    # dashboard 20/26 -> 18/24, asset list 22/25 -> 21/24, integrations
    # 26/29 -> 24/27, ticket 99/102 -> 98/101, Ready for Billing tech 32 -> 31,
    # My Work 55/59 -> 54/58, client workspace 64/67 -> 60/63, dispatch
    # 41/44 -> 40/43. The superuser's Ready for Billing ceiling is kept: its
    # saving depends on agreements with a ledger in the selected client.
    # 113.7 (2026-12-08): every ceiling lowered after the page-frame pass —
    # the settings row read once per request (core.portal_surface hands it to
    # the request memo), the client switcher and quick actions built once per
    # request even when {% page_header %} renders a partial, membership rows
    # without an extra query for additional roles when there are none, access
    # group grants kept between requests by authorization generation
    # (accounts.access_groups), and no savepoint around the generation read
    # once the table is known. Measured (superuser, technician) before -> after
    # on the fixture below; ceilings are the new counts plus a little headroom.
    'psa:ticket_list': (24, 28),                  # 26/33 -> 22/26
    # 51.150: 18/24 -> 13/24 measured (the administrator preset dropped from
    # five page-built panels to Needs attention plus three; no greeting).
    'core:dashboard': (16, 25),                   # 23/31 -> 20/26; 51.125 -2; 51.150; 152.5 +1 (Critical / high figure's priority filter)
    'assets:asset_list': (21, 25),                # 24/31 -> 20/24; 51.125 -1
    'docs:document_list': (17, 20),               # 19/24 -> 15/17; 117.1 tech +1
    'integrations:integration_list': (26, 28),    # 29/33 -> 26/28; 51.125 -2
    # 116.20 (v3.17.871): +1 for the technician — the ticket's roadmap items
    # ("From the technology roadmap" link, customer360_roadmap.roadmap_origin).
    # 113.7 (2026-12-08): 104/109 -> 92/94 — the agreements read once for the
    # estimate, its forecast and the agreement picker, "similar tickets" scored
    # on subjects with their statuses read with the matches, the inventory read
    # once for the kit and stock pickers, plus the page-frame pass above.
    # 3.17.885: +4 for extra work requests, stock items, site visits and billing queue decisions
    # (the prepaid plan now reads its contract once per page).
    # 51.90 (v3.17.888): +1 — the RMM summary checks containment, explicit
    # denies and deny overrides (integrations.rmm_visibility), one query.
    # 153.72 (OPT-004): 98/101 -> 94/97 measured; plan() sums the pre-read postings of each pending
    # entry instead of a query per entry, and summary() reuses the blocks and account plan() read.
    'psa:ticket_detail': (95, 98),                # 117.1 tech +2; 51.125 -1; 153.72 -4; 109.3 +1 (M365 proposal link: one EXISTS)
    'psa:billing_review': (21, 32),               # 23/38 -> 19/31; 51.125 tech -1
    'connect:index': (20, None),                  # 21 -> 18
    'vault:password_list': (12, 15),              # 14/20 -> 10/13
    'core:settings_home': (12, 14),               # 13/17 -> 10/12
    'psa:my_work': (57, 59),                      # 60/62 -> 56/55; 117.1 tech +3; 51.125 -1
    # 116.23: +2 fixed lookups (memoized per request) — the customer's profile
    # template (which tabs stay under More) and the custom sections that apply.
    'accounts:organization_detail': (61, 64),     # 65/67 -> 61/60, +2 (116.23); 117.1 tech +4; 51.125 -4
    # Phase 114 (v3.17.830): +3 fixed lookups — priority and status lists for the
    # filters, and the customers' sites for the scheduling dialog. Still
    # independent of technicians and appointments (NewBudgetPagesScaleTests,
    # psa.tests.test_dispatch_console). 114.9 (v3.17.832): +1 for the
    # customers' technician preferences, read once for every ticket
    # (resourcing.views.RankingFacts; one query whatever the number of
    # customers, psa.tests.test_dispatch_recommendations). 114.4 (v3.17.838):
    # +1 — open tickets are classified from a few columns first, then full rows
    # are read only for the cards shown (one query each, whatever the count).
    # 114.9 (v3.17.839): +2 — the suggestion weights and the dispatch-location
    # switch, each read once per page (resourcing.views.RankingFacts).
    # 93.8 (v3.17.NEXT): +1 — the assignees' queues for the "Forecast at
    # risk" tab, one query whatever the number of tickets or technicians
    # (psa.tests.test_sla_forecast; the handling-time history is memoised).
    'psa:dispatch_board': (41, 44),               # 42/47 -> 39/42; 51.125 -1
    # The Ctrl+K palette fully opened (113.7 target: 10 queries). 18/23 -> 9/10:
    # the navigation context without the template-only processors
    # (navigation.request_context), the user's favorites and recent rows in
    # one query (core.palette.stored_rows), record pages read once per kind
    # (Palette.prefetch_records) and recent clients named from those rows.
    'core:palette_home': (10, 11),                # 117.1 tech +1
    'core:palette_home#starred': (8, 8),          # 7/7
    # 113.26-113.28 (Batch 3): +6 — the folder tree for folder paths (one
    # query), related records per result group (tickets and documents of the
    # assets, assets and tickets of the documents, devices of the tickets) and
    # the customers whose Customer 360 page may be linked; a fixed number
    # whatever the rows (core.tests.test_search_fulltext.SearchBudgetTests).
    'core:search': (40, 44),                      # 34/38 -> 31/33 -> 39/41; 117.1 tech +2
}


def _count(client, path):
    with CaptureQueriesContext(connection) as ctx:
        response = client.get(path)
    return response, len(ctx.captured_queries)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, AGIT8OR_CONNECT_ENABLED=True)
class PageBudgetBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        from core.models import SystemSetting
        from psa.tests._base import _enable_psa_for, _setup_seed
        row = SystemSetting.get_settings()
        for flag in ALL_FLAGS:
            setattr(row, flag, True)
        row.save()
        _setup_seed()
        cls.orgs = [Organization.objects.create(name=f'Budget Co {i}', slug=f'budget-co-{i}') for i in range(6)]
        # A child customer, so the descendant walk has something to find.
        Organization.objects.create(name='Budget Child', slug='budget-child', parent=cls.orgs[0])
        for org in cls.orgs:
            _enable_psa_for(org)
        cls.superuser = User.objects.create_user('budget_su', 'su@x.com', 'pw', is_staff=True, is_superuser=True)

    def setUp(self):
        from accounts.access_groups import clear_kept_grants
        nav_cache.clear()
        nav_cache.clear_html()
        clear_kept_grants()
        # The session activity stamp is rewritten at most once a minute
        # (accounts.middleware.SessionIdleTimeoutMiddleware). In a slow run a
        # measured request can land just past that minute and count the session
        # save, so the counts here would depend on the clock. Keep it out.
        from unittest import mock
        from accounts.middleware import SessionIdleTimeoutMiddleware
        patcher = mock.patch.object(SessionIdleTimeoutMiddleware, 'ACTIVITY_WRITE_INTERVAL', 10 ** 9)
        patcher.start()
        self.addCleanup(patcher.stop)

    # -- fixtures ----------------------------------------------------------

    def tickets(self, n, org=None, *, assigned=None):
        from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
        priorities = list(TicketPriority.objects.order_by('sort_order'))
        out = []
        for i in range(n):
            out.append(Ticket.objects.create(
                organization=org or self.orgs[i % len(self.orgs)], subject=f'Budget ticket {i}',
                queue=Queue.objects.first(), priority=priorities[i % len(priorities)],
                ticket_type=TicketType.objects.first(), status=TicketStatus.objects.first(),
                assigned_to=assigned))
        return out

    def work(self, ticket, n):
        """`n` time entries, account charges and comments on `ticket`."""
        from psa.models import Charge, TicketComment, TicketTimeEntry
        # All on one work day (agreements are read once per customer and day).
        start = (timezone.localtime() - timedelta(days=1)).replace(hour=8, minute=0, second=0, microsecond=0)
        for i in range(n):
            TicketTimeEntry.objects.create(
                ticket=ticket, user=self.superuser, started_at=start + timedelta(minutes=20 * i),
                ended_at=start + timedelta(minutes=20 * i + 15), duration_minutes=15, is_billable=True)
            Charge.objects.create(organization=ticket.organization, client_org=ticket.organization,
                                  description=f'Part {i}', amount=Decimal('10.00'),
                                  charge_date=timezone.localdate(), ticket=ticket)
            TicketComment.objects.create(ticket=ticket, author=self.superuser, body=f'Note {i}')

    def technician(self, username='budget_tech', orgs=None):
        from psa.tests._base import _make_msp_tech
        # Since 117.1 the technician's reach comes from an explicit global
        # role (every permission, every customer); the Admin memberships no
        # longer add to it, so the page cost must not depend on them.
        from accounts.testing import every_permission_role
        user = _make_msp_tech(User.objects.create_user(username, f'{username}@x.com', 'pw'),
                              global_role=every_permission_role())
        for org in (self.orgs if orgs is None else orgs):
            Membership.objects.create(user=user, organization=org, role='admin')
        return user

    def login(self, user, org=None):
        self.client.force_login(user)
        s = self.client.session
        s['2fa_prompted'] = True
        s.save()
        if org is not None:
            self.client.get(reverse('accounts:switch_organization', args=[org.id]))

    def path(self, name, ticket=None):
        if name == 'psa:ticket_detail':
            return reverse(name, args=[ticket.ticket_number])
        if name == 'accounts:organization_detail':
            return reverse(name, args=[ticket.organization_id])
        if name == 'core:search':
            return reverse(name) + '?q=Budget'
        if name == 'core:palette_home#starred':
            return reverse('core:palette_home') + '?parts=starred&path=' + reverse('psa:ticket_list')
        return reverse(name)

    def realistic(self, org=None):
        """Data that shows a query per row: several technicians with tickets,
        work on two tickets, assets (one the ticket's device, one affected),
        and an agreement with approved time. Returns the tickets; the first
        one is the rich ticket the ticket page budget is measured on."""
        from assets.models import Asset
        from psa.models import TicketAffectedAsset
        org = org or self.orgs[0]
        techs = [self.technician(f'budget_crew_{org.slug}_{i}', orgs=[org]) for i in range(3)]
        tickets = self.tickets(2, org=org)
        for i, tech in enumerate(techs):
            tickets += self.tickets(2, org=org, assigned=tech)
        assets = [Asset.objects.create(organization=org, name=f'Budget PC {i}', asset_type='desktop')
                  for i in range(5)]
        rich = tickets[0]
        rich.related_asset = assets[0]
        rich.save()
        TicketAffectedAsset.objects.create(ticket=rich, asset=assets[1], organization=org)
        self.work(rich, 2)
        self.work(tickets[2], 1)
        self.agreement(org, rich)
        return tickets

    def agreement(self, org, ticket):
        """An active block agreement with approved time on `ticket` this month."""
        from psa.models import Contract, TicketTimeEntry, TimesheetSubmission
        today = timezone.localdate()
        start = timezone.now() - timedelta(hours=3)
        Contract.objects.create(
            organization=self.orgs[0], client_org=org, name=f'Block {org.slug}', status='active',
            # The month of the work, not of today: just after midnight on the 1st they differ.
            start_date=timezone.localdate(start).replace(day=1), total_hours=Decimal('10'), hourly_rate=Decimal('100'),
            overage_rate=Decimal('150'), billing_frequency='monthly')
        te = TicketTimeEntry.objects.create(ticket=ticket, user=self.superuser, started_at=start,
                                            ended_at=start + timedelta(minutes=90), is_billable=True)
        sub = TimesheetSubmission.objects.create(user=self.superuser, period_start=today, period_end=today,
                                                 revision=TimesheetSubmission.objects.count() + 1,
                                                 status='pending')
        TicketTimeEntry.objects.filter(pk=te.pk).update(submission=sub)
        sub.approve(user=self.superuser)

    def warm_count(self, path):
        """Queries of a repeat visit (the first one also fills per-process
        caches and records the recent page).

        Several of those caches and stamps live for a fixed time from when
        they were filled (the navigation decisions 30 s, the recent-page and
        activity stamps a minute or more). Under a loaded full-suite run a
        lifetime can end between the warm visit and the counted one, and
        that one request pays the refill (+1 to +3 queries): the flake seen
        on /psa/my-work/ and the ticket page. A refill happens at most once
        per lifetime, while a query per row is paid on every visit, so the
        lower of two consecutive counts is the steady cost and still catches
        every per-row regression."""
        self.client.get(path)
        response, n = _count(self.client, path)
        response2, n2 = _count(self.client, path)
        return (response, n) if n <= n2 else (response2, n2)


class PageQueryBudgetTests(PageBudgetBase):

    def check_budgets(self, user, column, org=None):
        tickets = self.realistic(org)
        self.login(user, org)
        for name, ceilings in BUDGETS.items():
            ceiling = ceilings[column]
            if ceiling is None:
                continue
            path = self.path(name, tickets[0])
            with self.subTest(page=name):
                response, n = self.warm_count(path)
                self.assertEqual(response.status_code, 200, (name, path))
                self.assertLessEqual(n, ceiling, f'{name} ran {n} queries (budget {ceiling})')

    def test_superuser_pages_stay_within_budget(self):
        self.check_budgets(self.superuser, 0)

    def test_technician_pages_stay_within_budget(self):
        self.check_budgets(self.technician(), 1, org=self.orgs[0])


class QueriesDoNotGrowWithRowsTests(PageBudgetBase):
    """A query per row (per ticket, time entry, charge or membership) shows
    as a count that grows with the data."""

    def test_ticket_list_is_independent_of_ticket_count(self):
        self.login(self.superuser)
        path = reverse('psa:ticket_list')
        self.tickets(3)
        _r, few = self.warm_count(path)
        self.tickets(12)
        _r, many = self.warm_count(path)
        self.assertEqual(few, many)

    def test_unassigned_view_is_independent_of_ticket_count(self):
        tech = self.technician()
        self.login(tech, self.orgs[0])
        path = reverse('psa:ticket_list') + '?view=unassigned'
        self.tickets(2, org=self.orgs[0])
        _r, few = self.warm_count(path)
        self.tickets(8, org=self.orgs[0])
        _r, many = self.warm_count(path)
        self.assertEqual(few, many)

    def test_ticket_page_is_independent_of_time_entries_and_charges(self):
        """Both for work before the pricing cutoff (billed the old way) and
        after it, where each entry gets a rate and a billing rule. A new
        database has its cutoff at "now", so yesterday's work alone never
        reached the second case."""
        from pricing.models import RateCard, RateCardLine
        from psa.models import BillingEngineSettings
        cutoffs = {'before the cutoff': timezone.now(), 'after the cutoff': timezone.now() - timedelta(days=60)}
        self.login(self.superuser)
        for priced in (False, True):      # without and with a rate card that applies
            if priced:
                card = RateCard.objects.create(name='Budget rates', scope=RateCard.SCOPE_DEFAULT)
                RateCardLine.objects.create(rate_card=card, rate_type='standard', hourly_rate=Decimal('120'))
            for name, cutoff in cutoffs.items():
                with self.subTest(work=name, priced=priced):
                    BillingEngineSettings.get()
                    BillingEngineSettings.objects.update(ticket_pricing_from=cutoff)
                    ticket = self.tickets(1)[0]
                    self.work(ticket, 1)
                    path = reverse('psa:ticket_detail', args=[ticket.ticket_number])
                    _r, few = self.warm_count(path)
                    self.work(ticket, 5)
                    _r, many = self.warm_count(path)
                    self.assertEqual(few, many)

    def test_technician_pages_are_independent_of_membership_count(self):
        """The permission checks behind every page used to walk the customer
        tree once per membership."""
        few_user = self.technician('budget_few', orgs=self.orgs[:2])
        many_user = self.technician('budget_many', orgs=self.orgs)
        for name in ('core:settings_home', 'core:dashboard', 'vault:password_list', 'integrations:integration_list'):
            with self.subTest(page=name):
                self.login(few_user, self.orgs[0])
                _r, few = self.warm_count(reverse(name))
                self.login(many_user, self.orgs[0])
                _r, many = self.warm_count(reverse(name))
                self.assertEqual(few, many)


class NewBudgetPagesScaleTests(PageBudgetBase):
    """113.7: the pages given a budget above don't run a query per
    technician, ticket, asset or agreement."""

    def test_dispatch_board_is_independent_of_technician_count(self):
        """Per-technician skills, memberships, shifts, leave and open-ticket
        counts are read once for everyone (resourcing.views.RankingFacts,
        resourcing.shifts.ShiftBook)."""
        from resourcing.models import UserSkill, WorkingHours
        org = self.orgs[0]
        self.login(self.superuser, org)
        path = reverse('psa:dispatch_board')

        def crew(start, n):
            for i in range(start, start + n):
                tech = self.technician(f'budget_disp_{i}', orgs=[org])
                UserSkill.objects.create(user=tech, name=f'Skill {i}', proficiency='basic')
                WorkingHours.objects.create(user=tech, weekday=i % 7, start_time='08:00', end_time='17:00')
                self.tickets(1, org=org, assigned=tech)
        self.tickets(3, org=org)          # unassigned cards are ranked against every technician
        crew(0, 4)
        _r, four = self.warm_count(path)
        crew(4, 16)
        _r, twenty = self.warm_count(path)
        self.assertEqual(four, twenty)

    def test_pages_are_independent_of_row_count(self):
        self.maxDiff = None
        org = self.orgs[0]
        tech = self.technician('budget_scale_tech', orgs=[org])
        pages = [reverse('psa:my_work'), reverse('accounts:organization_detail', args=[org.pk]),
                 reverse('psa:billing_review'), reverse('core:palette_home'),
                 reverse('core:palette_home') + '?parts=starred&path=/psa/',
                 reverse('core:search') + '?q=Budget']
        self.realistic(org)
        self.tickets(2, org=org, assigned=tech)
        few, many = {}, {}
        for user in (self.superuser, tech):
            self.login(user, org)
            few.update({(user.username, p): self.warm_count(p)[1] for p in pages})
        for t in self.tickets(4, org=org, assigned=tech) + self.tickets(4, org=org):
            self.work(t, 1)
        self.realistic(org.__class__.objects.create(name='Budget Extra', slug='budget-extra'))
        for user in (self.superuser, tech):
            self.login(user, org)
            many.update({(user.username, p): self.warm_count(p)[1] for p in pages})
        self.assertEqual(many, few)


def _frame(html):
    head = html.split('id="main-content"', 1)[0]
    ws = re.search(r'<nav class="settings-ws"[^>]*>.*?</nav>', html, re.S)
    out = head + (ws.group(0) if ws else '')
    out = re.sub(r'nonce="[^"]*"', 'nonce=""', out)
    out = re.sub(r'(data-csrf|value|content)="[A-Za-z0-9]{32,}"', r'\1=""', out)
    return out


class RenderedNavigationCacheTests(PageBudgetBase):
    """The kept sidebar sections and settings workspace draw exactly what the
    templates draw."""

    PAGES = ('core:dashboard', 'psa:ticket_list', 'vault:password_list', 'core:settings_home',
             'integrations:integration_list', 'connect:index', 'psa:billing_review', 'accounts:profile')

    def customer(self):
        u = User.objects.create_user('budget_cust', 'bc@x.com', 'pw')
        Membership.objects.create(
            user=u, organization=self.orgs[0], role='readonly',
            role_template=RoleTemplate.objects.get(seed_key='customer_user', organization__isnull=True))
        return u

    def test_cached_html_matches_a_fresh_render(self):
        users = {'superuser': self.superuser, 'tech': self.technician(), 'customer': self.customer()}
        for role, user in users.items():
            self.login(user, self.orgs[0])
            for name in self.PAGES:
                path = reverse(name)
                with override_settings(NAV_HTML_CACHE=False):
                    r = self.client.get(path, follow=True)
                if r.status_code != 200:
                    continue  # a page this user may not open
                expected = _frame(r.content.decode())
                cold = _frame(self.client.get(path, follow=True).content.decode())
                warm = _frame(self.client.get(path, follow=True).content.decode())
                with self.subTest(role=role, page=name):
                    self.assertIn('id="appNav"', warm)
                    self.assertEqual(cold, expected)
                    self.assertEqual(warm, expected)
        self.assertTrue(nav_cache._html_store, 'sections are kept')

    def test_settings_workspace_is_kept_and_identical(self):
        self.login(self.superuser)
        path = reverse('integrations:integration_list')
        with override_settings(NAV_HTML_CACHE=False):
            expected = _frame(self.client.get(path).content.decode())
        self.assertIn('id="settingsWorkspace"', expected)
        self.client.get(path)
        self.assertTrue(any(k[0] == 'settings_menu' for k in nav_cache._html_store))
        self.assertEqual(_frame(self.client.get(path).content.decode()), expected)

    def test_active_page_and_language_are_part_of_the_key(self):
        """Moving between pages of one section changes its active link."""
        self.login(self.superuser)
        for name in ('vault:password_list', 'core:dashboard', 'vault:password_list'):
            path = reverse(name)
            html = self.client.get(path).content.decode()
            current = re.findall(r'class="app-nav__link active" href="([^"]+)"', html)
            with self.subTest(page=name):
                self.assertTrue(current)
                self.assertTrue(all(path.startswith(h) or h == path for h in current), current)

    def test_template_fields_are_all_in_the_key(self):
        """A field the templates read but the key leaves out would let one
        render's HTML stand in for a different one."""
        from django.template.loader import get_template

        def fields(template, var):
            src = get_template(template).template.source
            return set(re.findall(r'\b%s\.([a-z_]+)' % var, src))

        group = 'core/_primary_nav_group.html'
        self.assertLessEqual(fields(group, 'g') - {'entries'}, set(nav_cache.GROUP_FIELDS))
        self.assertLessEqual(fields(group, 'e'), set(nav_cache.ENTRY_FIELDS))
        self.assertLessEqual(fields(group, 'c'), set(nav_cache.CHILD_FIELDS))
        self.assertLessEqual(fields(group, 'pnav'), {'pin_edit'})
        self.assertLessEqual(fields(group, 'request'), {'path', 'get_full_path'})
        menu = 'core/_settings_menu.html'
        self.assertLessEqual(fields(menu, 'c') | fields(menu, 'cur'), set(nav_cache.CATEGORY_FIELDS))
        self.assertLessEqual(fields(menu, 't'), set(nav_cache.TAB_FIELDS))
        self.assertLessEqual(fields(menu, 'ws'), {'categories'})
        self.assertLessEqual(fields(menu, 'pnav'), {'workspace'})

    def test_store_is_bounded(self):
        for i in range(nav_cache.HTML_MAX_ENTRIES + 10):
            nav_cache._cached_html(('t', i), lambda: 'x')
        self.assertEqual(len(nav_cache._html_store), nav_cache.HTML_MAX_ENTRIES)


class RequestMemoTests(PageBudgetBase):
    """The per-request memos behind the fixes return what the uncached code
    returns, and a save inside the request is seen."""

    def bound(self):
        from django.test import RequestFactory

        from accounts import authz_cache
        request = RequestFactory().get('/')
        request.user = self.superuser
        token = authz_cache.bind_request(request)
        self.addCleanup(authz_cache.unbind, token)
        return request

    def test_descendants_match_the_database_walk(self):
        from core.utils import descendant_org_ids
        child = Organization.objects.get(slug='budget-child')
        grandchild = Organization.objects.create(name='Budget Grandchild', slug='budget-gc', parent=child)
        outside = {o.pk: descendant_org_ids(o) for o in Organization.objects.all()}
        self.assertEqual(outside[self.orgs[0].pk], {self.orgs[0].pk, child.pk, grandchild.pk})
        self.bound()
        with CaptureQueriesContext(connection) as ctx:
            inside = {o_pk: descendant_org_ids(o_pk) for o_pk in outside}
        self.assertEqual(inside, outside)
        self.assertEqual(len(ctx.captured_queries), 1)
        # A new child saved in the request is seen by the next check.
        late = Organization.objects.create(name='Budget Late', slug='budget-late', parent=self.orgs[1])
        self.assertEqual(descendant_org_ids(self.orgs[1]), {self.orgs[1].pk, late.pk})

    def test_priority_order_follows_a_save(self):
        from psa.models import TicketPriority
        from psa.templatetags.psa_ui import priority_tone
        self.bound()
        first, second = list(TicketPriority.objects.order_by('sort_order', 'id'))[:2]
        self.assertEqual(priority_tone(first), 'danger')
        with self.assertNumQueries(0):
            self.assertEqual(priority_tone(second), 'warn')
        first.sort_order = TicketPriority.objects.order_by('-sort_order').first().sort_order + 1
        first.save()
        self.assertEqual(priority_tone(second), 'danger')
        self.assertEqual(priority_tone(first), 'neutral')

    def test_membership_lookup_returns_a_private_copy(self):
        from core.decorators import get_user_membership
        tech = self.technician('budget_copy', orgs=self.orgs[:2])
        request = self.bound()
        request.user = tech
        request.session = {'current_organization_id': self.orgs[0].pk}
        m = get_user_membership(request)
        self.assertEqual((m.user_id, m.organization_id), (tech.pk, self.orgs[0].pk))
        m.role = 'changed'
        self.assertNotEqual(get_user_membership(request).role, 'changed')
        self.assertEqual(get_user_membership(request, self.orgs[1].pk).organization_id, self.orgs[1].pk)
        self.assertIsNone(get_user_membership(request, self.orgs[4].pk))


class PageFrameReadsTests(PageBudgetBase):
    """113.7 page-frame pass: what every page reads once, and the kept
    access-group grants, still follow every change."""

    def sql(self, path):
        with CaptureQueriesContext(connection) as ctx:
            response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        return [q['sql'] for q in ctx.captured_queries]

    def test_settings_row_is_read_once_per_page(self):
        tickets = self.realistic()
        self.login(self.technician(), self.orgs[0])
        for path in (reverse('vault:password_list'), reverse('psa:ticket_detail', args=[tickets[0].ticket_number]),
                     reverse('core:palette_home')):
            self.client.get(path)
            with self.subTest(path=path):
                # MariaDB/MySQL quote names with backticks.
                reads = [q for q in self.sql(path) if 'FROM "system_settings"' in q.replace('`', '"')]
                self.assertEqual(len(reads), 1, reads)

    def test_user_lists_are_built_once_per_request(self):
        """{% page_header %} renders its partial with the request context, so
        the context processors run twice on the ticket page; the switcher,
        the customer list and the quick actions are built once."""
        from unittest import mock

        from core import context_processors
        ticket = self.realistic()[0]
        self.login(self.superuser)
        path = reverse('psa:ticket_detail', args=[ticket.ticket_number])
        self.client.get(path)
        with mock.patch.object(context_processors, '_user_lists', wraps=context_processors._user_lists) as built:
            response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(built.call_count, 1)
        self.assertIn('Budget Co 0', response.content.decode())

    def test_palette_reads_recent_records_once_per_kind(self):
        """Opened tickets in Recent are read in one query, whatever their
        number, and every one of them is still listed."""
        tech = self.technician('budget_recent_tech', orgs=[self.orgs[0]])
        tickets = self.tickets(8, org=self.orgs[0])
        self.login(tech, self.orgs[0])
        path = reverse('core:palette_home')

        def visit(rows):
            for t in rows:
                self.client.get(reverse('psa:ticket_detail', args=[t.ticket_number]))
        visit(tickets[:2])
        _r, few = self.warm_count(path)
        visit(tickets[2:8])
        response, many = self.warm_count(path)
        self.assertEqual(few, many)
        labels = ' '.join(i['label'] for i in response.json()['recent'])
        for t in tickets[-6:]:
            self.assertIn(t.ticket_number, labels)

    def test_ticket_page_is_independent_of_similar_tickets(self):
        from psa.models import Ticket
        ticket = self.tickets(1)[0]
        Ticket.objects.filter(pk=ticket.pk).update(subject='Printer jammed again today')
        self.login(self.superuser)
        path = reverse('psa:ticket_detail', args=[ticket.ticket_number])

        def similar(n):
            for t in self.tickets(n, org=ticket.organization):
                Ticket.objects.filter(pk=t.pk).update(subject=f'Printer jammed again {t.pk}')
        similar(1)
        _r, few = self.warm_count(path)
        similar(5)
        response, many = self.warm_count(path)
        self.assertEqual(few, many)
        self.assertEqual(len(response.context['similar_tickets']), 5)


class KeptGroupGrantsTests(PageBudgetBase):
    """accounts.access_groups keeps a technician's group grants between
    requests only while both authorization generations are unchanged."""

    def setUp(self):
        super().setUp()
        from accounts.tests_access_groups import staff
        from accounts.tests_roles_access import builtin
        from tech_access.models import TechnicianGroup
        # tickets_edit comes from the group only (as in accounts.tests_access_groups).
        self.tech = staff('budget_group_tech')
        self.group = TechnicianGroup.objects.create(name='Budget group', role_template=builtin('tech_l1'),
                                                  all_customers=False)
        self.group.customers.set([self.orgs[1]])
        self.group.members.add(self.tech)

    def check(self, org):
        """One request's answer (its own request memo and generation read)."""
        from django.test import RequestFactory

        from accounts import authz_cache
        from accounts.permission_utils import user_has_org_perm
        request = RequestFactory().get('/')
        request.user = self.tech
        token = authz_cache.bind_request(request)
        try:
            return user_has_org_perm(self.tech, org, 'tickets_edit')
        finally:
            authz_cache.unbind(token)

    def test_grant_is_kept_and_follows_a_change_in_this_process(self):
        self.assertTrue(self.check(self.orgs[1]))
        self.assertFalse(self.check(self.orgs[2]))
        with self.assertNumQueries(1):  # the generation read only
            from django.test import RequestFactory

            from accounts import access_groups, authz_cache
            request = RequestFactory().get('/')
            request.user = self.tech
            token = authz_cache.bind_request(request)
            try:
                grants = access_groups.group_grants(self.tech)
            finally:
                authz_cache.unbind(token)
        self.assertEqual([g.group_id for g in grants], [self.group.pk])
        self.group.members.remove(self.tech)
        self.assertFalse(self.check(self.orgs[1]))

    def test_change_made_by_another_worker_is_seen(self):
        """Another process changes the rows and bumps the shared generation
        only (this process's own counter does not move)."""
        from django.db.models import F

        from accounts.models import AuthzGeneration
        from tech_access.models import TechnicianGroup
        self.assertTrue(self.check(self.orgs[1]))
        # Rewritten without signals, as another process's change looks here.
        field = TechnicianGroup._meta.get_field('customers')
        through, src, dst = field.remote_field.through, field.m2m_field_name(), field.m2m_reverse_field_name()
        through.objects.filter(**{src: self.group.pk}).delete()
        through.objects.create(**{f'{src}_id': self.group.pk, f'{dst}_id': self.orgs[2].pk})
        AuthzGeneration.objects.filter(pk=1).update(value=F('value') + 1)
        self.assertFalse(self.check(self.orgs[1]))
        self.assertTrue(self.check(self.orgs[2]))

    def test_nothing_is_kept_outside_a_request(self):
        from accounts import access_groups
        from accounts.permission_utils import user_has_org_perm
        self.assertTrue(user_has_org_perm(self.tech, self.orgs[1], 'tickets_edit'))
        self.assertEqual(access_groups._grants_store, {})


class MembershipRowsTests(PageBudgetBase):
    """accounts.permission_utils._membership_rows reads additional roles
    only for memberships that have some, and they still add up."""

    def test_additional_roles_still_grant(self):
        from accounts.permission_utils import user_has_org_perm
        user = User.objects.create_user('budget_extra', 'be@x.com', 'pw')
        plain = RoleTemplate.objects.create(name='Budget plain', vault_view=False, docs_view=False)
        extra = RoleTemplate.objects.create(name='Budget extra', vault_view=True)
        Membership.objects.create(user=user, organization=self.orgs[0], role='readonly', role_template=plain)
        m = Membership.objects.create(user=user, organization=self.orgs[1], role='readonly', role_template=plain)
        m.additional_roles.add(extra)
        self.assertFalse(user_has_org_perm(user, self.orgs[0], 'vault_view'))
        self.assertTrue(user_has_org_perm(user, self.orgs[1], 'vault_view'))

    def test_no_additional_roles_no_extra_query(self):
        from django.test import RequestFactory

        from accounts import authz_cache
        from accounts.permission_utils import _membership_rows
        user = User.objects.create_user('budget_noextra', 'bn@x.com', 'pw')
        for org in self.orgs[:3]:
            Membership.objects.create(user=user, organization=org, role='admin')
        request = RequestFactory().get('/')
        request.user = user
        token = authz_cache.bind_request(request)
        self.addCleanup(authz_cache.unbind, token)
        with self.assertNumQueries(1):
            rows = _membership_rows(user)
            self.assertEqual([r._additional_role_list() for r in rows], [[], [], []])


# Phase 118.16: the Threat & Exposure risk pages, with the module on and a
# stored score (they read stored ScoreResult rows only; the engine never runs
# while a page renders). (superuser, technician) ceilings, measured plus a
# little headroom. The overview tab adds the compact risk summary to the
# customer page; the budget above (module off) is unchanged.
# 118.16 Threat & Exposure pages, (superuser, technician). Measured 2026-12-12 with
# a scored result, history and findings: 73/76, 43/46, 21/24 and 11/14 queries.
THREAT_BUDGETS = {
    'accounts:organization_detail': (80, 83),
    'accounts:organization_detail?tab=threat': (50, 53),
    'threat_exposure:overview': (26, 29),
    'threat_exposure:overview_why': (15, 18),
}


class ThreatExposurePageBudgetTests(PageBudgetBase):

    def setUp(self):
        super().setUp()
        from core.models import SystemSetting
        row = SystemSetting.get_settings()
        row.threat_exposure_enabled = True
        row.save()
        SystemSetting.forget_request_copy()
        self.org = self.orgs[0]

    def scored(self, n_results=3, n_findings=2):
        from threat_exposure.models import Finding, ScoreResult
        from threat_exposure.tests.test_overview import make_result
        start = ScoreResult.objects.filter(organization=self.org).count()
        for i in range(n_results):
            make_result(self.org, 40 + (i % 30), days_ago=(start + i) * 7 + 1)
        make_result(self.org, 55)
        base = Finding.objects.filter(organization=self.org).count()
        for i in range(n_findings):
            Finding.objects.create(organization=self.org, dedup_key=f'budget-{base + i}', title=f'Budget {i}',
                                   category='identity', severity=('critical', 'high', 'medium')[i % 3])

    def tpath(self, name):
        if name.startswith('accounts:organization_detail'):
            base, _, query = name.partition('?')
            return reverse(base, args=[self.org.pk]) + (f'?{query}' if query else '')
        return reverse(name, args=[self.org.pk])

    def check(self, user, column):
        self.scored()
        self.login(user, self.org)
        for name, ceilings in THREAT_BUDGETS.items():
            path = self.tpath(name)
            with self.subTest(page=name):
                response, n = self.warm_count(path)
                self.assertEqual(response.status_code, 200, (name, path))
                self.assertLessEqual(n, ceilings[column], f'{name} ran {n} queries (budget {ceilings[column]})')

    def test_superuser_pages_stay_within_budget(self):
        self.check(self.superuser, 0)

    def test_technician_pages_stay_within_budget(self):
        self.check(self.technician(), 1)

    def test_pages_are_independent_of_history_and_findings(self):
        self.scored(2, 1)
        self.login(self.superuser, self.org)
        paths = [self.tpath(n) for n in THREAT_BUDGETS]
        few = {p: self.warm_count(p)[1] for p in paths}
        self.scored(12, 9)
        many = {p: self.warm_count(p)[1] for p in paths}
        self.assertEqual(many, few)


# Phase 118.17 / 118.18: the Threat & Exposure findings and history pages. The
# module is off by default (not a MODULE_SWITCHES entry), so these pages are
# measured here with it on, on stored rows only (findings, snapshots).
# Ceilings: (superuser, MSP technician), measured plus a little headroom.
THREAT_FINDINGS_BUDGETS = {
    'threat_exposure:findings_home': (18, 21),
    'threat_exposure:finding_list_all': (15, 18),
    'threat_exposure:finding_detail': (25, 28),
    'threat_exposure:history_home': (23, 26),
}


class ThreatExposureBudgetTests(PageBudgetBase):

    def setUp(self):
        super().setUp()
        from core.models import SystemSetting
        row = SystemSetting.get_settings()
        row.threat_exposure_enabled = True
        row.save()
        SystemSetting.forget_request_copy()

    def findings(self, org, n):
        from threat_exposure.models import Finding
        start = Finding.objects.count()
        return [Finding.objects.create(organization=org, dedup_key=f'budget:{start + i}', title=f'Budget finding {i}',
                                       category='endpoint', severity=('critical', 'high', 'medium', 'low')[i % 4],
                                       status='confirmed', responsible_technician=self.superuser)
                for i in range(n)]

    def snapshots(self, org, n):
        from threat_exposure import snapshots
        for _ in range(n):
            snapshots.take(org, 'manual')

    def threat_path(self, name, org, finding):
        if name == 'threat_exposure:finding_list_all':
            return reverse(name)
        if name == 'threat_exposure:finding_detail':
            return reverse(name, args=[org.pk, finding.pk])
        return reverse(name, args=[org.pk])

    def counts(self, user, org):
        finding = self.findings(org, 3)[0]
        self.snapshots(org, 2)
        self.login(user, org)
        out = {}
        for name in THREAT_FINDINGS_BUDGETS:
            response, n = self.warm_count(self.threat_path(name, org, finding))
            self.assertEqual(response.status_code, 200, name)
            out[name] = n
        return out, finding

    def test_threat_pages_stay_within_budget(self):
        org = self.orgs[0]
        for column, user in ((0, self.superuser), (1, self.technician('budget_threat_tech', orgs=[org]))):
            counts, _f = self.counts(user, org)
            for name, n in counts.items():
                with self.subTest(page=name, column=column):
                    self.assertLessEqual(n, THREAT_FINDINGS_BUDGETS[name][column], f'{name} ran {n} queries')

    def test_threat_pages_are_independent_of_row_count(self):
        org = self.orgs[0]
        tech = self.technician('budget_threat_scale', orgs=[org])
        few, finding = self.counts(tech, org)
        self.findings(org, 12)
        self.findings(self.orgs[1], 5)
        self.snapshots(org, 3)
        many = {name: self.warm_count(self.threat_path(name, org, finding))[1] for name in THREAT_FINDINGS_BUDGETS}
        self.assertEqual(many, few)
# 118.19: the MSP-wide Threat & Exposure dashboard and its customer table,
# (superuser, MSP technician scoped to every customer). Pre-computed rows
# only (stored scores, aggregates): the count is fixed whatever the number of
# customers, findings or control answers.
THREAT_DASHBOARD_BUDGETS = {
    # (superuser, technician limited to some customers)
    'threat_exposure:dashboard': (34, 37),
    'threat_exposure:dashboard_customers': (22, 25),
}


class ThreatDashboardBudgetTests(PageBudgetBase):
    """The dashboard and the customer table run a fixed number of queries
    for 3 or 33 customers (scores, history, findings, gaps, services)."""

    def setUp(self):
        super().setUp()
        from threat_exposure.tests.test_foundation import set_system
        set_system(threat_exposure_enabled=True)
        # Past core.client_switcher.INLINE_ALL_LIMIT customers the page frame
        # lists recent customers (one query): both counts are taken past it.
        for i in range(10):
            Organization.objects.create(name=f'Threat Padding {i}', slug=f'threat-padding-{i}')

    def customers(self, start, n):
        from datetime import timedelta as td

        from threat_exposure.models import ControlAssessment, ControlDefinition, ExternalService, Finding, ScoreResult
        control = ControlDefinition.objects.get(key='backup-immutable-backups')
        for i in range(start, start + n):
            org = Organization.objects.create(name=f'Threat Budget {i:02d}', slug=f'threat-budget-{i}')
            for days, score in ((40, 30 + i % 50), (0, 40 + i % 55)):
                row = ScoreResult(organization=org, model_version='tea-2026.1', inputs_hash='x', engine_score=score,
                                  final_score=score, band='moderate', completeness=80, confidence=60,
                                  insufficient_data=False, provisional=False,
                                  breakdown={'categories': [{'category': 'identity', 'applicable': True,
                                                             'residual': score, 'band': 'moderate',
                                                             'completeness': 80}]})
                row.save()
                if days:
                    ScoreResult.objects.filter(pk=row.pk).update(computed_at=timezone.now() - td(days=days))
            Finding.objects.create(organization=org, dedup_key=f'b{i}', title='Gap', category='backup',
                                   severity='critical')
            ControlAssessment.objects.create(organization=org, control=control, state='missing')
            ExternalService.objects.create(organization=org, name=f'Portal {i}', risk_score=50 + i % 40)

    def test_fixed_cost_whatever_the_number_of_customers(self):
        tech = self.technician('budget_threat_tech', orgs=[])
        pages = [reverse(n) for n in THREAT_DASHBOARD_BUDGETS]
        # The first three (scores 70-72, high band) fill every widget list, so
        # the counts compare like for like (an empty list skips its query).
        self.customers(30, 3)
        few, many = {}, {}
        for col, user in enumerate((self.superuser, tech)):
            self.login(user)
            for name, path in zip(THREAT_DASHBOARD_BUDGETS, pages):
                response, n = self.warm_count(path)
                self.assertEqual(response.status_code, 200, (user.username, path))
                few[(user.username, path)] = n
        self.customers(0, 30)
        for col, user in enumerate((self.superuser, tech)):
            self.login(user)
            for name, path in zip(THREAT_DASHBOARD_BUDGETS, pages):
                response, n = self.warm_count(path)
                self.assertEqual(response.status_code, 200, (user.username, path))
                self.assertContains(response, 'Threat Budget 29' if 'customers' in path else 'Threat')
                many[(user.username, path)] = n
                ceiling = THREAT_DASHBOARD_BUDGETS[name][col]
                self.assertLessEqual(n, ceiling, f'{name} ran {n} queries for {user.username} (budget {ceiling})')
        self.assertEqual(few, many)


# 118.22: the Threat & Exposure customer decisions register and a decision
# page, (superuser, MSP technician), module on, stored rows only. The count is
# fixed whatever the number of decisions. Measured 2026-12-12: 15/18 and 18/21.
THREAT_ACCEPTANCE_BUDGETS = {
    'threat_exposure:acceptance_register': (18, 21),
    'threat_exposure:acceptance_detail': (21, 24),
}


class ThreatAcceptanceBudgetTests(PageBudgetBase):

    def setUp(self):
        super().setUp()
        from threat_exposure.tests.test_foundation import set_system
        set_system(threat_exposure_enabled=True)

    def decisions(self, org, n):
        from datetime import timedelta as td

        from threat_exposure.models import Finding, RiskException
        start = RiskException.objects.count()
        out = []
        for i in range(n):
            f = Finding.objects.create(organization=org, dedup_key=f'budget-acc:{start + i}', title=f'Risk {i}',
                                       category='endpoint', severity='high', status='accepted_risk')
            out.append(RiskException.objects.create(
                organization=org, finding=f, identified_risk=f'Budget risk {start + i}',
                decision=('accepted_risk', 'declined', 'transferred', 'pending_approval')[i % 4],
                requested_decision='accepted_risk', expires_on=timezone.localdate() + td(days=10 + i),
                created_by=self.superuser, approved_by=self.superuser, justification='Budget'))
        return out

    def counts(self, user, org, exc):
        self.login(user, org)
        out = {}
        for name in THREAT_ACCEPTANCE_BUDGETS:
            args = [org.pk, exc.pk] if name.endswith('detail') else [org.pk]
            response, n = self.warm_count(reverse(name, args=args))
            self.assertEqual(response.status_code, 200, name)
            out[name] = n
        return out

    def test_acceptance_pages_stay_within_budget_and_are_independent_of_row_count(self):
        org = self.orgs[0]
        exc = self.decisions(org, 4)[0]
        for column, user in ((0, self.superuser), (1, self.technician('budget_acc_tech', orgs=[org]))):
            few = self.counts(user, org, exc)
            for name, n in few.items():
                with self.subTest(page=name, column=column):
                    self.assertLessEqual(n, THREAT_ACCEPTANCE_BUDGETS[name][column], f'{name} ran {n} queries')
        self.decisions(org, 12)
        self.decisions(self.orgs[1], 5)
        self.assertEqual(self.counts(user, org, exc), few)


# 118.23: the Threat & Exposure reports list and a report preview. The
# content is frozen when a report is generated, so viewing reads one row and
# never computes; the count does not grow with the number of reports,
# findings or sections. (superuser, MSP technician)
THREAT_REPORTS_BUDGETS = {
    'threat_exposure:reports': (20, 23),
    'threat_exposure:report_detail': (19, 22),
}


class ThreatReportsBudgetTests(PageBudgetBase):

    def setUp(self):
        super().setUp()
        from threat_exposure.tests.test_foundation import set_system
        set_system(threat_exposure_enabled=True)

    def reports(self, org, n):
        from threat_exposure import report_builder as rb
        from threat_exposure.models import Finding, ThreatReport
        start = Finding.objects.count()
        for i in range(n):
            Finding.objects.create(organization=org, dedup_key=f'rb:{start + i}', title=f'Report finding {i}',
                                   category='identity', severity='high', status='confirmed')
        content = rb.build(org, report_type='technical', audience=rb.INTERNAL, user=self.superuser,
                           sections=list(rb.SECTIONS))
        out = [ThreatReport.objects.create(organization=org, report_type='technical', audience='internal',
                                           title=f'Budget report {i}', period_start=timezone.localdate(),
                                           period_end=timezone.localdate(), content=content,
                                           created_by=self.superuser)
               for i in range(n)]
        return out[0]

    def path(self, name, org, report):
        if name == 'threat_exposure:report_detail':
            return reverse(name, args=[org.pk, report.pk])
        return reverse(name, args=[org.pk])

    def counts(self, user, org, report):
        self.login(user, org)
        out = {}
        for name in THREAT_REPORTS_BUDGETS:
            response, n = self.warm_count(self.path(name, org, report))
            self.assertEqual(response.status_code, 200, name)
            out[name] = n
        return out

    def test_report_pages_stay_within_budget_and_do_not_grow(self):
        org = self.orgs[0]
        report = self.reports(org, 2)
        tech = self.technician('budget_reports_tech', orgs=[org])
        few = {}
        for column, user in ((0, self.superuser), (1, tech)):
            counts = self.counts(user, org, report)
            few[column] = counts
            for name, n in counts.items():
                with self.subTest(page=name, column=column):
                    self.assertLessEqual(n, THREAT_REPORTS_BUDGETS[name][column], f'{name} ran {n} queries')
        self.reports(org, 6)
        self.reports(self.orgs[1], 3)
        self.assertEqual(self.counts(tech, org, report), few[1])


# 118.20 / 118.21: threat scenarios (list, detail, the Customer 360 section)
# and the what-if planner (home, saved plan). Pages read the scenarios stored
# with the latest ScoreResult and the saved plans; the planner home lists
# candidates from the stored result (the engine runs only when a projection
# is requested). (superuser, MSP technician) ceilings: measured 2026-12-12 at 11/14, 13/16, 34/37,
# 15/18 and 17/20 queries, plus 3.
THREAT_SCENARIO_BUDGETS = {
    'threat_exposure:scenarios': (14, 17),
    'threat_exposure:scenario_detail': (16, 19),
    'accounts:organization_detail?tab=threat&te=scenarios': (37, 40),
    'threat_exposure:planner': (18, 21),
    'threat_exposure:plan_detail': (20, 23),
}


class ThreatScenarioPlannerBudgetTests(PageBudgetBase):

    def setUp(self):
        super().setUp()
        from threat_exposure.tests.test_foundation import set_system
        set_system(threat_exposure_enabled=True)
        self.org = self.orgs[0]

    def scored(self, n_findings):
        from threat_exposure import planner, recalc
        from threat_exposure.models import ControlAssessment, ControlDefinition, Finding
        keys = ['identity-mfa-enforcement', 'backup-immutable-backups', 'endpoint-edr-coverage',
                'email-dmarc-enforcement']
        for key in keys:
            ControlAssessment.objects.update_or_create(
                organization=self.org, control=ControlDefinition.objects.get(key=key), scope_key='customer',
                defaults={'scope_kind': 'customer', 'state': 'missing', 'provenance': 'manual',
                          'observed_at': timezone.now()})
        start = Finding.objects.filter(organization=self.org).count()
        for i in range(n_findings):
            Finding.objects.create(organization=self.org, dedup_key=f'scen-budget-{start + i}', title=f'Gap {i}',
                                   category='endpoint', severity=('critical', 'high', 'medium')[i % 3],
                                   status='confirmed')
        recalc.recalculate(self.org, force=True)
        return planner.save_plan(self.superuser, self.org, 'Budget plan', ['c:identity-mfa-enforcement@customer'])

    def tpath(self, name, plan):
        if name.startswith('accounts:organization_detail'):
            base, _, query = name.partition('?')
            return reverse(base, args=[self.org.pk]) + f'?{query}'
        if name == 'threat_exposure:scenario_detail':
            return reverse(name, args=[self.org.pk, 'ransomware'])
        if name == 'threat_exposure:plan_detail':
            return reverse(name, args=[self.org.pk, plan.pk])
        return reverse(name, args=[self.org.pk])

    def counts(self, user, plan):
        out = {}
        for name in THREAT_SCENARIO_BUDGETS:
            response, n = self.warm_count(self.tpath(name, plan))
            self.assertEqual(response.status_code, 200, name)
            out[name] = n
        return out

    def test_pages_stay_within_budget_and_independent_of_row_count(self):
        plan = self.scored(2)
        tech = self.technician('budget_scen_tech', orgs=[self.org])
        few = {}
        for column, user in ((0, self.superuser), (1, tech)):
            self.login(user, self.org)
            counts = self.counts(user, plan)
            few[column] = counts
            for name, n in counts.items():
                with self.subTest(page=name, column=column):
                    self.assertLessEqual(n, THREAT_SCENARIO_BUDGETS[name][column], f'{name} ran {n} queries')
        self.scored(12)
        self.login(tech, self.org)
        self.assertEqual(self.counts(tech, plan), few[1])


# 118.24: the Threat & Exposure integration pages (adapter status, conflicts
# list, a conflict and a control's evidence history), (superuser, MSP
# technician), module on, stored rows only (adapter runs, observations,
# conflicts): no source is evaluated while a page renders. The count is fixed
# whatever the number of observations or conflicts.
# Measured 2026-12-12: 16/19, 13/16, 13/16 and 16/19.
THREAT_ADAPTERS_BUDGETS = {
    'threat_exposure:adapters_status': (19, 22),
    'threat_exposure:adapters_conflicts': (16, 19),
    'threat_exposure:adapters_conflict': (16, 19),
    'threat_exposure:adapters_control': (19, 22),
}


class ThreatAdaptersBudgetTests(PageBudgetBase):

    def setUp(self):
        super().setUp()
        from threat_exposure.tests.test_foundation import set_system
        set_system(threat_exposure_enabled=True)

    def conflicts(self, org, n):
        from datetime import timedelta as td

        from threat_exposure.models import ControlAssessment, ControlDefinition, Observation, ObservationConflict
        controls = list(ControlDefinition.objects.filter(category='monitoring', is_active=True).order_by('pk'))
        start = ObservationConflict.objects.filter(organization=org).count()
        out = []
        now = timezone.now()
        for i in range(start, start + n):
            ctl = controls[i % len(controls)]
            row, _c = ControlAssessment.objects.get_or_create(
                organization=org, control=ctl, scope_key='customer',
                defaults={'state': 'missing', 'provenance': 'manual'})
            obs = Observation.objects.create(organization=org, control=ctl, control_assessment=row,
                                             source='integration', adapter_key=f'budget{i}',
                                             normalized_status='enabled_unverified', observed_at=now,
                                             fresh_until=now + td(days=7), last_sync_at=now,
                                             raw_payload={'source_connected': True})
            out.append(ObservationConflict.objects.create(
                organization=org, control=ctl, control_assessment=row, adapter_key=f'budget{i}', observation=obs,
                recorded_state='missing', observed_state='enabled_unverified', summary=f'Budget {i}'))
        return out

    def counts(self, user, org, c):
        self.login(user, org)
        out = {}
        for name in THREAT_ADAPTERS_BUDGETS:
            if name.endswith('_conflict'):
                args = [org.pk, c.pk]
            elif name.endswith('_control'):
                args = [org.pk, c.control_assessment_id]
            else:
                args = [org.pk]
            response, n = self.warm_count(reverse(name, args=args))
            self.assertEqual(response.status_code, 200, name)
            out[name] = n
        return out

    def test_adapter_pages_stay_within_budget_and_are_independent_of_row_count(self):
        org = self.orgs[0]
        c = self.conflicts(org, 3)[0]
        for column, user in ((0, self.superuser), (1, self.technician('budget_adapt_tech', orgs=[org]))):
            few = self.counts(user, org, c)
            for name, n in few.items():
                with self.subTest(page=name, column=column):
                    self.assertLessEqual(n, THREAT_ADAPTERS_BUDGETS[name][column], f'{name} ran {n} queries')
        self.conflicts(org, 9)
        self.conflicts(self.orgs[1], 4)
        self.assertEqual(self.counts(user, org, c), few)


# 118.25: the threat intelligence pages (advisories affecting a customer, the
# MSP-wide affected customer report, the advisory store), (superuser, MSP
# technician), module and "Threat intelligence" on, stored matches only. The
# count is fixed whatever the number of advisories and matches. Measured
# 2026-12-12: 15/18, 13/16 and 12/15.
THREAT_INTEL_BUDGETS = {
    # 119.15 added the Threat Intelligence summary and timeline (a fixed 8 queries): 26/29 measured 2026-12-15.
    # 119.15 drill-down by location: one query without locations, a fixed five with them.
    'threat_exposure:intel_customer': (28, 31),
    'threat_exposure:intel_affected': (16, 19),
    'threat_exposure:intel_advisories': (15, 18),
}


class ThreatIntelBudgetTests(PageBudgetBase):

    def setUp(self):
        super().setUp()
        from threat_exposure.models import ThreatExposureSettings
        from threat_exposure.tests.test_foundation import set_system
        set_system(threat_exposure_enabled=True)
        st = ThreatExposureSettings.get()
        st.threat_intel_enabled = True
        st.save()

    def matches(self, org, n):
        from threat_exposure import intel
        from threat_exposure.models import Advisory, ExternalService
        start = Advisory.objects.count()
        for i in range(n):
            Advisory.objects.create(key=f'BUDGET-{start + i}', title='Budget', product=f'Budget App {start + i}',
                                    affected_versions='<2', exploited=bool(i % 2),
                                    references=['https://example.invalid/a'])
            ExternalService.objects.create(organization=org, name=f'Budget App {start + i}', app_version='1.0')
        intel.correlate_org(org)

    def counts(self, user, org):
        self.login(user, org)
        out = {}
        for name in THREAT_INTEL_BUDGETS:
            args = [org.pk] if name.endswith('customer') else []
            response, n = self.warm_count(reverse(name, args=args))
            self.assertEqual(response.status_code, 200, name)
            out[name] = n
        return out

    def test_intel_pages_stay_within_budget_and_are_independent_of_row_count(self):
        org = self.orgs[0]
        self.matches(org, 3)
        for column, user in ((0, self.superuser), (1, self.technician('budget_intel_tech', orgs=[org]))):
            few = self.counts(user, org)
            for name, n in few.items():
                with self.subTest(page=name, column=column):
                    self.assertLessEqual(n, THREAT_INTEL_BUDGETS[name][column], f'{name} ran {n} queries')
        self.matches(org, 9)
        self.matches(self.orgs[1], 4)
        self.assertEqual(self.counts(user, org), few)


# 119.3: the technology catalog pages (products, manufacturers, review queue,
# one product), (superuser, MSP technician holding threat_manage_catalog for
# every customer), module and "Threat intelligence" on. The count is fixed
# whatever the number of products, aliases and unmatched strings.
THREAT_TI_CATALOG_BUDGETS = {
    'threat_exposure:catalog_list': (20, 23),
    'threat_exposure:catalog_manufacturers': (18, 21),
    'threat_exposure:catalog_review': (18, 21),
    'threat_exposure:catalog_product': (22, 25),
}


class ThreatCatalogBudgetTests(PageBudgetBase):

    def setUp(self):
        super().setUp()
        from threat_exposure.models import ThreatExposureSettings
        from threat_exposure.tests.test_foundation import set_system
        set_system(threat_exposure_enabled=True)
        st = ThreatExposureSettings.get()
        st.threat_intel_enabled = True
        st.save()

    def grow(self, n):
        from threat_exposure.catalog import review
        from threat_exposure.models import Manufacturer, Product, ProductAlias, ProductIdentifier
        start = Manufacturer.objects.count()
        for i in range(n):
            m = Manufacturer.objects.create(name=f'Budget Vendor {start + i}',
                                            normalized_name=f'budget vendor {start + i}')
            p = Product.objects.create(manufacturer=m, name=f'Budget Product {start + i}',
                                       normalized_name=f'budget product {start + i}')
            ProductAlias.objects.create(product=p, pattern=f'bp {start + i}', normalized_pattern=f'bp {start + i}')
            ProductIdentifier.objects.create(product=p, kind='cpe23', value=f'cpe:2.3:a:budget:p{start + i}')
        review.record_unmatched([{'vendor': f'V{start + i}', 'product': f'Unknown thing {start + i}',
                                  'source': 'rmm', 'organization_id': self.orgs[0].pk} for i in range(n)])

    def counts(self, user):
        from threat_exposure.models import Product
        self.login(user)
        pk = Product.objects.get(normalized_name='windows server 2016').pk
        out = {}
        for name in THREAT_TI_CATALOG_BUDGETS:
            args = [pk] if name == 'threat_exposure:catalog_product' else []
            response, n = self.warm_count(reverse(name, args=args))
            self.assertEqual(response.status_code, 200, name)
            out[name] = n
        return out

    def test_catalog_pages_stay_within_budget_and_are_independent_of_row_count(self):
        self.grow(3)
        for column, user in ((0, self.superuser), (1, self.technician('budget_catalog_tech'))):
            few = self.counts(user)
            for name, n in few.items():
                with self.subTest(page=name, column=column):
                    self.assertLessEqual(n, THREAT_TI_CATALOG_BUDGETS[name][column], f'{name} ran {n} queries')
        self.grow(9)
        self.assertEqual(self.counts(user), few)


# 119.4: the intelligence source administration (sources list, one source with
# its fetch runs) and the capability registry, (superuser, MSP technician),
# module and "Threat intelligence" on, stored rows only (no outbound call).
# The count is fixed whatever the number of sources, runs or declarations.
THREAT_TI_SOURCES_BUDGETS = {
    'threat_exposure:ti_sources': (17, 20),   # +1: vendor prioritisation reads the inventory vendors once (119.7)
    'threat_exposure:ti_source': (16, 19),
    'threat_exposure:ti_capabilities': (26, 29),
}


class ThreatIntelSourcesBudgetTests(PageBudgetBase):

    def setUp(self):
        super().setUp()
        from threat_exposure.models import ThreatExposureSettings
        from threat_exposure.tests.test_foundation import set_system
        set_system(threat_exposure_enabled=True)
        st = ThreatExposureSettings.get()
        st.threat_intel_enabled = True
        st.save()

    def rows(self, n):
        from threat_exposure.models import IntelFetchRun, IntelSource
        from threat_exposure.sources import builtin
        src = builtin.ensure_source('cisa_kev')
        start = IntelSource.objects.count()
        for i in range(n):
            other = IntelSource.objects.create(key=f'budget-{start + i}', label=f'Budget {i}', kind='custom',
                                               url=f'https://budget{i}.example.com/feed')
            IntelFetchRun.objects.create(source=other, started_at=timezone.now(), ok=False, error='x')
            IntelFetchRun.objects.create(source=src, started_at=timezone.now(), ok=True)
        return src

    def counts(self, user, src):
        self.login(user)
        out = {}
        for name in THREAT_TI_SOURCES_BUDGETS:
            args = [src.pk] if name.endswith('ti_source') else []
            response, n = self.warm_count(reverse(name, args=args))
            self.assertEqual(response.status_code, 200, name)
            out[name] = n
        return out

    def test_source_pages_stay_within_budget_and_are_independent_of_row_count(self):
        src = self.rows(3)
        for column, user in ((0, self.superuser), (1, self.technician('budget_ti_src_tech'))):
            few = self.counts(user, src)
            for name, n in few.items():
                with self.subTest(page=name, column=column):
                    self.assertLessEqual(n, THREAT_TI_SOURCES_BUDGETS[name][column], f'{name} ran {n} queries')
        self.rows(9)
        self.assertEqual(self.counts(user, src), few)


# 119.29: the intelligence health page, (superuser, MSP technician scoped to one
# customer), module and "Threat intelligence" on, stored rows only. The count
# is fixed whatever the number of sources, fetch runs, customers and adapter runs.
THREAT_TI_HEALTH_BUDGETS = {
    'threat_exposure:ti_health': (30, 33),
}


class ThreatIntelHealthBudgetTests(PageBudgetBase):

    def setUp(self):
        super().setUp()
        from threat_exposure.models import ThreatExposureSettings
        from threat_exposure.tests.test_foundation import set_system
        set_system(threat_exposure_enabled=True)
        st = ThreatExposureSettings.get()
        st.threat_intel_enabled = True
        st.save()

    def rows(self, n):
        from threat_exposure.models import AdapterRun, IntelFetchRun, IntelSource
        start = IntelSource.objects.count()
        for i in range(n):
            src = IntelSource.objects.create(key=f'health-{start + i}', label=f'Health {i}', kind='custom',
                                             url=f'https://health{i}.example.com/feed', enabled=True,
                                             consecutive_failures=i % 2, last_attempt_at=timezone.now())
            IntelFetchRun.objects.create(source=src, started_at=timezone.now(), ok=bool(i % 2), error='x')
            for org in self.orgs[:2]:
                AdapterRun.objects.update_or_create(organization=org, adapter_key=f'inventory.h{start + i}',
                                                    defaults={'ok': False, 'error': 'x'})

    def counts(self, user):
        self.login(user)
        out = {}
        for name in THREAT_TI_HEALTH_BUDGETS:
            response, n = self.warm_count(reverse(name))
            self.assertEqual(response.status_code, 200, name)
            out[name] = n
        return out

    def test_health_page_stays_within_budget_and_is_independent_of_row_count(self):
        self.rows(3)
        for column, user in ((0, self.superuser), (1, self.technician('budget_ti_health_tech', orgs=[self.orgs[0]]))):
            few = self.counts(user)
            for name, n in few.items():
                with self.subTest(page=name, column=column):
                    self.assertLessEqual(n, THREAT_TI_HEALTH_BUDGETS[name][column], f'{name} ran {n} queries')
        self.rows(9)
        self.assertEqual(self.counts(user), few)


# 119.5: the technology inventory pages (all customers, one customer, its
# consolidated assets, one product at one customer), (superuser, MSP technician
# scoped to the customer), module, "Threat intelligence" and "Customer impact
# assessment" on, stored rows only. The count is fixed whatever the number of
# assets, observations and products.
THREAT_TI_INVENTORY_BUDGETS = {
    'threat_exposure:ti_inventory': (23, 23),
    'threat_exposure:ti_inventory_customer': (34, 34),
    'threat_exposure:ti_inventory_assets': (21, 21),
    'threat_exposure:ti_inventory_product': (25, 25),
}


class ThreatInventoryBudgetTests(PageBudgetBase):

    def setUp(self):
        super().setUp()
        from threat_exposure.models import ThreatExposureSettings
        from threat_exposure.tests.test_foundation import set_system
        set_system(threat_exposure_enabled=True)
        st = ThreatExposureSettings.get()
        st.threat_intel_enabled = True
        st.intel_impact_enabled = True
        st.save()

    def grow(self, org, n):
        from assets.models import Asset
        from threat_exposure.inventory import runner
        start = Asset.objects.count()
        for i in range(n):
            Asset.objects.create(organization=org, name=f'Budget PC {start + i}', manufacturer='Dell',
                                 model=f'OptiPlex {start + i}', serial_number=f'BUDGET-SN-{start + i}',
                                 os_name='Windows 11', os_version='10.0.22631', asset_type='switch' if i % 2 else 'desktop')
        runner.run(lambda _m: None)

    def counts(self, user, org, product_id):
        self.login(user, org)
        out = {}
        for name in THREAT_TI_INVENTORY_BUDGETS:
            args = [] if name == 'threat_exposure:ti_inventory' else (
                [org.pk, product_id] if name.endswith('product') else [org.pk])
            response, n = self.warm_count(reverse(name, args=args))
            self.assertEqual(response.status_code, 200, name)
            out[name] = n
        return out

    def test_inventory_pages_stay_within_budget_and_are_independent_of_row_count(self):
        from threat_exposure.models import Product
        org = self.orgs[0]
        pid = Product.objects.get(normalized_name='windows 11').pk
        self.grow(org, 3)
        for column, user in ((0, self.superuser), (1, self.technician('budget_inv_tech', orgs=[org]))):
            few = self.counts(user, org, pid)
            for name, n in few.items():
                with self.subTest(page=name, column=column):
                    self.assertLessEqual(n, THREAT_TI_INVENTORY_BUDGETS[name][column], f'{name} ran {n} queries')
        self.grow(org, 9)
        self.assertEqual(self.counts(user, org, pid), few)


# 119.6: the custom intelligence source form (superuser, MSP technician), module and "Threat
# intelligence" on; the fetcher choices come from the in-memory registry (no query per source).
THREAT_TI_FEEDS_BUDGETS = {
    'threat_exposure:ti_source_add': (14, 17),
}


class ThreatIntelFeedsBudgetTests(PageBudgetBase):

    def setUp(self):
        super().setUp()
        from threat_exposure.models import ThreatExposureSettings
        from threat_exposure.tests.test_foundation import set_system
        set_system(threat_exposure_enabled=True)
        st = ThreatExposureSettings.get()
        st.threat_intel_enabled = True
        st.save()

    def grow(self, n):
        from threat_exposure.models import IntelSource
        start = IntelSource.objects.count()
        for i in range(n):
            IntelSource.objects.create(key=f'feeds-budget-{start + i}', label=f'Budget {i}', kind='custom',
                                       url=f'https://feeds{i}.example.com/feed')

    def counts(self, user):
        self.login(user)
        out = {}
        for name in THREAT_TI_FEEDS_BUDGETS:
            response, n = self.warm_count(reverse(name))
            self.assertEqual(response.status_code, 200, name)
            out[name] = n
        return out

    def test_feed_pages_stay_within_budget_and_are_independent_of_row_count(self):
        self.grow(3)
        for column, user in ((0, self.superuser), (1, self.technician('budget_ti_feeds_tech'))):
            few = self.counts(user)
            for name, n in few.items():
                with self.subTest(page=name, column=column):
                    self.assertLessEqual(n, THREAT_TI_FEEDS_BUDGETS[name][column], f'{name} ran {n} queries')
        self.grow(9)
        self.assertEqual(self.counts(user), few)


# 119.20: the import builder (sources and history, new import, mapping
# templates, one run with its errors), (superuser, MSP technician holding
# threat_manage_integrations for every customer), module, "Threat
# intelligence" and "Integration adapters" on, stored rows only. The count is
# fixed whatever the number of runs, row errors and templates.
THREAT_TI_IMPORTS_BUDGETS = {
    'threat_exposure:ti_imports': (18, 21),
    'threat_exposure:ti_import_new': (16, 19),
    'threat_exposure:ti_import_templates': (16, 19),
    'threat_exposure:ti_import_run': (20, 23),
}


class ThreatImportBudgetTests(PageBudgetBase):

    def setUp(self):
        super().setUp()
        from threat_exposure.models import ThreatExposureSettings
        from threat_exposure.tests.test_foundation import set_system
        set_system(threat_exposure_enabled=True)
        st = ThreatExposureSettings.get()
        st.threat_intel_enabled = True
        st.integration_adapters_enabled = True
        st.save()

    def grow(self, n):
        from threat_exposure.models import ConnectorDefinition, ImportRowError, ImportRun, MappingTemplate
        start = ConnectorDefinition.objects.count()
        run = None
        for i in range(n):
            conn = ConnectorDefinition.objects.create(key=f'budget-imp-{start + i}', name=f'Budget {i}', kind='file',
                                                      enabled=True)
            MappingTemplate.objects.create(key=f'budget-tpl-{start + i}', name=f'Budget template {i}', kind='file',
                                           mapping={'fields': {'asset_hostname': {'source': 'h'}}})
            run = ImportRun.objects.create(connector=conn, kind='file', file_name=f'b{i}.csv', dry_run=False,
                                           status='partial', user=self.superuser,
                                           checkpoint={'org_ids': [self.orgs[0].pk],
                                                       'summary': {'rows_total': 3, 'per_org': {
                                                           str(self.orgs[0].pk): {'rows': 2, 'facts': 4,
                                                                                  'linked': 1}}}})
            ImportRowError.objects.bulk_create([ImportRowError(run=run, row_number=r, field='customer',
                                                               message='not mapped') for r in range(5)])
        return run

    def counts(self, user, run):
        self.login(user)
        out = {}
        for name in THREAT_TI_IMPORTS_BUDGETS:
            args = [run.pk] if name.endswith('ti_import_run') else []
            response, n = self.warm_count(reverse(name, args=args))
            self.assertEqual(response.status_code, 200, name)
            out[name] = n
        return out

    def test_import_pages_stay_within_budget_and_are_independent_of_row_count(self):
        run = self.grow(3)
        for column, user in ((0, self.superuser), (1, self.technician('budget_ti_imp_tech'))):
            few = self.counts(user, run)
            for name, n in few.items():
                with self.subTest(page=name, column=column):
                    self.assertLessEqual(n, THREAT_TI_IMPORTS_BUDGETS[name][column], f'{name} ran {n} queries')
        self.grow(9)
        self.assertEqual(self.counts(user, run), few)


# 119.21: the REST and webhook connector pages (list, one connector with its
# runs and row errors), (superuser, MSP technician), module, "Threat
# intelligence" and "Integration adapters" on, stored rows only (no outbound
# call). The count is fixed whatever the number of connectors and runs.
THREAT_TI_CONNECTORS_REST_BUDGETS = {
    'threat_exposure:ti_connectors_rest': (40, 40),
    'threat_exposure:ti_connector_rest': (40, 40),
}


class ThreatConnectorsRestBudgetTests(PageBudgetBase):

    def setUp(self):
        super().setUp()
        from threat_exposure.models import ThreatExposureSettings
        from threat_exposure.tests.test_foundation import set_system
        set_system(threat_exposure_enabled=True)
        st = ThreatExposureSettings.get()
        st.threat_intel_enabled = True
        st.integration_adapters_enabled = True
        st.save()

    def rows(self, n):
        from threat_exposure.models import ConnectorDefinition, ImportRowError, ImportRun
        first, _c = ConnectorDefinition.objects.get_or_create(
            key='budget-rest', defaults={'name': 'Budget REST', 'kind': 'rest', 'organization': self.orgs[0],
                                         'base_url': 'https://api.example.com/v1', 'allowed_host': 'api.example.com'})
        start = ConnectorDefinition.objects.count()
        for i in range(n):
            ConnectorDefinition.objects.create(key=f'budget-{start + i}', name=f'Budget {start + i}',
                                               kind='webhook' if i % 2 else 'rest',
                                               organization=self.orgs[i % len(self.orgs)])
            run = ImportRun.objects.create(connector=first, kind='rest', status='partial')
            ImportRowError.objects.create(run=run, row_number=i + 1, message='x')
        return first

    def counts(self, user, conn):
        self.login(user)
        out = {}
        for name in THREAT_TI_CONNECTORS_REST_BUDGETS:
            args = [conn.pk] if name.endswith('ti_connector_rest') else []
            response, n = self.warm_count(reverse(name, args=args))
            self.assertEqual(response.status_code, 200, name)
            out[name] = n
        return out

    def test_connector_pages_stay_within_budget_and_are_independent_of_row_count(self):
        conn = self.rows(3)
        for column, user in ((0, self.superuser), (1, self.technician('budget_ti_conn_tech'))):
            few = self.counts(user, conn)
            for name, n in few.items():
                with self.subTest(page=name, column=column):
                    self.assertLessEqual(n, THREAT_TI_CONNECTORS_REST_BUDGETS[name][column], f'{name} ran {n} queries')
        self.rows(9)
        self.assertEqual(self.counts(user, conn), few)


# 152.30 / 152.40 / 152.41 / 152.78 (2026-12-20): the dashboard widgets and endpoints changed in the
# finishing pass, as fetched by the page (core:dashboard_widget, locations map endpoints), superuser in
# Global View and with a customer selected. Ceilings are the measured counts plus a little headroom;
# DashboardWidgetBudgetTests also checks that they do not grow with outages, contracts or sites.
WIDGET_BUDGETS = {
    # (path builder, Global View ceiling, one-customer ceiling)
    'attention': (32, 32),
    'lib_g_contracts': (16, None),
    'lib_g_business': (20, None),
    'map_data': (24, 26),
    'location_map_data': (None, 16),
    'global_location_map_data': (16, 16),
}


class DashboardWidgetBudgetTests(PageBudgetBase):

    def login_view(self, org=None):
        self.client.force_login(self.superuser)
        s = self.client.session
        s['2fa_prompted'] = True
        if org is None:
            s.pop('current_organization_id', None)
            s['global_view_mode'] = True
        else:
            s['global_view_mode'] = False
            s['current_organization_id'] = org.pk
        s.save()

    def wpath(self, key):
        if key == 'map_data':
            return reverse('locations:dashboard_map_data')
        if key in ('location_map_data', 'global_location_map_data'):
            return reverse(f'locations:{key}')
        return reverse('core:dashboard_widget', args=[key]) + '?w=10&h=8'

    def data(self, n):
        from integrations.models import RMMAlert, RMMConnection, RMMDevice
        from locations.models import Location
        from monitoring.models import WebsiteMonitor
        from psa.models import Contract
        from psa.routing.models import AlertIncident
        today = timezone.localdate()
        org = self.orgs[1]
        conn, _ = RMMConnection.objects.get_or_create(
            organization=org, name='Budget RMM', defaults={'provider_type': 'ninjaone', 'base_url': 'https://r.test'})
        base = Location.objects.count()
        for i in range(n):
            k = base + i
            AlertIncident.objects.create(organization=org, site_key=f'b{k}', site_name=f'Budget site {k}')
            dev = RMMDevice.objects.create(organization=org, connection=conn, external_id=f'bd{k}',
                                           device_name=f'bd{k}', device_type='server')
            RMMAlert.objects.create(organization=org, connection=conn, device=dev, external_id=f'ba{k}',
                                    alert_type='offline', message='down', severity='critical', status='active',
                                    triggered_at=timezone.now())
            loc = Location.objects.create(organization=org, name=f'Budget site {k}', latitude=40, longitude=-70)
            WebsiteMonitor.objects.create(organization=org, site=loc, name=f'Budget mon {k}', url='https://b.test',
                                          status='down', alert_state='down', last_checked_at=timezone.now())
            Contract.objects.create(organization=org, client_org=org, name=f'Budget contract {k}', status='active',
                                    start_date=today - timedelta(days=30), end_date=today + timedelta(days=10),
                                    recurring_amount=Decimal('50.00'), billing_frequency='monthly')

    def counts(self, org):
        out = {}
        col = 1 if org is None else 2
        for key, spec in WIDGET_BUDGETS.items():
            if spec[col - 1] is None:
                continue
            response, n = self.warm_count(self.wpath(key))
            self.assertEqual(response.status_code, 200, key)
            out[key] = n
        return out

    def test_within_budget_and_independent_of_rows(self):
        for org in (None, self.orgs[1]):
            col = 0 if org is None else 1
            self.data(2)
            self.login_view(org)
            few = self.counts(org)
            for key, n in few.items():
                with self.subTest(view=org and org.name, widget=key):
                    self.assertLessEqual(n, WIDGET_BUDGETS[key][col], f'{key} ran {n} queries')
            self.data(12)
            many = self.counts(org)
            self.assertEqual(few, many, org and org.name)


# 153.150 scale acceptance: query ceilings for the pages and API lists of the tier benchmark
# (scripts/bench/scale_acceptance.py), at a small dataset, and the same count at a dataset several times larger.
# Measured counts are recorded in docs/optimization/scale/*.md; the ceilings below are the measured count plus headroom.
SCALE_PAGE_BUDGETS = {
    # name: (path builder key, superuser ceiling)
    'assets:asset_list': 22,
    'vault:password_list': 13,
    'accounts:organization_detail': 62,
    'psa:billing_review': 22,
    'core:dashboard_kpis': 20,
    'api:asset-list': 14,
    'api:password-list': 26,                  # 22 measured: the vault list serializer reads folders, tags and access per page
    'api:organization-list': 14,
    'api:contact-list': 14,
    'api:document-list': 14,
}


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, AGIT8OR_CONNECT_ENABLED=True)
class ScaleTierBudgetTests(PageBudgetBase):
    """153.150: the asset list, vault list, Customer 360, billing queue, dashboard figures, portal and the main API
    lists run the same number of queries when assets, vault entries, contacts, documents, comments and invoices grow
    several times over (the benchmark's three tiers differ by 8x in endpoints), and stay under a ceiling."""

    def grow(self, org, start, n):
        from assets.models import Asset, Contact
        from docs.models import Document
        from psa.models import Invoice
        from vault.models import Password
        for i in range(start, start + n):
            Asset.objects.create(organization=org, name=f'Scale PC {i}', asset_type='desktop')
            Password.objects.create(organization=org, title=f'Scale entry {i}', encrypted_password='dummy')
            Contact.objects.create(organization=org, first_name='Sam', last_name=f'Scale{i}',
                                   email=f'scale{i}@scale.example')
            Document.objects.create(organization=org, title=f'Scale doc {i}', slug=f'scale-doc-{org.pk}-{i}',
                                    body='x')
        for t in self.tickets(n, org=org):
            self.work(t, 1)

    def counts(self, org):
        self.login(self.superuser, org)
        out = {}
        for name in SCALE_PAGE_BUDGETS:
            path = reverse(name, args=[org.pk]) if name == 'accounts:organization_detail' else reverse(name)
            response, n = self.warm_count(path)
            self.assertEqual(response.status_code, 200, (name, response.status_code))
            out[name] = n
        return out

    def test_pages_stay_within_budget_and_do_not_grow_with_the_dataset(self):
        org = self.orgs[0]
        self.tickets(1, org=org)
        self.grow(org, 0, 3)
        few = self.counts(org)
        self.grow(org, 3, 24)
        many = self.counts(org)
        self.assertEqual(few, many)
        for name, ceiling in SCALE_PAGE_BUDGETS.items():
            with self.subTest(page=name):
                self.assertLessEqual(many[name], ceiling, f'{name} ran {many[name]} queries (budget {ceiling})')

    def test_portal_pages_do_not_grow_with_the_customers_tickets(self):
        from accounts.models import Membership, Role
        from psa.tests._base import grant_portal
        from psa.models import ClientPSASettings
        org = self.orgs[0]
        ClientPSASettings.objects.update_or_create(organization=org, defaults={'enabled': True, 'portal_enabled': True})
        user = User.objects.create_user('scale_portal', 'scale_portal@x.com', 'pw')
        grant_portal(Membership.objects.create(user=user, organization=org, role=Role.READONLY, is_active=True))
        self.login(user, org)
        path = reverse('portal:ticket_list')
        for t in self.tickets(2, org=org):
            t.requester_email = 'scale_portal@x.com'
            t.client_can_view = True
            t.save()
        _r, few = self.warm_count(path)
        for t in self.tickets(20, org=org):
            t.requester_email = 'scale_portal@x.com'
            t.client_can_view = True
            t.save()
        response, many = self.warm_count(path)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(few, many)
        self.assertLessEqual(many, 32)   # 28 measured
