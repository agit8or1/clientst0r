"""Alerts (158): opened and ended by the state of the data, sent once.

    sync(org, now)     compares the conditions of today with the stored alerts
    check_due(now)     the same for customers not checked for an hour
    send_due(now)      queues one message per person, only when there is something new
    deliver_outbox_row the message itself; what the person may see is checked again

An alert somebody marked as seen stays quiet until its condition ends.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import F, Q
from django.urls import reverse
from django.utils import timezone

from . import access, conditions, switches
from .models import Alert, AlertSubscription, CryptoSecuritySettings, ScopeSwitch

log = logging.getLogger('crypto_security.alerts')
READ, INSTALL = 'crypto_view_findings', 'crypto_manage_standards'
EVERY, CUSTOMERS_PER_RUN = timedelta(hours=1), 50
LISTED = 40
KIND = 'crypto_alerts'


def _store(org, found, now):
    key = {'org_key': org.pk if org else 0, 'key': found.key}
    values = {'code': found.code, 'severity': found.severity, 'text': found.text[:400], 'path': found.path}
    row, new = Alert.objects.get_or_create(**key, defaults={**values, 'organization': org, 'opened_at': now})
    if new:
        return
    if row.status == Alert.ENDED:
        values.update(status=Alert.OPEN, opened_at=now, ended_at=None, escalated_at=None, acknowledged_by=None,
                      acknowledged_at=None)
    if any(getattr(row, name) != value for name, value in values.items()):
        Alert.objects.filter(pk=row.pk).update(**values)


def sync(org, now=None):
    """org None: the installation."""
    now = now or timezone.now()
    found = {row.key: row for row in (conditions.of_customer(org, now) if org else conditions.of_install(now))}
    with transaction.atomic():
        for row in found.values():
            _store(org, row, now)
        Alert.objects.filter(org_key=org.pk if org else 0).exclude(status=Alert.ENDED).exclude(key__in=found).update(
            status=Alert.ENDED, ended_at=now)
    return len(found)


def check_due(now=None):
    if not switches.feature_enabled('notifications_enabled'):
        return 0
    now, done = now or timezone.now(), 0
    due = ScopeSwitch.objects.filter(Q(alerts_checked_at=None) | Q(alerts_checked_at__lte=now - EVERY), site_key=0,
                                     enabled=True, organization__is_active=True).select_related('organization')
    for row in due.order_by(F('alerts_checked_at').asc(nulls_first=True), 'pk')[:CUSTOMERS_PER_RUN]:
        ScopeSwitch.objects.filter(pk=row.pk).update(alerts_checked_at=now)
        try:
            sync(row.organization, now)
            done += 1
        except Exception:
            log.exception('Alerts could not be worked out for customer %s', row.organization_id)
    sync(None, now)
    return done


# --- who gets what -----------------------------------------------------------------

def visible(user):
    """Alerts this person may see, of customers whose alerts are not paused."""
    rows, held = Alert.objects.all(), access.org_ids(user, READ)
    install = Q(organization=None) if access.can_manage_install(user, INSTALL) else Q(pk=None)
    customers = Q(organization__isnull=False) if held is None else Q(organization__in=held)
    on = ScopeSwitch.objects.filter(site_key=0, enabled=True).values('organization_id')
    return rows.filter(install | (customers & Q(organization__in=on)))


def _paused(now):
    return ScopeSwitch.objects.filter(site_key=0, alerts_paused_until__gt=now).values('organization_id')


def news(row, now):
    """New alerts for one subscription since it was last served."""
    rows = visible(row.user).filter(status=Alert.OPEN, opened_at__gt=row.sent_until, opened_at__lte=now)
    if row.organization_id:
        rows = rows.filter(organization=row.organization_id)
    if row.urgent_only:
        rows = rows.filter(severity=Alert.URGENT)
    return rows.exclude(organization__isnull=False, organization__in=_paused(now)).select_related('organization')


def quiet(conf, hour):
    start, end = conf.quiet_from, conf.quiet_until
    if start is None or end is None or start == end:
        return False
    return start <= hour < end if start < end else hour >= start or hour < end


def _due(row, conf, now):
    local = timezone.localtime(now)
    if row.every == 'at_once':
        return True
    if row.last_sent_on == local.date() or local.hour < conf.digest_hour:
        return False
    return row.every == 'daily' or local.weekday() == 0


# --- sending -----------------------------------------------------------------------

def _queue(user, ids, *, push, escalated=False):
    from core import delivery_outbox
    return delivery_outbox.enqueue(KIND, {'user': user.pk, 'alerts': ids, 'push': push, 'escalated': escalated})


def _serve(row, now):
    ids = list(news(row, now).values_list('pk', flat=True))
    with transaction.atomic():
        # Claimed first, so a second scheduler can't send it too.
        claimed = AlertSubscription.objects.filter(pk=row.pk, sent_until=row.sent_until).update(
            sent_until=now, last_sent_on=timezone.localdate(now))
        if claimed and ids:
            _queue(row.user, ids, push=row.push)
    return bool(claimed and ids)


def _escalate(conf, now):
    """Urgent alerts nobody marked as seen go to one more person, once."""
    if not conf.escalate_days or conf.escalate_to is None:
        return 0
    rows = visible(conf.escalate_to).filter(severity=Alert.URGENT, status=Alert.OPEN, escalated_at=None,
                                            opened_at__lte=now - timedelta(days=conf.escalate_days))
    ids = list(rows.exclude(organization__isnull=False, organization__in=_paused(now)).values_list('pk', flat=True))
    if ids:
        with transaction.atomic():
            Alert.objects.filter(pk__in=ids).update(escalated_at=now)
            _queue(conf.escalate_to, ids, push=False, escalated=True)
    return len(ids)


def send_due(now=None):
    if not switches.feature_enabled('notifications_enabled'):
        return 0
    now, conf = now or timezone.now(), CryptoSecuritySettings.get()
    if quiet(conf, timezone.localtime(now).hour):
        return 0
    rows = AlertSubscription.objects.filter(user__is_active=True).select_related('user')
    sent = sum(_serve(row, now) for row in rows if _due(row, conf, now))
    return sent + bool(_escalate(conf, now))


def message(rows, escalated=False):
    """(subject, lines); customer by customer."""
    count = len(rows)
    subject = f'{count} cryptographic security alert{"" if count == 1 else "s"}'
    lines, last = ['Nobody has marked these urgent alerts as seen:' if escalated else 'New since the last message:'], None
    for row in rows[:LISTED]:
        name = row.organization.name if row.organization else 'This installation'
        if name != last:
            lines += ['', name]
            last = name
        lines.append(f'- {"URGENT: " if row.severity == Alert.URGENT else ""}{row.text}')
    if count > LISTED:
        lines += ['', f'And {count - LISTED} more.']
    return subject, lines


def _receiver(outbox):
    """(person, alerts still open that they may see); cancels when there is nothing to say."""
    from core.delivery_outbox import Cancel
    user = get_user_model().objects.filter(pk=outbox.payload['user'], is_active=True).first()
    if user is None or not switches.feature_enabled('notifications_enabled'):
        raise Cancel('Alerts are switched off, or the person is gone.')
    switches.hold_messages()
    rows = visible(user).filter(pk__in=outbox.payload['alerts'], status=Alert.OPEN).select_related('organization')
    rows = list(rows.order_by('organization__name', '-severity', 'pk'))
    if not rows:
        raise Cancel('Nothing left to say.')
    return user, rows


def _push(outbox, user, subject, path):
    if outbox.payload.get('push') and not (outbox.progress or {}).get('push'):
        from core.delivery_outbox import save_progress
        from psa.webpush import notify_user
        notify_user(user, 'Cryptographic Security', subject, url=path, tag='crypto-alerts')
        save_progress(outbox, 'push')


def _mail(user, subject, lines, path):
    from core import mailer
    from core.delivery_outbox import Cancel, Retry
    from core.models import SystemSetting
    conf = SystemSetting.get_settings()
    if not user.email or not conf.smtp_enabled:
        raise Cancel('The person has no e-mail address, or e-mail is not set up.')
    connection = mailer.get_smtp_connection(conf)
    if connection is None:
        raise Retry('No connection to the e-mail server.')
    body = '\n'.join([*lines, '', f'All alerts: {mailer.site_url(conf)}{path}'])
    if not mailer.send_to_recipients(connection, mailer.default_from_email(conf), [user.email],
                                     f'[{mailer.brand_name(conf)}] {subject}', body):
        raise Retry('The e-mail was not accepted.')


def deliver_outbox_row(outbox):
    user, rows = _receiver(outbox)
    subject, lines = message(rows, outbox.payload.get('escalated'))
    path = reverse('crypto_security:alert_list')
    _push(outbox, user, subject, path)
    _mail(user, subject, lines, path)
