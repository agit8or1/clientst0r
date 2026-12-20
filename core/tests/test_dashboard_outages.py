"""152.40 Needs attention: outages without a ticket; 152.41 Global View
contracts and business overview; 152.78 Needs attention rows ranked over the
most urgent reasons only (same rows, same order, one query).

Outages: an open site outage whose ticket is missing or closed, an active
critical RMM alert no alert record ties to an open ticket or open outage, an
enabled website monitor declared down; each read only where the viewer may
see it, never in the Mine scope, bounded queries.
"""
from datetime import timedelta
from decimal import Decimal

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core import dashboard_ops as ops
from core import dashboard_outages as do
from core.tests.test_dashboard_attention import _mk, _statuses
from core.tests.test_dashboard_ops import _OpsBase
from psa.tests._base import TEST_MIDDLEWARE


def _incident(org, name, ticket=None, members=3):
    from psa.routing.models import AlertIncident
    return AlertIncident.objects.create(organization=org, site_key=f'site:{name}', site_name=name,
                                        ticket=ticket, member_count=members)


def _rmm(org, ext, severity='critical'):
    from integrations.models import RMMAlert, RMMConnection, RMMDevice
    conn, _ = RMMConnection.objects.get_or_create(
        organization=org, name=f'Outage RMM {org.slug}',
        defaults={'provider_type': 'ninjaone', 'base_url': 'https://rmm.outage.test'})
    dev = RMMDevice.objects.create(organization=org, connection=conn, external_id=f'd-{ext}',
                                   device_name=f'srv-{ext}', device_type='server', is_online=False)
    return RMMAlert.objects.create(organization=org, connection=conn, device=dev, external_id=ext,
                                   alert_type='offline', message=f'Server {ext} offline', severity=severity,
                                   status='active', triggered_at=timezone.now() - timedelta(minutes=20))


def _monitor(org, name, **kw):
    from monitoring.models import WebsiteMonitor
    base = dict(organization=org, name=name, url='https://down.example.test', status='down',
                alert_state='down', last_checked_at=timezone.now())
    base.update(kw)
    return WebsiteMonitor.objects.create(**base)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class OutagesWithoutTicketTests(_OpsBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from psa.routing.models import AlertTicketLink
        a, b = cls.org_a, cls.org_b
        _running, _paused, closed = _statuses()
        cls.inc_open = _incident(a, 'Alpha HQ', ticket=None, members=4)
        cls.inc_tracked = _incident(a, 'Alpha Annex', ticket=cls.t_breach)
        done = _mk(a, 'Closed outage ticket', status=closed, closed_at=timezone.now())
        cls.inc_closed_ticket = _incident(a, 'Alpha Depot', ticket=done)
        cls.inc_b = _incident(b, 'Bravo Secret Site')
        cls.alert_free = _rmm(a, 'free1')
        cls.alert_linked = _rmm(a, 'linked1')
        AlertTicketLink.objects.create(source='rmm', connection=cls.alert_linked.connection,
                                       external_id='linked1', organization=a, disposition='created',
                                       ticket=cls.t_quiet)
        cls.alert_warning = _rmm(a, 'warn1', severity='warning')
        cls.mon_down = _monitor(a, 'Alpha portal down')
        _monitor(a, 'Alpha portal blip', alert_state='up')          # one failed check: not declared down
        _monitor(a, 'Alpha paused', is_enabled=False)
        _monitor(b, 'Bravo Secret portal')

    def outages(self, user, org=None, scope='all'):
        request = self.req(user, org)
        return do.build(request, org, scope, timezone.now(), limit=20)

    def titles(self, out):
        return {r['title'] for r in out['rows']}

    def test_only_outages_without_an_open_ticket(self):
        out = self.outages(self.root, self.org_a)
        t = self.titles(out)
        self.assertIn('Site outage at Alpha HQ', t)
        self.assertIn('Site outage at Alpha Depot', t)          # its ticket is closed
        self.assertNotIn('Site outage at Alpha Annex', t)       # open ticket
        self.assertIn('Server free1 offline', t)
        self.assertNotIn('Server linked1 offline', t)           # tied to an open ticket
        self.assertNotIn('Server warn1 offline', t)             # not critical
        self.assertIn('Website Alpha portal down is down', t)
        self.assertNotIn('Website Alpha portal blip is down', t)
        self.assertNotIn('Website Alpha paused is down', t)
        self.assertEqual(out['total'], 4)
        self.assertEqual(out['errors'], [])

    def test_rmm_alert_in_an_open_outage_is_counted_by_the_outage(self):
        from psa.routing.models import AlertTicketLink
        AlertTicketLink.objects.create(source='rmm', connection=self.alert_free.connection, external_id='free1',
                                       organization=self.org_a, disposition='outage_member', incident=self.inc_open)
        self.assertNotIn('Server free1 offline', self.titles(self.outages(self.root, self.org_a)))

    def test_mine_scope_has_none(self):
        self.assertEqual(self.outages(self.root, self.org_a, 'mine'), {'total': 0, 'rows': [], 'errors': []})

    def test_scoped_technician_never_sees_another_customer(self):
        for org in (None, self.org_a):
            out = self.outages(self.tech, org)
            text = repr(out)
            self.assertNotIn('Bravo', text, org)
            self.assertIn('Site outage at Alpha HQ', self.titles(out))

    def test_global_view_reads_every_customer_in_reach(self):
        t = self.titles(self.outages(self.root))
        self.assertIn('Site outage at Bravo Secret Site', t)
        self.assertIn('Website Bravo Secret portal is down', t)

    def test_customer_selected_reads_that_customer_only(self):
        self.assertNotIn('Bravo', repr(self.outages(self.root, self.org_a)))

    def test_new_ticket_link_needs_tickets_create(self):
        row = next(r for r in self.outages(self.root, self.org_a)['rows'] if r['kind'] == 'incident')
        self.assertIn(reverse('psa:ticket_create'), row['url'])
        self.assertIn(f'client={self.org_a.pk}', row['url'])

    def test_widget_shows_outages_above_tickets(self):
        w = self.att(self.root, self.org_a, size={'rows': 10}, settings={'scope': 'all'})
        self.assertTrue(w['outages'])
        self.assertEqual(w['outage_total'], 4)
        self.assertLessEqual(len(w['outages']) + len(w['rows']), 10)
        from django.template.loader import render_to_string
        html = render_to_string('core/dashboard/_w_attention.html', {'w': w})
        self.assertIn('dw-att-outages', html)
        self.assertIn('Site outage at Alpha HQ', html)
        if w['rows']:   # above the ticket list
            self.assertLess(html.index('dw-att-outages'), html.rindex('<ul class="dw-list'))
        self.assertNotIn('Bravo', html)

    def test_queries_do_not_grow_with_outages(self):
        request = self.req(self.root, None)
        now = timezone.now()
        with CaptureQueriesContext(connection) as few:
            do.build(request, None, 'all', now)
        for i in range(12):
            _incident(self.org_a, f'Bulk {i}')
            _rmm(self.org_a, f'bulk{i}')
            _monitor(self.org_a, f'Bulk monitor {i}')
        request = self.req(self.root, None)
        with CaptureQueriesContext(connection) as many:
            out = do.build(request, None, 'all', now)
        self.assertEqual(len(out['rows']), do.ROW_LIMIT)
        self.assertEqual(len(few), len(many))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AttentionRankedByReasonTests(_OpsBase):
    """152.78: rows read from the most urgent reasons only equal the one
    query ranking every ticket."""

    def test_same_rows_and_order_as_one_ranked_query(self):
        from psa import attention as att
        from psa.views import _scoped_ticket_qs
        now = timezone.now()
        for i in range(6):
            _mk(self.org_a, f'Extra P1 {i}', priority='P1', due=now + timedelta(hours=i))
            _mk(self.org_a, f'Extra unassigned {i}', due=now + timedelta(days=4))
        for user in (self.root, self.dispatcher, self.tech):
            for scope in ('mine', 'team', 'all'):
                request = self.req(user, None if user is self.root else self.org_a)
                p = att.prepare(request, _scoped_ticket_qs(request), scope, now)
                c = att.counts(p)
                for limit in (1, 3, 7, 45):
                    with self.subTest(user=user.username, scope=scope, limit=limit):
                        self.assertEqual([t.pk for t in att._ranked(p, limit)],
                                         [t.pk for t in att._ranked(p, limit, c)])

    def test_one_query_whatever_the_data(self):
        from psa import attention as att
        from psa.views import _scoped_ticket_qs
        now = timezone.now()
        request = self.req(self.root, self.org_a)
        for extra in (0, 8):
            for i in range(extra):
                _mk(self.org_a, f'Bulk P1 {extra}-{i}', priority='P1', due=now + timedelta(hours=i))
            p = att.prepare(request, _scoped_ticket_qs(request), 'all', now)
            c = att.counts(p)
            for limit in (1, 5, 45):
                with CaptureQueriesContext(connection) as ctx:
                    att._ranked(p, limit, c)
                self.assertEqual(len(ctx.captured_queries), 1, (extra, limit))


def _contract(org, name, *, end, auto_renew=False, amount='0', freq='none', status='active'):
    from psa.models import Contract
    return Contract.objects.create(organization=org, client_org=org, name=name, status=status,
                                   start_date=timezone.localdate() - timedelta(days=200), end_date=end,
                                   auto_renew=auto_renew, recurring_amount=Decimal(amount),
                                   billing_frequency=freq)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class GlobalContractsWidgetsTests(_OpsBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        today = timezone.localdate()
        _contract(cls.org_a, 'Alpha managed', end=today + timedelta(days=20), amount='1200.00', freq='monthly')
        _contract(cls.org_a, 'Alpha yearly', end=today + timedelta(days=300), auto_renew=True,
                  amount='1000.00', freq='yearly')
        _contract(cls.org_b, 'Bravo Secret retainer', end=today + timedelta(days=10), auto_renew=True,
                  amount='333.33', freq='quarterly')
        _contract(cls.org_b, 'Bravo lapsed', end=today - timedelta(days=3))
        _contract(cls.org_a, 'Alpha draft', end=today + timedelta(days=5), status='draft', amount='99', freq='monthly')

    def g(self, user, key):
        request = self.req(user, None, key)
        e = ops.entry(key)
        return request, e

    def test_registered_for_global_view_only(self):
        for key in ('lib_g_contracts', 'lib_g_business'):
            self.assertEqual(ops.entry(key)['scope'], 'global')

    def test_contract_renewals_across_customers(self):
        request, e = self.g(self.root, 'lib_g_contracts')
        self.assertTrue(e['gate'](request))
        w = e['build'](request, None, {'rows': 10})
        titles = [r['title'] for r in w['rows']]
        self.assertEqual(titles, ['Bravo lapsed', 'Bravo Secret retainer', 'Alpha managed'])
        self.assertEqual({c['label']: c['count'] for c in w['chips']},
                         {'Ending': 1, 'Auto-renewing': 1, 'Past end date': 1})

    def test_scoped_technician_gets_their_customers_only(self):
        request, e = self.g(self.tech, 'lib_g_contracts')
        if not e['gate'](request):
            return   # no Global View for a client-scoped technician
        self.assertNotIn('Bravo', repr(e['build'](request, None, {'rows': 10})))

    def test_customer_selected_is_refused(self):
        request = self.req(self.root, self.org_a, 'lib_g_contracts')
        self.assertFalse(ops.gate_g_contracts(request))
        from django.core.exceptions import PermissionDenied
        with self.assertRaises(PermissionDenied):
            ops.build_g_contracts(request, self.org_a)

    def test_business_overview_figures_are_stored_values(self):
        request, e = self.g(self.root, 'lib_g_business')
        self.assertTrue(e['gate'](request))
        w = e['build'](request, None, {'rows': 10})
        rows = {r['title']: r for r in w['rows']}
        # MRR: 1200.00 + 1000.00 / 12 + 333.33 / 3 (reports.queries.monthly_amount), drafts left out.
        expected = Decimal('1200.00') + Decimal('83.33') + Decimal('111.11')
        self.assertEqual(rows['Monthly recurring revenue']['right'], f'{expected:,.2f}')
        self.assertEqual(rows['Active contracts']['right'], '4')
        self.assertIn('Quotes awaiting the customer', rows)
        mrr, _n = ops._g_mrr(request)
        self.assertIsInstance(mrr, Decimal)

    def test_money_needs_the_financial_report_permission(self):
        request, e = self.g(self.tech2, 'lib_g_business')
        from reports.access import has_msp_wide_perm
        if has_msp_wide_perm(self.tech2, 'reports_view_financial', legacy='staff'):
            self.skipTest('role grants reports_view_financial')
        if e['gate'](request):
            titles = [r['title'] for r in e['build'](request, None, {'rows': 10})['rows']]
            self.assertNotIn('Monthly recurring revenue', titles)

    def test_customer_user_never_gets_them(self):
        request = self.req(self.customer, self.org_a, 'lib_g_business')
        self.assertFalse(ops.gate_g_business(request))
        self.assertFalse(ops.gate_g_contracts(request))

    def test_queries_do_not_grow_with_contracts(self):
        today = timezone.localdate()
        out = {}
        for label in ('few', 'many'):
            if label == 'many':
                for i in range(15):
                    _contract(self.org_a, f'Bulk {i}', end=today + timedelta(days=i), amount='10.00', freq='monthly')
            for key in ('lib_g_contracts', 'lib_g_business'):
                request, e = self.g(self.root, key)
                with CaptureQueriesContext(connection) as ctx:
                    e['build'](request, None, {'rows': 5})
                out[(label, key)] = len(ctx.captured_queries)
        for key in ('lib_g_contracts', 'lib_g_business'):
            self.assertEqual(out[('few', key)], out[('many', key)], key)
