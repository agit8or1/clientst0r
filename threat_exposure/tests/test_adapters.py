"""118.24 integration adapters: mapping of stored integration data to
observations, stale and disconnected sources (scenario 6), conflict detection
without overwrite and audited resolution, the switch, isolation, and the
pages."""
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from assets.models import Asset
from audit.models import AuditLog
from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE
from threat_exposure import inputs as te_inputs
from threat_exposure.adapters import REGISTRY, SECTION_18, STATE_PLANNED, available, conflicts, evidence, runner
from threat_exposure.models import (AdapterRun, ControlAssessment, ControlDefinition, ExternalService, Observation,
                                    ObservationConflict, ThreatExposureSettings)
from threat_exposure.scoring import compute

from ._coverage_base import m365, mfa_policy
from .test_foundation import make_tech, set_system

POP = 'Microsoft 365: all users'
EDR = 'monitoring-edr-monitoring'


def adapters_on(on=True):
    st = ThreatExposureSettings.get()
    st.integration_adapters_enabled = on
    st.save()


def vendor(org, name='S1', synced_ago=timedelta(minutes=5), category='edr', **kw):
    from security_alerts.models import SecurityVendorConnection
    return SecurityVendorConnection.objects.create(
        organization=org, client_org=org, name=name, provider='sentinelone' if category == 'edr' else 'fortinet',
        category=category, last_sync_at=timezone.now() - synced_ago if synced_ago is not None else None,
        last_sync_status='ok', **kw)


def ca(org, key, **filters):
    return ControlAssessment.objects.filter(organization=org, control__key=key, **filters).first()


def engine_status(org, key):
    result = compute(te_inputs.build_inputs(org))
    for cat in result.categories:
        for c in cat.controls:
            if c.control_id == key:
                return c
    return None


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AdapterBase(TestCase):
    def setUp(self):
        set_system(threat_exposure_enabled=True, backup_monitoring_enabled=True)
        available()  # load the registry before a test patches it
        adapters_on()
        self.a = Organization.objects.create(name='AD-A', slug='ad-a')
        self.b = Organization.objects.create(name='AD-B', slug='ad-b')
        self.su = User.objects.create_superuser('ad-su', 'su@example.invalid', 'pw')

    def run_for(self, org=None, keys=None, user=None):
        return runner.run_customer(org or self.a, keys=keys, user=user)

    def answer(self, key, state, provenance='technician_verified', org=None):
        row = ControlAssessment(organization=org or self.a, control=ControlDefinition.objects.get(key=key),
                                state=state, provenance=provenance, observed_at=timezone.now())
        row.save()
        return row


class RegistryTests(TestCase):
    def test_every_section_18_source_is_listed_and_planned_ones_have_no_adapter(self):
        keys = {a.key for a in available()}
        names = {n for n, *_ in SECTION_18}
        for required in ('Rem0te', 'OPNMGR', 'm0nitor', 'Microsoft 365', 'Microsoft Entra', 'Microsoft Intune',
                         'Microsoft Defender', 'SentinelOne', 'NinjaOne', 'Other RMM platforms',
                         'Other EDR platforms', 'Firewall management platforms', 'DNS filtering platforms',
                         'Secure web gateways', 'Email security providers', 'Backup platforms',
                         'Vulnerability management platforms', 'SIEM and SOC platforms', 'Future WAF integrations'):
            self.assertIn(required, names)
        for name, adapter_keys, state, note in SECTION_18:
            self.assertTrue(note, name)
            self.assertEqual(state == STATE_PLANNED, not adapter_keys, name)
            self.assertLessEqual(set(adapter_keys), keys, name)
        self.assertIn('customer360_security', REGISTRY)

    def test_switch_is_off_by_default(self):
        self.assertFalse(ThreatExposureSettings.get().integration_adapters_enabled)


class MappingTests(AdapterBase):
    def test_microsoft_365_identity(self):
        m365(self.a, users=20, policies=[mfa_policy()])
        res = self.run_for(keys=['identity_local'])
        self.assertGreaterEqual(res['identity_local']['updated'], 1)
        row = ca(self.a, 'identity-mfa-enforcement', population=POP)
        self.assertEqual((row.state, row.provenance, row.source_connected), ('enabled_unverified',
                                                                            'integration_observed', True))
        obs = Observation.objects.get(organization=self.a, control_assessment=row, superseded_by__isnull=True)
        self.assertEqual((obs.adapter_key, obs.source, obs.normalized_status), ('identity_local', 'integration',
                                                                              'enabled_unverified'))
        self.assertIsNotNone(obs.last_sync_at)
        self.assertIsNotNone(obs.fresh_until)
        self.assertIn('integrations.M365Connection', obs.evidence_reference)
        run = AdapterRun.objects.get(organization=self.a, adapter_key='identity_local')
        self.assertTrue(run.ok)
        self.assertTrue(run.sources and run.sources[0]['connected'])

    def test_rmm_device_management_and_detections(self):
        from integrations.models import RMMConnection, RMMDevice
        conn = RMMConnection.objects.create(organization=self.a, name='Datto', provider_type='datto_rmm',
                                            base_url='https://rmm.example.invalid', is_active=True,
                                            last_sync_at=timezone.now(), last_sync_status='success')
        srv = Asset.objects.create(organization=self.a, name='SRV-01', asset_type='server')
        RMMDevice.objects.create(organization=self.a, connection=conn, external_id='SRV-01', device_name='SRV-01',
                                 device_type='server', linked_asset=srv, is_online=True,
                                 raw_data={'antivirus': {'antivirusProduct': 'Microsoft Defender Antivirus',
                                                         'antivirusStatus': 'RunningAndUpToDate'}},
                                 last_seen=timezone.now() - timedelta(hours=1),
                                 data_refreshed_at=timezone.now() - timedelta(hours=1))
        self.run_for(keys=['endpoint_local'])
        live = Observation.objects.filter(organization=self.a, adapter_key='endpoint_local',
                                          superseded_by__isnull=True)
        self.assertTrue(live.exists())
        self.assertTrue(all(o.source == 'integration' for o in live))
        self.assertTrue(AdapterRun.objects.get(organization=self.a, adapter_key='endpoint_local').sources)

    @mock.patch('customer360.domain_discovery.discover_dns', side_effect=AssertionError('no DNS lookups'))
    def test_domains_and_dns(self, _dns):
        from customer360.models import CustomerDomain, DomainObservation
        d = CustomerDomain.objects.create(organization=self.a, name='good.example')
        DomainObservation.objects.create(domain=d, source='dns', status='ok', observed_at=timezone.now(),
                                         parsed={'exists': True, 'mx': ['mx.example.invalid'],
                                                 'spf': 'v=spf1 -all', 'spf_records': ['v=spf1 -all'],
                                                 'dmarc': '', 'dkim': {}})
        self.run_for(keys=['email_local'])
        row = ca(self.a, 'email-spf')
        self.assertEqual(row.provenance, 'integration_observed')
        self.assertTrue(Observation.objects.filter(control_assessment=row, adapter_key='email_local').exists())

    def test_website_monitor_certificate(self):
        from monitoring.models import WebsiteMonitor
        svc = ExternalService.objects.create(organization=self.a, name='Portal', app_type='employee_portal')
        m = WebsiteMonitor.objects.create(organization=self.a, name='Portal', url='https://p.example.invalid',
                                          ssl_expires_at=timezone.now() + timedelta(days=60),
                                          last_checked_at=timezone.now() - timedelta(hours=1))
        svc.website_monitors.add(m)
        self.run_for(keys=['website_monitor'])
        row = ControlAssessment.objects.get(organization=self.a, external_service=svc,
                                            control__key='external-exposure-certificate-validity')
        self.assertEqual((row.provenance, row.source_connected), ('integration_observed', True))
        obs = Observation.objects.get(control_assessment=row, adapter_key='website_monitor')
        self.assertEqual(obs.external_service, svc)

    def test_backup_monitoring(self):
        from backup_monitoring.models import BackupConnection, BackupJob, ProtectedSystem
        from customer360.models import BackupPlan
        srv = Asset.objects.create(organization=self.a, name='SRV-1', asset_type='server')
        plan = BackupPlan.objects.create(organization=self.a, name='Nightly', provider_name='restic',
                                         expected_frequency_hours=24)
        plan.protected_assets.set([srv])
        conn = BackupConnection.objects.create(organization=self.a, provider='restic', name='restic',
                                               last_poll_at=timezone.now())
        system = ProtectedSystem.objects.create(connection=conn, customer=self.a, asset=srv, name='SRV-1',
                                                external_id='sys-1')
        BackupJob.objects.create(connection=conn, organization=self.a, system=system, external_id='job-1',
                                 name='job', last_run_at=timezone.now(), last_status='success',
                                 last_success_at=timezone.now() - timedelta(hours=1))
        self.run_for(keys=['prefill.backup'])
        row = ca(self.a, 'backup-recent-successful-backup')
        self.assertEqual((row.state, row.provenance), ('verified_effective', 'integration_observed'))
        self.assertTrue(Observation.objects.filter(control_assessment=row, adapter_key='prefill.backup').exists())

    def test_security_vendor_connections(self):
        vendor(self.a)
        self.run_for(keys=['prefill.monitoring'])
        row = ca(self.a, EDR)
        self.assertEqual((row.state, row.provenance, row.source_connected), ('enabled_unverified',
                                                                            'integration_observed', True))

    def test_network_configuration(self):
        from assets.models import Relationship

        from .test_network import make_location
        loc = make_location(self.a)
        fw = Asset.objects.create(organization=self.a, name='FW-1', asset_type='firewall', manufacturer='Acme',
                                  model='X100', firmware_version='7.2', firmware_latest='7.2',
                                  firmware_checked_at=timezone.now())
        Relationship.objects.create(organization=self.a, source_type='asset', source_id=fw.pk,
                                    target_type='location', target_id=loc.pk)
        self.run_for(keys=['network_local'])
        row = ControlAssessment.objects.get(organization=self.a, location=loc,
                                            control__title='Firewall firmware current',
                                            control__category='internal_network')
        self.assertEqual(row.provenance, 'integration_observed')
        self.assertTrue(Observation.objects.filter(control_assessment=row, adapter_key='network_local').exists())

    def test_customer360_security_profile(self):
        from customer360.models import SecurityControl
        SecurityControl.objects.create(organization=self.a, area='awareness_training', configured_state='configured')
        SecurityControl.objects.create(organization=self.a, area='cyber_insurance')  # unknown: nothing
        self.run_for(keys=['customer360_security'])
        row = ca(self.a, 'human-security-awareness-training')
        self.assertEqual((row.state, row.provenance, row.source_connected), ('enabled_unverified', 'manual', None))
        obs = Observation.objects.get(control_assessment=row)
        self.assertEqual(obs.source, 'clientst0r_record')
        self.assertIsNone(ca(self.a, 'governance-cyber-insurance'))

    def test_standalone_without_integrations_writes_nothing(self):
        res = self.run_for()
        self.assertFalse(ControlAssessment.objects.filter(organization=self.a).exists())
        self.assertFalse(Observation.objects.filter(organization=self.a).exists())
        self.assertEqual(AdapterRun.objects.filter(organization=self.a).count(), len(REGISTRY))
        self.assertTrue(all(not v.get('error') for k, v in res.items() if k != 'conflicts'))

    def test_rerun_without_change_adds_no_observation(self):
        vendor(self.a)
        self.run_for(keys=['prefill.monitoring'])
        n = Observation.objects.filter(organization=self.a).count()
        self.run_for(keys=['prefill.monitoring'])
        self.assertEqual(Observation.objects.filter(organization=self.a).count(), n)

    def test_failing_adapter_does_not_block_the_others(self):
        vendor(self.a)
        from dataclasses import replace

        def boom(org, now):
            raise RuntimeError('boom')
        with mock.patch.dict(REGISTRY, {'identity_local': replace(REGISTRY['identity_local'], observe=boom)}):
            res = self.run_for()
        self.assertIn('boom', res['identity_local']['error'])
        self.assertFalse(AdapterRun.objects.get(organization=self.a, adapter_key='identity_local').ok)
        self.assertIsNotNone(ca(self.a, EDR))


class OutageTests(AdapterBase):
    """Spec scenario 6: an integration outage never marks a control healthy."""

    def test_source_going_stale_makes_controls_stale_and_keeps_history(self):
        conn = m365(self.a, users=10, policies=[mfa_policy()])
        self.run_for(keys=['identity_local'])
        row = ca(self.a, 'identity-mfa-enforcement', population=POP)
        self.assertNotEqual(engine_status(self.a, 'identity-mfa-enforcement').status, 'stale')
        first = Observation.objects.get(control_assessment=row, superseded_by__isnull=True)
        old_sync = timezone.now() - timedelta(days=12)
        type(conn).objects.filter(pk=conn.pk).update(last_sync_at=old_sync)
        self.run_for(keys=['identity_local'])
        row.refresh_from_db()
        self.assertIs(row.source_connected, False)
        self.assertEqual(row.display_state, 'stale')
        c = engine_status(self.a, 'identity-mfa-enforcement')
        self.assertEqual(c.status, 'stale')
        self.assertNotEqual(c.status, 'effective')
        first.refresh_from_db()
        self.assertIsNotNone(first.superseded_by_id)  # superseded, never erased
        newest = Observation.objects.get(control_assessment=row, superseded_by__isnull=True)
        self.assertEqual(newest.last_sync_at.date(), old_sync.date())
        self.assertLessEqual(newest.fresh_until, timezone.now())

    def test_disconnected_source(self):
        vendor(self.a, synced_ago=None)  # never synced
        self.run_for(keys=['prefill.monitoring'])
        row = ca(self.a, EDR)
        self.assertIs(row.source_connected, False)
        self.assertEqual(engine_status(self.a, EDR).status, 'stale')

    def test_expired_observation_is_stale_before_the_next_run(self):
        vendor(self.a)
        self.run_for(keys=['prefill.monitoring'])
        self.assertNotEqual(engine_status(self.a, EDR).status, 'stale')
        Observation.objects.filter(organization=self.a, adapter_key='prefill.monitoring').update(
            fresh_until=timezone.now() - timedelta(minutes=1))
        cr = [c for c in te_inputs.build_inputs(self.a).controls if c.control_id == EDR][0]
        self.assertIs(cr.source_connected, False)
        self.assertEqual(engine_status(self.a, EDR).status, 'stale')

    def test_status_page_shows_stale_source_and_last_sync(self):
        vendor(self.a, synced_ago=timedelta(days=3))
        self.run_for(keys=['prefill.monitoring'])
        self.client.force_login(self.su)
        r = self.client.get(reverse('threat_exposure:adapters_status', args=[self.a.pk]))
        self.assertContains(r, 'Stale or disconnected')
        self.assertContains(r, 'S1 (EDR)')


class ConflictTests(AdapterBase):
    def test_conflict_detected_without_overwriting_the_answer(self):
        row = self.answer(EDR, 'missing')
        vendor(self.a)
        res = self.run_for(keys=['prefill.monitoring'])
        row.refresh_from_db()
        self.assertEqual((row.state, row.provenance), ('missing', 'technician_verified'))
        self.assertEqual(res['prefill.monitoring']['kept'], 1)
        c = ObservationConflict.objects.get(organization=self.a, control_assessment=row)
        self.assertEqual((c.kind, c.status, c.recorded_state, c.observed_state),
                         ('answer', 'open', 'missing', 'enabled_unverified'))
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_conflict_detected').exists())
        # A technician-verified answer keeps its confidence; an unverified one is capped.
        cr = [x for x in te_inputs.build_inputs(self.a).controls if x.control_id == EDR][0]
        self.assertEqual(cr.state, 'missing')
        self.assertGreater(cr.evidence_confidence, evidence.CONFLICT_CONFIDENCE)
        ControlAssessment.objects.filter(pk=row.pk).update(provenance='manual')
        cr = [x for x in te_inputs.build_inputs(self.a).controls if x.control_id == EDR][0]
        self.assertEqual((cr.state, cr.evidence_confidence), ('missing', evidence.CONFLICT_CONFIDENCE))

    def test_keep_answer_needs_permission_and_reason_and_is_audited(self):
        row = self.answer(EDR, 'missing')
        vendor(self.a)
        self.run_for(keys=['prefill.monitoring'])
        c = ObservationConflict.objects.get(control_assessment=row)
        l1 = make_tech('ad-l1', 'tech_l1', [self.a])
        with self.assertRaises(PermissionDenied):
            conflicts.resolve(l1, c, 'keep', 'x')
        l2 = make_tech('ad-l2', 'tech_l2', [self.a])
        with self.assertRaises(ValidationError):
            conflicts.resolve(l2, c, 'keep', '')
        conflicts.resolve(l2, c, 'keep', 'The console counts a decommissioned tenant.')
        c.refresh_from_db()
        self.assertEqual((c.status, c.resolution, c.resolved_by), ('resolved', 'kept_answer', l2))
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_conflict_resolved').exists())
        row.refresh_from_db()
        self.assertEqual(row.state, 'missing')
        self.run_for(keys=['prefill.monitoring'])  # the same disagreement is not raised again
        self.assertFalse(ObservationConflict.objects.filter(control_assessment=row, status='open').exists())

    def test_accept_observation_sets_the_row_and_later_runs_keep_it_current(self):
        row = self.answer(EDR, 'missing', provenance='manual')
        conn = vendor(self.a)
        self.run_for(keys=['prefill.monitoring'])
        c = ObservationConflict.objects.get(control_assessment=row)
        conflicts.resolve(self.su, c, 'accept')
        row.refresh_from_db()
        self.assertEqual((row.state, row.provenance, row.source_connected), ('enabled_unverified',
                                                                            'integration_observed', True))
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_control_answered',
                                                object_id=row.pk).exists())
        type(conn).objects.filter(pk=conn.pk).update(last_sync_at=timezone.now() - timedelta(days=5))
        self.run_for(keys=['prefill.monitoring'])
        row.refresh_from_db()
        self.assertIs(row.source_connected, False)
        self.assertFalse(ObservationConflict.objects.filter(control_assessment=row, status='open').exists())

    def test_conflict_cleared_when_the_answer_agrees(self):
        row = self.answer(EDR, 'missing')
        vendor(self.a)
        self.run_for(keys=['prefill.monitoring'])
        row.state = 'enabled_unverified'
        row.save()
        self.run_for(keys=['prefill.monitoring'])
        c = ObservationConflict.objects.get(control_assessment=row)
        self.assertEqual((c.status, c.resolution), ('cleared', 'agreed'))

    def test_two_sources_disagree(self):
        row = self.answer(EDR, 'unknown', provenance='unknown')
        now = timezone.now()
        for key, state in (('prefill.monitoring', 'enabled_unverified'), ('other_edr', 'failed')):
            Observation.objects.create(organization=self.a, control=row.control, control_assessment=row,
                                       source='integration', adapter_key=key, normalized_status=state,
                                       observed_at=now, fresh_until=now + timedelta(days=7),
                                       raw_payload={'source_connected': True})
        found = conflicts.detect(self.a)
        self.assertEqual(found['opened'], 1)
        c = ObservationConflict.objects.get(control_assessment=row)
        self.assertEqual((c.kind, c.adapter_key, c.other_adapter_key), ('sources', 'other_edr', 'prefill.monitoring'))

    def test_stale_source_raises_no_conflict(self):
        row = self.answer(EDR, 'missing')
        vendor(self.a, synced_ago=timedelta(days=3))
        self.run_for(keys=['prefill.monitoring'])
        self.assertFalse(ObservationConflict.objects.filter(control_assessment=row).exists())

    def test_conflict_banner_on_the_control_page(self):
        row = self.answer(EDR, 'missing')
        vendor(self.a)
        self.run_for(keys=['prefill.monitoring'])
        from django.template import Context, Template
        html = Template('{% load threat_adapters %}{% te_control_conflicts row %}').render(Context({'row': row}))
        self.assertIn('integration conflict', html)


class SwitchTests(AdapterBase):
    def test_command_idle_when_switch_or_module_off(self):
        vendor(self.a)
        adapters_on(False)
        out = StringIO()
        call_command('threat_exposure_adapters', stdout=out)
        self.assertIn('Integration adapters are off', out.getvalue())
        self.assertFalse(AdapterRun.objects.exists())
        set_system(threat_exposure_enabled=False)
        out = StringIO()
        call_command('threat_exposure_adapters', stdout=out)
        self.assertIn('off; nothing to do', out.getvalue())
        self.assertEqual(runner.run_all(), 0)

    def test_command_runs_every_customer_when_on(self):
        vendor(self.a)
        vendor(self.b, 'B1')
        out = StringIO()
        call_command('threat_exposure_adapters', stdout=out)
        self.assertIn('customer(s) read', out.getvalue())
        self.assertIsNotNone(ca(self.a, EDR))
        self.assertIsNotNone(ca(self.b, EDR))

    def test_refresh_button_refused_with_switch_off(self):
        vendor(self.a)
        adapters_on(False)
        self.client.force_login(self.su)
        r = self.client.post(reverse('threat_exposure:adapters_refresh', args=[self.a.pk]), follow=True)
        self.assertContains(r, 'Integration adapters are off')
        self.assertIsNone(ca(self.a, EDR))

    def test_refresh_button_runs_with_switch_on(self):
        vendor(self.a)
        self.client.force_login(self.su)
        r = self.client.post(reverse('threat_exposure:adapters_refresh', args=[self.a.pk]), follow=True)
        self.assertContains(r, 'Read stored integration data')
        self.assertIsNotNone(ca(self.a, EDR))
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_adapters_run').exists())


class IsolationAndPageTests(AdapterBase):
    def test_other_customers_data_never_observed(self):
        vendor(self.b, 'B EDR')
        self.run_for()
        self.assertIsNone(ca(self.a, EDR))
        self.assertFalse(Observation.objects.filter(organization=self.a).exists())

    def test_scoped_technician_never_reaches_another_customer(self):
        row = self.answer(EDR, 'missing', org=self.b)
        vendor(self.b)
        self.run_for(org=self.b)
        c = ObservationConflict.objects.get(organization=self.b)
        tech = make_tech('ad-tech', 'tech_l2', [self.a])
        self.client.force_login(tech)
        self.assertEqual(self.client.get(reverse('threat_exposure:adapters_status', args=[self.a.pk])).status_code,
                         200)
        for url in (reverse('threat_exposure:adapters_status', args=[self.b.pk]),
                    reverse('threat_exposure:adapters_conflicts', args=[self.b.pk]),
                    reverse('threat_exposure:adapters_conflict', args=[self.b.pk, c.pk]),
                    reverse('threat_exposure:adapters_conflict', args=[self.a.pk, c.pk]),
                    reverse('threat_exposure:adapters_control', args=[self.a.pk, row.pk])):
            self.assertEqual(self.client.get(url).status_code, 404, url)
        r = self.client.post(reverse('threat_exposure:adapters_conflict', args=[self.a.pk, c.pk]),
                             {'action': 'accept'})
        self.assertEqual(r.status_code, 404)
        c.refresh_from_db()
        self.assertEqual(c.status, 'open')

    def test_pages_render_and_resolve_through_the_page(self):
        row = self.answer(EDR, 'missing')
        vendor(self.a)
        self.run_for()
        c = ObservationConflict.objects.get(control_assessment=row)
        self.client.force_login(self.su)
        for name, args in (('adapters_status', [self.a.pk]), ('adapters_conflicts', [self.a.pk]),
                           ('adapters_conflict', [self.a.pk, c.pk]), ('adapters_control', [self.a.pk, row.pk])):
            r = self.client.get(reverse(f'threat_exposure:{name}', args=args))
            self.assertEqual(r.status_code, 200, name)
        self.assertContains(self.client.get(reverse('threat_exposure:adapters_conflicts', args=[self.a.pk])),
                            'Needs review (1)')
        r = self.client.post(reverse('threat_exposure:adapters_conflict', args=[self.a.pk, c.pk]),
                             {'action': 'keep', 'note': ''})
        self.assertContains(r, 'Say why')
        r = self.client.post(reverse('threat_exposure:adapters_conflict', args=[self.a.pk, c.pk]),
                             {'action': 'keep', 'note': 'Checked in the console.'}, follow=True)
        self.assertContains(r, 'Recorded answer kept')

    def test_l1_cannot_resolve_or_refresh_without_permission(self):
        row = self.answer(EDR, 'missing')
        vendor(self.a)
        self.run_for()
        c = ObservationConflict.objects.get(control_assessment=row)
        l1 = make_tech('ad-l1b', 'tech_l1', [self.a])
        self.client.force_login(l1)
        r = self.client.post(reverse('threat_exposure:adapters_conflict', args=[self.a.pk, c.pk]),
                             {'action': 'keep', 'note': 'x'})
        self.assertEqual(r.status_code, 403)
        self.assertNotContains(self.client.get(reverse('threat_exposure:adapters_conflict',
                                                       args=[self.a.pk, c.pk])), 'name="action"')

    def test_registry_needs_install_permission(self):
        self.client.force_login(self.su)
        r = self.client.get(reverse('threat_exposure:adapters_registry'))
        self.assertContains(r, 'Planned: not available')
        self.assertContains(r, 'OPNMGR')
        tech = make_tech('ad-reg', 'tech_l2', [self.a])
        self.client.force_login(tech)
        self.assertEqual(self.client.get(reverse('threat_exposure:adapters_registry')).status_code, 403)

    def test_module_off_hides_the_pages(self):
        set_system(threat_exposure_enabled=False)
        self.client.force_login(self.su)
        self.assertEqual(self.client.get(reverse('threat_exposure:adapters_status', args=[self.a.pk])).status_code,
                         404)
