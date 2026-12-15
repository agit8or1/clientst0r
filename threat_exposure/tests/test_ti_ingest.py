"""119.22 ingestion API and adapter SDK, 119.20 / 119.21 advisory, news and
threat targets through the mapping engine and the real stores, the 119.5
writer reached for real by REST / webhook delivery, and 119.23 scanner
export imports (synthetic fixture files only; no outbound call anywhere)."""
import json
import shutil
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from api.models import APIKey, APIKeyScope
from accounts.models import Role
from assets.models import Asset
from audit.models import AuditLog
from imports import staging_storage
from psa.tests._base import TEST_MIDDLEWARE
from threat_exposure import api_ingest
from threat_exposure.connectors import files as F
from threat_exposure.connectors import mapping as M
from threat_exposure.connectors import scanners as S
from threat_exposure.connectors import schedule, sdk
from threat_exposure.models import (Advisory, ConnectorDefinition, ImportRowError, ImportRun, IngestionRequest,
                                    IntelSource, InventoryObservation, MappingTemplate, NewsItem, ScannerFinding,
                                    Threat)
from threat_exposure.tests.test_foundation import _Base, make_tech
from threat_exposure.tests.test_ti_sources import settings_on

FIX = Path(__file__).parent / 'fixtures' / 'scanners'
EXAMPLES = Path(__file__).resolve().parents[2] / 'docs' / 'threat_intel' / 'examples'


def connector(key, **kw):
    kw.setdefault('name', key)
    kw.setdefault('kind', 'api')
    kw.setdefault('target', 'inventory')
    kw.setdefault('enabled', True)
    return ConnectorDefinition.objects.create(key=key, **kw)


def no_network(*a, **k):
    raise AssertionError('outbound call')


# --- mapping engine and canonical records -------------------------------------------------------------

class MapRecordTests(SimpleTestCase):
    def test_paths_transforms_and_lists(self):
        values, errors = M.map_record({'fields': {
            'product': 'app.name', 'severity': {'source': 'sev', 'transforms': [{'op': 'lower'}]},
            'cve_ids': 'cves', 'references': 'links[*].href'}},
            {'app': {'name': 'Agent'}, 'sev': 'HIGH', 'cves': ['CVE-2026-1', 'CVE-2026-2'],
             'links': [{'href': 'https://a.example'}, {'href': 'https://b.example'}]})
        self.assertEqual(errors, [])
        self.assertEqual(values, {'product': 'Agent', 'severity': 'high', 'cve_ids': ['CVE-2026-1', 'CVE-2026-2'],
                                  'references': ['https://a.example', 'https://b.example']})

    def test_scalar_target_joins_lists_and_bad_specs_refused(self):
        values, errors = M.map_record({'product': 'names'}, {'names': ['a', 'b']})
        self.assertEqual(values['product'], 'a, b')
        _v, errors = M.map_record({'fields': {'product': {'path': 'a'}, 'title': {'source': 'x', 'transforms': [
            {'op': 'eval'}]}, 'vendor': 'obj'}}, {'obj': {'k': 1}})
        self.assertEqual(len(errors), 3)
        self.assertTrue(any('Unknown transform' in e for e in errors))

    def test_validate_per_target(self):
        with self.assertRaises(ValidationError):
            M.validate({'fields': {'title': {'source': 'Title'}}}, ['Title'], 'news')
        out = M.validate({'fields': {'url': {'source': 'link'}, 'headline': {'source': 'Title'}}}, ['link', 'Title'],
                         'news')
        self.assertEqual(set(out['fields']), {'url', 'headline'})
        with self.assertRaises(ValidationError):    # inventory field on an advisory import
            M.validate({'fields': {'hardware_model': {'source': 'm'}}}, ['m'], 'advisory')
        self.assertEqual(M.suggest(['Plugin ID', 'Host', 'Risk', 'CVE'], 'scanner'),
                         {'check_id': 'Plugin ID', 'host': 'Host', 'severity': 'Risk', 'cve_ids': 'CVE'})


class CanonicalRecordTests(SimpleTestCase):
    def test_ranges(self):
        self.assertEqual(sdk.parse_ranges('>=1.0, <1.4; =2.0'),
                         [{'introduced': '1.0', 'fixed': '1.4'}, {'introduced': '2.0', 'last_affected': '2.0'}])
        self.assertEqual(sdk.parse_ranges('*'), [{'introduced': '0'}])
        with self.assertRaises(sdk.RecordError):
            sdk.parse_ranges('newer than 2')

    def test_advisory_validation(self):
        rec = sdk.advisory_record({'cve_ids': 'CVE-2026-0001; cve-2026-0002', 'product': 'Server',
                                   'affected_versions': '<2.4.1', 'severity': 'high', 'exploited': 'yes'})
        self.assertEqual(rec.source_record_id, 'CVE-2026-0001')
        self.assertEqual(rec.payload['cve_ids'], ['CVE-2026-0001', 'CVE-2026-0002'])
        self.assertTrue(rec.payload['exploited'])
        for bad in ({'title': 'x'} | {'record_id': ''}, {'record_id': 'a', 'title': 't', 'severity': 'urgent'},
                    {'record_id': 'a', 'title': 't', 'cvss_score': '11'},
                    {'record_id': 'a', 'title': 't', 'published_at': 'yesterday'},
                    {'record_id': 'a', 'title': 't', 'affected_versions': '<2'}):
            with self.subTest(bad=bad), self.assertRaises(sdk.RecordError):
                sdk.advisory_record(bad)

    def test_news_threat_and_finding(self):
        with self.assertRaises(sdk.RecordError):
            sdk.news_record({'url': 'javascript:alert(1)', 'headline': 'x'})
        self.assertEqual(sdk.news_record({'url': 'https://n.example/a', 'headline': 'H'}).source_record_id,
                         'https://n.example/a')
        with self.assertRaises(sdk.RecordError):
            sdk.threat_record({'threat_name': 'X', 'threat_kind': 'vulnerability'})
        f = sdk.scanner_finding({'host': 'PC-1', 'cve_ids': ['CVE-2026-1234'], 'cvss_score': '9.1'})
        self.assertEqual((f['check_id'], f['severity'], f['host']), ('CVE-2026-1234', 'critical', 'pc-1'))
        self.assertEqual(sdk.finding_severity('Log'), 'info')
        self.assertEqual(sdk.finding_severity('5.0'), 'medium')
        with self.assertRaises(sdk.RecordError):
            sdk.scanner_finding({'title': 'no host'})


# --- 119.21: REST / webhook delivery to the intelligence targets and the real 119.5 writer --------------

class ConnectorTargetTests(_Base):
    def run_for(self, c, records, **kw):
        run = ImportRun.objects.create(connector=c, kind='rest', status='running', started_at=timezone.now())
        summary = schedule.deliver(c, records, run, full_sync=kw.pop('full_sync', True), **kw)
        run.save()
        return run, summary

    def test_advisory_target_writes_the_store_and_is_idempotent(self):
        c = connector('vend-adv', kind='rest', target='advisory', mapping={'fields': {
            'record_id': 'id', 'cve_ids': 'cves', 'title': 'name', 'product': 'product',
            'affected_versions': 'affected', 'severity': {'source': 'sev', 'transforms': [{'op': 'lower'}]}}})
        records = [{'id': 'V-1', 'cves': ['CVE-2026-7001'], 'name': 'Flaw', 'product': 'Gadget',
                    'affected': '<3.1', 'sev': 'HIGH'},
                   {'id': 'V-2', 'cves': [], 'name': '', 'product': 'Gadget'}]
        run, _s = self.run_for(c, records)
        self.assertEqual((run.rows_created, run.rows_failed), (1, 1))
        src = IntelSource.objects.get(key='conn-vend-adv')
        self.assertFalse(src.enabled)                         # never fetched by the feed scheduler
        adv = Advisory.objects.get(intel_source=src, source_advisory_id='V-1')
        self.assertEqual((adv.severity, adv.product, adv.threat.canonical_key), ('high', 'Gadget', 'CVE-2026-7001'))
        self.assertIn('title', ImportRowError.objects.get(run=run).message)
        run2, _s = self.run_for(c, records[:1])
        self.assertEqual((run2.rows_created, Advisory.objects.filter(intel_source=src).count()), (0, 1))

    def test_news_and_threat_targets(self):
        news = connector('vend-news', kind='webhook', target='news',
                         mapping={'fields': {'url': 'link', 'headline': 'title', 'tags': 'tags'}})
        self.run_for(news, [{'link': 'https://news.example/a', 'title': 'Ransomware hits vendor', 'tags': ['x']}],
                     full_sync=False)
        self.assertEqual(NewsItem.objects.filter(source__key='conn-vend-news').count(), 1)
        thr = connector('vend-thr', kind='rest', target='threat', mapping={'fields': {
            'threat_name': 'name', 'threat_kind': 'kind', 'industries': 'sectors'}})
        run, _s = self.run_for(thr, [{'name': 'Invoice lure wave', 'kind': 'phishing', 'sectors': ['legal']}])
        self.assertEqual(run.rows_created, 1)
        t = Threat.objects.get(advisories__intel_source__key='conn-vend-thr')
        self.assertEqual((t.kind, t.industries), ('phishing', ['legal']))
        self.assertTrue(t.canonical_key.startswith('TI-'))

    def test_customer_connector_cannot_write_install_wide_intelligence(self):
        c = connector('cust-adv', kind='rest', target='advisory', organization=self.a,
                      mapping={'fields': {'record_id': 'id', 'title': 'id'}})
        with self.assertRaises(schedule.ConnectorError):
            self.run_for(c, [{'id': 'X'}])
        self.assertFalse(Advisory.objects.filter(source_advisory_id='X').exists())

    def test_inventory_through_the_real_writer(self):
        c = connector('vend-inv', kind='rest', organization=self.a, mapping={'fields': {
            'hostname': 'host', 'product': 'app', 'version': 'ver', 'kind': 'type'}})
        run, _s = self.run_for(c, [{'host': 'PC-1', 'app': 'Agent', 'ver': '1.0', 'type': 'software'},
                                   {'host': 'PC-2', 'app': 'Agent', 'ver': '2.0', 'type': 'software'}])
        rows = InventoryObservation.objects.filter(organization=self.a, adapter_key=f'connector:{c.pk}',
                                                   is_current=True)
        self.assertEqual(rows.count(), 2)
        self.assertEqual(run.rows_created, 2)
        self.run_for(c, [{'host': 'PC-1', 'app': 'Agent', 'ver': '1.1', 'type': 'software'}])   # snapshot
        current = InventoryObservation.objects.filter(organization=self.a, adapter_key=f'connector:{c.pk}',
                                                      is_current=True)
        self.assertEqual(list(current.values_list('version_reported', flat=True)), ['1.1'])
        self.assertEqual(InventoryObservation.objects.filter(organization=self.a, is_current=False).count(), 2)


# --- 119.23 scanner exports --------------------------------------------------------------------------

class ScannerParserTests(SimpleTestCase):
    def test_nessus(self):
        data = (FIX / 'synthetic.nessus').read_bytes()
        self.assertEqual(S.detect('weekly.nessus', data), 'nessus')
        p = F.read_upload('weekly.nessus', data, {'scanner_format': 'nessus'})
        self.assertEqual(len(p.rows), 3)
        first = p.rows[0]
        self.assertEqual((first['host'], first['ip_address'], first['port'], first['check_id']),
                         ('srv-01.example.test', '192.0.2.10', '443/tcp', 'nessus:100001'))
        self.assertEqual(first['cve_ids'], ['CVE-2026-10001', 'CVE-2026-10002'])
        self.assertEqual((first['severity'], first['cvss_score']), ('high', '7.5'))
        self.assertEqual(first['operating_system'], 'Microsoft Windows Server 2022 Standard')
        self.assertEqual(p.rows[2]['host'], 'PC-02')

    def test_greenbone(self):
        data = (FIX / 'synthetic_greenbone.xml').read_bytes()
        self.assertEqual(S.detect('report.xml', data), 'greenbone')
        p = F.read_upload('report.xml', data, {'scanner_format': 'greenbone'})
        flaw = p.rows[0]
        self.assertEqual((flaw['host'], flaw['port'], flaw['cve_ids'], flaw['severity']),
                         ('fw-01.example.test', '22/tcp', ['CVE-2026-20001'], 'Medium'))
        self.assertEqual(flaw['operating_system'], 'FreeBSD 14')
        self.assertEqual(p.rows[1]['port'], '')            # general/tcp

    def test_unsafe_or_foreign_xml_refused(self):
        with self.assertRaises(F.FileRefused):
            F.read_upload('x.nessus', b'<!DOCTYPE r [<!ENTITY a "b">]><NessusClientData_v2>&a;</NessusClientData_v2>',
                          {'scanner_format': 'nessus'})
        with self.assertRaises(F.FileRefused):
            F.read_upload('x.nessus', b'<other/>', {'scanner_format': 'nessus'})
        with self.assertRaises(F.FileRefused):
            F.read_upload('x.exe.nessus', b'<NessusClientData_v2/>')
        self.assertEqual(S.detect('devices.xml', b'<devices><d/></devices>'), '')


class ScannerImportTests(_Base):
    def evaluate(self, parsed, mapping, fmt='nessus', org=None, asset_rule='hostname'):
        rules = M.validate_customer_rules({'mode': 'fixed', 'organization_id': (org or self.a).pk}, None)
        return M.evaluate_records(parsed, M.validate(mapping, parsed.headers, 'scanner'), 'scanner',
                                  customer_rules=rules, asset_rule=asset_rule, allowed_org_ids=None, scanner=fmt)

    def test_nessus_findings_lifecycle_and_inventory(self):
        asset = Asset.objects.create(organization=self.a, name='srv-01', hostname='srv-01.example.test',
                                     asset_type='server')
        c = connector('scan-1', kind='file', target='scanner')
        parsed = F.read_upload('w.nessus', (FIX / 'synthetic.nessus').read_bytes(), {'scanner_format': 'nessus'})
        ev = self.evaluate(parsed, S.identity_mapping())
        self.assertEqual(ev.rows_ok, 3)
        findings = ev.facts_by_org[self.a.pk]
        self.assertEqual(findings[0]['asset_id'], asset.pk)
        counts = sdk.write_scanner_findings(c, self.a.pk, findings)
        self.assertEqual(counts['created'], 3)
        f = ScannerFinding.objects.get(organization=self.a, check_id='nessus:100002')
        self.assertEqual((f.severity, f.state, str(f.cvss_score)), ('critical', 'open', '10.0'))
        self.assertTrue(InventoryObservation.objects.filter(organization=self.a, adapter_key='scanner.scan-1',
                                                            kind='os', is_current=True).exists())
        counts = sdk.write_scanner_findings(c, self.a.pk, findings[:1])          # a later, smaller scan
        self.assertEqual(counts['resolved'], 2)
        f.refresh_from_db()
        self.assertEqual(f.state, 'resolved')
        counts = sdk.write_scanner_findings(c, self.a.pk, findings)
        self.assertEqual(counts['reopened'], 2)
        self.assertEqual(ScannerFinding.objects.filter(organization=self.b).count(), 0)

    def test_csv_templates_merge_cve_rows_and_map_severity(self):
        tenable = MappingTemplate.objects.get(key='scanner-tenable-csv')
        csv = (b'Plugin ID,CVE,CVSS v2.0 Base Score,Risk,Host,Protocol,Port,Name,Synopsis,Description,Solution\n'
               b'100001,CVE-2026-11111,7.5,High,pc-1,tcp,443,Flaw,s,d,Upgrade\n'
               b'100001,CVE-2026-22222,7.5,High,pc-1,tcp,443,Flaw,s,d,Upgrade\n'
               b'100003,,0,None,pc-1,tcp,0,Info,s,d,\n')
        ev = self.evaluate(F.read_upload('t.csv', csv), tenable.mapping, 'csv')
        self.assertEqual((ev.rows_ok, ev.rows_duplicate), (2, 1))
        self.assertEqual(ev.facts_by_org[self.a.pk][0]['cve_ids'], ['CVE-2026-11111', 'CVE-2026-22222'])
        qualys = MappingTemplate.objects.get(key='scanner-qualys-csv')
        csv = (b'IP,DNS,NetBIOS,OS,QID,Title,Type,Severity,Port,Protocol,CVE ID,CVSS3.1 Base,Solution\n'
               b'192.0.2.5,pc-5.example.test,PC-5,Windows 11,38170,Weak cipher,Vuln,4,443,tcp,'
               b'"CVE-2026-33333, CVE-2026-44444",7.4,Disable it\n')
        ev = self.evaluate(F.read_upload('q.csv', csv), qualys.mapping, 'csv')
        f = ev.facts_by_org[self.a.pk][0]
        self.assertEqual((f['severity'], f['check_id'], f['cve_ids']),
                         ('high', '38170', ['CVE-2026-33333', 'CVE-2026-44444']))
        self.assertTrue(MappingTemplate.objects.filter(key='scanner-rapid7-csv', target='scanner').exists())


# --- pages: advisory and scanner imports --------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ImportTargetPageTests(_Base):
    def setUp(self):
        super().setUp()
        settings_on(threat_intel_enabled=True, integration_adapters_enabled=True)
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, True)
        override = override_settings(MEDIA_ROOT=self.media)
        override.enable()
        self.addCleanup(override.disable)
        staging_storage._storage = None
        self.addCleanup(setattr, staging_storage, '_storage', None)
        self.c = Client()
        self.c.force_login(self.su)

    def upload(self, client, name, data, **post):
        from django.core.files.uploadedfile import SimpleUploadedFile
        return client.post(reverse('threat_exposure:ti_import_new'), dict(
            post, file=SimpleUploadedFile(name, data, content_type='application/octet-stream')))

    def test_advisory_csv_import_end_to_end(self):
        csv = (b'id,cve,title,product,affected,severity\n'
               b'ADV-1,CVE-2026-8001,Server flaw,Server,"<2.0",high\n'
               b'ADV-2,,,Server,,bogus\n')
        with mock.patch('core.safe_http.download_to_file', side_effect=no_network):
            r = self.upload(self.c, 'adv.csv', csv, new_source='Vendor advisories', target='advisory')
            self.assertEqual(r.status_code, 302)
            run = ImportRun.objects.get(connector__key='vendor-advisories', dry_run=True)
            page = self.c.get(reverse('threat_exposure:ti_import_map', args=[run.pk]))
            self.assertContains(page, 'Advisory id')
            self.assertNotContains(page, 'Every row needs a customer')
            post = {'action': 'preview', 'src_record_id': 'id', 'src_cve_ids': 'cve', 'src_title': 'title',
                    'src_product': 'product', 'src_affected_versions': 'affected', 'src_severity': 'severity'}
            self.assertEqual(self.c.post(reverse('threat_exposure:ti_import_map', args=[run.pk]), post).status_code,
                             302)
            run.refresh_from_db()
            self.assertEqual((run.rows_created, run.rows_failed), (1, 1))
            self.assertFalse(Advisory.objects.filter(source_advisory_id='ADV-1').exists())   # dry run
            r = self.c.post(reverse('threat_exposure:ti_import_commit', args=[run.pk]))
            self.assertEqual(r.status_code, 302)
        adv = Advisory.objects.get(source_advisory_id='ADV-1', intel_source__key='conn-vendor-advisories')
        self.assertEqual((adv.severity, adv.product), ('high', 'Server'))
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_intel_import_committed').exists())

    def test_scoped_technician_cannot_import_install_wide_intelligence(self):
        tech = make_tech('ti-imp-scoped', role_key='security_admin', orgs=[self.a])
        c = Client()
        c.force_login(tech)
        page = c.get(reverse('threat_exposure:ti_import_new'))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'value="advisory"')
        r = self.upload(c, 'adv.csv', b'id,title\nA,B\n', new_source='Sneaky', target='advisory')
        self.assertEqual(r.status_code, 400)
        self.assertFalse(ConnectorDefinition.objects.filter(name='Sneaky').exists())

    def test_nessus_import_and_findings_page_isolation(self):
        r = self.upload(self.c, 'weekly.nessus', (FIX / 'synthetic.nessus').read_bytes(), new_source='Weekly scan',
                        target='scanner')
        self.assertEqual(r.status_code, 302)
        run = ImportRun.objects.get(connector__key='weekly-scan', dry_run=True)
        page = self.c.get(reverse('threat_exposure:ti_import_map', args=[run.pk]))
        self.assertContains(page, 'Check id')
        post = {'action': 'preview', 'customer_mode': 'fixed', 'customer_fixed': self.a.pk, 'asset_rule': 'hostname'}
        for col in S.COLUMNS:
            post[f'src_{col}'] = col
        self.assertEqual(self.c.post(reverse('threat_exposure:ti_import_map', args=[run.pk]), post).status_code, 302)
        self.assertEqual(self.c.post(reverse('threat_exposure:ti_import_commit', args=[run.pk])).status_code, 302)
        self.assertEqual(ScannerFinding.objects.filter(organization=self.a, state='open').count(), 3)
        self.assertContains(self.c.get(reverse('threat_exposure:ti_import_findings')), 'Synthetic remote desktop flaw')
        tech_b = make_tech('ti-imp-b', role_key='security_admin', orgs=[self.b])
        c = Client()
        c.force_login(tech_b)
        page = c.get(reverse('threat_exposure:ti_import_findings'))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'Synthetic remote desktop flaw')
        self.assertNotContains(c.get(reverse('threat_exposure:ti_import_findings') + f'?customer={self.a.pk}'),
                               'Synthetic remote desktop flaw')


# --- 119.22 ingestion API ----------------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class IngestApiTests(_Base):
    def setUp(self):
        super().setUp()
        cache.clear()
        settings_on(threat_intel_enabled=True, integration_adapters_enabled=True)
        self.inv = connector('asset-tool')
        self.adv = connector('feed-x', target='advisory')

    def key(self, scopes=None, role=Role.EDITOR, user=None, org=None, scope=APIKeyScope.ALL):
        scopes = {'threat_intel': 'write'} if scopes is None else scopes
        _obj, plain = APIKey.create_key(org or self.a, user or self.su, 'ti', role=role, scope=scope,
                                        resource_scopes=scopes if scopes != 'unrestricted' else None)
        return Client(HTTP_AUTHORIZATION=f'Bearer {plain}')

    def post(self, client, source, endpoint, body, idem='k-1'):
        headers = {'HTTP_IDEMPOTENCY_KEY': idem} if idem else {}
        return client.post(f'/api/threat-intel/v1/sources/{source}/{endpoint}/', data=json.dumps(body),
                           content_type='application/json', **headers)

    def obs(self, org=None, **kw):
        rec = {'organization': (org or self.a).pk, 'record_id': 'dev-1', 'hostname': 'PC-1', 'kind': 'software',
               'vendor': 'Mozilla', 'product': 'Firefox', 'version': '133.0'}
        rec.update(kw)
        return rec

    def test_root_reports_version_and_schema(self):
        r = self.key().get('/api/threat-intel/v1/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['api_version'], '1')
        self.assertIn('organization', r.json()['endpoints']['observations']['fields'])

    def test_observation_written_audited_and_idempotent(self):
        c = self.key()
        body = {'records': [self.obs()]}
        r = self.post(c, 'asset-tool', 'observations', body)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual((r.json()['created'], r.json()['status']), (1, 'succeeded'))
        obs = InventoryObservation.objects.get(organization=self.a, adapter_key=f'api:{self.inv.pk}')
        self.assertEqual((obs.product_reported, obs.version_reported), ('Firefox', '133.0'))
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_intel_api_ingest').exists())
        again = self.post(c, 'asset-tool', 'observations', body)
        self.assertEqual(again['Idempotent-Replayed'], 'true')
        self.assertEqual(again.json(), r.json())
        self.assertEqual(ImportRun.objects.filter(connector=self.inv, kind='api').count(), 1)
        self.assertEqual(self.post(c, 'asset-tool', 'observations', {'records': [self.obs(version='134')]})
                         .status_code, 409)
        self.assertEqual(self.post(c, 'asset-tool', 'observations', body, idem='').status_code, 400)

    def test_schema_errors_write_nothing(self):
        c = self.key()
        for body in ({'records': [self.obs(colour='red')]}, {'records': [], 'x': 1}, {'records': 'nope'},
                     {'records': [self.obs(product={'a': 1})]}, [1], {'records': [self.obs()], 'mode': 'all'}):
            with self.subTest(body=str(body)[:40]):
                self.assertEqual(self.post(c, 'asset-tool', 'observations', body, idem=f'k{id(body)}').status_code,
                                 400)
        self.assertFalse(InventoryObservation.objects.filter(adapter_key=f'api:{self.inv.pk}').exists())
        with mock.patch.object(api_ingest, 'MAX_RECORDS', 1):
            self.assertEqual(self.post(c, 'asset-tool', 'observations', {'records': [self.obs(), self.obs()]},
                                       idem='big').status_code, 413)

    def test_key_must_be_limited_and_write_scoped(self):
        for scopes, code in (('unrestricted', 403), ({'assets': 'write'}, 403), ({'threat_intel': 'read'}, 403)):
            with self.subTest(scopes=scopes):
                self.assertEqual(self.post(self.key(scopes), 'asset-tool', 'observations',
                                           {'records': [self.obs()]}).status_code, code)
        self.assertEqual(self.post(self.key(role=Role.READONLY), 'asset-tool', 'observations',
                                   {'records': [self.obs()]}).status_code, 403)
        self.assertEqual(Client().get('/api/threat-intel/v1/').status_code, 401)
        self.assertFalse(InventoryObservation.objects.filter(adapter_key=f'api:{self.inv.pk}').exists())

    def test_unknown_disabled_or_wrong_target_source_and_switches(self):
        c = self.key()
        self.assertEqual(self.post(c, 'nope', 'observations', {'records': [self.obs()]}).status_code, 404)
        self.assertEqual(self.post(c, 'feed-x', 'observations', {'records': [self.obs()]}, 'a').status_code, 404)
        self.inv.enabled = False
        self.inv.save()
        self.assertEqual(self.post(c, 'asset-tool', 'observations', {'records': [self.obs()]}, 'b').status_code, 404)
        settings_on(integration_adapters_enabled=False)
        self.assertEqual(c.get('/api/threat-intel/v1/').status_code, 404)

    def test_customer_scope_of_the_key_and_the_source(self):
        tech = make_tech('ti-api-a', role_key='security_admin', orgs=[self.a])
        c = self.key(user=tech, scope=APIKeyScope.ALL)
        r = self.post(c, 'asset-tool', 'observations', {'records': [self.obs(), self.obs(org=self.b, record_id='x')]})
        if r.status_code == 200:   # the role grants API access: only customer A is written
            self.assertEqual((r.json()['created'], r.json()['skipped']), (1, 1))
            self.assertFalse(InventoryObservation.objects.filter(organization=self.b).exists())
        else:
            self.assertIn(r.status_code, (401, 403))
            self.assertFalse(InventoryObservation.objects.exists())
        # Install-wide targets need the permission for every customer.
        r = self.post(c, 'feed-x', 'advisories', {'records': [{'record_id': 'A', 'title': 'T'}]})
        self.assertIn(r.status_code, (401, 403))
        # A customer source writes only its customer.
        own = connector('asset-a', organization=self.a)
        r = self.post(self.key(), 'asset-a', 'observations', {'records': [self.obs(org=self.b)]})
        self.assertEqual(r.json()['skipped'], 1)
        self.assertFalse(InventoryObservation.objects.filter(adapter_key=f'api:{own.pk}').exists())

    def test_rate_limit(self):
        with mock.patch('events.ingest_limits.allow', return_value=(False, 30)):
            r = self.post(self.key(), 'asset-tool', 'observations', {'records': [self.obs()]})
        self.assertEqual((r.status_code, r['Retry-After']), (429, '30'))

    def test_documented_examples_are_accepted(self):
        c = self.key()
        body = json.loads((EXAMPLES / 'observations.json').read_text())
        body['organization'] = self.a.pk
        r = self.post(c, 'asset-tool', 'observations', body, idem='ex-1')
        self.assertEqual((r.status_code, r.json()['failed']), (200, 0), r.content)
        r = self.post(c, 'feed-x', 'advisories', json.loads((EXAMPLES / 'advisories.json').read_text()), 'ex-2')
        self.assertEqual((r.status_code, r.json()['created']), (200, 1), r.content)
        adv = Advisory.objects.get(source_advisory_id='EXAMPLE-2026-0001')
        self.assertTrue(adv.exploited)
        self.assertEqual(adv.affected_products.count(), 1)

    def test_snapshot_mode_and_idempotency_retention(self):
        c = self.key()
        self.post(c, 'asset-tool', 'observations', {'records': [self.obs(), self.obs(record_id='dev-2')],
                                                    'mode': 'snapshot'}, 's1')
        self.post(c, 'asset-tool', 'observations', {'records': [self.obs()], 'mode': 'snapshot'}, 's2')
        current = InventoryObservation.objects.filter(adapter_key=f'api:{self.inv.pk}', is_current=True)
        self.assertEqual(list(current.values_list('source_record_id', flat=True)), ['dev-1'])
        IngestionRequest.objects.update(created_at=timezone.now() - timedelta(days=8))
        self.assertEqual(api_ingest.prune(), 2)
