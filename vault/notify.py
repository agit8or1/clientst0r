"""
Vault security incident notifications (roadmap 151.13, WP-09; ARCHITECTURE.md 6.4).

One notification per incident (vault.detection notifies only the evaluator
that created it). Durable since 59.19: the notification is a
`core.DeliveryOutbox` row (kind `vault_incident`, payload the event and the
incident id only) written in the triggering transaction, tried right after
commit on the background worker and then by the scheduler (`delivery_outbox`
task) with backoff. Each channel below is a step recorded in the row's
`progress` when it is done, in the same transaction as the step's own rows
(push and webhook rows, ticket, mirror), so a retry after a crash does not
repeat it; an e-mail that went out just before a crash can be sent twice
(SMTP has no idempotency key). A failed e-mail is retried with the row; the
other channels record their own failures. Channels, all off the request path:

  web push   psa.webpush.notify_user to security administrators (users holding
             vault_security_admin where the incident applies; superusers);
  e-mail     core.mailer (SMTP timeout 15 s) to the same people, for high and
             critical incidents while VaultSecuritySettings.notify_email is on;
  webhooks   vault.incident.opened / vault.incident.resolved to the incident's
             customer only. Install-wide incidents are never sent to a
             customer's webhooks (they describe other customers' activity);
  tickets    optional: VaultSecuritySettings.ticket_queue + ticket_min_severity;
             the incident's customer, or VaultDetectionSettings.ticket_organization
             for install-wide incidents; staff-only, title and ids only.

  security_alerts  when that module is on, high and critical incidents are
             mirrored one way as a security_alerts.SecurityIncident (title,
             rule, severity and a link back; no summary), resolved with the
             vault incident;
  digest     repeat occurrences of open incidents are summarised to the same
             people at most once every 15 minutes (digest_due(), claimed with
             a compare-and-swap on VaultDetectionSettings.last_digest_at so
             only one worker sends it).

In-app: core.system_warnings and the notification bell read open incidents
directly (vault.detection.system_warnings / bell_count).

No message carries a secret value or anything derived from one: rule,
severity, customer name, incident id and a link.
"""
from __future__ import annotations

import logging

from django.db import DEFAULT_DB_ALIAS, transaction

logger = logging.getLogger('vault')

SEVERITY_RANK = {'low': 0, 'medium': 1, 'high': 2, 'critical': 3}
EMAIL_MIN_SEVERITY = 'high'
MAX_RECIPIENTS = 500


def incident_opened(incident_id, *, using=None) -> None:
    _dispatch('opened', incident_id, using)


def incident_resolved(incident_id, *, using=None) -> None:
    _dispatch('resolved', incident_id, using)


_last_digest_check = 0.0
DIGEST_CHECK_SPACING = 30  # seconds between queued checks in one process


def digest_due(*, using=None) -> None:
    """Queue a digest check after the current transaction commits (called
    when an open incident counts one more occurrence). A burst queues one
    check per process every DIGEST_CHECK_SPACING seconds; the scheduler task
    vault_detection_prune sends whatever is left."""
    import time
    global _last_digest_check
    now = time.monotonic()
    if now - _last_digest_check < DIGEST_CHECK_SPACING:
        return
    _last_digest_check = now
    _dispatch('digest', 0, using)


def _dispatch(kind, incident_id, using):
    """Store the notification in the current transaction (59.19)."""
    alias = using or DEFAULT_DB_ALIAS
    try:
        from core import delivery_outbox
        delivery_outbox.enqueue('vault_incident', {'event': kind, 'incident_id': int(incident_id)}, using=alias)
    except Exception:  # noqa: BLE001
        logger.warning('Could not queue a vault incident notification')


def deliver_outbox_row(row):
    """`core.delivery_outbox` handler for kind `vault_incident`."""
    from core.delivery_outbox import Retry, save_progress
    payload = row.payload or {}
    done = deliver(payload.get('event'), payload.get('incident_id') or 0, using=row._state.db,
                   skip=set(row.progress or {}), on_done=lambda step, value: save_progress(row, step, value))
    if done.get('email_failed'):
        raise Retry('The e-mail could not be sent.')


# --- content (no secrets) --------------------------------------------------------

def rule_label(key) -> str:
    from .detection import RULES
    rule = RULES.get(key)
    return rule.label if rule is not None else key


def incident_url(incident) -> str:
    from django.urls import reverse
    path = reverse('vault:security_incident_detail', args=[incident.pk])
    try:
        from core.mailer import site_url
        from core.models import SystemSetting
        return site_url(SystemSetting.get_settings()) + path
    except Exception:  # noqa: BLE001
        return path


def build_message(incident, kind='opened'):
    """(subject, body) for e-mail and push. Rule, severity, customer, the
    application-written summary (no secrets) and a link."""
    scope = incident.organization.name if incident.organization_id and incident.organization else 'install-wide'
    verb = 'opened' if kind == 'opened' else 'resolved'
    subject = (f'[Vault security] {incident.get_severity_display()}: {rule_label(incident.rule_key)} '
               f'({scope}) {verb}')
    lines = [
        f'Vault security incident #{incident.pk} {verb}.',
        '',
        f'Rule: {rule_label(incident.rule_key)}',
        f'Severity: {incident.get_severity_display()}',
        f'Scope: {scope}',
        f'First seen: {incident.first_seen:%Y-%m-%d %H:%M %Z}',
        '',
        incident.summary or '',
        '',
        f'Review: {incident_url(incident)}',
        '',
        'This message never contains credential values.',
    ]
    return subject, '\n'.join(lines)


def webhook_payload(incident) -> dict:
    """Ids and metadata only."""
    return {
        'incident_id': incident.pk, 'rule': incident.rule_key, 'severity': incident.severity,
        'status': incident.status, 'occurrences': incident.occurrences,
        'first_seen': incident.first_seen.isoformat() if incident.first_seen else None,
        'last_seen': incident.last_seen.isoformat() if incident.last_seen else None,
    }


def ticket_text(incident):
    """(subject, description) for a ticket: title and ids only."""
    subject = f'[Vault security] {rule_label(incident.rule_key)} ({incident.get_severity_display()})'
    description = '\n'.join([
        f'Vault security incident #{incident.pk}',
        f'Rule: {rule_label(incident.rule_key)}',
        f'Severity: {incident.get_severity_display()}',
        f'Review the incident: {incident_url(incident)}',
    ])
    return subject[:200], description


def security_admins(organization=None, *, using=None):
    """Active users holding vault_security_admin where the incident applies
    (install-wide for install-wide incidents); superusers always."""
    from django.contrib.auth import get_user_model
    from django.db.models import Q
    from .policy_state import can_admin_vault_security
    User = get_user_model()
    candidates = (User.objects.using(using or DEFAULT_DB_ALIAS).filter(is_active=True)
                  .filter(Q(is_superuser=True) | Q(profile__user_type='staff'))
                  .order_by('pk')[:MAX_RECIPIENTS])
    out = []
    for user in candidates:
        try:
            if can_admin_vault_security(user, organization):
                out.append(user)
        except Exception:  # noqa: BLE001 - permission lookup failed: not a recipient
            continue
    return out


# --- delivery ----------------------------------------------------------------------

class _EmailFailed(Exception):
    pass


def _step(name, fn, alias, skip, on_done, done):
    """Run one channel unless an earlier attempt finished it; record it in the
    same transaction as its own writes."""
    if name in skip:
        return
    try:
        with transaction.atomic(using=alias):
            done[name] = fn()
            if on_done is not None:
                on_done(name, done[name])
    except _EmailFailed:
        done['email_failed'] = True


def _push_all(recipients, subject, incident):
    n = 0
    try:
        from psa.webpush import notify_user
        for user in recipients:
            n += notify_user(user, subject, f'{rule_label(incident.rule_key)}',
                             url=incident_url(incident), tag=f'vault-incident-{incident.pk}') or 0
    except Exception:  # noqa: BLE001
        logger.warning('Vault incident push notification failed')
    return n


def deliver(kind, incident_id, using=None, *, skip=(), on_done=None) -> dict:
    """Send every channel for one incident event. Returns what was done (for
    the caller's log and tests). Each channel fails on its own. `skip` lists
    channels an earlier attempt finished; `on_done(channel, result)` is
    called inside each channel's transaction (the outbox records progress)."""
    from .models_security import VaultSecurityIncident, VaultSecuritySettings
    alias = using or DEFAULT_DB_ALIAS
    if kind == 'digest':
        return send_digest(using=alias)
    incident = (VaultSecurityIncident.objects.using(alias).select_related('organization')
                .filter(pk=incident_id).first())
    done = {'push': 0, 'email': 0, 'webhook': False, 'ticket': None}
    if incident is None:
        return done
    settings = VaultSecuritySettings.get_solo(using=alias)
    org = incident.organization if incident.organization_id else None
    recipients = security_admins(org, using=alias)
    subject, body = build_message(incident, kind)
    strict = on_done is not None  # stored delivery: a failed e-mail is retried

    def email():
        if kind == 'opened' and settings.notify_email and \
                SEVERITY_RANK.get(incident.severity, 0) >= SEVERITY_RANK[EMAIL_MIN_SEVERITY]:
            return _send_email(recipients, subject, body, strict=strict)
        return 0

    steps = [('push', lambda: _push_all(recipients, subject, incident)), ('email', email)]
    if org is not None:
        steps.append(('webhook', lambda: _fire_webhook(kind, incident, org)))
    if kind == 'opened':
        steps.append(('ticket', lambda: _open_ticket(incident, settings, alias)))
    steps.append(('mirror', lambda: _mirror_security_alerts(kind, incident, alias)))
    for name, fn in steps:
        _step(name, fn, alias, set(skip or ()), on_done, done)
    return done


# --- security_alerts mirror (one way, optional) -------------------------------------

MIRROR_MIN_SEVERITY = 'high'


def mirror_hint(incident) -> str:
    """asset_hint of the mirrored SecurityIncident: finds it again (one
    mirror per vault incident) and matches no real alert's host."""
    return f'vault-incident-{incident.pk}'


def _mirror_security_alerts(kind, incident, alias):
    """Mirror a high or critical incident into the Security alerts module
    while it is on. Customer-scoped incidents go under their customer;
    install-wide ones under VaultDetectionSettings.ticket_organization (your
    own company), else they are not mirrored. Returns the SecurityIncident id
    or None."""
    if SEVERITY_RANK.get(incident.severity, 0) < SEVERITY_RANK[MIRROR_MIN_SEVERITY]:
        return None
    try:
        from core.feature_gates import feature_on
        if not feature_on('security_alerts_enabled'):
            return None
        from security_alerts.models import SecurityIncident
        hint = mirror_hint(incident)
        existing = (SecurityIncident.objects.using(alias).filter(asset_hint=hint)
                    .order_by('pk').first())
        if kind == 'resolved':
            if existing is None or not existing.is_open:
                return getattr(existing, 'pk', None)
            from django.utils import timezone
            SecurityIncident.objects.using(alias).filter(pk=existing.pk).update(
                status='resolved', resolved_at=timezone.now())
            existing.add_event('resolved', f'Vault security incident #{incident.pk} was resolved.')
            return existing.pk
        if kind != 'opened' or existing is not None:
            return getattr(existing, 'pk', None)
        from .models_detection import VaultDetectionSettings
        org_id = incident.organization_id or VaultDetectionSettings.get_solo(using=alias).ticket_organization_id
        if not org_id:
            return None
        scope = incident.organization.name if incident.organization_id and incident.organization else 'install-wide'
        title = f'Vault security: {rule_label(incident.rule_key)} ({scope})'
        description = '\n'.join([
            f'Mirrored from vault security incident #{incident.pk}.',
            f'Rule: {rule_label(incident.rule_key)}',
            f'Severity: {incident.get_severity_display()}',
            f'Scope: {scope}',
            f'Review and act on it in the vault (needs Vault security permissions): {incident_url(incident)}',
        ])
        with transaction.atomic(using=alias):
            mirror = SecurityIncident.objects.using(alias).create(
                organization_id=org_id, client_org_id=incident.organization_id or None, title=title[:300],
                description=description, severity=incident.severity, asset_hint=hint, status='open')
            mirror.add_event('opened', f'Opened from vault security incident #{incident.pk}.')
        return mirror.pk
    except Exception as exc:  # noqa: BLE001 - the mirror is optional and never blocks the other channels
        logger.warning('Vault incident %s: security alerts mirror failed (%s)', incident.pk, type(exc).__name__)
        return None


# --- digest of repeat occurrences ------------------------------------------------------

DIGEST_INTERVAL_SECONDS = 900
DIGEST_MAX_INCIDENTS = 50


def pending_repeats(since, *, using=None):
    """Open or acknowledged incidents that counted another occurrence after
    `since` (the opening notification covered the first one)."""
    from django.db.models import F
    from .models_security import VaultSecurityIncident as Incident
    return (Incident.objects.using(using or DEFAULT_DB_ALIAS).select_related('organization')
            .filter(status__in=(Incident.STATUS_OPEN, Incident.STATUS_ACK), occurrences__gt=1,
                    last_seen__gt=since).exclude(last_seen=F('first_seen'))
            .order_by('-last_seen', '-id'))


def send_digest(*, using=None, now=None) -> dict:
    """Summarise repeat occurrences since the last digest, at most once per
    DIGEST_INTERVAL_SECONDS across every worker. The slot is claimed with a
    conditional UPDATE on last_digest_at: of two concurrent callers only one
    sends. Each recipient sees only incidents they may act on."""
    from datetime import timedelta
    from django.utils import timezone
    from .models_detection import VaultDetectionSettings
    from .models_security import VaultSecuritySettings
    from .policy_state import can_admin_vault_security
    alias = using or DEFAULT_DB_ALIAS
    now = now or timezone.now()
    done = {'sent': False, 'incidents': 0, 'push': 0, 'email': 0}
    det = VaultDetectionSettings.get_solo(using=alias)
    previous = det.last_digest_at
    if previous is not None and previous > now - timedelta(seconds=DIGEST_INTERVAL_SECONDS):
        return done
    since = previous or (now - timedelta(seconds=DIGEST_INTERVAL_SECONDS))
    incidents = list(pending_repeats(since, using=alias)[:DIGEST_MAX_INCIDENTS])
    if not incidents:
        return done
    claim = VaultDetectionSettings.objects.using(alias).filter(pk=det.pk)
    claim = claim.filter(last_digest_at__isnull=True) if previous is None else claim.filter(last_digest_at=previous)
    if not claim.update(last_digest_at=now):
        return done  # another worker sent it
    done['sent'], done['incidents'] = True, len(incidents)
    per_user = {}
    orgs = {}
    for incident in incidents:
        orgs.setdefault(incident.organization_id, incident.organization if incident.organization_id else None)
    for org_id, org in orgs.items():
        for user in security_admins(org, using=alias):
            entry = per_user.setdefault(user.pk, (user, []))
            entry[1].extend(i for i in incidents if i.organization_id == org_id)
    settings = VaultSecuritySettings.get_solo(using=alias)
    for user, rows in per_user.values():
        rows.sort(key=lambda i: (i.last_seen, i.pk), reverse=True)
        rows = [i for i in rows if can_admin_vault_security(user, i.organization if i.organization_id else None)]
        if not rows:
            continue
        subject, body = digest_message(rows, since)
        try:
            from django.urls import reverse
            from psa.webpush import notify_user
            done['push'] += notify_user(user, subject, f'{len(rows)} incident(s) repeated',
                                        url=reverse('vault:security_incidents') + '?status=open',
                                        tag='vault-incident-digest') or 0
        except Exception:  # noqa: BLE001
            logger.warning('Vault incident digest push failed')
        if settings.notify_email and any(SEVERITY_RANK.get(i.severity, 0) >= SEVERITY_RANK[EMAIL_MIN_SEVERITY]
                                         for i in rows):
            done['email'] += _send_email([user], subject, body)
    return done


def digest_message(incidents, since):
    """(subject, body): ids, rules, severities, counts and links only."""
    subject = f'[Vault security] {len(incidents)} open incident(s) repeated'
    lines = [f'Open vault security incidents that occurred again since {since:%Y-%m-%d %H:%M %Z}:', '']
    for incident in incidents:
        scope = incident.organization.name if incident.organization_id and incident.organization else 'install-wide'
        lines.append(f'#{incident.pk} {rule_label(incident.rule_key)} ({incident.get_severity_display()}, {scope}): '
                     f'{incident.occurrences} occurrences, last {incident.last_seen:%Y-%m-%d %H:%M %Z} '
                     f'- {incident_url(incident)}')
    lines += ['', 'This message never contains credential values.']
    return subject, '\n'.join(lines)


def _send_email(recipients, subject, body, strict=False) -> int:
    """Number of messages sent. With `strict` (stored delivery), a send
    failure raises so the outbox row retries the e-mail."""
    try:
        from core.mailer import default_from_email, get_smtp_connection, send_to_recipients
        from core.models import SystemSetting
        system = SystemSetting.get_settings()
        emails = sorted({u.email for u in recipients if u.email})
        if not emails:
            return 0
        connection = get_smtp_connection(system)  # 15 s timeout
        if connection is None:
            return 0
        return send_to_recipients(connection, default_from_email(system), emails, subject, body)
    except Exception as exc:  # noqa: BLE001
        logger.warning('Vault incident e-mail failed')
        if strict:
            raise _EmailFailed() from exc
        return 0


def _fire_webhook(kind, incident, org) -> bool:
    """Customer-scoped incidents only (the caller passes the incident's own
    customer; an install-wide incident never reaches here)."""
    if not incident.organization_id or org is None or org.pk != incident.organization_id:
        return False
    from core import webhook_events
    webhook_events.fire(f'vault.incident.{kind}', org, webhook_payload(incident))
    return True


def _open_ticket(incident, settings, alias):
    """One staff-only ticket per incident, when configured. Returns the ticket
    id or None."""
    if not settings.ticket_queue_id:
        return None
    if SEVERITY_RANK.get(incident.severity, 0) < SEVERITY_RANK.get(settings.ticket_min_severity, 2):
        return None
    from .models_detection import VaultDetectionSettings
    from .models_security import VaultSecurityIncident
    org_id = incident.organization_id or VaultDetectionSettings.get_solo(using=alias).ticket_organization_id
    if not org_id:
        return None
    try:
        from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
        queue_obj = Queue.objects.using(alias).filter(pk=settings.ticket_queue_id, is_active=True).first()
        priority = (TicketPriority.objects.using(alias).filter(
            code='P2' if incident.severity in ('high', 'critical') else 'P3').first()
            or TicketPriority.objects.using(alias).first())
        status = (TicketStatus.objects.using(alias).filter(slug='new').first()
                  or TicketStatus.objects.using(alias).first())
        ticket_type = TicketType.objects.using(alias).first()
        if not (queue_obj and priority and status and ticket_type):
            logger.warning('Vault incident %s: no ticket (service desk queue/status/priority/type missing)',
                           incident.pk)
            return None
        subject, description = ticket_text(incident)
        with transaction.atomic(using=alias):
            claimed = VaultSecurityIncident.objects.using(alias).select_for_update().filter(
                pk=incident.pk, ticket__isnull=True).first()
            if claimed is None:
                return None
            ticket = Ticket.objects.using(alias).create(
                organization_id=org_id, subject=subject, description=description, queue=queue_obj,
                priority=priority, status=status, ticket_type=ticket_type, source='monitoring',
                visibility='staff', client_can_view=False)
            VaultSecurityIncident.objects.using(alias).filter(pk=incident.pk).update(ticket=ticket)
        return ticket.pk
    except Exception as exc:  # noqa: BLE001
        logger.warning('Vault incident %s: ticket could not be opened (%s)', incident.pk, type(exc).__name__)
        return None
