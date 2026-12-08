"""Phase 21 field workflows on the ticket page.

21.7  Completion signature: the technician hands the phone to the person on
      site, who signs on a canvas pad; the PNG is checked and re-encoded on the
      server (contracts.signing.clean_signature_image), stored as the ticket's
      `TicketSignature`, noted on the ticket and audited. Removing it needs a
      confirmation and is audited too.
21.10 Voice: `clean_voice_meta` validates what the dictation script
      (static/js/voice_dictation.js) posts with a reply or a new ticket.
"""
import json
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.shortcuts import redirect
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from audit.models import AuditLog
from core.decorators import require_write

from .feature_flags import require_psa_enabled
from .models import TicketComment, TicketSignature

MAX_NAME = 200


def _coord(raw, limit):
    try:
        value = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not value.is_finite() or abs(value) > limit:
        return None
    return value.quantize(Decimal('0.0000001'))


def clean_voice_meta(raw):
    """The dictation metadata posted as JSON, or None when it isn't dictation.

    Kept: confidence (0–1), language (BCP 47 tag), duration_s and segments.
    Anything else, or a malformed value, is dropped — it is a hint about how
    the text was entered, never trusted for anything else.
    """
    if not raw or len(raw) > 2000:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict) or not data.get('dictated'):
        return None
    meta = {}
    try:
        conf = float(data.get('confidence'))
        if 0 <= conf <= 1:
            meta['confidence'] = round(conf, 3)
    except (TypeError, ValueError):
        pass
    lang = str(data.get('language') or '')[:35]
    if lang and all(ch.isalnum() or ch == '-' for ch in lang):
        meta['language'] = lang
    for key, top in (('duration_s', 36000), ('segments', 10000)):
        try:
            val = float(data.get(key))
            if 0 <= val <= top:
                meta[key] = round(val, 1) if key == 'duration_s' else int(val)
        except (TypeError, ValueError):
            pass
    return meta


def _detail(ticket):
    return reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}) + '#completion-signature'


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_signature_capture(request, ticket_number):
    """Store the on-site completion signature drawn on the ticket page."""
    from contracts.signing import SigningError, clean_signature_image

    from .views import _client_ip, _display_name, _require_ticket_perm, _scoped_ticket_for_write, _staff_or_403
    _staff_or_403(request)
    ticket = _scoped_ticket_for_write(request, ticket_number)
    _require_ticket_perm(request, ticket, 'tickets_edit')

    name = (request.POST.get('signed_by_name') or '').strip()[:MAX_NAME]
    title = (request.POST.get('signed_by_title') or '').strip()[:MAX_NAME]
    if not name:
        messages.error(request, "Enter the signer's name.")
        return redirect(_detail(ticket))
    try:
        image = clean_signature_image((request.POST.get('signature_data') or '').strip())
    except SigningError as exc:
        messages.error(request, str(exc))
        return redirect(_detail(ticket))
    lat = _coord(request.POST.get('lat'), 90)
    lng = _coord(request.POST.get('lng'), 180)
    if lat is None or lng is None:
        lat = lng = None

    try:
        with transaction.atomic():
            sig = TicketSignature.objects.create(
                ticket=ticket, signed_by_name=name, signed_by_title=title, signature_data=image,
                captured_lat=lat, captured_lng=lng, captured_by=request.user)
    except IntegrityError:
        messages.error(request, 'This ticket already has a completion signature. Remove it first to sign again.')
        return redirect(_detail(ticket))

    who = name + (f' ({title})' if title else '')
    TicketComment.objects.create(
        ticket=ticket, author=request.user, is_internal=True, is_system=True,
        body=f'Completion signature captured from {who} by {_display_name(request.user)}.')
    AuditLog.log(
        user=request.user, action='create', organization=ticket.organization,
        object_type='psa.TicketSignature', object_id=sig.pk, object_repr=ticket.ticket_number,
        description=f'Captured the completion signature on {ticket.ticket_number} from {who}',
        ip_address=_client_ip(request), path=request.path,
        extra_data={'signed_by_name': name, 'signed_by_title': title,
                    'location_captured': lat is not None},
    )
    messages.success(request, f'Signature from {name} saved.')
    return redirect(_detail(ticket))


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_signature_remove(request, ticket_number):
    """Remove a completion signature (wrong signer, re-sign). Audited."""
    from .views import _client_ip, _display_name, _require_ticket_perm, _scoped_ticket_for_write, _staff_or_403
    _staff_or_403(request)
    ticket = _scoped_ticket_for_write(request, ticket_number)
    _require_ticket_perm(request, ticket, 'tickets_edit')
    sig = TicketSignature.objects.filter(ticket=ticket).first()
    if sig is None:
        messages.info(request, 'This ticket has no completion signature.')
        return redirect(_detail(ticket))
    reason = (request.POST.get('reason') or '').strip()[:300]
    name, sig_pk, signed_at = sig.signed_by_name, sig.pk, sig.signed_at
    sig.delete()
    TicketComment.objects.create(
        ticket=ticket, author=request.user, is_internal=True, is_system=True,
        body=f'Completion signature from {name} removed by {_display_name(request.user)}.'
             + (f' Reason: {reason}' if reason else ''))
    AuditLog.log(
        user=request.user, action='delete', organization=ticket.organization,
        object_type='psa.TicketSignature', object_id=sig_pk, object_repr=ticket.ticket_number,
        description=f'Removed the completion signature from {name} on {ticket.ticket_number}',
        ip_address=_client_ip(request), path=request.path,
        extra_data={'signed_by_name': name, 'signed_at': signed_at.isoformat(), 'reason': reason},
    )
    messages.success(request, 'Signature removed.')
    return redirect(_detail(ticket))
