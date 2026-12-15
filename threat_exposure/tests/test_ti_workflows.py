"""Phase 119 workflows: documentation gaps and the verification queue
(119.16), intelligence alert rules and escalation (119.17), remediation
campaigns and per-customer tickets (119.18), and intelligence reports,
exports and portal visibility (119.28). Spec sections 17, 18, 19, 22 and 25;
fixture data only, no outbound call."""
from datetime import timedelta
from io import BytesIO
from unittest import mock

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from assets.models import Asset
from audit.models import AuditLog
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_for, _enable_psa_global, _setup_seed
from threat_exposure import access, jobs, report_builder as rb
from threat_exposure.models import (Advisory, AdvisoryMatch, CampaignTarget, DocumentationGap, ExternalService,
                                    IntelAlertChannel, IntelAlertEvent, IntelAlertRule, Threat)
from threat_exposure.tests.test_foundation import _Base, make_tech
from threat_exposure.tests.test_ti_foundation import settings_on
from threat_exposure.workflows import alerting, campaigns as camp, gaps, impact, reports


def advisory(key='CVE-2026-1111', severity='critical', exploited=False, **kw):
    a = Advisory.objects.create(key=key, title=f'Bug {key}', product='Widget Server', severity=severity,
                                exploited=exploited, **kw)
    t = a.threat
    t.severity = severity
    t.save()
    return a


def match(org, adv, label='SRV-1', status='confirmed_affected', asset=None, service=None, exposure='unknown'):
    return AdvisoryMatch.objects.create(
        organization=org, advisory=adv, match_key=f'asset:{label}', inventory_kind='asset',
        inventory_label=label, detected_version='1.0', computed_status=status, status=status, asset=asset,
        external_service=service, exposure=exposure, evidence='internal evidence text')


class WfBase(_Base):
    def setUp(self):
        super().setUp()
        settings_on(threat_intel_enabled=True, intel_impact_enabled=True, intel_campaigns_enabled=True,
                    notifications_enabled=True)


# --- impact adapter ----------------------------------------------------------------------------------------------

class ImpactAdapterTests(WfBase):
    def test_current_matches_excludes_dismissed_withdrawn_and_other_customers(self):
        adv = advisory()
        m1 = match(self.a, adv)
        m2 = match(self.b, adv, label='B-SRV')
        match(self.a, advisory('CVE-2026-2222'), status='not_affected')
        self.assertEqual(set(impact.current_matches([self.a.pk])), {m1})
        self.assertEqual(set(impact.affected(None)), {m1, m2})
        AdvisoryMatch.objects.filter(pk=m1.pk).update(dismissed_at=timezone.now())
        Threat.objects.filter(pk=m2.threat_id).update(withdrawn=True)
        self.assertFalse(impact.affected(None).exists())

    def test_threat_link_prefers_the_threat_detail_page(self):
        adv = advisory()
        self.assertEqual(impact.threat_link(adv.threat), reverse('threat_exposure:ti_threat', args=[adv.threat.pk]))

    def test_threat_link_falls_back_to_the_affected_report(self):
        adv = advisory()
        with mock.patch.object(impact, 'THREAT_DETAIL_NAMES', ('threat_exposure:no_such_page',)):
            url = impact.threat_link(adv.threat)
        self.assertTrue(url.startswith(reverse('threat_exposure:intel_affected')))
        self.assertIn('CVE-2026-1111', url)


# --- 119.16 gaps -------------------------------------------------------------------------------------------------

class GapDetectionTests(WfBase):
    def test_rules_find_missing_information_per_customer_only(self):
        fw = Asset.objects.create(organization=self.a, name='FW-1', asset_type='firewall')
        Asset.objects.create(organization=self.a, name='FW-OK', asset_type='firewall', firmware_version='7.2')
        srv = Asset.objects.create(organization=self.a, name='SRV-1', asset_type='server', os_name='Windows Server')
        Asset.objects.create(organization=self.b, name='B-FW', asset_type='firewall')
        ExternalService.objects.create(organization=self.a, name='Portal', exposure='internet_facing')
        r = gaps.detect(self.a)
        self.assertGreater(r['opened'], 0)
        open_a = DocumentationGap.objects.filter(organization=self.a, status='open')
        rules = set(open_a.values_list('rule_key', flat=True))
        self.assertTrue({'firmware_without_version', 'os_without_build', 'server_without_patch_info',
                         'unknown_endpoint_protection', 'unverified_exposure', 'missing_technician'} <= rules, rules)
        self.assertTrue(open_a.filter(rule_key='firmware_without_version', target_object_id=fw.pk).exists())
        self.assertFalse(open_a.filter(target_label='FW-OK').exists())
        self.assertFalse(DocumentationGap.objects.filter(organization=self.b).exists())
        # Idempotent: a second run keeps, never duplicates.
        again = gaps.detect(self.a)
        self.assertEqual(again['opened'], 0)
        # The condition clears: resolved automatically.
        Asset.objects.filter(pk=srv.pk).update(os_version='10.0.20348')
        gaps.detect(self.a)
        self.assertFalse(open_a.filter(rule_key='os_without_build').exists())

    def test_incomplete_customer_never_looks_complete(self):
        Asset.objects.create(organization=self.a, name='FW-1', asset_type='firewall')
        gaps.detect(self.a)
        cov = gaps.coverage_for(self.a.pk)
        self.assertEqual(cov['state'], 'incomplete')
        self.assertEqual(gaps.coverage_for(self.b.pk)['state'], 'complete')

    def test_inline_resolution_dismissal_task_and_ticket(self):
        fw = Asset.objects.create(organization=self.a, name='FW-1', asset_type='firewall')
        gaps.detect(self.a)
        g = DocumentationGap.objects.get(organization=self.a, rule_key='firmware_without_version')
        with self.assertRaises(ValidationError):
            gaps.resolve(g, self.su)
        gaps.resolve(g, self.su, value='7.4.1')
        fw.refresh_from_db()
        self.assertEqual(fw.firmware_version, '7.4.1')
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_intel_gap_resolved').exists())
        gaps.detect(self.a)
        self.assertFalse(DocumentationGap.objects.filter(organization=self.a, rule_key='firmware_without_version',
                                                         status='open').exists())
        svc_gap = DocumentationGap.objects.filter(organization=self.a, status='open').first()
        if svc_gap is None:
            ExternalService.objects.create(organization=self.a, name='Portal', exposure='internet_facing')
            gaps.detect(self.a)
            svc_gap = DocumentationGap.objects.filter(organization=self.a, status='open').first()
        task, created = gaps.create_task(svc_gap, self.su)
        self.assertTrue(created)
        self.assertEqual(task.organization_id, self.a.pk)
        self.assertEqual(gaps.create_task(svc_gap, self.su)[0].pk, task.pk)
        with self.assertRaises(ValidationError):
            gaps.task_action(task, self.su, 'complete')
        gaps.task_action(task, self.su, 'complete', 'Checked with the customer')
        task.refresh_from_db()
        self.assertEqual(task.status, 'done')
        with self.assertRaises(ValidationError):
            gaps.dismiss(svc_gap, self.su, '')
        gaps.dismiss(svc_gap, self.su, 'Decommissioned next week')
        gaps.detect(self.a)  # a dismissed gap is not raised again
        self.assertFalse(DocumentationGap.objects.filter(
            organization=self.a, rule_key=svc_gap.rule_key, target_object_id=svc_gap.target_object_id,
            status='open').exists())

    def test_gap_ticket_through_the_service_desk(self):
        _setup_seed()
        _enable_psa_global()
        _enable_psa_for(self.a)
        Asset.objects.create(organization=self.a, name='FW-1', asset_type='firewall')
        gaps.detect(self.a)
        g = DocumentationGap.objects.filter(organization=self.a, status='open').first()
        t1, c1 = gaps.create_ticket(g, self.su)
        t2, c2 = gaps.create_ticket(g, self.su)
        self.assertTrue(c1)
        self.assertFalse(c2)
        self.assertEqual(t1.pk, t2.pk)
        self.assertEqual(t1.organization_id, self.a.pk)
        self.assertEqual(t1.visibility, 'staff')

    def test_scheduled_runner_detects_after_the_inventory(self):
        Asset.objects.create(organization=self.a, name='FW-1', asset_type='firewall')
        msgs = []
        with mock.patch('threat_exposure.inventory.runner.run', return_value='inventory: ok') as inv:
            out = gaps.run_with_inventory(msgs.append)
        inv.assert_called_once()
        self.assertIn('documentation gaps', out)
        self.assertTrue(DocumentationGap.objects.filter(organization=self.a).exists())


# --- 119.17 alerts -----------------------------------------------------------------------------------------------

class AlertTests(WfBase):
    def rule(self, **kw):
        kw.setdefault('name', 'KEV')
        kw.setdefault('condition_key', 'kev_internet_facing')
        kw.setdefault('channels', ['bell'])
        kw.setdefault('recipients', [self.su.pk])
        kw.setdefault('enabled', True)
        kw.setdefault('min_severity', 'medium')
        return IntelAlertRule.objects.create(**kw)

    def kev_match(self, org=None):
        adv = advisory(exploited=True)
        svc = ExternalService.objects.create(organization=org or self.a, name='VPN', exposure='internet_facing')
        return match(org or self.a, adv, service=svc)

    def test_known_exploited_internet_facing_alert_with_dedup_and_projection(self):
        from events.models import OperationalEvent, ProjectionQueueItem
        self.kev_match()
        rule = self.rule()
        with self.captureOnCommitCallbacks(execute=True):
            alerting.run(now=timezone.now())
        ev = IntelAlertEvent.objects.get()
        self.assertEqual((ev.organization_id, ev.state, ev.severity), (self.a.pk, 'sent', 'critical'))
        self.assertIn('TE-A', ev.title)
        self.assertTrue(ProjectionQueueItem.objects.filter(source='threat_intel', source_id=ev.pk).exists())
        from events.projection import project
        oe = project('threat_intel', ev.pk)
        self.assertEqual((oe.organization_id, oe.status), (self.a.pk, 'open'))
        # Deduplicated: a second run counts the repeat only.
        alerting.run(now=timezone.now())
        self.assertEqual(IntelAlertEvent.objects.count(), 1)
        ev.refresh_from_db()
        self.assertEqual(ev.occurrences, 2)
        # Acknowledged: re-raised only after the cooldown.
        alerting.acknowledge(ev, self.su, 'on it')
        self.assertEqual(project('threat_intel', ev.pk).status, 'acknowledged')
        alerting.run(now=timezone.now())
        self.assertEqual(IntelAlertEvent.objects.count(), 1)
        alerting.run(now=timezone.now() + timedelta(minutes=rule.cooldown_minutes + 1))
        self.assertEqual(IntelAlertEvent.objects.count(), 2)
        self.assertTrue(OperationalEvent.objects.filter(source='threat_intel').exists())

    def test_storm_guard_combines_the_flood(self):
        adv = advisory(exploited=True)
        for i in range(5):
            from core.models import Organization
            org = Organization.objects.create(name=f'Storm {i}', slug=f'storm-{i}')
            svc = ExternalService.objects.create(organization=org, name='VPN', exposure='internet_facing')
            match(org, adv, service=svc, label=f'S{i}')
        self.rule(max_alerts_per_run=2)
        alerting.run()
        self.assertEqual(IntelAlertEvent.objects.count(), 3)
        storm = IntelAlertEvent.objects.get(dedup_key__contains='storm')
        self.assertIn('3 more alerts', storm.title)
        self.assertNotIn('Storm', storm.detail)  # counts only, no customer names

    def test_quiet_hours_hold_and_maintenance_suppresses(self):
        from psa.routing.models import AlertMaintenanceWindow
        self.kev_match()
        now = timezone.now()
        local = timezone.localtime(now)
        start = (local - timedelta(minutes=5)).time()
        end = (local + timedelta(minutes=30)).time()
        rule = self.rule(quiet_hours_start=start, quiet_hours_end=end)
        alerting.run(now=now)
        ev = IntelAlertEvent.objects.get()
        self.assertEqual(ev.state, 'held')
        rule.quiet_hours_start = rule.quiet_hours_end = None
        rule.save()
        alerting.run(now=now)
        ev.refresh_from_db()
        self.assertEqual(ev.state, 'sent')
        IntelAlertEvent.objects.all().delete()
        AlertMaintenanceWindow.objects.create(organization=self.a, starts_at=now - timedelta(hours=1),
                                              ends_at=now + timedelta(hours=1))
        alerting.run(now=now)
        self.assertEqual(IntelAlertEvent.objects.get().state, 'suppressed')

    def test_recipients_only_learn_about_customers_they_may_see(self):
        tech_b = make_tech('alert-b', role_key='tech_l3', orgs=[self.b])
        self.assertEqual(alerting.resolve_recipients([tech_b.pk, self.su.pk], self.a.pk, timezone.now()), [self.su])
        self.assertEqual(alerting.resolve_recipients([tech_b.pk], None, timezone.now()), [])
        self.kev_match()
        self.rule(recipients=[tech_b.pk])
        alerting.run()
        ev = IntelAlertEvent.objects.get()
        self.assertFalse(alerting.can_see(tech_b, ev))
        with self.assertRaises(PermissionDenied):
            alerting.acknowledge(ev, tech_b)
        self.assertEqual(alerting.visible_events(tech_b).count(), 0)

    def test_escalation_and_channel_failure_monitoring(self):
        self.kev_match()
        ch = IntelAlertChannel.objects.create(name='Teams', kind='teams', url='https://example.invalid/hook')
        rule = self.rule(channels=['bell', ch.key], escalate_after_minutes=10, escalate_to=[self.su.pk])
        with mock.patch('threat_exposure.workflows.channels.send_channel', return_value=(False, 'HTTP 500')):
            alerting.run()
        ev = IntelAlertEvent.objects.get()
        self.assertEqual(ev.state, 'sent')  # the bell worked
        self.assertTrue(any(not d['ok'] for d in ev.delivery_log))
        later = timezone.now() + timedelta(minutes=11)
        with mock.patch('threat_exposure.workflows.channels.send_channel', return_value=(True, 'HTTP 200')):
            alerting.run(now=later)
        ev.refresh_from_db()
        self.assertEqual(ev.escalation_level, 1)
        self.assertTrue(any('escalation' in d['channel'] for d in ev.delivery_log))
        self.assertEqual(rule.events.count(), 1)

    def test_channel_send_goes_through_the_guard_and_records_failure(self):
        ch = IntelAlertChannel.objects.create(name='Slack', kind='slack', url='http://127.0.0.1/hook')
        ev = IntelAlertEvent.objects.create(organization=self.a, dedup_key='x', title='t')
        from threat_exposure.workflows import channels
        ok, detail = channels.send_channel(ch, ev)
        self.assertFalse(ok)
        ch.refresh_from_db()
        self.assertEqual(ch.consecutive_failures, 1)
        self.assertNotIn('127.0.0.1', ch.last_error)

    def test_msp_wide_conditions_and_runner_registration(self):
        a1 = advisory()
        match(self.a, a1)
        match(self.b, a1, label='B')
        self.rule(name='multi', condition_key='critical_multi_customer', recipients=[self.su.pk])
        alerting.run()
        ev = IntelAlertEvent.objects.get()
        self.assertIsNone(ev.organization_id)
        self.assertIn('2 customers', ev.title)
        self.assertNotIn('TE-A', ev.title + ev.detail)
        self.assertEqual(jobs.TI_RUNNERS['ti_alerts'], 'threat_exposure.workflows.alerting:run_task')

    def test_bell_counts_only_while_on(self):
        IntelAlertEvent.objects.create(organization=self.a, dedup_key='x', title='t', state='sent')
        self.assertEqual(alerting.bell_count(self.su), 1)
        settings_on(notifications_enabled=False)
        self.assertIsNone(alerting.bell_count(self.su))


# --- 119.18 campaigns --------------------------------------------------------------------------------------------

class CampaignTests(WfBase):
    def setUp(self):
        super().setUp()
        _setup_seed()
        _enable_psa_global()
        _enable_psa_for(self.a)
        _enable_psa_for(self.b)
        self.adv = advisory()
        self.asset_a = Asset.objects.create(organization=self.a, name='A-SERVER', asset_type='server')
        self.asset_b = Asset.objects.create(organization=self.b, name='B-SECRET-HOST', asset_type='server')
        match(self.a, self.adv, label='A-SERVER', asset=self.asset_a)
        match(self.b, self.adv, label='B-SECRET-HOST', asset=self.asset_b)

    def campaign(self, user=None):
        c = camp.create(user or self.su, self.adv.threat, priority='high',
                        deadline=timezone.localdate() + timedelta(days=7), instructions='Patch to 2.0',
                        checklist=['Version checked'])
        camp.set_status(c, user or self.su, 'active')
        return c

    def test_one_campaign_separate_customer_tickets_without_cross_customer_content(self):
        from psa.models import Ticket
        c = self.campaign()
        self.assertEqual(c.targets.count(), 2)
        r = camp.create_tickets(c, self.su)
        self.assertEqual(r['created'], 2)
        ta = Ticket.objects.get(organization=self.a)
        tb = Ticket.objects.get(organization=self.b)
        self.assertIn('A-SERVER', ta.description)
        self.assertNotIn('B-SECRET-HOST', ta.description)
        self.assertNotIn('TE-B', ta.description)
        self.assertNotIn('internal evidence text', ta.description)
        self.assertNotIn('A-SERVER', tb.description)
        self.assertEqual((ta.visibility, ta.client_can_view), ('staff', False))
        # Idempotent: again, and from a second campaign for the same threat.
        self.assertEqual(camp.create_tickets(c, self.su)['created'], 0)
        c2 = self.campaign()
        r2 = camp.create_tickets(c2, self.su)
        self.assertEqual((r2['created'], r2['linked']), (0, 2))
        self.assertEqual(Ticket.objects.count(), 2)
        t = c.targets.get(organization=self.a)
        self.assertIsNotNone(t.notified_at)
        self.assertEqual(t.status, 'notified')

    def test_closing_the_ticket_never_verifies_and_verification_needs_evidence(self):
        from psa.models import TicketStatus
        c = self.campaign()
        t = c.targets.get(organization=self.a)
        ticket, _ = camp.create_ticket(t, self.su)
        type(ticket).objects.filter(pk=ticket.pk).update(status=TicketStatus.objects.filter(is_terminal=True).first())
        t.refresh_from_db()
        self.assertNotIn(t.status, ('completed', 'verified'))
        with self.assertRaises(ValidationError):
            camp.target_action(t, self.su, 'verify', evidence='')
        with self.assertRaises(ValidationError):  # still confirmed affected
            camp.target_action(t, self.su, 'verify', evidence='Patched')
        AdvisoryMatch.objects.filter(organization=self.a).update(status='remediated')
        camp.target_action(t, self.su, 'complete')
        camp.target_action(t, self.su, 'verify', evidence='Version 2.0 seen in RMM')
        t.refresh_from_db()
        self.assertEqual((t.status, t.verified_by), ('verified', self.su))
        m = camp.target_metrics(t, c.deadline)
        self.assertTrue(m['sla_met'])
        self.assertIsNotNone(m['exposure_days'])
        self.assertIsNotNone(t.detected_at)
        self.assertIsNotNone(t.disclosed_at)
        with self.assertRaises(ValidationError):
            camp.set_status(c, self.su, 'completed')  # customer B still open

    def test_exception_escalation_and_progress(self):
        c = self.campaign()
        t = c.targets.get(organization=self.b)
        with self.assertRaises(ValidationError):
            camp.target_action(t, self.su, 'exception', note='Server retired')
        camp.target_action(t, self.su, 'exception', note='Server retired', until=timezone.localdate())
        camp.target_action(c.targets.get(organization=self.a), self.su, 'escalate', note='Customer unresponsive')
        p = camp.progress(c)
        self.assertEqual(p['total'], 2)
        self.assertEqual(p['verified_pct'], 50)

    def test_scoped_technician_only_works_own_customers(self):
        tech = make_tech('camp-a', role_key='service_manager', orgs=[self.a])
        self.assertTrue(access.has_perm(tech, self.a, camp.PERM))
        c = camp.create(tech, self.adv.threat)
        self.assertEqual(list(c.targets.values_list('organization_id', flat=True)), [self.a.pk])
        c_all = self.campaign()
        tb = c_all.targets.get(organization=self.b)
        with self.assertRaises(PermissionDenied):
            camp.create_ticket(tb, tech)
        with self.assertRaises(PermissionDenied):
            camp.target_action(tb, tech, 'start')


class LegacyVulnerabilityTicketTests(WfBase):
    """18.19 / 18.20 (AUDIT B1): the assets vulnerability ticket stays per customer."""

    def test_vulnerability_ticket_lists_only_the_target_customer(self):
        from assets.models import Vulnerability
        from integrations.models import RMMConnection, RMMDevice, RMMSoftware
        _setup_seed()
        for org, name in ((self.a, 'A-PC'), (self.b, 'B-PC')):
            conn = RMMConnection.objects.create(organization=org, name=f'r{org.pk}', provider_type='ninjaone',
                                                base_url='https://rmm.example.invalid')
            asset = Asset.objects.create(organization=org, name=name, asset_type='workstation')
            dev = RMMDevice.objects.create(organization=org, connection=conn, external_id=name, device_name=name,
                                           linked_asset=asset)
            RMMSoftware.objects.create(organization=org, connection=conn, device=dev, name='Widget Agent',
                                       version='1.0')
        v = Vulnerability.objects.create(title='Widget bug', affected_pattern='Widget Agent', severity='high')
        t = v.create_remediation_ticket(organization=self.a)
        self.assertIn('A-PC', t.description)
        self.assertNotIn('B-PC', t.description)
        self.assertEqual(v.create_remediation_ticket(organization=self.a).pk, t.pk)


# --- 119.28 reports ----------------------------------------------------------------------------------------------

class ReportTests(WfBase):
    def test_intel_report_type_and_qbr_sections_customer_safe(self):
        svc = ExternalService.objects.create(organization=self.a, name='VPN', exposure='internet_facing')
        match(self.a, advisory(exploited=True), label='SECRET-LABEL', service=svc)
        match(self.b, advisory('CVE-2026-3333'), label='B-ONLY')
        self.assertIn('intel', rb.REPORT_TYPES)
        self.assertIn('intel_summary', rb.allowed_sections('qbr', rb.CUSTOMER))
        cust = rb.build(self.a, report_type='intel', audience=rb.CUSTOMER)
        text = str(cust)
        self.assertIn('Known exploited vulnerabilities', text)
        self.assertIn('CVE-2026-1111', text)
        self.assertNotIn('SECRET-LABEL', text)  # no inventory detail for customers
        self.assertNotIn('CVE-2026-3333', text)  # never another customer's threats
        self.assertNotIn('internal evidence text', text)
        internal = rb.build(self.a, report_type='intel', audience=rb.INTERNAL)
        self.assertIn('SECRET-LABEL', str(internal))
        self.assertNotIn('B-ONLY', str(internal))
        settings_on(threat_intel_enabled=False)
        off = rb.build(self.a, report_type='intel', audience=rb.INTERNAL)
        self.assertTrue(all(s.get('not_available') for s in off['sections'] if s['key'].startswith('intel_')))

    def test_msp_summary_scopes_and_marks_incomplete(self):
        match(self.a, advisory())
        Asset.objects.create(organization=self.b, name='FW', asset_type='firewall')
        gaps.detect(self.b)
        rows = {r['org_id']: r for r in reports.msp_summary(None)}
        self.assertEqual(rows[self.a.pk]['affected'], 1)
        self.assertEqual(rows[self.b.pk]['coverage'], 'incomplete')
        self.assertEqual(set(r['org_id'] for r in reports.msp_summary({self.a.pk})), {self.a.pk})

    def test_xlsx_writer_never_writes_formulas(self):
        from openpyxl import load_workbook

        from core.xlsx_safe import workbook_bytes
        data = workbook_bytes([('Sheet/1', ['Name', 'n'], [['=HYPERLINK("http://x")', 3], ['@SUM(A1)', None],
                                                            ['bad\x01char', 1.5]])])
        ws = load_workbook(BytesIO(data)).active
        self.assertEqual(ws['A2'].value, '=HYPERLINK("http://x")')
        self.assertEqual(ws['A2'].data_type, 's')
        self.assertEqual(ws['A4'].value, 'badchar')
        self.assertEqual(ws['B2'].value, 3)


# --- pages -------------------------------------------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PageTests(WfBase):
    def client_for(self, user):
        c = Client()
        c.force_login(user)
        return c

    def test_pages_render_for_a_superuser(self):
        match(self.a, advisory())
        Asset.objects.create(organization=self.a, name='FW-1', asset_type='firewall')
        gaps.detect(self.a)
        c = self.client_for(self.su)
        for name, args in (('ti_gaps', []), ('ti_gaps_customer', [self.a.pk]), ('ti_verification', []),
                           ('ti_alerts', []), ('ti_alert_rules', []), ('ti_alert_rule_new', []),
                           ('ti_alert_channels', []), ('ti_alert_channel_new', []), ('ti_campaigns', []),
                           ('ti_campaign_new', []), ('ti_reports', []), ('intel_affected', []),
                           ('intel_customer', [self.a.pk])):
            with self.subTest(name=name):
                self.assertEqual(c.get(reverse(f'threat_exposure:{name}', args=args)).status_code, 200)

    def test_switched_off_is_404(self):
        settings_on(threat_intel_enabled=False)
        c = self.client_for(self.su)
        for name, args in (('ti_gaps', []), ('ti_gaps_customer', [self.a.pk]), ('ti_alerts', []),
                           ('ti_campaigns', []), ('ti_reports', []), ('ti_alert_rules', [])):
            with self.subTest(name=name):
                self.assertEqual(c.get(reverse(f'threat_exposure:{name}', args=args)).status_code, 404)

    def test_customer_isolation_on_pages_and_exports(self):
        tech = make_tech('wf-a', role_key='tech_l3', orgs=[self.a])
        match(self.b, advisory(), label='B-HIDDEN')
        Asset.objects.create(organization=self.b, name='B-FW', asset_type='firewall')
        gaps.detect(self.b)
        c = self.client_for(tech)
        self.assertEqual(c.get(reverse('threat_exposure:ti_gaps_customer', args=[self.b.pk])).status_code, 404)
        resp = c.get(reverse('threat_exposure:ti_reports'))
        if resp.status_code == 200:
            self.assertNotIn(b'TE-B', resp.content)
        g = DocumentationGap.objects.filter(organization=self.b).first()
        resp = c.post(reverse('threat_exposure:ti_gap_action', args=[self.b.pk, g.pk, 'dismiss']), {'reason': 'x'})
        self.assertEqual(resp.status_code, 404)
        g.refresh_from_db()
        self.assertEqual(g.status, 'open')
        self.assertIn(c.get(reverse('threat_exposure:ti_alert_rules')).status_code, (403, 404))

    def test_exports_are_audited_and_formula_safe(self):
        from core.models import Organization
        evil = Organization.objects.create(name='=cmd|evil', slug='evil')
        match(evil, advisory())
        c = self.client_for(self.su)
        resp = c.get(reverse('threat_exposure:ti_reports_export') + '?format=csv')
        self.assertEqual(resp.status_code, 200)
        self.assertIn("'=cmd|evil", resp.content.decode())
        self.assertTrue(AuditLog.objects.filter(action='export', extra_data__event='export').exists())
        resp = c.get(reverse('threat_exposure:ti_reports_export') + '?format=xlsx')
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp['Content-Disposition'].endswith('.xlsx"'))
        resp = c.get(reverse('threat_exposure:ti_customer_export', args=[evil.pk]) + '?format=xlsx')
        self.assertEqual(resp.status_code, 200)

    def test_campaign_flow_through_the_pages(self):
        match(self.a, advisory())
        c = self.client_for(self.su)
        resp = c.post(reverse('threat_exposure:ti_campaign_new'), {'threat_key': 'CVE-2026-1111', 'priority': 'high'})
        self.assertEqual(resp.status_code, 302)
        from threat_exposure.models import RemediationCampaign
        camp_obj = RemediationCampaign.objects.get()
        self.assertEqual(c.get(reverse('threat_exposure:ti_campaign', args=[camp_obj.pk])).status_code, 200)
        t = CampaignTarget.objects.get()
        resp = c.post(reverse('threat_exposure:ti_campaign_target_action', args=[camp_obj.pk, t.pk, 'start']))
        self.assertEqual(resp.status_code, 302)
        t.refresh_from_db()
        self.assertEqual(t.status, 'in_progress')

    def test_alert_rule_and_channel_forms(self):
        c = self.client_for(self.su)
        resp = c.post(reverse('threat_exposure:ti_alert_channel_new'),
                      {'name': 'Ops', 'kind': 'slack', 'enabled': 'on', 'url': 'http://10.0.0.1/x'})
        self.assertEqual(resp.status_code, 200)  # refused: not https / private
        self.assertFalse(IntelAlertChannel.objects.exists())
        resp = c.post(reverse('threat_exposure:ti_alert_rule_new'), {
            'name': 'KEV', 'condition_key': 'kev_internet_facing', 'min_severity': 'high', 'channels': ['bell'],
            'cooldown_minutes': 60, 'max_alerts_per_run': 10, 'recipients_text': f'{self.su.pk}, on_call',
            'enabled': 'on'})
        self.assertEqual(resp.status_code, 302, resp.content[:500])
        rule = IntelAlertRule.objects.get()
        self.assertEqual(rule.recipients, [self.su.pk, 'on_call'])
        ev = IntelAlertEvent.objects.create(rule=rule, organization=self.a, dedup_key='x', title='t', state='sent')
        c.post(reverse('threat_exposure:ti_alert_ack', args=[ev.pk]), {'note': 'seen'})
        ev.refresh_from_db()
        self.assertEqual(ev.state, 'acknowledged')

    def test_portal_visibility_is_off_by_default(self):
        from threat_exposure.views_ti_workflows import portal_intel_visible
        req = mock.Mock(user=self.su, portal_membership=mock.Mock(organization=self.a))
        self.assertFalse(portal_intel_visible(req))
        settings_on(customer_visibility_enabled=True, intel_portal_visibility_enabled=True)
        self.assertTrue(portal_intel_visible(req))
