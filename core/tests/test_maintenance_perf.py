"""Corrective maintenance pass (roadmap 51.125-51.139): deprecated APIs
replaced, and the behaviour of the hot-path functions that were split into
helpers pinned down."""
from datetime import datetime, timedelta, timezone as dt_timezone

from django.test import SimpleTestCase, TestCase


class RemovedDjangoUtcTests(SimpleTestCase):
    """django.utils.timezone.utc was removed in Django 5.0; naive times that
    reached it raised AttributeError. They are read as UTC again."""

    def test_rem0te_next_check_reads_a_naive_time_as_utc(self):
        from integrations.rem0te import reconcile
        at = reconcile.next_check_at({'checked_at': '2026-05-09T09:00:00', 'ok': True})
        self.assertEqual(at, datetime(2026, 5, 9, 9, 0, tzinfo=dt_timezone.utc) + reconcile.CHECK_EVERY)

    def test_connect_certificate_days_left_reads_a_naive_time_as_utc(self):
        from django.utils import timezone
        from connect import diagnostics
        not_after = (timezone.now() + timedelta(days=10, hours=1)).astimezone(dt_timezone.utc)
        self.assertEqual(diagnostics._days_left(not_after.replace(tzinfo=None).isoformat()), 10)
        self.assertIsNone(diagnostics._days_left(''))


class TicketListParamsTests(SimpleTestCase):
    """psa.views._ticket_list_params: the list's own filters, unknown values
    reset to '' (as _ticket_list_filter parsed them before the split)."""

    def parse(self, query):
        from django.http import QueryDict
        from psa.views import _ticket_list_params
        return _ticket_list_params(QueryDict(query))

    def test_known_values_are_kept(self):
        from psa import attention as att
        reason = next(iter(att.REASONS))
        p = self.parse(f'q=+printer+&type=7&age=3d&sort=age&attention={reason}&ascope=team&due=today'
                       '&queue=12&request_type=4')
        self.assertEqual(p, {'search': 'printer', 'type_id': '7', 'age': '3d', 'sort': 'age',
                             'attention': reason, 'ascope': 'team', 'due': 'today', 'work_queue': '',
                             'queue_id': '12', 'request_type': '4'})

    def test_unknown_values_are_dropped(self):
        p = self.parse('type=x&age=2y&sort=bogus&attention=nope&ascope=team&due=tomorrow&queue=abc'
                       '&request_type=zz')
        self.assertEqual({k: v for k, v in p.items() if v}, {})

    def test_work_queue_and_any(self):
        p = self.parse('queue=open&request_type=any&attention=any&ascope=bogus')
        self.assertEqual((p['work_queue'], p['queue_id'], p['request_type'], p['attention'], p['ascope']),
                         ('open', 'open', 'any', 'any', ''))

    def test_scope_needs_an_attention_filter(self):
        self.assertEqual(self.parse('ascope=mine')['ascope'], '')


class TicketListOrderTests(SimpleTestCase):

    def test_orders(self):
        from psa import attention as att
        from psa.models import Ticket
        from psa.views import _order_ticket_list
        qs = Ticket.objects.all()
        self.assertEqual(_order_ticket_list(qs, 'age', att).query.order_by, ('created_at',))
        self.assertEqual(_order_ticket_list(qs, 'escalated', att).query.order_by, ('-escalated_at',))
        self.assertEqual(_order_ticket_list(qs, 'newest', att).query.order_by, ('-created_at',))
        self.assertEqual(_order_ticket_list(qs, '', att).query.order_by, ('-created_at',))
        # 'attention' orders by the rank psa.attention.filter_for_list annotates.
        from unittest import mock
        with mock.patch.object(qs, 'order_by') as order_by:
            _order_ticket_list(qs, 'attention', att)
        order_by.assert_called_once_with(*att.ORDERING)
        with mock.patch('psa.my_work.order_by_sla', return_value='by-sla') as by_sla:
            self.assertEqual(_order_ticket_list(qs, 'deadline', att), 'by-sla')
        by_sla.assert_called_once_with(qs)


class NavigationHelperTests(SimpleTestCase):

    def test_exact_page_wins_over_its_section(self):
        from core.navigation import _settle_active
        entries = [{'key': 'psa:ticket_list', 'active': True}, {'key': 'core:workspace', 'active': True}]
        _settle_active(entries, 'core:workspace')
        self.assertEqual([e['active'] for e in entries], [False, True])

    def test_record_page_lights_its_list(self):
        from core.navigation import DETAIL_PARENT, _settle_active
        view, parent = next(iter(DETAIL_PARENT.items()))
        entries = [{'key': 'other', 'active': False}, {'key': parent, 'active': False}]
        _settle_active(entries, view)
        self.assertEqual([e['active'] for e in entries], [False, True])

    def test_shortcuts_first_one_wins_groups_before_their_entries(self):
        from core.navigation import _shortcuts
        groups = [
            {'shortcut': 'g d', 'label': 'Dashboard', 'entries': [{'label': 'Pins', 'shortcut': 'g p'},
                                                                  {'label': 'Again', 'shortcut': 'g d'}]},
            {'shortcut': '', 'label': 'No key', 'entries': [{'label': 'Tickets', 'shortcut': 'g t'},
                                                             {'label': 'None'}]},
        ]
        self.assertEqual(_shortcuts(groups), [{'key': 'g d', 'label': 'Dashboard'},
                                              {'key': 'g p', 'label': 'Pins'},
                                              {'key': 'g t', 'label': 'Tickets'}])

    def test_drawn_hrefs(self):
        from core.navigation import _drawn_hrefs
        state = {'groups': [{'entries': [{'href': '/a/', 'children': [{'href': '/a/b/'}]}]}],
                 'settings': {'href': '/settings/'}}
        self.assertEqual(_drawn_hrefs(state), {'/a/', '/a/b/', '/settings/'})
        self.assertEqual(_drawn_hrefs(dict(state, settings=None)), {'/a/', '/a/b/'})


class AssetListHelperTests(SimpleTestCase):

    def test_custom_field_choices(self):
        from assets.views import _custom_field_choices

        class Rows:
            def values_list(self, *a, **k):
                return [None, {}, {'status': 'Active', 'location': 'HQ'}, {'status': 'Active'},
                        {'location': 'Branch', 'status': ''}]
        self.assertEqual(_custom_field_choices(Rows()), ({'Active'}, {'HQ', 'Branch'}))

    def test_field_filters(self):
        from assets.models import Asset
        from assets.views import _field_filters
        qs = Asset.objects.all()
        self.assertIs(_field_filters(qs, '', '', '', '', ''), qs)
        sql = str(_field_filters(qs, 'desktop', 'Dell', 'Active', 'HQ', '1').query)
        for part in ('asset_type', 'manufacturer', 'needs_reorder', 'custom_fields'):
            self.assertIn(part, sql)


class OrganizationResolutionTests(TestCase):
    """core.middleware.CurrentOrganizationMiddleware after the split into
    helpers: customer users reach only clients they belong to."""

    @classmethod
    def setUpTestData(cls):
        from django.contrib.auth.models import User
        from accounts.models import Membership, UserProfile
        from core.models import Organization
        cls.a = Organization.objects.create(name='Res A', slug='res-a')
        cls.b = Organization.objects.create(name='Res B', slug='res-b')
        cls.c = Organization.objects.create(name='Res C', slug='res-c')
        cls.user = User.objects.create_user('res-user', 'r@example.com', 'pw')
        UserProfile.objects.get_or_create(user=cls.user)
        Membership.objects.create(user=cls.user, organization=cls.b, role='readonly')

    def resolve(self, session=None, preferred=None):
        from django.contrib.sessions.backends.signed_cookies import SessionStore
        from django.test import RequestFactory
        from accounts.models import UserProfile
        from core.middleware import CurrentOrganizationMiddleware
        UserProfile.objects.filter(user=self.user).update(preferred_organization=preferred)
        from django.contrib.auth.models import User
        request = RequestFactory().get('/')
        request.user = User.objects.get(pk=self.user.pk)
        request.session = SessionStore()
        request.session.update(session or {})
        CurrentOrganizationMiddleware(lambda r: None)._resolve(request)
        return request

    def test_session_client_without_membership_falls_back_to_a_membership(self):
        request = self.resolve({'current_organization_id': self.a.id})
        self.assertEqual(request.current_organization, self.b)
        self.assertEqual(request.session['current_organization_id'], self.b.id)

    def test_session_client_with_membership_is_kept(self):
        self.assertEqual(self.resolve({'current_organization_id': self.b.id}).current_organization, self.b)

    def test_preferred_client_needs_a_membership(self):
        self.assertEqual(self.resolve(preferred=self.c).current_organization, self.b)
        self.assertEqual(self.resolve(preferred=self.b).current_organization, self.b)

    def test_inactive_membership_selects_nothing(self):
        from accounts.models import Membership
        Membership.objects.filter(user=self.user).update(is_active=False)
        request = self.resolve({'current_organization_id': self.b.id})
        self.assertIsNone(request.current_organization)
        self.assertNotIn('current_organization_id', self.resolve().session)


class TicketForecastBalancesTests(SimpleTestCase):
    """psa.billing.ticket_charges.forecast reads an agreement's block
    balances once, not once per pending time entry (dict.setdefault built its
    default, a query, on every entry)."""

    def test_balances_read_once_per_agreement(self):
        from datetime import date
        from decimal import Decimal
        from types import SimpleNamespace
        from unittest import mock
        from psa.billing import ticket_charges as tc

        agreement = SimpleNamespace(pk=7, overage_rate=Decimal('0'), hourly_rate=Decimal('0'), total_hours=0)
        entries = [SimpleNamespace(pk=i, started_at=datetime(2026, 5, 9, 8 + i, tzinfo=dt_timezone.utc))
                   for i in range(4)]
        res = SimpleNamespace(agreement=agreement, treatment='prepaid', on_date=date(2026, 5, 9), minutes=30)
        with mock.patch.object(tc.coverage, 'resolve', return_value=res), \
                mock.patch.object(tc.ledger, 'block_balances', return_value={}) as balances, \
                mock.patch.object(tc.ledger, 'plan', return_value=([], 0, 0)), \
                mock.patch.object(tc.invoicing, 'cutoff', return_value=None), \
                mock.patch.object(tc.invoicing, 'before_cutoff', return_value=False):
            out = tc.forecast(SimpleNamespace(organization=None), entries, cut=None)
        self.assertEqual(balances.call_count, 1)
        self.assertEqual(sorted(out), [0, 1, 2, 3])
        self.assertEqual({v['prepaid_minutes'] for v in out.values()}, {30})
