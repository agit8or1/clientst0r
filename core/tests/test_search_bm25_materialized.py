"""153.13 (OPT-002): bm25() relevance reads the full-text index once per statement.

The relevance of each candidate row used to be a correlated subquery that ran
the whole MATCH again for that row (5.1 s for one ticket search at 100,000
tickets; docs/optimization/DATABASE.md). The MATCH is now materialized once
and looked up by rowid. These tests compare the scores with the previous
(correlated) form for tickets and documents, several queries (one word, two
words, an alias, a word only in the body, no match), and check the statement
runs the MATCH in a materialized table.
"""
import sqlite3

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from core import search_fulltext as sf
from core.models import Organization
from core.search_ranking import Bm25Relevance, relevance_expression
from docs.models import Document
from psa.tests._base import _setup_seed


class _Correlated(Bm25Relevance):
    template = Bm25Relevance.CORRELATED_TEMPLATE


def _scores(qs, fts_key, query, field, cls):
    expr = relevance_expression(qs, fts_key, query, field)
    if expr is None:
        return None
    if cls is _Correlated:
        # relevance_expression wraps the bm25 term in Coalesce(term, NO_SCORE).
        inner = expr.source_expressions[0]
        expr.source_expressions[0] = _Correlated(inner.fts_key, inner.match, len(inner.weights))
    return dict(qs.annotate(r=expr).values_list('pk', 'r'))


class Bm25MaterializedTests(TestCase):

    QUERIES = ('printer', 'printer toner', 'pc', 'invoice', 'zzznomatch', 'driver queue')

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
        cls.org = Organization.objects.create(name='Bm25 Co', slug='bm25-co')
        common = dict(organization=cls.org, queue=Queue.objects.first(), status=TicketStatus.objects.first(),
                      priority=TicketPriority.objects.first(), ticket_type=TicketType.objects.first())
        texts = [
            ('Printer offline', 'The printer in room 2 is offline.'),
            ('Printer toner low', 'Order toner for the printer.'),
            ('New PC for Anna', 'Set up a computer and the printer driver.'),
            ('Invoice question', 'Customer asks about invoice 1234.'),
            ('Print queue stuck', 'Clear the print queue; driver reinstall.'),
            ('Email', 'Mailbox full ' + 'filler ' * 40 + 'printer'),
        ]
        for i in range(3):
            for subject, body in texts:
                Ticket.objects.create(subject=f'{subject} {i}', description=body, **common)
                Document.objects.create(organization=cls.org, title=f'{subject} {i}', body=body, is_published=True)

    def setUp(self):
        sf.reset_cache()
        if not (sf.available('tickets') and sf.available('documents')):
            self.skipTest('SQLite FTS5 indexes not available')
        if sqlite3.sqlite_version_info < (3, 35, 0):
            self.skipTest('MATERIALIZED needs SQLite 3.35')

    def test_scores_equal_the_correlated_form(self):
        from psa.models import Ticket
        cases = [(Ticket.objects.filter(organization=self.org), 'tickets', 'subject'),
                 (Document.objects.filter(organization=self.org), 'documents', 'title')]
        compared = 0
        for qs, key, field in cases:
            for q in self.QUERIES:
                with self.subTest(index=key, query=q):
                    new = _scores(qs, key, q, field, Bm25Relevance)
                    old = _scores(qs, key, q, field, _Correlated)
                    self.assertEqual(new, old)
                    if new:
                        compared += sum(1 for v in new.values() if v is not None)
        self.assertGreater(compared, 50)

    def test_match_is_materialized(self):
        from psa.models import Ticket
        qs = Ticket.objects.filter(organization=self.org)
        rel = relevance_expression(qs, 'tickets', 'printer', 'subject')
        with CaptureQueriesContext(connection) as ctx:
            list(qs.annotate(r=rel).order_by('r').values_list('pk', flat=True)[:5])
        sql = ctx.captured_queries[-1]['sql']
        self.assertIn('AS MATERIALIZED', sql)
        self.assertNotIn('.rowid = ', sql)   # no per-row MATCH
