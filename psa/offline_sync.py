"""Queued ticket replies and internal notes written offline (roadmap 21.1).

static/js/ticket_offline_reply.js keeps a reply or note typed while the
device has no connection in the Field Mode queue (static/js/field_mode.js,
IndexedDB) with a random ``client_id``; on reconnect the queue posts it here.

The replay is a normal post: it runs ``psa.views.ticket_post_comment`` — the
same view the composer posts to — so every check runs again with the
current state: the technician's scope and the customer boundary, write
access and ``tickets_edit`` for the ticket's customer, the stale-activity
check (the composer's ``last_seen_comment_id``), the AI-draft capability and
the Service Intelligence communication rules (115.1 / 115.3: a reply that
needs supervisor approval is *held*, never sent). In addition a closed
ticket refuses the replay.

The answer is JSON for the queue:

* 201 ``posted`` / 202 ``held`` — done; a receipt makes a second delivery of
  the same ``client_id`` (a retry after a lost answer, another tab) answer
  ``already_synced`` without posting twice.
* 403 / 409 ``offline_disabled`` / ``unverified`` / ``wrong_user`` /
  ``expired`` / ``earlier_session`` — the item's binding (core.offline_pages:
  a signed, timestamped user + session token issued with the page) does not
  verify, offline access is off for this browser, or the item is older than
  the retention period. ``earlier_session`` items are accepted only with
  ``offline_confirm=1`` (the technician pressed Send). Checked after the
  receipt, so a retry of an item already posted still answers
  ``already_synced``.
* 409 / 403 / 404 ``conflict: true`` — not posted. The device keeps the item
  and shows the reason until the technician dismisses it; where the posting
  view keeps the text as the technician's draft on the ticket, it says so.
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import path, reverse
from django.views.decorators.http import require_GET, require_http_methods

from core import offline_pages

from audit.models import AuditLog

from .feature_flags import require_psa_enabled
from .field_mode import _client_ip, client_id, occurred_at
from .models import FieldSyncReceipt, Ticket, TicketComment

ACTION_PENDING = 'comment_pending'
ACTION_POSTED = 'comment_posted'
ACTION_HELD = 'comment_held'

# Composer fields a queued reply may carry (ai_draft too, so the AI-draft
# capability check still applies). Secure messages are never queued (the
# composer refuses them offline) and acknowledgements / exception reasons of
# a communication rule are never replayed: the technician has not seen the
# warning yet.
REPLAY_FIELDS = ('body', 'is_internal', 'send_email', 'cc', 'last_seen_comment_id', 'parent_id', 'ai_draft',
                 'voice_meta')


def _conflict(status, code, message, **extra):
    return JsonResponse({'ok': False, 'conflict': True, 'code': code, 'message': message, **extra},
                        status=status)


def _claim(request, cid):
    """Create the receipt first so two deliveries of one item never both
    post. None when another delivery already claimed it."""
    try:
        with transaction.atomic():
            return FieldSyncReceipt.objects.create(user=request.user, client_id=cid, action=ACTION_PENDING)
    except IntegrityError:
        return None


def _binding_refusal(request):
    """The replay is always an offline replay here: the binding must verify
    (core.offline_pages.verify_binding)."""
    check = offline_pages.verify_binding(request, request.POST.get('offline_binding'),
                                         confirmed=request.POST.get('offline_confirm') == '1')
    if check.ok:
        return None
    status = 403 if check.code in ('offline_disabled', 'wrong_user', 'unverified') else 409
    return _conflict(status, check.code, check.message)


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_offline_comment(request, ticket_number):
    from .views import _require_ticket_perm, _scoped_ticket_for_write, ticket_post_comment
    from .visibility import is_msp_staff

    if not is_msp_staff(request.user):
        return _conflict(403, 'forbidden', 'Offline replies are available to MSP technicians only.')
    cid = client_id(request)
    if not cid:
        return JsonResponse({'ok': False, 'message': 'A client_id is required.'}, status=400)

    receipt = FieldSyncReceipt.objects.filter(user=request.user, client_id=cid).first()
    if receipt is not None:
        return JsonResponse({'ok': True, 'already_synced': True, 'replayed': True,
                             'outcome': receipt.action.replace('comment_', ''),
                             'message': 'Already synced.'})

    refusal = _binding_refusal(request)
    if refusal is not None:
        return refusal

    try:
        ticket = _scoped_ticket_for_write(request, ticket_number)
    except Http404:
        return _conflict(404, 'no_access', 'This ticket is not available to you any more; nothing was posted.')
    try:
        _require_ticket_perm(request, ticket, 'tickets_edit')
    except PermissionDenied:
        return _conflict(403, 'no_permission',
                         "You no longer have permission to reply on this ticket; nothing was posted.")
    if ticket.closed_at or (ticket.status_id and ticket.status.is_terminal):
        return _conflict(409, 'closed', f'{ticket.ticket_number} was closed while you were offline; '
                                        'nothing was posted.', ticket=ticket.ticket_number)
    if not (request.POST.get('body') or '').strip():
        return JsonResponse({'ok': False, 'message': 'The reply is empty.'}, status=400)

    receipt = _claim(request, cid)
    if receipt is None:
        return JsonResponse({'ok': True, 'already_synced': True, 'replayed': True, 'outcome': 'pending',
                             'message': 'Already being synced.'})

    from service_intelligence.models import HeldReply
    last_comment = TicketComment.objects.filter(ticket=ticket).order_by('-pk').values_list('pk', flat=True).first()
    last_held = HeldReply.objects.filter(ticket=ticket).order_by('-pk').values_list('pk', flat=True).first()

    # Only the composer fields go through; anything else the client sent
    # (secure message, acknowledgements, exception reasons) is dropped.
    post = request.POST.copy()
    for key in list(post.keys()):
        if key not in REPLAY_FIELDS:
            del post[key]
    request.POST = post
    try:
        ticket_post_comment(request, ticket_number)
    except Http404:
        receipt.delete()
        return _conflict(404, 'no_access', 'This ticket is not available to you any more; nothing was posted.')
    except PermissionDenied:
        receipt.delete()
        return _conflict(403, 'no_permission', "You don't have permission to reply on this ticket; nothing was posted.")
    except Exception:
        # A server error: the device keeps the item and retries (5xx is
        # treated like no connection). Free the claim unless the comment
        # was already saved, so the retry neither posts twice nor is lost.
        posted = (TicketComment.objects.filter(ticket=ticket, author=request.user, pk__gt=last_comment or 0,
                                               is_system=False).order_by('pk').first())
        if posted is None:
            receipt.delete()
        else:
            receipt.action, receipt.object_id = ACTION_POSTED, posted.pk
            receipt.save(update_fields=['action', 'object_id'])
        raise
    notes = [(m.level, str(m)) for m in messages.get_messages(request)]

    comment = (TicketComment.objects.filter(ticket=ticket, author=request.user, pk__gt=last_comment or 0,
                                            is_system=False).order_by('pk').first())
    held = (HeldReply.objects.filter(ticket=ticket, author=request.user, pk__gt=last_held or 0)
            .order_by('pk').first())
    when = occurred_at(request)
    extra = {'event': 'offline_comment_replay', 'client_id': cid,
             'written_at': when.isoformat() if when else None}
    if comment is not None:
        receipt.action, receipt.object_id = ACTION_POSTED, comment.pk
        receipt.save(update_fields=['action', 'object_id'])
        kind = 'internal note' if comment.is_internal else 'reply'
        AuditLog.log(user=request.user, action='create', organization=ticket.organization,
                     object_type='psa.TicketComment', object_id=comment.pk,
                     object_repr=f'offline {kind} on {ticket.ticket_number}',
                     description=f'Synced a {kind} written offline on {ticket.ticket_number}',
                     ip_address=_client_ip(request), path=request.path, extra_data=extra)
        warnings = [t for lvl, t in notes if lvl >= messages.WARNING]
        return JsonResponse({'ok': True, 'outcome': 'posted', 'comment_id': comment.pk,
                             'message': f'{kind.capitalize()} on {ticket.ticket_number} posted.',
                             'warnings': warnings}, status=201)
    if held is not None:
        receipt.action, receipt.object_id = ACTION_HELD, held.pk
        receipt.save(update_fields=['action', 'object_id'])
        return JsonResponse({'ok': True, 'outcome': 'held', 'held_reply_id': held.pk,
                             'message': (f'Reply on {ticket.ticket_number} is held for supervisor approval; '
                                         'it is sent only once approved.')}, status=202)
    # Not posted: the posting view said why (stale activity, a communication
    # rule, AI-draft capability, write role) and, where it applies, kept the
    # text as the technician's draft on the ticket.
    receipt.delete()
    reason = ' '.join(t for lvl, t in notes if lvl >= messages.WARNING) or 'The reply was not posted.'
    return _conflict(409, 'not_posted', reason, ticket=ticket.ticket_number)


# ---------------------------------------------------------------------------
# Photos and files captured offline (field evidence)
# ---------------------------------------------------------------------------

ACTION_ATTACHED = 'attachment_added'
NOTE_MAX = 500


def _already_attached(request, cid):
    """The answer to a second delivery of an evidence item, or None."""
    receipt = FieldSyncReceipt.objects.filter(user=request.user, client_id=cid).first()
    if receipt is None:
        return None
    if receipt.action not in (ACTION_ATTACHED, ACTION_PENDING):
        return _conflict(409, 'client_id_reused', 'This item id was already used for something else; '
                                                  'nothing was attached.')
    return JsonResponse({'ok': True, 'already_synced': True, 'replayed': True, 'outcome': 'attached',
                         'attachment_id': receipt.object_id, 'message': 'Already synced.'})


def _evidence_ticket(request, ticket_number):
    """(ticket, None) when the user may attach to it now, else (None, refusal):
    the same scope, customer boundary, write role and tickets_edit checks as
    the upload form (psa.views.ticket_attach)."""
    from core.decorators import require_write

    from .views import _require_ticket_perm, _scoped_ticket_for_write

    @require_write
    def _check(req, ticket_number):
        ticket = _scoped_ticket_for_write(req, ticket_number)
        _require_ticket_perm(req, ticket, 'tickets_edit')
        return ticket

    try:
        ticket = _check(request, ticket_number=ticket_number)
    except Http404:
        return None, _conflict(404, 'no_access', 'This ticket is not available to you any more; nothing was attached.')
    except PermissionDenied:
        return None, _conflict(403, 'no_permission',
                               "You don't have permission to add files to this ticket; nothing was attached.")
    if not isinstance(ticket, Ticket):  # require_write answered with a redirect (no customer selected)
        return None, _conflict(403, 'no_permission', 'Select a customer you can work for; nothing was attached.')
    return ticket, None


def _evidence_file(request):
    """(file, content type, None) or (None, '', refusal)."""
    from .views.ticket_actions import upload_problem
    files = request.FILES.getlist('file')
    if len(files) != 1:
        return None, '', JsonResponse({'ok': False, 'message': 'Send exactly one file.'}, status=400)
    f = files[0]
    content_type, problem = upload_problem(f)
    if problem:
        return None, '', _conflict(400, 'invalid_file', f'{(f.name or "file")[:80]}: {problem}')
    return f, content_type, None


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_offline_attach(request, ticket_number):
    """A photo or file captured offline on the ticket page, replayed from the
    device queue (static/js/ticket_offline_evidence.js, FieldQueue).

    * ``client_id`` (8-64 of [A-Za-z0-9_-]) is the idempotency key: the
      receipt is claimed before anything is stored, so a second delivery of
      the same key by the same user answers ``already_synced`` with the first
      attachment's id and never stores a second copy.
    * The binding token must verify (core.offline_pages): offline access on
      for this browser, same user, retention period.
    * Access as the upload form: technician scope and customer boundary, write
      role, ``tickets_edit`` for the ticket's customer; file size and type by
      ``upload_problem`` (psa.attachment_rules / files.upload_rules).
    * ``occurred_at`` is the capture time (kept as ``captured_at`` when it is
      within the offline window and not in the future; the upload time is the
      attachment's ``created_at``); ``note`` (optional, 500 characters).
    * Audited (create, with ``offline_evidence``, the capture time and the id).
    """
    from .visibility import is_msp_staff

    if not is_msp_staff(request.user):
        return _conflict(403, 'forbidden', 'Offline evidence is available to MSP technicians only.')
    cid = client_id(request)
    if not cid:
        return JsonResponse({'ok': False, 'message': 'A client_id is required.'}, status=400)
    done = _already_attached(request, cid) or _binding_refusal(request)
    if done is not None:
        return done
    ticket, refusal = _evidence_ticket(request, ticket_number)
    if refusal is not None:
        return refusal
    f, content_type, refusal = _evidence_file(request)
    if refusal is not None:
        return refusal
    receipt = _claim(request, cid)
    if receipt is None:
        return _already_attached(request, cid)
    return _store_evidence(request, ticket, f, content_type, receipt, cid)


def _store_evidence(request, ticket, f, content_type, receipt, cid):
    """Save the claimed evidence item and complete its receipt (or free the claim on failure)."""
    from .views.ticket_actions import store_ticket_attachment

    captured = occurred_at(request)
    note = (request.POST.get('note') or '').replace('\x00', '').strip()[:NOTE_MAX]
    is_internal = (request.POST.get('is_internal') or '').lower() in ('1', 'true', 'on', 'yes')
    try:
        with transaction.atomic():
            attachment = store_ticket_attachment(
                request, ticket, f, content_type=content_type, is_internal=is_internal, captured_at=captured,
                client_id=cid, note=note,
                audit_extra={'event': 'offline_evidence', 'client_id': cid, 'has_note': bool(note),
                             'captured_at': captured.isoformat() if captured else None})
            receipt.action, receipt.object_id = ACTION_ATTACHED, attachment.pk
            receipt.save(update_fields=['action', 'object_id'])
    except Exception:
        receipt.delete()  # nothing stored: free the key so the device's retry is not lost
        raise
    return JsonResponse({'ok': True, 'outcome': 'attached', 'attachment_id': attachment.pk,
                         'captured_at': captured.isoformat() if captured else None,
                         'message': f'{attachment.filename} attached to {ticket.ticket_number}.'}, status=201)


# ---------------------------------------------------------------------------
# The reduced ticket copy kept for offline reading
# ---------------------------------------------------------------------------

COPY_COMMENT_LIMIT = 40


@login_required
@require_psa_enabled
@require_GET
def ticket_offline_copy(request, ticket_number):
    """The field copy of a ticket page the service worker keeps instead of the
    full page (X-Offline-Copy, core/offline_pages.py). It holds only what
    field work needs:

    * ticket number, subject, status, priority, customer, site address,
      contact name / phone / email, requester, assignee, description;
    * the public conversation and the internal notes this technician wrote
      (other technicians' internal notes, system entries and secure-message
      entries are left out), the newest COPY_COMMENT_LIMIT;
    * the site-visit panel and a reply / internal-note composer that queues
      offline.

    Never: vault entries or their titles, assets and their credentials,
    attachments, time entries, billing, AI panels, other tickets.
    404 unless offline access is on for this browser and the user may open
    the ticket now.
    """
    from .views import _scoped_ticket_qs
    from .visibility import can_see_internal, is_msp_staff, visible_comments
    st = offline_pages.state(request)
    if not st.enabled or not is_msp_staff(request.user):
        raise Http404('Offline copies are not enabled for this browser.')
    ticket = get_object_or_404(_scoped_ticket_qs(request).select_related('site', 'contact'),
                               ticket_number=ticket_number)
    visible = visible_comments(ticket, request.user)
    last_comment_id = visible.order_by('-pk').values_list('pk', flat=True).first() or 0
    entries = list(visible.filter(is_system=False, secure_note__isnull=True)
                   .select_related('author').order_by('-pk')[:COPY_COMMENT_LIMIT * 2])
    entries = [c for c in entries if not c.is_internal or c.author_id == request.user.pk][:COPY_COMMENT_LIMIT]
    entries.reverse()
    ticket_path = reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number})
    is_closed = bool(ticket.closed_at or (ticket.status_id and ticket.status.is_terminal))
    response = render(request, 'psa/ticket_offline_copy.html', {
        'ticket': ticket, 'entries': entries, 'last_comment_id': last_comment_id,
        'is_closed': is_closed, 'can_note': can_see_internal(request.user, ticket),
        'ticket_path': ticket_path,
    })
    response[offline_pages.CACHE_HEADER] = '1'
    response[offline_pages.COPY_FOR_HEADER] = ticket_path
    response['Cache-Control'] = 'private, no-cache'
    return response


urlpatterns = [
    path('t/<str:ticket_number>/comment/offline/', ticket_offline_comment, name='ticket_offline_comment'),
    path('t/<str:ticket_number>/offline-copy/', ticket_offline_copy, name='ticket_offline_copy'),
    path('t/<str:ticket_number>/attach/offline/', ticket_offline_attach, name='ticket_offline_attach'),
]
