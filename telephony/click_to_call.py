"""Click-to-call (roadmap 99.5).

The request rings the technician's *own* mapped extension first and then
dials the number; there is no way to ring someone else's phone. The call
record starts as "requested" and moves only on provider events. A refused
request is "failed"; a request the provider did not answer in time is
"unconfirmed" (it may or may not have been placed). Neither is ever shown as
connected. Creating a call is never retried automatically (a retry could
ring twice). Every request is audited. Nothing is billed.
"""
from dataclasses import dataclass
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from audit.models import AuditLog

from .adapters import adapter_for
from .adapters.base import ProviderError, ProviderTimeout
from .matching import apply_match
from .models import (
    STATE_FAILED,
    STATE_REQUESTED,
    STATE_UNCONFIRMED,
    CallRecord,
    TelephonyExtension,
    TelephonySettings,
)
from .numbers import to_e164


@dataclass
class Refusal(Exception):
    status: int
    message: str


def _extension_for(user):
    ext = (TelephonyExtension.objects.select_related('connection')
           .filter(user=user, connection__is_active=True, connection__click_to_call_enabled=True)
           .order_by('connection__name').first())
    if ext is None:
        raise Refusal(403, 'Click-to-call needs an active connection with click-to-call on and an extension '
                           'mapped to you.')
    adapter = adapter_for(ext.connection)
    if adapter is None or 'click_to_call' not in adapter.capabilities:
        raise Refusal(400, 'This connection does not support click-to-call.')
    return ext, adapter


def _check_rate(user, settings_row):
    since = timezone.now() - timedelta(seconds=60)
    recent = CallRecord.objects.filter(requested_by=user, created_at__gte=since).count()
    if recent >= max(1, settings_row.click_to_call_per_minute):
        raise Refusal(429, 'Too many call requests; wait a minute.')


def callback_url(call):
    from core.models import SystemSetting
    base = (SystemSetting.get_settings().site_url or '').rstrip('/')
    if not base.startswith('https://'):
        raise Refusal(400, 'Set the site URL (https) in General settings so the provider can report call status.')
    path = reverse('telephony:webhook', args=[call.connection_id])
    return f'{base}{path}?c={call.correlation}'


def request_call(user, raw_number, ip=None):
    """Create the call record and ask the provider. Returns the CallRecord."""
    settings_row = TelephonySettings.load()
    if not settings_row.enabled:
        raise Refusal(404, 'Phone system integration is off.')
    ext, adapter = _extension_for(user)
    target = to_e164(raw_number, ext.connection.default_region)
    if not target:
        raise Refusal(400, 'Not a valid phone number.')
    _check_rate(user, settings_row)
    call = CallRecord(connection=ext.connection, direction='outbound', state=STATE_REQUESTED, extension=ext,
                      user=user, requested_by=user, remote_e164=target, to_raw=target, from_raw=ext.address,
                      started_at=timezone.now())
    url = callback_url(call)       # refused before anything is stored when the site URL is missing
    apply_match(call)
    call.save()
    _place(call, adapter, ext, target, url)
    _audit(user, call, ip)
    return call


def _place(call, adapter, ext, target, url):
    try:
        call.provider_call_id = adapter.originate(ext.connection, ext.address, target, url)
    except ProviderTimeout as exc:
        call.state, call.error = STATE_UNCONFIRMED, str(exc)[:300]
    except ProviderError as exc:
        call.state, call.error, call.ended_at = STATE_FAILED, str(exc)[:300], timezone.now()
        call.outcome = 'request_failed'
    call.save()


def _audit(user, call, ip):
    AuditLog.log(user=user, action='create', organization=call.client_org, object_type='telephony.CallRecord',
                 object_id=call.pk, object_repr=f'click-to-call {call.remote_e164}',
                 description=f'Click-to-call requested to {call.remote_e164}: {call.get_state_display()}',
                 ip_address=ip, path=reverse('telephony:click_to_call'),
                 extra_data={'state': call.state, 'connection': call.connection_id},
                 success=call.state != STATE_FAILED)
