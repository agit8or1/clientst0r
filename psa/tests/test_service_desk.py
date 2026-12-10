"""Service desk and dispatch, Batch 3 (113.18 - 113.24).

Pins:
  * one set of filters (customer, site, team, access group, owner, status,
    priority, SLA state) on the ticket list, saved queues and the dispatch
    console, with the same SLA definitions (113.18);
  * shared queues: who may share, who sees them, and that a shared queue's
    rows and counts follow the viewer's own scope (113.19);
  * the split-workspace pane: staff only, ticket scope only (113.20), JSON
    answers for its reply / time forms, drafts kept server-side (113.21);
  * the concurrent-update hold for replies and quick changes (113.22);
  * bulk ticket actions: preview first, confirmation required, per-ticket
    results, every single-ticket permission check still applied (113.23/113.24).
"""
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import Group, User
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role
from core.models import Organization, SavedView
from locations.models import Location
from psa import ticket_filters as tf
from psa.models import (
    Queue, Ticket, TicketComment, TicketDraft, TicketPriority, TicketStatus, TicketTimeEntry, TicketType,
)
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_for, _enable_psa_global, _make_msp_tech, _setup_seed
from tech_access.models import TechnicianGroup

LIST = reverse('psa:ticket_list')
JSON = {'HTTP_ACCEPT': 'application/json'}


class _Desk:
    @classmethod
    def _build(cls):
        _setup_seed()
        _enable_psa_global()
        cls.alpha = Organization.objects.create(name='Desk Alpha', slug='desk-alpha')
        cls.bravo = Organization.objects.create(name='Desk Bravo', slug='desk-bravo')
        for org in (cls.alpha, cls.bravo):
            _enable_psa_for(org)
        cls.admin = User.objects.create_superuser('desk_admin', 'da@msp.test', 'pw')
        cls.tech = _make_msp_tech(User.objects.create_user('desk_tech', 'dt@msp.test', 'pw'))
        cls.other = _make_msp_tech(User.objects.create_user('desk_other', 'do@msp.test', 'pw'))
        # A technician who only works Alpha.
        cls.scoped = _make_msp_tech(User.objects.create_user('desk_scoped', 'ds@msp.test', 'pw'))
        cls.scoped.profile.client_scope = 'selected'
        cls.scoped.profile.save()
        cls.scoped.profile.scope_organizations.set([cls.alpha])
        # Technicians work through their memberships (write access, as on a real install).
        for u, orgs in ((cls.tech, (cls.alpha, cls.bravo)), (cls.other, (cls.alpha, cls.bravo)),
                        (cls.scoped, (cls.alpha, cls.bravo))):
            for org in orgs:
                Membership.objects.create(user=u, organization=org, role=Role.OWNER, is_active=True)
        cls.customer = User.objects.create_user('desk_cust', 'c@alpha.test', 'pw')
        Membership.objects.create(user=cls.customer, organization=cls.alpha, role=Role.EDITOR, is_active=True)
        cls.team = Group.objects.create(name='Desk field team')
        cls.other.groups.add(cls.team)
        cls.agroup = TechnicianGroup.objects.create(name='Desk tier 2')
        cls.agroup.members.add(cls.tech)
        cls.site = Location.objects.create(organization=cls.alpha, name='Alpha HQ')
        cls.prio_hi = TicketPriority.objects.order_by('sort_order').first()
        cls.prio_lo = TicketPriority.objects.order_by('sort_order').last()
        cls.new = TicketStatus.objects.get(slug='new')

    @classmethod
    def _ticket(cls, subject, org=None, **kw):
        kw.setdefault('status', cls.new)
        kw.setdefault('priority', cls.prio_lo)
        return Ticket.objects.create(organization=org or cls.alpha, subject=subject, queue=Queue.objects.first(),
                                     ticket_type=TicketType.objects.first(), client_can_view=True, **kw)

    def _client(self, user):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        s['global_view_mode'] = True
        s.pop('current_organization_id', None)
        s.save()
        return c

    def _subjects(self, response):
        return {t.subject for t in response.context['tickets']}


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SharedFilterTests(_Desk, TestCase):
    """113.18: the shared filters on the ticket list and the dispatch console."""

    @classmethod
    def setUpTestData(cls):
        cls._build()
        now = timezone.now()
        cls.t_site = cls._ticket('At the HQ', site=cls.site, assigned_to=cls.tech)
        cls.t_team = cls._ticket('Field team job', assigned_to=cls.other, priority=cls.prio_hi)
        cls.t_bravo = cls._ticket('Bravo issue', org=cls.bravo)
        cls.t_soon = cls._ticket('Due within the hour', resolution_due_at=now + timedelta(minutes=50))
        cls.t_later = cls._ticket('Due in three hours', resolution_due_at=now + timedelta(hours=3))
        cls.t_late = cls._ticket('Already late', resolution_due_at=now - timedelta(hours=1))
        # New tickets may default to the customer's only site; only one is at HQ here.
        Ticket.objects.exclude(pk=cls.t_site.pk).update(site=None)

    def test_parse_drops_bad_values_and_keeps_repeats(self):
        f = tf.parse({'client': ['3', 'x', '3', '7'], 'sla': 'none', 'assigned': 'bogus'})
        self.assertEqual(f['client'], [3, 7])
        self.assertEqual(f['sla'], 'no_sla')  # older dispatch bookmarks
        self.assertEqual(f['assigned'], '')

    def test_site_team_access_group_and_owner(self):
        c = self._client(self.admin)
        self.assertEqual(self._subjects(c.get(LIST, {'site': self.site.pk})), {'At the HQ'})
        self.assertEqual(self._subjects(c.get(LIST, {'team': self.team.pk})), {'Field team job'})
        self.assertEqual(self._subjects(c.get(LIST, {'agroup': self.agroup.pk})), {'At the HQ'})
        self.assertEqual(self._subjects(c.get(LIST, {'assigned': self.other.pk})), {'Field team job'})
        both = self._subjects(c.get(f'{LIST}?client={self.alpha.pk}&client={self.bravo.pk}'))
        self.assertIn('Bravo issue', both)
        self.assertIn('At the HQ', both)

    def test_sla_states_match_the_shared_definitions(self):
        c = self._client(self.admin)
        at_risk = self._subjects(c.get(LIST, {'sla': 'at_risk'}))
        self.assertIn('Due within the hour', at_risk)
        self.assertNotIn('Due in three hours', at_risk)
        self.assertEqual(self._subjects(c.get(LIST, {'sla': 'breached'})), {'Already late'})
        from psa.my_work import end_of_today
        if end_of_today() - timezone.now() > timedelta(minutes=55):
            self.assertIn('Due within the hour', self._subjects(c.get(LIST, {'sla': 'due_today'})))

    def test_dispatch_uses_the_same_sla_states(self):
        c = self._client(self.admin)
        with mock.patch('psa.views.get_request_organization', return_value=None):
            r = c.get(reverse('psa:dispatch_board'), {'sla': 'at_risk'})
        self.assertEqual(r.status_code, 200)
        shown = {t.subject for t in r.context['board']['queue']['unassigned']}
        self.assertIn('Due within the hour', shown)
        # The console used a four-hour window; it now reads the list's states.
        self.assertNotIn('Due in three hours', shown)
        self.assertIn('sla=at_risk', r.context['list_query'])
        self.assertContains(r, 'data-dispatch-as-list')

    def test_list_links_to_dispatch_with_the_same_filters(self):
        r = self._client(self.admin).get(LIST, {'client': self.alpha.pk, 'sla': 'breached'})
        self.assertEqual(r.context['dispatch_query'], f'client={self.alpha.pk}&sla=breached')
        self.assertContains(r, 'data-open-dispatch')

    def test_filters_never_widen_scope(self):
        r = self._client(self.scoped).get(LIST, {'client': self.bravo.pk})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self._subjects(r), set())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SharedQueueTests(_Desk, TestCase):
    """113.19: personal and shared queues."""

    @classmethod
    def setUpTestData(cls):
        cls._build()
        cls._ticket('Alpha open one')
        cls._ticket('Bravo open one', org=cls.bravo)

    def _save(self, user, name, query, share=''):
        return self._client(user).post(reverse('core:saved_view_save'), {
            'list_key': 'tickets', 'name': name, 'query': query, 'share': share, 'next': LIST})

    def test_manager_shares_with_everyone_and_counts_follow_each_viewer(self):
        self._save(self.admin, 'All new', f'status={self.new.pk}', share='all')
        view = SavedView.objects.get(name='All new')
        self.assertTrue(view.shared)
        self.assertIsNone(view.shared_group)
        # A technician limited to Alpha sees the queue but only Alpha's ticket.
        r = self._client(self.scoped).get(reverse('psa:ticket_queues'))
        row = next(x for x in r.context['shared'] if x['name'] == 'All new')
        self.assertEqual(row['count'], 1)
        r = self._client(self.admin).get(reverse('psa:ticket_queues'))
        self.assertEqual(next(x for x in r.context['mine'] if x['name'] == 'All new')['count'], 2)
        # Opening it is the viewer's own list.
        lst = self._client(self.scoped).get(f'{LIST}?{view.query}')
        self.assertEqual(self._subjects(lst), {'Alpha open one'})

    def test_group_queue_only_for_members(self):
        self._save(self.admin, 'Tier 2 queue', 'assigned=unassigned', share=str(self.agroup.pk))
        from core.workspace import shared_views_for
        self.assertEqual([v.name for v in shared_views_for(self.tech, 'tickets')], ['Tier 2 queue'])
        self.assertEqual(list(shared_views_for(self.other, 'tickets')), [])
        self.assertEqual(list(shared_views_for(self.customer, 'tickets')), [])

    def test_non_manager_cannot_share(self):
        self._save(self.scoped, 'Mine shared?', 'assigned=me', share='all')
        self.assertFalse(SavedView.objects.filter(name='Mine shared?').exists())
        self._save(self.scoped, 'Mine', 'assigned=me')
        view = SavedView.objects.get(name='Mine')
        self.assertFalse(view.shared)
        r = self._client(self.scoped).post(reverse('core:saved_view_share', args=[view.pk]), {'share': 'all'})
        self.assertEqual(r.status_code, 404)
        view.refresh_from_db()
        self.assertFalse(view.shared)

    def test_manager_unshares_and_deletes_a_shared_queue(self):
        self._save(self.admin, 'Shared one', 'assigned=unassigned', share='all')
        view = SavedView.objects.get(name='Shared one')
        su2 = User.objects.create_superuser('desk_admin2', 'd2@msp.test', 'pw')
        c = self._client(su2)
        c.post(reverse('core:saved_view_share', args=[view.pk]), {'share': 'none'})
        view.refresh_from_db()
        self.assertFalse(view.shared)
        # Not shared any more: another manager can no longer delete it.
        c.post(reverse('core:saved_view_delete', args=[view.pk]))
        self.assertTrue(SavedView.objects.filter(pk=view.pk).exists())
        view.shared = True
        view.save()
        c.post(reverse('core:saved_view_delete', args=[view.pk]))
        self.assertFalse(SavedView.objects.filter(pk=view.pk).exists())

    def test_saved_ticket_views_keep_every_list_filter(self):
        from core.workspace import clean_query
        q = clean_query('tickets', 'site=4&team=2&agroup=3&sla=due_today&sort=age&bogus=1&due=today')
        self.assertEqual(q, 'site=4&team=2&agroup=3&sla=due_today&due=today&sort=age')

    def test_queues_page_is_staff_only(self):
        self.assertEqual(self._client(self.customer).get(reverse('psa:ticket_queues')).status_code, 403)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PaneAndConcurrencyTests(_Desk, TestCase):
    """113.20 - 113.22."""

    @classmethod
    def setUpTestData(cls):
        cls._build()
        cls.t = cls._ticket('Printer offline')
        cls.t_bravo = cls._ticket('Bravo only', org=cls.bravo)

    def test_pane_is_staff_only_and_scoped(self):
        TicketDraft.objects.create(user=self.tech, ticket=self.t, body='half written reply')
        r = self._client(self.tech).get(reverse('psa:ticket_pane', args=[self.t.ticket_number]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'half written reply')
        self.assertContains(r, 'name="seen_rev"')
        self.assertEqual(self._client(self.customer).get(
            reverse('psa:ticket_pane', args=[self.t.ticket_number])).status_code, 404)
        self.assertEqual(self._client(self.scoped).get(
            reverse('psa:ticket_pane', args=[self.t_bravo.ticket_number])).status_code, 404)

    def test_list_offers_split_view_to_staff_only(self):
        self.assertContains(self._client(self.tech).get(LIST), 'data-desk-split-toggle')
        self.assertNotContains(self._client(self.customer).get(LIST), 'data-desk-split-toggle')

    def _pane_markers(self, user):
        r = self._client(user).get(reverse('psa:ticket_pane', args=[self.t.ticket_number]))
        pane = r.content.decode()
        import re
        rev = re.search(r'name="seen_rev" value="([^"]+)"', pane).group(1)
        last = re.search(r'name="last_seen_comment_id" value="(\d+)"', pane).group(1)
        return rev, last

    def test_reply_is_held_when_someone_else_changed_the_ticket(self):
        rev, last = self._pane_markers(self.tech)
        # Someone else moves the status meanwhile (the ticket page's quick action).
        target = TicketStatus.objects.filter(is_terminal=False).exclude(pk=self.new.pk).first()
        self._client(self.other).post(reverse('psa:ticket_quick_action', args=[self.t.ticket_number]),
                                      {'action': 'set_status', 'status': target.pk})
        url = reverse('psa:ticket_post_comment', args=[self.t.ticket_number])
        c = self._client(self.tech)
        r = c.post(url, {'body': 'My answer', 'seen_rev': rev, 'last_seen_comment_id': last}, **JSON)
        self.assertEqual(r.status_code, 409)
        data = r.json()
        self.assertTrue(data['conflict'])
        self.assertTrue(any('desk_other' in ch['who'] and target.name in ch['what'] for ch in data['changes']))
        self.assertIn('rev', data['markers'])
        self.assertFalse(TicketComment.objects.filter(ticket=self.t, body='My answer').exists())
        self.assertEqual(TicketDraft.objects.get(user=self.tech, ticket=self.t).body, 'My answer')
        # Send anyway.
        r = c.post(url, {'body': 'My answer', 'seen_rev': rev, 'last_seen_comment_id': last,
                         'confirm_stale': '1'}, **JSON)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(TicketComment.objects.filter(ticket=self.t, body='My answer').exists())
        self.assertFalse(TicketDraft.objects.filter(user=self.tech, ticket=self.t).exists())

    def test_html_reply_is_held_with_who_changed_what(self):
        rev, last = self._pane_markers(self.tech)
        self._client(self.other).post(reverse('psa:ticket_quick_action', args=[self.t.ticket_number]),
                                      {'action': 'set_priority', 'priority': self.prio_hi.pk})
        r = self._client(self.tech).post(reverse('psa:ticket_post_comment', args=[self.t.ticket_number]),
                                         {'body': 'Typed on the page', 'seen_rev': rev}, follow=True)
        self.assertContains(r, 'NOT posted yet')
        self.assertContains(r, 'desk_other')
        self.assertFalse(TicketComment.objects.filter(body='Typed on the page').exists())

    def test_own_changes_do_not_hold_and_no_markers_means_no_check(self):
        rev, last = self._pane_markers(self.tech)
        c = self._client(self.tech)
        c.post(reverse('psa:ticket_quick_action', args=[self.t.ticket_number]),
               {'action': 'set_priority', 'priority': self.prio_hi.pk})
        r = c.post(reverse('psa:ticket_post_comment', args=[self.t.ticket_number]),
                   {'body': 'After my own change', 'seen_rev': rev, 'last_seen_comment_id': last}, **JSON)
        self.assertEqual(r.status_code, 200)
        r = self._client(self.other).post(reverse('psa:ticket_post_comment', args=[self.t.ticket_number]),
                                          {'body': 'Old client, no markers'}, **JSON)
        self.assertEqual(r.status_code, 200)

    def test_quick_change_is_held_too(self):
        rev, last = self._pane_markers(self.tech)
        self._client(self.other).post(reverse('psa:ticket_post_comment', args=[self.t.ticket_number]),
                                      {'body': 'Customer called back'})
        r = self._client(self.tech).post(
            reverse('psa:ticket_quick_action', args=[self.t.ticket_number]),
            {'action': 'set_priority', 'priority': self.prio_hi.pk, 'seen_rev': rev, 'last_seen_comment_id': last},
            **JSON)
        self.assertEqual(r.status_code, 409)
        self.assertIn('Customer called back', r.json()['changes'][0]['what'])
        self.t.refresh_from_db()
        self.assertEqual(self.t.priority_id, self.prio_lo.pk)

    def test_changes_endpoint(self):
        rev, last = self._pane_markers(self.tech)
        url = reverse('psa:ticket_changes', args=[self.t.ticket_number])
        self.assertEqual(self._client(self.tech).get(url, {'seen_rev': rev}).json()['changes'], [])
        self._client(self.other).post(reverse('psa:ticket_post_comment', args=[self.t.ticket_number]),
                                      {'body': 'Note from a colleague', 'is_internal': '1'})
        changes = self._client(self.tech).get(url, {'seen_rev': rev, 'last_seen_comment_id': last}).json()['changes']
        self.assertEqual(len(changes), 1)
        self.assertEqual(self._client(self.customer).get(url, {'seen_rev': rev}).status_code, 404)

    def test_time_entry_json_keeps_the_form_on_error(self):
        url = reverse('psa:time_entry_manual', args=[self.t.ticket_number])
        c = self._client(self.tech)
        r = c.post(url, {'minutes': '0', 'notes': 'x'}, **JSON)
        self.assertEqual(r.status_code, 400)
        r = c.post(url, {'minutes': '15', 'notes': 'Swapped toner', 'is_billable': '1'}, **JSON)
        self.assertEqual(r.json()['ok'], True)
        self.assertTrue(TicketTimeEntry.objects.filter(ticket=self.t, duration_minutes=15).exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class BulkActionTests(_Desk, TestCase):
    """113.23 / 113.24."""

    @classmethod
    def setUpTestData(cls):
        cls._build()
        cls.a1 = cls._ticket('Alpha one')
        cls.a2 = cls._ticket('Alpha two', assigned_to=cls.tech)
        cls.b1 = cls._ticket('Bravo one', org=cls.bravo)
        closed = TicketStatus.objects.filter(is_terminal=True).first()
        cls.done = cls._ticket('Already done', status=closed, closed_at=timezone.now())

    def _bulk(self, user, action, numbers, step='preview', **extra):
        data = {'action': action, 'ticket': numbers, 'bulk_step': step, 'next': LIST}
        data.update(extra)
        return self._client(user).post(reverse('psa:ticket_bulk'), data)

    def _rows(self, r):
        return {row['number']: row for row in r.context['rows']}

    def test_preview_lists_changes_and_skips_and_changes_nothing(self):
        nums = [self.a1.ticket_number, self.a2.ticket_number, self.done.ticket_number]
        r = self._bulk(self.admin, 'assign', nums, assignee_id=str(self.tech.pk))
        self.assertEqual(r.status_code, 200)
        rows = self._rows(r)
        self.assertEqual(rows[self.a1.ticket_number]['outcome'], 'change')
        self.assertIn('Already with', rows[self.a2.ticket_number]['detail'])
        self.assertEqual(rows[self.done.ticket_number]['detail'], 'Closed.')
        self.assertContains(r, 'id="bulkConfirm"')
        self.a1.refresh_from_db()
        self.assertIsNone(self.a1.assigned_to_id)

    def test_without_the_confirm_step_it_only_previews(self):
        r = self._client(self.admin).post(reverse('psa:ticket_bulk'), {
            'action': 'priority', 'ticket': [self.a1.ticket_number], 'priority': self.prio_hi.pk})
        self.assertEqual(r.context['mode'], 'preview')
        self.a1.refresh_from_db()
        self.assertEqual(self.a1.priority_id, self.prio_lo.pk)

    def test_confirm_reports_each_ticket(self):
        nums = [self.a1.ticket_number, self.b1.ticket_number, self.done.ticket_number, 'NOPE-1']
        r = self._bulk(self.scoped, 'priority', nums, step='confirm', priority=str(self.prio_hi.pk))
        self.assertEqual(r.context['mode'], 'results')
        rows = self._rows(r)
        self.assertEqual(rows[self.a1.ticket_number]['outcome'], 'changed')
        # Outside the technician's customers: never touched.
        self.assertEqual(rows[self.b1.ticket_number]['outcome'], 'skipped')
        self.assertIn('outside your access', rows[self.b1.ticket_number]['detail'])
        self.assertEqual(rows['NOPE-1']['outcome'], 'skipped')
        self.assertEqual(rows[self.done.ticket_number]['outcome'], 'skipped')
        self.a1.refresh_from_db()
        self.b1.refresh_from_db()
        self.assertEqual(self.a1.priority_id, self.prio_hi.pk)
        self.assertEqual(self.b1.priority_id, self.prio_lo.pk)
        self.assertTrue(TicketComment.objects.filter(ticket=self.a1, body__startswith='Priority:').exists())
        self.assertEqual((r.context['changed_count'], r.context['skipped_count']), (1, 3))

    def test_close_without_a_summary_is_skipped_with_the_reason(self):
        r = self._bulk(self.admin, 'close', [self.a1.ticket_number])
        row = self._rows(r)[self.a1.ticket_number]
        self.assertEqual(row['outcome'], 'skip')
        self.assertIn('resolution summary', row['detail'])
        r = self._bulk(self.admin, 'close', [self.a1.ticket_number], step='confirm',
                       resolution_summary='Fixed it', closure_category='fixed')
        self.assertIn(self._rows(r)[self.a1.ticket_number]['outcome'], ('changed', 'failed'))

    def test_a_failure_at_apply_time_is_reported(self):
        with mock.patch('psa.bulk_tickets.plan') as p:
            p.return_value = [{'number': self.a1.ticket_number, 'subject': 'x', 'ticket': self.a1,
                               'outcome': 'change', 'detail': 'Owner: unassigned → x'}]
            r = self._bulk(self.admin, 'assign', [self.a1.ticket_number], step='confirm', assignee_id='999999')
        self.assertEqual(self._rows(r)[self.a1.ticket_number]['outcome'], 'failed')

    def test_merge_skips_other_customers(self):
        r = self._bulk(self.admin, 'merge', [self.a2.ticket_number, self.b1.ticket_number],
                       target=self.a1.ticket_number, step='confirm')
        rows = self._rows(r)
        self.assertEqual(rows[self.a2.ticket_number]['outcome'], 'changed')
        self.assertIn('Different customer', rows[self.b1.ticket_number]['detail'])
        self.a2.refresh_from_db()
        self.assertEqual(self.a2.duplicate_of_id, self.a1.pk)

    def test_customers_cannot_use_bulk_actions(self):
        r = self._bulk(self.customer, 'priority', [self.a1.ticket_number], step='confirm',
                       priority=str(self.prio_hi.pk))
        self.assertEqual(r.status_code, 403)

    def test_list_shows_bulk_toolbar_for_staff(self):
        r = self._client(self.tech).get(LIST)
        self.assertContains(r, 'id="bulkForm"')
        self.assertContains(r, 'data-bulk-pick')
