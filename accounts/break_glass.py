"""Break-glass account (roadmap 111.4).

A break-glass account is an emergency local account (normally a local
superuser kept for when single sign-on, the directory or the usual
administrators are unavailable). It is marked on its profile
(UserProfile.is_break_glass) and every use of it raises an alert:

* a BreakGlassUse row (evidence, never deleted here);
* an audit entry (`break_glass_used`);
* an e-mail to every active superuser, sent after the request's transaction
  commits on a background thread so a slow mail server never holds up the
  sign-in; the scheduler (`identity_tick`) retries unsent alerts with a
  bounded number of attempts;
* a critical system warning and a bell count for superusers until a
  superuser other than the account itself acknowledges the use.

Uses covered: web sign-in (every path that fires user_logged_in: password,
two-factor, LDAP, Microsoft and OIDC single sign-on), mobile app and browser
extension sign-ins (a new token), and API key requests (at most one alert per
key per hour, so a script does not flood the inbox; every request is still
counted on the key's last-used time).

Rules: only a superuser sets or clears the flag, with a fresh password
confirmation; the account can never clear its own flag or acknowledge its
own uses; offboarding refuses a break-glass account (clear the flag first).
"""
from __future__ import annotations

import logging
import threading
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

API_ALERT_INTERVAL = timedelta(hours=1)
MAX_EMAIL_ATTEMPTS = 5


def is_break_glass(user) -> bool:
    if user is None or not getattr(user, 'pk', None):
        return False
    from .models import UserProfile
    # Always read the row: a profile cached on the user object may predate
    # the flag being set, and a missed alert is worse than one indexed query.
    return UserProfile.objects.filter(user_id=user.pk, is_break_glass=True).exists()


def _request_bits(request):
    if request is None:
        return None, ''
    try:
        from core.client_ip import get_client_ip
        ip = get_client_ip(request)
    except Exception:
        ip = request.META.get('REMOTE_ADDR')
    return ip or None, (request.META.get('HTTP_USER_AGENT', '') or '')[:255]


def record_use(user, channel, request=None):
    """Record and alert one use of a break-glass account. Never raises."""
    try:
        from audit.models import AuditLog
        from .models import BreakGlassUse
        ip, ua = _request_bits(request)
        use = BreakGlassUse.objects.create(user=user, username=user.get_username(), channel=channel,
                                           ip_address=ip, user_agent=ua)
        AuditLog.log(user=user, action='break_glass_used', object_type='user', object_id=user.pk,
                     object_repr=user.get_username(),
                     description=f'Break-glass account {user.get_username()} used '
                                 f'({use.get_channel_display()})',
                     ip_address=ip, user_agent=ua, path=(getattr(request, 'path', '') or '')[:500],
                     extra_data={'op': 'break_glass_used', 'channel': channel, 'use_id': use.pk})
        transaction.on_commit(lambda: _send_in_background(use.pk))
        return use
    except Exception:
        logger.exception('Recording a break-glass use failed')
        return None


def _send_in_background(use_id):
    def run():
        from django.db import connection
        try:
            send_alert(use_id)
        finally:
            connection.close()
    threading.Thread(target=run, name='break-glass-alert', daemon=True).start()


def send_alert(use_id) -> int:
    """E-mail every active superuser about one use. Returns messages sent."""
    from .models import BreakGlassUse
    use = BreakGlassUse.objects.filter(pk=use_id, emailed_at__isnull=True).first()
    if use is None:
        return 0
    from core.superuser_alerts import email_superusers
    when = timezone.localtime(use.occurred_at).strftime('%Y-%m-%d %H:%M %Z')
    body = (f'The break-glass account "{use.username}" was used.\n\n'
            f'How: {use.get_channel_display()}\nWhen: {when}\n'
            f'From: {use.ip_address or "unknown address"}\n\n'
            'If nobody expected this, treat it as an incident: sign the account out, change its password '
            'and review the audit log. Acknowledge the use under Users & Access -> Break-glass.')
    BreakGlassUse.objects.filter(pk=use.pk).update(email_attempts=use.email_attempts + 1)
    try:
        sent = email_superusers(f'Break-glass account used: {use.username}', body,
                                log_prefix='break_glass')
    except Exception:
        logger.exception('Break-glass alert e-mail failed')
        sent = 0
    if sent:
        BreakGlassUse.objects.filter(pk=use.pk).update(emailed_at=timezone.now())
    return sent


def retry_unsent(now=None) -> int:
    """Scheduler: retry alerts not yet e-mailed (bounded attempts)."""
    from .models import BreakGlassUse
    now = now or timezone.now()
    n = 0
    for use_id in (BreakGlassUse.objects.filter(emailed_at__isnull=True, email_attempts__lt=MAX_EMAIL_ATTEMPTS,
                                                occurred_at__lte=now - timedelta(minutes=1))
                   .values_list('pk', flat=True)[:50]):
        n += 1 if send_alert(use_id) else 0
    return n


# --- signal receivers / hooks ----------------------------------------------

def on_user_logged_in(sender, request, user, **kwargs):
    if is_break_glass(user):
        record_use(user, 'web', request)


def _token_created(channel):
    def receiver(sender, instance, created, raw=False, **kwargs):
        if created and not raw and is_break_glass(instance.user):
            from tech_access import actor
            record_use(instance.user, channel, getattr(actor._local, 'request', None))
    return receiver


_mobile_created = _token_created('mobile')
_extension_created = _token_created('extension')


def note_api_use(api_key, request=None):
    """Called by API key authentication on every authenticated request."""
    try:
        user = api_key.user
        if not is_break_glass(user):
            return
        from .models import BreakGlassUse
        recent = BreakGlassUse.objects.filter(user=user, channel='api',
                                              occurred_at__gte=timezone.now() - API_ALERT_INTERVAL).exists()
        if not recent:
            record_use(user, 'api', request)
    except Exception:
        logger.exception('Break-glass API check failed')


def connect():
    from django.contrib.auth.signals import user_logged_in
    from django.db.models.signals import post_save
    user_logged_in.connect(on_user_logged_in, dispatch_uid='accounts.break_glass.login')
    try:
        from api_mobile.models import MobileAuthToken
        post_save.connect(_mobile_created, sender=MobileAuthToken, dispatch_uid='accounts.break_glass.mobile')
    except Exception:  # pragma: no cover - app not installed
        pass
    try:
        from vault.models import WebExtensionAuthToken
        post_save.connect(_extension_created, sender=WebExtensionAuthToken,
                          dispatch_uid='accounts.break_glass.extension')
    except Exception:  # pragma: no cover
        pass


# --- flag management ---------------------------------------------------------

def set_flag_refusal(actor, target, value) -> str:
    """'' when `actor` may set (value=True) or clear the flag on `target`."""
    if actor is None or not actor.is_authenticated or not actor.is_superuser:
        return 'Only a superuser can mark or unmark a break-glass account.'
    if not value and actor.pk == target.pk:
        return 'A break-glass account can not clear its own flag; another superuser must do it.'
    if value and not target.is_active:
        return 'Only an active account can be a break-glass account.'
    if value:
        from psa.visibility import is_msp_staff
        if not is_msp_staff(target):
            return 'A customer user can not be a break-glass account.'
    return ''


def set_flag(actor, target, value, request=None):
    from .models import UserProfile
    from .role_audit import record
    profile, _ = UserProfile.objects.get_or_create(user=target)
    before = bool(profile.is_break_glass)
    profile.is_break_glass = bool(value)
    profile.break_glass_set_at = timezone.now() if value else None
    profile.break_glass_set_by = actor if value else None
    profile.save(update_fields=['is_break_glass', 'break_glass_set_at', 'break_glass_set_by'])
    record('user.break_glass', target_type='user', target_id=target.pk, target_repr=target.get_username(),
           before={'break_glass': before}, after={'break_glass': bool(value)}, request=request, actor=actor,
           description=f'{"Marked" if value else "Unmarked"} {target.get_username()} as a break-glass account')


def acknowledge_refusal(actor, use) -> str:
    if actor is None or not actor.is_authenticated or not actor.is_superuser:
        return 'Only a superuser can acknowledge a break-glass use.'
    if use.user_id == actor.pk:
        return 'The break-glass account can not acknowledge its own use; another superuser must.'
    if use.acknowledged_at:
        return 'This use was already acknowledged.'
    return ''


def acknowledge(actor, use, note='', request=None):
    from .role_audit import record
    use.acknowledged_at, use.acknowledged_by = timezone.now(), actor
    use.acknowledgement_note = (note or '')[:500]
    use.save(update_fields=['acknowledged_at', 'acknowledged_by', 'acknowledgement_note'])
    record('user.break_glass_acknowledged', target_type='user', target_id=use.user_id,
           target_repr=use.username, after={'use': use.pk, 'note': use.acknowledgement_note},
           request=request, actor=actor, description=f'Acknowledged break-glass use {use.pk} by {use.username}')


# --- warnings and bell ---------------------------------------------------------

def unacknowledged():
    from .models import BreakGlassUse
    return BreakGlassUse.objects.filter(acknowledged_at__isnull=True)


def system_warnings():
    qs = unacknowledged()
    n = qs.count()
    if not n:
        return []
    latest = qs.first()
    try:
        from django.urls import reverse
        url = reverse('accounts:break_glass')
    except Exception:
        url = ''
    return [{
        'id': f'break_glass:{latest.pk}', 'severity': 'critical', 'category': 'break_glass',
        'title': f'Break-glass account used ({n} unacknowledged)',
        'detail': f'Last: {latest.username}, {latest.get_channel_display()}, '
                  f'{timezone.localtime(latest.occurred_at):%Y-%m-%d %H:%M}',
        'action_url': url, 'action_label': 'Review', 'source_date': latest.occurred_at,
    }]


def bell_count(user, ctx=None):
    if not getattr(user, 'is_superuser', False):
        return None
    return unacknowledged().count()
