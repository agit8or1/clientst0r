"""Threat & Exposure gap closing (wave D3): the host protection ladder carried
onto external services and the service-to-decision link (118.5), dependencies
between remediations in the what-if planner (118.21), endpoint protection
shown as existing protections on advisory matches (118.25), SSVC and CWE on
threats (119.6), vendor prioritisation by customer inventory (119.7), and the
protection, backup and network firmware observations written from data that
existing integrations already store (119.24 / 119.25). Fixture data only, no
outbound call."""
import json
from datetime import timedelta
from io import StringIO
from pathlib import Path

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from assets.models import Asset
from audit.models import AuditLog
from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE
from threat_exposure import acceptance, planner, prefill, recalc
from threat_exposure.models import (Advisory, AdvisoryMatch, ControlAssessment, EndpointProtectionState,
                                    ExternalService, Finding, InventoryObservation as IO, RemediationPlan,
                                    RiskException, Threat)
from threat_exposure.scoring.planner import PlanItem, dependency_order, plan
from threat_exposure.tests.test_findings import answer
from threat_exposure.tests.test_foundation import make_tech, set_system
from threat_exposure.tests.test_planner import engine_inputs

HOST = prefill.HOST_PROTECTION_KEY
CORE_FIX = Path(__file__).resolve().parent / 'fixtures' / 'ti' / 'core'


def days(n):
    return timezone.localdate() + timedelta(days=n)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class _Base(TestCase):
    def setUp(self):
        set_system(threat_exposure_enabled=True)
        self.a = Organization.objects.create(name='GAP-A', slug='gap-a')
        self.b = Organization.objects.create(name='GAP-B', slug='gap-b')
        self.su = User.objects.create_superuser('gap-su', 'su@example.invalid', 'pw')

    def svc(self, org=None, **kw):
        kw.setdefault('name', 'Portal')
        kw.setdefault('app_type', 'employee_portal')
        return ExternalService.objects.create(organization=org or self.a, **kw)

    def login(self, user):
        c = Client()
        c.force_login(user)
        return c


# --- 118.5: host protection ladder on services ---------------------------------------------------------------

class HostProtectionTests(_Base):
    def protect(self, asset, states, product='SentinelOne', kind='edr', **kw):
        return EndpointProtectionState.objects.create(organization=asset.organization, asset=asset, product=product,
                                                      product_kind=kind, protection_states=states,
                                                      endpoint_name=asset.name, **kw)

    def test_no_linked_host_or_no_data_stays_unknown(self):
        s = self.svc()
        self.assertIsNone(prefill.host_protection_answer(s))
        srv = Asset.objects.create(organization=self.a, name='WEB1', asset_type='server')
        s.assets.add(srv)
        self.assertIsNone(prefill.host_protection_answer(s))
        self.assertNotIn(HOST, prefill.prefill_service(s))

    def test_healthy_ladder_is_carried_onto_the_service(self):
        s = self.svc()
        srv = Asset.objects.create(organization=self.a, name='WEB1', asset_type='server')
        s.assets.add(srv)
        self.protect(srv, ['purchased', 'licensed', 'installed', 'running', 'reporting', 'updated'],
                     provenance='integration_observed', observed_at=timezone.now(), source_connected=True)
        self.assertIn(HOST, prefill.prefill_service(s))
        row = ControlAssessment.objects.get(external_service=s, control__key=HOST)
        self.assertEqual((row.state, row.provenance, row.source_connected), ('enabled_unverified',
                                                                            'integration_observed', True))
        self.assertEqual(row.protection_states,
                         ['purchased', 'licensed', 'installed', 'running', 'reporting', 'updated'])
        self.assertEqual((row.coverage_numerator, row.coverage_denominator), (1, 1))
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_prefill', object_id=row.pk).exists())

    def test_partial_and_disconnected_hosts(self):
        s = self.svc()
        good = Asset.objects.create(organization=self.a, name='WEB1', asset_type='server')
        weak = Asset.objects.create(organization=self.a, name='WEB2', asset_type='server')
        s.assets.add(good, weak)
        self.protect(good, ['installed', 'running', 'reporting', 'updated'])
        self.protect(weak, ['purchased', 'installed'])
        prefill.prefill_service(s)
        row = ControlAssessment.objects.get(external_service=s, control__key=HOST)
        self.assertEqual(row.state, 'partially_implemented')
        self.assertEqual((row.coverage_numerator, row.coverage_denominator), (1, 2))
        # A disconnected integration never reads as a confirmed failure.
        EndpointProtectionState.objects.filter(asset=good).update(provenance='integration_observed',
                                                                  source_connected=False)
        prefill.prefill_service(s)
        row.refresh_from_db()
        self.assertEqual(row.state, 'unknown')
        self.assertIs(row.source_connected, False)

    def test_person_answer_is_never_overwritten(self):
        s = self.svc()
        srv = Asset.objects.create(organization=self.a, name='WEB1', asset_type='server')
        s.assets.add(srv)
        from threat_exposure.models import ControlDefinition
        ControlAssessment.objects.create(organization=self.a, control=ControlDefinition.objects.get(key=HOST),
                                         scope_kind='service', external_service=s, state='verified_effective',
                                         provenance='technician_verified')
        self.protect(srv, ['installed'])
        self.assertNotIn(HOST, prefill.prefill_service(s))
        self.assertEqual(ControlAssessment.objects.get(external_service=s, control__key=HOST).state,
                         'verified_effective')

    def test_endpoint_refresh_carries_onto_services(self):
        from threat_exposure.coverage import refresh
        s = self.svc()
        srv = Asset.objects.create(organization=self.a, name='WEB1', asset_type='server')
        s.assets.add(srv)
        self.protect(srv, ['installed', 'running', 'reporting', 'updated'])
        summary = refresh.run('endpoint', self.a, self.su)
        self.assertEqual(summary['services'], 1)
        self.assertTrue(ControlAssessment.objects.filter(external_service=s, control__key=HOST).exists())

    def test_service_page_shows_ladder_and_decisions(self):
        s = self.svc()
        srv = Asset.objects.create(organization=self.a, name='WEB1', asset_type='server')
        s.assets.add(srv)
        self.protect(srv, ['installed', 'running'])
        r = self.login(self.su).get(reverse('threat_exposure:service_detail', args=[self.a.pk, s.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Host protection')
        self.assertContains(r, 'SentinelOne')
        self.assertContains(r, 'Risk decisions')
        self.assertContains(r, f'?service={s.pk}')


# --- 118.5 / 118.22: decisions linked to a service -------------------------------------------------------------

class ServiceDecisionTests(_Base):
    def data(self, **kw):
        d = {'requested_decision': 'accepted_risk', 'justification': 'Retiring next quarter', 'expires_on': days(60)}
        d.update(kw)
        return d

    def test_service_from_the_finding_or_chosen(self):
        s = self.svc()
        f = Finding.objects.create(organization=self.a, dedup_key='manual:s1', title='Old TLS', category='endpoint',
                                   severity='high', status='confirmed', external_service=s)
        exc = acceptance.request(self.su, self.a, self.data(), finding=f)
        self.assertEqual(exc.external_service, s)
        manual = acceptance.request(self.su, self.a, self.data(identified_risk='Public admin page',
                                                               external_service=s))
        self.assertEqual(manual.external_service, s)
        other = self.svc(org=self.b, name='B portal')
        with self.assertRaises(ValidationError):
            acceptance.request(self.su, self.a, self.data(identified_risk='x', external_service=other))
        self.assertEqual(set(RiskException.objects.filter(acceptance.q_for_service(s)).distinct()), {exc, manual})

    def test_register_filter_and_request_form(self):
        s = self.svc()
        mine = acceptance.request(self.su, self.a, self.data(identified_risk='About the portal', external_service=s))
        acceptance.request(self.su, self.a, self.data(identified_risk='Unrelated decision'))
        c = self.login(self.su)
        r = c.get(reverse('threat_exposure:acceptance_register', args=[self.a.pk]) + f'?service={s.pk}')
        self.assertContains(r, 'About the portal')
        self.assertNotContains(r, 'Unrelated decision')
        r = c.get(reverse('threat_exposure:acceptance_new', args=[self.a.pk]) + f'?service={s.pk}')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, f'<option value="{s.pk}" selected>')
        r = c.get(reverse('threat_exposure:acceptance_detail', args=[self.a.pk, mine.pk]))
        self.assertContains(r, reverse('threat_exposure:service_detail', args=[self.a.pk, s.pk]))
        # Another customer's service id never filters (or leaks) anything.
        other = self.svc(org=self.b, name='B portal')
        r = c.get(reverse('threat_exposure:acceptance_register', args=[self.a.pk]) + f'?service={other.pk}')
        self.assertContains(r, 'Unrelated decision')


# --- 118.21: dependencies between remediations -----------------------------------------------------------------

class DependencyOrderTests(SimpleTestCase):
    def test_topological_order_keeps_priority(self):
        self.assertEqual(dependency_order(['a', 'b', 'c'], {'a': ['c']}), (['b', 'c', 'a'], []))
        self.assertEqual(dependency_order(['a', 'b', 'c'], {}), (['a', 'b', 'c'], []))
        # Unknown prerequisites are ignored for the order (plan() reports them).
        self.assertEqual(dependency_order(['a', 'b'], {'a': ['zz']}), (['a', 'b'], []))

    def test_cycle_is_reported_not_hidden(self):
        order, cyclic = dependency_order(['a', 'b', 'c'], {'a': ['b'], 'b': ['a']})
        self.assertEqual(order, ['c', 'a', 'b'])
        self.assertEqual(cyclic, ['a', 'b'])

    def test_plan_respects_dependencies_and_projects_each_step(self):
        items = [PlanItem('a', 'control', 'identity-mfa-enforcement', None, 'MFA', labor_hours=1),
                 PlanItem('b', 'control', 'backup-immutable-backups', None, 'Immutable', labor_hours=50,
                          depends_on=('a',)),
                 PlanItem('c', 'finding', 'finding:1', None, 'Patch', labor_hours=2, depends_on=('b', 'x'))]
        p = plan(engine_inputs(), items)
        order = p['order']
        self.assertLess(order.index('a'), order.index('b'))
        self.assertLess(order.index('b'), order.index('c'))
        rows = {r['id']: r for r in p['items']}
        self.assertEqual(rows['c']['depends_on'], ['b'])
        self.assertEqual(rows['c']['missing_prerequisites'], ['x'])
        self.assertEqual([s['id'] for s in p['steps']], order)
        # The last step is the whole plan.
        self.assertEqual(p['steps'][-1]['exact'], p['projected']['exact'])
        self.assertEqual(p['dependencies'], {'b': ['a'], 'c': ['b', 'x']})


class PlannerDependencyTests(_Base):
    def setUp(self):
        super().setUp()
        answer(self.a, 'identity-mfa-enforcement', 'missing')
        answer(self.a, 'backup-immutable-backups', 'partially_implemented')
        recalc.recalculate(self.a, force=True)
        self.ids = ['c:identity-mfa-enforcement@customer', 'c:backup-immutable-backups@customer']
        self.plan = planner.save_plan(self.su, self.a, 'Deps', self.ids)

    def test_dependency_reorders_and_is_audited(self):
        first, second = self.plan.projection['order'][0], self.plan.projection['order'][1]
        self.assertTrue(planner.set_dependency(self.su, self.plan, first, second))
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.projection['order'], [second, first])
        self.assertEqual(planner.plan_dependencies(self.plan), {first: [second]})
        self.assertTrue(self.plan.projection['steps'])
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_plan_dependency').exists())
        # A cycle is refused; the stored plan is unchanged.
        with self.assertRaises(planner.DependencyError):
            planner.set_dependency(self.su, self.plan, second, first)
        with self.assertRaises(planner.DependencyError):
            planner.set_dependency(self.su, self.plan, first, 'c:not-in-plan@customer')
        self.assertTrue(planner.set_dependency(self.su, self.plan, first, second, add=False))
        self.plan.refresh_from_db()
        self.assertEqual(planner.plan_dependencies(self.plan), {})

    def test_view_needs_save_permission_and_stays_in_customer(self):
        first, second = self.plan.projection['order']
        url = reverse('threat_exposure:plan_dependency', args=[self.a.pk, self.plan.pk])
        auditor = make_tech('gap-aud', 'auditor', orgs=[self.a])
        r = self.login(auditor).post(url, {'item': first, 'prerequisite': second})
        self.assertIn(r.status_code, (403, 404))
        self.assertEqual(planner.plan_dependencies(RemediationPlan.objects.get(pk=self.plan.pk)), {})
        c = self.login(self.su)
        r = c.post(reverse('threat_exposure:plan_dependency', args=[self.b.pk, self.plan.pk]),
                   {'item': first, 'prerequisite': second})
        self.assertEqual(r.status_code, 404)
        r = c.post(url, {'item': first, 'prerequisite': second})
        self.assertEqual(r.status_code, 302)
        r = c.get(reverse('threat_exposure:plan_detail', args=[self.a.pk, self.plan.pk]))
        self.assertContains(r, 'Dependencies between remediations')
        self.assertContains(r, 'Waits for:')


# --- 118.25: endpoint protection as existing protections -------------------------------------------------------

class IntelProtectionTests(_Base):
    def test_match_shows_endpoint_protection(self):
        from threat_exposure import views_intel
        srv = Asset.objects.create(organization=self.a, name='EX1', asset_type='server')
        EndpointProtectionState.objects.create(organization=self.a, asset=srv, product='Defender',
                                               product_kind='av', protection_states=['installed', 'running'],
                                               source_connected=False, provenance='integration_observed')
        adv = Advisory.objects.create(key='CVE-2026-0101', product='Exchange Server', title='x', severity='high')
        m = AdvisoryMatch.objects.create(organization=self.a, advisory=adv, match_key=f'asset:{srv.pk}',
                                         inventory_kind='asset', asset=srv, inventory_label='EX1',
                                         computed_status='potentially_affected', status='potentially_affected')
        other = Asset.objects.create(organization=self.b, name='EX2', asset_type='server')
        n = AdvisoryMatch.objects.create(organization=self.b, advisory=adv, match_key=f'asset:{other.pk}',
                                         inventory_kind='asset', asset=other, inventory_label='EX2',
                                         computed_status='potentially_affected', status='potentially_affected')
        rows = views_intel._decorate([m, n])
        self.assertEqual(len(rows[0].endpoint_protection), 1)
        self.assertIn('Defender', rows[0].endpoint_protection[0])
        self.assertIn('stale', rows[0].endpoint_protection[0])
        self.assertEqual(rows[1].endpoint_protection, [])


# --- 119.6: SSVC and CWE ---------------------------------------------------------------------------------------

class SsvcCweTests(_Base):
    def test_feeds_store_ssvc_and_cwe_on_the_threat(self):
        from threat_exposure.feeds import nvd, vulnrichment
        from threat_exposure.intel import store
        from threat_exposure.sources import builtin
        page = json.loads((CORE_FIX / 'nvd_page1.json').read_bytes())
        item = next(v for v in page['vulnerabilities'] if v['cve']['id'] == 'CVE-2099-0001')
        rec = nvd.normalize_cve(item)
        self.assertEqual(rec.payload['cwe_ids'], ['CWE-22'])
        res = store.ingest(builtin.ensure_source('nvd'), [rec])
        self.assertTrue(res.ok, res.error)
        doc = json.loads((CORE_FIX / 'CVE-2099-0001.json').read_bytes())
        sig = vulnrichment.normalize_adp({'cve': 'CVE-2099-0001', 'adp': vulnrichment.cisa_adp(doc)})
        self.assertEqual((sig.payload['ssvc_automatable'], sig.payload['ssvc_technical_impact']), ('yes', 'partial'))
        res = store.ingest(builtin.ensure_source('vulnrichment'), [sig])
        self.assertTrue(res.ok, res.error)
        t = Threat.objects.get(canonical_key='CVE-2099-0001')
        self.assertEqual((t.ssvc_automatable, t.ssvc_technical_impact, t.cwe_ids), ('yes', 'partial', ['CWE-22']))
        self.assertIn('ssvc_automatable', t.provenance)
        from threat_exposure.tests.test_ti_foundation import settings_on
        settings_on(threat_intel_enabled=True)
        r = self.login(self.su).get(reverse('threat_exposure:ti_threat', args=[t.pk]))
        self.assertContains(r, 'Weakness (CWE)')
        self.assertContains(r, 'CWE-22')
        self.assertContains(r, 'not endorsed or certified by the NVD')

    def test_cwe_parsing_is_strict(self):
        from threat_exposure.feeds import advisory_parse as P
        self.assertEqual(P.cwe_list(['cwe-79', 'NVD-CWE-noinfo', 'CWE-79', 'CWE-x', 'CWE-1021']),
                         ['CWE-79', 'CWE-1021'])
        self.assertEqual(P.cve5_cwes({'problemTypes': [{'descriptions': [{'cweId': 'CWE-287', 'type': 'CWE'}]}]}),
                         ['CWE-287'])


# --- 119.7: vendor prioritisation by customer inventory ------------------------------------------------------

class VendorPriorityTests(_Base):
    def test_vendor_in_inventory_runs_first(self):
        from unittest import mock
        from threat_exposure.sources import builtin, runner, vendor_priority
        IO.objects.create(organization=self.a, kind='firmware', vendor_reported='Fortinet, Inc.',
                          product_reported='FortiOS', observed_at=timezone.now())
        boosted = vendor_priority.boosted_sources()
        self.assertEqual(boosted, {'fortiguard_psirt': ('Fortinet', 1)})
        forti = builtin.ensure_source('fortiguard_psirt')
        redhat = builtin.ensure_source('csaf_redhat')
        for s in (forti, redhat):
            s.enabled = True
            s.save()
        self.assertEqual(vendor_priority.effective_priority(forti, boosted), forti.priority - vendor_priority.BOOST)
        self.assertLessEqual(vendor_priority.effective_priority(forti, boosted), redhat.priority)
        seen = []
        with mock.patch.object(runner, 'due', return_value=True), \
                mock.patch.object(runner, 'run_source', side_effect=lambda s, **k: seen.append(s.key)), \
                mock.patch.object(runner.registry, 'fetcher_for', return_value=object()):
            runner.run_due(kinds=['vendor'])
        self.assertEqual(seen[:2], ['fortiguard_psirt', 'csaf_redhat'])

    def test_source_page_flags_the_vendor(self):
        from threat_exposure.tests.test_ti_foundation import settings_on
        settings_on(threat_intel_enabled=True)
        IO.objects.create(organization=self.a, kind='software', vendor_reported='Microsoft',
                          product_reported='Exchange Server', observed_at=timezone.now())
        r = self.login(self.su).get(reverse('threat_exposure:ti_sources'))
        self.assertContains(r, 'Microsoft in customer inventories (1)')


# --- 119.24 / 119.25: observations from data existing integrations store ---------------------------------------

class InventoryEnrichmentTests(_Base):
    def setUp(self):
        super().setUp()
        from threat_exposure.tests.test_ti_foundation import settings_on
        settings_on(threat_intel_enabled=True, intel_impact_enabled=True)

    def run_job(self):
        out = StringIO()
        call_command('threat_intel_inventory', stdout=out)
        return out.getvalue()

    def rmm(self, provider):
        from integrations.models import RMMConnection
        return RMMConnection.objects.create(organization=self.a, name=provider, provider_type=provider,
                                            base_url='https://rmm.example.invalid', last_sync_status='success',
                                            last_sync_at=timezone.now())

    def test_ninjaone_fortinet_and_datto_sonicwall_give_firmware(self):
        from integrations.models import RMMDevice
        ninja, datto = self.rmm('ninjaone'), self.rmm('datto_rmm')
        RMMDevice.objects.create(organization=self.a, connection=ninja, external_id='n1', device_name='FW-HQ',
                                 device_type='network', manufacturer='Fortinet', model='FortiGate 60F',
                                 os_version='FortiOS 7.2.5')
        RMMDevice.objects.create(organization=self.a, connection=datto, external_id='d1', device_name='FW-BR',
                                 device_type='unknown', manufacturer='SonicWall', model='TZ370',
                                 os_version='SonicOS 7.0.1-5145')
        RMMDevice.objects.create(organization=self.a, connection=datto, external_id='d2', device_name='PC1',
                                 device_type='workstation', os_version='Windows 11')
        self.run_job()
        fw = {o.vendor_reported: o for o in IO.objects.filter(organization=self.a, is_current=True, kind='firmware',
                                                              adapter_key='rmm')}
        self.assertEqual(set(fw), {'Fortinet', 'SonicWall'})
        self.assertEqual((fw['Fortinet'].product_reported, fw['Fortinet'].version_reported), ('FortiOS', '7.2.5'))
        self.assertEqual((fw['SonicWall'].product_reported, fw['SonicWall'].version_reported),
                         ('SonicOS', '7.0.1-5145'))
        self.assertTrue(IO.objects.filter(organization=self.a, kind='os', product_reported='Windows 11').exists())
        self.assertFalse(IO.objects.filter(organization=self.b).exists())

    def test_endpoint_protection_observations_and_stale_source(self):
        srv = Asset.objects.create(organization=self.a, name='SRV1', asset_type='server')
        eps = EndpointProtectionState.objects.create(
            organization=self.a, asset=srv, product='SentinelOne', product_kind='edr',
            protection_states=['installed', 'running'], provenance='integration_observed',
            observed_at=timezone.now(), source_connected=True)
        self.run_job()
        o = IO.objects.get(organization=self.a, is_current=True, kind='protection', adapter_key='endpoint_protection')
        self.assertEqual((o.product_reported, o.asset_id, o.is_stale()), ('SentinelOne', srv.pk, False))
        EndpointProtectionState.objects.filter(pk=eps.pk).update(source_connected=False,
                                                                 updated_at=timezone.now() + timedelta(minutes=1))
        self.run_job()
        o.refresh_from_db()
        self.assertTrue(o.is_current)
        self.assertTrue(o.is_stale())

    def test_backup_product_on_confirmed_systems_only(self):
        from backup_monitoring.models import BackupConnection, ProtectedSystem
        srv = Asset.objects.create(organization=self.a, name='SRV1', asset_type='server')
        conn = BackupConnection.objects.create(organization=self.a, provider='pbs', name='PBS',
                                               last_poll_at=timezone.now(), last_poll_status='ok')
        ProtectedSystem.objects.create(connection=conn, customer=self.a, asset=srv, name='srv1', external_id='vm/1',
                                       match_state='confirmed')
        ProtectedSystem.objects.create(connection=conn, customer=self.a, suggested_asset=srv, name='srv1b',
                                       external_id='vm/2', match_state='suggested')
        self.run_job()
        rows = IO.objects.filter(organization=self.a, is_current=True, adapter_key='backup_systems')
        self.assertEqual(rows.count(), 1)
        self.assertEqual((rows[0].vendor_reported, rows[0].product_reported, rows[0].version_reported),
                         ('Proxmox', 'Proxmox Backup Server', ''))


# --- 119.8: custom news and TAXII sources through the "Add a source" form ------------------------------------

class CustomNewsSourceTests(_Base):
    def test_news_and_taxii_fetchers_are_offered_and_resolve(self):
        from threat_exposure.feeds import registry as feed_registry, rss, taxii
        from threat_exposure.models import IntelSource
        from threat_exposure.sources import registry
        from threat_exposure.tests.test_ti_foundation import settings_on
        keys = {k: kind for k, _l, kind in feed_registry.custom_fetchers()}
        self.assertEqual((keys.get('news_rss'), keys.get('taxii')), ('news', 'taxii'))
        settings_on(threat_intel_enabled=True)
        r = self.login(self.su).post(reverse('threat_exposure:ti_source_add'), {
            'key': 'my-cert-feed', 'label': 'My CERT feed', 'url': 'https://feeds.example.com/rss.xml',
            'auth_mode': 'none', 'category': 'News', 'trust_level': 'medium', 'priority': 150,
            'poll_interval_minutes': 360, 'rate_limit_per_minute': 6, 'fetcher': 'news_rss'})
        self.assertEqual(r.status_code, 302, getattr(r, 'context', None) and r.context['form'].errors)
        src = IntelSource.objects.get(key='my-cert-feed')
        self.assertEqual((src.kind, src.enabled), ('news', False))
        self.assertIsInstance(registry.fetcher_for(src), rss.NewsRssConnector)
        self.assertTrue(taxii.TaxiiConnector.custom_ok)
