"""119.20: the import builder. Safe readers (caps, no formula evaluation, no
macros, defusedxml), the fixed transform list (no code), mapping validation
and suggestions, explicit customer mapping, asset linking, duplicates, the dry
run, the commit through the 119.5 inventory writer (an adapter: a fake writer
here, the real one when it is installed), import history, templates, and the
pages (switches off, permissions, customer isolation, audit, formula-safe
error export, no outbound call)."""
import dataclasses
import hashlib
import io
import shutil
import tempfile
import zipfile
from types import SimpleNamespace
from unittest import mock, skipUnless

from django.core.exceptions import ValidationError
from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse

from assets.models import Asset
from audit.models import AuditLog
from core import safe_http
from imports import staging_storage
from psa.tests._base import TEST_MIDDLEWARE
from threat_exposure.connectors import files as F
from threat_exposure.connectors import mapping as M
from threat_exposure.connectors import transforms as T
from threat_exposure.models import ConnectorDefinition, ImportRowError, ImportRun, MappingTemplate, ThreatExposureSettings
from threat_exposure.tests.test_foundation import _Base, make_tech, set_system

SPEC_CSV = (b'customer_name,device_hostname,manufacturer,product_model,firmware,operating_system,build_number,'
            b'installed_apps,patch_status,security_status\n'
            b'Acme,PC-01,Dell,OptiPlex 7090,1.18.0,Windows 11 Pro,22631,"Google Chrome 120.0.6099;7-Zip 23.01",'
            b'Up to date,Protected\n'
            b'Acme,PC-02,HP,EliteBook 840,,Windows 10 Pro,19045,,2 missing,At risk\n'
            b'Beta Co,SRV-1,Dell,PowerEdge R650,2.1.0,Windows Server 2022,20348,,Up to date,Protected\n'
            b'Acme,PC-01,Dell,OptiPlex 7090,1.18.0,Windows 11 Pro,22631,,Up to date,Protected\n'
            b'Unknown Ltd,X-1,Dell,OptiPlex,,Windows 11,,,,\n'
            b'=HYPERLINK("http://evil"),Y-1,,,,Windows 11,,,,\n')


def xlsx_bytes(rows, extra_members=None):
    import openpyxl
    wb = openpyxl.Workbook()
    for r in rows:
        wb.active.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    if not extra_members:
        return buf.getvalue()
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as src, zipfile.ZipFile(out, 'w') as dst:
        for info in src.infolist():
            dst.writestr(info, src.read(info))
        for name, data in extra_members.items():
            dst.writestr(name, data)
    return out.getvalue()


def settings_on(**values):
    st = ThreatExposureSettings.get()
    for k, v in values.items():
        setattr(st, k, v)
    st.save()


# --- readers ------------------------------------------------------------------------------------

class ReaderTests(SimpleTestCase):
    def test_csv_spec_example_reads_and_formula_text_stays_text(self):
        p = F.read_upload('export.csv', SPEC_CSV)
        self.assertEqual(p.format, 'csv')
        self.assertEqual(len(p.rows), 6)
        self.assertEqual(p.rows[5]['customer_name'], '=HYPERLINK("http://evil")')   # kept as text, never run
        self.assertEqual(p.sha256, hashlib.sha256(SPEC_CSV).hexdigest())

    def test_json_records_path_flattening_and_lists(self):
        data = b'{"meta":{"n":1},"data":{"devices":[{"host":"a","os":{"name":"Win","build":"1"},"apps":["x 1.0"]}]}}'
        p = F.read_upload('d.json', data, {'records_path': 'data.devices'})
        self.assertEqual(p.headers, ['host', 'os.name', 'os.build', 'apps'])
        self.assertEqual(p.rows[0]['apps'], ['x 1.0'])
        with self.assertRaises(F.FileRefused):
            F.read_upload('d.json', data, {'records_path': 'data.missing'})

    def test_json_too_deep_or_not_records_refused(self):
        with self.assertRaises(F.FileRefused):
            F.read_upload('d.json', b'[' * 50 + b']' * 50)
        with self.assertRaises(F.FileRefused):
            F.read_upload('d.json', b'[1, 2]')
        with self.assertRaises(F.FileRefused):
            F.read_upload('d.json', b'{not json')

    def test_xml_records_attributes_and_repeated_children(self):
        p = F.read_upload('d.xml', b'<r><device id="7"><hostname>a</hostname><app>x</app><app>y</app></device></r>')
        self.assertEqual(p.rows, [{'@id': '7', 'hostname': 'a', 'app': ['x', 'y']}])
        p = F.read_upload('d.xml', b'<r><meta/><list><d><h>a</h></d><d><h>b</h></d></list></r>',
                          {'record_element': 'd'})
        self.assertEqual([r['h'] for r in p.rows], ['a', 'b'])

    def test_xml_dtd_entities_and_external_refs_refused(self):
        for doc in (b'<!DOCTYPE r [<!ENTITY a "aaaa">]><r><d>&a;</d></r>',
                    b'<!DOCTYPE r SYSTEM "http://example.com/x.dtd"><r><d/></r>',
                    b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]><r>&x;</r>'):
            with self.subTest(doc=doc[:30]), self.assertRaises(F.FileRefused):
                F.read_upload('d.xml', doc)

    def test_xlsx_reads_cached_values_never_formulas(self):
        p = F.read_upload('d.xlsx', xlsx_bytes([['hostname', 'os'], ['h1', '=1+1'], ['h2', 'Windows 11']]))
        self.assertEqual(p.rows[0], {'hostname': 'h1', 'os': ''})   # no cached result: empty, never evaluated
        self.assertEqual(p.rows[1]['os'], 'Windows 11')

    def test_xlsx_with_macros_or_external_links_refused(self):
        rows = [['hostname'], ['h1']]
        for members in ({'xl/vbaProject.bin': b'\x00' * 10}, {'xl/externalLinks/externalLink1.xml': b'<x/>'}):
            with self.subTest(members=list(members)), self.assertRaises(F.FileRefused):
                F.read_upload('d.xlsx', xlsx_bytes(rows, members))
        with self.assertRaises(F.FileRefused):
            F.read_upload('d.xlsm', xlsx_bytes(rows))
        with self.assertRaises(F.FileRefused):
            F.read_upload('d.xlsx', b'PK\x03\x04 not a zip')

    def test_names_types_and_content_checked(self):
        for name, data in (('d.exe.csv', b'a\n1'), ('d.js.json', b'[]'), ('d.txt', b'a'), ('d.xls', b'a'),
                           ('d.csv', b'PK\x03\x04xx'), ('d.json', b''), ('d.xlsx', b'a,b\n1,2')):
            with self.subTest(name=name), self.assertRaises(F.FileRefused):
                F.read_upload(name, data)

    def test_caps(self):
        with mock.patch.object(F, 'MAX_BYTES', 50), self.assertRaises(F.FileRefused):
            F.read_upload('d.csv', b'a,b\n' + b'1,2\n' * 30)
        with mock.patch.object(F, 'MAX_ROWS', 3), self.assertRaises(F.FileRefused):
            F.read_upload('d.csv', b'a\n1\n2\n3\n4\n')
        with mock.patch.object(F, 'MAX_COLUMNS', 2), self.assertRaises(F.FileRefused):
            F.read_upload('d.csv', b'a,b,c\n1,2,3\n')
        with mock.patch.object(F, 'MAX_CELL', 5):
            p = F.read_upload('d.csv', b'a\n1234567890\n')
        self.assertEqual(p.rows[0]['a'], '12345')
        self.assertTrue(p.warnings)
        with self.assertRaises(F.FileRefused):
            F.read_upload('d.csv', b'a,a\n1,2\n')       # duplicate headers
        with self.assertRaises(F.FileRefused):
            F.read_upload('d.csv', b'a\n1,2,3\n')       # more values than headers


# --- transforms and mapping ---------------------------------------------------------------------

class TransformTests(SimpleTestCase):
    def test_only_listed_operations_with_literal_parameters(self):
        for chain in ([{'op': '__import__'}], [{'op': 'eval', 'args': ['1+1']}], [{'op': 'trim'}] * 9,
                      [{'op': 'replace', 'args': ['x' * 201, 'y']}], [{'op': 'truncate', 'args': ['9999']}],
                      [{'op': 'index', 'args': ['a']}], [{'op': 'trim', 'args': ['x']}], 'trim', [['trim']]):
            with self.subTest(chain=str(chain)[:40]), self.assertRaises(ValidationError):
                T.validate_chain(chain)

    def test_operations(self):
        run = (lambda v, *steps: T.apply_chain(v, T.validate_chain(list(steps))))
        self.assertEqual(run(' A  b ', {'op': 'collapse_spaces'}, {'op': 'lower'}), 'a b')
        self.assertEqual(run('Chrome 120.0.1; 7-Zip', {'op': 'split'}, {'op': 'remove_version'}), ['Chrome', '7-Zip'])
        self.assertEqual(run('Chrome 120.0.1', {'op': 'extract_version'}), '120.0.1')
        self.assertEqual(run('a|b|c', {'op': 'split', 'args': ['|']}, {'op': 'last'}), 'c')
        self.assertEqual(run('a|b', {'op': 'split', 'args': ['|']}, {'op': 'join', 'args': [' + ']}), 'a + b')
        self.assertEqual(run('Y', {'op': 'map', 'args': ['y=Protected; n=At risk']}), 'Protected')
        self.assertEqual(run('N/A', {'op': 'empty_if', 'args': ['n/a;-']}, {'op': 'default', 'args': ['x']}), 'x')
        self.assertEqual(run('kb5034441', {'op': 'update_id'}), 'KB5034441')
        self.assertEqual(run('a_b', {'op': 'replace', 'args': ['_', '-']}), 'a-b')
        self.assertEqual(run('2024-03-01 10:00:00', {'op': 'date'}), '2024-03-01T10:00:00+00:00')
        self.assertEqual(run('1700000000', {'op': 'date'}), '2023-11-14T22:13:20+00:00')
        self.assertEqual(run('soon', {'op': 'date'}), '')
        self.assertEqual(len(run(';'.join(['x'] * 5000), {'op': 'split'})), T.MAX_LIST)


class MappingValidationTests(SimpleTestCase):
    HEADERS = ['customer_name', 'device_hostname', 'manufacturer', 'product_model', 'firmware', 'operating_system',
               'build_number', 'installed_apps', 'patch_status', 'security_status']

    def test_spec_example_headers_suggested(self):
        s = M.suggest(self.HEADERS)
        self.assertEqual(s, {'customer': 'customer_name', 'asset_hostname': 'device_hostname',
                             'manufacturer': 'manufacturer', 'hardware_model': 'product_model',
                             'firmware_version': 'firmware', 'operating_system': 'operating_system',
                             'os_build': 'build_number', 'software': 'installed_apps', 'patch_status': 'patch_status',
                             'protection_state': 'security_status'})

    def test_validation(self):
        ok = {'fields': {'asset_hostname': {'source': 'device_hostname'}, 'operating_system': {'source': 'operating_system'}}}
        self.assertEqual(M.validate(ok, self.HEADERS)['options']['fresh_days'], 30)
        for bad, why in (({'fields': {'operating_system': {'source': 'operating_system'}}}, 'no key'),
                         ({'fields': {'asset_hostname': {'source': 'device_hostname'}}}, 'no fact'),
                         ({'fields': {'asset_hostname': {'source': 'nope'}, 'operating_system': {'source': 'x'}}},
                          'column'),
                         ({'fields': {'shell': {'source': 'x'}}}, 'target'),
                         (dict(ok, options={'fresh_days': 999}), 'fresh'),
                         ({'fields': {'asset_hostname': {'source': 'device_hostname', 'transforms': [{'op': 'exec'}]},
                                      'operating_system': {'source': 'operating_system'}}}, 'transform')):
            with self.subTest(why=why), self.assertRaises(ValidationError):
                M.validate(bad, self.HEADERS)


def spec_mapping():
    tpl = MappingTemplate.objects.get(key='generic-device-inventory')
    return M.validate(tpl.mapping, MappingValidationTests.HEADERS)


class EvaluateTests(_Base):
    def setUp(self):
        super().setUp()
        self.parsed = F.read_upload('export.csv', SPEC_CSV)
        self.mapping = spec_mapping()
        self.rules = M.validate_customer_rules({'mode': 'column', 'values': {'ACME': self.a.pk, 'beta co': self.b.pk}},
                                               None)

    def test_builtin_template_is_the_spec_example(self):
        tpl = MappingTemplate.objects.get(key='generic-device-inventory')
        self.assertTrue(tpl.is_builtin)
        self.assertEqual(tpl.mapping['fields']['protection_state']['source'], 'security_status')

    def test_explicit_customers_duplicates_and_facts(self):
        ev = M.evaluate(self.parsed, self.mapping, self.rules, 'none', None)
        self.assertEqual((ev.rows_total, ev.rows_ok, ev.rows_duplicate, ev.rows_failed), (6, 3, 1, 2))
        msgs = ' | '.join(e.message for e in ev.errors)
        self.assertIn('"Unknown Ltd" is not mapped', msgs)            # never guessed
        self.assertIn('Same record as row 2', msgs)
        self.assertEqual(set(ev.facts_by_org), {self.a.pk, self.b.pk})
        kinds = sorted(f['kind'] for f in ev.facts_by_org[self.a.pk] if f['record'] == 'host:pc-01')
        self.assertEqual(kinds, ['firmware', 'hardware', 'os', 'software', 'software'])
        os_fact = next(f for f in ev.facts_by_org[self.a.pk] if f['kind'] == 'os' and f['record'] == 'host:pc-01')
        self.assertEqual((os_fact['product'], os_fact['build']), ('Windows 11 Pro', '22631'))
        self.assertIn('Patch status: Up to date', os_fact['evidence'])
        self.assertIn('Endpoint protection: Protected', os_fact['evidence'])
        sw = sorted((f['product'], f['version']) for f in ev.facts_by_org[self.a.pk] if f['kind'] == 'software')
        self.assertEqual(sw, [('7-Zip', '23.01'), ('Google Chrome', '120.0.6099')])

    def test_scope_limits_rows_to_the_users_customers(self):
        ev = M.evaluate(self.parsed, self.mapping, self.rules, 'none', {self.a.pk})
        self.assertEqual(set(ev.facts_by_org), {self.a.pk})
        self.assertIn('customer you cannot manage', ' '.join(e.message for e in ev.errors))
        with self.assertRaises(ValidationError):
            M.validate_customer_rules({'mode': 'column', 'values': {'beta co': self.b.pk}}, {self.a.pk})
        with self.assertRaises(ValidationError):
            M.validate_customer_rules({'mode': 'fixed', 'organization_id': self.b.pk}, {self.a.pk})
        with self.assertRaises(ValidationError):
            M.validate_customer_rules({'mode': 'guess'}, None)

    def test_asset_linking_only_unique_and_same_customer(self):
        mine = Asset.objects.create(organization=self.a, name='PC-01', asset_type='workstation')
        Asset.objects.create(organization=self.b, name='PC-02', asset_type='workstation')     # other customer
        Asset.objects.create(organization=self.b, name='SRV-1', asset_type='server')
        Asset.objects.create(organization=self.b, name='srv-1', asset_type='server', hostname='other')
        ev = M.evaluate(self.parsed, self.mapping, self.rules, 'hostname', None)
        links = {(f['record'], f['asset_id']) for facts in ev.facts_by_org.values() for f in facts}
        self.assertIn(('host:pc-01', mine.pk), links)
        self.assertIn(('host:pc-02', None), links)          # the PC-02 asset is another customer's
        self.assertIn(('host:srv-1', None), links)          # two candidates: not linked
        self.assertEqual(ev.asset_ambiguous, 1)

    def test_fixed_customer_and_catalog_counts_without_writes(self):
        from threat_exposure.models import InventoryObservation, UnmatchedProduct
        rules = M.validate_customer_rules({'mode': 'fixed', 'organization_id': self.a.pk}, None)
        ev = M.evaluate(self.parsed, self.mapping, rules, 'none', None)
        self.assertEqual(set(ev.facts_by_org), {self.a.pk})
        self.assertEqual(ev.rows_ok, 5)
        self.assertEqual(sum(ev.catalog.values()), sum(len(v) for v in ev.facts_by_org.values()))
        self.assertFalse(InventoryObservation.objects.exists())
        self.assertFalse(UnmatchedProduct.objects.exists())


# --- the inventory writer adapter ---------------------------------------------------------------

@dataclasses.dataclass
class FakeItem:
    organization_id: int
    kind: str
    source_record_id: str
    fingerprint: str
    vendor: str = ''
    product: str = ''
    version: str = ''
    edition: str = ''
    build: str = ''
    asset_id: int = None
    subject_label: str = ''
    source: str = ''
    observed_at: object = None
    last_sync_at: object = None
    fresh_until: object = None
    confidence: int = 70
    evidence_reference: str = ''
    source_label: str = ''


class FakeWriter:
    Item = FakeItem

    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    @staticmethod
    def fingerprint(*parts):
        return hashlib.sha1('|'.join(str(p).lower() for p in parts).encode()).hexdigest()[:20]

    def apply(self, org_id, adapter_key, items, now=None):
        if self.fail:
            raise RuntimeError('database is locked token=abc123')
        for it in items:
            assert it.organization_id == org_id
        self.calls.append((org_id, adapter_key, list(items)))
        return {'facts': len(items), 'created': len(items), 'superseded': 0, 'refreshed': 0, 'unchanged': 0,
                'retired': 0, 'held': 0, 'unmatched': 0}


def _real_writer_available():
    try:
        from threat_exposure.inventory import writer  # noqa: F401
    except ImportError:
        return False
    return True


class WriterAdapterTests(_Base):
    def test_items_follow_the_writer_contract(self):
        parsed = F.read_upload('export.csv', SPEC_CSV)
        rules = M.validate_customer_rules({'mode': 'column', 'values': {'acme': self.a.pk, 'beta co': self.b.pk}}, None)
        ev = M.evaluate(parsed, spec_mapping(), rules, 'none', None)
        conn = ConnectorDefinition.objects.create(key='vsa', name='VSA export', kind='file', enabled=True)
        fake = FakeWriter()
        from django.utils import timezone
        with mock.patch.object(F, '_inventory_writer', return_value=fake):
            out = F.commit_inventory(conn, ev.facts_by_org, timezone.now(), label='Import: VSA export')
        self.assertEqual(set(out), {self.a.pk, self.b.pk})
        keys = {c[1] for c in fake.calls}
        self.assertEqual(keys, {'import.vsa'})
        items = [i for c in fake.calls for i in c[2]]
        self.assertTrue(all(i.source == 'import' and i.confidence == 60 for i in items))
        fps = [(i.source_record_id, i.kind, i.fingerprint) for i in items]
        self.assertEqual(len(fps), len(set(fps)))           # unique keys per customer and record

    def test_missing_writer_is_reported(self):
        with mock.patch.dict('sys.modules', {'threat_exposure.inventory': None}):
            with self.assertRaises(F.InventoryUnavailable):
                F._inventory_writer()

    @skipUnless(_real_writer_available(), 'the 119.5 inventory writer is not on this branch')
    def test_real_writer_rows_and_reimport_retires(self):   # pragma: no cover - runs once 119.5 is merged
        from django.utils import timezone

        from threat_exposure.models import InventoryObservation
        conn = ConnectorDefinition.objects.create(key='vsa', name='VSA export', kind='file', enabled=True)
        rules = M.validate_customer_rules({'mode': 'fixed', 'organization_id': self.a.pk}, None)
        ev = M.evaluate(F.read_upload('export.csv', SPEC_CSV), spec_mapping(), rules, 'none', None)
        F.commit_inventory(conn, ev.facts_by_org, timezone.now())
        rows = InventoryObservation.objects.filter(organization=self.a, adapter_key='import.vsa', is_current=True)
        self.assertEqual(rows.count(), len(ev.facts_by_org[self.a.pk]))
        self.assertTrue(all(r.source == 'import' for r in rows))
        smaller = SPEC_CSV.split(b'\n')[0] + b'\n' + SPEC_CSV.split(b'\n')[1] + b'\n'
        ev2 = M.evaluate(F.read_upload('export.csv', smaller), spec_mapping(), rules, 'none', None)
        summary = F.commit_inventory(conn, ev2.facts_by_org, timezone.now())[self.a.pk]
        self.assertEqual(summary['retired'], len(ev.facts_by_org[self.a.pk]) - len(ev2.facts_by_org[self.a.pk]))
        self.assertEqual(rows.all().count(), len(ev2.facts_by_org[self.a.pk]))   # a fresh query (rows was iterated)
        self.assertTrue(InventoryObservation.objects.filter(organization=self.a, is_current=False).exists())


# --- pages --------------------------------------------------------------------------------------

def _no_network(*a, **k):
    raise AssertionError('outbound call during an import request')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ImportPageTests(_Base):
    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, True)
        override = override_settings(MEDIA_ROOT=self.media)
        override.enable()
        self.addCleanup(override.disable)
        staging_storage._storage = None
        self.addCleanup(setattr, staging_storage, '_storage', None)
        settings_on(threat_intel_enabled=True, integration_adapters_enabled=True)
        self.c = Client()
        self.c.force_login(self.su)
        net = mock.patch.object(safe_http, 'download_to_file', side_effect=_no_network)
        net.start()
        self.addCleanup(net.stop)
        self.fake = FakeWriter()
        w = mock.patch.object(F, '_inventory_writer', return_value=self.fake)
        w.start()
        self.addCleanup(w.stop)

    def upload(self, client=None, data=SPEC_CSV, name='export.csv', **extra):
        f = io.BytesIO(data)
        f.name = name
        post = {'file': f, 'new_source': 'Tool export'}
        post.update(extra)
        return (client or self.c).post(reverse('threat_exposure:ti_import_new'), post)

    def map_post(self, run, client=None, **extra):
        post = {'action': 'preview', 'src_customer': 'customer_name', 'src_asset_hostname': 'device_hostname',
                'src_operating_system': 'operating_system', 'src_software': 'installed_apps',
                'op_software_0': 'split', 'arg_software_0': ';', 'src_patch_status': 'patch_status',
                'customer_mode': 'column', 'custv_0': 'Acme', 'cust_0': str(self.a.pk), 'custv_1': 'Beta Co',
                'cust_1': str(self.b.pk), 'asset_rule': 'hostname', 'fresh_days': '30'}
        post.update(extra)
        return (client or self.c).post(reverse('threat_exposure:ti_import_map', args=[run.pk]), post)

    def test_switches_off_hide_every_page_and_keep_data(self):
        self.upload()
        run = ImportRun.objects.get()
        names = [('ti_imports', []), ('ti_import_new', []), ('ti_import_templates', []), ('ti_import_run', [run.pk]),
                 ('ti_import_map', [run.pk])]
        for off in ({'integration_adapters_enabled': False}, {'threat_intel_enabled': False}):
            settings_on(**off)
            for name, args in names:
                with self.subTest(off=off, page=name):
                    self.assertEqual(self.c.get(reverse(f'threat_exposure:{name}', args=args)).status_code, 404)
            settings_on(threat_intel_enabled=True, integration_adapters_enabled=True)
        set_system(threat_exposure_enabled=False)
        self.assertEqual(self.c.get(reverse('threat_exposure:ti_imports')).status_code, 404)
        self.assertTrue(ImportRun.objects.filter(pk=run.pk).exists())

    def test_permission_required(self):
        l1 = make_tech('imp-l1', role_key='tech_l1')
        c = Client()
        c.force_login(l1)
        self.assertEqual(c.get(reverse('threat_exposure:ti_imports')).status_code, 403)
        self.assertEqual(self.upload(client=c).status_code, 403)
        self.assertFalse(ImportRun.objects.exists())

    def test_full_flow_upload_map_dry_run_commit(self):
        r = self.upload()
        run = ImportRun.objects.get()
        self.assertRedirects(r, reverse('threat_exposure:ti_import_map', args=[run.pk]), fetch_redirect_response=False)
        self.assertTrue(staging_storage.is_sealed(open(f'{self.media}/{run.checkpoint["stage"]}', 'rb').read()))
        page = self.c.get(reverse('threat_exposure:ti_import_map', args=[run.pk]))
        self.assertContains(page, 'Columns were suggested')
        self.assertContains(page, 'OptiPlex 7090')                # sample data preview
        self.assertEqual(self.map_post(run).status_code, 302)
        run.refresh_from_db()
        self.assertTrue(run.dry_run)
        self.assertEqual(run.checkpoint['step'], 'previewed')
        self.assertEqual(self.fake.calls, [])                    # the dry run writes nothing
        self.assertEqual(run.rows_duplicate, 1)
        self.assertTrue(ImportRowError.objects.filter(run=run, field='customer').exists())
        page = self.c.get(reverse('threat_exposure:ti_import_run', args=[run.pk]))
        self.assertContains(page, 'Dry run: nothing has been written')
        self.assertContains(page, 'Google Chrome')
        r = self.c.post(reverse('threat_exposure:ti_import_commit', args=[run.pk]))
        result = ImportRun.objects.get(dry_run=False)
        self.assertRedirects(r, reverse('threat_exposure:ti_import_run', args=[result.pk]), fetch_redirect_response=False)
        self.assertEqual(result.status, 'partial')
        self.assertEqual(sorted(c[0] for c in self.fake.calls), sorted([self.a.pk, self.b.pk]))
        self.assertEqual(set(result.checkpoint['org_ids']), {self.a.pk, self.b.pk})
        run.refresh_from_db()
        self.assertNotIn('stage', run.checkpoint)                # staged file removed
        conn = ConnectorDefinition.objects.get()
        self.assertEqual(conn.customer_mapping['values'], {'acme': self.a.pk, 'beta co': self.b.pk})
        self.assertIsNotNone(conn.last_success_at)
        events = set(AuditLog.objects.values_list('extra_data__event', flat=True))
        self.assertTrue({'threat_intel_import_source_added', 'threat_intel_import_uploaded',
                         'threat_intel_import_dry_run', 'threat_intel_import_committed'} <= events, events)
        self.assertEqual(AuditLog.objects.filter(extra_data__event='threat_intel_import_committed').count(), 2)
        self.assertContains(self.c.get(reverse('threat_exposure:ti_imports')), 'Tool export')
        # a second commit of the same dry run is refused
        self.assertEqual(self.c.post(reverse('threat_exposure:ti_import_commit', args=[run.pk])).status_code, 404)

    def test_same_file_again_needs_confirmation(self):
        self.upload()
        first = ImportRun.objects.get()
        self.map_post(first)
        self.c.post(reverse('threat_exposure:ti_import_commit', args=[first.pk]))
        self.upload(source=str(ConnectorDefinition.objects.get().pk), new_source='')
        second = ImportRun.objects.filter(dry_run=True).exclude(pk=first.pk).get()
        page = self.c.get(reverse('threat_exposure:ti_import_map', args=[second.pk]))
        self.assertContains(page, 'value="Acme"')                # the source keeps its customer mapping
        self.map_post(second)
        self.c.post(reverse('threat_exposure:ti_import_commit', args=[second.pk]))
        self.assertEqual(ImportRun.objects.filter(dry_run=False).count(), 1)
        self.c.post(reverse('threat_exposure:ti_import_commit', args=[second.pk]), {'again': '1'})
        self.assertEqual(ImportRun.objects.filter(dry_run=False).count(), 2)

    def test_invalid_mapping_and_unmapped_customer_never_guessed(self):
        self.upload()
        run = ImportRun.objects.get()
        r = self.map_post(run, src_asset_hostname='', src_customer='customer_name')
        self.assertEqual(r.status_code, 400)
        self.assertContains(r, 'Map at least one of', status_code=400)
        r = self.map_post(run, op_software_1='python_eval')
        self.assertContains(r, 'Unknown transform', status_code=400)
        r = self.map_post(run, cust_0='', cust_1='')
        run.refresh_from_db()
        self.assertEqual(run.status, 'failed')                   # every row unassigned: nothing to import
        self.assertEqual(run.rows_created, 0)
        page = self.c.get(reverse('threat_exposure:ti_import_run', args=[run.pk]))
        self.assertNotContains(page, 'type="submit">Import</button>')

    def test_writer_failure_is_recorded_redacted_and_nothing_claimed(self):
        self.fake.fail = True
        self.upload()
        run = ImportRun.objects.get()
        self.map_post(run)
        self.c.post(reverse('threat_exposure:ti_import_commit', args=[run.pk]))
        result = ImportRun.objects.get(dry_run=False)
        self.assertEqual(result.status, 'failed')
        self.assertNotIn('abc123', result.error)
        self.assertEqual(result.rows_created, 0)
        self.assertTrue(ConnectorDefinition.objects.get().last_error)
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_intel_import_failed').exists())

    def test_inventory_unavailable_reported(self):
        self.upload()
        run = ImportRun.objects.get()
        self.map_post(run)
        with mock.patch.object(F, '_inventory_writer', side_effect=F.InventoryUnavailable('not available')):
            self.c.post(reverse('threat_exposure:ti_import_commit', args=[run.pk]))
        self.assertEqual(ImportRun.objects.get(dry_run=False).status, 'failed')

    def test_scoped_technician_isolation(self):
        tech = make_tech('imp-secadm', role_key='security_admin', orgs=[self.a])
        c = Client()
        c.force_login(tech)
        self.upload(client=c)
        run = ImportRun.objects.get()
        # B is not theirs: mapping a value to B is refused, and B is not offered
        page = c.get(reverse('threat_exposure:ti_import_map', args=[run.pk]))
        self.assertNotContains(page, 'TE-B')
        r = self.map_post(run, client=c)
        self.assertEqual(r.status_code, 400)
        self.map_post(run, client=c, cust_1='')
        run.refresh_from_db()
        self.assertEqual(run.checkpoint['org_ids'], [self.a.pk])
        # someone else's staged dry run is invisible
        self.assertEqual(self.c.get(reverse('threat_exposure:ti_import_map', args=[run.pk])).status_code, 404)
        # a committed run with B rows is invisible to the scoped technician
        self.upload()
        su_run = ImportRun.objects.filter(user=self.su).get()
        self.map_post(su_run)
        self.c.post(reverse('threat_exposure:ti_import_commit', args=[su_run.pk]))
        committed = ImportRun.objects.get(dry_run=False, user=self.su)
        self.assertEqual(c.get(reverse('threat_exposure:ti_import_run', args=[committed.pk])).status_code, 404)
        self.assertEqual(c.get(reverse('threat_exposure:ti_import_errors', args=[committed.pk])).status_code, 404)
        listing = c.get(reverse('threat_exposure:ti_imports'))
        self.assertNotContains(listing, reverse('threat_exposure:ti_import_run', args=[committed.pk]) + '"')
        # source switches are install-wide
        conn = ConnectorDefinition.objects.first()
        self.assertEqual(c.post(reverse('threat_exposure:ti_import_source_toggle', args=[conn.pk]),
                                {'enabled': '0'}).status_code, 404)

    def test_error_report_is_formula_safe_and_audited(self):
        self.upload()
        run = ImportRun.objects.get()
        self.map_post(run, custv_2='=HYPERLINK("http://evil")', cust_2='')
        r = self.c.get(reverse('threat_exposure:ti_import_errors', args=[run.pk]))
        body = r.content.decode()
        self.assertIn('\'=HYPERLINK', body)
        self.assertNotIn(',=HYPERLINK', body)
        self.assertTrue(AuditLog.objects.filter(action='export').exists())

    def test_upload_refusals_create_nothing(self):
        for data, name in ((b'<!DOCTYPE r [<!ENTITY a "b">]><r/>', 'x.xml'), (b'MZ\x90', 'x.exe'),
                           (xlsx_bytes([['h'], ['1']], {'xl/vbaProject.bin': b'x'}), 'x.xlsx')):
            with self.subTest(name=name):
                self.assertEqual(self.upload(data=data, name=name).status_code, 400)
        self.assertFalse(ImportRun.objects.exists())
        self.assertFalse(ConnectorDefinition.objects.exists())

    def test_templates_save_use_and_delete(self):
        self.upload()
        run = ImportRun.objects.get()
        self.map_post(run, save_template='1', template_name='My tool')
        tpl = MappingTemplate.objects.get(name='My tool')
        self.assertNotIn('customer_rules', tpl.mapping)          # templates never hold customers
        page = self.c.get(reverse('threat_exposure:ti_import_templates'))
        self.assertContains(page, 'Generic device inventory')
        self.assertContains(page, 'My tool')
        builtin = MappingTemplate.objects.get(key='generic-device-inventory')
        self.assertEqual(self.c.post(reverse('threat_exposure:ti_import_template_delete', args=[builtin.pk])).status_code, 404)
        self.c.post(reverse('threat_exposure:ti_import_template_delete', args=[tpl.pk]))
        self.assertFalse(MappingTemplate.objects.filter(pk=tpl.pk).exists())
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_intel_import_template_deleted').exists())

    def test_disabled_source_refuses_imports(self):
        self.upload()
        run = ImportRun.objects.get()
        self.map_post(run)
        conn = ConnectorDefinition.objects.get()
        self.c.post(reverse('threat_exposure:ti_import_source_toggle', args=[conn.pk]), {'enabled': '0'})
        conn.refresh_from_db()
        self.assertFalse(conn.enabled)
        self.c.post(reverse('threat_exposure:ti_import_commit', args=[run.pk]))
        self.assertFalse(ImportRun.objects.filter(dry_run=False).exists())
        self.assertEqual(self.fake.calls, [])
