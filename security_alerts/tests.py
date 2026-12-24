"""
Phase 9 — Security alert ingestion tests.

Cover model-level dedupe + MTTA math, the auto-ticket rule engine
(severity-min, suppression window, P1 mapping), and the webhook
receiver auth path.
"""
from datetime import date, datetime, timedelta, timezone as dt_timezone
from unittest.mock import patch

from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import IntegrityError
from django.test import Client, TestCase, override_settings
from django.utils import timezone


# Tests bypass the project-wide 2FA enforcement middleware.
TEST_MIDDLEWARE = [
    m for m in django_settings.MIDDLEWARE
    if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m
]


from core.models import Organization
from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
from security_alerts.models import (
    RemediationPlaybook,
    RemediationPlaybookStep,
    SecurityAlert,
    SecurityAlertRule,
    SecurityIncident,
    SecurityIncidentEvent,
    SecurityIncidentSLAPolicy,
    SecurityVendorConnection,
    SIEMWebhookEndpoint,
    _correlate_alert_to_incident,
    evaluate_incident_breaches,
    execute_playbook,
    find_matching_playbook,
)


def _seed_psa():
    Queue.objects.get_or_create(slug='helpdesk', defaults={'name': 'Helpdesk', 'is_active': True})
    for code, name in [('P1', 'Critical'), ('P2', 'High'), ('P3', 'Medium'),
                       ('P4', 'Low'), ('P5', 'Info')]:
        TicketPriority.objects.get_or_create(code=code, defaults={'name': name})
    TicketStatus.objects.get_or_create(slug='new', defaults={'name': 'New'})
    TicketType.objects.get_or_create(slug='incident', defaults={'name': 'Incident'})


def _make_org(name='ACME', slug='acme'):
    return Organization.objects.create(name=name, slug=slug)


def _make_conn(org, **kwargs):
    return SecurityVendorConnection.objects.create(
        organization=org, name='Test conn',
        provider='defender', category='edr',
        **kwargs,
    )


class SecurityAlertModelTests(TestCase):
    def test_unique_connection_external_id(self):
        org = _make_org()
        conn = _make_conn(org)
        SecurityAlert.objects.create(
            connection=conn, organization=org, external_id='abc-1',
            severity='high', title='one',
        )
        with self.assertRaises(IntegrityError):
            SecurityAlert.objects.create(
                connection=conn, organization=org, external_id='abc-1',
                severity='high', title='dup',
            )

    def test_acknowledge_minutes(self):
        org = _make_org()
        conn = _make_conn(org)
        alert = SecurityAlert.objects.create(
            connection=conn, organization=org, external_id='ack-1',
            severity='medium', title='ack me',
        )
        # seen_at is auto_now_add. Set acknowledged_at = seen_at + 30min.
        alert.acknowledged_at = alert.seen_at + timedelta(minutes=30)
        alert.save(update_fields=['acknowledged_at'])
        self.assertEqual(alert.acknowledge_minutes, 30)
        # When unacked, returns None.
        unacked = SecurityAlert.objects.create(
            connection=conn, organization=org, external_id='ack-2',
            severity='low', title='still open',
        )
        self.assertIsNone(unacked.acknowledge_minutes)


class AutoTicketRuleTests(TestCase):
    def setUp(self):
        _seed_psa()
        self.org = _make_org()
        self.conn = _make_conn(self.org)

    def _make_alert(self, severity, ext='evt-1'):
        return SecurityAlert.objects.create(
            connection=self.conn, organization=self.org,
            external_id=ext, severity=severity, title=f'{severity} alert',
        )

    def test_severity_min_match(self):
        SecurityAlertRule.objects.create(
            organization=self.org, name='only-high+',
            match_severity_min='high',
        )
        from security_alerts.adapters.base import _maybe_auto_ticket

        # Low — no match.
        low = self._make_alert('low', ext='evt-low')
        _maybe_auto_ticket(low)
        low.refresh_from_db()
        self.assertIsNone(low.auto_ticket)

        # High — matches.
        high = self._make_alert('high', ext='evt-high')
        _maybe_auto_ticket(high)
        high.refresh_from_db()
        self.assertIsNotNone(high.auto_ticket)

    def test_critical_alert_creates_ticket_with_p1(self):
        SecurityAlertRule.objects.create(
            organization=self.org, name='all',
            match_severity_min='info',
        )
        from security_alerts.adapters.base import _maybe_auto_ticket
        crit = self._make_alert('critical', ext='evt-crit')
        _maybe_auto_ticket(crit)
        crit.refresh_from_db()
        self.assertIsNotNone(crit.auto_ticket)
        self.assertEqual(crit.auto_ticket.priority.code, 'P1')

    def test_suppression_window_blocks_ticket(self):
        # Build a suppression window spanning the current hour.
        now_hr = timezone.now().hour
        SecurityAlertRule.objects.create(
            organization=self.org, name='off-hours',
            match_severity_min='info',
            suppress_start_hour=now_hr, suppress_end_hour=now_hr,
        )
        from security_alerts.adapters.base import _maybe_auto_ticket
        a = self._make_alert('critical', ext='evt-suppress')
        _maybe_auto_ticket(a)
        a.refresh_from_db()
        self.assertIsNone(a.auto_ticket)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class WebhookReceiverTests(TestCase):
    def setUp(self):
        _seed_psa()
        self.org = _make_org()
        # Token-only behaviour (connections made before v3.17.715 keep it).
        self.conn = _make_conn(self.org, require_signature=False)

    def test_invalid_token_returns_404(self):
        c = Client()
        r = c.post('/security/webhook/bogus-token/', data='{}',
                   content_type='application/json')
        self.assertEqual(r.status_code, 404)

    def test_invalid_hmac_returns_403(self):
        c = Client()
        r = c.post(
            f'/security/webhook/{self.conn.issued_webhook_token}/',
            data='{"id":"1","title":"x"}',
            content_type='application/json',
            HTTP_X_CST0R_SIGNATURE='deadbeef-not-valid',
        )
        self.assertEqual(r.status_code, 403)

    def test_valid_unsigned_post_persists_alert(self):
        # No signature header — accepted (auth via token only).
        c = Client()
        r = c.post(
            f'/security/webhook/{self.conn.issued_webhook_token}/',
            data='{"id":"evt-77","title":"web hook test","severity":"high"}',
            content_type='application/json',
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['ok'], True)
        self.assertEqual(SecurityAlert.objects.filter(external_id='evt-77').count(), 1)


# ---------------------------------------------------------------------------
# Phase 23 v3.17.337 — SIEM webhook adapter
# ---------------------------------------------------------------------------

class SIEMParserTests(TestCase):
    def test_parse_cef_basic_line(self):
        from security_alerts.siem import parse_cef_line
        line = (
            'CEF:0|TestVendor|TestProduct|1.0|sig-1234|Sample Login Failure|7|'
            'src=10.0.0.1 dvchost=workstation-3 msg=Failed login attempt rt=1700000000'
        )
        out = parse_cef_line(line)
        self.assertIsNotNone(out)
        self.assertEqual(out['title'], 'Sample Login Failure')
        self.assertEqual(out['severity'], 'high')
        self.assertEqual(out['asset_hint'], 'workstation-3')
        self.assertIn('Failed login attempt', out['description'])
        self.assertEqual(out['raw_payload']['vendor'], 'TestVendor')

    def test_parse_cef_returns_none_on_non_cef(self):
        from security_alerts.siem import parse_cef_line
        self.assertIsNone(parse_cef_line('not a cef line'))
        self.assertIsNone(parse_cef_line(''))

    def test_severity_bucket_numeric_and_string(self):
        from security_alerts.siem import _bucket_severity
        self.assertEqual(_bucket_severity(0), 'low')
        self.assertEqual(_bucket_severity(5), 'medium')
        self.assertEqual(_bucket_severity(8), 'high')
        self.assertEqual(_bucket_severity(10), 'critical')
        self.assertEqual(_bucket_severity('critical'), 'critical')
        self.assertEqual(_bucket_severity('CRITICAL'), 'critical')
        self.assertEqual(_bucket_severity('low'), 'low')
        self.assertEqual(_bucket_severity(None), 'medium')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SIEMWebhookReceiverTests(TestCase):
    def setUp(self):
        _seed_psa()
        self.org = _make_org()
        self.endpoint = SIEMWebhookEndpoint.objects.create(
            organization=self.org, name='Splunk-feed',
            expected_format='cef', default_severity='medium',
            require_hmac=False,  # signature optional (endpoints made before v3.17.715)
        )

    def test_unknown_token_returns_404(self):
        c = Client()
        r = c.post('/security/siem/webhook/no-such-token/', data='CEF:0|x|y|1|1|t|5|',
                   content_type='text/plain')
        self.assertEqual(r.status_code, 404)

    def test_invalid_hmac_returns_403(self):
        import hmac, hashlib
        c = Client()
        body = b'CEF:0|Vendor|Prod|1|sig-1|test|5|src=1.2.3.4'
        r = c.post(
            f'/security/siem/webhook/{self.endpoint.issued_token}/',
            data=body, content_type='text/plain',
            HTTP_X_CST0R_SIGNATURE='deadbeef-not-valid',
        )
        self.assertEqual(r.status_code, 403)

    def test_cef_ingestion_creates_security_alert(self):
        c = Client()
        body = (
            'CEF:0|Splunk|Enterprise|9.0|firewall-1234|Suspicious Login|9|'
            'src=10.0.0.5 dvchost=mail-server msg=multiple failed logins'
        )
        r = c.post(
            f'/security/siem/webhook/{self.endpoint.issued_token}/',
            data=body, content_type='text/plain',
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['imported'], 1)
        alert = SecurityAlert.objects.get(siem_endpoint=self.endpoint)
        self.assertEqual(alert.title, 'Suspicious Login')
        self.assertEqual(alert.severity, 'critical')
        self.assertEqual(alert.asset_hint, 'mail-server')

    def test_dedupe_on_repeat_ingestion(self):
        c = Client()
        body = (
            'CEF:0|Vendor|Prod|1.0|sig-dedupe|Repeat Event|6|'
            'externalId=EVT-7777 dvchost=db-host'
        )
        c.post(f'/security/siem/webhook/{self.endpoint.issued_token}/',
               data=body, content_type='text/plain')
        c.post(f'/security/siem/webhook/{self.endpoint.issued_token}/',
               data=body, content_type='text/plain')
        # Should be one row, not two.
        self.assertEqual(SecurityAlert.objects.filter(siem_endpoint=self.endpoint).count(), 1)

    def test_valid_hmac_accepts_request(self):
        import hmac, hashlib
        body = b'CEF:0|Vendor|Prod|1.0|sig-2|HMAC-protected|7|src=10.0.0.9'
        sig = hmac.new(self.endpoint.hmac_secret.encode('utf-8'), body, hashlib.sha256).hexdigest()
        c = Client()
        r = c.post(
            f'/security/siem/webhook/{self.endpoint.issued_token}/',
            data=body, content_type='text/plain',
            HTTP_X_CST0R_SIGNATURE=sig,
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['imported'], 1)

    def test_require_hmac_rejects_missing_signature(self):
        self.endpoint.require_hmac = True
        self.endpoint.save(update_fields=['require_hmac'])
        c = Client()
        r = c.post(
            f'/security/siem/webhook/{self.endpoint.issued_token}/',
            data='CEF:0|v|p|1|x|t|5|', content_type='text/plain',
        )
        self.assertEqual(r.status_code, 403)

    def test_json_payload_ingestion(self):
        self.endpoint.expected_format = 'json'
        self.endpoint.save(update_fields=['expected_format'])
        c = Client()
        body = '{"id": "abc-9", "title": "JSON event", "severity": "high", "host": "web-01"}'
        r = c.post(
            f'/security/siem/webhook/{self.endpoint.issued_token}/',
            data=body, content_type='application/json',
        )
        self.assertEqual(r.status_code, 200)
        alert = SecurityAlert.objects.get(siem_endpoint=self.endpoint, external_id='abc-9')
        self.assertEqual(alert.severity, 'high')
        self.assertEqual(alert.asset_hint, 'web-01')


# ---------------------------------------------------------------------------
# Phase 23 v3.17.338 — SecurityIncident + timeline correlation
# ---------------------------------------------------------------------------

class SecurityIncidentCorrelationTests(TestCase):
    def setUp(self):
        self.org = _make_org()
        self.conn = _make_conn(self.org)

    def _make_alert(self, ext, severity='high', asset='workstation-1'):
        return SecurityAlert.objects.create(
            connection=self.conn, organization=self.org,
            external_id=ext, severity=severity,
            title=f'{severity} on {asset}', asset_hint=asset,
        )

    def test_first_alert_opens_incident(self):
        a1 = self._make_alert('a-1')
        inc = _correlate_alert_to_incident(a1)
        self.assertIsNotNone(inc.pk)
        self.assertEqual(inc.organization, self.org)
        self.assertEqual(inc.severity, 'high')
        self.assertEqual(inc.asset_hint, 'workstation-1')
        self.assertIn(a1, inc.alerts.all())
        # Timeline event for opening
        self.assertEqual(inc.events.filter(kind='opened').count(), 1)

    def test_second_matching_alert_attaches_to_same_incident(self):
        a1 = self._make_alert('a-1')
        inc1 = _correlate_alert_to_incident(a1)
        a2 = self._make_alert('a-2')
        inc2 = _correlate_alert_to_incident(a2)
        self.assertEqual(inc1.pk, inc2.pk)
        self.assertEqual(inc1.alerts.count(), 2)
        self.assertEqual(inc1.events.filter(kind='alert_added').count(), 1)

    def test_different_severity_opens_new_incident(self):
        a1 = self._make_alert('a-1', severity='high')
        inc1 = _correlate_alert_to_incident(a1)
        a2 = self._make_alert('a-2', severity='critical')
        inc2 = _correlate_alert_to_incident(a2)
        self.assertNotEqual(inc1.pk, inc2.pk)

    def test_resolved_incident_does_not_correlate(self):
        a1 = self._make_alert('a-1')
        inc1 = _correlate_alert_to_incident(a1)
        inc1.status = 'resolved'
        inc1.save(update_fields=['status'])
        a2 = self._make_alert('a-2')
        inc2 = _correlate_alert_to_incident(a2)
        self.assertNotEqual(inc1.pk, inc2.pk)

    def test_add_event_helper(self):
        a1 = self._make_alert('a-1')
        inc = _correlate_alert_to_incident(a1)
        ev = inc.add_event(kind='note', message='analyst comment')
        self.assertEqual(ev.kind, 'note')
        self.assertEqual(ev.message, 'analyst comment')
        self.assertEqual(ev.incident, inc)


_TEST_STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}


@override_settings(
    MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False,
    STORAGES=_TEST_STORAGES,
)
class SecurityIncidentViewTests(TestCase):
    def setUp(self):
        self.org = _make_org()
        self.user = User.objects.create_user(
            username='analyst', password='pw', is_superuser=True, is_staff=True,
        )
        from accounts.models import Membership
        Membership.objects.create(
            user=self.user, organization=self.org, is_active=True,
        )
        self.incident = SecurityIncident.objects.create(
            organization=self.org, title='Test incident', severity='high',
        )

    def test_incident_detail_view(self):
        c = Client()
        c.force_login(self.user)
        r = c.get(f'/security/incidents/{self.incident.pk}/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Test incident')

    def test_incident_decide_acknowledge(self):
        c = Client()
        c.force_login(self.user)
        r = c.post(
            f'/security/incidents/{self.incident.pk}/decide/',
            data={'decision': 'acknowledge'},
        )
        self.assertEqual(r.status_code, 302)
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status, 'investigating')
        self.assertIsNotNone(self.incident.acknowledged_at)
        self.assertEqual(self.incident.events.filter(kind='acknowledged').count(), 1)


# ---------------------------------------------------------------------------
# Phase 23 v3.17.339 — Exposure scoring
# ---------------------------------------------------------------------------

class ExposureScoringTests(TestCase):
    def setUp(self):
        self.org = _make_org()
        self.conn = _make_conn(self.org)

    def test_zero_for_clean_org(self):
        from security_alerts.exposure import compute_exposure_score
        self.assertEqual(compute_exposure_score(self.org), 0)

    def test_severity_weights_increase_score(self):
        from security_alerts.exposure import compute_exposure_score
        # One critical alert → weight 25.
        SecurityAlert.objects.create(
            connection=self.conn, organization=self.org,
            external_id='sev-c', severity='critical', title='c',
        )
        score_after_critical = compute_exposure_score(self.org)
        self.assertGreaterEqual(score_after_critical, 25)
        # Adding a low alert raises it further.
        SecurityAlert.objects.create(
            connection=self.conn, organization=self.org,
            external_id='sev-l', severity='low', title='l',
        )
        score_after_low = compute_exposure_score(self.org)
        self.assertGreater(score_after_low, score_after_critical)

    def test_resolved_alerts_dont_count(self):
        from security_alerts.exposure import compute_exposure_score
        SecurityAlert.objects.create(
            connection=self.conn, organization=self.org,
            external_id='r-1', severity='critical', title='resolved',
            status='resolved',
        )
        self.assertEqual(compute_exposure_score(self.org), 0)

    def test_recompute_for_org_persists(self):
        from security_alerts.exposure import recompute_for_org
        SecurityAlert.objects.create(
            connection=self.conn, organization=self.org,
            external_id='p-1', severity='high', title='h',
        )
        score = recompute_for_org(self.org)
        self.assertGreater(score, 0)
        self.org.refresh_from_db()
        self.assertEqual(self.org.exposure_score, score)
        self.assertIsNotNone(self.org.exposure_score_updated_at)

    def test_management_command_updates_all_orgs(self):
        from io import StringIO
        SecurityAlert.objects.create(
            connection=self.conn, organization=self.org,
            external_id='m-1', severity='medium', title='m',
        )
        out = StringIO()
        call_command('recompute_exposure_scores', stdout=out)
        self.org.refresh_from_db()
        self.assertGreater(self.org.exposure_score, 0)


# ---------------------------------------------------------------------------
# Phase 23 v3.17.340 — Incident SLA tracking
# ---------------------------------------------------------------------------

class IncidentSLATests(TestCase):
    def setUp(self):
        self.org = _make_org()
        self.policy = SecurityIncidentSLAPolicy.objects.create(
            organization=self.org, severity='high',
            acknowledge_minutes=15, contain_minutes=60, resolve_minutes=240,
        )

    def _incident(self, **kwargs):
        defaults = dict(organization=self.org, title='t', severity='high')
        defaults.update(kwargs)
        return SecurityIncident.objects.create(**defaults)

    def test_no_breach_when_inside_windows(self):
        # Fresh incident → no targets crossed → no breaches.
        inc = self._incident()
        new = evaluate_incident_breaches(inc)
        self.assertEqual(new, [])
        self.assertEqual(inc.events.filter(kind='sla_breach').count(), 0)

    def test_acknowledge_breach_recorded_when_overdue(self):
        inc = self._incident()
        # Backdate opened_at past the acknowledge target.
        SecurityIncident.objects.filter(pk=inc.pk).update(
            opened_at=timezone.now() - timedelta(minutes=20),
        )
        inc.refresh_from_db()
        new = evaluate_incident_breaches(inc)
        self.assertIn('acknowledge', new)
        self.assertEqual(inc.events.filter(kind='sla_breach').count(), 1)

    def test_breach_idempotent(self):
        inc = self._incident()
        SecurityIncident.objects.filter(pk=inc.pk).update(
            opened_at=timezone.now() - timedelta(minutes=300),
        )
        inc.refresh_from_db()
        evaluate_incident_breaches(inc)
        evaluate_incident_breaches(inc)
        # All three targets crossed but each only once.
        self.assertEqual(inc.events.filter(kind='sla_breach').count(), 3)

    def test_met_inside_target_no_breach(self):
        inc = self._incident()
        # Set opened_at 30 min ago; acknowledged 10 min after (within 15min target).
        opened = timezone.now() - timedelta(minutes=30)
        SecurityIncident.objects.filter(pk=inc.pk).update(
            opened_at=opened,
            acknowledged_at=opened + timedelta(minutes=10),
        )
        inc.refresh_from_db()
        new = evaluate_incident_breaches(inc)
        # Acknowledge was met. Contain still inside 60m window (no breach).
        # Resolve still inside 240m window. So zero breaches.
        self.assertEqual(new, [])

    def test_management_command_records_breaches(self):
        from io import StringIO
        inc = self._incident()
        SecurityIncident.objects.filter(pk=inc.pk).update(
            opened_at=timezone.now() - timedelta(minutes=400),
        )
        out = StringIO()
        call_command('check_incident_sla_breaches', stdout=out)
        inc.refresh_from_db()
        self.assertEqual(inc.events.filter(kind='sla_breach').count(), 3)


# ---------------------------------------------------------------------------
# Phase 23 v3.17.356 — Remediation playbook engine
# ---------------------------------------------------------------------------

class RemediationPlaybookTests(TestCase):
    def setUp(self):
        _seed_psa()
        self.org = _make_org()

    def _incident(self, severity='critical'):
        return SecurityIncident.objects.create(
            organization=self.org, title='t', severity=severity, status='open',
        )

    def test_find_matching_severity_min(self):
        pb = RemediationPlaybook.objects.create(
            organization=self.org, name='only-high+', match_severity_min='high',
        )
        # Low incident — no match.
        low = self._incident(severity='low')
        self.assertIsNone(find_matching_playbook(low))
        # Critical — match.
        crit = self._incident(severity='critical')
        self.assertEqual(find_matching_playbook(crit), pb)

    def test_priority_order(self):
        pb_low = RemediationPlaybook.objects.create(
            organization=self.org, name='low-prio', priority=200,
        )
        pb_high = RemediationPlaybook.objects.create(
            organization=self.org, name='high-prio', priority=10,
        )
        inc = self._incident()
        self.assertEqual(find_matching_playbook(inc), pb_high)

    def test_execute_creates_ticket(self):
        from psa.models import Ticket
        pb = RemediationPlaybook.objects.create(
            organization=self.org, name='auto-ticket',
        )
        RemediationPlaybookStep.objects.create(
            playbook=pb, order=10, action='create_ticket', config={},
        )
        inc = self._incident()
        before = Ticket.objects.count()
        results = execute_playbook(pb, inc)
        self.assertEqual(len(results), 1)
        _, status, _ = results[0]
        self.assertEqual(status, 'ok')
        self.assertEqual(Ticket.objects.count(), before + 1)
        # Timeline: one event per step, plus (SR-37) one "run started;
        # approved by ..." event recording who or what started the run.
        self.assertEqual(inc.events.filter(kind='playbook_action', message__contains='step=').count(), 1)
        self.assertEqual(inc.events.filter(kind='playbook_action', message__contains='run started').count(), 1)

    def test_execute_dry_run_no_side_effects(self):
        from psa.models import Ticket
        pb = RemediationPlaybook.objects.create(
            organization=self.org, name='auto-ticket-dry',
        )
        RemediationPlaybookStep.objects.create(
            playbook=pb, order=10, action='create_ticket', config={},
        )
        inc = self._incident()
        before = Ticket.objects.count()
        results = execute_playbook(pb, inc, dry_run=True)
        self.assertEqual(Ticket.objects.count(), before)
        _, status, _ = results[0]
        self.assertEqual(status, 'dry')

    def test_unknown_action_step_skips(self):
        pb = RemediationPlaybook.objects.create(
            organization=self.org, name='bogus',
        )
        RemediationPlaybookStep.objects.create(
            playbook=pb, order=10, action='create_ticket', config={},
        )
        # Force a bad action via .save bypassing choices validation.
        RemediationPlaybookStep.objects.filter(playbook=pb).update(action='nonexistent_action')
        inc = self._incident()
        results = execute_playbook(pb, inc)
        _, status, _ = results[0]
        self.assertEqual(status, 'skip')


# ---------------------------------------------------------------------------
# Phase 23 v3.17.359 — Threat visibility dashboard
# ---------------------------------------------------------------------------

@override_settings(
    MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False,
    STORAGES=_TEST_STORAGES,
)
class ThreatOverviewTests(TestCase):
    def setUp(self):
        self.org = _make_org()
        self.user = User.objects.create_user(
            username='soc', password='pw', is_superuser=True, is_staff=True,
        )
        from accounts.models import Membership
        Membership.objects.create(
            user=self.user, organization=self.org, is_active=True,
        )
        self.conn = _make_conn(self.org)

    def test_overview_renders_with_no_data(self):
        c = Client()
        c.force_login(self.user)
        r = c.get('/security/threat-overview/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Threat Overview')

    def test_overview_counts_open_alerts(self):
        SecurityAlert.objects.create(
            connection=self.conn, organization=self.org,
            external_id='o-1', severity='critical', title='c', status='new',
        )
        SecurityAlert.objects.create(
            connection=self.conn, organization=self.org,
            external_id='o-2', severity='high', title='h', status='acknowledged',
        )
        c = Client()
        c.force_login(self.user)
        r = c.get('/security/threat-overview/')
        self.assertEqual(r.status_code, 200)
        ctx = r.context['open_alert_counts']
        self.assertEqual(ctx['critical'], 1)
        self.assertEqual(ctx['high'], 1)

    def test_overview_includes_top_exposed_orgs(self):
        self.org.exposure_score = 250
        self.org.save(update_fields=['exposure_score'])
        c = Client()
        c.force_login(self.user)
        r = c.get('/security/threat-overview/')
        self.assertIn(self.org, list(r.context['top_exposed']))

    def test_overview_wow_pct_when_no_prior_week(self):
        # Past 7d has alerts, prior 7d has none → wow_pct should be 100.
        SecurityAlert.objects.create(
            connection=self.conn, organization=self.org,
            external_id='wow-1', severity='medium', title='w',
        )
        c = Client()
        c.force_login(self.user)
        r = c.get('/security/threat-overview/')
        self.assertEqual(r.context['wow_pct'], 100.0)


# ---------------------------------------------------------------------------
# Phase 23 v3.17.362 — OPTIONAL AI incident summarization
# ---------------------------------------------------------------------------

class AISummarizationTests(TestCase):
    def setUp(self):
        self.org = _make_org()
        self.incident = SecurityIncident.objects.create(
            organization=self.org, title='Suspicious login burst', severity='high',
            asset_hint='workstation-7', status='open',
        )

    def test_disabled_when_psa_ai_off(self):
        from core.models import SystemSetting
        from security_alerts.ai_summarizer import summarize_incident
        ss = SystemSetting.get_settings()
        ss.psa_ai_enabled = False
        ss.save()
        result = summarize_incident(self.incident)
        self.assertFalse(result['ok'])
        self.assertFalse(result['enabled'])
        self.assertIn('disabled', result['reason'].lower())
        # No timeline note added.
        self.assertEqual(self.incident.events.filter(kind='note').count(), 0)

    def test_enabled_returns_summary_and_writes_timeline(self):
        from core.models import SystemSetting
        from security_alerts.ai_summarizer import summarize_incident
        ss = SystemSetting.get_settings()
        ss.psa_ai_enabled = True
        ss.save()
        result = summarize_incident(self.incident)
        self.assertTrue(result['ok'])
        self.assertTrue(result['enabled'])
        self.assertIn('workstation-7', result['summary'])
        self.assertGreater(len(result['next_steps']), 0)
        # Timeline note recorded.
        self.assertEqual(self.incident.events.filter(kind='note').count(), 1)

    def test_provider_error_returns_failure(self):
        from core.models import SystemSetting
        from security_alerts import ai_summarizer
        ss = SystemSetting.get_settings()
        ss.psa_ai_enabled = True
        ss.save()
        def raise_provider(incident, **kwargs):
            raise RuntimeError('boom')
        ai_summarizer.set_provider(raise_provider)
        try:
            result = ai_summarizer.summarize_incident(self.incident)
        finally:
            ai_summarizer.set_provider(None)
        self.assertFalse(result['ok'])
        self.assertTrue(result['enabled'])
        self.assertIn('boom', result['reason'])


class MTTAQueryTests(TestCase):
    def test_unacked_alerts_counted(self):
        from reports.queries import security_alert_mtta
        org = _make_org()
        conn = _make_conn(org)
        SecurityAlert.objects.create(
            connection=conn, organization=org, external_id='m-1',
            severity='high', title='unacked',
        )
        a2 = SecurityAlert.objects.create(
            connection=conn, organization=org, external_id='m-2',
            severity='high', title='acked',
        )
        a2.acknowledged_at = a2.seen_at + timedelta(minutes=15)
        a2.save(update_fields=['acknowledged_at'])

        today = date.today()
        rows = security_alert_mtta(today, today)
        # All in same client_id+vendor bucket.
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row['count'], 2)
        self.assertEqual(row['unack_count'], 1)
        self.assertEqual(row['avg_mtta_minutes'], 15)

    def test_siem_alert_without_connection(self):
        """SIEM-ingested alerts have no vendor connection; the report used
        to raise AttributeError on them (v3.17.681)."""
        from reports.queries import security_alert_mtta
        org = _make_org()
        SecurityAlert.objects.create(connection=None, organization=org, external_id='siem-1',
                                     severity='high', title='from siem')
        today = date.today()
        rows = security_alert_mtta(today, today)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['vendor'], 'SIEM')
        self.assertEqual(rows[0]['unack_count'], 1)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SecurityAlertsStaffOnlyTests(TestCase):
    """v3.17.619 — /security/ is MSP staff only; staff scope follows the
    global role instead of raw memberships."""

    def setUp(self):
        from accounts.models import Membership, RoleTemplate
        self.customer_org = _make_org('Customer', 'customer')
        self.other_org = _make_org('Other', 'other')
        conn = _make_conn(self.customer_org)
        self.alert = SecurityAlert.objects.create(
            connection=conn, organization=self.customer_org,
            client_org=self.other_org, external_id='x-1',
            severity='high', title='Other customer alert',
        )
        self.owner = User.objects.create_user('custowner', 'co@x.com', 'pw')
        Membership.objects.create(user=self.owner, organization=self.customer_org,
                                  role='owner')
        self.role = RoleTemplate.objects.create(
            name='SOC tech', security_alerts_view=True)

    def _client(self, user):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        return c

    def test_customer_owner_gets_403_everywhere(self):
        c = self._client(self.owner)
        for path in ('/security/alerts/', f'/security/alerts/{self.alert.pk}/',
                     '/security/connections/', '/security/connections/new/',
                     '/security/rules/', '/security/siem/', '/security/incidents/',
                     '/security/threat-overview/', '/security/playbooks/'):
            self.assertEqual(c.get(path).status_code, 403, path)

    def test_customer_gets_no_more_menu(self):
        r = self._client(self.owner).get('/', follow=True)
        self.assertNotContains(r, 'modulesDropdown')
        self.assertNotContains(r, '/security/alerts/')
        self.assertNotContains(r, '/crm/')

    def test_webhook_receiver_not_gated_for_signed_in_customer(self):
        r = self._client(self.owner).post(
            '/security/webhook/bogus-token/', data='{}',
            content_type='application/json')
        self.assertEqual(r.status_code, 404)

    def test_staff_with_global_role_and_no_membership_sees_alerts(self):
        from accounts.models import UserType
        tech = User.objects.create_user('soc1', 's@x.com', 'pw')
        tech.profile.user_type = UserType.STAFF
        tech.profile.global_role_template = self.role
        tech.profile.save()
        c = self._client(tech)
        r = c.get('/security/alerts/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Other customer alert')
        self.assertEqual(c.get(f'/security/alerts/{self.alert.pk}/').status_code, 200)

    def test_staff_global_role_without_view_sees_nothing(self):
        from accounts.models import RoleTemplate, UserType
        from security_alerts.views import _user_orgs
        tech = User.objects.create_user('soc2', 's2@x.com', 'pw')
        tech.profile.user_type = UserType.STAFF
        tech.profile.global_role_template = RoleTemplate.objects.create(
            name='No SOC', security_alerts_view=False)
        tech.profile.save()
        self.assertFalse(_user_orgs(tech).exists())



@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class WebhookProtectionTests(TestCase):
    """v3.17.715 (roadmap 81.5): signatures by default, signed timestamps,
    replay protection and body limits on the vendor and SIEM receivers."""

    def setUp(self):
        _seed_psa()
        self.org = _make_org()
        self.conn = _make_conn(self.org)
        self.conn_token, self.conn_secret = self.conn.issue_webhook_credentials()
        self.conn.save()
        self.endpoint = SIEMWebhookEndpoint.objects.create(
            organization=self.org, name='feed', expected_format='json', default_severity='medium')

    def sign(self, secret, body, ts=None):
        import hmac, hashlib
        material = (f'{ts}.'.encode() + body) if ts is not None else body
        return hmac.new(secret.encode(), material, hashlib.sha256).hexdigest()

    def vendor(self, body, **headers):
        return Client().post(f'/security/webhook/{self.conn_token}/', data=body,
                             content_type='application/json', **headers)

    def test_new_vendor_connection_requires_signature(self):
        self.assertTrue(self.conn.require_signature)
        body = b'{"id":"a1","title":"x"}'
        self.assertEqual(self.vendor(body).status_code, 403)
        r = self.vendor(body, HTTP_X_CST0R_SIGNATURE=self.sign(self.conn_secret, body))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(SecurityAlert.objects.filter(connection=self.conn).count(), 1)

    def test_new_siem_endpoint_requires_signature(self):
        self.assertTrue(self.endpoint.require_hmac)
        r = Client().post(f'/security/siem/webhook/{self.endpoint.issued_token}/',
                          data=b'{"title":"t"}', content_type='application/json')
        self.assertEqual(r.status_code, 403)

    def test_replay_is_acknowledged_without_overwriting(self):
        body = b'{"id":"a2","title":"Ransomware","severity":"critical"}'
        sig = self.sign(self.conn_secret, body)
        self.assertEqual(self.vendor(body, HTTP_X_CST0R_SIGNATURE=sig).status_code, 200)
        SecurityAlert.objects.filter(external_id='a2').update(severity='high')  # analyst triage
        r = self.vendor(body, HTTP_X_CST0R_SIGNATURE=sig)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['duplicate'])
        self.assertEqual(SecurityAlert.objects.get(external_id='a2').severity, 'high')

    def test_signed_timestamp_window(self):
        import time
        body = b'{"id":"a3","title":"x"}'
        now = int(time.time())
        ok = self.vendor(body, HTTP_X_CST0R_TIMESTAMP=str(now),
                         HTTP_X_CST0R_SIGNATURE=self.sign(self.conn_secret, body, now))
        self.assertEqual(ok.status_code, 200)
        old = now - 3600
        stale = self.vendor(body, HTTP_X_CST0R_TIMESTAMP=str(old),
                            HTTP_X_CST0R_SIGNATURE=self.sign(self.conn_secret, body, old))
        self.assertEqual(stale.status_code, 401)
        # a timestamp that the signature does not cover is refused
        forged = self.vendor(b'{"id":"a4"}', HTTP_X_CST0R_TIMESTAMP=str(now),
                             HTTP_X_CST0R_SIGNATURE=self.sign(self.conn_secret, b'{"id":"a4"}'))
        self.assertEqual(forged.status_code, 403)

    def test_siem_json_without_id_is_not_duplicated_on_redelivery(self):
        body = b'{"title":"Disk full","severity":"high"}'
        sig = self.sign(self.endpoint.hmac_secret, body)
        url = f'/security/siem/webhook/{self.endpoint.issued_token}/'
        for _ in range(3):
            r = Client().post(url, data=body, content_type='application/json', HTTP_X_CST0R_SIGNATURE=sig)
            self.assertEqual(r.status_code, 200)
        self.assertEqual(SecurityAlert.objects.filter(siem_endpoint=self.endpoint).count(), 1)

    def test_failed_processing_releases_the_claim(self):
        from unittest import mock
        body = b'{"id":"a5","title":"x"}'
        sig = self.sign(self.conn_secret, body)
        with mock.patch('security_alerts.views._vendor_ingest', side_effect=RuntimeError('db down')):
            with self.assertRaises(RuntimeError):
                self.vendor(body, HTTP_X_CST0R_SIGNATURE=sig)
        r = self.vendor(body, HTTP_X_CST0R_SIGNATURE=sig)  # the sender's retry
        self.assertFalse(r.json().get('duplicate', False))
        self.assertTrue(SecurityAlert.objects.filter(external_id='a5').exists())

    def test_body_limit(self):
        from security_alerts.views import WEBHOOK_MAX_BYTES
        big = b'{"id":"a6","pad":"' + b'x' * WEBHOOK_MAX_BYTES + b'"}'
        self.assertEqual(self.vendor(big).status_code, 413)

    def test_existing_connections_keep_token_only(self):
        legacy = _make_conn(self.org, require_signature=False)
        token, _ = legacy.issue_webhook_credentials()
        legacy.save()
        r = Client().post(f'/security/webhook/{token}/', data=b'{"id":"l1","title":"x"}',
                          content_type='application/json')
        self.assertEqual(r.status_code, 200)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class VendorCapabilityHonestyTests(TestCase):
    """No page, test or poll claims an API integration that does not exist
    (gap 6.02 / 9.01): every vendor is webhook only until a working adapter
    lands. v3.17.926 (84.5): Microsoft Defender for Endpoint has one; the
    rest stay webhook only and never report success."""

    def setUp(self):
        self.org = _make_org('Honesty Co', 'honesty-co')
        self.user = User.objects.create_user(username='sec-admin', password='pw',
                                             is_superuser=True, is_staff=True)
        from accounts.models import Membership
        Membership.objects.create(user=self.user, organization=self.org, is_active=True)
        self.c = Client()
        self.c.force_login(self.user)

    def _webhook_conn(self, **kwargs):
        return SecurityVendorConnection.objects.create(
            organization=self.org, name='Webhook conn', provider='crowdstrike_falcon', category='edr', **kwargs)

    def test_only_vendors_with_a_working_adapter_poll(self):
        from security_alerts.capabilities import polls_api
        polling = {v for v, _label in SecurityVendorConnection.PROVIDER_CHOICES if polls_api(v)}
        self.assertEqual(polling, {'defender'})

    def test_form_labels_every_vendor_webhook_only(self):
        from security_alerts.forms import SecurityVendorConnectionForm
        labels = dict(SecurityVendorConnectionForm().fields['provider'].choices)
        self.assertNotIn('webhook only', labels['defender'])
        self.assertIn('webhook only', labels['crowdstrike_falcon'])
        self.assertEqual([v for v, l in labels.items() if v and 'webhook only' not in l], ['defender'])

    def test_webhook_only_vendor_has_no_api_adapter(self):
        from security_alerts.capabilities import api_adapter
        self.assertIsNone(api_adapter('crowdstrike_falcon'))

    def test_test_view_reports_not_implemented(self):
        conn = self._webhook_conn(base_url='https://graph.example.com')
        r = self.c.post(f'/security/connections/{conn.pk}/test/')
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertFalse(data['ok'])
        self.assertEqual(data['code'], 'not_implemented')
        self.assertIn('webhook', data['message'])

    def test_sync_view_does_not_mark_ok(self):
        conn = self._webhook_conn()
        r = self.c.post(f'/security/connections/{conn.pk}/sync/')
        self.assertEqual(r.status_code, 302)
        conn.refresh_from_db()
        self.assertNotEqual(conn.last_sync_status, 'ok')
        self.assertIsNone(conn.last_sync_at)

    def test_poller_skips_a_webhook_only_vendor(self):
        from io import StringIO
        conn = self._webhook_conn(api_polling_enabled=True)
        out = StringIO()
        call_command('poll_security_alerts', stdout=out)
        conn.refresh_from_db()
        self.assertIsNone(conn.last_sync_at)
        self.assertIn('webhook only', out.getvalue())

    def test_list_shows_webhook_only_and_hides_test_and_sync(self):
        conn = self._webhook_conn()
        r = self.c.get('/security/connections/')
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('Webhook only', html)
        self.assertNotIn(f'/security/connections/{conn.pk}/test/', html)
        self.assertNotIn(f'/security/connections/{conn.pk}/sync/', html)

    def test_webhook_still_ingests(self):
        _seed_psa()
        conn = _make_conn(self.org, require_signature=False)
        token = conn.issued_webhook_token
        r = self.client.post(f'/security/webhook/{token}/', data='{"external_id": "x1", "title": "t", "severity": "high"}',
                             content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content[:200])
        self.assertTrue(SecurityAlert.objects.filter(connection=conn, external_id='x1').exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class WebhookSeverityTests(TestCase):
    """SR-10: a vendor's severity is mapped onto the known choices."""

    def setUp(self):
        _seed_psa()
        self.org = _make_org('Sev Co', 'sev-co')
        self.conn = _make_conn(self.org, require_signature=False)

    def post(self, ext, severity):
        import json
        return self.client.post(f'/security/webhook/{self.conn.issued_webhook_token}/',
                                data=json.dumps({'external_id': ext, 'title': 't', 'severity': severity}),
                                content_type='application/json')

    def test_known_and_numeric_and_unknown(self):
        cases = {'a1': ('CRITICAL', 'critical'), 'a2': ('9', 'critical'), 'a3': ('Sev-Ultra', 'medium'),
                 'a4': ('<b>x</b>', 'medium'), 'a5': ('informational', 'info')}
        with self.assertLogs('security_alerts.siem', level='WARNING'):
            for ext, (given, _) in cases.items():
                self.assertEqual(self.post(ext, given).status_code, 200)
        for ext, (_, expected) in cases.items():
            self.assertEqual(SecurityAlert.objects.get(connection=self.conn, external_id=ext).severity, expected)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class VendorProviderScreenTests(TestCase):
    """Each security vendor has its own configuration screen (owner request 2026-12-09)."""

    def setUp(self):
        from accounts.models import Membership
        self.org = _make_org('Screens Co', 'screens-co')
        self.user = User.objects.create_user(username='sec-screens', password='pw',
                                             is_superuser=True, is_staff=True)
        Membership.objects.create(user=self.user, organization=self.org, is_active=True)
        self.c = Client()
        self.c.force_login(self.user)

    def test_picker_and_screen_per_vendor(self):
        body = self.c.get('/security/connections/').content.decode()
        for value, _label in SecurityVendorConnection.PROVIDER_CHOICES:
            self.assertIn(f'/security/connections/{value.replace("_", "-")}/new/', body)
        page = self.c.get('/security/connections/sonicwall/new/').content.decode()
        self.assertIn('Add SonicWall connection', page)
        self.assertIn('type="hidden" name="provider" value="sonicwall"', page)
        # Webhook-only vendor: no credential or polling inputs, no category drop-down.
        for name in ('credentials_encrypted', 'base_url', 'poll_interval_minutes', 'category'):
            self.assertNotIn(f'name="{name}"', page)
        self.assertEqual(self.c.get('/security/connections/acme-edr/new/').status_code, 404)

    def test_create_sets_vendor_and_category_and_edit_keeps_stored_credentials(self):
        r = self.c.post('/security/connections/meraki-mx/new/', {
            'name': 'Meraki', 'provider': 'defender', 'is_active': 'on', 'require_signature': 'on'})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'webhook-url-input')
        conn = SecurityVendorConnection.objects.get(name='Meraki')
        self.assertEqual((conn.provider, conn.category), ('meraki_mx', 'firewall'))
        conn.credentials_encrypted = 'old-blob-secret'
        conn.save()
        r = self.c.post(f'/security/connections/{conn.pk}/edit/', {
            'name': 'Meraki 2', 'provider': 'eset', 'is_active': 'on'})
        self.assertEqual(r.status_code, 302)
        conn.refresh_from_db()
        self.assertEqual((conn.name, conn.provider, conn.credentials_encrypted), ('Meraki 2', 'meraki_mx', 'old-blob-secret'))
        page = self.c.get(f'/security/connections/{conn.pk}/edit/').content.decode()
        self.assertNotIn('old-blob-secret', page)

    def test_validation_old_url_and_refusal(self):
        r = self.c.post('/security/connections/eset/new/', {'name': '', 'is_active': 'on'})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(SecurityVendorConnection.objects.filter(provider='eset').exists())
        r = self.c.get('/security/connections/new/')
        self.assertRedirects(r, '/security/connections/', fetch_redirect_response=False)
        plain = User.objects.create_user(username='sec-plain', password='pw')
        c = Client()
        c.force_login(plain)
        self.assertEqual(c.get('/security/connections/eset/new/').status_code, 403)
