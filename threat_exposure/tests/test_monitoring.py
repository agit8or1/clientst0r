"""118.13 Monitoring and incident response: monitoring pre-fill (fresh,
stale and disconnected sources), incident records linked to security
incidents, confirmed compromise and the active_compromise override, incident
timelines (confirmed vs estimated / unverified, evidence source), the links
to affected records, permissions and customer isolation."""
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from assets.models import Asset
from audit.models import AuditLog
from security_alerts.models import SecurityAlert, SecurityIncident, SecurityVendorConnection
from threat_exposure.models import (ControlAssessment, Finding, IncidentRecord, IncidentTimelineEvent)
from threat_exposure.resilience import capture, engine_incidents, monitoring
from threat_exposure.scoring import constants as C

from .resilience_helpers import ResilienceBase, engine_result, make_tech, override_keys


class _MonBase(ResilienceBase):
    def incident(self, org=None, **kw):
        org = org or self.a
        return SecurityIncident.objects.create(organization=org, client_org=org, title=kw.pop('title', 'Webshell'),
                                               severity=kw.pop('severity', 'critical'), **kw)


class IncidentOverrideTests(_MonBase):
    def test_confirmed_unresolved_compromise_sets_floor_100(self):
        si = self.incident()
        rec = IncidentRecord.objects.create(organization=self.a, security_incident=si, confirmed_compromise=True,
                                            compromise_evidence='Webshell found on SRV-1')
        incidents = engine_incidents(self.a)
        self.assertEqual(len(incidents), 1)
        self.assertTrue(incidents[0].confirmed_compromise)
        self.assertEqual(incidents[0].status, C.INCIDENT_ACTIVE)
        result = engine_result(self.a, incidents=incidents)
        self.assertIn(C.OVERRIDE_ACTIVE_COMPROMISE, override_keys(result))
        self.assertEqual(result.residual, 100)
        self.assertTrue(monitoring.active_compromise(self.a))
        # Resolving the security incident releases the floor; the record keeps the history.
        si.status = 'resolved'
        si.save()
        self.assertNotIn(C.OVERRIDE_ACTIVE_COMPROMISE, override_keys(engine_result(self.a,
                                                                                  incidents=engine_incidents(self.a))))
        rec.refresh_from_db()
        self.assertTrue(rec.confirmed_compromise)
        self.assertFalse(monitoring.active_compromise(self.a))

    def test_contained_is_still_unresolved(self):
        si = self.incident(status='contained')
        IncidentRecord.objects.create(organization=self.a, security_incident=si, confirmed_compromise=True,
                                      compromise_evidence='x')
        self.assertIn(C.OVERRIDE_ACTIVE_COMPROMISE,
                      override_keys(engine_result(self.a, incidents=engine_incidents(self.a))))

    def test_unconfirmed_and_unlinked_incidents_never_trigger(self):
        self.incident(title='Unlinked open incident')
        IncidentRecord.objects.create(organization=self.a, title='Suspicious login', severity='high')
        incidents = engine_incidents(self.a)
        self.assertEqual(len(incidents), 2)
        self.assertFalse(any(i.confirmed_compromise for i in incidents))
        self.assertNotIn(C.OVERRIDE_ACTIVE_COMPROMISE, override_keys(engine_result(self.a, incidents=incidents)))

    def test_standalone_record_uses_its_own_status(self):
        rec = IncidentRecord.objects.create(organization=self.a, title='Ransomware note', severity='critical',
                                            status='active', confirmed_compromise=True, compromise_evidence='note')
        self.assertTrue(rec.triggers_active_compromise)
        rec.status = 'resolved'
        rec.save()
        self.assertFalse(rec.triggers_active_compromise)

    def test_confirmation_needs_evidence(self):
        rec = IncidentRecord(organization=self.a, title='x', confirmed_compromise=True)
        with self.assertRaises(ValidationError):
            rec.full_clean()


class IncidentPageTests(_MonBase):
    def post_new(self, data):
        return self.client.post(reverse('threat_exposure:incident_new', args=[self.a.pk]), data)

    def test_confirming_compromise_needs_verify_permission(self):
        si = self.incident()
        l1 = make_tech('mon-l1', 'tech_l1')
        self.login(l1)
        r = self.post_new({'security_incident': si.pk, 'severity': 'medium', 'status': 'active',
                           'confirmed_compromise': 'on', 'compromise_evidence': 'trust me'})
        self.assertEqual(r.status_code, 302)
        rec = IncidentRecord.objects.get(organization=self.a)
        self.assertFalse(rec.confirmed_compromise)
        l2 = make_tech('mon-l2', 'tech_l2')
        self.login(l2)
        r = self.client.post(reverse('threat_exposure:incident_edit', args=[self.a.pk, rec.pk]), {
            'security_incident': si.pk, 'severity': 'medium', 'status': 'active', 'confirmed_compromise': 'on',
            'compromise_evidence': 'EDR quarantine log #42'})
        self.assertEqual(r.status_code, 302)
        rec.refresh_from_db()
        self.assertTrue(rec.confirmed_compromise)
        self.assertEqual(rec.compromise_confirmed_by, l2)
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_compromise_confirmed').exists())

    def test_links_to_affected_records(self):
        asset = Asset.objects.create(organization=self.a, name='SRV-1', asset_type='server')
        finding = Finding.objects.create(organization=self.a, dedup_key='f1', title='Exposed RDP', category='identity')
        ctl = self.control('monitoring-edr-monitoring')
        r = self.post_new({'title': 'Phishing wave', 'severity': 'high', 'status': 'active', 'assets': [asset.pk],
                           'findings': [finding.pk], 'controls': [ctl.pk], 'risk_change_note': 'Score rose.'})
        self.assertEqual(r.status_code, 302)
        rec = IncidentRecord.objects.get(organization=self.a)
        self.assertEqual(list(rec.assets.all()), [asset])
        self.assertEqual(list(rec.findings.all()), [finding])
        self.assertEqual(list(rec.controls.all()), [ctl])
        r = self.client.get(reverse('threat_exposure:incident_detail', args=[self.a.pk, rec.pk]))
        self.assertContains(r, 'Exposed RDP')

    def test_other_customer_records_refused(self):
        si_b = self.incident(org=self.b, title='B incident')
        asset_b = Asset.objects.create(organization=self.b, name='B-SRV', asset_type='server')
        r = self.post_new({'security_incident': si_b.pk, 'severity': 'medium', 'status': 'active'})
        self.assertEqual(r.status_code, 200)
        r = self.post_new({'title': 'x', 'severity': 'medium', 'status': 'active', 'assets': [asset_b.pk]})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(IncidentRecord.objects.exists())
        with self.assertRaises(ValidationError):
            IncidentRecord(organization=self.a, security_incident=si_b).full_clean()

    def test_scoped_technician_isolation(self):
        rec_b = IncidentRecord.objects.create(organization=self.b, title='B only')
        tech = make_tech('mon-scoped', 'tech_l2', orgs=[self.a])
        self.login(tech)
        self.assertEqual(self.client.get(reverse('threat_exposure:monitoring_home', args=[self.a.pk])).status_code,
                         200)
        self.assertEqual(self.client.get(reverse('threat_exposure:monitoring_home', args=[self.b.pk])).status_code,
                         404)
        self.assertEqual(self.client.get(reverse('threat_exposure:incident_detail',
                                                 args=[self.a.pk, rec_b.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse('threat_exposure:incident_detail',
                                                 args=[self.b.pk, rec_b.pk])).status_code, 404)

    def test_home_page_lists_unlinked_incidents(self):
        self.incident(title='Fresh alert storm')
        r = self.client.get(reverse('threat_exposure:monitoring_home', args=[self.a.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Fresh alert storm')
        self.assertContains(r, 'data-control="monitoring-siem"')


class TimelineTests(_MonBase):
    def setUp(self):
        super().setUp()
        now = timezone.now()
        self.si = self.incident()
        alert = SecurityAlert.objects.create(organization=self.a, client_org=self.a, external_id='a1',
                                             title='Suspicious process', severity='high',
                                             occurred_at=now - timedelta(hours=10))
        self.si.alerts.add(alert)
        SecurityIncident.objects.filter(pk=self.si.pk).update(opened_at=now - timedelta(hours=8),
                                                              acknowledged_at=now - timedelta(hours=4),
                                                              contained_at=now - timedelta(hours=2))
        self.si.refresh_from_db()
        self.rec = IncidentRecord.objects.create(organization=self.a, security_incident=self.si)

    def test_derive_from_security_incident(self):
        created = monitoring.derive_timeline(self.su, self.rec)
        kinds = {e.milestone: e for e in created}
        self.assertEqual(set(kinds), {'detection', 'first_suspicious', 'alert_generated', 'acknowledged',
                                      'contained'})
        self.assertEqual(kinds['detection'].certainty, 'confirmed')
        self.assertEqual(kinds['first_suspicious'].certainty, 'unverified')
        self.assertEqual(kinds['first_suspicious'].evidence_source, 'security_alert')
        self.assertEqual(kinds['contained'].evidence_source, 'security_incident')
        self.assertEqual(monitoring.derive_timeline(self.su, self.rec), [])
        self.assertEqual(IncidentTimelineEvent.objects.filter(incident=self.rec).count(), 5)

    def test_confirmed_vs_estimated_metrics(self):
        monitoring.derive_timeline(self.su, self.rec)
        events = list(self.rec.timeline.all())
        metrics = {m['label']: m for m in monitoring.timeline_metrics(events)}
        self.assertFalse(metrics['Time to detect']['confirmed'])  # starts at an unverified observation
        self.assertTrue(metrics['Time to contain']['confirmed'])
        r = self.client.post(reverse('threat_exposure:timeline_event_new', args=[self.a.pk, self.rec.pk]), {
            'milestone': 'patch_available', 'occurred_at': (timezone.now() - timedelta(days=3)).strftime(
                '%Y-%m-%dT%H:%M'), 'certainty': 'estimated', 'evidence_source': 'vendor_advisory',
            'evidence_reference': 'VENDOR-2026-001'})
        self.assertEqual(r.status_code, 302, r.context and r.context['form'].errors)
        ev = IncidentTimelineEvent.objects.get(incident=self.rec, milestone='patch_available')
        self.assertFalse(ev.is_confirmed)
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_incident_timeline_saved').exists())
        r = self.client.get(reverse('threat_exposure:incident_detail', args=[self.a.pk, self.rec.pk]))
        self.assertContains(r, 'data-certainty="estimated"')
        self.assertContains(r, 'Estimate')

    def test_confirmed_customer_statement_needs_a_reference(self):
        ev = IncidentTimelineEvent(organization=self.a, incident=self.rec, milestone='customer_notified',
                                   occurred_at=timezone.now(), certainty='confirmed', evidence_source='customer')
        with self.assertRaises(ValidationError):
            ev.full_clean()
        ev.evidence_reference = 'E-mail of 2026-12-01'
        ev.full_clean()

    def test_future_event_refused(self):
        ev = IncidentTimelineEvent(organization=self.a, incident=self.rec, milestone='closed',
                                   occurred_at=timezone.now() + timedelta(days=1), certainty='estimated',
                                   evidence_source='technician')
        with self.assertRaises(ValidationError):
            ev.full_clean()

    def test_reader_cannot_add_events(self):
        auditor = make_tech('mon-aud', 'auditor')
        self.login(auditor)
        r = self.client.post(reverse('threat_exposure:timeline_event_new', args=[self.a.pk, self.rec.pk]), {
            'milestone': 'closed', 'occurred_at': timezone.now().strftime('%Y-%m-%dT%H:%M'),
            'certainty': 'estimated', 'evidence_source': 'technician'})
        self.assertEqual(r.status_code, 403)


class MonitoringPrefillTests(_MonBase):
    def vendor(self, org, name, category='edr', synced_ago=timedelta(minutes=5), **kw):
        return SecurityVendorConnection.objects.create(
            organization=org, client_org=org, name=name, provider='sentinelone' if category == 'edr' else 'fortinet',
            category=category, last_sync_at=timezone.now() - synced_ago if synced_ago is not None else None,
            last_sync_status='ok', **kw)

    def suggestion(self, key, org=None):
        return next((s for s in monitoring.suggestions(org or self.a) if s.control_key == key), None)

    def test_fresh_source(self):
        self.vendor(self.a, 'S1')
        s = self.suggestion('monitoring-edr-monitoring')
        self.assertEqual((s.state, s.provenance, s.source_connected), ('enabled_unverified', 'integration_observed',
                                                                      True))
        self.assertEqual(self.suggestion('monitoring-no-monitoring-failures').state, 'verified_effective')

    def test_stale_and_disconnected_sources(self):
        self.vendor(self.a, 'Old', synced_ago=timedelta(days=2))
        s = self.suggestion('monitoring-edr-monitoring')
        self.assertFalse(s.source_connected)
        self.assertEqual(self.suggestion('monitoring-no-monitoring-failures').state, 'failed')
        capture.apply_suggestions(self.su, self.a, monitoring.suggestions(self.a), area='monitoring')
        ca = ControlAssessment.objects.get(organization=self.a, control__key='monitoring-edr-monitoring')
        self.assertEqual(ca.display_state, 'stale')
        self.vendor(self.a, 'Off', synced_ago=None)
        self.vendor(self.a, 'Fresh FW', category='firewall')
        self.assertEqual(self.suggestion('monitoring-no-monitoring-failures').state, 'partially_implemented')

    def test_other_customers_sources_ignored(self):
        self.vendor(self.b, 'B EDR')
        self.assertIsNone(self.suggestion('monitoring-edr-monitoring'))
        self.assertEqual([s for s in monitoring.suggestions(self.a) if s.provenance == 'integration_observed'], [])
