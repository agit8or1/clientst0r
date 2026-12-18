"""Customer responses: CSAT answers and secure message replies."""
# Moved verbatim from psa/views.py (roadmap 153.70); every name stays importable from psa.views.
from django.views.decorators.http import require_http_methods
from core.public_throttle import throttled, limited
from django.shortcuts import render, get_object_or_404
from django.http import Http404
from django.utils import timezone
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from ..feature_flags import require_psa_enabled
from ..visibility import is_msp_staff
from audit.models import AuditLog
from ._common import _client_ip, _scoped_ticket_for_write


# ---------------------------------------------------------------------------
# Phase 12 v1 (v3.17.231) — Public CSAT response endpoint
# ---------------------------------------------------------------------------

@require_http_methods(['GET', 'POST'])
@throttled('psa.csat', '30/m', token_rate='30/h')
def csat_respond(request, token):
    """
    Public, token-authenticated CSAT response form. The token is the
    sole auth — recipient doesn't need an account. The latest answer counts:
    the page says when an answer already exists and that submitting again
    changes it. Changes are limited per survey (SR-12) and each change is
    counted on the survey.
    """
    from ..models import TicketCSATSurvey
    # Submissions get a tighter limit than page views (the decorator's),
    # checked before the token lookup so a 429 never reveals a valid token.
    if request.method == 'POST' and limited(request, 'psa.csat_submit', '10/m', token, '10/h'):
        from core.public_throttle import too_many_response
        return too_many_response()
    survey = TicketCSATSurvey.lookup(token)
    if survey is None:
        raise Http404('No survey here')

    if request.method == 'POST':
        try:
            rating = int(request.POST.get('rating') or 0)
        except (TypeError, ValueError):
            rating = 0
        if rating < 1 or rating > 5:
            messages.error(request, 'Pick a rating from 1 to 5.')
            return render(request, 'psa/csat_respond.html', {'survey': survey})
        comment = (request.POST.get('comment') or '').strip()[:2000]
        if survey.responded_at and limited(request, 'psa.csat_change', '5/h', token, '5/d'):
            messages.error(request, 'This answer has been changed several times already. Try again later.')
            return render(request, 'psa/csat_respond.html', {'survey': survey}, status=429)
        survey.rating = rating
        survey.comment = comment
        survey.responded_at = timezone.now()
        survey.responded_ip = _client_ip(request)
        survey.save(update_fields=['rating', 'comment', 'responded_at',
                                    'responded_ip'])
        return render(request, 'psa/csat_thanks.html', {'survey': survey})

    return render(request, 'psa/csat_respond.html', {'survey': survey})


# ---------------------------------------------------------------------------
# Phase 12 — two-way secure messages (requester replies)
# ---------------------------------------------------------------------------

@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def secure_reply_reveal(request, ticket_number, pk):
    """Show one secure reply to a technician. POST-only, audit-logged, not cached."""
    from ..models import TicketSecureReply
    if not is_msp_staff(request.user) and not request.user.is_superuser:
        raise Http404
    ticket = _scoped_ticket_for_write(request, ticket_number)
    reply = get_object_or_404(TicketSecureReply, pk=pk, ticket=ticket)
    content = None
    if reply.state in ('unread', 'read'):
        content = reply.get_body()
        now = timezone.now()
        fields = ['view_count']
        reply.view_count += 1
        if not reply.first_viewed_at:
            reply.first_viewed_at, reply.first_viewed_by = now, request.user
            fields += ['first_viewed_at', 'first_viewed_by']
        reply.save(update_fields=fields)
        AuditLog.log(
            user=request.user, action='read', organization=ticket.organization,
            object_type='psa.TicketSecureReply', object_id=reply.pk,
            object_repr=f'secure reply on {ticket.ticket_number}',
            description=f'Revealed a secure reply on {ticket.ticket_number}',
            ip_address=_client_ip(request), path=request.path,
            extra_data={'event': 'ticket_secure_reply_reveal', 'view': reply.view_count},
        )
    response = render(request, 'psa/secure_reply_reveal.html',
                      {'ticket': ticket, 'reply': reply, 'content': content})
    response['Cache-Control'] = 'no-store'
    return response


@require_http_methods(['POST'])
def secure_reply_submit(request, token):
    """The requester answers a secure message from its opened page.

    No login: the reply token is signed, handed out only when the message is
    opened, bound to that message's link and short-lived."""
    from django_ratelimit.core import is_ratelimited
    from ..models import TicketSecureReply
    from ..ticket_secure import MAX_SECURE_LENGTH, comment_for_note, create_secure_reply, note_for_reply_token, replies_left
    if is_ratelimited(request, group='psa.secure_reply', key='ip', rate='20/h', increment=True):
        return render(request, 'psa/secure_reply_sent.html', {'error': 'Too many replies from here. Try again later.'},
                      status=429)
    note = note_for_reply_token(token)
    comment = comment_for_note(note) if note else None
    if comment is None:
        return render(request, 'psa/secure_reply_sent.html',
                      {'error': 'This reply link is no longer valid. Reply to the e-mail, or ask for a new secure message.'},
                      status=410)
    text = (request.POST.get('reply') or '').strip()
    if not text or len(text) > MAX_SECURE_LENGTH:
        return render(request, 'psa/secure_reply_sent.html',
                      {'error': f'A secure reply must be between 1 and {MAX_SECURE_LENGTH} characters.'}, status=400)
    if not replies_left(note):
        return render(request, 'psa/secure_reply_sent.html',
                      {'error': 'No more secure replies can be sent to this message.'}, status=410)
    ticket = comment.ticket
    create_secure_reply(ticket=ticket, text=text, via=TicketSecureReply.VIA_LINK,
                        author=request.user, author_email=ticket.requester_email, in_reply_to=note,
                        ip_address=_client_ip(request), path=request.path)
    return render(request, 'psa/secure_reply_sent.html', {'ticket_number': ticket.ticket_number})
