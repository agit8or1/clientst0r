"""153.13 (OPT-003): the dispatch board's and the ranking's open-ticket count
per technician read the (assigned_to, status, closed_at) index (psa 0120) with
the status as a subquery. Before, each read every ticket a technician ever had
and joined its status: 4.5 s and 3.8 s at 1,000,000 tickets (SQLite)."""
from django.contrib.auth.models import User
from django.db import connection
from django.db.models import Count
from django.test import TestCase
from django.utils import timezone

from core.models import Organization
from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
from psa.my_work import open_by_status_id_q, open_q
from psa.tests._base import _make_msp_tech, _setup_seed


def _counts(q, ids):
    return dict(Ticket.objects.filter(q, assigned_to_id__in=ids).order_by()
                .values_list('assigned_to_id').annotate(n=Count('id')).values_list('assigned_to_id', 'n'))


class OpenCountTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        org = Organization.objects.create(name='Open Counts', slug='open-counts')
        cls.techs = [_make_msp_tech(User.objects.create_user(f'oc-tech-{i}', password='pw')) for i in range(3)]
        open_status = TicketStatus.objects.filter(is_terminal=False).first()
        done = TicketStatus.objects.filter(is_terminal=True).first()
        base = dict(organization=org, queue=Queue.objects.first(), ticket_type=TicketType.objects.first(),
                    priority=TicketPriority.objects.order_by('sort_order').first(), subject='oc')
        a, b, c = cls.techs
        for tech, status, closed in [(a, open_status, None), (a, open_status, None), (a, done, timezone.now()),
                                     (b, done, None), (b, open_status, timezone.now()), (c, open_status, None),
                                     (None, open_status, None)]:
            t = Ticket.objects.create(assigned_to=tech, status=status, **base)
            Ticket.objects.filter(pk=t.pk).update(closed_at=closed)   # past any save() hook

    def test_same_counts_as_open_q(self):
        ids = [u.pk for u in self.techs]
        new = _counts(open_by_status_id_q(), ids)
        self.assertEqual(new, _counts(open_q(), ids))
        self.assertEqual(new, {self.techs[0].pk: 2, self.techs[2].pk: 1})

    def test_status_is_a_subquery_not_a_join(self):
        sql = str(Ticket.objects.filter(open_by_status_id_q(), assigned_to_id__in=[1, 2]).values('id').query)
        self.assertNotIn('JOIN', sql.upper())
        self.assertIn('psa_ticket_statuses', sql)

    def test_index_answers_the_count_on_sqlite(self):
        idx = [i for i in Ticket._meta.indexes if i.name == 'psa_ticket_assignee_open_idx']
        self.assertEqual(idx and idx[0].fields, ['assigned_to', 'status', 'closed_at'])
        if connection.vendor != 'sqlite':
            self.skipTest('query plan checked on SQLite')
        qs = (Ticket.objects.filter(open_by_status_id_q(), assigned_to_id__in=[u.pk for u in self.techs])
              .order_by().values_list('assigned_to_id').annotate(n=Count('id')))
        sql, params = qs.query.sql_with_params()
        with connection.cursor() as cur:
            cur.execute('EXPLAIN QUERY PLAN ' + sql, params)
            plan = ' '.join(str(r[-1]) for r in cur.fetchall())
        self.assertIn('psa_ticket_assignee_open_idx', plan)

    def test_migration_gives_the_index_statistics_on_sqlite(self):
        """Without a sqlite_stat1 row the planner over-chose the new index for
        'assigned_to_id IS NULL' (Client 360: 5 ms -> 512 ms at 1,000,000)."""
        if connection.vendor != 'sqlite':
            self.skipTest('SQLite statistics')
        import importlib
        from types import SimpleNamespace
        mig = importlib.import_module('psa.migrations.0120_ticket_assignee_open_index')
        mig.analyze_new_index(None, SimpleNamespace(connection=connection))
        with connection.cursor() as cur:
            cur.execute("SELECT stat FROM sqlite_stat1 WHERE idx = 'psa_ticket_assignee_open_idx'")
            row = cur.fetchone()
        self.assertTrue(row and row[0].startswith('7 '), row)      # 7 tickets in this class


class TicketIndexes0121Tests(TestCase):
    """153.13 (OPT-012): updated_at and (organization, status) indexes, analyzed
    on SQLite by the migration (mobile dashboard 7.2 s -> 0.98 s, Client 360
    594 -> 275 ms at 1,000,000 tickets)."""

    @classmethod
    def setUpTestData(cls):
        OpenCountTests.setUpTestData.__func__(cls)

    def test_indexes_declared(self):
        names = {i.name: i.fields for i in Ticket._meta.indexes}
        self.assertEqual(names.get('psa_ticket_updated_at_idx'), ['updated_at'])
        self.assertEqual(names.get('psa_ticket_org_status_idx'), ['organization', 'status'])

    def test_migration_gives_both_indexes_statistics_on_sqlite(self):
        if connection.vendor != 'sqlite':
            self.skipTest('SQLite statistics')
        import importlib
        from types import SimpleNamespace
        mig = importlib.import_module('psa.migrations.0121_ticket_updated_and_org_status_indexes')
        mig.analyze_new_indexes(None, SimpleNamespace(connection=connection))
        with connection.cursor() as cur:
            cur.execute("SELECT idx FROM sqlite_stat1 WHERE idx IN ('psa_ticket_updated_at_idx', "
                        "'psa_ticket_org_status_idx')")
            self.assertEqual({r[0] for r in cur.fetchall()}, set(mig.NEW))
