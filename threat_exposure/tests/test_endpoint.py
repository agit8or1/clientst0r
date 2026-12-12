"""118.8 endpoint and server security: the protection ladder per product and
asset, EDR installed but unverified (spec scenario 4), stale definitions,
failed patches and silent agents as finding candidates, escalation,
disconnected sources (scenario 6), unsupported operating systems, MDM,
freshness thresholds, and the endpoint pages."""
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from assets.models import Asset
from audit.models import AuditLog
from threat_exposure.coverage import prefill_endpoint, refresh
from threat_exposure.models import EndpointFreshnessPolicy, EndpointProtectionState, Observation

from ._coverage_base import CoverageBase, engine_control, row


class EndpointBase(CoverageBase):
    def setUp(self):
        super().setUp()
        from integrations.models import RMMConnection
        self.conn = RMMConnection.objects.create(organization=self.a, name='Datto', provider_type='datto_rmm',
                                                 base_url='https://rmm.example.invalid', is_active=True,
                                                 last_sync_at=timezone.now(), last_sync_status='success')
        self.server = Asset.objects.create(organization=self.a, name='SRV-01', asset_type='server',
                                           os_name='Windows Server 2022')

    def device(self, asset=None, name='SRV-01', device_type='server', av=None, patch=None, last_seen=None,
               refreshed=None, conn=None, **raw):
        from integrations.models import RMMDevice
        now = timezone.now()
        data = dict(raw)
        if av is not None:
            data['antivirus'] = av
        if patch is not None:
            data['patchManagement'] = {'patchStatus': patch}
        return RMMDevice.objects.create(
            organization=self.a, connection=conn or self.conn, external_id=name, device_name=name,
            device_type=device_type, linked_asset=asset, raw_data=data, is_online=True,
            last_seen=last_seen if last_seen is not None else now - timedelta(hours=1),
            data_refreshed_at=refreshed if refreshed is not None else now - timedelta(hours=1))


class ProtectionLadderTests(EndpointBase):
    def test_edr_installed_without_verification_gets_no_full_credit(self):
        """Spec scenario 4."""
        EndpointProtectionState.objects.create(organization=self.a, asset=self.server, product='SentinelOne',
                                               product_kind='edr', protection_states=['purchased', 'installed'],
                                               provenance='manual', is_server=True, endpoint_name='SRV-01')
        refresh.run('endpoint', self.a, self.su)
        r = row(self.a, 'endpoint-edr-coverage', asset=self.server)
        self.assertEqual(r.protection_states, ['purchased', 'installed'])
        c, _r = engine_control(self.a, 'endpoint-edr-coverage', ['endpoint'], scope_id=f'asset:{self.server.pk}')
        self.assertAlmostEqual(c.credit, 0.25, places=3)
        self.assertNotEqual(c.status, 'effective')

    def test_stale_definitions_on_server_is_a_finding_candidate(self):
        self.device(self.server, av={'antivirusProduct': 'Microsoft Defender Antivirus',
                                     'antivirusStatus': 'RunningAndNotUpToDate'})
        refresh.run('endpoint', self.a, self.su)
        eps = EndpointProtectionState.objects.get(organization=self.a, asset=self.server)
        self.assertEqual(eps.protection_states, ['installed', 'running', 'reporting'])
        self.assertTrue(eps.definitions_out_of_date)
        self.assertTrue(eps.finding_candidate)
        self.assertIn('definitions_out_of_date', eps.candidate_reasons)
        self.assertEqual(eps.candidate_severity, 'high')
        cand = list(prefill_endpoint.finding_candidates(self.a))
        self.assertEqual(len(cand), 1)
        self.assertTrue(cand[0].raw_payload['finding_candidate'])
        self.assertEqual(cand[0].asset, self.server)
        self.assertEqual(cand[0].control.key, 'endpoint-security-intelligence-up-to-date')
        agg = row(self.a, 'endpoint-security-intelligence-up-to-date')
        self.assertEqual((agg.coverage_numerator, agg.coverage_denominator, agg.state), (0, 1, 'failed'))
        c, _r = engine_control(self.a, 'endpoint-antivirus-coverage', ['endpoint'],
                               scope_id=f'asset:{self.server.pk}')
        self.assertAlmostEqual(c.credit, 0.5, places=3)  # ladder stops at reporting

    def test_healthy_product_has_no_candidate_and_updated_ladder(self):
        self.device(self.server, av={'antivirusProduct': 'Microsoft Defender Antivirus',
                                     'antivirusStatus': 'RunningAndUpToDate'}, patch='FullyPatched')
        refresh.run('endpoint', self.a, self.su)
        eps = EndpointProtectionState.objects.get(organization=self.a, asset=self.server)
        self.assertEqual(eps.protection_states, ['installed', 'running', 'reporting', 'updated'])
        self.assertFalse(eps.finding_candidate)
        agg = row(self.a, 'endpoint-antivirus-coverage')
        self.assertEqual((agg.coverage_numerator, agg.coverage_denominator), (1, 1))
        self.assertEqual(agg.provenance, 'integration_observed')
        self.assertFalse(prefill_endpoint.finding_candidates(self.a).exists())

    def test_technician_rungs_survive_refresh(self):
        self.device(self.server, av={'antivirusProduct': 'Defender', 'antivirusStatus': 'RunningAndUpToDate'})
        refresh.run('endpoint', self.a, self.su)
        eps = EndpointProtectionState.objects.get(organization=self.a, asset=self.server)
        eps.protection_states = eps.protection_states + ['configured', 'licensed']
        eps.save()
        refresh.run('endpoint', self.a, self.su)
        eps.refresh_from_db()
        self.assertEqual(eps.protection_states, ['licensed', 'installed', 'running', 'reporting', 'updated',
                                                 'configured'])

    def test_failed_patches_and_silent_agent_raise_candidates(self):
        self.device(self.server, patch='InstallError', last_seen=timezone.now() - timedelta(days=3))
        refresh.run('endpoint', self.a, self.su)
        cand = prefill_endpoint.finding_candidates(self.a).get()
        self.assertEqual(set(cand.raw_payload['reasons']), {'agent_silent', 'failed_updates'})
        failed = row(self.a, 'endpoint-no-failed-updates')
        self.assertEqual((failed.coverage_numerator, failed.state), (0, 'failed'))
        comm = row(self.a, 'endpoint-agent-communication-current')
        self.assertEqual(comm.coverage_numerator, 0)

    def test_workstations_only_with_the_policy_switch(self):
        pc = Asset.objects.create(organization=self.a, name='PC-1', asset_type='desktop')
        self.device(pc, name='PC-1', device_type='workstation', patch='InstallError')
        refresh.run('endpoint', self.a, self.su)
        self.assertFalse(prefill_endpoint.finding_candidates(self.a).exists())
        EndpointFreshnessPolicy.objects.create(pk=1, flag_workstations=True)
        refresh.run('endpoint', self.a, self.su)
        cand = prefill_endpoint.finding_candidates(self.a).get()
        self.assertEqual(cand.raw_payload['severity'], 'medium')

    def test_escalation_and_clearing(self):
        dev = self.device(self.server, patch='InstallError')
        refresh.run('endpoint', self.a, self.su)
        first = prefill_endpoint.finding_candidates(self.a).get()
        self.assertFalse(first.raw_payload['escalated'])
        # Time passes: the candidate has been open for longer than the escalation period.
        payload = dict(first.raw_payload, first_flagged_at=(timezone.now() - timedelta(days=30)).isoformat())
        Observation.objects.filter(pk=first.pk).update(raw_payload=payload)
        refresh.run('endpoint', self.a, self.su)
        cand = prefill_endpoint.finding_candidates(self.a).get()
        self.assertNotEqual(cand.pk, first.pk)
        self.assertTrue(cand.raw_payload['escalated'])
        self.assertEqual(cand.raw_payload['severity'], 'critical')
        dev.raw_data = {'patchManagement': {'patchStatus': 'FullyPatched'}}
        dev.save()
        refresh.run('endpoint', self.a, self.su)
        self.assertFalse(prefill_endpoint.finding_candidates(self.a).exists())
        self.assertTrue(Observation.objects.filter(organization=self.a, adapter_key='endpoint_candidates',
                                                   raw_payload__cleared=True).exists())

    def test_disconnected_rmm_never_healthy_and_never_a_candidate(self):
        """Spec scenario 6."""
        self.conn.is_active = False
        self.conn.save()
        self.device(self.server, av={'antivirusProduct': 'Defender', 'antivirusStatus': 'RunningAndUpToDate'},
                    last_seen=timezone.now() - timedelta(days=5))
        refresh.run('endpoint', self.a, self.su)
        eps = EndpointProtectionState.objects.get(organization=self.a, asset=self.server)
        self.assertNotIn('reporting', eps.protection_states)
        self.assertFalse(eps.finding_candidate)
        agg = row(self.a, 'endpoint-agent-communication-current')
        self.assertFalse(agg.source_connected)
        c, _r = engine_control(self.a, 'endpoint-agent-communication-current', ['endpoint'])
        self.assertEqual(agg.state, 'unknown')  # old data from a disconnected source is not a failure
        self.assertIn(c.status, ('stale', 'unknown'))
        self.assertLessEqual(c.credit, 0.2)

    def test_stale_rmm_data_is_stale(self):
        self.device(self.server, av={'antivirusProduct': 'Defender', 'antivirusStatus': 'RunningAndUpToDate'},
                    refreshed=timezone.now() - timedelta(days=20), last_seen=timezone.now() - timedelta(days=20))
        refresh.run('endpoint', self.a, self.su)
        self.assertFalse(prefill_endpoint.finding_candidates(self.a).exists())
        c, _r = engine_control(self.a, 'endpoint-antivirus-coverage', ['endpoint'], scope_id=None)
        self.assertNotEqual(c.status, 'effective')

    def test_unsupported_operating_system(self):
        Asset.objects.create(organization=self.a, name='OLD', asset_type='server', os_name='Windows Server 2008 R2')
        refresh.run('endpoint', self.a, self.su)
        r = row(self.a, 'endpoint-no-unsupported-operating-systems')
        self.assertEqual((r.coverage_numerator, r.coverage_denominator, r.state), (1, 2, 'partially_implemented'))
        self.assertTrue(prefill_endpoint.os_unsupported('Windows 7 Pro'))
        self.assertFalse(prefill_endpoint.os_unsupported('Windows 11 Pro'))
        self.assertIsNone(prefill_endpoint.os_unsupported(''))

    def test_mdm_enrollment_compliance_and_encryption(self):
        from mdm.models import MdmConnection, MdmDevice
        pc = Asset.objects.create(organization=self.a, name='LT-1', asset_type='laptop')
        Asset.objects.create(organization=self.a, name='LT-2', asset_type='laptop')
        conn = MdmConnection.objects.create(organization=self.a, provider='intune', name='Intune',
                                            last_sync_at=timezone.now(), last_sync_status='ok')
        MdmDevice.objects.create(connection=conn, organization=self.a, provider_id='p1', name='LT-1', asset=pc,
                                 compliance='compliant', encrypted=True)
        MdmDevice.objects.create(connection=conn, organization=self.a, provider_id='p2', name='X',
                                 compliance='noncompliant', encrypted=None)
        refresh.run('endpoint', self.a, self.su)
        self.assertEqual(row(self.a, 'endpoint-device-management-enrollment').coverage_numerator, 1)
        self.assertEqual(row(self.a, 'endpoint-device-management-enrollment').coverage_denominator, 2)
        comp = row(self.a, 'endpoint-device-compliance')
        self.assertEqual((comp.coverage_numerator, comp.coverage_denominator), (1, 2))
        enc = row(self.a, 'endpoint-disk-encryption')
        self.assertEqual((enc.coverage_numerator, enc.coverage_denominator, enc.state), (1, 1, 'enabled_unverified'))


class EndpointViewTests(EndpointBase):
    def test_protection_edit_saves_and_audits(self):
        c = self.login(self.su)
        url = reverse('threat_exposure:protection_new', args=[self.a.pk])
        self.assertEqual(c.get(url).status_code, 200)
        resp = c.post(url, {'endpoint': str(self.server.pk), 'product': 'CrowdStrike Falcon', 'product_kind': 'edr',
                            'protection_states': ['licensed', 'installed', 'running'],
                            'stalled_updates': 'unknown', 'pending_reboot': 'unknown'})
        self.assertEqual(resp.status_code, 302)
        eps = EndpointProtectionState.objects.get(organization=self.a, product='CrowdStrike Falcon')
        self.assertEqual(eps.protection_states, ['licensed', 'installed', 'running'])
        self.assertEqual(eps.provenance, 'manual')
        self.assertTrue(AuditLog.objects.filter(object_type='threat_exposure.EndpointProtectionState',
                                                object_id=eps.pk).exists())
        resp = c.get(reverse('threat_exposure:area', args=[self.a.pk, 'endpoint']))
        self.assertContains(resp, 'CrowdStrike Falcon')
        self.assertContains(resp, 'Alert delivery validated: not recorded')

    def test_protection_edit_isolated_per_customer(self):
        eps = EndpointProtectionState.objects.create(organization=self.a, asset=self.server, product='X')
        tech = self.tech('cov-b-only', 'tech_l2', [self.b])
        c = self.login(tech)
        self.assertEqual(c.get(reverse('threat_exposure:protection_edit', args=[self.a.pk, eps.pk])).status_code, 404)
        self.assertEqual(c.get(reverse('threat_exposure:protection_edit', args=[self.b.pk, eps.pk])).status_code, 404)

    def test_freshness_policy_page_is_install_wide_and_audited(self):
        url = reverse('threat_exposure:endpoint_freshness')
        tech = self.tech('cov-l2', 'tech_l2')
        self.assertEqual(self.login(tech).get(url).status_code, 403)
        c = self.login(self.su)
        self.assertEqual(c.get(url).status_code, 200)
        resp = c.post(url, {'workstation_checkin_hours': 48, 'server_checkin_hours': 12,
                            'definitions_max_age_days': 2, 'engine_max_age_days': 30, 'stalled_patch_days': 30,
                            'pending_reboot_days': 7, 'escalation_days': 5})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(EndpointFreshnessPolicy.get().server_checkin_hours, 12)
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_endpoint_freshness_changed').exists())
