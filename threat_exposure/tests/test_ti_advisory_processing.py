"""119.9 advisory processing: the ingest API (idempotent per source record),
multi-CVE advisories, a no-CVE advisory merged once a CVE is assigned, alias
dedup across sources, source precedence and provenance, material versus
non-material revisions, rejected and withdrawn threats (matches withdrawn,
manual statuses kept, nothing deleted), a batch failing mid-feed (earlier
batches committed, the run resumable), bounded queries per batch, the
material-change hook and the re-exports of the 118.25 module."""
from unittest import mock

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from threat_exposure import intel
from threat_exposure.feeds.base import FeedRecord
from threat_exposure.intel import merge, revisions, store
from threat_exposure.models import (Advisory, AdvisoryAffected, AdvisoryMatch, AdvisoryRevision, ExternalService,
                                    IntelSource, NewsItem, Threat, ThreatExposureSettings, ThreatTriage)
from threat_exposure.scoring import constants as C
from threat_exposure.tests.test_foundation import _Base
from threat_exposure.vocab import INTEL_WITHDRAWN


def src(key, kind='vuln_catalog', priority=100):
    return IntelSource.objects.create(key=key, label=key.upper(), kind=kind, priority=priority,
                                      url=f'https://{key}.example.invalid/feed')


def rec(sid, **payload):
    return FeedRecord(kind='advisory', source_record_id=sid, payload=payload,
                      raw_ref=f'https://feeds.example.invalid/{sid}')


def signal(cve, **payload):
    return FeedRecord(kind='threat_signal', source_record_id=cve, payload=dict(payload, cve=cve))


def log4j(**over):
    p = dict(cve_ids=['CVE-2026-1000'], title='Widget remote code execution', description='A flaw in Widget.',
             cvss_score='9.8', cvss_version='3.1', references=['https://a.example.invalid/1',
                                                                'https://b.example.invalid/2'],
             affected=[{'vendor': 'Acme', 'product': 'Widget',
                        'version_ranges': [{'scheme': 'semver', 'introduced': '2.0', 'fixed': '2.17.1'}]}])
    p.update(over)
    return p


class IngestBase(_Base):
    def setUp(self):
        super().setUp()
        self.nvd = src('nvd')
        self.vendor = src('acme-psirt', kind='vendor')
        self.osv = src('osv', kind='ecosystem')
        self.kev = src('cisa-kev', kind='exploitation')
        self.epss = src('epss', kind='scoring')

    def threat(self, key='CVE-2026-1000'):
        return Threat.objects.get(canonical_key=key)


class IdempotencyTests(IngestBase):
    def test_replaying_a_feed_changes_only_last_seen(self):
        first = intel.ingest(self.nvd, [rec('CVE-2026-1000', **log4j()), rec('CVE-2026-1001', **log4j(
            cve_ids=['CVE-2026-1001']))])
        self.assertTrue(first.ok)
        self.assertEqual((first.new, first.updated, first.unchanged), (2, 0, 0))
        self.assertEqual(first.as_counts()['records_new'], 2)
        adv = Advisory.objects.get(intel_source=self.nvd, source_advisory_id='CVE-2026-1000')
        self.assertEqual((adv.key, adv.threat.canonical_key, adv.source), ('CVE-2026-1000', 'CVE-2026-1000', 'feed'))
        self.assertEqual(adv.affected_versions, '>=2.0, <2.17.1')   # 118.25 correlation keeps working
        self.assertEqual(adv.fixed_version, '2.17.1')
        self.assertEqual(adv.severity, 'critical')                   # band of CVSS 9.8
        self.assertEqual(AdvisoryAffected.objects.filter(advisory=adv).count(), 1)
        seen = adv.last_seen_at
        later = timezone.now() + timezone.timedelta(hours=1)
        again = intel.ingest(self.nvd, [rec('CVE-2026-1000', **log4j()), rec('CVE-2026-1001', **log4j(
            cve_ids=['CVE-2026-1001']))], now=later)
        self.assertEqual((again.new, again.updated, again.revised, again.unchanged), (0, 0, 0, 2))
        self.assertEqual(again.changed_threat_ids, set())
        self.assertEqual(Advisory.objects.filter(intel_source=self.nvd).count(), 2)
        self.assertEqual(AdvisoryAffected.objects.filter(advisory=adv).count(), 1)
        self.assertFalse(AdvisoryRevision.objects.exists())
        adv.refresh_from_db()
        self.assertGreater(adv.last_seen_at, seen)

    def test_duplicates_in_one_feed_and_bad_records(self):
        res = intel.ingest(self.nvd, [rec('CVE-2026-1000', **log4j(title='old')),
                                      rec('CVE-2026-1000', **log4j(title='new')),
                                      rec('CVE-2026-1002', cve_ids=['CVE-2026-1002'], cvss_score='eleven'),
                                      FeedRecord(kind='news', source_record_id='n1')])
        self.assertEqual((res.new, res.failed, res.skipped, res.records_in, res.committed), (1, 1, 1, 4, 4))
        self.assertIn('cvss_score', res.errors[0])
        self.assertEqual(Advisory.objects.get(source_advisory_id='CVE-2026-1000').title, 'new')


class MultiCveTests(IngestBase):
    def test_one_advisory_links_every_cve_threat(self):
        res = intel.ingest(self.vendor, [rec('ACME-SA-2026-01', cve_ids=['CVE-2026-2001', 'cve-2026-2002'],
                                             title='Acme roll-up', severity='high',
                                             affected=[{'vendor': 'Acme', 'product': 'Widget',
                                                        'fixed_versions': ['3.1']},
                                                       {'vendor': 'Acme', 'product': 'Gadget',
                                                        'fixed_versions': ['7.4']}])])
        adv = Advisory.objects.get(source_advisory_id='ACME-SA-2026-01')
        self.assertEqual(adv.cve_ids, ['CVE-2026-2001', 'CVE-2026-2002'])
        self.assertEqual(adv.threat.canonical_key, 'CVE-2026-2001')
        self.assertEqual({t.canonical_key for t in adv.threats.all()}, {'CVE-2026-2001', 'CVE-2026-2002'})
        self.assertEqual(adv.affected_products.count(), 2)          # one advisory, many products
        for key in ('CVE-2026-2001', 'CVE-2026-2002'):
            t = self.threat(key)
            self.assertEqual(t.severity, 'high')
            self.assertTrue(t.patch_available)
            self.assertEqual(t.provenance['affected']['source'], 'acme-psirt')
            self.assertIn(t.pk, res.changed_threat_ids)
        # A second source for one of the CVEs joins that threat (several advisories per CVE).
        intel.ingest(self.nvd, [rec('CVE-2026-2002', cve_ids=['CVE-2026-2002'], cvss_score='5.0')])
        t2 = self.threat('CVE-2026-2002')
        self.assertEqual(set(t2.linked_advisories.values_list('source_advisory_id', flat=True)),
                         {'ACME-SA-2026-01', 'CVE-2026-2002'})
        self.assertEqual((t2.severity, t2.provenance['severity']['source']), ('medium', 'nvd'))

    def test_a_corrected_cve_list_moves_the_links(self):
        intel.ingest(self.vendor, [rec('ACME-SA-2', cve_ids=['CVE-2026-2101', 'CVE-2026-2102'], severity='low')])
        res = intel.ingest(self.vendor, [rec('ACME-SA-2', cve_ids=['CVE-2026-2101'], severity='low')])
        adv = Advisory.objects.get(source_advisory_id='ACME-SA-2')
        self.assertEqual([t.canonical_key for t in adv.threats.all()], ['CVE-2026-2101'])
        self.assertEqual(adv.revisions.get().changes['cve_ids'], [['CVE-2026-2101', 'CVE-2026-2102'],
                                                                  ['CVE-2026-2101']])
        self.assertIn(self.threat('CVE-2026-2102').pk, res.changed_threat_ids)
        self.assertTrue(Threat.objects.filter(canonical_key='CVE-2026-2102').exists())   # kept, never deleted


class CveAssignmentTests(IngestBase):
    def test_no_cve_threat_is_renamed_when_its_cve_is_new(self):
        intel.ingest(self.vendor, [rec('ACME-SA-3', title='Zero day', severity='critical')])
        adv = Advisory.objects.get(source_advisory_id='ACME-SA-3')
        ti = adv.threat
        self.assertTrue(ti.canonical_key.startswith('TI-'))
        res = intel.ingest(self.vendor, [rec('ACME-SA-3', title='Zero day', severity='critical',
                                             cve_ids=['CVE-2026-3000'])])
        ti.refresh_from_db()
        self.assertEqual(ti.canonical_key, 'CVE-2026-3000')
        self.assertEqual(Advisory.objects.get(pk=adv.pk).threat_id, ti.pk)
        self.assertIn(ti.pk, res.changed_threat_ids)
        self.assertEqual(len(res.merged_threats), 1)

    def test_no_cve_threat_merges_into_the_cve_threat_keeping_manual_work(self):
        intel.ingest(self.nvd, [rec('CVE-2026-3100', **log4j(cve_ids=['CVE-2026-3100']))])
        cve_threat = self.threat('CVE-2026-3100')
        intel.ingest(self.vendor, [rec('ACME-SA-4', title='Widget flaw', severity='high')])
        vendor_adv = Advisory.objects.get(source_advisory_id='ACME-SA-4')
        ti = vendor_adv.threat
        nvd_adv = Advisory.objects.get(source_advisory_id='CVE-2026-3100')

        def match(org, threat, advisory, key, **kw):
            return AdvisoryMatch.objects.create(organization=org, advisory=advisory, threat=threat, match_key=key,
                                                inventory_kind='service', inventory_label='Svc',
                                                computed_status=C.INTEL_POTENTIALLY_AFFECTED,
                                                status=kw.pop('status', C.INTEL_POTENTIALLY_AFFECTED), **kw)
        twin_target = match(self.a, cve_threat, nvd_adv, 'service:1:app')
        twin_src = match(self.a, ti, vendor_adv, 'service:1:app', manual_status=C.INTEL_MITIGATED,
                         status=C.INTEL_MITIGATED, manual_note='WAF rule', manual_by=self.su)
        lone = match(self.a, ti, vendor_adv, 'service:2:app')
        other_customer = match(self.b, cve_threat, nvd_adv, 'service:1:app')
        triage = ThreatTriage.objects.create(threat=ti, action='follow', user=self.su)
        news = NewsItem.objects.create(source=self.vendor, guid='g1', url='https://n.example.invalid/1',
                                       headline='Widget zero day', threat=ti)

        res = intel.ingest(self.vendor, [rec('ACME-SA-4', title='Widget flaw', severity='high',
                                             cve_ids=['CVE-2026-3100'])])
        ti.refresh_from_db()
        self.assertEqual(ti.merged_into_id, cve_threat.pk)          # kept, pointing at the CVE threat
        self.assertEqual(Advisory.objects.get(pk=vendor_adv.pk).threat_id, cve_threat.pk)
        self.assertEqual(set(cve_threat.linked_advisories.values_list('pk', flat=True)), {vendor_adv.pk, nvd_adv.pk})
        twin_target.refresh_from_db()
        self.assertEqual((twin_target.manual_status, twin_target.manual_note, twin_target.status),
                         (C.INTEL_MITIGATED, 'WAF rule', C.INTEL_MITIGATED))
        twin_src.refresh_from_db()
        self.assertEqual((twin_src.threat_id, twin_src.is_current, twin_src.manual_note), (ti.pk, False, 'WAF rule'))
        lone.refresh_from_db()
        self.assertEqual(lone.threat_id, cve_threat.pk)
        other_customer.refresh_from_db()
        self.assertEqual(other_customer.manual_status, '')          # another customer's match is untouched
        self.assertEqual(ThreatTriage.objects.get(pk=triage.pk).threat_id, cve_threat.pk)
        self.assertEqual(NewsItem.objects.get(pk=news.pk).threat_id, cve_threat.pk)
        self.assertEqual(AdvisoryMatch.objects.count(), 4)           # nothing deleted
        self.assertIn(cve_threat.pk, res.changed_threat_ids)
        cve_threat.refresh_from_db()
        self.assertEqual(cve_threat.provenance['affected']['source'], 'nvd')

    def test_alias_dedup_across_sources(self):
        intel.ingest(self.osv, [rec('GHSA-aaaa-bbbb-cccc', title='Package flaw', severity='medium')])
        intel.ingest(src('ghsa', kind='ecosystem'), [rec('OSV-2026-1', aliases=['GHSA-aaaa-bbbb-cccc'],
                                                         title='Package flaw (mirror)', severity='medium')])
        threats = set(Advisory.objects.values_list('threat_id', flat=True))
        self.assertEqual(len(threats), 1)
        t = Threat.objects.get(pk=threats.pop())
        self.assertIn('GHSA-aaaa-bbbb-cccc', t.aliases)
        self.assertEqual(len(t.provenance['sources']), 2)


class PrecedenceTests(IngestBase):
    def test_nvd_cvss_default_vendor_versions_and_provenance(self):
        intel.ingest(self.osv, [rec('GHSA-1', cve_ids=['CVE-2026-4000'], severity='medium',
                                    affected=[{'product': 'widget', 'fixed_versions': ['1.9']}])])
        intel.ingest(self.vendor, [rec('ACME-SA-5', cve_ids=['CVE-2026-4000'], severity='high', cvss_score='8.1',
                                       title='Acme Widget flaw',
                                       affected=[{'vendor': 'Acme', 'product': 'Widget', 'fixed_versions': ['2.0']}])])
        intel.ingest(self.nvd, [rec('CVE-2026-4000', cve_ids=['CVE-2026-4000'], cvss_score='9.8',
                                    cvss_version='3.1', title='CVE-2026-4000 Widget')])
        t = self.threat('CVE-2026-4000')
        self.assertEqual((t.severity, str(t.cvss_score), t.cvss_version), ('critical', '9.8', '3.1'))
        self.assertEqual(t.provenance['severity']['source'], 'nvd')
        alt = {a['source']: a['value'] for a in t.provenance['alternatives']['severity']}
        self.assertEqual(alt['acme-psirt'], 'high')                  # the vendor's value shown alongside
        self.assertEqual(t.provenance['affected']['source'], 'acme-psirt')   # vendor beats the aggregator
        self.assertEqual(t.provenance['affected']['value'], ['2.0'])
        self.assertEqual(t.title, 'CVE-2026-4000 Widget')
        self.assertTrue(t.patch_available)
        self.assertEqual(t.provenance['patch_available']['source'], 'acme-psirt')
        self.assertEqual(set(t.provenance['sources']), {'nvd', 'acme-psirt', 'osv'})

    def test_known_exploited_raised_by_any_lowered_only_by_its_source(self):
        intel.ingest(self.nvd, [rec('CVE-2026-4100', cve_ids=['CVE-2026-4100'], cvss_score='7.5')])
        res = intel.ingest(self.kev, [signal('CVE-2026-4100', kev_listed=True, kev_date_added='2026-12-01',
                                             kev_due_date='2026-12-22', kev_ransomware='known')])
        t = self.threat('CVE-2026-4100')
        self.assertIn(t.pk, res.changed_threat_ids)
        self.assertTrue(t.kev_listed)
        self.assertEqual((str(t.kev_due_date), t.kev_ransomware, t.exploitation_status),
                         ('2026-12-22', 'known', 'active'))
        self.assertEqual(t.provenance['kev']['source'], 'cisa-kev')
        # Another source saying "not listed" never lowers it.
        intel.ingest(self.vendor, [rec('ACME-SA-6', cve_ids=['CVE-2026-4100'], kev_listed=False, severity='high')])
        t.refresh_from_db()
        self.assertTrue(t.kev_listed)
        # The vendor raising it too, then KEV lowering its own: still listed by the vendor.
        intel.ingest(self.vendor, [rec('ACME-SA-6', cve_ids=['CVE-2026-4100'], kev_listed=True, severity='high')])
        intel.ingest(self.kev, [signal('CVE-2026-4100', kev_listed=False)])
        t.refresh_from_db()
        self.assertTrue(t.kev_listed)
        self.assertEqual(t.provenance['kev']['source'], 'acme-psirt')
        intel.ingest(self.vendor, [rec('ACME-SA-6', cve_ids=['CVE-2026-4100'], kev_listed=False, severity='high')])
        t.refresh_from_db()
        self.assertFalse(t.kev_listed)
        self.assertEqual(Advisory.objects.get(intel_source=self.kev).revisions.count(), 1)  # exploited is material

    def test_epss_signal_for_an_unknown_cve_is_skipped(self):
        res = intel.ingest(self.epss, [signal('CVE-2026-4200', epss_probability=0.42, epss_percentile=0.9,
                                              epss_date='2026-12-11')])
        self.assertEqual((res.skipped, res.new), (1, 0))
        self.assertFalse(Threat.objects.filter(canonical_key='CVE-2026-4200').exists())
        intel.ingest(self.nvd, [rec('CVE-2026-4200', cve_ids=['CVE-2026-4200'], cvss_score='5.3')])
        res = intel.ingest(self.epss, [signal('CVE-2026-4200', epss_probability=0.42, epss_percentile=0.9,
                                              epss_date='2026-12-11')])
        t = self.threat('CVE-2026-4200')
        self.assertEqual((t.epss_probability, str(t.epss_date)), (0.42, '2026-12-11'))
        self.assertEqual(t.provenance['epss']['source'], 'epss')
        self.assertNotIn(t.pk, res.changed_threat_ids)               # EPSS alone is not a material change


class RevisionTests(IngestBase):
    def test_material_and_non_material_changes(self):
        intel.ingest(self.nvd, [rec('CVE-2026-1000', **log4j())])
        adv = Advisory.objects.get(source_advisory_id='CVE-2026-1000')
        t = adv.threat
        # Reordered references and re-wrapped text: nothing but last seen.
        res = intel.ingest(self.nvd, [rec('CVE-2026-1000', **log4j(
            references=['https://b.example.invalid/2', 'https://a.example.invalid/1'],
            description='A  flaw in\nWidget.'))])
        self.assertEqual((res.unchanged, res.updated), (1, 0))
        # A description typo: stored quietly, no revision, no material change.
        res = intel.ingest(self.nvd, [rec('CVE-2026-1000', **log4j(description='A flaw in the Widget.'))])
        self.assertEqual((res.updated, res.revised, res.changed_threat_ids), (1, 0, set()))
        self.assertEqual(Advisory.objects.get(pk=adv.pk).description, 'A flaw in the Widget.')
        self.assertFalse(AdvisoryRevision.objects.exists())
        # A revised fixed version: a revision with a field-level diff, the threat reported.
        res = intel.ingest(self.nvd, [rec('CVE-2026-1000', revision='2', **log4j(
            description='A flaw in the Widget.',
            affected=[{'vendor': 'Acme', 'product': 'Widget',
                       'version_ranges': [{'scheme': 'semver', 'introduced': '2.0', 'fixed': '2.17.2'}]}]))])
        self.assertEqual(res.revised, 1)
        self.assertEqual(res.changed_threat_ids, {t.pk})
        rev = AdvisoryRevision.objects.get()
        self.assertEqual(rev.changes['fixed_versions'], [['2.17.1'], ['2.17.2']])
        self.assertIn('affected', rev.changes)
        self.assertNotIn('severity_band', rev.changes)
        self.assertEqual((rev.revision, rev.is_material), ('2', True))
        adv.refresh_from_db()
        self.assertEqual((adv.status, adv.fixed_version), ('revised', '2.17.2'))
        self.assertEqual(adv.affected_products.get().version_ranges[0]['fixed'], '2.17.2')
        t.refresh_from_db()
        self.assertIsNotNone(t.last_material_change_at)
        # A severity band change is material; a score change inside the band is not.
        intel.ingest(self.nvd, [rec('CVE-2026-1000', revision='2', **log4j(
            description='A flaw in the Widget.', cvss_score='9.1',
            affected=[{'vendor': 'Acme', 'product': 'Widget',
                       'version_ranges': [{'scheme': 'semver', 'introduced': '2.0', 'fixed': '2.17.2'}]}]))])
        self.assertEqual(AdvisoryRevision.objects.count(), 1)
        intel.ingest(self.nvd, [rec('CVE-2026-1000', revision='3', **log4j(
            description='A flaw in the Widget.', cvss_score='6.5',
            affected=[{'vendor': 'Acme', 'product': 'Widget',
                       'version_ranges': [{'scheme': 'semver', 'introduced': '2.0', 'fixed': '2.17.2'}]}]))])
        self.assertEqual(AdvisoryRevision.objects.first().changes['severity_band'], ['critical', 'medium'])

    def test_pure_diff_helpers(self):
        self.assertEqual(revisions.severity_band('', '9.0'), 'critical')
        self.assertEqual(revisions.severity_band('', None), '')
        self.assertEqual(revisions.diff({}, {'status': 'rejected'}), {})   # a pre-119.9 row is a baseline


class RejectionTests(IngestBase):
    def setUp(self):
        super().setUp()
        st = ThreatExposureSettings.get()
        st.threat_intel_enabled = True
        st.save()
        intel.ingest(self.nvd, [rec('CVE-2026-1000', **log4j())])
        self.adv = Advisory.objects.get(source_advisory_id='CVE-2026-1000')
        ExternalService.objects.create(organization=self.a, name='Acme Widget', app_version='2.14.0')
        intel.correlate_org(self.a)
        self.match = AdvisoryMatch.objects.get(organization=self.a)
        intel.set_manual_status(self.match, self.su, C.INTEL_MITIGATED, 'Isolated behind a VPN')

    def test_rejected_cve_withdraws_matches_and_keeps_manual_status(self):
        res = intel.ingest(self.nvd, [rec('CVE-2026-1000', **log4j(status='rejected'))])
        t = self.adv.threat
        t.refresh_from_db()
        self.assertTrue(t.rejected)
        self.assertEqual(t.provenance['rejected']['source'], 'nvd')
        self.assertIn(t.pk, res.changed_threat_ids)
        m = AdvisoryMatch.objects.get(pk=self.match.pk)
        self.assertEqual((m.status, m.computed_status), (INTEL_WITHDRAWN, INTEL_WITHDRAWN))
        self.assertEqual((m.manual_status, m.manual_note), (C.INTEL_MITIGATED, 'Isolated behind a VPN'))
        self.assertTrue(Advisory.objects.filter(pk=self.adv.pk, status='rejected').exists())   # never deleted
        self.assertEqual(AdvisoryRevision.objects.get().changes['status'], ['published', 'rejected'])
        # The 118.25 correlation keeps it withdrawn and the engine gets no signal from it.
        intel.correlate_org(self.a)
        m.refresh_from_db()
        self.assertEqual((m.status, m.manual_status), (INTEL_WITHDRAWN, C.INTEL_MITIGATED))
        self.assertEqual(intel.engine_matches(self.a), ())
        # Reinstated: the recorded status comes back.
        intel.ingest(self.nvd, [rec('CVE-2026-1000', **log4j())])
        m.refresh_from_db()
        self.assertEqual(m.status, C.INTEL_MITIGATED)
        t.refresh_from_db()
        self.assertFalse(t.rejected)

    def test_withdrawn_vendor_advisory_alone_withdraws_the_threat(self):
        intel.ingest(self.vendor, [rec('ACME-SA-9', title='Gadget flaw', severity='high')])
        adv = Advisory.objects.get(source_advisory_id='ACME-SA-9')
        intel.ingest(self.vendor, [rec('ACME-SA-9', title='Gadget flaw', severity='high', status='withdrawn')])
        adv.threat.refresh_from_db()
        self.assertTrue(adv.threat.withdrawn)
        self.assertFalse(adv.threat.rejected)
        # A vendor withdrawing its copy of a CVE that NVD still lists leaves the CVE threat live.
        intel.ingest(self.vendor, [rec('ACME-SA-10', cve_ids=['CVE-2026-1000'], severity='high', status='withdrawn')])
        t = self.adv.threat
        t.refresh_from_db()
        self.assertFalse(t.withdrawn or t.rejected)
        self.assertEqual(AdvisoryMatch.objects.get(pk=self.match.pk).status, C.INTEL_MITIGATED)


class BatchTests(IngestBase):
    def records(self, n, start=0):
        return [rec(f'CVE-2026-{5000 + i}', cve_ids=[f'CVE-2026-{5000 + i}'], cvss_score='5.0',
                    affected=[{'vendor': 'Acme', 'product': f'Widget {i}', 'fixed_versions': ['1.1']}])
                for i in range(start, start + n)]

    def test_a_failing_batch_leaves_earlier_batches_committed_and_resumes(self):
        real = store._process_batch
        calls = []

        def flaky(*args, **kw):
            calls.append(1)
            if len(calls) == 2:
                raise RuntimeError('database went away token=abc123')
            return real(*args, **kw)
        with mock.patch.object(store, '_process_batch', side_effect=flaky):
            res = intel.ingest(self.nvd, self.records(25), batch_size=10)
        self.assertFalse(res.ok)
        self.assertEqual((res.batches, res.committed, res.new), (1, 10, 10))
        self.assertIn('RuntimeError', res.error)
        self.assertNotIn('abc123', res.error)                        # redacted
        self.assertEqual(Advisory.objects.filter(intel_source=self.nvd).count(), 10)
        self.assertEqual(Threat.objects.filter(canonical_key__startswith='CVE-2026-5').count(), 10)
        # Resume from the committed position (or replay everything: idempotent).
        res = intel.ingest(self.nvd, self.records(25), batch_size=10)
        self.assertTrue(res.ok)
        self.assertEqual((res.new, res.unchanged, res.batches), (15, 10, 3))
        self.assertEqual(Advisory.objects.filter(intel_source=self.nvd).count(), 25)

    def test_queries_per_batch_do_not_grow_with_records(self):
        def count(n, start):
            with CaptureQueriesContext(connection) as ctx:
                intel.ingest(self.nvd, self.records(n, start), batch_size=500)
            return len(ctx.captured_queries)
        small, large = count(5, 0), count(60, 100)
        self.assertLess(large, 30, (small, large))              # far fewer queries than records
        self.assertLessEqual(large, small + 12, (small, large))
        # Re-ingest with a material change on every record: still bounded.
        with CaptureQueriesContext(connection) as ctx:
            res = intel.ingest(self.nvd, [rec(f'CVE-2026-{5100 + i}', cve_ids=[f'CVE-2026-{5100 + i}'],
                                              cvss_score='9.5') for i in range(60)])
        self.assertEqual(res.revised, 60)
        self.assertLess(len(ctx.captured_queries), 40)


class HookTests(IngestBase):
    def test_material_change_hook_and_signal(self):
        seen, signalled = [], []

        def hook(ids, source):
            seen.append((set(ids), source.key))

        def receiver(sender, source, threat_ids, **kw):
            signalled.append(set(threat_ids))
        store.on_material_change(hook)
        store.material_change.connect(receiver)
        try:
            before = timezone.now()
            intel.ingest(self.nvd, [rec('CVE-2026-1000', **log4j())])
            intel.ingest(self.nvd, [rec('CVE-2026-1000', **log4j())])       # unchanged: no call
        finally:
            store._HOOKS.remove(hook)
            store.material_change.disconnect(receiver)
        tid = self.threat().pk
        self.assertEqual(seen, [({tid}, 'nvd')])
        self.assertEqual(signalled, [{tid}])
        self.assertEqual(intel.changed_threat_ids_since(before), {tid})


class ReexportTests(_Base):
    def test_package_keeps_every_118_25_name(self):
        from threat_exposure.intel import engine_matches  # noqa: F401  (inputs.py import path)
        for name in ('SWITCH', 'VIEW_PERM', 'MANAGE_PERM', 'STORE_PERM', 'AFFECTED', 'OPEN_STATUSES', 'STATUS_TONE',
                     'MAX_IMPORT_BYTES', 'enabled', 'parse_version', 'validate_ranges', 'version_affected',
                     'evaluate', 'inventory', 'correlate_org', 'correlate_all', 'engine_matches',
                     'set_manual_status', 'clear_manual_status', 'raise_finding', 'clean_references',
                     'import_file', 'import_vulnerabilities', 'new_advisory_matches', 'ingest'):
            self.assertTrue(callable(getattr(intel, name)) or getattr(intel, name) is not None, name)
        self.assertIs(intel.correlate_org, intel.correlation.correlate_org)
        self.assertEqual(merge.source_class(Advisory(key='x')), 'local')
