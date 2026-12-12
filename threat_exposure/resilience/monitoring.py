"""118.13 Monitoring and incident response: pre-fill, incident records,
timelines and the engine's incident inputs.

Pre-fill reads the monitoring and alerting configuration Clientst0r already
holds (security vendor connections, SIEM webhook endpoints, RMM connections,
backup monitoring connections, security alert rules and incident SLA
policies). A source that stopped reporting is passed as disconnected, so it
reads as stale and never as healthy.

Incidents are security_alerts.SecurityIncident rows; an IncidentRecord links
one (or records an incident that never produced an alert). `engine_incidents`
returns the engine's Incident inputs: every record (an unresolved confirmed
compromise triggers the active_compromise override, floor 100) plus every open
SecurityIncident nobody has linked yet, passed as unconfirmed (it raises
likelihood, never the override).
"""
from __future__ import annotations

from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .capture import Suggestion

VENDOR_STALE_AFTER = timedelta(minutes=120)
SIEM_STALE_AFTER = timedelta(days=7)
RMM_STALE_AFTER = timedelta(hours=48)


def _customer_q(org, owner='organization', client='client_org'):
    return Q(**{client: org}) | Q(**{owner: org, f'{client}__isnull': True})


def _vendor_connected(conn, now):
    if not conn.sync_enabled or conn.last_sync_at is None:
        return False
    if 'error' in (conn.last_sync_status or '').lower():
        return False
    limit = max(VENDOR_STALE_AFTER, timedelta(minutes=3 * (conn.poll_interval_minutes or 5)))
    return now - conn.last_sync_at <= limit


def _rmm_connected(conn, now):
    status = (conn.last_sync_status or '').lower()
    return bool(conn.last_sync_at and now - conn.last_sync_at <= RMM_STALE_AFTER
                and 'error' not in status and 'fail' not in status)


def _source_suggestion(key, label, items, now):
    """items: [(name, connected, last_contact, src dict)]"""
    connected = [i for i in items if i[1]]
    contacts = [i[2] for i in items if i[2]]
    observed = max(contacts) if contacts else now
    names = ', '.join(i[0] for i in items[:5])
    if connected:
        summary = f'{label}: {len(connected)} of {len(items)} sources reporting ({names}).'
    else:
        summary = f'{label}: no source has reported recently ({names}); the last data is stale.'
    return Suggestion(key, 'enabled_unverified' if len(connected) == len(items) else 'partially_implemented',
                      summary, 'integration_observed', [i[3] for i in items][:20], observed_at=observed,
                      source_connected=bool(connected))


def monitoring_sources(org, now=None):
    """{key: [(name, connected, last_contact, source)]} of the monitoring
    sources configured for the customer."""
    from integrations.models import RMMConnection
    from security_alerts.models import SecurityVendorConnection, SIEMWebhookEndpoint
    now = now or timezone.now()
    out = {'edr': [], 'firewall': [], 'siem': [], 'rmm': [], 'backup': []}
    for c in SecurityVendorConnection.objects.filter(_customer_q(org), is_active=True).order_by('name'):
        bucket = 'firewall' if c.category == 'firewall' else 'edr'
        out[bucket].append((c.name, _vendor_connected(c, now), c.last_sync_at,
                            {'type': 'security_alerts.SecurityVendorConnection', 'id': c.pk, 'label': c.name[:120]}))
    for e in SIEMWebhookEndpoint.objects.filter(_customer_q(org), is_active=True).order_by('name'):
        ok = bool(e.last_seen_at and now - e.last_seen_at <= SIEM_STALE_AFTER)
        out['siem'].append((e.name, ok, e.last_seen_at,
                            {'type': 'security_alerts.SIEMWebhookEndpoint', 'id': e.pk, 'label': e.name[:120]}))
    for r in RMMConnection.objects.filter(organization=org, is_active=True).order_by('name'):
        out['rmm'].append((r.name, _rmm_connected(r, now), r.last_sync_at,
                           {'type': 'integrations.RMMConnection', 'id': r.pk, 'label': r.name[:120]}))
    try:
        from backup_monitoring.health import connection_freshness
        from backup_monitoring.models import BackupConnection
        for b in BackupConnection.objects.filter(Q(organization=org) | Q(customer=org)).order_by('name'):
            freshness, contact = connection_freshness(b, now)
            out['backup'].append((b.name, freshness == 'fresh', contact,
                                  {'type': 'backup_monitoring.BackupConnection', 'id': b.pk, 'label': b.name[:120]}))
    except Exception:  # pragma: no cover - backup monitoring is optional
        pass
    return out


def suggestions(org, now=None):
    from security_alerts.models import SecurityAlertRule, SecurityIncidentSLAPolicy
    now = now or timezone.now()
    out = []
    sources = monitoring_sources(org, now)
    for bucket, key, label in (('edr', 'monitoring-edr-monitoring', 'EDR / antivirus monitoring'),
                               ('firewall', 'monitoring-firewall-monitoring', 'Firewall monitoring'),
                               ('siem', 'monitoring-siem', 'SIEM webhook endpoints'),
                               ('rmm', 'monitoring-rmm-monitoring', 'RMM monitoring'),
                               ('backup', 'monitoring-backup-monitoring-response', 'Backup monitoring')):
        if sources[bucket]:
            out.append(_source_suggestion(key, label, sources[bucket], now))
    every = [i for items in sources.values() for i in items]
    if every:
        down = [i for i in every if not i[1]]
        contacts = [i[2] for i in every if i[2]]
        if not down:
            state, summary = 'verified_effective', f'All {len(every)} monitoring sources are reporting.'
        elif len(down) == len(every):
            state, summary = 'failed', f'None of the {len(every)} monitoring sources has reported recently.'
        else:
            state = 'partially_implemented'
            summary = (f'{len(down)} of {len(every)} monitoring sources have stopped reporting: '
                       + ', '.join(i[0] for i in down[:5]) + '.')
        out.append(Suggestion('monitoring-no-monitoring-failures', state, summary, 'integration_observed',
                              [i[3] for i in down or every][:20], observed_at=max(contacts) if contacts else now,
                              source_connected=True))
    rules = list(SecurityAlertRule.objects.filter(is_active=True).filter(
        Q(match_client_org=org) | Q(match_client_org__isnull=True)).order_by('priority', 'pk')[:50])
    if rules:
        src = [{'type': 'security_alerts.SecurityAlertRule', 'id': r.pk, 'label': r.name[:120]} for r in rules]
        out.append(Suggestion('monitoring-security-alert-routing', 'enabled_unverified',
                              f'{len(rules)} active security alert rules apply to this customer.', 'manual', src))
        ticketing = [r for r in rules if r.action == 'create_ticket']
        if ticketing:
            out.append(Suggestion('monitoring-ticket-creation-from-alerts', 'enabled_unverified',
                                  f'{len(ticketing)} alert rules create tickets.', 'manual', src))
    slas = list(SecurityIncidentSLAPolicy.objects.filter(is_active=True).filter(
        Q(client_org=org) | Q(client_org__isnull=True))[:20])
    if slas:
        out.append(Suggestion('monitoring-alert-acknowledgement', 'enabled_unverified',
                              f'{len(slas)} incident SLA policies set acknowledgement targets.', 'manual',
                              [{'type': 'security_alerts.SecurityIncidentSLAPolicy', 'id': p.pk,
                                'label': p.get_severity_display()} for p in slas]))
    return out


# --- incidents --------------------------------------------------------------------------

def security_incidents_for(org):
    """The customer's SecurityIncident rows (customer match of the security module)."""
    from security_alerts.models import SecurityIncident
    return SecurityIncident.objects.filter(_customer_q(org))


def unlinked_open_incidents(org):
    return security_incidents_for(org).filter(threat_record__isnull=True).exclude(
        status__in=('resolved', 'closed')).order_by('-opened_at')


def engine_incidents(org):
    """Incident inputs for the engine (threat_exposure.scoring.Incident),
    sorted by id. Contract for the adapter (ARCHITECTURE.md section 3)."""
    from ..models import IncidentRecord
    from ..models.resilience import SECURITY_INCIDENT_STATUS_MAP
    from ..scoring import Incident
    out = [r.to_engine() for r in IncidentRecord.objects.filter(organization=org).select_related('security_incident')]
    for si in unlinked_open_incidents(org):
        out.append(Incident(incident_id=f'security-incident:{si.pk}', scope_id=None,
                            severity=si.severity if si.severity in ('critical', 'high', 'medium', 'low', 'info')
                            else 'medium', status=SECURITY_INCIDENT_STATUS_MAP.get(si.status, 'active'),
                            confirmed_compromise=False, title=si.title))
    return tuple(sorted(out, key=lambda i: i.incident_id))


def active_compromise(org):
    """True when an unresolved confirmed compromise is on record."""
    from ..models import IncidentRecord
    return any(r.triggers_active_compromise for r in
               IncidentRecord.objects.filter(organization=org, confirmed_compromise=True)
               .select_related('security_incident'))


def derive_timeline(user, record, *, request=None):
    """Add the milestones the linked security incident already records
    (opened, alerts, acknowledged, contained, resolved, closed). Each event
    names its source; deriving again adds nothing twice. Returns the new
    events."""
    from .. import audit
    from ..models import IncidentTimelineEvent
    si = record.security_incident
    if si is None:
        return []
    ref = f'security_alerts.SecurityIncident:{si.pk}'
    wanted = []
    if si.opened_at:
        wanted.append(('si:detection', 'detection', si.opened_at, 'confirmed', 'security_incident', ref, None,
                       'Incident opened in the security alerts module.'))
    alerts = list(si.alerts.order_by('seen_at', 'pk')[:200])
    first_occurred = min((a.occurred_at for a in alerts if a.occurred_at), default=None)
    if first_occurred:
        alert = next(a for a in alerts if a.occurred_at == first_occurred)
        wanted.append(('si:first_suspicious', 'first_suspicious', first_occurred, 'unverified', 'security_alert',
                       f'security_alerts.SecurityAlert:{alert.pk}', alert,
                       'Earliest activity time the alert source reported; not confirmed as malicious.'))
    if alerts:
        wanted.append(('si:alert_generated', 'alert_generated', alerts[0].seen_at, 'confirmed', 'security_alert',
                       f'security_alerts.SecurityAlert:{alerts[0].pk}', alerts[0],
                       'First alert of the incident received.'))
    for attr, milestone, note in (('acknowledged_at', 'acknowledged', 'Incident acknowledged.'),
                                  ('contained_at', 'contained', 'Incident marked contained.'),
                                  ('resolved_at', 'remediated', 'Incident marked resolved.'),
                                  ('closed_at', 'closed', 'Incident closed.')):
        at = getattr(si, attr)
        if at:
            wanted.append((f'si:{milestone}', milestone, at, 'confirmed', 'security_incident', ref, None, note))
    created = []
    with transaction.atomic():
        existing = set(IncidentTimelineEvent.objects.filter(incident=record).exclude(derived_key='')
                       .values_list('derived_key', flat=True))
        for key, milestone, at, certainty, source, reference, alert, note in wanted:
            if key in existing:
                continue
            created.append(IncidentTimelineEvent.objects.create(
                organization=record.organization, incident=record, milestone=milestone, occurred_at=at,
                certainty=certainty, evidence_source=source, evidence_reference=reference, source_alert=alert,
                derived_key=key, note=note, created_by=user, updated_by=user))
        if created:
            audit.record(user, 'create', record, f'{len(created)} timeline events derived from the security incident',
                         event='threat_incident_timeline_derived', organization=record.organization,
                         request=request, extra={'milestones': [e.milestone for e in created]})
    return created


def timeline_metrics(events):
    """Elapsed times between milestones. Each says whether both ends are
    confirmed; otherwise it is labelled an estimate."""
    first = {}
    for e in sorted(events, key=lambda e: (e.occurred_at, e.pk or 0)):
        first.setdefault(e.milestone, e)
    pairs = (('first_suspicious', 'detection', 'Time to detect'),
             ('detection', 'acknowledged', 'Time to acknowledge'),
             ('detection', 'contained', 'Time to contain'),
             ('detection', 'remediated', 'Time to remediate'),
             ('patch_available', 'remediated', 'Patch available to remediation'))
    out = []
    for a, b, label in pairs:
        if a in first and b in first and first[b].occurred_at >= first[a].occurred_at:
            delta = first[b].occurred_at - first[a].occurred_at
            out.append({'label': label, 'delta': delta, 'hours': round(delta.total_seconds() / 3600, 1),
                        'confirmed': first[a].is_confirmed and first[b].is_confirmed})
    return out
