"""Audit 2026-12-15 item 1 (blocking Bandit/Ruff diagnostics): regression tests
for the rewritten code in core.search_ranking (B611/S608/S611: RawSQL with an
f-string) and the threat intelligence ingestion example client (B310/S310:
urllib with an unchecked URL scheme). The vault and threat-intelligence fixes
are tested in vault/tests_raw_columns.py and
threat_exposure/tests/test_s1_inventory_keys.py."""
import importlib.util
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.db import connection
from django.test import SimpleTestCase, TestCase
from django.test.utils import CaptureQueriesContext

from core import search_fulltext as sf
from core.models import Organization
from core.search_ranking import Bm25Relevance, relevance_expression
from docs.models import Document


class Bm25RelevanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='S1 Search', slug='s1-search')
        cls.strong = Document.objects.create(organization=cls.org, title='Pangolinx setup', body='pangolinx pangolinx',
                                             is_published=True)
        cls.weak = Document.objects.create(organization=cls.org, title='Other', body='filler ' * 50 + 'pangolinx',
                                           is_published=True)

    def setUp(self):
        sf.reset_cache()
        if not sf.available('documents'):
            self.skipTest('SQLite FTS5 index not available')

    def test_unknown_index_key_is_refused(self):
        with self.assertRaises(ValueError):
            Bm25Relevance('documents; DROP TABLE documents', '"x"', 2)
        with self.assertRaises(ValueError):
            Bm25Relevance('documents', '', 2)

    def test_hostile_identifier_in_the_index_table_is_refused_at_compile_time(self):
        expr = Bm25Relevance('documents', '"pangolinx"*', 2)
        hostile = dict(sf.INDEXES, documents=('search_fts_documents"; DROP TABLE documents; --', 'documents',
                                              ('title', 'body')))
        with mock.patch.dict(sf.INDEXES, hostile):
            with self.assertRaises(ValueError):
                list(Document.objects.annotate(r=expr).values_list('pk', 'r'))
        self.assertTrue(Document.objects.filter(pk=self.strong.pk).exists())

    def test_identifiers_quoted_and_match_text_bound(self):
        qs = Document.objects.filter(organization=self.org)
        rel = relevance_expression(qs, 'documents', 'pangolinx', 'title')
        with CaptureQueriesContext(connection) as ctx:
            rows = dict(qs.annotate(r=rel).values_list('pk', 'r'))
        sql = ctx.captured_queries[-1]['sql']
        self.assertIn(connection.ops.quote_name('search_fts_documents'), sql)
        self.assertLess(rows[self.strong.pk], rows[self.weak.pk])   # bm25: lower is better; title weighted

    def test_hostile_query_text_is_only_data(self):
        qs = Document.objects.filter(organization=self.org)
        rel = relevance_expression(qs, 'documents', "pangolinx'; DROP TABLE documents; --", 'title')
        list(qs.annotate(r=rel).values_list('pk', 'r'))
        self.assertEqual(Document.objects.filter(organization=self.org).count(), 2)

    def test_non_sqlite_backend_is_refused(self):
        expr = Bm25Relevance('documents', '"x"', 2)
        fake = mock.Mock(vendor='mysql')
        with self.assertRaises(Exception) as cm:
            expr.as_sql(mock.Mock(), fake)
        self.assertEqual(type(cm.exception).__name__, 'NotSupportedError')


def _ingest_client():
    path = Path(settings.BASE_DIR) / 'docs' / 'threat_intel' / 'examples' / 'ingest_client.py'
    spec = importlib.util.spec_from_file_location('s1_ingest_client', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class IngestClientExampleTests(SimpleTestCase):
    def test_only_https_urls_without_credentials(self):
        client = _ingest_client()
        for url in ('http://clientst0r.example', 'file:///etc/passwd', 'ftp://x.example', 'https://u:p@x.example',
                    'https://'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                client.push(url, 'k', 'feed-x', 'advisories', b'{}')

    def test_path_segments_are_plain(self):
        client = _ingest_client()
        for source, endpoint in (('../admin', 'advisories'), ('feed-x', 'a/b'), ('feed x', 'advisories')):
            with self.subTest(source=source), self.assertRaises(ValueError):
                client.push('https://x.example', 'k', source, endpoint, b'{}')

    def test_posts_over_tls_with_the_bearer_key(self):
        client = _ingest_client()
        conn = mock.MagicMock()
        conn.getresponse.return_value = mock.Mock(status=200, read=mock.Mock(return_value=b'{"ok": true}'))
        with mock.patch.object(client.http.client, 'HTTPSConnection', return_value=conn) as https:
            self.assertEqual(client.push('https://x.example/base/', 'key-1', 'feed-x', 'advisories', b'{}'),
                             {'ok': True})
        https.assert_called_once_with('x.example', 443, timeout=30)
        method, path = conn.request.call_args.args
        self.assertEqual((method, path), ('POST', '/base/api/threat-intel/v1/sources/feed-x/advisories/'))
        self.assertEqual(conn.request.call_args.kwargs['headers']['Authorization'], 'Bearer key-1')
