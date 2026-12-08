"""Compliance alerts (106.3). Run after every sync and on every scheduler tick.

Per device (current devices only, thresholds from MdmPolicy per customer):
  noncompliant  the provider reports the device not compliant (or in error)
  unencrypted   the provider reports encryption off (never when not reported)
  stale         last check-in older than the policy's stale_days (only where
                the provider reports check-ins)
Per connection:
  sync_stale            no successful sync for 3 × the interval (min 26 h)
  credentials_expiring  the recorded secret / key expiry is within 30 days

While a connection is stale nothing is concluded from its old device data:
only `sync_stale` is raised and the other live alerts are left alone.
One live alert per (connection, dedup_key); a re-evaluation updates it;
alerts whose condition cleared are resolved. Alerts reach the shared event
layer (events app, source "mdm") and, by policy, become tickets.
"""
import logging
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import ALERT_ACK, ALERT_OPEN, ALERT_RESOLVED, MdmAlert, MdmConnection, MdmPolicy

logger = logging.getLogger('mdm')


def sync_stale_after(conn):
    return timedelta(minutes=max(conn.sync_interval_minutes * 3, 26 * 60))


def connection_freshness(conn, now=None):
    """'inactive' / 'never' / 'stale' / 'fresh'."""
    now = now or timezone.now()
    if not conn.active:
        return 'inactive'
    if conn.last_sync_at is None:
        return 'never'
    return 'stale' if now - conn.last_sync_at > sync_stale_after(conn) else 'fresh'


def _desired(conn, now):
    out, policies = {}, {}
    for d in conn.devices.filter(removed_at__isnull=True).select_related('organization'):
        if d.organization_id not in policies:
            policies[d.organization_id] = MdmPolicy.for_org(d.organization_id)
        p = policies[d.organization_id]
        base = dict(organization_id=d.organization_id, device=d)
        label = d.name or d.serial_number or d.provider_id
        if p.alert_noncompliant and d.compliance in ('noncompliant', 'error'):
            out[f'noncompliant:{d.pk}'] = dict(base, kind='noncompliant', severity='warning',
                                               title=f'Device not compliant: {label}',
                                               detail=d.compliance_detail or f'{conn.get_provider_display()} reports '
                                                                             f'"{d.get_compliance_display()}".')
        if p.alert_unencrypted and d.encrypted is False:
            out[f'unencrypted:{d.pk}'] = dict(base, kind='unencrypted', severity='critical',
                                              title=f'Device not encrypted: {label}',
                                              detail=f'{conn.get_provider_display()} reports disk / data encryption off.')
        if p.alert_stale and d.last_checkin_at and now - d.last_checkin_at > timedelta(days=p.stale_days):
            days = (now - d.last_checkin_at).days
            out[f'stale:{d.pk}'] = dict(base, kind='stale', severity='warning',
                                        title=f'Device has not checked in for {days} days: {label}',
                                        detail=f'Last check-in {d.last_checkin_at:%Y-%m-%d %H:%M} UTC; threshold '
                                               f'{p.stale_days} days.')
    return out


def _credential_alert(conn, now):
    if conn.credentials_expire_on and conn.credentials_expire_on <= (now + timedelta(days=30)).date():
        past = conn.credentials_expire_on < now.date()
        return {'credentials_expiring': dict(
            organization_id=conn.organization_id, kind='credentials_expiring',
            severity='critical' if past else 'warning',
            title=f'{"Credentials expired" if past else "Credentials expire soon"}: {conn.name}',
            detail=f'Recorded expiry {conn.credentials_expire_on:%Y-%m-%d}. Rotate the secret or key on the connection.')}
    return {}


def _upsert(conn, key, fields, now):
    live = MdmAlert.objects.filter(connection=conn, dedup_key=key, status__in=[ALERT_OPEN, ALERT_ACK]).first()
    if live is not None:
        live.last_seen_at, live.occurrences = now, live.occurrences + 1
        live.title, live.detail, live.severity = fields['title'][:300], fields['detail'], fields['severity']
        live.organization_id = fields.get('organization_id')
        live.save(update_fields=['last_seen_at', 'occurrences', 'title', 'detail', 'severity', 'organization'])
        return live, False
    try:
        with transaction.atomic():
            return MdmAlert.objects.create(connection=conn, dedup_key=key, first_seen_at=now, last_seen_at=now,
                                           **dict(fields, title=fields['title'][:300])), True
    except IntegrityError:
        return MdmAlert.objects.get(connection=conn, dedup_key=key, status__in=[ALERT_OPEN, ALERT_ACK]), False


def evaluate_connection(conn, now=None):
    now = now or timezone.now()
    stats = {'opened': 0, 'resolved': 0, 'live': 0}
    if not conn.active:
        return stats
    freshness = connection_freshness(conn, now)
    desired = _credential_alert(conn, now)
    if freshness == 'never':
        resolve_missing = False
    elif freshness == 'stale':
        desired['sync_stale'] = dict(
            organization_id=conn.organization_id, kind='sync_stale', severity='warning',
            title=f'No recent device data from {conn.name}',
            detail=f'Last successful sync {conn.last_sync_at:%Y-%m-%d %H:%M} UTC. '
                   f'{conn.last_sync_error or "Device compliance shown is not current."}')
        resolve_missing = False
    else:
        desired.update(_desired(conn, now))
        resolve_missing = True
    new = []
    for key, fields in desired.items():
        alert, created = _upsert(conn, key, fields, now)
        stats['live'] += 1
        if created:
            stats['opened'] += 1
            new.append(alert)
    live = MdmAlert.objects.filter(connection=conn, status__in=[ALERT_OPEN, ALERT_ACK]).exclude(dedup_key__in=list(desired))
    if not resolve_missing:
        # Only connection-level conditions can be judged without fresh data.
        live = live.filter(kind__in=['sync_stale', 'credentials_expiring'])
    for alert in live:
        alert.status, alert.resolved_at = ALERT_RESOLVED, now
        alert.save(update_fields=['status', 'resolved_at'])   # save(): the event layer hears it
        stats['resolved'] += 1
    for alert in new:
        _maybe_ticket(alert)
    return stats


def _maybe_ticket(alert):
    if alert.organization_id is None or alert.ticket_id:
        return
    if not MdmPolicy.for_org(alert.organization_id).auto_ticket:
        return
    from .tickets import create_ticket_for_alert
    try:
        create_ticket_for_alert(alert)
    except Exception:
        logger.exception('auto-ticket for MDM alert %s failed', alert.pk)


def evaluate_all(now=None):
    total = {'opened': 0, 'resolved': 0, 'live': 0}
    for conn in MdmConnection.objects.filter(active=True):
        try:
            s = evaluate_connection(conn, now)
        except Exception:
            logger.exception('MDM alert evaluation failed for connection %s', conn.pk)
            continue
        for k in total:
            total[k] += s[k]
    return total
