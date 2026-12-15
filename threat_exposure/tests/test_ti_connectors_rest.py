"""119.21: generic REST pull and webhook connectors.

JSON path extraction and option validation (credentials never in a URL), REST
pagination (page, offset, cursor, next link) and truncation, every hop on the
connector's host and through the 119.4 safe client (SSRF, User-Agent,
credentials in headers only), scheduling (due, backoff, run requests, rate
limit, claim), delivery (customer rules never guess, assets matched inside the
customer only, row errors redacted), the inventory writer adapter (snapshot
versus incremental), the signed webhook receiver (HMAC with constant-time
compare, timestamp and replay window, size cap, rate limit, audit trail, no
payload logged) and the pages (switch off, permissions, customer isolation,
write-only credentials, audited connection test, no outbound call while a page
renders). Fixture data only; every network access is mocked."""
import hashlib
import json
import sys
import time
import types
from dataclasses import dataclass
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from api_access.models import WebhookDelivery
from assets.models import Asset
from audit.models import AuditLog
from core import safe_http
from psa.tests._base import TEST_MIDDLEWARE
from threat_exposure import http as ti_http
from threat_exposure import jobs
from threat_exposure.connectors import rest, schedule, webhook
from threat_exposure.models import ConnectorDefinition, ImportRowError, ImportRun, InventoryObservation
from threat_exposure.tests.test_foundation import _Base, make_tech, set_system
from threat_exposure.tests.test_ti_sources import SECRET, fake_http, settings_on

MAPPING = {'fields': {'hostname': 'device.name', 'serial': 'device.serial', 'product': 'app.name',
                      'version': 'app.version', 'vendor': 'app.vendor', 'kind': 'type', 'customer': 'tenant'}}


def make_connector(key='rest-a', **kw):
    kw.setdefault('name', key)
    kw.setdefault('kind', 'rest')
    kw.setdefault('target', 'inventory')
    if kw['kind'] == 'rest':
        kw.setdefault('base_url', 'https://api.vendor.example.com/v1/devices')
        kw.setdefault('allowed_host', 'api.vendor.example.com')
    kw.setdefault('mapping', MAPPING)
    return ConnectorDefinition.objects.create(key=key, **kw)


def rec(name='PC-1', product='Agent', version='1.0', tenant='', kind='software', serial=''):
    return {'device': {'name': name, 'serial': serial}, 'app': {'name': product, 'version': version,
                                                                'vendor': 'Vendor'}, 'type': kind, 'tenant': tenant}


@dataclass
class _Res:
    status_code: int = 200


def routed_get_json(routes, seen=None):
    """A stand-in for threat_exposure.http.get_json answering from {url: body}."""
    def fake(url, source=None, **kw):
        if seen is not None:
            seen.append((url, kw))
        if url not in routes:
            raise safe_http.DownloadError(f'unexpected {url}', status_code=404)
        return routes[url], _Res()
    return fake


# --- JSON paths and options ---------------------------------------------------------------------------

class JsonPathTests(SimpleTestCase):
    DATA = {'data': {'items': [{'id': 1, 'tags': ['a', 'b']}, {'id': 2, 'tags': []}]}, 'next': 'abc'}

    def test_dotted_paths_indexes_and_wildcards(self):
        self.assertEqual(rest.json_path(self.DATA, '$.data.items[*].id'), [1, 2])
        self.assertEqual(rest.json_path(self.DATA, 'data.items[0].tags[1]'), ['b'])
        self.assertEqual(rest.json_first(self.DATA, 'next'), 'abc')
        self.assertEqual(rest.json_path(self.DATA, 'missing.key'), [])
        self.assertEqual(len(rest.records_from(self.DATA, 'data.items')), 2)
        self.assertEqual(rest.records_from([{'a': 1}, 3], ''), [{'a': 1}])

    def test_expressions_and_code_are_refused(self):
        for bad in ('data[?(@.id>1)]', 'data.__class__()', "data['x']", 'a..b', 'a.' * 20 + 'b', 'x' * 201,
                    'data[(1+1)]'):
            with self.subTest(path=bad), self.assertRaises(ValueError):
                rest.json_path(self.DATA, bad)


class OptionTests(SimpleTestCase):
    def test_defaults_and_bounds(self):
        out = rest.clean_options({})
        self.assertEqual(out['pagination'], 'none')
        for bad in ({'max_pages': 0}, {'max_pages': 101}, {'page_size': 5000}, {'pagination': 'graphql'},
                    {'pagination': 'cursor'}, {'pagination': 'next_link'}, {'api_key_header': 'Host'},
                    {'api_key_header': 'X Bad'}, {'params': {'a b': '1'}}, {'params': [1]}):
            with self.subTest(opts=bad), self.assertRaises(ValueError):
                rest.clean_options(bad)

    def test_credentials_never_go_in_query_parameters(self):
        for name in ('api_key', 'token', 'access_token', 'client_secret', 'password', 'auth', 'sig'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                rest.clean_options({'params': {name: 'x'}} if name != 'sig' else {'params': {'signature': 'x'}})
        self.assertEqual(rest.clean_options({'params': {'status': 'active'}})['params'], {'status': 'active'})

    def test_webhook_options(self):
        out = rest.clean_options({}, 'webhook')
        self.assertTrue(out['require_timestamp'])
        self.assertEqual(out['max_body_kb'], 1024)
        with self.assertRaises(ValueError):
            rest.clean_options({'max_body_kb': 99999}, 'webhook')


# --- REST pull ----------------------------------------------------------------------------------------

class RestFetchTests(_Base):
    BASE = 'https://api.vendor.example.com/v1/devices'

    def fetch(self, connector, routes, seen=None):
        rc = rest.RestConnector(connector)
        with mock.patch.object(ti_http, 'get_json', side_effect=routed_get_json(routes, seen)):
            return rc, rc.fetch(connector, {'keep': 1, 'cursor': 'stale'})

    def test_page_number_pagination_stops_on_a_short_page(self):
        c = make_connector(options={'pagination': 'page', 'page_size': 2, 'records_path': 'items',
                                    'params': {'status': 'active'}})
        routes = {f'{self.BASE}?status=active&page=1&per_page=2': {'items': [rec('a'), rec('b')]},
                  f'{self.BASE}?status=active&page=2&per_page=2': {'items': [rec('c')]}}
        rc, result = self.fetch(c, routes)
        self.assertEqual(len(result.records), 3)
        self.assertFalse(rc.truncated)
        self.assertNotIn('cursor', result.checkpoint)      # a REST pull never carries a cursor over
        self.assertEqual(result.checkpoint['keep'], 1)

    def test_offset_cursor_and_next_link(self):
        c = make_connector('rest-o', options={'pagination': 'offset', 'page_size': 1, 'records_path': 'r'})
        routes = {f'{self.BASE}?offset=0&limit=1': {'r': [rec('a')]}, f'{self.BASE}?offset=1&limit=1': {'r': []}}
        self.assertEqual(len(self.fetch(c, routes)[1].records), 1)
        c = make_connector('rest-c', options={'pagination': 'cursor', 'records_path': 'r', 'cursor_path': 'meta.next'})
        routes = {self.BASE: {'r': [rec('a')], 'meta': {'next': 'X1'}},
                  f'{self.BASE}?cursor=X1': {'r': [rec('b')], 'meta': {'next': None}}}
        self.assertEqual(len(self.fetch(c, routes)[1].records), 2)
        c = make_connector('rest-n', options={'pagination': 'next_link', 'records_path': 'r', 'next_link_path': 'next'})
        routes = {self.BASE: {'r': [rec('a')], 'next': '/v1/devices?page=2'},
                  'https://api.vendor.example.com/v1/devices?page=2': {'r': [rec('b')]}}
        self.assertEqual(len(self.fetch(c, routes)[1].records), 2)

    def test_next_link_to_another_host_is_refused(self):
        c = make_connector('rest-n', options={'pagination': 'next_link', 'records_path': 'r', 'next_link_path': 'next'})
        routes = {self.BASE: {'r': [rec('a')], 'next': 'https://evil.example.net/steal'}}
        with self.assertRaises(safe_http.UnsafeURLError):
            self.fetch(c, routes)

    def test_max_pages_and_max_records_truncate(self):
        c = make_connector(options={'pagination': 'page', 'page_size': 1, 'max_pages': 2, 'records_path': 'r'})
        routes = {f'{self.BASE}?page={i}&per_page=1': {'r': [rec(str(i))]} for i in range(1, 5)}
        rc, result = self.fetch(c, routes)
        self.assertTrue(rc.truncated)
        self.assertEqual(len(result.records), 2)
        c = make_connector('rest-m', options={'records_path': 'r', 'max_records': 2})
        rc, result = self.fetch(c, {self.BASE: {'r': [rec('a'), rec('b'), rec('c')]}})
        self.assertTrue(rc.truncated)
        self.assertEqual(len(result.records), 2)

    def test_private_or_off_host_endpoints_refused(self):
        for url, host in (('http://192.168.1.20/api', '192.168.1.20'), ('http://169.254.169.254/latest', '169.254.169.254'),
                          ('https://api.vendor.example.com/x', 'other.example.com')):
            c = make_connector(f'rest-{abs(hash(url)) % 10000}', base_url=url, allowed_host=host)
            with self.subTest(url=url), self.assertRaises(safe_http.UnsafeURLError):
                rest.RestConnector(c).test_url(c)

    def test_through_the_safe_client_user_agent_and_credential_header(self):
        c = make_connector(auth_mode='bearer', credential=SECRET, options={'records_path': 'r'})
        adapter, patch = fake_http({self.BASE: (200, {'Content-Type': 'application/json'}, b'{"r": [{"a": 1}]}')})
        with patch, mock.patch.object(ti_http, '_network_allowed', return_value=True):
            result = rest.RestConnector(c).fetch(c, {})
        self.assertEqual(result.records, [{'a': 1}])
        url, headers = adapter.seen[0]
        self.assertNotIn(SECRET, url)
        self.assertEqual(headers['Authorization'], f'Bearer {SECRET}')
        self.assertTrue(headers['User-Agent'].startswith('Clientst0r/'))
        self.assertNotIn('@', headers['User-Agent'])

    def test_never_calls_out_under_the_test_runner(self):
        c = make_connector()
        with self.assertRaises(ti_http.NetworkRefused):
            rest.RestConnector(c).fetch(c, {})


# --- scheduling and runs ------------------------------------------------------------------------------

class ScheduleTests(_Base):
    def setUp(self):
        super().setUp()
        self.c = make_connector(organization=self.a, enabled=True, schedule_minutes=60)

    def test_due_backoff_requests_and_rate_limit(self):
        now = timezone.now()
        self.assertTrue(schedule.is_due(self.c, now))                      # never run
        self.c.last_run_at = now - timedelta(minutes=30)
        self.assertFalse(schedule.is_due(self.c, now))
        self.c.last_run_at = now - timedelta(minutes=61)
        self.assertTrue(schedule.is_due(self.c, now))
        self.c.consecutive_failures = 2                                    # 60 x 4
        self.assertFalse(schedule.is_due(self.c, now))
        schedule.request_run(self.c, self.su)
        self.assertTrue(schedule.is_due(self.c, now))
        self.c.checkpoint['rate_limited_until'] = (now + timedelta(minutes=5)).isoformat()
        self.assertFalse(schedule.is_due(self.c, now))
        self.c.enabled = False
        self.c.checkpoint = {'run_requested': True}
        self.assertFalse(schedule.is_due(self.c, now))                     # disabled never runs
        manual = make_connector('rest-manual', enabled=True)
        manual.last_run_at = now
        self.assertFalse(schedule.is_due(manual, now + timedelta(days=30)))  # no schedule: only on request

    def test_successful_run_writes_through_the_inventory_adapter(self):
        records = [rec('PC-1', 'Agent', '1.0'), rec('PC-2', 'Agent', '2.0')]
        with mock.patch.object(rest.RestConnector, 'fetch', return_value=types.SimpleNamespace(
                records=records, failed=0, errors=[], http_status=200, checkpoint={})), \
                mock.patch.object(schedule, 'write_inventory', return_value={'created': 2}) as write:
            run = schedule.run_connector(self.c, trigger='manual')
        self.assertEqual(run.status, 'succeeded')
        self.assertEqual((run.rows_total, run.rows_created), (2, 2))
        org_id, adapter_key, items = write.call_args.args
        self.assertEqual((org_id, adapter_key), (self.a.pk, f'connector:{self.c.pk}'))
        self.assertTrue(write.call_args.kwargs['full_sync'])
        self.assertEqual(items[0]['source'], 'import')
        self.c.refresh_from_db()
        self.assertIsNotNone(self.c.last_success_at)
        self.assertEqual(self.c.consecutive_failures, 0)

    def test_failed_pull_writes_nothing_and_backs_off_with_a_redacted_error(self):
        self.c.credential = SECRET
        self.c.save()
        with mock.patch.object(rest.RestConnector, 'fetch',
                               side_effect=safe_http.DownloadError(f'HTTP 500 Authorization: Bearer {SECRET}')), \
                mock.patch.object(schedule, 'write_inventory') as write:
            run = schedule.run_connector(self.c)
        write.assert_not_called()
        self.assertEqual(run.status, 'failed')
        self.assertNotIn(SECRET, run.error)
        self.c.refresh_from_db()
        self.assertEqual(self.c.consecutive_failures, 1)
        self.assertNotIn(SECRET, self.c.last_error)
        self.assertIsNone(self.c.last_success_at)

    def test_rate_limit_holds_the_connector(self):
        with mock.patch.object(rest.RestConnector, 'fetch',
                               side_effect=safe_http.RateLimitedError('429', retry_after=120, status_code=429)):
            schedule.run_connector(self.c)
        self.c.refresh_from_db()
        self.assertIn('rate_limited_until', self.c.checkpoint)
        self.assertFalse(schedule.is_due(self.c, timezone.now() + timedelta(seconds=60)))

    def test_truncated_pull_is_incremental(self):
        def fake_fetch(rc_self, source, cp):
            rc_self.truncated = True
            return types.SimpleNamespace(records=[rec()], failed=0, errors=[], http_status=200, checkpoint={})
        with mock.patch.object(rest.RestConnector, 'fetch', fake_fetch), \
                mock.patch.object(schedule, 'write_inventory', return_value={}) as write:
            run = schedule.run_connector(self.c)
        self.assertFalse(write.call_args.kwargs['full_sync'])
        self.assertEqual(run.status, 'partial')

    def test_claim_prevents_a_second_worker(self):
        stale = ConnectorDefinition.objects.get(pk=self.c.pk)
        with mock.patch.object(rest.RestConnector, 'fetch', return_value=types.SimpleNamespace(
                records=[], failed=0, errors=[], http_status=200, checkpoint={})), \
                mock.patch.object(schedule, 'write_inventory', return_value={}):
            self.assertIsNotNone(schedule.run_connector(self.c))
            self.assertIsNone(schedule.run_connector(stale))
        self.assertEqual(ImportRun.objects.filter(connector=self.c).count(), 1)

    def test_task_idle_while_switched_off_and_runs_when_on(self):
        out = []
        with mock.patch.object(schedule, 'run_connector') as run:
            jobs.run_ti_task('ti_connectors', out.append)
            run.assert_not_called()
            self.assertIn('skipped', out[-1])
            settings_on(threat_intel_enabled=True, integration_adapters_enabled=True)
            run.return_value = types.SimpleNamespace(status='succeeded', rows_total=0)
            jobs.run_ti_task('ti_connectors', out.append)
            run.assert_called_once()
        self.assertIn('1 ran', out[-1])

    def test_unsupported_target_fails_clearly(self):
        self.c.target = 'scanner'
        self.c.save()
        run = schedule.run_connector(self.c)
        self.assertEqual(run.status, 'failed')
        self.assertIn('scanner export files', run.error)


# --- delivery -----------------------------------------------------------------------------------------

class DeliverTests(_Base):
    def run_for(self, connector, records, **kw):
        run = ImportRun.objects.create(connector=connector, kind=connector.kind)
        with mock.patch.object(schedule, 'write_inventory', return_value={'created': 1}) as write:
            summary = schedule.deliver(connector, records, run, full_sync=True, **kw)
        run.save()
        return run, summary, write

    def test_customer_connector_and_asset_match_stay_inside_the_customer(self):
        mine = Asset.objects.create(organization=self.a, name='pc-1', hostname='PC-1.corp')
        Asset.objects.create(organization=self.b, name='PC-2')            # same name at another customer
        c = make_connector(organization=self.a)
        run, _s, write = self.run_for(c, [rec('PC-1.CORP'), rec('PC-2', tenant='TE-B')])
        items = write.call_args.args[2]
        self.assertEqual(write.call_count, 1)
        self.assertEqual({i['organization_id'] for i in items}, {self.a.pk})
        by_label = {i['subject_label']: i['asset_id'] for i in items}
        self.assertEqual(by_label['PC-1.CORP'], mine.pk)
        self.assertIsNone(by_label['PC-2'])                                  # never the other customer's asset

    def test_msp_wide_rules_never_guess(self):
        c = make_connector(customer_mapping={'values': {'acme-tenant': self.a.pk}})
        run, _s, write = self.run_for(c, [rec('x', tenant='ACME-tenant'), rec('y', tenant='TE-B'),
                                          rec('z', tenant='')])
        items = write.call_args.args[2]
        self.assertEqual([i['subject_label'] for i in items], ['x'])
        self.assertEqual(run.rows_skipped, 2)
        self.assertEqual(ImportRowError.objects.filter(run=run, field='customer').count(), 2)
        c.customer_mapping = {'match_names': True}
        c.save()
        _r, _s, write = self.run_for(c, [rec('y', tenant='te-b')])
        self.assertEqual(write.call_args.args[0], self.b.pk)

    def test_bad_rows_counted_and_redacted_and_duplicates(self):
        c = make_connector(organization=self.a)
        records = [rec(product=''), rec(kind='malware'), rec('d'), rec('d'), {'device': {}, 'app': {'name': 'X'}}]
        run, _s, write = self.run_for(c, records)
        self.assertEqual(run.rows_failed, 3)
        self.assertEqual(run.rows_duplicate, 1)
        self.assertEqual(len(write.call_args.args[2]), 1)

    def test_mapping_refuses_entries_that_are_not_paths_or_specs(self):
        c = make_connector(organization=self.a, mapping={'fields': {'product': {'path': 'a', 'transform': 'x'}}})
        run, _s, write = self.run_for(c, [rec()])
        write.assert_not_called()
        self.assertEqual(run.rows_failed, 1)
        self.assertIn('119.20', ImportRowError.objects.get(run=run).message)

    def test_dry_run_writes_nothing(self):
        c = make_connector(organization=self.a)
        _r, summary, write = self.run_for(c, [rec()], dry_run=True)
        write.assert_not_called()
        self.assertTrue(summary['written'][str(self.a.pk)]['dry_run'])


class WriterAdapterTests(_Base):
    """The adapter to inventory.writer (119.5) with a stand-in writer module."""

    def fake_writer(self):
        calls = []

        @dataclass
        class Item:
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
            external_service_id: int = None
            rmm_device_id: str = ''
            mdm_device_id: str = ''
            subject_label: str = ''
            source: str = 'integration'
            observed_at: object = None
            last_sync_at: object = None
            fresh_until: object = None
            confidence: int = 70
            evidence_reference: str = ''
            source_content_type_id: int = None
            source_object_id: int = None
            source_label: str = ''

        def apply(org_id, adapter_key, items, now=None):
            calls.append((org_id, adapter_key, list(items)))
            return {'created': len(items)}
        writer = types.SimpleNamespace(Item=Item, apply=apply, fingerprint=lambda *p: hashlib.sha1(
            '|'.join(p).encode()).hexdigest()[:20])
        pkg = types.ModuleType('threat_exposure.inventory')
        pkg.writer = writer
        return calls, mock.patch.dict(sys.modules, {'threat_exposure.inventory': pkg,
                                                    'threat_exposure.inventory.writer': writer})

    def item(self, record_id):
        return {'organization_id': self.a.pk, 'kind': 'software', 'source_record_id': record_id,
                'fingerprint': 'software|vendor|agent', 'product': 'Agent', 'subject_label': record_id,
                'source': 'import'}

    def test_snapshot_passes_only_the_new_items(self):
        calls, patch = self.fake_writer()
        with patch:
            schedule.write_inventory(self.a.pk, 'connector:1', [self.item('r1')], full_sync=True)
        self.assertEqual([i.source_record_id for i in calls[0][2]], ['r1'])

    def test_incremental_carries_other_records_forward(self):
        InventoryObservation.objects.create(organization=self.a, adapter_key='connector:1', source_record_id='r0',
                                            kind='software', fingerprint='f0', product_reported='Old',
                                            subject_label='r0', is_current=True, source='import')
        InventoryObservation.objects.create(organization=self.a, adapter_key='connector:1', source_record_id='r1',
                                            kind='software', fingerprint='f1', product_reported='Agent',
                                            subject_label='r1', is_current=True, source='import')
        calls, patch = self.fake_writer()
        with patch:
            schedule.write_inventory(self.a.pk, 'connector:1', [self.item('r1')], full_sync=False)
        ids = sorted(i.source_record_id for i in calls[0][2])
        self.assertEqual(ids, ['r0', 'r1'])                     # r0 kept current, r1 replaced by the delivery
        self.assertEqual(len([i for i in calls[0][2] if i.source_record_id == 'r1']), 1)

    def test_missing_writer_is_a_clear_error(self):
        with mock.patch.dict(sys.modules, {'threat_exposure.inventory': None}):
            with self.assertRaises(schedule.ConnectorError):
                schedule.write_inventory(self.a.pk, 'connector:1', [], full_sync=True)


# --- webhook receiver ---------------------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class WebhookTests(_Base):
    MARKER = 'PAYLOAD-MARKER-7f3a'

    def setUp(self):
        super().setUp()
        cache.clear()
        settings_on(threat_intel_enabled=True, integration_adapters_enabled=True)
        self.c = make_connector('hook-a', kind='webhook', organization=self.a, options={'records_path': 'items'})
        self.token, self.secret = webhook.issue_credentials(self.c)
        self.c.enabled = True
        self.c.save()
        self.url = reverse('threat_exposure:ti_connector_hook', args=[self.token])
        self.client = Client()
        patcher = mock.patch.object(schedule, 'write_inventory', return_value={'created': 1})
        self.write = patcher.start()
        self.addCleanup(patcher.stop)

    def body(self, n=1):
        return json.dumps({'items': [rec(f'PC-{i}', product=self.MARKER) for i in range(n)]}).encode()

    def post(self, body=None, ts='now', sig=None, url=None, secret=None):
        body = self.body() if body is None else body
        headers = {}
        if ts == 'now':
            ts = int(time.time())
        if ts is not None:
            headers['HTTP_X_CST0R_TIMESTAMP'] = str(ts)
        if sig is None:
            sig = webhook.sign(secret or self.secret, body, ts)
        if sig:
            headers['HTTP_X_CST0R_SIGNATURE'] = 'sha256=' + sig
        return self.client.post(url or self.url, data=body, content_type='application/json', **headers)

    def test_signed_delivery_accepted_with_an_audit_trail_and_no_payload_kept(self):
        body = self.body(2)
        with self.assertLogs('threat_exposure.connectors.webhook', level='INFO') as logs:
            r = self.post(body)
        self.assertEqual(r.status_code, 200, r.content)
        run = ImportRun.objects.get(connector=self.c)
        self.assertEqual((run.kind, run.status, run.rows_total), ('webhook', 'succeeded', 2))
        self.assertEqual(run.file_sha256, hashlib.sha256(body).hexdigest())
        self.assertFalse(self.write.call_args.kwargs['full_sync'])           # incremental
        self.assertNotIn(self.MARKER, ' '.join(logs.output))
        self.assertNotIn(self.MARKER, run.error + run.file_name + json.dumps(run.checkpoint))
        self.c.refresh_from_db()
        self.assertEqual(self.c.webhook_received_total, 1)
        self.assertEqual(self.c.webhook_token_hash, webhook.token_hash(self.token))
        self.assertNotIn(self.token, json.dumps(ConnectorDefinition.objects.filter(pk=self.c.pk).values().first(),
                                                default=str))

    def test_bad_missing_or_unsigned_and_stale_requests_refused_and_counted(self):
        self.assertEqual(self.post(sig='00' * 32).status_code, 401)
        self.assertEqual(self.post(sig='').status_code, 401)
        self.assertEqual(self.post(secret='wrong-secret').status_code, 401)
        self.assertEqual(self.post(ts=None).status_code, 401)                       # timestamp required
        self.assertEqual(self.post(ts=int(time.time()) - 3600).status_code, 401)     # outside the window
        self.write.assert_not_called()
        self.assertFalse(ImportRun.objects.exists())
        self.c.refresh_from_db()
        self.assertEqual(self.c.webhook_refused_total, 5)
        self.assertIn('timestamp', self.c.webhook_last_refusal)

    def test_refusals_never_log_the_receiver_token(self):
        # Django's request logger writes the path of every 4xx; the path holds the token.
        with self.assertLogs('django.request', level='WARNING') as logs:
            self.assertEqual(self.post(sig='0' * 64).status_code, 401)
            self.assertEqual(self.client.get(self.url).status_code, 405)
            self.assertEqual(self.post(url=reverse('threat_exposure:ti_connector_hook', args=['nope'])).status_code, 404)
        joined = '\n'.join(logs.output)
        self.assertNotIn(self.token, joined)
        self.assertIn('[token]', joined)

    def test_signature_covers_the_timestamp(self):
        body = self.body()
        ts = int(time.time())
        sig = webhook.sign(self.secret, body, ts - 10)          # signed for another time
        self.assertEqual(self.post(body, ts=ts, sig=sig).status_code, 401)

    def test_constant_time_compare_is_used(self):
        with mock.patch('threat_exposure.connectors.webhook.hmac.compare_digest', return_value=False) as cmp:
            self.assertEqual(self.post().status_code, 401)
        cmp.assert_called()

    def test_replay_acknowledged_but_not_processed(self):
        body = self.body()
        ts = int(time.time())
        sig = webhook.sign(self.secret, body, ts)
        self.assertEqual(self.post(body, ts=ts, sig=sig).status_code, 200)
        r = self.post(body, ts=ts, sig=sig)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['duplicate'])
        self.assertEqual(ImportRun.objects.count(), 1)

    def test_processing_failure_releases_the_claim_for_a_retry(self):
        body = self.body()
        ts = int(time.time())
        sig = webhook.sign(self.secret, body, ts)
        self.write.side_effect = RuntimeError(f'boom {self.MARKER}')
        with self.assertLogs('threat_exposure.connectors.webhook', level='INFO') as logs:
            self.assertEqual(self.post(body, ts=ts, sig=sig).status_code, 500)
        self.assertNotIn(self.MARKER, ' '.join(logs.output))
        self.assertFalse(WebhookDelivery.objects.exists())
        self.write.side_effect = None
        self.assertEqual(self.post(body, ts=ts, sig=sig).status_code, 200)
        self.assertEqual(list(ImportRun.objects.order_by('pk').values_list('status', flat=True)),
                         ['failed', 'succeeded'])

    def test_size_cap_and_invalid_json(self):
        self.c.options = {'records_path': 'items', 'max_body_kb': 1}
        self.c.save()
        self.assertEqual(self.post(b'{"items": [' + b' ' * 2048 + b']}').status_code, 413)
        self.assertEqual(self.post(b'not json').status_code, 400)

    def test_rate_limited_after_authentication(self):
        with mock.patch('events.ingest_limits.allow', return_value=(False, 30)) as allow:
            r = self.post()
        self.assertEqual(r.status_code, 429)
        allow.assert_called_once()
        with mock.patch('events.ingest_limits.allow') as allow:
            self.post(sig='00' * 32)
        allow.assert_not_called()                                # unauthenticated floods use no budget

    def test_off_disabled_unknown_and_get_are_not_found(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.assertEqual(self.post(url=reverse('threat_exposure:ti_connector_hook', args=['nope'])).status_code, 404)
        self.c.enabled = False
        self.c.save()
        self.assertEqual(self.post().status_code, 404)
        self.c.enabled = True
        self.c.save()
        settings_on(integration_adapters_enabled=False)
        self.assertEqual(self.post().status_code, 404)
        settings_on(integration_adapters_enabled=True, threat_intel_enabled=False)
        self.assertEqual(self.post().status_code, 404)
        set_system(threat_exposure_enabled=False)
        self.assertEqual(self.post().status_code, 404)
        self.assertTrue(ConnectorDefinition.objects.filter(pk=self.c.pk).exists())   # data kept

    def test_rotation_invalidates_the_old_token(self):
        webhook.issue_credentials(self.c)
        self.assertEqual(self.post().status_code, 404)


# --- pages --------------------------------------------------------------------------------------------

def _no_network(*a, **k):
    raise AssertionError('outbound call during a page render')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ConnectorPageTests(_Base):
    def setUp(self):
        super().setUp()
        cache.clear()
        settings_on(threat_intel_enabled=True, integration_adapters_enabled=True)
        self.c = Client()
        self.c.force_login(self.su)
        self.conn_a = make_connector('rest-a', organization=self.a)
        self.conn_b = make_connector('rest-b', organization=self.b)
        self.msp = make_connector('rest-msp')

    def form(self, **kw):
        data = {'name': 'Vendor', 'key': 'vendor', 'kind': 'rest', 'target': 'inventory',
                'organization': self.a.pk, 'base_url': 'https://api.vendor.example.com/v1/devices',
                'auth_mode': 'bearer', 'records_path': 'items', 'pagination': 'none',
                'mapping_json': json.dumps(MAPPING), 'max_pages': 5, 'max_records': 100,
                'api_key_header': 'X-Api-Key', 'max_body_kb': 1024, 'require_timestamp': 'on'}
        data.update(kw)
        return data

    def test_switch_off_hides_the_pages(self):
        settings_on(integration_adapters_enabled=False)
        self.assertEqual(self.c.get(reverse('threat_exposure:ti_connectors_rest')).status_code, 404)
        settings_on(integration_adapters_enabled=True, threat_intel_enabled=False)
        self.assertEqual(self.c.get(reverse('threat_exposure:ti_connector_rest', args=[self.conn_a.pk])).status_code, 404)

    def test_pages_render_without_any_outbound_call(self):
        ImportRun.objects.create(connector=self.conn_a, kind='rest', status='failed', error='timeout: slow')
        with mock.patch.object(safe_http, 'download_to_file', side_effect=_no_network), \
                mock.patch.object(ti_http, 'download', side_effect=_no_network):
            self.assertContains(self.c.get(reverse('threat_exposure:ti_connectors_rest')), 'rest-a')
            r = self.c.get(reverse('threat_exposure:ti_connector_rest', args=[self.conn_a.pk]))
            self.assertContains(r, 'timeout: slow')
            self.assertContains(r, 'never')                               # never synchronized: not current
            self.assertEqual(self.c.get(reverse('threat_exposure:ti_connector_rest_new')).status_code, 200)

    def test_permission_and_customer_isolation(self):
        l1 = make_tech('ti-l1', role_key='tech_l1')
        c = Client()
        c.force_login(l1)
        self.assertEqual(c.get(reverse('threat_exposure:ti_connectors_rest')).status_code, 403)
        scoped = make_tech('ti-secadm-a', role_key='security_admin', orgs=[self.a])
        c.force_login(scoped)
        page = c.get(reverse('threat_exposure:ti_connectors_rest')).content.decode()
        self.assertIn('rest-a', page)
        self.assertNotIn('rest-b', page)
        self.assertNotIn('rest-msp', page)
        for conn in (self.conn_b, self.msp):
            self.assertEqual(c.get(reverse('threat_exposure:ti_connector_rest', args=[conn.pk])).status_code, 404)
            self.assertEqual(c.post(reverse('threat_exposure:ti_connector_rest_toggle', args=[conn.pk]),
                                    {'enabled': '1'}).status_code, 404)
        # A scoped administrator cannot create an MSP-wide or another customer's connector.
        r = c.post(reverse('threat_exposure:ti_connector_rest_new'), self.form(organization=''))
        self.assertEqual(r.status_code, 200)
        r = c.post(reverse('threat_exposure:ti_connector_rest_new'), self.form(organization=self.b.pk))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(ConnectorDefinition.objects.filter(key='vendor').exists())
        r = c.post(reverse('threat_exposure:ti_connector_rest_new'), self.form())
        self.assertEqual(r.status_code, 302)
        self.assertFalse(ConnectorDefinition.objects.get(key='vendor').enabled)     # created disabled

    def test_unsafe_endpoints_and_credential_parameters_refused(self):
        url = reverse('threat_exposure:ti_connector_rest_new')
        for kw in ({'base_url': 'http://169.254.169.254/latest'}, {'base_url': 'http://10.0.0.5/api'},
                   {'base_url': 'http://api.vendor.example.com/v1'}, {'params_json': '{"api_key": "x"}'},
                   {'records_path': 'items[?(@.x)]'}, {'mapping_json': '[1]'}):
            with self.subTest(kw=kw):
                self.assertEqual(self.c.post(url, self.form(**kw)).status_code, 200)
        self.assertFalse(ConnectorDefinition.objects.filter(key='vendor').exists())

    def test_credentials_write_only_and_never_in_the_audit_log(self):
        self.c.post(reverse('threat_exposure:ti_connector_rest_new'), self.form(new_credential=SECRET))
        conn = ConnectorDefinition.objects.get(key='vendor')
        self.assertEqual(conn.credential, SECRET)
        page = self.c.get(reverse('threat_exposure:ti_connector_rest', args=[conn.pk])).content.decode()
        self.assertNotIn(SECRET, page)
        self.assertIn('Stored (encrypted, never shown)', page)
        self.c.post(reverse('threat_exposure:ti_connector_rest', args=[conn.pk]),
                    self.form(new_credential=SECRET + 'x'))
        logs = ' '.join(str(e.extra_data) + e.description for e in AuditLog.objects.all())
        self.assertNotIn(SECRET, logs)
        self.assertIn('[replaced]', logs)

    def test_webhook_secret_shown_once(self):
        r = self.c.post(reverse('threat_exposure:ti_connector_rest_new'),
                        self.form(kind='webhook', key='hook', base_url=''))
        self.assertEqual(r.status_code, 200)
        conn = ConnectorDefinition.objects.get(key='hook')
        self.assertContains(r, conn.webhook_secret)
        self.assertEqual(r['Cache-Control'], 'no-store')
        page = self.c.get(reverse('threat_exposure:ti_connector_rest', args=[conn.pk])).content.decode()
        self.assertNotIn(conn.webhook_secret, page)
        old = conn.webhook_secret
        self.c.post(reverse('threat_exposure:ti_connector_rest_rotate', args=[conn.pk]))
        conn.refresh_from_db()
        self.assertNotEqual(conn.webhook_secret, old)
        logs = ' '.join(str(e.extra_data) + e.description for e in AuditLog.objects.all())
        self.assertNotIn(conn.webhook_secret, logs)

    def test_enable_needs_a_mapping_and_is_audited(self):
        bare = make_connector('rest-bare', organization=self.a, mapping={})
        self.c.post(reverse('threat_exposure:ti_connector_rest_toggle', args=[bare.pk]), {'enabled': '1'})
        bare.refresh_from_db()
        self.assertFalse(bare.enabled)
        self.c.post(reverse('threat_exposure:ti_connector_rest_toggle', args=[self.conn_a.pk]), {'enabled': '1'})
        self.conn_a.refresh_from_db()
        self.assertTrue(self.conn_a.enabled)
        self.assertEqual(AuditLog.objects.filter(extra_data__event='threat_intel_connector_toggled').count(), 1)

    def test_connection_test_rate_limited_and_audited(self):
        from threat_exposure.sources.connector import TestResult
        url = reverse('threat_exposure:ti_connector_rest_test', args=[self.conn_a.pk])
        with mock.patch.object(rest.RestConnector, 'test_connection',
                               return_value=TestResult(True, 'Reached api.vendor.example.com: HTTP 200', 200)) as t:
            for _i in range(12):
                self.c.post(url)
        self.assertEqual(t.call_count, 10)
        self.assertEqual(AuditLog.objects.filter(extra_data__event='threat_intel_connector_test').count(), 10)
        self.assertEqual(self.c.get(url).status_code, 405)                 # a test is a POST

    def test_run_request_only_asks_the_scheduler(self):
        self.conn_a.enabled = True
        self.conn_a.save()
        with mock.patch.object(rest.RestConnector, 'fetch', side_effect=_no_network):
            r = self.c.post(reverse('threat_exposure:ti_connector_rest_run', args=[self.conn_a.pk]))
        self.assertEqual(r.status_code, 302)
        self.conn_a.refresh_from_db()
        self.assertTrue(self.conn_a.checkpoint['run_requested'])
        self.assertFalse(ImportRun.objects.exists())
