"""119.17 Delivery channels of intelligence alerts.

All of them are existing layers or MSP-internal destinations; nothing here
writes to a customer:

* ``bell``     the top-bar bell counts the open alerts a user may see
               (core.notifications source ``intel_alerts``); nothing to send.
* ``email``    each recipient, through accounts.digests.hold_for_digest when the
               person prefers digests, else core.mailer / send_mail now.
* ``webhook``  core.webhook_sender.send_webhook (the customer's own outbound
               webhooks subscribed to ``threat_intel.alert``; customer alerts only).
* ``push``     psa.webpush.notify_user (browser push, the person's push preference)
               and api_mobile.push.send_push_to_user (the mobile app), both
               queued off the calling thread; title, severity and customer only.
* ``sms``      core.sms.send_sms to each recipient's profile phone, only while
               SMS is on in Settings; a short text (title, severity, customer),
               never the detail, evidence or a link token.
* ``channel:<id>``  an IntelAlertChannel (Microsoft Teams / Slack incoming
               webhook, or a signed JSON webhook), POSTed through the guarded
               client (core.safe_http) with a short timeout. Failures are kept on
               the channel (delivery failure monitoring) with a redacted error.

The scheduler (ti_alerts) is the only caller: never on a page render.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time

from django.utils import timezone

logger = logging.getLogger(__name__)

TIMEOUT = 10
WEBHOOK_EVENT = 'threat_intel.alert'
BASE_CHANNELS = (('bell', 'In-application (notification bell)'), ('email', 'E-mail (respects digest preference)'),
                 ('webhook', "Customer's outbound webhooks (event threat_intel.alert)"),
                 # 119.17: further kinds over channels the application already has.
                 ('push', "Push notification (recipients' subscribed browsers and the mobile app)"),
                 ('sms', 'Text message (configured SMS provider; recipients with a phone on their profile)'))
SMS_MAX = 300


def channel_choices():
    from ..models import IntelAlertChannel
    return list(BASE_CHANNELS) + [(c.key, f'{c.name} ({c.get_kind_display()})')
                                  for c in IntelAlertChannel.objects.filter(enabled=True)]


def _text(event, org_name):
    lines = [event.title or event.dedup_key]
    if org_name:
        lines.append(f'Customer: {org_name}')
    lines.append(f'Severity: {event.get_severity_display()}' + (' (emergency)' if event.is_emergency else ''))
    if event.detail:
        lines.append(event.detail)
    return '\n'.join(lines)


def send_email(event, users, link=''):
    from django.conf import settings as dj
    from django.core.mail import send_mail

    from accounts.digests import hold_for_digest
    subject = f'[Threat intelligence] {event.title or event.dedup_key}'[:250]
    body = _text(event, event.organization.name if event.organization_id else '') + (f'\n\n{link}' if link else '')
    sent = held = 0
    for u in users:
        if not u.email:
            continue
        if not event.is_emergency and hold_for_digest(u, subject, body):
            held += 1
            continue
        send_mail(subject, body, getattr(dj, 'DEFAULT_FROM_EMAIL', None), [u.email], fail_silently=False)
        sent += 1
    return sent, held


def send_webhook(event):
    if not event.organization_id:
        return None  # outbound webhooks are per customer; an MSP-wide alert has none
    from core.webhook_sender import send_webhook as _send
    payload = {'alert_id': event.pk, 'title': event.title, 'severity': event.severity,
               'emergency': event.is_emergency, 'threat': event.threat.canonical_key if event.threat_id else '',
               'created_at': event.created_at.isoformat()}
    return _send(WEBHOOK_EVENT, payload, organization=event.organization)


def _body(channel, event, link):
    text = _text(event, event.organization.name if event.organization_id else '')
    if link:
        text += f'\n{link}'
    if channel.kind == 'slack':
        return {'text': text}
    if channel.kind == 'teams':
        return {'type': 'message', 'text': text.replace('\n', '\n\n')}
    return {'id': event.pk, 'title': event.title, 'severity': event.severity, 'emergency': event.is_emergency,
            'customer': event.organization.name if event.organization_id else '',
            'threat': event.threat.canonical_key if event.threat_id else '', 'detail': event.detail, 'link': link}


def send_channel(channel, event, link=''):
    """POST to one channel through the guarded client; (ok, redacted detail).
    The URL is never logged or stored in the result."""
    import requests

    from core.safe_http import PUBLIC_WEB, guard_session, validate_url
    data = json.dumps(_body(channel, event, link)).encode()
    headers = {'Content-Type': 'application/json', 'User-Agent': 'Clientst0r'}
    if channel.kind == 'webhook' and channel.signing_secret:
        ts = str(int(time.time()))
        sig = hmac.new(channel.signing_secret.encode(), ts.encode() + b'.' + data, hashlib.sha256).hexdigest()
        headers.update({'X-Clientst0r-Timestamp': ts, 'X-Clientst0r-Signature': f'sha256={sig}'})
    now = timezone.now()
    try:
        url = validate_url(channel.url, PUBLIC_WEB)
        with guard_session(requests.Session(), PUBLIC_WEB, total_timeout=TIMEOUT) as s:
            s.trust_env = False
            resp = s.post(url, data=data, headers=headers, timeout=TIMEOUT, allow_redirects=False)
        ok = 200 <= resp.status_code < 300
        detail = f'HTTP {resp.status_code}'
    except Exception as exc:  # noqa: BLE001 - one failing channel never stops the others
        ok, detail = False, type(exc).__name__
    if ok:
        channel.last_success_at, channel.consecutive_failures, channel.last_error = now, 0, ''
    else:
        channel.last_failure_at = now
        channel.consecutive_failures += 1
        channel.last_error = detail[:300]
        logger.warning('threat intel alert channel %s failed: %s', channel.pk, detail)
    channel.save(update_fields=['last_success_at', 'last_failure_at', 'consecutive_failures', 'last_error',
                                'updated_at'])
    return ok, detail


def _short(event):
    org = event.organization.name if event.organization_id else 'MSP-wide'
    sev = event.get_severity_display() + (' EMERGENCY' if event.is_emergency else '')
    return f'[Threat intelligence] {sev}: {event.title or event.dedup_key} ({org})'


def send_push(event, users, link=''):
    """(devices queued, recipients reached) over browser and mobile push."""
    title = f'Threat intelligence: {event.get_severity_display()}'
    body = _short(event)[:240]
    queued = reached = 0
    for u in users:
        n = 0
        try:
            from psa.webpush import notify_user
            n += notify_user(u, title, body, url=link, tag=f'ti-alert-{event.pk}') or 0
        except Exception as exc:  # noqa: BLE001 - one recipient never stops the others
            logger.warning('threat intel alert web push failed: %s', type(exc).__name__)
        try:
            from api_mobile.push import send_push_to_user
            n += send_push_to_user(u, title, body, data={'kind': 'threat_intel_alert', 'id': event.pk}) or 0
        except Exception as exc:  # noqa: BLE001
            logger.warning('threat intel alert mobile push failed: %s', type(exc).__name__)
        queued += n
        reached += 1 if n else 0
    return queued, reached


def sms_enabled():
    try:
        from core.models import SystemSetting
        return bool(SystemSetting.get_settings().sms_enabled)
    except Exception:  # noqa: BLE001 - fail closed
        return False


def send_sms(event, users):
    """(sent, failed, skipped). Nothing while SMS is off in Settings."""
    if not sms_enabled():
        return 0, 0, len(users)
    from core.sms import send_sms as _send
    text = _short(event)[:SMS_MAX]
    sent = failed = skipped = 0
    for u in users:
        phone = getattr(getattr(u, 'profile', None), 'phone', '') or ''
        if not phone:
            skipped += 1
            continue
        try:
            ok = bool((_send(phone, text) or {}).get('success'))
        except Exception as exc:  # noqa: BLE001
            logger.warning('threat intel alert SMS failed: %s', type(exc).__name__)
            ok = False
        sent += ok
        failed += not ok
    return sent, failed, skipped
