"""Ticket comments, internal notes, @mentions, merge, attachments and watchers."""
# Moved verbatim from psa/views.py (roadmap 153.70); every name stays importable from psa.views.
from django.contrib.auth.decorators import login_required
from core.decorators import require_write
from ..feature_flags import require_psa_enabled
from django.views.decorators.http import require_http_methods
from django.shortcuts import get_object_or_404, redirect
from django.contrib import messages
from audit.models import AuditLog
from ..models import TicketComment, Ticket, TicketWatcher, TicketStatus, TicketAttachment
from django.http import JsonResponse
from django.urls import reverse
from ..visibility import is_msp_staff, visible_comments
from django.utils import timezone
import re as _re
from ..closeout import closeout_errors as _closeout_errors
from ..attachment_rules import attachment_problem
from ._common import (
    ATTACHMENT_MAX_BYTES, _client_ip, _require_ticket_perm, _scoped_ticket_for_write, _scoped_ticket_qs, _staff_or_403,
    _wants_json, logger,
)
from .tickets import _record_ai_draft_decision


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_followup_pause(request, ticket_number):
    """Pause or resume the customer follow-up cycle for one ticket."""
    _staff_or_403(request)
    ticket = get_object_or_404(_scoped_ticket_qs(request), ticket_number=ticket_number)
    pause = request.POST.get('pause') != '0'
    if ticket.followup_paused != pause:
        Ticket.objects.filter(pk=ticket.pk).update(followup_paused=pause)
        AuditLog.log(
            user=request.user, action='update', organization=ticket.organization,
            object_type='psa.Ticket', object_id=ticket.pk,
            object_repr=f'{ticket.ticket_number} customer follow-up'[:255],
            description=f'{"Paused" if pause else "Resumed"} customer follow-up on {ticket.ticket_number}',
            ip_address=_client_ip(request), path=request.path,
            extra_data={'event': 'followup_pause', 'paused': pause})
        TicketComment.objects.create(
            ticket=ticket, author=request.user, is_internal=True, is_system=True,
            body=f'Customer follow-up {"paused" if pause else "resumed"}.')
    messages.success(request, 'Customer follow-up paused.' if pause else 'Customer follow-up resumed.')
    return redirect('psa:ticket_detail', ticket_number=ticket.ticket_number)


# ---------------------------------------------------------------------------
# Phase 2a — comments / internal notes / attachments / quick actions / close
# ---------------------------------------------------------------------------

@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_post_comment(request, ticket_number):
    """Reply / internal note. HTML callers get the redirect as before; the
    split workspace (113.20) asks for JSON: {ok, message}, or 409 with
    {conflict: true, changes: [...]} when others changed the ticket (113.22),
    or 400 {ok: false, message}."""
    response = _ticket_post_comment(request, ticket_number)
    if not _wants_json(request):
        return response
    from django.contrib.messages import constants as _mc
    from ..desk import as_json
    stored = list(messages.get_messages(request))
    conflict = getattr(request, '_desk_conflict', None)
    if conflict:
        return JsonResponse({'ok': False, 'conflict': True, 'changes': as_json(conflict),
                             'markers': getattr(request, '_desk_markers', {}),
                             'message': 'Others changed this ticket while you were writing.'}, status=409)
    errors = [str(m) for m in stored if m.level >= _mc.ERROR]
    if errors:
        return JsonResponse({'ok': False, 'message': ' '.join(errors)}, status=400)
    text = ' '.join(str(m) for m in stored)
    if any(m.level == _mc.SUCCESS for m in stored):
        return JsonResponse({'ok': True, 'message': text or 'Posted.'})
    if any(m.level == _mc.WARNING for m in stored):
        # e.g. a communication rule wants an acknowledgement: finish it on the
        # ticket page, where the draft is waiting.
        return JsonResponse({'ok': False, 'message': text, 'url': getattr(response, 'url', '')}, status=400)
    # Held for approval by a communication rule (an info message): not lost.
    return JsonResponse({'ok': True, 'held': True, 'message': text or 'Held for review.'})


def _ticket_post_comment(request, ticket_number):
    """Add a reply or internal note.

    POST: body, is_internal, send_email, and from the ticket page's composer
    ``last_seen_comment_id`` (newest activity id it rendered) +
    ``confirm_stale``. When someone else added activity after that id the
    post is held: the text is kept as the user's draft and the ticket page
    re-renders with the new entries highlighted so they can re-read and
    confirm. Clients that don't send ``last_seen_comment_id`` skip the check.
    """
    from ..models import TicketDraft
    from ..visibility import is_msp_staff

    ticket = _scoped_ticket_for_write(request, ticket_number)
    _require_ticket_perm(request, ticket, 'tickets_edit')
    detail_url = reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number})
    body = (request.POST.get('body') or '').strip()
    if not body:
        messages.error(request, 'Comment cannot be empty.')
        return redirect(detail_url)

    is_internal = (request.POST.get('is_internal') or '').lower() in ('1', 'true', 'on', 'yes')
    if is_internal and not is_msp_staff(request.user):
        # Customer users only ever post public replies (portal rule).
        is_internal = False
    send_email = (request.POST.get('send_email') or '').lower() in ('1', 'true', 'on', 'yes')

    # Cc and secure message (v3.17.654) — both technician-only, both only on
    # a public reply that is e-mailed. Refused before anything is saved, with
    # the text kept as the draft.
    from ..ticket_secure import (DEFAULT_SECURE_EXPIRY, MAX_SECURE_LENGTH, create_secure_message,
                                parse_addresses)
    cc_emails, secure_text, secure_hours, secure_once = [], '', DEFAULT_SECURE_EXPIRY, True
    if is_msp_staff(request.user) and not is_internal:
        cc_emails, cc_invalid = parse_addresses(request.POST.get('cc') or '')
        secure_text = (request.POST.get('secure_message') or '').strip()
        try:
            secure_hours = int(request.POST.get('secure_expires_hours') or DEFAULT_SECURE_EXPIRY)
        except ValueError:
            secure_hours = DEFAULT_SECURE_EXPIRY
        secure_once = (request.POST.get('secure_read_once') or '1') in ('1', 'on', 'true')
        problem = ''
        if cc_invalid:
            problem = f'These Cc addresses are not valid: {", ".join(cc_invalid)}.'
        elif cc_emails and not send_email:
            problem = 'Cc only applies to an e-mailed reply. Tick "Email this reply", or clear the Cc field.'
        elif secure_text and not (send_email and ticket.requester_email):
            problem = ('A secure message is delivered by e-mail to the requester. Tick "Email this reply" '
                       '(the ticket needs a requester e-mail address).')
        elif secure_text and cc_emails:
            problem = ('A secure message goes only to the requester. Clear the Cc field, or send the secure '
                       'message in a separate reply.')
        elif len(secure_text) > MAX_SECURE_LENGTH:
            problem = f'A secure message can be at most {MAX_SECURE_LENGTH} characters.'
        if problem:
            TicketDraft.objects.update_or_create(
                user=request.user, ticket=ticket, defaults={'body': body, 'is_internal': False})
            messages.error(request, problem + ' Nothing was posted; your reply is kept as a draft.')
            return redirect(detail_url + '#composer')

    # A public reply that came from an AI draft needs the ai_send technician
    # capability (tech_access). Manual replies and internal notes are not
    # affected; the text is kept as the draft so nothing typed is lost.
    ai_assisted = False
    if not is_internal and is_msp_staff(request.user):
        from psa_ai.services.drafts import is_ai_assisted
        ai_assisted = is_ai_assisted(ticket, body, (request.POST.get('ai_draft') or '').strip())
        if ai_assisted:
            from psa_ai.permissions import has_capability
            if not has_capability(request.user, ticket.organization, 'send_reply', ticket=ticket):
                TicketDraft.objects.update_or_create(
                    user=request.user, ticket=ticket, defaults={'body': body, 'is_internal': False})
                _record_ai_draft_decision(ticket, request, body, refused=True)
                messages.error(
                    request,
                    "This reply came from an AI draft, and your technician access doesn't include sending "
                    'AI-assisted replies. It was NOT sent. Post it as an internal note for a colleague to '
                    'review, or write the reply in your own words.')
                return redirect(detail_url + '#composer')

    # Optimistic concurrency — don't talk over activity the user hasn't seen.
    # 113.22: besides new comments, changes others made to the ticket itself
    # since the form was shown (seen_rev: status, owner, priority, ... from
    # the audit trail) hold the post too, and the user is told who changed
    # what and when. The text is kept as the draft either way.
    from ..desk import changes_since, markers_from_post, summary_text
    last_seen_id, seen_rev, confirm_stale = markers_from_post(request.POST)
    if (last_seen_id is not None or seen_rev is not None) and not confirm_stale:
        changes = changes_since(ticket, request.user, last_seen_comment_id=last_seen_id, seen_rev=seen_rev)
        if changes:
            TicketDraft.objects.update_or_create(
                user=request.user, ticket=ticket,
                defaults={'body': body, 'is_internal': is_internal},
            )
            request._desk_conflict = changes
            from ..desk import fresh_markers
            request._desk_markers = fresh_markers(ticket, request.user)
            n = len(changes)
            messages.warning(
                request,
                f'{n} new entr{"y" if n == 1 else "ies"} arrived on this ticket while you were writing '
                f'({summary_text(changes)}). Your text was NOT posted yet and is kept as your draft. '
                f'Review the ticket, then post again to send it, or keep editing.')
            qs = f'?stale_since={last_seen_id}' if last_seen_id is not None else '?stale=1'
            if send_email and not is_internal:
                qs += '&send_email=1'
            return redirect(detail_url + qs + '#composer')

    # Threaded reply: the parent must be a non-system comment on this ticket
    # that the poster can see; anything else posts top-level. A public reply
    # may answer an internal note — the conversation renderer only quotes a
    # parent the reader may see, so the note never reaches the customer.
    parent = None
    parent_raw = (request.POST.get('parent_id') or '').strip()
    if parent_raw.isdigit():
        parent = (visible_comments(ticket, request.user)
                  .filter(pk=int(parent_raw), is_system=False).first())

    # Phase 115.1 — communication rules on public replies (the same gate the
    # mobile API runs). No rule configured: one query, nothing changes.
    si_gate = None
    if not is_internal:
        from service_intelligence.communication_views import refuse_reply_redirect
        from service_intelligence.communication import gate_public_reply
        si_gate = gate_public_reply(
            ticket, request.user, body, channel='web',
            acknowledged=(request.POST.get('si_acknowledge') or '') == '1',
            exception_reason=request.POST.get('si_exception_reason') or '',
            send_email=send_email, cc_emails=cc_emails, parent_comment=parent,
            has_secure_message=bool(secure_text), request=request)
        if not si_gate.proceed:
            return refuse_reply_redirect(request, ticket, body, si_gate, detail_url, send_email)

    secure_note = None
    if secure_text:
        secure_note = create_secure_message(ticket=ticket, sender=request.user, text=secure_text,
                                            expires_hours=secure_hours, read_once=secure_once)
    # 21.10: a dictated reply is stored as source='voice' with its metadata.
    from ..field_views import clean_voice_meta
    voice_meta = clean_voice_meta(request.POST.get('voice_meta'))
    comment = TicketComment.objects.create(
        ticket=ticket, author=request.user,
        body=body, is_internal=is_internal, is_system=False,
        parent_comment=parent, cc_emails=cc_emails if send_email else [],
        secure_note=secure_note,
        **({'source': 'voice', 'voice_meta': voice_meta} if voice_meta is not None else {}),
    )

    if si_gate is not None:
        si_gate.finish(comment)
    if is_msp_staff(request.user) and (ai_assisted or is_internal):
        _record_ai_draft_decision(ticket, request, body, comment=comment, internal=is_internal)

    now = timezone.now()
    update_fields = ['updated_by', 'updated_at', 'last_tech_response_at']
    ticket.updated_by = request.user
    ticket.last_tech_response_at = now
    if not ticket.first_response_at and not is_internal:
        ticket.first_response_at = now
        update_fields.append('first_response_at')
    ticket.save(update_fields=update_fields)

    AuditLog.log(
        user=request.user, action='create', organization=ticket.organization,
        object_type='psa.TicketComment', object_id=comment.pk,
        object_repr=f'{"internal note" if is_internal else "reply"} on {ticket.ticket_number}',
        description=f'Added {"internal note" if is_internal else "reply"} to {ticket.ticket_number}',
        ip_address=_client_ip(request), path=request.path,
        extra_data={'is_internal': is_internal, 'length': len(body), 'ai_assisted': ai_assisted,
                    'cc': cc_emails, 'secure_message': bool(secure_note)},
    )
    if secure_note is not None:
        AuditLog.log(
            user=request.user, action='create', organization=ticket.organization,
            object_type='secure_note', object_id=secure_note.pk,
            object_repr=f'secure message on {ticket.ticket_number}',
            description=f'Secure message sent with a reply on {ticket.ticket_number} to {ticket.requester_email}',
            ip_address=_client_ip(request), path=request.path,
            extra_data={'event': 'ticket_secure_message', 'comment': comment.pk,
                        'expires_at': secure_note.expires_at.isoformat(), 'read_once': secure_note.read_once},
        )
    # Notify watchers (best-effort; SMTP failures don't block the request).
    _notify_watchers(ticket, comment, request.user)
    # Parse @mentions, auto-add as watcher + notify.
    _process_mentions(ticket, comment, request.user)
    messages.success(request, 'Comment added.')
    # Posted — the autosaved draft has served its purpose.
    TicketDraft.objects.filter(user=request.user, ticket=ticket).delete()

    # Issue #142 — opt-in: also send this reply to the requester as email,
    # via whichever transport the mailbox is configured for (SMTP or Graph).
    # Internal notes are never emailed. Send failures surface as a message but
    # never discard the comment that was already saved.
    if send_email and not is_internal:
        _email_reply_to_requester(request, ticket, comment, secure_note=secure_note)

    return redirect(detail_url)


def _email_reply_to_requester(request, ticket, comment, secure_note=None):
    """Email a public ticket reply to the requester (issue #142).

    Best-effort by design: the comment is already committed, so every failure
    path here reports through ``messages`` rather than raising. Graph sends
    return an ``EmailOutboundJob`` whose status distinguishes accepted from
    queued-for-retry from failed; SMTP returns the persisted ``EmailMessage``.
    """
    from psa.email_outbound import resolve_ticket_email_config, send_ticket_reply
    from psa.models import EmailOutboundJob

    if not ticket.requester_email:
        messages.warning(
            request,
            'Comment saved, but no email was sent — this ticket has no requester email address.')
        return

    body_text = comment.body
    if secure_note is not None:
        # The link exists only here and in the e-mail; only its hash is kept.
        url = secure_note.get_share_url(request)
        body_text += (f'\n\n--\nSecure message: {url}\n'
                      f'{"It can be opened once and " if secure_note.read_once else "It "}'
                      f'expires {secure_note.expires_at:%Y-%m-%d %H:%M} UTC.')
    try:
        config = resolve_ticket_email_config(ticket)
        result = send_ticket_reply(
            ticket=ticket, config=config, comment=comment,
            body_text=body_text, cc_emails=comment.cc_emails or None, created_by=request.user,
        )
    except Exception as exc:
        logger.warning('ticket reply email failed ticket=%s: %s', ticket.ticket_number, exc)
        messages.error(request, f'Comment saved, but the email could not be sent: {exc}')
        _withdraw_secure_note(secure_note, request)
        return

    if secure_note is not None:
        from psa.ticket_secure import scrub_stored_copies
        if isinstance(result, EmailOutboundJob):
            if result.status != EmailOutboundJob.STATUS_QUEUED:  # a queued job still needs it
                scrub_stored_copies(result, result.email_message)
        else:
            scrub_stored_copies(result)

    if isinstance(result, EmailOutboundJob):
        if result.status == EmailOutboundJob.STATUS_SENT:
            outcome = f'Reply accepted by Microsoft 365 for delivery to {ticket.requester_email}.'
            messages.success(request, outcome)
        elif result.status == EmailOutboundJob.STATUS_QUEUED:
            outcome = 'Reply queued — Microsoft 365 was busy; it will retry automatically.'
            messages.warning(request, outcome)
        elif result.status == EmailOutboundJob.STATUS_UNCERTAIN:
            outcome = ('Reply submitted but the result is unconfirmed. It will NOT be resent '
                       'automatically — check the mailbox Sent Items before resending.')
            messages.warning(request, outcome)
        else:
            outcome = f'Reply could not be sent: {result.last_error or "unknown error"}'
            messages.error(request, outcome)
            _withdraw_secure_note(secure_note, request)
        transport, status = 'graph', result.status
    else:
        outcome = f'Reply emailed to {ticket.requester_email}.'
        messages.success(request, outcome)
        transport, status = 'smtp', 'sent'

    AuditLog.log(
        user=request.user, action='update', organization=ticket.organization,
        object_type='psa.TicketComment', object_id=comment.pk,
        object_repr=f'emailed reply on {ticket.ticket_number}',
        description=f'Emailed ticket reply to requester via {transport} ({status})',
        ip_address=_client_ip(request), path=request.path,
        extra_data={'transport': transport, 'status': status,
                    'to': ticket.requester_email, 'cc': comment.cc_emails or []},
    )


def _withdraw_secure_note(note, request):
    """The e-mail carrying the only copy of the link failed: nobody can open
    the message, so withdraw it rather than leave it waiting."""
    if note is None:
        return
    note.is_deleted = True
    note.save(update_fields=['is_deleted'])
    messages.warning(request, 'The secure message was withdrawn because its e-mail was not sent. '
                              'Send it again in a new reply.')


# ---------------------------------------------------------------------------
# Phase 2c — @mentions
# ---------------------------------------------------------------------------


# Match @username — letters, digits, underscore, dot, hyphen. Anchor on
# whitespace or start-of-string so we don't grab `email@domain.com`.
_MENTION_RE = _re.compile(r'(?:^|\s)@([A-Za-z0-9_.\-]{2,150})\b')


def _extract_mentions(body: str):
    if not body:
        return []
    # Dedupe while preserving order.
    seen = set()
    out = []
    for m in _MENTION_RE.finditer(body):
        u = m.group(1)
        if u.lower() not in seen:
            seen.add(u.lower())
            out.append(u)
    return out


def _process_mentions(ticket, comment, actor):
    """Resolve @username mentions, add each mentioned user as a watcher,
    and (best-effort) email them. Mentions only fire on staff-side
    comments — internal AND external both notify, since we treat all
    mentioned users as staff. Phase 3 portal will gate this."""
    from django.contrib.auth import get_user_model
    User = get_user_model()
    usernames = _extract_mentions(comment.body or '')
    if not usernames:
        return 0
    qs = User.objects.filter(username__in=usernames, is_active=True)
    notified = 0
    from ..visibility import user_can_see_comment
    for u in qs:
        # Tenant-scope: only staff/superuser can be mentioned cross-tenant;
        # everyone else must be a member of the ticket's org.
        if not (u.is_superuser or _user_is_org_member(u, ticket.organization_id)):
            continue
        # Only people who may read this comment on this ticket: an internal
        # note never mentions (and e-mails) a customer user.
        if not user_can_see_comment(u, ticket, comment):
            continue
        TicketWatcher.objects.get_or_create(ticket=ticket, user=u)
        if u.email and u != actor:
            _send_mention_email(ticket, comment, actor, u)
        notified += 1
    if notified:
        AuditLog.log(
            user=actor, action='create', organization=ticket.organization,
            object_type='psa.TicketComment', object_id=comment.pk,
            object_repr=f'mentions on {ticket.ticket_number}',
            description=f'Mentioned {notified} user(s) in {ticket.ticket_number}',
            extra_data={'usernames': [u.username for u in qs]},
        )
    return notified


def _user_is_org_member(user, org_id):
    if not hasattr(user, 'memberships'):
        return False
    return user.memberships.filter(organization_id=org_id, is_active=True).exists()


def _send_mention_email(ticket, comment, actor, recipient):
    try:
        from core.models import SystemSetting
        from django.core.mail import send_mail, get_connection
    except Exception:
        return
    s = SystemSetting.get_settings()
    if not s.smtp_enabled or not s.smtp_host:
        return
    # EncryptedTextField: the attribute is already the plaintext.
    smtp_password = s.smtp_password or ''
    try:
        connection = get_connection(
            backend='django.core.mail.backends.smtp.EmailBackend',
            host=s.smtp_host, port=s.smtp_port,
            username=s.smtp_username, password=smtp_password,
            use_tls=s.smtp_use_tls, use_ssl=s.smtp_use_ssl, timeout=15,
        )
    except Exception:
        return
    site_url = (s.site_url or '').rstrip('/')
    brand = s.custom_company_name or s.site_name or 'Clientst0r'
    subject = f'[{brand}] {ticket.ticket_number}: you were mentioned'
    body = (
        f'{actor.username} mentioned you in {ticket.ticket_number} '
        f'({ticket.organization.name}):\n\n'
        f'{comment.body[:1500]}\n\n'
        f'View ticket: {site_url}/psa/t/{ticket.ticket_number}/\n'
    )
    from_email = (
        f'{s.smtp_from_name} <{s.smtp_from_email}>'
        if s.smtp_from_email else s.smtp_username
    )
    try:
        send_mail(subject=subject, message=body, from_email=from_email,
                  recipient_list=[recipient.email], connection=connection,
                  fail_silently=True)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Phase 2c — Ticket merge
# ---------------------------------------------------------------------------

@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_merge(request, ticket_number):
    """
    Merge `ticket_number` (source) INTO the `target` ticket (POST param).
    Both must be in the same organization. Operations:
      * Move all source comments + attachments to target (preserve
        ordering by created_at).
      * Add a system internal-note on the target referencing the source.
      * Mark the source as `closed` with a system comment + closure
        category 'duplicate' + duplicate_of=target.
      * Audit-log both sides.
    """
    _staff_or_403(request)  # technician operation; customers use the portal
    source = _scoped_ticket_for_write(request, ticket_number)
    _require_ticket_perm(request, source, 'tickets_close')
    target_number = (request.POST.get('target') or '').strip()
    if not target_number or target_number == source.ticket_number:
        messages.error(request, 'Pick a different target ticket to merge into.')
        return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': source.ticket_number}))

    target = (
        _scoped_ticket_qs(request)
        .filter(ticket_number=target_number, organization=source.organization)
        .first()
    )
    if target is None:
        messages.error(request, 'Target ticket not found in this client.')
        return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': source.ticket_number}))
    if target.closed_at or (target.status_id and target.status.is_terminal):
        messages.error(request, 'Cannot merge into a closed ticket.')
        return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': source.ticket_number}))

    # Merging closes the source, so its sign-off and required checklist
    # must be done first. Checked before anything moves.
    closed_status = (
        TicketStatus.objects.filter(slug='closed').first()
        or TicketStatus.objects.filter(is_terminal=True).order_by('sort_order').first()
    )
    if closed_status:
        errors = _closeout_errors(
            source, closed_status, f'Merged into {target.ticket_number}', 'duplicate',
            check_time=False)
        if errors:
            for msg in errors:
                messages.error(request, f'Cannot merge yet: {msg}')
            return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': source.ticket_number}))

    # Move comments + attachments
    moved_comments = source.comments.update(ticket=target)
    moved_attachments = source.attachments.update(ticket=target)

    # System note on target
    TicketComment.objects.create(
        ticket=target, author=request.user, is_internal=True, is_system=True,
        body=(f'[merge] {source.ticket_number} merged into {target.ticket_number} '
              f'by {request.user.username}. Moved {moved_comments} comment(s) and '
              f'{moved_attachments} attachment(s).'),
    )

    # Close the source
    source.duplicate_of = target
    source.closure_category = 'duplicate'
    source.resolution_summary = f'Merged into {target.ticket_number}'
    source.closed_at = timezone.now()
    source.resolved_at = source.resolved_at or source.closed_at
    if closed_status:
        source.status = closed_status
    source.updated_by = request.user
    source.save(update_fields=[
        'duplicate_of', 'closure_category', 'resolution_summary',
        'closed_at', 'resolved_at', 'status', 'updated_by', 'updated_at',
    ])
    TicketComment.objects.create(
        ticket=source, author=request.user, is_internal=True, is_system=True,
        body=f'[merge] Closed as duplicate of {target.ticket_number}.',
    )

    AuditLog.log(
        user=request.user, action='update', organization=source.organization,
        object_type='psa.Ticket', object_id=source.pk,
        object_repr=source.ticket_number,
        description=f'Merged {source.ticket_number} → {target.ticket_number}',
        ip_address=_client_ip(request), path=request.path,
        extra_data={'target': target.ticket_number,
                    'comments_moved': moved_comments,
                    'attachments_moved': moved_attachments},
    )
    messages.success(request,
        f'Merged {source.ticket_number} into {target.ticket_number} '
        f'({moved_comments} comment(s), {moved_attachments} attachment(s) moved).')
    return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': target.ticket_number}))


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_attach(request, ticket_number):
    """Upload a file. Enforces size, MIME allowlist, tenant-scoped storage."""
    ticket = _scoped_ticket_for_write(request, ticket_number)
    _require_ticket_perm(request, ticket, 'tickets_edit')
    files = request.FILES.getlist('file')
    detail = redirect(_attach_return_url(request, ticket))
    if not files:
        messages.error(request, 'No file selected.')
        return detail

    is_internal = (request.POST.get('is_internal') or '').lower() in ('1', 'true', 'on', 'yes')
    if is_internal and not is_msp_staff(request.user):
        is_internal = False  # customers can't file internal attachments
    note = (request.POST.get('note') or '').replace('\x00', '').strip()[:500]  # 21.1: optional photo note
    for f in files:
        # Each file is checked on its own, so one bad file in a drag-and-drop
        # batch does not stop the others (the user sees a message per refusal).
        label = (f.name or 'attachment')[:80]
        content_type, problem = upload_problem(f)
        if problem:
            labelled = len(files) > 1 or f.size > ATTACHMENT_MAX_BYTES
            messages.error(request, f'{label}: {problem}' if labelled else problem)
            continue
        attachment = store_ticket_attachment(request, ticket, f, content_type=content_type,
                                             is_internal=is_internal, note=note)
        messages.success(request, f'Attached {attachment.filename}.')
        _attach_as_step_evidence(request, ticket, attachment)
    return detail


def upload_problem(f):
    """(content type to store, '') or ('', reason) for one uploaded ticket
    file: the size limit and the attachment rules (psa.attachment_rules,
    files.upload_rules). Shared by the upload form and the offline evidence
    replay (21.1)."""
    if f.size > ATTACHMENT_MAX_BYTES:
        return '', f'file too large (max {ATTACHMENT_MAX_BYTES // (1024 * 1024)} MB).'
    return attachment_problem(f)


def safe_attachment_name(f):
    return (f.name or 'attachment').rsplit('/', 1)[-1].rsplit('\\', 1)[-1].replace('\x00', '')[:255]


def store_ticket_attachment(request, ticket, f, *, content_type, is_internal, captured_at=None, client_id='',
                            note='', audit_extra=None):
    """Save one checked file on `ticket` and audit it (the caller checked
    access and ran upload_problem())."""
    safe_name = safe_attachment_name(f)
    attachment = TicketAttachment.objects.create(
        ticket=ticket, uploaded_by=request.user, file=f,
        filename=safe_name, content_type=content_type, size_bytes=f.size,
        is_internal=is_internal, captured_at=captured_at, client_id=client_id, note=note,
    )
    AuditLog.log(
        user=request.user, action='create', organization=ticket.organization,
        object_type='psa.TicketAttachment', object_id=attachment.pk,
        object_repr=safe_name,
        description=f'Attached {safe_name} ({f.size} bytes) to {ticket.ticket_number}',
        ip_address=_client_ip(request), path=request.path,
        extra_data={'is_internal': is_internal, 'mime': content_type, 'size': f.size, **(audit_extra or {})},
    )
    return attachment


def _attach_return_url(request, ticket):
    """Where the upload returns: the ticket, or (115.9 visit sheet) a local
    path the form names in `next` — same host only, never another site."""
    from django.utils.http import url_has_allowed_host_and_scheme
    nxt = (request.POST.get('next') or '').strip()
    if nxt.startswith('/') and not nxt.startswith('//') and url_has_allowed_host_and_scheme(
            nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return nxt
    return reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number})


def _attach_as_step_evidence(request, ticket, attachment):
    """115.9: a photo taken from the visit sheet becomes the evidence of the
    checklist step named in `evidence_for` (a step of this ticket), under the
    checklist's own rules and permission."""
    try:
        item_pk = int(request.POST.get('evidence_for') or 0)
    except (TypeError, ValueError):
        return
    if not item_pk:
        return
    from service_intelligence import workflows as si_wf
    item = ticket.checklist_items.filter(pk=item_pk).first()
    if item is None or not si_wf.can_work_ticket(request.user, ticket):
        messages.error(request, 'The photo was attached to the ticket, but not linked to that step.')
        return
    try:
        si_wf.record_details(item, user=request.user, evidence_attachment=attachment, request=request)
    except si_wf.WorkflowRuleError as exc:
        messages.error(request, f'{item.label}: {exc}')


# ---------------------------------------------------------------------------
# Phase 2b — watchers + canned replies
# ---------------------------------------------------------------------------

def _notify_watchers(ticket, comment, actor):
    """
    Email each watcher (excluding the comment author) about new activity.
    Best-effort: SMTP failures are logged but don't block the request.
    Internal notes go to staff watchers only — current model has all
    watchers as authenticated staff users, so we send all of them.
    """
    try:
        from core.models import SystemSetting
        from django.core.mail import send_mail, get_connection
    except Exception:
        return 0

    settings = SystemSetting.get_settings()
    if not settings.smtp_enabled or not settings.smtp_host:
        return 0

    # Re-checked at send time: a watcher whose access was revoked, or a
    # customer user watching the ticket, never receives an internal note (or
    # anything the ticket pages would no longer show them).
    from ..visibility import user_can_see_comment
    watchers = TicketWatcher.objects.filter(ticket=ticket).exclude(user=actor).select_related('user')
    recipients = [w.user.email for w in watchers
                  if w.user.email and user_can_see_comment(w.user, ticket, comment)]
    if not recipients:
        return 0

    # EncryptedTextField: the attribute is already the plaintext.
    smtp_password = settings.smtp_password or ''

    try:
        connection = get_connection(
            backend='django.core.mail.backends.smtp.EmailBackend',
            host=settings.smtp_host, port=settings.smtp_port,
            username=settings.smtp_username, password=smtp_password,
            use_tls=settings.smtp_use_tls, use_ssl=settings.smtp_use_ssl,
            timeout=15,
        )
    except Exception:
        return 0

    from_email = (
        f'{settings.smtp_from_name} <{settings.smtp_from_email}>'
        if settings.smtp_from_email else settings.smtp_username
    )
    site_url = (settings.site_url or '').rstrip('/')
    brand = settings.custom_company_name or settings.site_name or 'Clientst0r'
    detail_url = f'{site_url}/psa/t/{ticket.ticket_number}/'
    flag = ' [INTERNAL NOTE]' if comment.is_internal else ''
    subject = f'[{brand}] {ticket.ticket_number}: {ticket.subject}{flag}'
    body = (
        f'{actor.username} added a {"internal note" if comment.is_internal else "reply"} '
        f'to {ticket.ticket_number} ({ticket.organization.name}):\n\n'
        f'{comment.body[:2000]}\n\n'
        f'View ticket: {detail_url}\n'
    )

    sent = 0
    for email in recipients:
        try:
            send_mail(subject=subject, message=body, from_email=from_email,
                      recipient_list=[email], connection=connection, fail_silently=False)
            sent += 1
        except Exception:
            continue
    return sent


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_watch_toggle(request, ticket_number):
    """Subscribe / unsubscribe the current user from ticket activity."""
    ticket = _scoped_ticket_for_write(request, ticket_number)
    existing = TicketWatcher.objects.filter(ticket=ticket, user=request.user).first()
    if existing:
        existing.delete()
        messages.success(request, 'Unwatched. You will no longer receive emails for activity on this ticket.')
        action_label = 'unwatch'
    else:
        TicketWatcher.objects.create(ticket=ticket, user=request.user)
        messages.success(request, 'Watching. You will receive emails for new activity on this ticket.')
        action_label = 'watch'
    AuditLog.log(
        user=request.user, action='update',
        organization=ticket.organization,
        object_type='psa.TicketWatcher',
        object_id=ticket.pk, object_repr=ticket.ticket_number,
        description=f'{request.user.username} {action_label}ed {ticket.ticket_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_cc_update(request, ticket_number):
    """Set who is copied on this ticket's e-mailed replies (v3.17.654).
    Technicians only. POST: cc (comma / space separated addresses)."""
    from ..ticket_secure import parse_addresses
    _staff_or_403(request)
    ticket = _scoped_ticket_for_write(request, ticket_number)
    _require_ticket_perm(request, ticket, 'tickets_edit')
    detail_url = reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number})
    valid, invalid = parse_addresses(request.POST.get('cc') or '')
    if invalid:
        messages.error(request, f'Not saved — these are not valid addresses: {", ".join(invalid)}.')
        return redirect(detail_url + '#ticketCc')
    requester = (ticket.requester_email or '').lower()
    valid = [a for a in valid if a != requester]
    before = list(ticket.cc_emails or [])
    ticket.cc_emails = valid
    ticket.save(update_fields=['cc_emails'])
    AuditLog.log(
        user=request.user, action='update', organization=ticket.organization,
        object_type='psa.Ticket', object_id=ticket.pk, object_repr=ticket.ticket_number,
        description=f'Cc on {ticket.ticket_number} set to {", ".join(valid) or "nobody"}',
        ip_address=_client_ip(request), path=request.path,
        extra_data={'event': 'ticket_cc_update', 'before': before, 'after': valid},
    )
    messages.success(request, 'Cc list saved.' if valid else 'Nobody is copied on this ticket now.')
    return redirect(detail_url + '#ticketCc')
