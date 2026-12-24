"""Apply normalized provider events to call records (roadmap 99.1 / 99.6).

* Every event is stored once (``CallEvent`` unique per connection): a retry or
  replay of an event that was already applied changes nothing.
* States are ranked (``STATE_RANK``): a late or out-of-order event never moves a
  call backwards, and completed / missed / failed are final.
* "connected" comes only from an event that reports a person answered; the end
  of a call that never connected is missed (inbound) or failed (outbound).
* Nothing here creates tickets, time entries or charges.
"""
from django.db import IntegrityError, transaction
from django.utils import timezone

from .adapters.base import TARGET_ENDED
from .matching import apply_match
from .models import (
    STATE_COMPLETED,
    STATE_CONNECTED,
    STATE_FAILED,
    STATE_MISSED,
    STATE_RANK,
    CallEvent,
    CallRecord,
    TelephonyExtension,
    TelephonySettings,
)
from .numbers import to_e164


def find_extension(connection, address):
    if not address:
        return None
    ext = TelephonyExtension.objects.filter(connection=connection, address=address).first()
    if ext is None:
        e164 = to_e164(address, connection.default_region)
        if e164:
            ext = TelephonyExtension.objects.filter(connection=connection, address=e164).first()
    return ext


def _existing_call(connection, ev):
    qs = CallRecord.objects.select_for_update().filter(connection=connection)
    if ev.correlation:
        call = qs.filter(correlation=ev.correlation).first() if _is_uuid(ev.correlation) else None
        if call is not None:
            return call
    return qs.filter(provider_call_id=ev.call_id).first()


def _is_uuid(text):
    import uuid
    try:
        uuid.UUID(text)
    except ValueError:
        return False
    return True


def _new_call(connection, ev):
    call = CallRecord(connection=connection, provider_call_id=ev.call_id, direction=ev.direction or 'unknown',
                      from_raw=ev.from_raw, to_raw=ev.to_raw, started_at=ev.occurred_at, state='ringing')
    call.remote_e164 = to_e164(ev.remote_raw, connection.default_region)
    apply_match(call)
    return call


def _fill_identity(call, connection, ev):
    if not call.provider_call_id:
        call.provider_call_id = ev.call_id
    if call.direction == 'unknown' and ev.direction:
        call.direction = ev.direction
    if not call.remote_e164 and ev.remote_raw:
        call.remote_e164 = to_e164(ev.remote_raw, connection.default_region)
        apply_match(call)
    _assign_extension(call, connection, ev)


def _assign_extension(call, connection, ev):
    """The technician whose extension rang. Never for a click-to-call (the
    requester's own extension is already set)."""
    if call.extension_id is not None or not ev.agent_address or call.requested_by_id is not None:
        return
    ext = find_extension(connection, ev.agent_address)
    if ext is not None:
        call.extension, call.user = ext, call.user or ext.user


def _end(call, ev):
    if call.answered_at is not None:
        call.state = STATE_COMPLETED
    else:
        call.state = STATE_MISSED if call.direction == 'inbound' else STATE_FAILED
    call.ended_at = ev.occurred_at
    call.outcome = ev.outcome or call.outcome
    if ev.duration_s is not None:
        call.duration_s = ev.duration_s


def _advance(call, ev):
    if call.is_terminal or not ev.target:
        return
    if ev.target in (TARGET_ENDED, STATE_MISSED, STATE_FAILED):
        _end(call, ev)
        return
    if STATE_RANK.get(ev.target, -1) > STATE_RANK[call.state]:
        call.state = ev.target
        if ev.target == STATE_CONNECTED:
            call.answered_at = ev.occurred_at


def _recording(call, ev, settings_row):
    url = ev.recording_url
    if url and settings_row.recording_links_enabled and url.startswith('https://'):
        call.recording_url = url


def apply_event(connection, ev, settings_row):
    """True when applied, False for a duplicate."""
    with transaction.atomic():
        try:
            with transaction.atomic():
                event = CallEvent.objects.create(connection=connection, event_key=ev.event_key[:200],
                                                 status=ev.status, leg=ev.leg, seq=ev.seq,
                                                 occurred_at=ev.occurred_at, payload=ev.payload)
        except IntegrityError:
            return False
        call = _existing_call(connection, ev) or _new_call(connection, ev)
        _fill_identity(call, connection, ev)
        _advance(call, ev)
        _recording(call, ev, settings_row)
        if ev.seq is not None and ev.seq > call.last_seq:
            call.last_seq = ev.seq
        call.save()
        event.call = call
        event.save(update_fields=['call'])
    return True


def _touch(connection, applied):
    from django.db.models import F
    type(connection).objects.filter(pk=connection.pk).update(
        last_event_at=timezone.now(), last_error='', received_count=F('received_count') + applied)


def ingest(connection, events):
    """Apply a verified batch. Returns (applied, duplicates)."""
    settings_row = TelephonySettings.load()
    applied = sum(1 for ev in events if apply_event(connection, ev, settings_row))
    _touch(connection, applied)
    return applied, len(events) - applied
