"""118.25 Threat intelligence correlation: version matching, the statuses of
section 17 (confirmed, potentially affected, version unknown, patch status
unknown, not affected, requires verification, manual mitigated / remediated),
stale RMM data, the engine hook (deterministic, exploited-in-the-wild on an
internet-facing service raises the existing override), the switch, customer
isolation (scenario 12), the dashboard widget, file import, the asset
vulnerability copy, findings sharing the engine key and the scheduled job."""
from datetime import date, timedelta
from io import StringIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from assets.models import Asset, Vulnerability
from audit.models import AuditLog
from integrations.models import RMMConnection, RMMDevice, RMMSoftware
from psa.tests._base import TEST_MIDDLEWARE
from threat_exposure import dashboard_queries as Q
from threat_exposure import intel
from threat_exposure.inputs import build_inputs
from threat_exposure.models import (Advisory, AdvisoryMatch, ExternalService, Finding, RecalculationRequest,
                                    ThreatExposureSettings)
from threat_exposure.scoring import compute
from threat_exposure.scoring import constants as C
from threat_exposure.tests.test_foundation import _Base, make_tech


def adv(key='CVE-2026-0001', product='Exchange Server', **kw):
    kw.setdefault('title', f'Advisory {key}')
    kw.setdefault('severity', 'critical')
    return Advisory.objects.create(key=key, product=product, **kw)


def switch(on=True):
    st = ThreatExposureSettings.get()
    st.threat_intel_enabled = on
    st.save()


def statuses(org):
    return {m.match_key: m.status for m in AdvisoryMatch.objects.filter(organization=org, is_current=True)}


class VersionTests(_Base):
    def test_ranges_and_fixed_versions(self):
        va = intel.version_affected
        self.assertTrue(va('2.14.1', '>=2.0, <2.17.1', ''))
        self.assertFalse(va('2.17.1', '>=2.0, <2.17.1', ''))
        self.assertTrue(va('1.9.4', '>=2.0, <2.17.1; 1.9', ''))       # bare version: sub-versions match
        self.assertFalse(va('1.10', '1.9', ''))
        self.assertTrue(va('7.0.1', '', '7.0.2'))
        self.assertFalse(va('7.0.2', '', '7.0.2'))
        self.assertTrue(va('2.0rc1', '<2.0', ''))
        self.assertTrue(va('anything', '*', ''))
        self.assertIsNone(va('', '<3', ''))                              # no version: cannot tell
        self.assertIsNone(va('1.0', '', ''))                             # no version information
        self.assertEqual(intel.parse_version('2.0'), intel.parse_version('2.0.0'))

    def test_unreadable_ranges_rejected(self):
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            intel.validate_ranges('>=, <')
        intel.validate_ranges('>=1.0, <2; =3.1')


class CorrelationTests(_Base):
    def setUp(self):
        super().setUp()
        switch(True)

    def svc(self, org=None, **kw):
        kw.setdefault('name', 'Exchange Server')
        return ExternalService.objects.create(organization=org or self.a, **kw)

    def test_statuses(self):
        a = adv(vendor='Microsoft', affected_versions='<15.2.1544', exploited=True)
        self.svc(app_version='15.2.1118')                                  # inside, vendor not named
        Asset.objects.create(organization=self.a, name='EX1', manufacturer='Microsoft', model='Exchange Server',
                             firmware_version='15.2.1600')                 # outside, vendor confirmed
        Asset.objects.create(organization=self.a, name='EX2', manufacturer='Microsoft', model='Exchange Server')
        Asset.objects.create(organization=self.a, name='EX3', manufacturer='Contoso', model='Exchange Server',
                             firmware_version='1')                         # another vendor: no match
        intel.correlate_org(self.a)
        got = {m.inventory_label: (m.status, m.confidence) for m in a.matches.filter(organization=self.a)}
        self.assertEqual(got['Service Exchange Server'], (C.INTEL_POTENTIALLY_AFFECTED, 'medium'))
        self.assertEqual(got['Asset EX1'], (C.INTEL_NOT_AFFECTED, 'high'))
        self.assertEqual(got['Asset EX2'], (C.INTEL_VERSION_UNKNOWN, 'low'))
        self.assertNotIn('Asset EX3', got)

    def test_confirmed_and_patch_status_unknown(self):
        adv(key='ADV-1', vendor='Microsoft', product='Exchange Server', fixed_version='15.2.1544')
        adv(key='ADV-2', product='Exchange Server')                       # no version information
        Asset.objects.create(organization=self.a, name='EX1', manufacturer='Microsoft', model='Exchange Server',
                             firmware_version='15.2.1118')
        intel.correlate_org(self.a)
        rows = {m.advisory.key: m for m in AdvisoryMatch.objects.filter(organization=self.a)}
        self.assertEqual((rows['ADV-1'].status, rows['ADV-1'].confidence), (C.INTEL_CONFIRMED_AFFECTED, 'high'))
        self.assertEqual(rows['ADV-2'].status, C.INTEL_PATCH_STATUS_UNKNOWN)
        self.assertIn('version 15.2.1118', rows['ADV-1'].evidence)

    def rmm(self, org, version, synced_days=0, status='success'):
        conn = RMMConnection.objects.create(organization=org, name=f'RMM {org.pk}', provider_type='ninjaone',
                                            base_url='https://rmm.example.invalid', last_sync_status=status)
        dev = RMMDevice.objects.create(organization=org, connection=conn, external_id=f'd{org.pk}',
                                       device_name='PC-1')
        sw = RMMSoftware.objects.create(organization=org, connection=conn, device=dev, name='Chrome',
                                        vendor='Google', version=version)
        RMMSoftware.objects.filter(pk=sw.pk).update(last_synced_at=timezone.now() - timedelta(days=synced_days))
        return sw

    def test_rmm_inventory_and_stale_data(self):
        adv(key='CHR-1', vendor='Google', product='Chrome', affected_versions='<120')
        self.rmm(self.a, '119.0.1')
        self.rmm(self.b, '121.0', synced_days=30)              # stale and outside: never "not affected"
        intel.correlate_org(self.a)
        intel.correlate_org(self.b)
        self.assertEqual(list(statuses(self.a).values()), [C.INTEL_CONFIRMED_AFFECTED])
        self.assertEqual(list(statuses(self.b).values()), [C.INTEL_REQUIRES_VERIFICATION])
        stale = AdvisoryMatch.objects.get(organization=self.b)
        self.assertEqual(stale.source, 'rmm')
        RMMSoftware.objects.filter(organization=self.b).update(version='100')
        intel.correlate_org(self.b)
        # stale data inside the range is potentially affected, never confirmed
        self.assertEqual(list(statuses(self.b).values()), [C.INTEL_POTENTIALLY_AFFECTED])

    def test_disconnected_connection_is_stale(self):
        adv(key='CHR-1', vendor='Google', product='Chrome', affected_versions='<120')
        self.rmm(self.a, '119', status='failed')
        intel.correlate_org(self.a)
        m = AdvisoryMatch.objects.get(organization=self.a)
        self.assertEqual((m.status, m.source_connected), (C.INTEL_POTENTIALLY_AFFECTED, False))

    def test_manual_status_kept_until_version_changes(self):
        adv(key='ADV-1', product='Exchange Server', affected_versions='<15.3')
        s = self.svc(app_version='15.2')
        intel.correlate_org(self.a)
        m = AdvisoryMatch.objects.get(organization=self.a)
        intel.set_manual_status(m, self.su, C.INTEL_MITIGATED, 'Blocked at the proxy')
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_intel_status').exists())
        intel.correlate_org(self.a)
        m.refresh_from_db()
        self.assertEqual(m.status, C.INTEL_MITIGATED)
        ExternalService.objects.filter(pk=s.pk).update(app_version='15.2.9')
        intel.correlate_org(self.a)
        m.refresh_from_db()
        # the advisory names no vendor: a name match inside the range is only
        # potentially affected (only a deterministic vendor match confirms)
        self.assertEqual((m.status, m.manual_status), (C.INTEL_POTENTIALLY_AFFECTED, ''))
        self.assertIn('names no vendor', m.evidence)

    def test_vendor_match_confirms_and_a_name_match_alone_does_not(self):
        """Only a deterministic vendor match confirms (Phase 119 audit B7)."""
        adv(key='CVE-2026-0101', product='Exchange Server', vendor='Microsoft', affected_versions='<15.3')
        adv(key='CVE-2026-0102', product='Exchange Server', affected_versions='<15.3')
        Asset.objects.create(organization=self.a, name='EX9', manufacturer='Microsoft', model='Exchange Server',
                             firmware_version='15.2.1')
        intel.correlate_org(self.a)
        by_key = {m.advisory.key: m.status for m in AdvisoryMatch.objects.filter(organization=self.a)}
        self.assertEqual(by_key['CVE-2026-0101'], C.INTEL_CONFIRMED_AFFECTED)
        self.assertEqual(by_key['CVE-2026-0102'], C.INTEL_POTENTIALLY_AFFECTED)

    def test_manual_status_needs_reason_and_permission(self):
        from django.core.exceptions import PermissionDenied, ValidationError
        adv(product='Exchange Server', affected_versions='<15.3')
        self.svc(app_version='15.2')
        intel.correlate_org(self.a)
        m = AdvisoryMatch.objects.get(organization=self.a)
        with self.assertRaises(ValidationError):
            intel.set_manual_status(m, self.su, C.INTEL_REMEDIATED, '')
        with self.assertRaises(PermissionDenied):
            intel.set_manual_status(m, make_tech('ro', 'customer_readonly'), C.INTEL_REMEDIATED, 'x')

    def test_retired_when_inventory_goes(self):
        adv(product='Exchange Server', affected_versions='<15.3')
        s = self.svc(app_version='15.2')
        intel.correlate_org(self.a)
        ExternalService.objects.filter(pk=s.pk).update(is_archived=True)
        summary = intel.correlate_org(self.a)
        self.assertEqual(summary['retired'], 1)
        self.assertFalse(AdvisoryMatch.objects.get(organization=self.a).is_current)

    def test_customer_specific_advisory_and_isolation(self):
        adv(key='ONLY-B', product='Exchange Server', affected_versions='*', organization=self.b)
        self.svc(app_version='1')
        self.svc(org=self.b, app_version='1')
        intel.correlate_org(self.a)
        intel.correlate_org(self.b)
        self.assertFalse(AdvisoryMatch.objects.filter(organization=self.a).exists())
        self.assertTrue(AdvisoryMatch.objects.filter(organization=self.b).exists())

    def test_linked_asset_of_another_customer_is_ignored(self):
        adv(key='CHR-1', vendor='Google', product='Chrome', affected_versions='<120')
        other = Asset.objects.create(organization=self.b, name='B-PC')
        sw = self.rmm(self.a, '119')
        RMMDevice.objects.filter(pk=sw.device_id).update(linked_asset=other)
        intel.correlate_org(self.a)
        m = AdvisoryMatch.objects.get(organization=self.a)
        self.assertIsNone(m.asset_id)
        self.assertTrue(m.scope_id.startswith('rmm-device:'))


class EngineHookTests(_Base):
    def setUp(self):
        super().setUp()
        switch(True)
        # The service name carries the vendor, so the match is vendor-confirmed (a name match
        # alone would only be potentially affected; audit B7).
        self.svc = ExternalService.objects.create(organization=self.a, name='Microsoft Exchange Server',
                                                  app_version='15.2', exposure=C.EXPOSURE_INTERNET_FACING)
        adv(key='KEV-1', product='Exchange Server', vendor='Microsoft', affected_versions='<15.3', exploited=True)
        intel.correlate_org(self.a)

    def test_matches_feed_the_engine_deterministically(self):
        one, two = build_inputs(self.a), build_inputs(self.a)
        self.assertEqual(one.intel, two.intel)
        self.assertEqual(len(one.intel), 1)
        m = one.intel[0]
        self.assertEqual((m.advisory_id, m.scope_id, m.status, m.known_exploited),
                         ('KEV-1', f'service:{self.svc.pk}', C.INTEL_CONFIRMED_AFFECTED, True))
        r1 = compute(one)
        r2 = compute(two)
        self.assertEqual((r1.residual_estimate, r1.override_floor), (r2.residual_estimate, r2.override_floor))
        self.assertIn(C.OVERRIDE_KEV_INTERNET_FACING, {t.key for t in r1.overrides})

    def test_not_affected_and_internal_are_not_overrides(self):
        ExternalService.objects.filter(pk=self.svc.pk).update(exposure=C.EXPOSURE_INTERNAL)
        r = compute(build_inputs(self.a))
        self.assertNotIn(C.OVERRIDE_KEV_INTERNET_FACING, {t.key for t in r.overrides})
        ExternalService.objects.filter(pk=self.svc.pk).update(app_version='15.4',
                                                              exposure=C.EXPOSURE_INTERNET_FACING)
        intel.correlate_org(self.a)
        self.assertEqual(build_inputs(self.a).intel, ())

    def test_switch_off_feeds_nothing_and_job_idles(self):
        switch(False)
        self.assertEqual(build_inputs(self.a).intel, ())
        out = StringIO()
        call_command('threat_exposure_intel', stdout=out)
        self.assertIn('nothing to do', out.getvalue())
        self.assertEqual(Q.customer_ids(Q.QUERIES['new_advisories'], None), set())
        self.assertTrue(AdvisoryMatch.objects.filter(organization=self.a).exists())   # data kept

    def test_finding_shares_the_engine_key(self):
        m = AdvisoryMatch.objects.get(organization=self.a)
        f = intel.raise_finding(m, self.su)
        self.assertEqual((f.dedup_key, f.detection_source, f.origin), (m.engine_key, 'threat_intel', 'manual'))
        m.refresh_from_db()
        self.assertEqual(m.finding_id, f.pk)
        again = intel.raise_finding(m, self.su)
        self.assertEqual(again.pk, f.pk)
        r = compute(build_inputs(self.a))
        counted = [x for x in r.findings if x.key == m.engine_key]
        self.assertEqual(len(counted), 1)                           # counted once, not twice

    def test_scheduled_job_correlates_and_queues(self):
        Asset.objects.create(organization=self.b, name='EX', model='Exchange Server', firmware_version='15.0')
        RecalculationRequest.objects.all().delete()
        out = StringIO()
        call_command('threat_exposure_intel', stdout=out)
        self.assertTrue(AdvisoryMatch.objects.filter(organization=self.b).exists())
        self.assertTrue(RecalculationRequest.objects.filter(organization=self.b).exists())
        self.assertFalse(RecalculationRequest.objects.filter(organization=self.a).exists())   # unchanged


class DashboardWidgetTests(_Base):
    def setUp(self):
        super().setUp()
        switch(True)
        for org in (self.a, self.b):
            ExternalService.objects.create(organization=org, name='Exchange Server', app_version='15.2')

    def test_counts_new_affected_advisories(self):
        today = timezone.localdate()
        adv(key='NEW', affected_versions='<15.3', published_on=today - timedelta(days=3))
        adv(key='OLD', product='Exchange Server', affected_versions='<15.3', published_on=today - timedelta(days=90))
        intel.correlate_org(self.a)
        q = Q.QUERIES['new_advisories']
        self.assertEqual(Q.customer_ids(q, None), {self.a.pk})
        self.assertEqual(Q.customer_ids(q, {self.b.pk}), set())               # scoped to the viewer
        recs = Q.records(q, None)
        self.assertEqual([r.title.split(':')[0] for r in recs], ['NEW'])
        intel.correlate_org(self.b)
        self.assertEqual(Q.customer_ids(q, None), {self.a.pk, self.b.pk})
        m = AdvisoryMatch.objects.get(organization=self.b, advisory__key='NEW')
        intel.set_manual_status(m, self.su, C.INTEL_REMEDIATED, 'Patched')
        self.assertEqual(Q.customer_ids(q, None), {self.a.pk})
        switch(False)
        self.assertEqual(Q.customer_ids(q, None), set())


class ImportTests(_Base):
    def test_csv_import_with_bad_rows(self):
        data = ('key,product,vendor,affected_versions,severity,exploited,published,references\n'
                'CVE-1,Exchange Server,Microsoft,<15.3,critical,yes,2026-12-01,https://example.invalid/a javascript:x\n'
                ',Missing key,,,,,,\n'
                'CVE-2,Thing,,>=,high,no,,\n'
                'CVE-3,Thing,,,urgent,no,,\n').encode()
        created, updated, errors = intel.import_file('a.csv', data, self.su)
        self.assertEqual((created, updated, len(errors)), (1, 0, 3))
        a = Advisory.objects.get(key='CVE-1')
        self.assertEqual((a.exploited, a.published_on, a.references, a.source),
                         (True, date(2026, 12, 1), ['https://example.invalid/a'], 'import'))
        created, updated, _e = intel.import_file('a.csv', data, self.su)
        self.assertEqual((created, updated), (0, 1))
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_intel_import').exists())

    def test_json_import(self):
        doc = b'{"advisories": [{"key": "V-1", "product": "FortiOS", "fixed_version": "7.2.5", "exploited": true}]}'
        self.assertEqual(intel.import_file('a.json', doc, self.su)[:2], (1, 0))
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            intel.import_file('a.json', b'{"nope": 1}', self.su)

    def test_asset_vulnerabilities_copied(self):
        Vulnerability.objects.create(cve_id='CVE-2021-44228', title='Log4Shell', severity='critical',
                                     affected_pattern='Apache Log4j', fixed_version='2.17.1')
        Vulnerability.objects.create(title='No pattern', affected_pattern='')
        self.assertEqual(intel.import_vulnerabilities(), (1, 0))
        self.assertEqual(intel.import_vulnerabilities(), (0, 0))
        a = Advisory.objects.get(key='CVE-2021-44228')
        self.assertEqual((a.product, a.fixed_version, a.source), ('Apache Log4j', '2.17.1', 'assets_vulnerability'))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ViewTests(_Base):
    def setUp(self):
        super().setUp()
        switch(True)
        ExternalService.objects.create(organization=self.a, name='Exchange Server', app_version='15.2')
        ExternalService.objects.create(organization=self.b, name='Exchange Server', app_version='15.2')
        adv(affected_versions='<15.3', references=['https://example.invalid/adv'])
        intel.correlate_org(self.a)
        intel.correlate_org(self.b)

    def go(self, user):
        c = Client()
        c.force_login(user)
        return c

    def test_customer_page_and_isolation(self):
        tech = make_tech('intel-a', orgs=[self.a])
        c = self.go(tech)
        r = c.get(reverse('threat_exposure:intel_customer', args=[self.a.pk]))
        self.assertContains(r, 'CVE-2026-0001')
        self.assertContains(r, 'Potentially affected')
        self.assertEqual(c.get(reverse('threat_exposure:intel_customer', args=[self.b.pk])).status_code, 404)
        r = c.get(reverse('threat_exposure:intel_affected'))
        self.assertContains(r, 'TE-A')
        self.assertNotContains(r, 'TE-B')
        m = AdvisoryMatch.objects.get(organization=self.b)
        r = c.post(reverse('threat_exposure:intel_match_action', args=[self.b.pk, m.pk, 'status']),
                   {'status': 'remediated', 'note': 'x'})
        self.assertEqual(r.status_code, 404)

    def test_record_status_and_raise_finding(self):
        c = self.go(self.su)
        m = AdvisoryMatch.objects.get(organization=self.a)
        c.post(reverse('threat_exposure:intel_match_action', args=[self.a.pk, m.pk, 'status']),
               {'status': 'mitigated', 'note': 'WAF rule'})
        m.refresh_from_db()
        self.assertEqual(m.status, 'mitigated')
        c.post(reverse('threat_exposure:intel_match_action', args=[self.a.pk, m.pk, 'finding']))
        self.assertTrue(Finding.objects.filter(organization=self.a, detection_source='threat_intel').exists())
        r = c.post(reverse('threat_exposure:intel_correlate', args=[self.a.pk]))
        self.assertEqual(r.status_code, 302)

    def test_store_needs_install_permission(self):
        tech = make_tech('intel-store', orgs=[self.a])
        self.assertEqual(self.go(tech).get(reverse('threat_exposure:intel_advisories')).status_code, 403)
        c = self.go(self.su)
        self.assertContains(c.get(reverse('threat_exposure:intel_advisories')), 'CVE-2026-0001')
        r = c.post(reverse('threat_exposure:intel_advisory_new'), {
            'key': 'CVE-9', 'title': 'T', 'product': 'P', 'severity': 'high', 'affected_versions': '<2',
            'references_text': 'https://example.invalid/x'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Advisory.objects.get(key='CVE-9').references, ['https://example.invalid/x'])
        r = c.post(reverse('threat_exposure:intel_advisory_new'), {
            'key': 'CVE-10', 'title': 'T', 'product': 'P', 'severity': 'high', 'references_text': 'javascript:x'})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Advisory.objects.filter(key='CVE-10').exists())
        upload = SimpleUploadedFile('a.csv', b'key,product\nCVE-11,Thing\n', content_type='text/csv')
        c.post(reverse('threat_exposure:intel_advisory_import'), {'file': upload})
        self.assertTrue(Advisory.objects.filter(key='CVE-11').exists())

    def test_module_off_is_404(self):
        from threat_exposure.tests.test_foundation import set_system
        set_system(threat_exposure_enabled=False)
        c = self.go(self.su)
        self.assertEqual(c.get(reverse('threat_exposure:intel_customer', args=[self.a.pk])).status_code, 404)
        self.assertEqual(c.get(reverse('threat_exposure:intel_affected')).status_code, 404)

    def test_customer360_section_links_the_page(self):
        from threat_exposure import overview
        row = next(i for g in overview.section_nav(self.a) for i in g['items'] if i['key'] == 'intel')
        self.assertEqual(row['url'], reverse('threat_exposure:intel_customer', args=[self.a.pk]))
