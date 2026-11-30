"""Roadmap 52.25 — e-mail digests.

A person whose Notification Frequency is hourly, daily or weekly gets the
notification e-mails that support it (ticket assigned, ticket scheduled,
quote/invoice opened) collected into one e-mail instead of one per event.
Time-critical mail (approvals, security, sign-in) is never held.

A digest goes out once the oldest held item is a full period old, so an
hourly digest arrives at most an hour after the first event in it.
"""
import logging
from datetime import timedelta

from django.conf import settings as django_settings
from django.core.mail import send_mail
from django.utils import timezone

logger = logging.getLogger('accounts.digests')

PERIODS = {
    'hourly': timedelta(hours=1),
    'daily': timedelta(days=1),
    'weekly': timedelta(days=7),
}
MAX_LISTED = 100


def _profile(user):
    try:
        return user.profile
    except Exception:  # noqa: BLE001 — no profile means real-time
        return None


def frequency_for(user):
    profile = _profile(user)
    freq = getattr(profile, 'notification_frequency', '') or 'realtime'
    return freq if freq in PERIODS else 'realtime'


def hold_for_digest(user, subject, body):
    """Queue the e-mail when the person wants digests. Returns True when it
    was held (the caller must not send it), False to send it now."""
    if frequency_for(user) == 'realtime':
        return False
    from accounts.models import EmailDigestItem
    try:
        EmailDigestItem.objects.create(user=user, subject=subject[:255], body=body)
        return True
    except Exception:  # noqa: BLE001 — never lose the e-mail: send it now instead
        logger.exception('Could not hold notification for %s; sending it now', user.pk)
        return False


def _render(items, freq):
    shown = items[:MAX_LISTED]
    parts = [f'{len(items)} notification{"s" if len(items) != 1 else ""} since your last '
             f'{freq} digest.\n']
    for item in shown:
        when = timezone.localtime(item.created_at).strftime('%Y-%m-%d %H:%M')
        parts.append(f'— {when} · {item.subject}\n\n{item.body.strip()}\n')
    if len(items) > len(shown):
        parts.append(f'…and {len(items) - len(shown)} more. Open the application to see them all.\n')
    parts.append('You get these as a digest because of the Notification Frequency on your profile.\n')
    return '\n'.join(parts)


def send_due_digests(now=None):
    """Send every digest that is due. Returns counts for the scheduler."""
    from accounts.models import EmailDigestItem
    now = now or timezone.now()
    sent = dropped = failed = 0
    user_ids = (EmailDigestItem.objects.values_list('user_id', flat=True)
                .distinct().order_by('user_id'))
    for user_id in list(user_ids):
        items = list(EmailDigestItem.objects.filter(user_id=user_id).select_related('user'))
        if not items:
            continue
        user = items[0].user
        profile = _profile(user)
        if not user.is_active or not user.email or (profile is not None and not profile.email_notifications):
            dropped += EmailDigestItem.objects.filter(pk__in=[i.pk for i in items]).delete()[0]
            continue
        freq = frequency_for(user)
        # Switched back to real-time: send what is held straight away.
        period = PERIODS.get(freq, timedelta(0))
        if items[0].created_at > now - period:
            continue
        label = freq if freq != 'realtime' else 'held'
        subject = f'Your {label} digest: {len(items)} notification{"s" if len(items) != 1 else ""}'
        try:
            send_mail(subject=subject, message=_render(items, label),
                      from_email=getattr(django_settings, 'DEFAULT_FROM_EMAIL', None) or 'noreply@localhost',
                      recipient_list=[user.email], fail_silently=False)
        except Exception as exc:  # noqa: BLE001 — keep the items; try again next run
            logger.warning('Digest e-mail to %s failed: %s', user.username, exc)
            failed += 1
            continue
        EmailDigestItem.objects.filter(pk__in=[i.pk for i in items]).delete()
        sent += 1
    return {'sent': sent, 'dropped': dropped, 'failed': failed}
