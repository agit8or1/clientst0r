"""Search on MariaDB / MySQL with InnoDB FULLTEXT indexes (113.30).

core migration 0160 adds the indexes; core.search_fulltext answers the words
of a query with MATCH ... AGAINST in boolean mode and core.search_ranking
orders a tier by the natural-language score, the title weighted, as the
SQLite FTS5 path does with bm25().

InnoDB applies full-text changes at commit, so these tests commit their rows
(TransactionTestCase) and the index path is only taken outside an atomic
block. Skipped on other databases; they run on MariaDB in CI
(.github/workflows/tests-mariadb.yml) and against scripts/dev/local_mariadb.sh.
"""
from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection, transaction
from django.test import Client, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from assets.models import Asset
from core import search_fulltext
from core.models import Organization
from core.tests.test_search_fulltext import TEST_MIDDLEWARE, _no_portal
from docs.models import Document
from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
from psa.tests._base import _enable_psa_for, _enable_psa_global, _make_msp_tech, _setup_seed


def _mysql():
    return connection.vendor == 'mysql'


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class InnodbSearchTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        if not _mysql():
            self.skipTest('InnoDB FULLTEXT is MariaDB / MySQL only')
        cache.clear()
        search_fulltext.reset_cache()
        _setup_seed()
        _enable_psa_global()
        self.a = Organization.objects.create(name='Innodb Alpha', slug='inno-a')
        self.b = Organization.objects.create(name='Innodb Bravo', slug='inno-b')
        for org in (self.a, self.b):
            _enable_psa_for(org)
            _no_portal(org)
        self.su = User.objects.create_superuser('inno_root', 'root@msp.test', 'pw-inno-123')
        self.tech_a = _make_msp_tech(User.objects.create_user('inno_ta', 'ta@msp.test', 'pw-inno-123'))
        profile = self.tech_a.profile
        profile.client_scope = 'selected'
        profile.save()
        profile.scope_organizations.set([self.a])
        doc = dict(organization=self.a, is_published=True)
        self.weak = Document.objects.create(
            title='Aaa handbook', body='Long page. ' * 40 + 'quolltwo and zebrafish appear once here. '
            + 'Filler text. ' * 40, **doc)
        self.strong = Document.objects.create(
            title='Quolltwo setup', body='zebrafish zebrafish: the zebrafish procedure.', **doc)
        self.body_only = Document.objects.create(
            title='Edge runbook', body='Configure the trunk on port 24 and tag the voice VLAN.', **doc)
        self.other = Document.objects.create(
            organization=self.b, title='Quolltwo zebrafish at bravo', body='zebrafish', is_published=True)
        self.asset = Asset.objects.create(organization=self.a, name='INNO-DC01', hostname='dc01.inno.local',
                                          notes='Primary domain controller in rack 3')

    def _ticket(self, org, subject, description):
        return Ticket.objects.create(
            organization=org, subject=subject, description=description, client_can_view=True,
            ticket_type=TicketType.objects.first(), queue=Queue.objects.first(),
            priority=TicketPriority.objects.first(),
            status=TicketStatus.objects.filter(is_terminal=False).first())

    def c(self, user, org):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = org.pk
        s.save()
        return c

    def page(self, client, q):
        r = client.get(reverse('core:search'), {'q': q})
        self.assertEqual(r.status_code, 200)
        return r

    def _ids(self, key, q, fields):
        return set(Document.objects.filter(search_fulltext.words_q(key, q, fields)).values_list('pk', flat=True))

    def test_migration_made_the_indexes_and_the_path_is_taken_outside_transactions(self):
        with connection.cursor() as cur:
            cur.execute("SELECT DISTINCT index_name FROM information_schema.statistics "
                        "WHERE table_schema = DATABASE() AND index_type = 'FULLTEXT' "
                        "AND index_name LIKE 'search_ft_%%'")
            names = {r[0] for r in cur.fetchall()}
        expected = {n for pair in search_fulltext.MYSQL_INDEXES.values() for n in pair}
        self.assertEqual(names, expected)
        for key in search_fulltext.INDEXES:
            self.assertEqual(search_fulltext.backend(key), 'innodb', key)
        with transaction.atomic():
            # Uncommitted rows are invisible to InnoDB full-text search.
            self.assertIsNone(search_fulltext.backend('documents'))

    def test_every_word_matches_anywhere_with_prefixes_and_aliases(self):
        fields = ('title', 'body')
        self.assertEqual(self._ids('documents', 'vlan trunk', fields), {self.body_only.pk})
        # Prefix of a word, any order.
        self.assertEqual(self._ids('documents', 'voi trun', fields), {self.body_only.pk})
        # Every word has to appear.
        self.assertEqual(self._ids('documents', 'vlan zebrafish', fields), set())
        # A stopword and a two-letter word are matched with icontains, not dropped.
        self.assertEqual(self._ids('documents', 'the vlan', fields), {self.body_only.pk})
        self.assertEqual(self._ids('documents', 'on vlan', fields), {self.body_only.pk})
        # Same answers as the word-by-word fallback for these queries.
        for q in ('vlan trunk', 'quolltwo zebrafish', 'zebrafish', 'voice', 'the vlan'):
            inno = self._ids('documents', q, fields)
            search_fulltext._available.update({k: False for k in search_fulltext.INDEXES})
            try:
                plain = self._ids('documents', q, fields)
            finally:
                search_fulltext.reset_cache()
            self.assertEqual(inno, plain, q)

    def test_alias_and_hostname_on_assets(self):
        # "domain controller" is an alias group of "dc"; hostnames keep their dots (icontains).
        for q in ('domain controller', 'dc01.inno', 'controller rack'):
            hits = Asset.objects.filter(search_fulltext.words_q('assets', q, ('name', 'hostname', 'notes')))
            self.assertIn(self.asset, hits, q)

    def test_boolean_text_and_icontains_split(self):
        text, rest = search_fulltext.innodb_boolean_terms('vlan the ad trunk')
        self.assertEqual(text, '+(vlan*) +(trunk*)')
        self.assertEqual([alts[0] for alts in rest], ['the', 'ad'])

    def test_title_words_and_density_outrank_alphabetical_order(self):
        c = self.c(self.su, self.a)
        with CaptureQueriesContext(connection) as ctx:
            docs = list(self.page(c, 'quolltwo zebrafish').context['documents'])
        self.assertEqual(docs[:2], [self.strong, self.weak])
        sql = ' '.join(q['sql'] for q in ctx.captured_queries)
        self.assertIn('IN NATURAL LANGUAGE MODE', sql)
        self.assertIn('IN BOOLEAN MODE', sql)
        # Scoping is unchanged: the other customer's matching document is not listed.
        self.assertNotIn(self.other, docs)
        self.assertNotIn(self.other, list(self.page(self.c(self.tech_a, self.a),
                                                    'quolltwo zebrafish').context['documents']))

    def test_exact_title_still_first_and_tickets_by_relevance(self):
        exact = Document.objects.create(organization=self.a, title='quolltwo zebrafish', body='x',
                                        is_published=True)
        c = self.c(self.su, self.a)
        self.assertEqual(list(self.page(c, 'quolltwo zebrafish').context['documents'])[0], exact)
        older_strong = self._ticket(self.a, 'Wallabyx printer', 'wallabyx jams wallabyx tray')
        newer_weak = self._ticket(self.a, 'Misc', 'Some words. ' * 30 + 'wallabyx tray once.')
        tickets = list(self.page(c, 'wallabyx tray').context['tickets'])
        self.assertEqual(tickets[:2], [older_strong, newer_weak])

    def test_same_query_count_as_without_the_index(self):
        c = self.c(self.su, self.a)
        url = reverse('core:search')
        c.get(url, {'q': 'quolltwo zebrafish'})
        with CaptureQueriesContext(connection) as ctx:
            c.get(url, {'q': 'quolltwo zebrafish'})
        inno = len(ctx.captured_queries)
        search_fulltext._available.update({k: False for k in search_fulltext.INDEXES})
        try:
            c.get(url, {'q': 'quolltwo zebrafish'})
            with CaptureQueriesContext(connection) as ctx:
                c.get(url, {'q': 'quolltwo zebrafish'})
        finally:
            search_fulltext.reset_cache()
        self.assertEqual(inno, len(ctx.captured_queries))
