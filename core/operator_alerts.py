"""Durable operator alert e-mails and the full scan's OS package scan (roadmap 59.23).

Alert e-mails to the people who run the installation (repeated API refusals,
monitoring source health, connected application status, emergency vault
lockdowns) used to be sent from a thread of the web process after the change
committed, so a process that stopped in between lost them. They are now rows
of the delivery outbox (`core.delivery_outbox`, kind `operator_email`),
written in the same transaction as the marker that limits how often they are
sent, tried right after commit and then by the `delivery_outbox` scheduler
task until they are delivered, cancelled or given up.

* Recipients are resolved when the row is delivered, from an audience name,
  so a row never stores a stale list; addresses already reached are recorded
  in the row's `progress`, so a retry mails only the ones that failed.
* E-mail switched off (no SMTP server in Settings -> Email) or nobody to mail
  cancels the row, as the thread used to skip it.
* The body and title are written by the caller and contain no secrets; links
  are stored as paths and completed with the site address when sent.

Not here: the audit log health alert (`audit.health`) is sent directly. It
fires when database writes fail, often inside a transaction that is rolled
back, so a row in that same database would be lost exactly when it is needed.

The OS package scan of "Run full scan" is an outbox row too (kind
`package_scan`): it runs right after commit on the background worker and,
if the process stops first, on the next scheduler minute.
"""
from __future__ import annotations

import logging

logger = logging.getLogger('core')

EMAIL_KIND = 'operator_email'
PACKAGE_SCAN_KIND = 'package_scan'
AUDIENCES = ('notification', 'superusers', 'vault_security')


def queue_email(title, body, *, audience='notification', link_path='', link_label='', warning_id='',
                subject='') -> bool:
    """Store one operator alert e-mail in the current transaction. True when
    stored; never raises. `subject` defaults to "[<brand>] <title>"."""
    if audience not in AUDIENCES:
        raise ValueError(f'Unknown audience {audience!r}')
    from core import delivery_outbox
    payload = {'title': str(title)[:300], 'body': str(body), 'audience': audience, 'link_path': link_path,
               'link_label': link_label, 'warning_id': warning_id, 'subject': subject}
    return delivery_outbox.enqueue(EMAIL_KIND, payload) is not None


def recipients_for(audience) -> list:
    from django.contrib.auth import get_user_model
    if audience == 'vault_security':
        from vault.lockdown import security_admin_emails
        return list(security_admin_emails())
    if audience == 'superusers':
        return sorted(set(get_user_model().objects.filter(is_superuser=True, is_active=True)
                          .exclude(email='').exclude(email__isnull=True).values_list('email', flat=True)))
    from core.mailer import notification_recipients
    return list(notification_recipients())


def _message(payload, settings):
    from core.mailer import brand_name, site_url
    subject = payload.get('subject') or f'[{brand_name(settings)}] {payload.get("title", "")}'
    text = payload.get('body') or ''
    if payload.get('link_path'):
        label = payload.get('link_label') or 'Link'
        text += f'\n\n{label}: {site_url(settings)}{payload["link_path"]}'
    return subject, text


def _still_to_mail(row, payload):
    """(already reached, still to reach); cancels when there is nobody."""
    from core.delivery_outbox import Cancel
    done = list((row.progress or {}).get('sent') or [])
    todo = [r for r in recipients_for(payload.get('audience', 'notification')) if r not in done]
    if not todo and not done:
        raise Cancel('Nobody to e-mail.')
    return done, todo


def _record(row, payload, done):
    from core.delivery_outbox import save_progress
    from core.models import SystemWarningNotification
    if done:
        save_progress(row, 'sent', done)
    if payload.get('warning_id'):
        SystemWarningNotification.objects.filter(warning_id=payload['warning_id']).update(
            recipients_count=len(done))


def deliver_outbox_row(row):
    """`core.delivery_outbox` handler for kind `operator_email`."""
    from core.delivery_outbox import Cancel, Retry
    from core.mailer import default_from_email, get_smtp_connection, send_to_recipients
    from core.models import SystemSetting
    payload = row.payload or {}
    settings = SystemSetting.get_settings()
    if not settings.smtp_enabled or not settings.smtp_host:
        raise Cancel('E-mail is not set up (Settings -> Email).')
    done, todo = _still_to_mail(row, payload)
    if not todo:
        return
    connection = get_smtp_connection(settings)
    if connection is None:
        raise Retry('Could not connect to the e-mail server.')
    subject, text = _message(payload, settings)
    failed = []
    send_to_recipients(connection, default_from_email(settings), todo, subject, text,
                       on_error=lambda email, exc: failed.append(email))
    _record(row, payload, done + [r for r in todo if r not in failed])
    if failed:
        raise Retry(f'{len(failed)} of {len(todo)} recipient(s) not reached.')


def queue_package_scan() -> bool:
    """Queue one OS package scan unless one is already waiting. True when
    one is queued or waiting."""
    from core import delivery_outbox
    from core.models import DeliveryOutbox
    if DeliveryOutbox.objects.filter(kind=PACKAGE_SCAN_KIND, status=DeliveryOutbox.STATUS_PENDING).exists():
        return True
    return delivery_outbox.enqueue(PACKAGE_SCAN_KIND, {}) is not None


def run_package_scan(row):
    """`core.delivery_outbox` handler for kind `package_scan`."""
    import io

    from django.core.management import call_command

    from core.delivery_outbox import Retry
    try:
        call_command('scan_system_packages', save=True, stdout=io.StringIO())
    except Exception as exc:  # the command's own failure: retried with backoff, then dead
        logger.warning('OS package scan failed', exc_info=True)
        raise Retry(f'The package scan failed ({type(exc).__name__}).') from exc
