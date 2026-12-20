"""119.21 RSS / Atom connector kind and stored SIEM / security vendor alerts
as connector sources; 119.23 scanner findings as correlation evidence.
Synthetic data only; the feed is answered by the fake transport (nothing is
downloaded) and stored alerts are local rows."""
import json
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from assets.models import Asset
from psa.tests._base import TEST_MIDDLEWARE
from security_alerts.models import SecurityAlert, SecurityVendorConnection, SIEMWebhookEndpoint
from threat_exposure import http as ti_http
from threat_exposure import ti_impact
from threat_exposure.catalog import resolver
from threat_exposure.connectors import alerts_source, rss_pull, schedule
from threat_exposure.models import (AdvisoryMatch, ConnectorDefinition, ImportRowError, ImportRun,
                                    InventoryObservation, NewsItem, ScannerFinding)
from threat_exposure.scoring import constants as C
from threat_exposure.tests.test_foundation import _Base
from threat_exposure.tests.test_ti_engine import advisory, obs, on
from threat_exposure.tests.test_ti_sources import fake_http, settings_on

FEED_URL = 'https://feeds.example.com/security.xml'
RSS = b"""<?xml version="1.0"?>
<rss version="2.0"><channel><title>Example security</title>
<item><title>Gateway flaw CVE-2099-0101 exploited</title><link>https://feeds.example.com/a?utm_source=x</link>
<guid>item-a</guid><pubDate>Fri, 18 Dec 2026 10:00:00 GMT</pubDate>
<description>&lt;script&gt;alert(1)&lt;/script&gt;Attackers exploit a gateway.</description><category>Exploits</category></item>
<item><title>Second item</title><link>https://feeds.example.com/b</link><guid>item-b</guid></item>
<item><title>No link</title></item>
</channel></rss>"""
XML = {'Content-Type': 'application/rss+xml'}


def rss_connector(key='rss-a', **kw):
    kw.setdefault('name', key)
    kw.setdefault('target', 'news')
    kw.setdefault('allowed_host', 'feeds.example.com')
    return ConnectorDefinition.objects.create(key=key, kind='rss', base_url=FEED_URL, enabled=True, **kw)


class RssConnectorTests(_Base):
    def setUp(self):
        super().setUp()
        self.net = mock.patch.object(ti_http, '_network_allowed', return_value=True)
        self.net.start()
        self.addCleanup(self.net.stop)

    def pull(self, c, routes):
        adapter, patch = fake_http(routes)
        with patch:
            run = schedule.run_connector(c)
        c.refresh_from_db()
        return run, adapter

    def test_feed_items_reach_the_news_store_through_the_default_mapping(self):
        c = rss_connector()
        run, adapter = self.pull(c, {FEED_URL: (200, dict(XML, ETag='"e1"'), RSS)})
        self.assertEqual(run.status, 'partial', run.error)        # the item without a link is skipped
        self.assertEqual((run.kind, run.rows_total, run.rows_created), ('rss', 2, 2))
        item = NewsItem.objects.get(guid='item-a')
        self.assertNotIn('script', item.summary)
        self.assertIn('CVE-2099-0101', item.cve_ids)
        self.assertEqual(c.checkpoint['http'][FEED_URL]['etag'], '"e1"')
        # The next pull is conditional: 304 stores nothing and succeeds.
        c.last_run_at = None
        c.save()
        run, adapter = self.pull(c, {FEED_URL: (304, {}, b'')})
        self.assertEqual(adapter.seen[0][1].get('If-None-Match'), '"e1"')
        self.assertEqual((run.status, run.rows_total), ('succeeded', 0))
        self.assertTrue(run.checkpoint['not_modified'])

    def test_host_targets_and_hostile_feeds(self):
        c = rss_connector(allowed_host='other.example.com')
        run, adapter = self.pull(c, {FEED_URL: (200, XML, RSS)})
        self.assertEqual(run.status, 'failed')
        self.assertIn('allowed host', run.error)
        self.assertEqual(adapter.seen, [])
        inv = rss_connector('rss-inv', target='inventory')
        run, _a = self.pull(inv, {FEED_URL: (200, XML, RSS)})
        self.assertEqual(run.status, 'failed')
        self.assertIn('never customer inventory', run.error)
        bomb = rss_connector('rss-bomb')
        body = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><rss><channel><item><title>&a;</title>' \
               b'</item></channel></rss>'
        run, _a = self.pull(bomb, {FEED_URL: (200, XML, body)})
        self.assertEqual(run.status, 'failed')
        self.assertFalse(NewsItem.objects.exists())

    def test_options_and_max_items(self):
        self.assertEqual(rss_pull.clean_options({}), {'max_items': 500, 'rate_limit_per_minute': 30})
        for bad in ({'max_items': 0}, {'max_items': 5000}, {'rate_limit_per_minute': 'x'}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                rss_pull.clean_options(bad)
        c = rss_connector(options={'max_items': 1})
        run, _a = self.pull(c, {FEED_URL: (200, XML, RSS)})
        self.assertEqual(run.rows_total, 1)
        self.assertTrue(schedule.is_due(rss_connector('rss-due', schedule_minutes=60)))
        self.assertFalse(schedule.is_due(rss_connector('rss-manual')))     # manual only


def siem(org, name='SIEM-1', client=None):
    return SIEMWebhookEndpoint.objects.create(organization=org, client_org=client, name=name,
                                              token_hash=f'{name}-hash'.ljust(64, '0')[:64], expected_format='cef')


def cef_alert(endpoint, host, *, product='FortiGate', version='7.2.5', client=None, n=1):
    return SecurityAlert.objects.create(
        siem_endpoint=endpoint, organization=endpoint.organization, client_org=client, external_id=f'{host}-{n}',
        severity='high', title=f'Blocked intrusion {n}', asset_hint=host,
        raw_payload={'vendor': 'Fortinet', 'product': product, 'product_version': version, 'signature_id': '1'})


class AlertsConnectorTests(_Base):
    def alerts_connector(self, key='alerts-a', **kw):
        kw.setdefault('name', key)
        kw.setdefault('target', 'inventory')
        kw.setdefault('enabled', True)
        return ConnectorDefinition.objects.create(key=key, kind='alerts', **kw)

    def test_stored_cef_alerts_become_inventory_per_customer(self):
        fw = Asset.objects.create(organization=self.a, name='fw-a', hostname='fw-a.example.test')
        ep = siem(self.a)
        cef_alert(ep, 'fw-a.example.test', client=self.a, n=1)
        cef_alert(ep, 'fw-a.example.test', client=self.a, n=2)              # same device: one fact
        cef_alert(ep, 'fw-b.example.test', client=self.b, n=3)
        cef_alert(ep, 'nobody.example.test', client=None, n=4)              # no customer: never guessed
        c = self.alerts_connector(options={'siem_endpoints': [ep.pk]})
        run = schedule.run_connector(c)
        self.assertEqual(run.status, 'partial', run.error)
        self.assertEqual(run.rows_total, 4)
        rows = InventoryObservation.objects.filter(adapter_key=f'connector:{c.pk}', is_current=True)
        self.assertEqual({(r.organization_id, r.product_reported, r.version_reported) for r in rows},
                         {(self.a.pk, 'FortiGate', '7.2.5'), (self.b.pk, 'FortiGate', '7.2.5')})
        self.assertEqual(rows.get(organization=self.a).asset_id, fw.pk)
        self.assertTrue(ImportRowError.objects.filter(run=run, field='customer').exists())
        c.refresh_from_db()
        last = SecurityAlert.objects.order_by('-pk').first().pk
        self.assertEqual(c.checkpoint['after_alert_id'], last)
        # Incremental: the next run reads only new alerts and carries the earlier facts forward.
        cef_alert(ep, 'fw-a.example.test', client=self.a, version='7.2.6', n=5)
        c.last_run_at = None
        c.save()
        run = schedule.run_connector(c)
        self.assertEqual(run.rows_total, 1)
        current = InventoryObservation.objects.filter(adapter_key=f'connector:{c.pk}', is_current=True)
        self.assertEqual(set(current.values_list('organization_id', 'version_reported')),
                         {(self.a.pk, '7.2.6'), (self.b.pk, '7.2.5')})

    def test_customer_connector_reads_only_its_customer(self):
        ep = siem(self.a)
        cef_alert(ep, 'fw-a', client=self.a, n=1)
        cef_alert(ep, 'fw-b', client=self.b, n=2)
        c = self.alerts_connector('alerts-cust', organization=self.a, options={'siem_endpoints': [ep.pk]})
        run = schedule.run_connector(c)
        self.assertEqual(run.rows_total, 1)
        self.assertEqual(set(InventoryObservation.objects.filter(adapter_key=f'connector:{c.pk}')
                             .values_list('organization_id', flat=True)), {self.a.pk})

    def test_vendor_connection_alerts_and_dry_run(self):
        conn = SecurityVendorConnection.objects.create(organization=self.a, client_org=self.a, name='S1',
                                                       provider='sentinelone', category='edr')
        SecurityAlert.objects.create(connection=conn, organization=self.a, external_id='x1', title='Threat',
                                     asset_hint='pc-1')
        c = self.alerts_connector(options={'vendor_connections': [conn.pk]})
        run = schedule.run_connector(c, dry_run=True)
        self.assertEqual(run.status, 'succeeded', run.error)
        self.assertFalse(InventoryObservation.objects.filter(adapter_key=f'connector:{c.pk}').exists())
        c.refresh_from_db()
        self.assertNotIn('after_alert_id', c.checkpoint)                    # a dry run never moves the checkpoint
        rec = alerts_source.to_record(SecurityAlert.objects.get())
        self.assertEqual((rec['kind'], rec['product'], rec['vendor']), ('protection', 'SentinelOne Singularity',
                                                                         'SentinelOne'))

    def test_options_targets_and_isolation(self):
        ep_a, ep_b = siem(self.a, 'A', client=self.a), siem(self.b, 'B', client=self.b)
        with self.assertRaisesMessage(ValueError, 'at least one'):
            alerts_source.clean_options({})
        with self.assertRaisesMessage(ValueError, 'No SIEM receiver'):
            alerts_source.clean_options({'siem_endpoints': [999999]})
        with self.assertRaisesMessage(ValueError, 'another customer'):
            alerts_source.clean_options({'siem_endpoints': [ep_b.pk]}, self.a.pk)
        self.assertEqual(alerts_source.clean_options({'siem_endpoints': f'{ep_a.pk}, {ep_a.pk}'}, self.a.pk)
                         ['siem_endpoints'], [ep_a.pk])
        for bad in ({'siem_endpoints': ['x']}, {'siem_endpoints': [1], 'max_records': 0}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                alerts_source.clean_options(bad, check_exists=False)
        news = self.alerts_connector('alerts-news', target='news', options={'siem_endpoints': [ep_a.pk]})
        run = schedule.run_connector(news)
        self.assertEqual(run.status, 'failed')
        self.assertIn('inventory only', run.error)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ConnectorKindPageTests(_Base):
    def setUp(self):
        super().setUp()
        cache.clear()
        settings_on(threat_intel_enabled=True, integration_adapters_enabled=True)
        self.c = Client()
        self.c.force_login(self.su)

    def test_add_rss_and_alerts_connectors(self):
        url = reverse('threat_exposure:ti_connector_rest_new')
        base = {'auth_mode': 'none', 'max_items': 100, 'max_pages': 5, 'max_records': 100, 'page_size': 100,
                'api_key_header': 'X-Api-Key', 'max_body_kb': 1024, 'pagination': 'none'}
        r = self.c.post(url, dict(base, name='Feed', key='feed', kind='rss', target='news', base_url=FEED_URL))
        self.assertEqual(r.status_code, 302, r.content[:2000])
        feed = ConnectorDefinition.objects.get(key='feed')
        self.assertEqual((feed.allowed_host, feed.enabled, feed.options['max_items']),
                         ('feeds.example.com', False, 100))
        r = self.c.post(reverse('threat_exposure:ti_connector_rest_toggle', args=[feed.pk]), {'enabled': '1'})
        feed.refresh_from_db()
        self.assertTrue(feed.enabled)                       # default news mapping: ready to enable
        r = self.c.post(url, dict(base, name='Bad', key='bad', kind='rss', target='inventory', base_url=FEED_URL))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(ConnectorDefinition.objects.filter(key='bad').exists())
        ep = siem(self.a, client=self.a)
        r = self.c.post(url, dict(base, name='Alerts', key='alerts', kind='alerts', target='inventory',
                                  siem_endpoints=str(ep.pk)))
        self.assertEqual(r.status_code, 302, r.content[:2000])
        alerts = ConnectorDefinition.objects.get(key='alerts')
        self.assertEqual(alerts.options['siem_endpoints'], [ep.pk])
        page = self.c.get(reverse('threat_exposure:ti_connector_rest', args=[alerts.pk]))
        self.assertContains(page, 'nothing is fetched')
        self.assertNotContains(page, 'Rotate token')
        r = self.c.post(url, dict(base, name='Alerts2', key='alerts2', kind='alerts', target='news',
                                  siem_endpoints=str(ep.pk)))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(ConnectorDefinition.objects.filter(key='alerts2').exists())


class ScannerEvidenceTests(_Base):
    def setUp(self):
        super().setUp()
        on()
        resolver.invalidate()

    def finding(self, org, host, cves, *, asset=None, seen_days=1, state='open', check='nessus:1'):
        now = timezone.now()
        return ScannerFinding.objects.create(
            organization=org, source_key='scan-1', scanner='nessus', asset=asset, host=host, check_id=check,
            title='Gateway flaw', severity='critical', cve_ids=cves, state=state,
            first_seen_at=now - timedelta(days=seen_days), last_seen_at=now - timedelta(days=seen_days),
            solution='Upgrade to 4.2.1')

    def test_finding_creates_a_potentially_affected_match(self):
        advisory('CVE-2099-0201', product_text='Gateway', vendor='Examplesoft', ranges=['<4.2.1'])
        srv = Asset.objects.create(organization=self.a, name='gw-1')
        self.finding(self.a, 'gw-1', ['CVE-2099-0201'], asset=srv)
        self.finding(self.b, 'gw-9', ['CVE-2099-0201'], seen_days=90)          # stale, other customer
        self.finding(self.a, 'gw-2', ['CVE-2099-0201'], state='resolved', check='nessus:2')
        ti_impact.correlate_customer(self.a)
        m = AdvisoryMatch.objects.get(organization=self.a, is_current=True, match_basis='scanner')
        self.assertEqual((m.status, m.confidence, m.evidence_state, m.asset_id),
                         (C.INTEL_POTENTIALLY_AFFECTED, 'medium', 'sufficient', srv.pk))
        text = ' '.join(x['text'] for x in m.explanation)
        self.assertIn('Vulnerability scanner (nessus) reported "Gateway flaw"', text)
        self.assertIn('not a confirmation', text)
        self.assertFalse(AdvisoryMatch.objects.filter(organization=self.a, inventory_label__startswith='gw-2').exists())
        ti_impact.correlate_customer(self.b)
        stale = AdvisoryMatch.objects.get(organization=self.b, match_basis='scanner')
        self.assertEqual((stale.status, stale.evidence_state), (C.INTEL_REQUIRES_VERIFICATION, 'stale'))
        self.assertIn(self.a.pk, ti_impact.candidate_customer_ids([m.threat_id]))
        # Resolved: the evidence goes away and the match is retired.
        ScannerFinding.objects.filter(organization=self.a).update(state='resolved')
        ti_impact.correlate_customer(self.a)
        m.refresh_from_db()
        self.assertFalse(m.is_current)

    def test_finding_adds_evidence_to_the_inventory_match_of_the_asset(self):
        advisory('CVE-2026-2001', 'Google Chrome', ranges=[{'introduced': '0', 'fixed': '120.0.6099.71'}])
        pc = Asset.objects.create(organization=self.a, name='pc-1')
        obs(self.a, 'Google Chrome', version='', asset=pc)                       # version unknown
        self.finding(self.a, 'pc-1', ['CVE-2026-2001'], asset=pc)
        ti_impact.correlate_customer(self.a)
        rows = AdvisoryMatch.objects.filter(organization=self.a, is_current=True)
        self.assertEqual(rows.count(), 1)                                         # no second match for the asset
        m = rows.get()
        self.assertEqual((m.status, m.match_basis), (C.INTEL_POTENTIALLY_AFFECTED, 'exact'))
        self.assertIn('Vulnerability scanner', ' '.join(x['text'] for x in m.explanation))
