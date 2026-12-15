"""119.7: ecosystem, vendor and CERT advisory feeds and the lifecycle feed.

Fixture tests only: every HTTP exchange is answered by a fake transport
from hand-made samples in tests/fixtures/ti/b3/ (realistic shapes, synthetic
content); nothing is downloaded. The full path is exercised: the 119.4 safe
client (download caps, zip extraction, host allowlist), the connector, the
runner (fetch run, checkpoint) and the stores (119.9 ingest, 119.3 catalog
lifecycle and supersedence)."""
import io
import json
import os
import zipfile
from datetime import date
from unittest import mock

from django.test import SimpleTestCase

from core import safe_http
from threat_exposure import http as ti_http
from threat_exposure.feeds import advisory_parse as P
from threat_exposure.feeds import certeu, csaf, ecosystem, lifecycle, msrc, osv
from threat_exposure.models import Advisory, IntelFetchRun, PatchSupersedence, Product, ProductIdentifier, Threat
from threat_exposure.sources import builtin, registry, runner
from threat_exposure.tests.test_foundation import _Base
from threat_exposure.tests.test_ti_sources import fake_http

FIX = os.path.join(os.path.dirname(__file__), 'fixtures', 'ti', 'b3')
JSON = {'Content-Type': 'application/json'}
CSV = {'Content-Type': 'text/csv'}
XML = {'Content-Type': 'application/rss+xml'}
ZIP = {'Content-Type': 'application/zip'}


def fx(name):
    with open(os.path.join(FIX, name), 'rb') as fh:
        return fh.read()


def fxj(name):
    return json.loads(fx(name))


def make_zip(members):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for name, body in members.items():
            zf.writestr(name, body)
    return buf.getvalue()


class _ChecksumRoutes(dict):
    def __missing__(self, url):
        if url.endswith(('.sha256', '.sha512')):
            return (404, {'Content-Type': 'text/plain'}, b'')
        raise KeyError(url)


class _FeedBase(_Base):
    def setUp(self):
        super().setUp()
        safe_http.reset_host_buckets()
        ecosystem.register()   # other test modules unregister sinks in tearDown
        for kind in ('advisory', 'threat_signal'):
            registry.register_sink(kind, ecosystem.ingest_sink)
        self.net = mock.patch.object(ti_http, '_network_allowed', return_value=True)
        self.net.start()
        # First-run look-back reaching 2025-01-01, whatever today is (fixtures are dated 2026).
        window = mock.patch.object(csaf, 'INITIAL_WINDOW_DAYS', (date.today() - date(2025, 1, 1)).days)
        window.start()
        self.addCleanup(window.stop)

    def tearDown(self):
        self.net.stop()
        super().tearDown()

    def source(self, key, **kw):
        src = builtin.ensure_source(key)
        src.enabled = True
        src.rate_limit_per_minute = 600
        for k, v in kw.items():
            setattr(src, k, v)
        src.save()
        return src

    def run_with(self, src, routes):
        # 119.7: CSAF documents are checksum-checked; a provider without checksum files answers 404.
        adapter, patch = fake_http(_ChecksumRoutes(routes))
        with patch:
            run = runner.run_source(src)
        src.refresh_from_db()
        return run, adapter


# --- parsing helpers ------------------------------------------------------------------------------------------

class ParseHelperTests(SimpleTestCase):
    def test_constraint_ranges(self):
        self.assertEqual(P.constraint_ranges('>= 2.0-beta9, < 2.15.0', 'generic'),
                         [{'scheme': 'generic', 'introduced': '2.0-beta9', 'fixed': '2.15.0'}])
        self.assertEqual(P.constraint_ranges('= 1.0.0'), [{'scheme': 'generic', 'introduced': '1.0.0',
                                                          'last_affected': '1.0.0'}])
        self.assertEqual(P.constraint_ranges('<10.0.17763.6532', 'windows_build'),
                         [{'scheme': 'windows_build', 'fixed': '10.0.17763.6532', 'introduced': '0'}])
        self.assertEqual(P.constraint_ranges('vers:generic/>=2.0|<3.1.2|>=4.0|<=4.2'),
                         [{'scheme': 'generic', 'introduced': '2.0', 'fixed': '3.1.2'},
                          {'scheme': 'generic', 'introduced': '4.0', 'last_affected': '4.2'}])
        self.assertEqual(P.constraint_ranges('vers:all/*'), [{'scheme': 'generic', 'introduced': '0'}])
        # Unreadable or inexpressible constraints give no range (unknown), never a guess.
        for bad in ('> 1.0', '!= 2', 'all versions', '<< 3', ''):
            self.assertEqual(P.constraint_ranges(bad), [], bad)

    def test_osv_events(self):
        self.assertEqual(P.osv_event_ranges([{'introduced': '0'}, {'fixed': '1.2'}, {'introduced': '2.0'}], 'semver'),
                         [{'scheme': 'semver', 'introduced': '0', 'fixed': '1.2'},
                          {'scheme': 'semver', 'introduced': '2.0'}])
        self.assertEqual(P.osv_event_ranges('nonsense', 'semver'), [])

    def test_hostile_json_and_text(self):
        with self.assertRaises(P.ParseError):
            P.load_json(b'[' * 100000 + b']' * 100000)
        with self.assertRaises(P.ParseError):
            P.load_json(b'\xff\xfe{')
        with self.assertRaises(P.ParseError):
            P.load_json(b'{"a": 1', max_bytes=3)
        self.assertEqual(P.clean_text('<p>a &lt;script&gt;x&lt;/script&gt; <b>b</b></p>'), 'a x b')
        self.assertEqual(P.text({'x': 1}), '')
        self.assertEqual(P.http_urls(['javascript:alert(1)', 'https://ok.example/a', 'ftp://x']),
                         ['https://ok.example/a'])
        self.assertEqual(P.iso('Wed, 10 Dec 2026 14:30:00 +0100'), '2026-12-10T14:30:00+01:00')
        self.assertEqual(P.iso('not a date'), '')

    def test_hostile_xml_refused(self):
        for name in ('hostile_billion_laughs.xml', 'hostile_xxe.xml'):
            with self.assertRaises(P.ParseError):
                certeu.parse_feed(fx(name))
        with self.assertRaises(P.ParseError):
            certeu.parse_feed(b'<html><body>not a feed</body></html>')
        with self.assertRaises(P.ParseError):
            certeu.parse_feed(b'<rss><channel><item>')


# --- OSV ------------------------------------------------------------------------------------------------------

class OsvTests(_FeedBase):
    BASE = 'https://storage.googleapis.com/osv-vulnerabilities/'

    def test_record_mapping(self):
        rec = osv.parse_record(fxj('osv_pypi_jinja.json'))
        p = rec.payload
        self.assertEqual(rec.source_record_id, 'GHSA-h5c8-rqwp-cp95')
        self.assertEqual(p['cve_ids'], ['CVE-2024-56201'])
        self.assertIn('PYSEC-2024-210', p['aliases'])
        self.assertEqual(p['severity'], 'medium')
        self.assertNotIn('<', p['title'] + p['description'])
        self.assertEqual(p['references'], ['https://github.com/pallets/jinja/security/advisories/GHSA-h5c8-rqwp-cp95'])
        aff = p['affected'][0]
        self.assertEqual((aff['vendor'], aff['product'], aff['purl']), ('PyPI', 'jinja2', 'pkg:pypi/jinja2'))
        # The GIT range (commit hashes) is ignored; the ecosystem range uses PEP 440.
        self.assertEqual(aff['version_ranges'], [{'scheme': 'pep440', 'introduced': '3.0.0', 'fixed': '3.1.5'}])
        self.assertTrue(p['patch_available'])
        self.assertEqual(osv.parse_record(fxj('osv_pypi_withdrawn.json')).payload['status'], 'withdrawn')

    def test_licence_and_malicious_exclusions(self):
        self.assertIsNone(osv.parse_record(fxj('osv_chainguard.json')))
        self.assertIsNone(osv.parse_record(fxj('osv_malicious.json')))
        self.assertIsNotNone(osv.parse_record(fxj('osv_malicious.json'), include_malicious=True))
        with self.assertRaises(P.ParseError):
            osv.parse_record({'id': '../../etc/passwd'})

    def test_bulk_zip_bootstrap_then_incremental(self):
        src = self.source('osv', checkpoint={'ecosystems': ['PyPI', 'npm', 'Wolfi']})
        body = make_zip({'GHSA-h5c8-rqwp-cp95.json': fx('osv_pypi_jinja.json'),
                         'PYSEC-2023-999.json': fx('osv_pypi_withdrawn.json'),
                         'MAL-2026-1234.json': fx('osv_malicious.json'),
                         'broken.json': b'{not json', 'README': b'ignored'})
        run, adapter = self.run_with(src, {self.BASE + 'PyPI/all.zip': (200, ZIP, body)})
        self.assertTrue(run.ok, run.error)
        self.assertEqual((run.records_in, run.records_failed), (2, 1))
        self.assertEqual(adapter.seen[0][1]['User-Agent'].split('/')[0], 'Clientst0r')
        self.assertNotIn('@', adapter.seen[0][1]['User-Agent'])
        adv = Advisory.objects.get(intel_source=src, source_advisory_id='GHSA-h5c8-rqwp-cp95')
        self.assertEqual(adv.threat.canonical_key, 'CVE-2024-56201')
        self.assertEqual(adv.affected_products.get().purl, 'pkg:pypi/jinja2')
        self.assertEqual(Advisory.objects.get(intel_source=src, source_advisory_id='PYSEC-2023-999').status,
                         'withdrawn')
        self.assertFalse(Advisory.objects.filter(source_advisory_id='MAL-2026-1234').exists())
        # npm waits (one bootstrap per run); Wolfi is never fetched (licence).
        self.assertEqual(list(src.checkpoint['since']), ['PyPI'])
        self.assertEqual(src.checkpoint['since']['PyPI'], '2026-11-21T00:00:00Z')
        self.assertEqual(len(adapter.seen), 1)

        # Incremental: only ids modified after the checkpoint are fetched, oldest first.
        src.checkpoint = {'ecosystems': ['PyPI'], 'since': {'PyPI': '2026-12-01T00:00:00Z'}}
        src.last_attempt_at = None
        src.save()
        changed = dict(fxj('osv_pypi_jinja.json'), summary='Jinja sandbox breakout (updated)')
        run, adapter = self.run_with(src, {
            self.BASE + 'PyPI/modified_id.csv': (200, CSV, fx('osv_modified_id.csv')),
            self.BASE + 'PyPI/PYSEC-2023-999.json': (200, JSON, fx('osv_pypi_withdrawn.json')),
            self.BASE + 'PyPI/GHSA-h5c8-rqwp-cp95.json': (200, JSON, json.dumps(changed).encode())})
        self.assertTrue(run.ok, run.error)
        self.assertEqual([u.rsplit('/', 1)[1] for u, _h in adapter.seen],
                         ['modified_id.csv', 'PYSEC-2023-999.json', 'GHSA-h5c8-rqwp-cp95.json'])
        self.assertEqual(src.checkpoint['since']['PyPI'], '2026-12-10T09:00:00Z')
        self.assertEqual(Advisory.objects.filter(intel_source=src).count(), 2)   # idempotent
        self.assertIn('updated', Advisory.objects.get(source_advisory_id='GHSA-h5c8-rqwp-cp95').title)

    def test_oversized_or_bomb_archive_fails_visibly_and_keeps_data(self):
        src = self.source('osv', checkpoint={'ecosystems': ['PyPI']})
        bomb = make_zip({'a.json': b'{' + b' ' * (5 * 1024 * 1024) + b'}'})
        with mock.patch.object(osv, 'ZIP_MAX_DECOMPRESSED', 1024 * 1024):
            run, _a = self.run_with(src, {self.BASE + 'PyPI/all.zip': (200, ZIP, bomb)})
        self.assertFalse(run.ok)
        self.assertIn('expands beyond', run.error)
        self.assertEqual(src.checkpoint, {'ecosystems': ['PyPI']})
        self.assertEqual(src.consecutive_failures, 1)
        with mock.patch.object(osv, 'ZIP_MAX_BYTES', 100):
            src.last_attempt_at = None
            src.save()
            run, _a = self.run_with(src, {self.BASE + 'PyPI/all.zip': (200, ZIP, make_zip({'a.json': b'{}' * 500}))})
        self.assertFalse(run.ok)
        self.assertEqual(Advisory.objects.filter(intel_source=src).count(), 0)

    def test_no_customer_data_leaves_the_install(self):
        src = self.source('osv', checkpoint={'ecosystems': ['PyPI'], 'since': {'PyPI': '2026-12-11T00:00:00Z'}})
        _run, adapter = self.run_with(src, {self.BASE + 'PyPI/modified_id.csv': (200, CSV, fx('osv_modified_id.csv'))})
        self.assertEqual([u for u, _h in adapter.seen], [self.BASE + 'PyPI/modified_id.csv'])
        self.assertNotIn('TE-A', ''.join(u for u, _h in adapter.seen))


# --- GitHub Advisory Database ---------------------------------------------------------------------------------

class GhsaTests(_FeedBase):
    def test_page_mapping_and_cursor(self):
        src = self.source('ghsa', credential='ghp_testtoken_0123456789', checkpoint={'since': '2026-11-30T00:00:00Z'})
        conn = registry.fetchers()['ghsa']
        url = conn.page_url(src, '2026-11-30T00:00:00Z')
        self.assertIn('modified=%3E%3D2026-11-30T00%3A00%3A00Z', url)
        run, adapter = self.run_with(src, {url: (200, JSON, fx('ghsa_page.json'))})
        self.assertTrue(run.ok, run.error)
        self.assertEqual((run.records_in, run.records_failed), (2, 1))
        self.assertEqual(adapter.seen[0][1]['Authorization'], 'Bearer ghp_testtoken_0123456789')
        self.assertEqual(src.checkpoint['since'], '2026-12-02T00:00:00Z')
        log4j = Advisory.objects.get(intel_source=src, source_advisory_id='GHSA-jfh8-c2jp-5v3q')
        self.assertEqual(log4j.threat.canonical_key, 'CVE-2021-44228')
        self.assertEqual(float(log4j.cvss_score), 10.0)
        aff = log4j.affected_products.get()
        self.assertEqual(aff.purl, 'pkg:maven/org.apache.logging.log4j/log4j-core')
        self.assertEqual(aff.version_ranges, [{'scheme': 'generic', 'introduced': '2.0-beta9', 'fixed': '2.15.0'}])
        self.assertEqual(log4j.references, ['https://logging.apache.org/log4j/2.x/security.html'])
        self.assertEqual(Advisory.objects.get(source_advisory_id='GHSA-2222-3333-4444').status, 'withdrawn')
        self.assertNotIn('ghp_testtoken', run.error)

    def test_non_list_response_fails_visibly(self):
        src = self.source('ghsa')
        url = registry.fetchers()['ghsa'].page_url(src, '')
        run, _a = self.run_with(src, {url: (200, JSON, b'{"message": "Bad credentials"}')})
        self.assertFalse(run.ok)
        self.assertEqual(src.checkpoint, {})


# --- CSAF (Red Hat, Siemens, any provider) --------------------------------------------------------------------

class CsafParseTests(_FeedBase):
    def test_vendor_fix_advisory_with_relationships(self):
        rec = csaf.parse_document(fxj('csaf_rhsa.json'), doc_url='https://security.access.redhat.com/x.json')
        p = rec.payload
        self.assertEqual(rec.source_record_id, 'RHSA-2026:1234')
        self.assertEqual(p['cve_ids'], ['CVE-2026-1111'])
        self.assertEqual(p['severity'], 'high')
        self.assertEqual((p['cvss_score'], p['cvss_version']), (7.5, '3.1'))
        self.assertTrue(p['patch_available'])
        self.assertEqual(p['revision'], '2')
        self.assertNotIn('<i>', p['description'])
        aff = p['affected'][0]
        self.assertEqual((aff['vendor'], aff['product']), ('Red Hat', 'openssl'))
        self.assertEqual(aff['purl'], 'pkg:rpm/redhat/openssl')
        self.assertEqual(aff['platform'], 'Red Hat Enterprise Linux AppStream (v. 9)')
        # Version from the package URL with its rpm epoch, not the NEVRA branch name.
        self.assertEqual(aff['fixed_versions'], ['1:3.0.7-28.el9_4'])
        self.assertEqual(aff['version_ranges'], [{'scheme': 'rpm', 'introduced': '0', 'fixed': '1:3.0.7-28.el9_4'}])

    def test_vex_statuses_ranges_and_exploitation(self):
        rec = csaf.parse_document(fxj('csaf_msrc.json'), vendor_hint='Microsoft')
        p = rec.payload
        self.assertTrue(p['exploited'])
        self.assertEqual(p['exploitation_status'], 'active')
        products = {a['product']: a for a in p['affected']}
        # known_not_affected (Windows 11 24H2) is never listed as affected.
        self.assertEqual(set(products), {'Windows Server 2019', 'Windows Server 2022'})
        self.assertEqual(products['Windows Server 2019']['version_ranges'],
                         [{'scheme': 'windows_build', 'fixed': '10.0.17763.6532', 'introduced': '0'}])
        self.assertEqual(products['Windows Server 2019']['fixed_versions'], ['10.0.17763.6532'])
        self.assertIn('Vendor fix: 5046615', p['remediation'])

    def test_restricted_and_malformed_documents(self):
        self.assertIsNone(csaf.parse_document(fxj('csaf_amber.json')))
        for bad in ({}, {'document': {'csaf_version': '1.2'}}, {'document': {'csaf_version': '2.0', 'tracking': {}}},
                    [], 'x'):
            with self.assertRaises(P.ParseError):
                csaf.parse_document(bad)
        # Wrong types everywhere still give a record or ParseError, never a crash.
        doc = fxj('csaf_rhsa.json')
        doc['vulnerabilities'] = [{'cve': 5, 'product_status': 'x', 'scores': [{'cvss_v3': {'baseScore': 'high'}}]}]
        doc['product_tree'] = {'branches': [{'branches': 'nope'}, 'x', None]}
        self.assertEqual(csaf.parse_document(doc).payload['affected'], [])
        deep = {'category': 'vendor', 'name': 'v'}
        node = deep
        for _ in range(200):
            node['branches'] = [{'category': 'product_name', 'name': 'p'}]
            node = node['branches'][0]
        node['product'] = {'product_id': 'too-deep', 'name': 'x'}
        self.assertNotIn('too-deep', csaf.flatten_products({'branches': [deep]}))


class CsafFetchTests(_FeedBase):
    RH = 'https://security.access.redhat.com/data/csaf/v2/'

    def test_directory_distribution(self):
        src = self.source('csaf_redhat')
        run, adapter = self.run_with(src, {
            self.RH + 'provider-metadata.json': (200, JSON, fx('csaf_provider_redhat.json')),
            self.RH + 'advisories/changes.csv': (200, CSV, fx('csaf_changes.csv')),
            self.RH + 'advisories/2026/rhsa-2026_1000.json': (404, JSON, b'{}'),
            self.RH + 'advisories/2026/rhsa-2026_1234.json': (200, JSON, fx('csaf_rhsa.json'))})
        self.assertTrue(run.ok, run.error)
        urls = [u for u, _h in adapter.seen]
        # Other hosts, traversal and documents older than the initial window are never requested.
        self.assertFalse([u for u in urls if 'evil' in u or 'passwd' in u or '2019' in u])
        self.assertIn('another host', run.error)
        self.assertEqual((run.records_in, run.records_failed), (1, 1))
        self.assertEqual(src.checkpoint['since'][self.RH + 'advisories/'],
                         ['2026-11-05T12:00:00Z', '2026/rhsa-2026_1234.json'])
        adv = Advisory.objects.get(intel_source=src, source_advisory_id='RHSA-2026:1234')
        self.assertEqual(adv.raw_ref, self.RH + 'advisories/2026/rhsa-2026_1234.json')
        # Second run: nothing newer than the checkpoint, so no document is fetched again.
        src.last_attempt_at = None
        src.save()
        run, adapter = self.run_with(src, {
            self.RH + 'provider-metadata.json': (200, JSON, fx('csaf_provider_redhat.json')),
            self.RH + 'advisories/changes.csv': (200, CSV, fx('csaf_changes.csv'))})
        self.assertTrue(run.ok)
        self.assertEqual(len(adapter.seen), 2)

    def test_document_cap_carries_the_backlog(self):
        src = self.source('csaf_redhat', checkpoint={'max_documents': 1})
        run, _a = self.run_with(src, {
            self.RH + 'provider-metadata.json': (200, JSON, fx('csaf_provider_redhat.json')),
            self.RH + 'advisories/changes.csv': (200, CSV, fx('csaf_changes.csv')),
            self.RH + 'advisories/2026/rhsa-2026_1000.json': (200, JSON, fx('csaf_rhsa.json'))})
        self.assertTrue(run.ok)
        self.assertIn('wait for the next run', run.error)
        self.assertEqual(src.checkpoint['since'][self.RH + 'advisories/'][1], '2026/rhsa-2026_1000.json')

    def test_rolie_distribution(self):
        src = self.source('csaf_siemens')
        base = 'https://cert-portal.siemens.com/productcert/csaf/'
        run, adapter = self.run_with(src, {
            base + 'provider-metadata.json': (200, JSON, fx('csaf_provider_siemens.json')),
            base + 'ssa-feed-tlp-white.json': (200, JSON, fx('csaf_rolie.json')),
            base + 'ssa-000001.json': (200, JSON, fx('csaf_siemens_doc.json'))})
        self.assertTrue(run.ok, run.error)
        self.assertFalse([u for u, _h in adapter.seen if 'attacker' in u])
        adv = Advisory.objects.get(intel_source=src, source_advisory_id='SSA-000001')
        aff = adv.affected_products.get()
        self.assertEqual(aff.version_ranges, [{'scheme': 'generic', 'introduced': '2.0', 'fixed': '3.1.2'}])
        self.assertIn('Mitigation: Restrict network access', adv.remediation)

    def test_bad_provider_metadata_fails_visibly(self):
        src = self.source('csaf_redhat', checkpoint={'since': {'x': ['a', 'b']}})
        run, _a = self.run_with(src, {self.RH + 'provider-metadata.json': (200, JSON, b'{"role": "x"}')})
        self.assertFalse(run.ok)
        self.assertEqual(src.checkpoint, {'since': {'x': ['a', 'b']}})


class CsafIntegrityTests(_FeedBase):
    """119.7: checksums published next to a CSAF document are verified; a mismatch rejects the document."""
    RH = CsafFetchTests.RH
    DOC = RH + 'advisories/2026/rhsa-2026_1234.json'

    def routes(self, **extra):
        r = {self.RH + 'provider-metadata.json': (200, JSON, fx('csaf_provider_redhat.json')),
             self.RH + 'advisories/changes.csv': (200, CSV, fx('csaf_changes.csv')),
             self.RH + 'advisories/2026/rhsa-2026_1000.json': (404, JSON, b'{}'),
             self.DOC: (200, JSON, fx('csaf_rhsa.json'))}
        r.update(extra)
        return r

    def test_matching_sha256_is_verified(self):
        import hashlib
        digest = hashlib.sha256(fx('csaf_rhsa.json')).hexdigest()
        src = self.source('csaf_redhat')
        run, adapter = self.run_with(src, self.routes(**{
            self.DOC + '.sha256': (200, {'Content-Type': 'text/plain'}, f'{digest}  rhsa-2026_1234.json\n'.encode())}))
        self.assertTrue(run.ok, run.error)
        self.assertIn(self.DOC + '.sha256', [u for u, _h in adapter.seen])
        self.assertTrue(Advisory.objects.filter(intel_source=src, source_advisory_id='RHSA-2026:1234').exists())
        self.assertEqual(src.checkpoint['integrity'], {'verified': 1, 'unverified': 0, 'rejected': 0})

    def test_mismatch_rejects_the_document(self):
        src = self.source('csaf_redhat')
        run, _a = self.run_with(src, self.routes(**{
            self.DOC + '.sha256': (200, {'Content-Type': 'text/plain'}, ('0' * 64 + '  x.json').encode())}))
        self.assertFalse(Advisory.objects.filter(intel_source=src, source_advisory_id='RHSA-2026:1234').exists())
        self.assertIn('checksum', run.error)
        self.assertEqual(src.checkpoint['integrity']['rejected'], 1)

    def test_sha512_fallback_and_unreadable_file(self):
        import hashlib
        digest = hashlib.sha512(fx('csaf_rhsa.json')).hexdigest()
        src = self.source('csaf_redhat')
        run, _a = self.run_with(src, self.routes(**{
            self.DOC + '.sha512': (200, {'Content-Type': 'text/plain'}, digest.encode())}))
        self.assertTrue(run.ok, run.error)
        self.assertEqual(src.checkpoint['integrity']['verified'], 1)
        src2 = self.source('csaf_siemens')
        base = 'https://cert-portal.siemens.com/productcert/csaf/'
        rolie = json.loads(fx('csaf_rolie.json'))
        rolie['feed']['entry'][0]['link'].append({'rel': 'hash', 'href': base + 'ssa-000001.json.sha256'})
        run, _a = self.run_with(src2, {
            base + 'provider-metadata.json': (200, JSON, fx('csaf_provider_siemens.json')),
            base + 'ssa-feed-tlp-white.json': (200, JSON, json.dumps(rolie).encode()),
            base + 'ssa-000001.json': (200, JSON, fx('csaf_siemens_doc.json')),
            base + 'ssa-000001.json.sha256': (200, {'Content-Type': 'text/plain'}, b'not a checksum')})
        self.assertFalse(Advisory.objects.filter(intel_source=src2).exists())
        self.assertEqual(src2.checkpoint['integrity']['rejected'], 1)

    def test_no_checksum_published_is_accepted_unverified(self):
        src = self.source('csaf_redhat')
        run, _a = self.run_with(src, self.routes())
        self.assertTrue(run.ok, run.error)
        self.assertEqual(src.checkpoint['integrity'], {'verified': 0, 'unverified': 1, 'rejected': 0})

    def test_parse_checksum(self):
        self.assertEqual(csaf.parse_checksum(b'A' * 64 + b'  f.json'), 'A' * 64)
        with self.assertRaises(P.ParseError):
            csaf.parse_checksum(b'xyz')


# --- MSRC -----------------------------------------------------------------------------------------------------

class MsrcTests(_FeedBase):
    CSAF = 'https://msrc.microsoft.com/csaf/'

    def routes(self):
        meta = {'canonical_url': self.CSAF + 'provider-metadata.json', 'metadata_version': '2.0', 'role': 'csaf_provider',
                'publisher': {'category': 'vendor', 'name': 'Microsoft', 'namespace': 'https://msrc.microsoft.com'},
                'distributions': [{'directory_url': self.CSAF + 'vex/'}]}
        return {
            self.CSAF + 'provider-metadata.json': (200, JSON, json.dumps(meta).encode()),
            self.CSAF + 'vex/changes.csv': (200, CSV, b'"2026/msrc_cve-2026-2222.json","2026-11-12T08:00:00Z"\n'),
            self.CSAF + 'vex/2026/msrc_cve-2026-2222.json': (200, JSON, fx('csaf_msrc.json')),
            msrc.CVRF_UPDATES_URL: (200, JSON, fx('msrc_cvrf_updates.json')),
            'https://api.msrc.microsoft.com/cvrf/v3.0/cvrf/2026-Oct': (200, JSON, b'{"Vulnerability": []}'),
            'https://api.msrc.microsoft.com/cvrf/v3.0/cvrf/2026-Nov': (200, JSON, fx('msrc_cvrf_nov.json')),
        }

    def test_advisories_and_supersedence(self):
        ws2019 = Product.objects.get(name='Windows Server 2019')
        admin_row = PatchSupersedence.objects.create(product=ws2019, update_id='KB5046615', supersedes_id='KB5044277',
                                                     origin='admin', note='mine')
        src = self.source('msrc')
        run, adapter = self.run_with(src, self.routes())
        self.assertTrue(run.ok, run.error)
        self.assertFalse([u for u, _h in adapter.seen if 'attacker' in u])
        adv = Advisory.objects.get(intel_source=src, source_advisory_id='msrc_CVE-2026-2222')
        self.assertTrue(adv.exploited)
        self.assertEqual(adv.threat.canonical_key, 'CVE-2026-2222')
        # The administrator's row is kept as it was; the feed adds the 2022 chain.
        admin_row.refresh_from_db()
        self.assertEqual((admin_row.origin, admin_row.note), ('admin', 'mine'))
        self.assertEqual(PatchSupersedence.objects.filter(update_id='KB5046615').count(), 1)
        feed_row = PatchSupersedence.objects.get(update_id='KB5046616')
        self.assertEqual((feed_row.supersedes_id, feed_row.origin, feed_row.product.name),
                         ('KB5044281', 'feed', 'Windows Server 2022'))
        self.assertEqual(src.checkpoint['cvrf_since'], '2026-11-12T08:00:00Z')
        self.assertEqual(run.records_new, 2)   # one advisory, one new supersedence row

    def test_cvrf_failure_keeps_the_advisories(self):
        routes = self.routes()
        routes[msrc.CVRF_UPDATES_URL] = (503, JSON, b'')
        src = self.source('msrc')
        with mock.patch.object(safe_http, 'DOWNLOAD_BACKOFF', 0):
            run, _a = self.run_with(src, routes)
        self.assertTrue(run.ok)
        self.assertIn('CVRF supersedence', run.error)
        self.assertTrue(Advisory.objects.filter(intel_source=src).exists())
        self.assertNotIn('cvrf_since', src.checkpoint)


# --- CERT-EU, advisory RSS and CERT/CC ------------------------------------------------------------------------

class CertTests(_FeedBase):
    def test_certeu_rss_metadata_only(self):
        src = self.source('cert_eu')
        run, _a = self.run_with(src, {src.url: (200, dict(XML, ETag='"e1"'), fx('certeu_rss.xml'))})
        self.assertTrue(run.ok, run.error)
        adv = Advisory.objects.get(intel_source=src,
                                   source_advisory_id='https://cert.europa.eu/publications/security-advisories/2026-101/')
        self.assertEqual(sorted(adv.cve_ids), ['CVE-2026-5555', 'CVE-2026-5556'])
        self.assertNotIn('<', adv.description)
        self.assertNotIn('script', adv.description.lower().replace('alert', ''))
        self.assertEqual(adv.affected_products.count(), 0)   # never products from free text
        other = Advisory.objects.get(intel_source=src, title__startswith='2026-100')
        self.assertEqual(other.raw_ref, '')
        self.assertTrue(other.threat.canonical_key.startswith('TI-'))
        self.assertEqual(src.checkpoint['http'][src.url]['etag'], '"e1"')
        # Unchanged feed: 304, nothing parsed or stored.
        src.last_attempt_at = None
        src.save()
        run, adapter = self.run_with(src, {src.url: (304, {'ETag': '"e1"'}, b'')})
        self.assertTrue(run.ok)
        self.assertEqual(adapter.seen[0][1].get('If-None-Match'), '"e1"')
        self.assertEqual(run.records_in, 0)

    def test_hostile_feed_fails_visibly(self):
        src = self.source('cisa_advisories')
        run, _a = self.run_with(src, {src.url: (200, XML, fx('hostile_billion_laughs.xml'))})
        self.assertFalse(run.ok)
        self.assertIn('refused XML', run.error)
        self.assertFalse(Advisory.objects.filter(intel_source=src).exists())

    def test_certcc_notes(self):
        src = self.source('certcc')
        base = src.url
        conn = registry.fetchers()['certcc']
        (py, pm), (cy, cm) = conn.months()
        routes = {f'{base}{py}/{pm}/summary/': (200, JSON, b'{"count": 0, "notes": []}'),
                  f'{base}{cy}/{cm}/summary/': (200, JSON, fx('certcc_summary.json')),
                  f'{base}123456/': (200, JSON, fx('certcc_note.json')),
                  f'{base}123456/vendors/vuls/': (200, JSON, fx('certcc_vendors.json')),
                  f'{base}654321/': (500, JSON, b'')}
        with mock.patch.object(safe_http, 'DOWNLOAD_BACKOFF', 0):
            run, _a = self.run_with(src, routes)
        self.assertTrue(run.ok, run.error)
        self.assertEqual((run.records_in, run.records_failed), (1, 1))
        adv = Advisory.objects.get(intel_source=src, source_advisory_id='VU#123456')
        self.assertEqual(adv.cve_ids, ['CVE-2026-6666'])
        self.assertIn('Affected: Example Networks', adv.description)
        self.assertIn('Not affected: Other Corp', adv.description)
        self.assertEqual(adv.affected_products.count(), 0)
        self.assertIn('123456', src.checkpoint['seen'])
        self.assertNotIn('654321', src.checkpoint['seen'])   # read again next run


# --- endoflife.date lifecycle ---------------------------------------------------------------------------------

class LifecycleTests(_FeedBase):
    URL = 'https://endoflife.date/api/v1/products/full'

    def run_feed(self, body=None):
        src = self.source('endoflife_date')
        src.last_attempt_at = None
        src.save()
        return self.run_with(src, {self.URL: (200, JSON, body or fx('endoflife_full.json'))})

    def test_dates_written_only_where_deterministic_and_unowned(self):
        ws2025 = Product.objects.get(name='Windows Server 2025')
        ws2019 = Product.objects.get(name='Windows Server 2019')
        seeded_2019 = (ws2019.end_of_security_support, ws2019.lifecycle_source)
        nginx = Product.objects.get(name='nginx')
        run, _a = self.run_feed()
        self.assertTrue(run.ok, run.error)
        ws2025.refresh_from_db()
        self.assertEqual(ws2025.end_of_mainstream_support, date(2029, 10, 9))
        self.assertEqual(ws2025.end_of_security_support, date(2034, 10, 10))
        self.assertEqual(ws2025.end_of_life, date(2034, 10, 10))
        self.assertTrue(ws2025.lifecycle_source.startswith('endoflife.date windows-server/2025 #'))
        # Vendor-seeded dates are not overwritten; a product-wide match (nginx vs 1.24) writes nothing.
        ws2019.refresh_from_db()
        self.assertEqual((ws2019.end_of_security_support, ws2019.lifecycle_source), seeded_2019)
        nginx.refresh_from_db()
        self.assertIsNone(nginx.end_of_life)
        self.assertEqual(run.records_updated, 1)

    def test_administrator_edit_wins(self):
        self.run_feed()
        ws2025 = Product.objects.get(name='Windows Server 2025')
        ws2025.end_of_security_support = date(2035, 1, 1)   # an administrator corrects the date
        ws2025.save()
        changed = fxj('endoflife_full.json')
        changed['result'][0]['releases'][0]['eolFrom'] = '2036-01-01'
        run, _a = self.run_feed(json.dumps(changed).encode())
        self.assertTrue(run.ok)
        ws2025.refresh_from_db()
        self.assertEqual(ws2025.end_of_security_support, date(2035, 1, 1))

    def test_feed_updates_its_own_dates_and_explicit_mapping(self):
        nginx = Product.objects.get(name='nginx')
        ProductIdentifier.objects.create(product=nginx, kind='vendor_id', value='endoflife.date:nginx/1.24')
        self.run_feed()
        nginx.refresh_from_db()
        self.assertEqual(nginx.end_of_life, date(2024, 4, 23))
        changed = fxj('endoflife_full.json')
        changed['result'][1]['releases'][0]['eolFrom'] = '2024-05-01'
        self.run_feed(json.dumps(changed).encode())
        nginx.refresh_from_db()
        self.assertEqual(nginx.end_of_life, date(2024, 5, 1))

    def test_schema_change_fails_visibly(self):
        ws2025 = Product.objects.get(name='Windows Server 2025')
        run, _a = self.run_feed(b'{"schema_version": "2.0.0", "result": []}')
        self.assertFalse(run.ok)
        self.assertIn('pinned to 1.x', run.error)
        ws2025.refresh_from_db()
        self.assertIsNone(ws2025.end_of_life)


# --- registration, defaults and isolation ---------------------------------------------------------------------

class RegistrationTests(_FeedBase):
    KEYS = ('osv', 'ghsa', 'msrc', 'csaf_redhat', 'csaf_siemens', 'cert_eu', 'cisa_advisories', 'fortiguard_psirt',
            'certcc', 'endoflife_date')

    def test_every_119_7_source_has_a_fetcher_and_is_off_by_default(self):
        builtin.sync_builtin_sources()
        from threat_exposure.models import IntelSource
        for key in self.KEYS:
            src = IntelSource.objects.get(key=key)
            self.assertFalse(src.enabled, key)
            self.assertIsNotNone(registry.fetcher_for(src), key)
            self.assertEqual(builtin.BUILTIN_BY_KEY[key]['owner'], '119.7')
        self.assertEqual(registry.sink_for('lifecycle'), lifecycle.store_lifecycle)
        self.assertEqual(registry.sink_for('supersedence'), lifecycle.store_supersedence)

    def test_disabled_sources_never_fetch(self):
        builtin.sync_builtin_sources()
        _adapter, patch = fake_http({})
        with patch, mock.patch.object(safe_http, 'download_to_file', side_effect=AssertionError('fetched')):
            out = runner.run_due(kinds=runner.VULN_KINDS)
        self.assertEqual(out['ran'], 0)
        self.assertFalse(IntelFetchRun.objects.exists())

    def test_custom_csaf_source_uses_the_generic_fetcher(self):
        from threat_exposure.models import IntelSource
        src = IntelSource.objects.create(key='vendor-x-csaf', label='Vendor X', kind='custom', enabled=True,
                                         url='https://csaf.vendor-x.example/.well-known/csaf/provider-metadata.json',
                                         checkpoint={'fetcher': 'csaf'})
        self.assertIsInstance(registry.fetcher_for(src), csaf.CsafConnector)

    def test_no_live_network_under_tests(self):
        self.net.stop()
        try:
            src = self.source('cert_eu')
            run = runner.run_source(src)
            self.assertFalse(run.ok)
            self.assertIn('refused while tests run', run.error)
        finally:
            self.net.start()

    def test_threat_records_are_install_wide(self):
        src = self.source('cert_eu')
        self.run_with(src, {src.url: (200, XML, fx('certeu_rss.xml'))})
        self.assertTrue(Advisory.objects.filter(intel_source=src).exists())
        self.assertFalse(Advisory.objects.filter(intel_source=src, organization__isnull=False).exists())
        self.assertTrue(Threat.objects.filter(canonical_key='CVE-2026-5555').exists())
