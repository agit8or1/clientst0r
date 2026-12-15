"""119.3 / 119.9 / 119.10 / 119.11 / 119.12 threat intelligence engine.

* correlation on the technology inventory (catalog product ids, families,
  hardware, fuzzy never confirms, vendor mismatch, stale and conflicting
  evidence, components and updates, supersedence, manual statuses, customer
  isolation, explanations, the ABC Law acceptance example of spec 10.35-10.45,
  non-CVE threats by product, industry and region, a flat query count);
* scoring (one bump per threat and scope, signal weights, uncertain matches
  lower coverage and confidence, legacy models reproduce, the switch);
* reassessment (queue coalescing, threat expansion, the task, triggers,
  stale evidence, the button never correlates in the request);
* the hardware catalog sync and advisory product resolution, security
  updates and mitigations.
Fixture data only; nothing is downloaded."""
from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.db import connection
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from assets.models import Asset, EquipmentModel, Vendor
from psa.tests._base import TEST_MIDDLEWARE
from threat_exposure import intel, jobs, snapshot_codec, ti_impact, ti_reassess, ti_scoring
from threat_exposure.catalog import hardware, resolver
from threat_exposure.catalog.normalize import norm
from threat_exposure.feeds.base import FeedRecord
from threat_exposure.intel import affected as A
from threat_exposure.models import (Advisory, AdvisoryAffected, AdvisoryMatch, BusinessProfile, ControlAssessment,
                                    ControlDefinition, ExternalService, ImpactReassessment, IndustryTemplate,
                                    IntelSource, InventoryObservation as IO, PatchSupersedence, Product,
                                    ProductIdentifier, RecalculationRequest, Threat)
from threat_exposure.scoring import (DEFAULT_MODEL, AssessmentInputs, ControlResult, Scope, ThreatIntelMatch,
                                     compute, explain)
from threat_exposure.scoring import constants as C
from threat_exposure.tests.test_foundation import _Base
from threat_exposure.tests.test_ti_foundation import settings_on


def on(**extra):
    settings_on(threat_intel_enabled=True, intel_impact_enabled=True, **extra)


def product(name):
    return Product.objects.get(normalized_name=norm(name))


def obs(org, prod, *, version='', kind='software', asset=None, service=None, rec=None, vendor='', fresh_days=30,
        observed=None, verification='unverified', adapter='rmm', label='', subject_label=None, **kw):
    now = timezone.now()
    observed = observed or now
    p = product(prod) if isinstance(prod, str) else prod
    return IO.objects.create(
        organization=org, product=p, kind=kind, vendor_reported=vendor or (p.manufacturer.name if p else ''),
        product_reported=label or (p.name if p else 'Unknown thing'), version_reported=version,
        normalized_version=version, asset=asset, external_service=service,
        subject_label=('' if (asset or service) else 'Cloud') if subject_label is None else subject_label, adapter_key=adapter, source='integration',
        source_record_id=rec or f'r-{IO.objects.count() + 1}', fingerprint=kind, observed_at=observed,
        last_sync_at=observed, fresh_until=observed + timedelta(days=fresh_days), confidence=90,
        match_basis='exact' if p else 'unmatched', verification=verification, source_label='Test RMM', **kw)


def advisory(key, prod_name=None, *, ranges=None, fixed=(), vendor='', product_text='', components=(), configs=(),
             updates=(), severity='critical', exploited=False, org=None, kind='vulnerability', remediation=''):
    p = product(prod_name) if prod_name else None
    adv = Advisory.objects.create(key=key, title=f'{key} advisory', product=product_text or (p.name if p else 'x'),
                                  vendor=vendor or (p.manufacturer.name if p else ''), severity=severity,
                                  exploited=exploited, organization=org, remediation=remediation)
    if kind != 'vulnerability':
        Threat.objects.filter(pk=adv.threat_id).update(kind=kind)
    AdvisoryAffected.objects.create(
        advisory=adv, product=p, vendor_text=vendor or (p.manufacturer.name if p else ''),
        product_text=product_text or (p.name if p else ''), version_ranges=list(ranges or []),
        fixed_versions=list(fixed), affected_components=list(components), configuration_prerequisites=list(configs),
        security_updates=list(updates), match_key=A.match_key(vendor, product_text or (p.name if p else '')))
    return adv


def match(org, key):
    return AdvisoryMatch.objects.get(organization=org, advisory__key=key, is_current=True)


def lines(m, kind=None):
    return [x['text'] for x in m.explanation if kind is None or x['kind'] == kind]


class CorrelationTests(_Base):
    def setUp(self):
        super().setUp()
        on()
        resolver.invalidate()

    def test_exact_catalog_match_confirms_with_explanation(self):
        a = advisory('CVE-2026-2001', 'Google Chrome', ranges=[{'introduced': '0', 'fixed': '120.0.6099.71'}],
                     exploited=True)
        o = obs(self.a, 'Google Chrome', version='119.0.6045.199')
        obs(self.a, 'Google Chrome', version='121.0.1', rec='r-new')
        res = ti_impact.correlate_customer(self.a)
        self.assertEqual(res['created'], 2)
        rows = {m.detected_version: m for m in AdvisoryMatch.objects.filter(organization=self.a)}
        m = rows['119.0.6045.199']
        self.assertEqual((m.status, m.match_basis, m.evidence_state, m.confidence),
                         (C.INTEL_CONFIRMED_AFFECTED, 'exact', 'sufficient', 'high'))
        self.assertEqual(rows['121.0.1'].status, C.INTEL_NOT_AFFECTED)
        self.assertEqual(list(m.inventory_observations.values_list('pk', flat=True)), [o.pk])
        self.assertEqual(m.product_id, product('Google Chrome').pk)
        text = ' '.join(lines(m))
        self.assertIn('inside the affected range', text)
        self.assertIn('Exploitation in the wild is reported', text)
        self.assertIn('Most recent inventory synchronization', text)
        self.assertTrue(any(x['kind'] == 'source' and 'CVE-2026-2001' in x['text'] for x in m.explanation))
        self.assertIn('a confirmed vulnerability is not a confirmed compromise', ' '.join(lines(m, 'verify')))
        self.assertEqual(ti_impact.correlate_customer(self.a)['created'], 0)              # idempotent
        self.assertFalse(ti_impact.correlate_customer(self.a)['changed'])
        self.assertEqual(a.matches.count(), 2)

    def test_family_hardware_and_fuzzy(self):
        advisory('CVE-2026-2002', 'Windows Server', ranges=['*'])                     # the family
        advisory('CVE-2026-2003', 'Windows Server 2022', ranges=['<10.0.20348.2227'])   # a member
        srv = Asset.objects.create(organization=self.a, name='SRV1')
        obs(self.a, 'Windows Server 2022', version='10.0.20348.2113', kind='os', asset=srv)
        obs(self.a, 'Windows Server', version='', kind='os', rec='fam-only', subject_label='')
        advisory('ADV-FUZZY', product_text='Widget Pro', vendor='Acme', ranges=['<5'])
        obs(self.a, None, version='4.0', label='Acme Widget Pro', vendor='Acme', rec='fz')
        ti_impact.correlate_customer(self.a)
        fam = AdvisoryMatch.objects.get(organization=self.a, advisory__key='CVE-2026-2002', asset=srv)
        self.assertEqual((fam.status, fam.match_basis), (C.INTEL_CONFIRMED_AFFECTED, 'family'))
        member = AdvisoryMatch.objects.get(organization=self.a, advisory__key='CVE-2026-2003', asset=srv)
        self.assertEqual(member.status, C.INTEL_CONFIRMED_AFFECTED)
        could = AdvisoryMatch.objects.filter(organization=self.a, advisory__key='CVE-2026-2003',
                                             asset__isnull=True).get()
        self.assertIn(could.status, (C.INTEL_POTENTIALLY_AFFECTED, C.INTEL_VERSION_UNKNOWN))   # family only
        fz = match(self.a, 'ADV-FUZZY')
        self.assertEqual((fz.status, fz.match_basis), (C.INTEL_POTENTIALLY_AFFECTED, 'fuzzy'))  # never confirms

    def test_vendor_mismatch_stale_conflicting_and_components(self):
        advisory('CVE-2026-2010', 'Google Chrome', ranges=['<120'])
        obs(self.a, 'Google Chrome', version='119', fresh_days=-1)                   # stale
        obs(self.a, 'Google Chrome', version='118', rec='conf', verification='conflicting')
        ti_impact.correlate_customer(self.a)
        states = sorted(AdvisoryMatch.objects.filter(organization=self.a).values_list('status', 'evidence_state'))
        self.assertEqual(states, [(C.INTEL_POTENTIALLY_AFFECTED, 'conflicting'),
                                  (C.INTEL_POTENTIALLY_AFFECTED, 'stale')])
        advisory('CVE-2026-2011', 'OpenSSL', ranges=['<3.0.8'], components=['libssl QUIC stack'])
        obs(self.b, 'OpenSSL', version='3.0.1')
        ti_impact.correlate_customer(self.b)
        m = match(self.b, 'CVE-2026-2011')
        self.assertEqual(m.status, C.INTEL_POTENTIALLY_AFFECTED)
        self.assertIn('component requirements', ' '.join(lines(m, 'verify')))
        # Another manufacturer's product of the same name never matches.
        advisory('ADV-OTHER', product_text='Exchange Server', vendor='Contoso', ranges=['*'])
        ExternalService.objects.create(organization=self.b, name='Microsoft Exchange Server', app_version='15.2')
        IO.objects.filter(organization=self.b).delete()
        ti_impact.correlate_customer(self.b)
        self.assertFalse(AdvisoryMatch.objects.filter(organization=self.b, advisory__key='ADV-OTHER',
                                                      is_current=True).exists())

    def test_installed_update_and_supersedence_remediate(self):
        srv = Asset.objects.create(organization=self.a, name='SRV2')
        advisory('CVE-2026-2020', 'Windows Server 2022', ranges=['*'], updates=['KB5000001'])
        obs(self.a, 'Windows Server 2022', version='10.0.20348.1', kind='os', asset=srv)
        ti_impact.correlate_customer(self.a)
        m = match(self.a, 'CVE-2026-2020')
        self.assertEqual(m.status, C.INTEL_POTENTIALLY_AFFECTED)          # every version, update not verified
        self.assertIn('Applicable security update could not be verified (KB5000001).', lines(m, 'missing'))
        PatchSupersedence.objects.create(update_id='KB5000009', supersedes_id='KB5000001')
        IO.objects.create(organization=self.a, asset=srv, kind='patch_installed', product_reported='KB5000009',
                          adapter_key='rmm', source='integration', source_record_id='p1', fingerprint='kb9',
                          fresh_until=timezone.now() + timedelta(days=5))
        ti_impact.correlate_customer(self.a)
        m.refresh_from_db()
        self.assertEqual(m.status, C.INTEL_REMEDIATED)

    def test_manual_status_kept_and_customer_isolation(self):
        advisory('CVE-2026-2030', 'Google Chrome', ranges=['<120'])
        obs(self.a, 'Google Chrome', version='119')
        obs(self.b, 'Google Chrome', version='125')
        ti_impact.correlate_customer(self.a)
        m = match(self.a, 'CVE-2026-2030')
        intel.set_manual_status(m, self.su, C.INTEL_MITIGATED, 'Policy blocks the vulnerable feature')
        ti_impact.correlate_customer(self.a)
        m.refresh_from_db()
        self.assertEqual((m.status, m.computed_status), (C.INTEL_MITIGATED, C.INTEL_CONFIRMED_AFFECTED))
        self.assertFalse(AdvisoryMatch.objects.filter(organization=self.b).exists())     # not correlated yet
        ti_impact.correlate_customer(self.b)
        self.assertEqual(match(self.b, 'CVE-2026-2030').status, C.INTEL_NOT_AFFECTED)
        self.assertEqual(match(self.a, 'CVE-2026-2030').status, C.INTEL_MITIGATED)
        only_b = advisory('ONLY-B', 'Google Chrome', ranges=['*'], org=self.b)
        ti_impact.correlate_customer(self.a)
        self.assertFalse(only_b.matches.filter(organization=self.a).exists())

    def test_safeguard_is_context_never_remediation(self):
        svc = ExternalService.objects.create(organization=self.a, name='Web', exposure=C.EXPOSURE_INTERNET_FACING,
                                             waf='Edge WAF')
        waf = ControlDefinition.objects.filter(title__icontains='Web application firewall').first()
        ControlAssessment.objects.create(organization=self.a, control=waf, scope_kind='service',
                                         external_service=svc, state=C.VERIFIED_EFFECTIVE)
        advisory('CVE-2026-2040', 'Apache HTTP Server', ranges=['<2.4.60'])
        obs(self.a, 'Apache HTTP Server', version='2.4.58', service=svc)
        ti_impact.correlate_customer(self.a)
        m = match(self.a, 'CVE-2026-2040')
        self.assertEqual((m.status, m.exposure), (C.INTEL_CONFIRMED_AFFECTED, 'internet_facing'))
        self.assertTrue(any('Web application firewall' in s['name'] for s in m.safeguards))
        self.assertTrue(all('never as a remediation' in t for t in lines(m, 'safeguard')))
        self.assertNotIn('No verified WAF protection recorded.', lines(m, 'missing'))


class AcceptanceTests(_Base):
    """Spec 10.35-10.45: ABC Law, a critical Microsoft IIS vulnerability."""

    def test_abc_law_iis(self):
        on()
        abc = self.a
        abc.name = 'ABC Law'
        abc.save()
        srv = Asset.objects.create(organization=abc, name='ABC-WEB01')
        iis = ExternalService.objects.create(organization=abc, name='Client portal (IIS)',
                                             exposure=C.EXPOSURE_INTERNET_FACING, criticality='business_critical')
        iis.assets.add(srv)
        three_hours = timezone.now() - timedelta(hours=3)
        obs(abc, 'Windows Server 2022', kind='os', asset=srv, observed=three_hours, adapter='assets',
            rec=f'asset:{srv.pk}')
        obs(abc, 'Internet Information Services', kind='service', service=iis, observed=three_hours,
            adapter='external_services', rec=f'external-service:{iis.pk}')
        advisory('CVE-2026-3001', 'Internet Information Services', ranges=['*'], configs=['HTTP/2 enabled'],
                 updates=['KB5040437'], exploited=False)
        ti_impact.correlate_customer(abc)
        m = AdvisoryMatch.objects.get(organization=abc, advisory__key='CVE-2026-3001', is_current=True)
        self.assertEqual(m.status, C.INTEL_POTENTIALLY_AFFECTED)
        text = '\n'.join(lines(m))
        self.assertIn('internet-facing service', text)                              # 10.38 / 10.39
        self.assertIn('Documented on the same service: Windows Server 2022', text)  # 10.37
        self.assertIn('Applicable security update could not be verified', text)     # 10.40
        self.assertIn('No verified WAF protection recorded.', text)                # 10.41
        self.assertIn('Most recent inventory synchronization (Test RMM) was 3 hours ago.', text)   # 10.42
        self.assertIn('Business importance of Client portal (IIS): Business critical.', text)
        verify = ' '.join(lines(m, 'verify'))
        for part in ('component requirements', 'vendor security update status'):   # 10.44
            self.assertIn(part, verify)
        self.assertTrue(any(x['url'] for x in m.explanation))                      # 10.45 links
        self.assertIn('Verify', ti_impact.explanation_text(m))
        self.assertEqual(m.scope_id, f'service:{iis.pk}')


class NonCveTests(_Base):
    def setUp(self):
        super().setUp()
        on()

    def test_m365_phishing_campaign_never_implies_compromise(self):
        mfa = ControlDefinition.objects.filter(category='identity', title__icontains='MFA enforcement').first()
        ControlAssessment.objects.create(organization=self.a, control=mfa, scope_kind='customer',
                                         state=C.VERIFIED_EFFECTIVE)
        advisory('TI-PHISH-1', 'Microsoft 365 Apps', ranges=['*'], kind='phishing')
        obs(self.a, 'Microsoft 365 Apps', version='2408', kind='software')
        ti_impact.correlate_customer(self.a)
        m = match(self.a, 'TI-PHISH-1')
        self.assertEqual(m.status, C.INTEL_REQUIRES_VERIFICATION)
        self.assertIn('does not mean the customer is compromised', ' '.join(lines(m, 'context')))
        self.assertTrue(any('MFA enforcement' in s['name'] for s in m.safeguards))

    def test_industry_threat(self):
        BusinessProfile.objects.create(organization=self.a,
                                       industry_template=IndustryTemplate.objects.get(key='healthcare'))
        adv = Advisory.objects.create(key='TI-HC-1', title='Ransomware campaign against hospitals', product='')
        Threat.objects.filter(pk=adv.threat_id).update(kind='campaign', industries=['Healthcare'],
                                                       last_material_change_at=timezone.now())
        ti_impact.correlate_customer(self.a)
        ti_impact.correlate_customer(self.b)
        m = AdvisoryMatch.objects.get(organization=self.a, threat_id=adv.threat_id)
        self.assertEqual((m.status, m.match_basis, m.inventory_kind), (C.INTEL_REQUIRES_VERIFICATION, 'industry',
                                                                       'customer'))
        self.assertIn('does not mean the customer is affected or compromised', m.evidence)
        self.assertFalse(AdvisoryMatch.objects.filter(organization=self.b).exists())


class PerformanceTests(_Base):
    def _seed(self, org, n_obs, n_adv):
        prods = list(Product.objects.filter(kind__in=('application', 'service'))[:20])
        IO.objects.bulk_create([IO(organization=org, product=prods[i % len(prods)], kind='software',
                                   product_reported=prods[i % len(prods)].name, version_reported=f'{i % 9}.0',
                                   normalized_version=f'{i % 9}.0', subject_label=f'PC-{i}', adapter_key='rmm',
                                   source='integration', source_record_id=f'pc-{org.pk}-{i}', fingerprint='sw',
                                   match_basis='exact', fresh_until=timezone.now() + timedelta(days=9))
                                for i in range(n_obs)])
        start = Advisory.objects.count()
        for j in range(n_adv):
            p = prods[j % len(prods)]
            a = Advisory.objects.create(key=f'PERF-{start + j}', title='p', product=p.name, vendor='')
            AdvisoryAffected.objects.create(advisory=a, product=p, product_text=p.name,
                                            version_ranges=[{'introduced': '0', 'fixed': '5.0'}])

    def count(self, org):
        with CaptureQueriesContext(connection) as ctx:
            ti_impact.correlate_customer(org)
        return len(ctx.captured_queries)

    def test_query_count_does_not_grow_with_rows(self):
        on()
        self._seed(self.a, 30, 5)
        self._seed(self.b, 300, 40)
        small, large = self.count(self.a), self.count(self.b)
        self.assertGreater(AdvisoryMatch.objects.filter(organization=self.b).count(), 250)
        self.assertLessEqual(large, small + 6, (small, large))


class ScoringTests(_Base):
    def inputs(self, *intel_rows):
        scope = Scope('web', 'Web', kind='service', exposure=C.EXPOSURE_INTERNET_FACING)
        ctl = ControlResult('c1', C.EXTERNAL_EXPOSURE, C.ENABLED_UNVERIFIED, scope_id='web')
        return AssessmentInputs(scopes=(scope,), controls=(ctl,), intel=tuple(intel_rows))

    def test_one_bump_per_threat_and_scope(self):
        one = ThreatIntelMatch('m1', 'CVE-1', 'web', C.INTEL_CONFIRMED_AFFECTED, dedup_key='intel:CVE-1:web',
                               category=C.EXTERNAL_EXPOSURE)
        two = ThreatIntelMatch('m2', 'CVE-1', 'web', C.INTEL_POTENTIALLY_AFFECTED, dedup_key='intel:CVE-1:web',
                               category=C.EXTERNAL_EXPOSURE)
        a = compute(self.inputs(one))
        b = compute(self.inputs(one, two))
        self.assertEqual(a.residual_exact, b.residual_exact)                     # audit B4: no stacking
        self.assertEqual(len(b.intel_contributions), 1)
        other = ThreatIntelMatch('m3', 'CVE-9', 'web', C.INTEL_POTENTIALLY_AFFECTED, dedup_key='intel:CVE-9:web',
                                 category=C.EXTERNAL_EXPOSURE)
        self.assertEqual(len(compute(self.inputs(one, two, other)).intel_contributions), 2)   # another threat counts

    def test_weight_and_uncertain_statuses(self):
        base = ThreatIntelMatch('m1', 'CVE-2', 'web', C.INTEL_POTENTIALLY_AFFECTED, category=C.EXTERNAL_EXPOSURE)
        heavy = ThreatIntelMatch('m1', 'CVE-2', 'web', C.INTEL_POTENTIALLY_AFFECTED, category=C.EXTERNAL_EXPOSURE,
                                 weight=1.8)
        self.assertGreater(compute(self.inputs(heavy)).inherent_exact, compute(self.inputs(base)).inherent_exact)
        unknown = ThreatIntelMatch('m3', 'CVE-3', 'web', C.INTEL_VERSION_UNKNOWN, category=C.EXTERNAL_EXPOSURE)
        none = compute(self.inputs())
        r = compute(self.inputs(unknown))
        self.assertGreater(r.inherent_exact, none.inherent_exact)               # unknown is never zero
        self.assertEqual((r.intel_coverage, r.intel_uncertain), (0.0, 1))
        self.assertLess(r.confidence, none.confidence)
        self.assertTrue(any('threat intelligence coverage' in x for x in r.provisional_reasons))
        self.assertGreaterEqual(r.uncertainty_high - r.uncertainty_low, none.uncertainty_high - none.uncertainty_low)
        tree = explain(r)
        self.assertEqual(tree['threat_intelligence']['uncertain'], 1)
        self.assertEqual(tree['model_version'], 'tea-2026.2')

    def test_signal_weight(self):
        w0, _ = ti_scoring.signal_weight(severity='high')
        w1, reasons = ti_scoring.signal_weight(severity='critical', known_exploited=True, epss=0.7, ransomware=True,
                                               cvss_vector='CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H')
        self.assertEqual(w0, 1.0)
        self.assertEqual(w1, ti_scoring.MAX_WEIGHT)
        self.assertTrue(any('exploited' in r for r in reasons))
        self.assertLess(ti_scoring.signal_weight(severity='low')[0], 1.0)

    def test_legacy_model_payload_reproduces(self):
        legacy_payload = snapshot_codec.encode(DEFAULT_MODEL)
        legacy_payload.pop('version')
        legacy_payload.pop('intel_method', None)
        model = snapshot_codec.decode(legacy_payload)
        self.assertEqual((model.version, model.intel_method), ('tea-2026.1', 'legacy'))
        self.assertEqual(snapshot_codec.decode(snapshot_codec.encode(DEFAULT_MODEL)).version, 'tea-2026.2')

    def test_engine_matches_one_per_threat_and_scope_with_signals(self):
        on()
        svc = ExternalService.objects.create(organization=self.a, name='Web', exposure=C.EXPOSURE_INTERNET_FACING)
        advisory('CVE-2026-4001', 'Apache HTTP Server', ranges=['<2.4.60'], exploited=True)
        Threat.objects.filter(canonical_key='CVE-2026-4001').update(epss_probability=0.6)
        obs(self.a, 'Apache HTTP Server', version='2.4.1', service=svc)
        obs(self.a, 'Apache HTTP Server', version='2.4.2', service=svc, rec='second')
        ti_impact.correlate_customer(self.a)
        rows = ti_scoring.engine_matches(self.a)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0].affected_items, rows[0].weight, rows[0].dedup_key),
                         (2, 1.0, f'intel:CVE-2026-4001:service:{svc.pk}'))   # score contribution switch off
        settings_on(intel_score_contribution_enabled=True)
        rows = ti_scoring.engine_matches(self.a)
        self.assertGreater(rows[0].weight, 1.5)
        self.assertTrue(rows[0].reasons)


class ReassessTests(_Base):
    def setUp(self):
        super().setUp()
        on(intel_auto_reassess_enabled=True)

    def test_queue_coalesces_and_triggers_need_the_switches(self):
        ti_reassess.request_customer(self.a, 'one', threat_ids=[1])
        ti_reassess.request_customer(self.a, 'two', threat_ids=[2])
        row = ImpactReassessment.objects.get(key=f'customer:{self.a.pk}')
        self.assertEqual((row.threat_ids, row.reasons), ([1, 2], ['one', 'two']))
        ti_reassess.request_customer(self.a, 'all')
        row.refresh_from_db()
        self.assertEqual(row.threat_ids, [])                                       # full wins
        settings_on(intel_auto_reassess_enabled=False)
        ImpactReassessment.objects.all().delete()
        self.assertFalse(ti_reassess.request_customer(self.b, 'x'))
        ExternalService.objects.create(organization=self.b, name='Web')
        self.assertFalse(ImpactReassessment.objects.exists())

    def test_record_saves_and_ingest_queue(self):
        with self.captureOnCommitCallbacks(execute=True):
            ExternalService.objects.create(organization=self.b, name='New portal')
        self.assertTrue(ImpactReassessment.objects.filter(key=f'customer:{self.b.pk}').exists())
        nvd = IntelSource.objects.create(key='nvd-t', label='NVD', kind='vuln_catalog',
                                         url='https://nvd.example.invalid/x')
        intel.ingest(nvd, [FeedRecord(kind='advisory', source_record_id='CVE-2026-5001', payload={
            'cve_ids': ['CVE-2026-5001'], 'title': 't', 'affected': [{'vendor': 'Google', 'product': 'Chrome',
                                                                      'version_ranges': [{'fixed': '120'}]}]})])
        row = ImpactReassessment.objects.get(key='threats')
        self.assertEqual(row.threat_ids, [Threat.objects.get(canonical_key='CVE-2026-5001').pk])

    def test_process_expands_threats_correlates_and_queues_recalc(self):
        a_obs = obs(self.a, 'Google Chrome', version='119')
        obs(self.b, 'Mozilla Firefox', version='1')
        adv = advisory('CVE-2026-5002', 'Google Chrome', ranges=['<120'])
        ImpactReassessment.objects.all().delete()
        ti_reassess.request_threats([adv.threat_id], 'test')
        RecalculationRequest.objects.all().delete()
        out = StringIO()
        msg = jobs.run_ti_task('ti_correlate', out.write)
        self.assertIn('Customer impact correlation', msg)
        self.assertEqual(match(self.a, 'CVE-2026-5002').status, C.INTEL_CONFIRMED_AFFECTED)
        self.assertTrue(RecalculationRequest.objects.filter(organization=self.a).exists())
        self.assertFalse(ImpactReassessment.objects.exists())
        self.assertEqual(AdvisoryAffected.objects.get(advisory=adv).resolved_at is not None, True)
        # Evidence ageing out is detected and the match turns stale.
        IO.objects.filter(pk=a_obs.pk).update(fresh_until=timezone.now() - timedelta(minutes=1))
        jobs.run_ti_task('ti_correlate', out.write)
        self.assertEqual(match(self.a, 'CVE-2026-5002').evidence_state, 'stale')

    def test_task_idle_while_off_and_reconcile(self):
        settings_on(intel_impact_enabled=False)
        self.assertIn('skipped', jobs.run_ti_task('ti_correlate', lambda s: None))
        on()
        obs(self.a, 'Google Chrome', version='119')
        advisory('CVE-2026-5003', 'Google Chrome', ranges=['<120'])
        out = StringIO()
        call_command('threat_intel_correlate', '--reconcile', stdout=out)
        self.assertIn('Daily reconciliation', out.getvalue())
        self.assertTrue(AdvisoryMatch.objects.filter(organization=self.a).exists())

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_correlate_button_only_queues(self):
        obs(self.a, 'Google Chrome', version='119')
        advisory('CVE-2026-5004', 'Google Chrome', ranges=['<120'])
        c = Client()
        c.force_login(self.su)
        r = c.post(reverse('threat_exposure:intel_correlate', args=[self.a.pk]))
        self.assertEqual(r.status_code, 302)
        self.assertFalse(AdvisoryMatch.objects.exists())                       # nothing in the request
        self.assertTrue(ImpactReassessment.objects.filter(key=f'customer:{self.a.pk}').exists())


class CatalogAndAdvisoryTests(_Base):
    def test_equipment_models_become_hardware_products(self):
        v = Vendor.objects.create(name='Fortinet Inc', slug='fortinet-ti-engine-test')
        em = EquipmentModel.objects.create(vendor=v, model_name='FortiGate 60Z', model_number='FG-60Z',
                                           slug='fortinet-ti-engine-fg-60z', equipment_type='firewall')
        out = hardware.sync_equipment_models()
        self.assertGreaterEqual(out['created'], 1)
        p = ProductIdentifier.objects.get(value=f'equipment-model:{em.pk}').product
        self.assertEqual((p.kind, p.manufacturer.name), ('hardware', 'Fortinet'))
        self.assertEqual(hardware.sync_equipment_models(), {'created': 0, 'linked': 0, 'aliases': 0, 'updated': 0})
        m = resolver.resolve('Fortinet', 'FortiGate 60Z')
        self.assertEqual(m.product_id, p.pk)
        self.assertTrue(m.deterministic)

    def test_resolve_pending_and_updates_and_mitigations(self):
        nvd = IntelSource.objects.create(key='vendor-t', label='Vendor', kind='vendor',
                                         url='https://vendor.example.invalid/x')
        payload = {'cve_ids': ['CVE-2026-6001'], 'title': 't', 'mitigations': ['Disable HTTP/2'],
                   'affected': [{'vendor': 'Google', 'product': 'Chrome', 'security_updates': ['KB5000123'],
                                 'version_ranges': [{'fixed': '120'}]},
                                {'vendor': 'Nobody', 'product': 'Unknown Gadget'}]}
        intel.ingest(nvd, [FeedRecord(kind='advisory', source_record_id='CVE-2026-6001', payload=payload)])
        adv = Advisory.objects.get(source_advisory_id='CVE-2026-6001')
        self.assertEqual(adv.mitigations, ['Disable HTTP/2'])
        res = A.resolve_pending()
        self.assertEqual((res['exact'], res['unmatched']), (1, 1))
        rows = {r.product_text: r for r in adv.affected_products.all()}
        self.assertEqual(rows['Chrome'].product, product('Google Chrome'))
        self.assertEqual(rows['Chrome'].security_updates, ['KB5000123'])
        self.assertEqual((rows['Unknown Gadget'].resolution, rows['Unknown Gadget'].match_key),
                         ('unmatched', 'unknown gadget'))
        self.assertEqual(A.resolve_pending()['resolved'], 0)                   # nothing pending
        self.assertEqual(A.kb_ids('Install KB5034441 or KB 5034442.'), ['KB5034441', 'KB5034442'])
        # Replaying a record without updates or mitigations keeps its hash (no spurious revision).
        intel.ingest(nvd, [FeedRecord(kind='advisory', source_record_id='CVE-2026-6002',
                                      payload={'cve_ids': ['CVE-2026-6002'], 'title': 'x'})])
        r = intel.ingest(nvd, [FeedRecord(kind='advisory', source_record_id='CVE-2026-6002',
                                          payload={'cve_ids': ['CVE-2026-6002'], 'title': 'x'})])
        self.assertEqual(r.unchanged, 1)
