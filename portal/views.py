"""
Customer portal views.

Hard rules:
  * Tickets visible: organization belongs to the user via Membership AND
    visibility != 'staff' AND client_can_view=True (when staff visibility flag).
    Internal-only comments and attachments are filtered out at queryset time.
  * Per-client opt-in: ClientPSASettings.portal_enabled must be True for
    the user's organization.
  * No staff/MSP nav, no internal-staff routes — the portal_base.html
    template provides a stripped layout.
"""
from __future__ import annotations

import logging

from django.contrib import messages
from django.db.models import Q
from django.core.exceptions import PermissionDenied
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from core.safe_redirect import redirect_to_current_path, safe_redirect
from django.utils import timezone
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit

from accounts.models import Membership
from audit.models import AuditLog
from psa import ticket_secure as _secure
from psa.feature_flags import is_psa_enabled, is_psa_enabled_for_client
from psa.models import (
    Queue, Ticket, TicketComment, TicketPriority, TicketStatus, TicketType,
)
from core.client_ip import get_client_ip

logger = logging.getLogger(__name__)


PORTAL_ORG_SESSION_KEY = 'portal_org_id'


# Customer-role permissions the portal enforces, server-side, on every view
# that uses them. Each is an explicit grant (accounts.portal_access): a role
# template that ticks it, a customer add-on role, or the simple Owner / Admin
# role (Editor: organization's tickets, create and reply; Read-Only: none). Read with a default
# of False: a role that does not define a flag does not grant it.
PORTAL_TICKETS_CREATE = 'portal_tickets_create'      # file tickets / service requests
PORTAL_TICKETS_REPLY = 'portal_tickets_reply'        # reply, secure reply, escalate, vote
PORTAL_APPROVE_REQUESTS = 'portal_approve_requests'  # decide generic client approvals
PORTAL_AGREEMENTS_VIEW_ORG = 'portal_agreements_view_org'  # coworkers' signatures / evidence


def portal_perm(request, flag):
    """Whether the active portal membership's role allows `flag`."""
    from psa.visibility import membership_flag
    return membership_flag(getattr(request, 'portal_membership', None), flag, False)


def require_portal_perm(request, flag):
    if not portal_perm(request, flag):
        raise PermissionDenied("Your portal role doesn't allow this.")


def portal_tickets(request):
    """Tickets the portal user may see at the active customer: shared with
    the client, and either the whole organization's or only their own,
    depending on the role (psa.visibility.customer_ticket_q)."""
    from psa.visibility import customer_ticket_q
    from .locations import restrict_tickets
    qs = Ticket.objects.filter(customer_ticket_q(request.user, [request.portal_membership]))
    # 77.3: a member limited to some locations sees those locations' tickets only.
    return restrict_tickets(qs, request.portal_membership)


def _portal_memberships(user):
    """Active memberships of `user` in portal-enabled customers, in a
    stable order (customer name, then membership id)."""
    if not user.is_authenticated:
        return []
    qs = (Membership.objects
          .filter(user=user, is_active=True,
                  organization__psa_settings__portal_enabled=True)
          .select_related('organization')
          .order_by('organization__name', 'pk'))
    return list(qs)


def _portal_membership(request):
    """Return the active Membership for the request's user OR None.
    Restricted to users with at least one active membership in an org
    that has portal_enabled=True. Superusers are NOT auto-granted —
    the portal is for clients, period.

    Users who belong to several portal-enabled customers pick one with
    the customer switcher; the choice lives in the session and is
    re-checked against their memberships on every request.
    """
    memberships = _portal_memberships(request.user)
    request.portal_memberships = memberships
    if not memberships:
        return None
    chosen = None
    try:
        chosen = int(request.session.get(PORTAL_ORG_SESSION_KEY) or 0)
    except (TypeError, ValueError, AttributeError):
        chosen = None
    for m in memberships:
        if m.organization_id == chosen:
            return m
    return memberships[0]


def portal_required(view_func):
    """Decorator: 404 if PSA is off globally OR the user has no portal-enabled org."""
    from functools import wraps

    @wraps(view_func)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            from django.contrib.auth.views import redirect_to_login
            from django.urls import reverse
            return redirect_to_login(request.get_full_path(), reverse('portal_auth:login'))
        if not is_psa_enabled():
            raise Http404('Portal is unavailable')
        m = _portal_membership(request)
        if m is None:
            raise Http404('Portal is not enabled for your account')
        request.portal_membership = m
        # The customer's PSA opt-out (or an external PSA) switches off the
        # ticket + request features; KB, vault and status stay available.
        request.portal_psa_enabled = is_psa_enabled_for_client(m.organization)
        response = view_func(request, *args, **kwargs)
        # 77.10: every request of a co-managed IT user is audited.
        from .comanaged import audit_request
        audit_request(request, response)
        return response

    return wrapped


def portal_psa_required(view_func):
    """portal_required + 404 when PSA is disabled for the active customer."""
    from functools import wraps

    @wraps(view_func)
    @portal_required
    def wrapped(request, *args, **kwargs):
        if not request.portal_psa_enabled:
            raise Http404('Support tickets are not enabled for your organization')
        return view_func(request, *args, **kwargs)

    return wrapped


@portal_required
@require_http_methods(['POST'])
def switch_customer(request):
    """Switch the active customer for a user with several portal memberships.
    Only customers the user is an active member of (with the portal on)
    can be selected; anything else is a 404."""
    try:
        org_id = int(request.POST.get('organization_id') or 0)
    except (TypeError, ValueError):
        raise Http404()
    target = next((m for m in request.portal_memberships
                   if m.organization_id == org_id), None)
    if target is None:
        raise Http404()
    request.session[PORTAL_ORG_SESSION_KEY] = org_id
    messages.success(request, f'Now viewing {target.organization.name}.')
    return redirect('portal:ticket_list')


def portal_kb_queryset(organization):
    """KB articles a portal user of `organization` may read: client-visible,
    published, not archived, not a pending draft; this customer's own, or
    global ones whose audience includes it (every customer, or shared with it
    directly or through a customer group -- v3.17.711)."""
    from django.db.models import Q
    from docs.models import Document, kb_audience_q
    ids = Document.objects.published().filter(
        is_client_visible=True, is_template=False,
    ).filter(
        kb_audience_q(organization) | Q(organization=organization, is_global=False)
    ).values('pk')
    # The group join can repeat rows; select by id so callers can keep
    # ordering / annotating / slicing without .distinct() surprises.
    return Document.objects.filter(pk__in=ids)


def _portal_feature_enabled(name) -> bool:
    """v3.17.243: lookup a Phase 12 portal feature flag on SystemSetting."""
    try:
        from core.models import SystemSetting
        return bool(getattr(SystemSetting.get_settings(), name, False))
    except Exception:
        return False


def _active_announcements(request, organization):
    """v3.17.232: announcements visible to the requester for this org.
    Filters out session-dismissed IDs so each portal user only sees
    each dismissable banner once (until they clear their session).
    Returns an empty list when `psa_portal_announcements_enabled` is off
    (v3.17.243 feature toggle).
    """
    if not _portal_feature_enabled('psa_portal_announcements_enabled'):
        return []
    from .models import PortalAnnouncement
    dismissed = set(request.session.get('portal_dismissed_announcements') or [])
    return [
        a for a in PortalAnnouncement.active_for_org(organization)
        if a.pk not in dismissed
    ]


@portal_required
def ticket_list(request):
    """Tickets owned by the user's portal organization, client-visible only."""
    m = request.portal_membership
    if not request.portal_psa_enabled:
        # Portal home for a customer whose PSA is switched off: tickets are
        # unavailable, the knowledge base is not.
        return redirect('portal:kb_list')
    qs = portal_tickets(request).select_related(
        'status', 'priority', 'queue', 'ticket_type',
    )
    status = request.GET.get('status')
    if status == 'open':
        qs = qs.filter(status__is_terminal=False)
    elif status == 'closed':
        qs = qs.filter(status__is_terminal=True)
    from .progress import progress_for_tickets
    tickets = list(qs.order_by('-created_at')[:200])
    progress = progress_for_tickets(tickets)
    for t in tickets:
        t.portal_progress = progress.get(t.pk)
    return render(request, 'portal/ticket_list.html', {
        'tickets': tickets,
        'status_filter': status or '',
        'organization': m.organization,
        'announcements': _active_announcements(request, m.organization),
        'schedule': _today_schedule(request, status),
    })


def _today_schedule(request, status_filter):
    """Phase 152.9: today's appointments, onsite visits and planned
    maintenance for the active customer (portal.schedule: only what the
    portal shows this user). ?sched=mine|all picks whose tickets, offered
    only to a role that sees the organization's tickets."""
    from urllib.parse import urlencode
    from django.urls import reverse
    from . import schedule as ps
    m = request.portal_membership
    scope, offered = ps.pick_scope([m], request.GET.get('sched'))
    w = ps.build(request.user, [m], portal_tickets(request), scope=scope, offered=offered,
                 ticket_url=lambda number: reverse('portal:ticket_detail', args=[number]),
                 maintenance_orgs=[m.organization], maintenance_url=reverse('portal:status'),
                 limit=ps.MAX_ROWS)
    for s in w['scopes']:
        q = {'sched': s['key']}
        if status_filter:
            q['status'] = status_filter
        s['href'] = '?' + urlencode(q)
    return w


@portal_required
@require_http_methods(['POST'])
def announcement_dismiss(request, pk):
    """v3.17.232: portal user dismisses an announcement for the rest of
    the session. Only works on `is_dismissable=True` announcements; the
    flag is enforced server-side in case the client lies.
    """
    if not _portal_feature_enabled('psa_portal_announcements_enabled'):
        raise Http404('Announcements are not enabled')
    from .models import PortalAnnouncement
    m = request.portal_membership
    try:
        ann = PortalAnnouncement.objects.get(pk=pk, organization=m.organization)
    except PortalAnnouncement.DoesNotExist:
        return JsonResponse({'error': 'not found'}, status=404)
    if not ann.is_dismissable:
        return JsonResponse({'error': 'not dismissable'}, status=400)
    dismissed = list(request.session.get('portal_dismissed_announcements') or [])
    if pk not in dismissed:
        dismissed.append(pk)
        request.session['portal_dismissed_announcements'] = dismissed
        request.session.modified = True
    return JsonResponse({'ok': True})


def _office_actions(user, attachments):
    # Open in the Office editor (portal/office_views.py); never breaks the page.
    try:
        from .office_views import editor_actions
        actions = editor_actions(user, attachments)
    except Exception:
        logger.exception('portal: Office editor actions unavailable')
        actions = {}
    for a in attachments:
        a.office_action = actions.get(a.pk, '')
    return actions


@portal_psa_required
def ticket_detail(request, ticket_number):
    from psa.models import TicketVote
    m = request.portal_membership
    ticket = get_object_or_404(
        portal_tickets(request),
        ticket_number=ticket_number,
    )
    # Customer rule, whoever is asking (a staff account can hold a portal
    # membership): no internal comments, no internal attachments, no
    # attachments of internal comments. build_conversation re-applies it.
    raw_comments = list(
        ticket.comments.filter(is_internal=False)
            .select_related('author', 'author__profile').order_by('created_at')
    )
    # v3.17.237: build a top-level + replies tree so the template can
    # render indented threads. Replies whose parent is internal/missing
    # collapse to top-level.
    by_id = {c.id: c for c in raw_comments}
    threads = []
    for c in raw_comments:
        c.replies_in_thread = []
    for c in raw_comments:
        if c.parent_comment_id and c.parent_comment_id in by_id:
            by_id[c.parent_comment_id].replies_in_thread.append(c)
        else:
            threads.append(c)
    from psa.conversation import build_conversation, customer_visible_attachments
    attachments = list(customer_visible_attachments(ticket).order_by('-created_at'))
    voting_enabled = _portal_feature_enabled('psa_portal_voting_enabled')
    vote_count = TicketVote.objects.filter(ticket=ticket).count() if voting_enabled else 0
    user_voted = (TicketVote.objects.filter(ticket=ticket, user=request.user).exists()
                  if voting_enabled else False)
    escalation_enabled = _portal_feature_enabled('psa_portal_escalation_enabled')
    # Guided service requests: plain-language progress + what's waiting on
    # the customer.
    from .progress import (
        P as _Phrase, _progress_dict, pending_client_approvals, phrase_code,
        question_waiting,
    )
    from .request_views import service_request_context
    pending_approvals = pending_client_approvals(ticket)
    progress = _progress_dict(phrase_code(
        ticket, has_pending_approval=bool(pending_approvals)))
    waiting_question = (question_waiting(ticket, raw_comments)
                        if progress['code'] == _Phrase.PHRASE_WAITING_ON_CUSTOMER
                        else None)
    approvals_enabled = _portal_feature_enabled('psa_portal_customer_approvals_enabled')
    for a in pending_approvals:
        a.can_decide = (approvals_enabled and a.status == 'pending'
                        and can_decide_client_approval(a, m, request.user))
    service_request = service_request_context(ticket, m, request.user)
    conversation = build_conversation(
        ticket, raw_comments, attachments=attachments, include_internal=False,
        # A guided request shows its answers instead of the generated text.
        include_opening=not service_request,
    )
    return render(request, 'portal/ticket_detail.html', {
        'conversation': conversation,
        'reply_open': (not (ticket.status_id and ticket.status.is_terminal)
                       and portal_perm(request, PORTAL_TICKETS_REPLY)),
        'can_reply': portal_perm(request, PORTAL_TICKETS_REPLY),
        'progress': progress,
        'pending_approvals': pending_approvals,
        'waiting_question': waiting_question,
        'service_request': service_request,
        'ticket': ticket,
        'threads': threads,
        'attachments': attachments,
        'office_actions': _office_actions(request.user, attachments),
        'organization': m.organization,
        'vote_count': vote_count,
        'user_voted': user_voted,
        'voting_enabled': voting_enabled,
        'escalation_enabled': escalation_enabled and portal_perm(request, PORTAL_TICKETS_REPLY),
        # Phase 12: the customer's own secure replies (metadata only).
        'secure_replies': ticket.secure_replies.filter(author=request.user),
        'secure_max_length': _secure.MAX_SECURE_LENGTH,
        'secure_retention_days': _secure.SECURE_REPLY_RETENTION_HOURS // 24,
    })


@portal_psa_required
@require_http_methods(['POST'])
@ratelimit(key='user', rate='30/h', method='POST', block=False)
def secure_reply(request, ticket_number):
    """Phase 12: the customer sends a secure (encrypted, never e-mailed)
    reply on their ticket."""
    from psa.models import TicketSecureReply
    ticket = get_object_or_404(
        portal_tickets(request),
        ticket_number=ticket_number,
    )
    require_portal_perm(request, PORTAL_TICKETS_REPLY)
    back = redirect('portal:ticket_detail', ticket_number=ticket_number)
    if getattr(request, 'limited', False):
        messages.error(request, 'Too many secure replies. Try again later.')
        return back
    if ticket.status_id and ticket.status.is_terminal:
        messages.error(request, 'This ticket is closed.')
        return back
    text = (request.POST.get('reply') or '').strip()
    if not text or len(text) > _secure.MAX_SECURE_LENGTH:
        messages.error(request, f'A secure reply must be between 1 and {_secure.MAX_SECURE_LENGTH} characters.')
        return back
    _secure.create_secure_reply(
        ticket=ticket, text=text, via=TicketSecureReply.VIA_PORTAL, author=request.user,
        author_email=request.user.email or '', ip_address=get_client_ip(request), path=request.path)
    messages.success(request, 'Secure reply sent. Only the support team can open it.')
    return back


@portal_psa_required
@require_http_methods(['POST'])
def ticket_escalate(request, ticket_number):
    """
    Phase 12 v6 (v3.17.236): portal user escalates a ticket. Sets
    escalated_at/by/reason + posts a public TicketComment so the staff
    timeline shows the escalation in order.
    Idempotent — a second post just updates the reason.
    """
    if not _portal_feature_enabled('psa_portal_escalation_enabled'):
        raise Http404('Customer escalation is not enabled')
    ticket = get_object_or_404(
        portal_tickets(request),
        ticket_number=ticket_number,
    )
    require_portal_perm(request, PORTAL_TICKETS_REPLY)
    reason = (request.POST.get('reason') or '').strip()[:500]
    if not reason:
        messages.error(request, 'Please describe why this needs urgent attention.')
        return redirect('portal:ticket_detail', ticket_number=ticket_number)
    was_escalated = ticket.escalated_at is not None
    ticket.escalated_at = timezone.now()
    ticket.escalated_by = request.user
    ticket.escalation_reason = reason
    ticket.save(update_fields=['escalated_at', 'escalated_by',
                                'escalation_reason', 'updated_at'])
    TicketComment.objects.create(
        ticket=ticket, author=request.user,
        body=f'[Escalated by client] {reason}',
        is_internal=False, source='portal',
        author_name=request.user.get_full_name() or request.user.username,
        author_email=request.user.email or '',
    )
    if was_escalated:
        messages.info(request, 'Escalation reason updated.')
    else:
        messages.success(request, 'Ticket escalated. The team has been notified.')
    return redirect('portal:ticket_detail', ticket_number=ticket_number)


@portal_psa_required
@require_http_methods(['POST'])
def ticket_vote(request, ticket_number):
    """v3.17.235: toggle a portal user's "I care about this too" vote."""
    if not _portal_feature_enabled('psa_portal_voting_enabled'):
        raise Http404('Ticket voting is not enabled')
    from psa.models import TicketVote
    ticket = get_object_or_404(
        portal_tickets(request),
        ticket_number=ticket_number,
    )
    require_portal_perm(request, PORTAL_TICKETS_REPLY)
    existing = TicketVote.objects.filter(ticket=ticket, user=request.user).first()
    if existing:
        existing.delete()
        voted = False
    else:
        TicketVote.objects.create(ticket=ticket, user=request.user)
        voted = True
    count = TicketVote.objects.filter(ticket=ticket).count()
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'voted': voted, 'count': count})
    return redirect('portal:ticket_detail', ticket_number=ticket_number)


@portal_psa_required
@require_http_methods(['POST'])
def post_reply(request, ticket_number):
    ticket = get_object_or_404(
        portal_tickets(request),
        ticket_number=ticket_number,
    )
    require_portal_perm(request, PORTAL_TICKETS_REPLY)
    body = (request.POST.get('body') or '').strip()
    if not body:
        messages.error(request, 'Reply cannot be empty.')
        return redirect('portal:ticket_detail', ticket_number=ticket_number)
    if len(body) > 50000:
        body = body[:50000]

    # v3.17.237: threaded reply support. parent_id must reference a
    # comment on the same ticket; missing/invalid → fall back to a
    # top-level reply.
    parent = None
    parent_id = request.POST.get('parent_id')
    if parent_id:
        try:
            parent = TicketComment.objects.get(pk=int(parent_id), ticket=ticket,
                                                is_internal=False)
        except (TicketComment.DoesNotExist, ValueError, TypeError):
            parent = None

    TicketComment.objects.create(
        ticket=ticket, author=request.user, body=body,
        is_internal=False, source='portal',
        author_name=request.user.get_full_name() or request.user.username,
        author_email=request.user.email or '',
        parent_comment=parent,
    )
    # Same bookkeeping as an inbound customer email (psa/my_work.py): stamp
    # the reply and take the ticket out of any waiting-on-client status.
    from psa.my_work import record_customer_reply
    record_customer_reply(ticket, via='portal')
    messages.success(request, 'Reply added.')
    return redirect('portal:ticket_detail', ticket_number=ticket_number)


class _GeneralFiles:
    """request.FILES seen through the request-form file rules: the general
    form's `attachments` input is read as field `f_attachments`."""

    def __init__(self, files):
        self._files = files

    def getlist(self, name):
        return self._files.getlist('attachments') if name == 'f_attachments' else []


@portal_psa_required
@require_http_methods(['GET', 'POST'])
def ticket_create(request):
    """Client-side ticket submission."""
    m = request.portal_membership
    require_portal_perm(request, PORTAL_TICKETS_CREATE)
    from psa.ticket_site import SOURCE_PORTAL, portal_default_site, portal_sites_for
    sites = list(portal_sites_for(m.organization)[:200])

    if request.method == 'GET' and request.GET.get('form') != 'general':
        # "What do you need help with?" — the request-type picker, when this
        # customer has any request types; otherwise straight to the form.
        from .request_views import picker_context
        picker = picker_context(m)
        if picker['has_request_types']:
            return render(request, 'portal/request_catalog.html', {
                'organization': m.organization, **picker})

    if request.method == 'POST':
        subject = (request.POST.get('subject') or '').strip()[:300]
        description = (request.POST.get('description') or '').strip()[:50000]
        if not subject:
            messages.error(request, 'Subject is required.')
            return safe_redirect(request, request.path + '?form=general')
        # Site: one of this customer's own active sites, or none (then the
        # usual intake rules in psa.ticket_site fill it when they can).
        raw_site = (request.POST.get('site') or '').strip()
        site = None
        if raw_site:
            site = next((loc for loc in sites if str(loc.pk) == raw_site), None)
            if site is None:
                messages.error(request, 'Pick one of your organization\'s sites.')
                return safe_redirect(request, request.path + '?form=general')

        # Use the client's default queue/priority/type — fall back to any.
        queue = Queue.objects.filter(is_active=True).first()
        priority = TicketPriority.objects.order_by('sort_order').first()
        ticket_type = TicketType.objects.filter(is_active=True).first()
        new_status = TicketStatus.objects.filter(slug='new').first()
        if not (queue and priority and ticket_type and new_status):
            messages.error(request, 'PSA is not configured. Contact support.')
            return redirect('portal:ticket_list')

        # Optional attachments, under the same rules as request-form files.
        from psa.service_requests import _clean_files
        uploads, upload_error = _clean_files(
            {'key': 'attachments', 'label': 'Attachments', 'max_files': 5},
            _GeneralFiles(request.FILES))
        if upload_error:
            messages.error(request, upload_error)
            return safe_redirect(request, request.path + '?form=general')

        ticket = Ticket.objects.create(
            organization=m.organization,
            subject=subject, description=description,
            queue=queue, priority=priority, ticket_type=ticket_type,
            status=new_status, source='portal',
            visibility='client', client_can_view=True,
            requester_name=request.user.get_full_name() or request.user.username,
            requester_email=request.user.email or '',
            created_by=request.user,
            site=site, site_source=SOURCE_PORTAL if site else '',
        )
        if uploads:
            from psa.service_requests import _save_attachments
            _save_attachments(ticket, request.user,
                              [{'key': 'attachments', 'type': 'file'}], {'attachments': uploads})
        AuditLog.log(
            user=request.user, action='create',
            organization=m.organization,
            object_type='psa.Ticket', object_id=ticket.pk,
            object_repr=ticket.ticket_number,
            description=f'Portal ticket {ticket.ticket_number}: {subject}',
            path=request.path,
        )
        messages.success(request, f'Ticket {ticket.ticket_number} created.')
        return redirect('portal:ticket_detail', ticket_number=ticket.ticket_number)

    default_site = portal_default_site(m.organization, request.user) if sites else None
    return render(request, 'portal/ticket_create.html', {
        'organization': m.organization,
        'sites': sites,
        'default_site_id': default_site.pk if default_site else None,
    })


# ---------------------------------------------------------------------------
# Customer-facing quote signing — opaque token URL, no portal login required
# ---------------------------------------------------------------------------


from django.views.decorators.http import require_http_methods


def _client_ip_qs(request):
    from core.client_ip import get_client_ip
    return get_client_ip(request)


def _quote_revision_refusal(quote):
    """103.5 / 103.6: a replaced revision, a quote signed through its
    agreement document, or one whose internal approval is missing."""
    from psa.quote_options import send_refusal
    if quote.status == 'superseded' or quote.frozen_content_hash:
        return 'This quote was replaced by a newer revision. Please use the latest link we sent you.'
    if quote.signing_document_id:
        return 'This quote is signed through the agreement we sent to each signer by e-mail.'
    if send_refusal(quote):
        return 'This quote is still being reviewed by our team. Please try again later.'
    return ''


def _quote_sign_refusal(quote):
    """Why this quote can't be signed now, or ''.

    The signing link exists from the moment a quote is saved, so it alone
    must not let a customer accept a quote the provider has expired or one
    still waiting on (or refused at) its internal approval chain
    (Quote.send_for_approval) — e.g. a discount nobody has approved yet."""
    from psa.models import PSAApproval
    if quote.status == 'expired' or (
            quote.valid_until and quote.valid_until < timezone.localdate()):
        return 'This quote has expired. Please ask us for an updated quote.'
    why = _quote_revision_refusal(quote)
    if why:
        return why
    chain = PSAApproval.objects.filter(object_type='psa.Quote', object_id=quote.pk)
    if chain.exclude(status__in=['approved', 'denied', 'cancelled']).exists():
        return 'This quote is still being reviewed by our team. Please try again later.'
    last = chain.exclude(status='cancelled').order_by('-pk').first()
    if last is not None and last.status == 'denied':
        return 'This quote is not available for signing. Please contact us.'
    return ''


def _quote_for_token(token):
    """(quote, recipient link or None) for a sign-page token: the quote's
    shared link, or a live per-recipient link (psa.QuoteRecipientLink).
    (None, None) when neither matches."""
    from psa.models import Quote, QuoteRecipientLink
    quote = Quote.lookup_by_customer_token(token).select_related('client_org', 'organization').first()
    if quote is not None:
        return quote, None
    link = QuoteRecipientLink.resolve(token)
    if link is None:
        return None, None
    quote = Quote.objects.select_related('client_org', 'organization').filter(pk=link.quote_id).first()
    return (quote, link) if quote is not None else (None, None)


@require_http_methods(['GET', 'POST'])
def quote_sign(request, token):
    """
    Public sign-and-accept page. The token is on `Quote.customer_token`
    and is generated server-side; only the customer with the link can
    sign. POSTing a signature flips the quote to 'accepted', creates the
    QuoteSignature record, and runs Quote.mark_accepted (which optionally
    creates a ticket).
    """
    from psa.models import (
        Queue, Quote, QuoteSignature,
        TicketPriority, TicketStatus, TicketType,
    )
    from core.public_throttle import limited, too_many_response

    # Per visitor address and per link, before the token is looked up, so a
    # 429 says nothing about whether the token exists. Page views are allowed
    # more than signature submissions.
    if request.method == 'POST':
        over = limited(request, 'portal.quote_sign.post', '10/m', token, '10/h')
    else:
        over = limited(request, 'portal.quote_sign.view', '60/m', token, '120/h')
    if over:
        return too_many_response()

    quote, recipient_link = _quote_for_token(token)
    if quote is None:
        raise Http404

    if request.method == 'POST':
        if quote.status in ('accepted', 'rejected'):
            return render(request, 'portal/quote_sign.html', {
                'quote': quote,
                'organization': quote.client_org,
                'already': True,
            })
        if request.POST.get('action') in ('select', 'decline'):
            return _quote_sign_action(request, quote, recipient_link)

        refusal = _quote_sign_refusal(quote)
        if refusal:
            messages.error(request, refusal)
            return redirect_to_current_path(request)

        signed_by_name = (request.POST.get('signed_by_name') or '').strip()[:200]
        signed_by_email = (request.POST.get('signed_by_email') or '').strip()[:254]
        signed_by_title = (request.POST.get('signed_by_title') or '').strip()[:200]
        signature_data = (request.POST.get('signature_data') or '').strip()

        if not signed_by_name or not signed_by_email or not signature_data.startswith('data:image/'):
            messages.error(request, 'Please complete the form and draw your signature.')
            return redirect_to_current_path(request)
        if len(signature_data) > 200_000:
            messages.error(request, 'Signature image is too large.')
            return redirect_to_current_path(request)

        # Bind the signature to the exact revision the customer read: the
        # page carries the content hash it was rendered from, and a quote
        # edited since then is refused rather than signed unseen.
        from django.db import transaction
        from psa.pdf import render_quote_pdf
        import hashlib
        with transaction.atomic():
            quote = Quote.objects.select_for_update().select_related('client_org', 'organization').get(pk=quote.pk)
            if QuoteSignature.objects.filter(quote=quote).exists():
                return render(request, 'portal/quote_sign.html', {
                    'quote': quote, 'organization': quote.client_org, 'already': True})
            content_json = quote.content_json()
            content_hash = hashlib.sha256(content_json).hexdigest()
            if (request.POST.get('content_hash') or '') != content_hash:
                messages.error(request, 'This quote changed while you were reading it. '
                                        'Please review it again before signing.')
                return redirect_to_current_path(request)
            try:
                pdf = render_quote_pdf(quote)
            except Exception:  # noqa: BLE001 — content.json is the evidence; the PDF is a convenience
                pdf = None
            QuoteSignature.objects.create(
                quote=quote,
                signed_by_name=signed_by_name,
                signed_by_email=signed_by_email,
                signed_by_title=signed_by_title,
                signature_data=signature_data,
                ip_address=_client_ip_qs(request),
                user_agent=(request.META.get('HTTP_USER_AGENT') or '')[:400],
                content_hash=content_hash,
                content_json=content_json.decode('utf-8'),
                recipient_link=recipient_link,
                pdf=pdf,
                pdf_hash=hashlib.sha256(pdf).hexdigest() if pdf else '',
            )

        # Flip status + optionally create ticket
        queue = Queue.objects.filter(is_active=True).first()
        priority = TicketPriority.objects.order_by('sort_order').first()
        ttype = TicketType.objects.filter(is_active=True).first()
        new_status = TicketStatus.objects.filter(slug='new').first()
        try:
            quote.mark_accepted(
                user=None, create_ticket=True,
                queue=queue, priority=priority,
                ticket_type=ttype, status=new_status,
            )
        except Exception:
            quote.status = 'accepted'
            quote.save()

        try:
            from audit.models import AuditLog
            AuditLog.log(
                user=None, action='update',
                organization=quote.organization,
                object_type='psa.Quote', object_id=quote.pk,
                object_repr=quote.quote_number,
                description=f'Quote {quote.quote_number} signed by {signed_by_name} <{signed_by_email}> from IP {_client_ip_qs(request)}',
                path=request.path,
                extra_data={'signed_by_email': signed_by_email,
                            'signed_by_name': signed_by_name,
                            'content_hash': content_hash,
                            'link_sent_to': recipient_link.email if recipient_link else ''},
            )
        except Exception:
            pass

        return render(request, 'portal/quote_sign.html', {
            'quote': quote,
            'organization': quote.client_org,
            'just_signed': True,
        })

    from psa import doc_views
    return render(request, 'portal/quote_sign.html', {
        'quote': quote,
        'organization': quote.client_org,
        'line_items': quote.line_items.all(),
        **_quote_sign_options(quote),
        'content_hash': quote.content_hash(),
        'view_nonce': doc_views.nonce('quote', quote.pk),
        'sign_token': token,
    })


def _quote_sign_options(quote) -> dict:
    """103.2 / 103.4: totals and options for the sign page; customer prices
    only, never cost or margin."""
    from psa import quote_options as _qo
    rows = _qo.lines(quote)
    return {'totals': _qo.totals(quote, rows), 'has_options': _qo.has_options(quote, rows), 'option_rows': rows,
            'can_choose': not _qo.selection_refusal(quote) and not _quote_sign_refusal(quote)}


def _quote_sign_action(request, quote, recipient_link):
    """103.4 / 103.5: the customer chooses packages and options, or declines
    with a reason, from the sign page (before signing)."""
    from psa import quote_lifecycle, quote_options
    refusal = _quote_sign_refusal(quote)
    if refusal:
        messages.error(request, refusal)
        return redirect_to_current_path(request)
    name = (request.POST.get('name') or '').strip()[:200]
    email = (request.POST.get('email') or '').strip()[:254]
    try:
        if request.POST.get('action') == 'decline':
            quote_lifecycle.decline(quote, reason=request.POST.get('reason', ''), name=name, email=email,
                                    ip=_client_ip_qs(request), recipient_link=recipient_link)
            messages.success(request, 'Thank you. We have recorded that you declined this quote.')
        else:
            who = name or (recipient_link.email if recipient_link else 'the link holder')
            quote_options.apply_selection(quote, request.POST.getlist('line'), recorded_by=f'{who} (sign page)',
                                          via='portal')
            messages.success(request, 'Your choice is saved. Review the totals, then sign below.')
    except (quote_options.SelectionError, quote_lifecycle.DeclineError) as exc:
        messages.error(request, str(exc))
    return redirect_to_current_path(request)


@require_http_methods(['POST'])
def quote_seen(request, token):
    """View beacon of the public sign page (psa.doc_views). Always 204:
    it says nothing about the token, and records a view only for a likely
    customer — never staff, scanners or a repeated page load."""
    from django.http import HttpResponse
    from core.public_throttle import limited
    from psa import doc_views
    if limited(request, 'portal.quote_seen', '30/m', token, '60/h'):
        return HttpResponse(status=204)
    if doc_views.ignore_reason(request):
        return HttpResponse(status=204)
    quote, recipient_link = _quote_for_token(token)
    if quote is not None:
        try:
            doc_views.record(quote, 'quote', request, recipient_link=recipient_link)
        except Exception:  # noqa: BLE001 — tracking never breaks the page
            logger.exception('quote view tracking failed')
    return HttpResponse(status=204)


def _public_invoice_headers(resp):
    resp['Cache-Control'] = 'no-store, private'
    resp['Referrer-Policy'] = 'no-referrer'
    resp['X-Robots-Tag'] = 'noindex, nofollow'
    return resp


@require_http_methods(['GET'])
def invoice_public(request, token):
    """An invoice opened from a no-sign-in link (psa.InvoiceViewLink, roadmap
    65.15). Read-only: the invoice, its lines and totals and a PDF link;
    no payments, no other invoices, no portal navigation of the customer."""
    from core.public_throttle import limited, too_many_response
    from psa import doc_views
    from psa.billing import presentation
    from psa.models import InvoiceViewLink
    if limited(request, 'portal.invoice_public', '60/m', token, '120/h'):
        return too_many_response()
    link = InvoiceViewLink.resolve(token)
    if link is None:
        raise Http404
    invoice = link.invoice
    resp = render(request, 'portal/invoice_public.html', {
        'invoice': invoice, 'lines': invoice.line_items.all(), 'organization': invoice.client_org,
        'present': presentation.build(invoice, detail=True), 'brand': presentation.branding(invoice),
        'link': link, 'view_token': token, 'view_nonce': doc_views.nonce('invoice', invoice.pk),
    })
    return _public_invoice_headers(resp)


@require_http_methods(['GET'])
def invoice_public_pdf(request, token):
    from django.http import HttpResponse
    from core.public_throttle import limited, too_many_response
    from psa.models import InvoiceViewLink
    from psa.pdf import render_invoice_pdf
    if limited(request, 'portal.invoice_public_pdf', '20/m', token, '60/h'):
        return too_many_response()
    link = InvoiceViewLink.resolve(token)
    if link is None:
        raise Http404
    resp = HttpResponse(render_invoice_pdf(link.invoice), content_type='application/pdf')
    resp['Content-Disposition'] = f'inline; filename="{link.invoice.invoice_number}.pdf"'
    return _public_invoice_headers(resp)


@require_http_methods(['POST'])
def invoice_public_seen(request, token):
    """View beacon of the no-sign-in invoice page. Always 204."""
    from django.http import HttpResponse
    from core.public_throttle import limited
    from psa import doc_views
    from psa.models import InvoiceViewLink
    if limited(request, 'portal.invoice_public_seen', '30/m', token, '60/h'):
        return HttpResponse(status=204)
    if doc_views.ignore_reason(request):
        return HttpResponse(status=204)
    link = InvoiceViewLink.resolve(token)
    if link is not None:
        try:
            doc_views.record(link.invoice, 'invoice', request, recipient_link=link)
        except Exception:  # noqa: BLE001 — tracking never breaks the page
            logger.exception('invoice link view tracking failed')
    return HttpResponse(status=204)


# ---------------------------------------------------------------------------
# Customer portal KB — articles staff have marked is_client_visible=True
# ---------------------------------------------------------------------------

@portal_required
def kb_list(request):
    """
    List KB articles available to the requesting client. Featured
    articles surface at the top; the rest sort by `portal_view_count`
    (v3.17.234) so popular content is easy to find.
    """
    from django.db.models import Q
    m = request.portal_membership
    q = (request.GET.get('q') or '').strip()
    qs = portal_kb_queryset(m.organization)
    if q:
        from docs.kb_visibility import client_body_matches
        qs = qs.filter(Q(title__icontains=q) | Q(pk__in=client_body_matches(qs, [q])))
        if not qs.exists():
            from docs.models import SearchQueryLog
            SearchQueryLog.record(q, result_count=0, source='portal_kb',
                                  user=request.user, organization=m.organization)
    featured = list(qs.filter(is_featured_in_portal=True)
                       .order_by('-updated_at')[:10])
    others = list(qs.filter(is_featured_in_portal=False)
                     .select_related('category__parent')
                     .order_by('-portal_view_count', '-updated_at')[:200])
    # Group the already-visible articles by category, so a category that only
    # holds articles this customer can't see never appears. A subcategory is
    # labelled with its own name only (its parent may hold nothing visible).
    from docs.kb_grouping import group_documents_by_category
    others, groups = group_documents_by_category(others, full_path=False)
    return render(request, 'portal/kb_list.html', {
        'featured': featured,
        'articles': others,
        'groups': groups,
        'query': q,
        'organization': m.organization,
    })


@portal_required
def kb_detail(request, slug):
    """Show a single KB article. Same visibility rule as kb_list."""
    from django.db.models import F
    from docs.models import Document
    m = request.portal_membership
    qs = portal_kb_queryset(m.organization)
    article = get_object_or_404(qs, slug=slug)
    # v3.17.234: increment view counter on each portal open. F() avoids
    # a read-modify-write race when two users open the same article
    # simultaneously.
    from django.utils import timezone
    Document.objects.filter(pk=article.pk).update(
        portal_view_count=F('portal_view_count') + 1,
        last_viewed_at=timezone.now(),
    )
    return render(request, 'portal/kb_detail.html', {
        'article': article,
        'article_html': article.render_for_client(),
        'organization': m.organization,
    })


@portal_required
@require_http_methods(['GET', 'HEAD'])
def kb_download(request, slug):
    """The uploaded file of a customer-visible "Uploaded File" KB article.

    Same visibility rule as kb_detail (portal_kb_queryset: client-visible,
    live, global or this customer's); anything else, including internal
    articles and other customers' articles, is a 404. Audited.
    """
    import posixpath
    from django.utils.text import slugify
    from core.media_views import resolve_under_media_root, stream_file
    m = request.portal_membership
    article = (portal_kb_queryset(m.organization)
               .filter(slug=slug, content_type='file').order_by('pk').first())
    if article is None or not article.file:
        raise Http404('Not found')
    full_path = resolve_under_media_root(article.file.name)
    if not full_path.is_file():
        raise Http404('Not found')
    AuditLog.log(
        user=request.user, action='read', organization=m.organization,
        object_type='docs.Document', object_id=article.pk,
        object_repr=article.title[:255],
        description=f'Portal download of KB article "{article.title}"',
        path=request.path,
        extra_data={'source': 'portal_kb_download', 'global': article.organization_id is None},
    )
    ext = posixpath.splitext(article.file.name)[1]
    download_name = f'{slugify(article.title) or "article"}{ext}'
    return stream_file(request, full_path, article.file.name, download_name)


# ---------------------------------------------------------------------------
# Customer portal — Vault access (Password reveal + Org-admin management)
# ---------------------------------------------------------------------------

@portal_required
def vault_list(request):
    """List passwords this portal user is allowed to see."""
    from vault.models import Password
    m = request.portal_membership
    qs = Password.objects.filter(
        organization=m.organization,
        is_personal=False,
        client_visible=True,
    ).exclude(client_access_mode='none')
    # 151.4: each entry through vault.policy.decide(channel='portal',
    # action='list') — the entry's own sharing rule (visible_to_portal_user),
    # plus identity, lockdown and suspension. A lockdown or suspension hides the
    # list and says why.
    from django.contrib.auth import get_user_model
    from django.db.models import Prefetch
    from vault.policy import AccessRequest, decide
    User = get_user_model()
    visible = []
    refusal = None
    # Bounded queries (151.4): the grant of this user only is prefetched and the
    # membership is memoized per request by vault.policy, so deciding every row
    # costs no query per row.
    qs = qs.prefetch_related(Prefetch('client_allowed_users',
                                      queryset=User.objects.filter(pk=request.user.pk).only('pk')))
    for p in qs.order_by('title')[:1000]:
        decision = decide(AccessRequest(user=request.user, request=request, channel='portal', action='list',
                                        credential=p))
        if decision.allowed:
            visible.append(p)
        elif decision.status != 403 and refusal is None:
            refusal = decision
    if refusal is not None:
        visible = []
        messages.warning(request, refusal.reason)
    return render(request, 'portal/vault_list.html', {
        'passwords': visible,
        'organization': m.organization,
        'is_org_admin': bool(m.is_org_admin),
    })


@portal_required
@require_http_methods(['POST'])
# Same counter as the web vault and the browser extension (v3.17.660).
@ratelimit(group='vault.reveal', key='user', rate='30/h', method='POST', block=False)
def vault_reveal(request, pk):
    """Audit-logged password reveal — returns the plaintext as JSON.

    Since v3.17.660 it passes the same gates as every other reveal channel
    (vault.permissions.gate_portal_reveal: approval requirement and access
    rules) and shares their rate limit, and the audit entry is written
    before the secret leaves: if it can't be recorded, nothing is revealed.
    """
    from vault.models import Password
    from vault.permissions import RevealDenied, gate_portal_reveal
    m = request.portal_membership
    pwd = get_object_or_404(Password, pk=pk, organization=m.organization,
                            is_personal=False, client_visible=True)
    if getattr(request, 'limited', False):
        return JsonResponse({'error': 'Too many reveals. Try again later.'}, status=429)
    from vault.policy import AccessRequest, audit_denial
    access = AccessRequest(user=request.user, request=request, channel='portal', action='reveal_password',
                           credential=pwd)
    try:
        gate_portal_reveal(request, pwd)
    except RevealDenied as denied:
        if denied.decision is not None:
            audit_denial(access, denied.decision)
        try:
            AuditLog.log(
                user=request.user, action='reveal_blocked', organization=pwd.organization,
                object_type='vault.Password', object_id=pwd.pk, object_repr=pwd.title,
                description=f'Portal reveal of {pwd.title} blocked: {denied.detail}',
                path=request.path, success=False,
                extra_data={'channel': 'portal', 'requires_approval': denied.requires_approval},
            )
        except Exception:
            logger.exception('Portal reveal: could not record blocked reveal of %s', pwd.pk)
        return JsonResponse({'error': denied.detail, 'code': denied.code}, status=denied.status)
    # The single-use approval is claimed with one conditional UPDATE in the
    # same transaction as the audit row (117.72), through the shared durable
    # audit, and the secret is decrypted only after the row is written
    # (117.50): no audit row, nothing decrypted and no secret.
    from vault.disclosure import (ApprovalAlreadyUsedError, DisclosureAuditError, DisclosureReadError,
                                  disclose)
    try:
        plaintext = disclose(request, pwd, channel='portal', field='password', object_type='vault.Password',
                             description=f'Portal reveal of {pwd.title} by {request.user.email}',
                             reveal=pwd.get_password, access=access)
    except RevealDenied as denied:  # 151.4: decide() refused inside the disclosure transaction
        if denied.decision is not None:
            audit_denial(access, denied.decision)
        return JsonResponse({'error': denied.detail, 'code': denied.code}, status=denied.status)
    except DisclosureReadError as exc:
        logger.error('Portal reveal: could not decrypt password %s (%s)', pwd.pk, exc.cause)
        return JsonResponse({'error': 'Could not decrypt this credential.'}, status=500)
    except ApprovalAlreadyUsedError as denied:
        return JsonResponse({'error': str(denied)}, status=denied.status)
    except DisclosureAuditError:
        logger.error('Portal reveal: audit entry for %s could not be written; not revealing', pwd.pk)
        return JsonResponse({'error': 'This reveal could not be recorded, so it was not shown. '
                                      'Try again shortly.'}, status=503)
    from vault.disclosure import no_store
    return no_store(JsonResponse({'password': plaintext, 'title': pwd.title,
                                  'username': pwd.username}))


# --- Org Admin management UI -----------------------------------------------

def _require_org_admin(view_func):
    """Decorator: portal_required + must have is_org_admin on the membership."""
    from functools import wraps

    @wraps(view_func)
    @portal_required
    def wrapped(request, *args, **kwargs):
        if not request.portal_membership.is_org_admin:
            raise Http404()
        return view_func(request, *args, **kwargs)

    return wrapped


@_require_org_admin
def org_admin_vault(request):
    """
    Org admin landing — list every password in this org that's in
    `org_admin_managed` mode plus a count of how many users currently
    have access. Click a row to manage individual users.
    """
    from vault.models import Password
    from vault.policy import AccessRequest, decide
    m = request.portal_membership
    qs = (Password.objects
          .filter(organization=m.organization, is_personal=False,
                  client_visible=True, client_access_mode='org_admin_managed')
          .prefetch_related('client_allowed_users')
          .order_by('title'))
    # 151.4: each entry through vault.policy.decide(channel='portal',
    # action='share') — the customer administrator of the entry's own customer,
    # lockdown, suspension and the entry's classification (portal use allowed,
    # second factor). Bounded: membership memoized per request, grants prefetched.
    items = []
    refusal = None
    for pwd in qs[:1000]:
        decision = decide(AccessRequest(user=request.user, request=request, channel='portal', action='share',
                                        credential=pwd))
        if decision.allowed:
            items.append(pwd)
        elif decision.status != 403 and refusal is None:
            refusal = decision
    if refusal is not None:
        items = []
        messages.warning(request, refusal.reason)
    return render(request, 'portal/org_admin_vault.html', {
        'items': items,
        'organization': m.organization,
    })


@_require_org_admin
@require_http_methods(['GET', 'POST'])
def org_admin_vault_item(request, pk):
    """Per-item access management — add/remove individual users."""
    from accounts.models import Membership
    from vault.models import Password
    m = request.portal_membership
    pwd = get_object_or_404(
        Password, pk=pk, organization=m.organization,
        is_personal=False, client_visible=True,
        client_access_mode='org_admin_managed',
    )
    # 151.4: vault.policy.decide(channel='portal', action='share') for the page
    # and for every change (identity, customer administrator of the entry's own
    # customer, lockdown, suspension, classification). A refusal is audited;
    # a reach refusal stays the 404 it always was.
    from vault.policy import AccessRequest, audit_denial, decide
    access = AccessRequest(user=request.user, request=request, channel='portal', action='share', credential=pwd)
    decision = decide(access)
    if not decision.allowed:
        audit_denial(access, decision)
        if decision.status == 403 and decision.code == 'permission_denied':
            raise Http404()
        messages.error(request, decision.reason)
        return redirect('portal:org_admin_vault')
    if request.method == 'POST':
        # Replace allowed_users with the posted set (only members of the org).
        org_member_ids = set(Membership.objects.filter(
            organization=m.organization, is_active=True,
        ).values_list('user_id', flat=True))
        try:
            posted = {int(x) for x in request.POST.getlist('allowed_user_ids')}
        except ValueError:
            posted = set()
        clean = posted & org_member_ids
        # The access change and its audit entry land together: if the entry
        # can't be written, the change is rolled back (v3.17.660).
        from django.db import transaction
        try:
            with transaction.atomic():
                pwd.client_allowed_users.set(list(clean))
                AuditLog.log(
                    user=request.user, action='update',
                    organization=pwd.organization,
                    object_type='vault.Password', object_id=pwd.pk,
                    object_repr=pwd.title,
                    description=f'Org admin {request.user.email} updated access list '
                                f'for {pwd.title} (now {len(clean)} users)',
                    path=request.path,
                    extra_data={'allowed_user_ids': sorted(clean)},
                )
        except Exception:
            logger.exception('Portal org admin: access change for %s not saved (audit failed)', pwd.pk)
            messages.error(request, f'Access for "{pwd.title}" was not changed: the change could not be '
                                    f'recorded. Try again shortly.')
            return redirect('portal:org_admin_vault_item', pk=pwd.pk)
        messages.success(request, f'Updated access for "{pwd.title}".')
        return redirect('portal:org_admin_vault')

    # Prefetch every active org member with their grant state
    members = (Membership.objects
               .filter(organization=m.organization, is_active=True)
               .select_related('user')
               .order_by('user__username'))
    granted_ids = set(pwd.client_allowed_users.values_list('pk', flat=True))
    rows = [
        {'user': mb.user, 'granted': mb.user_id in granted_ids,
         'is_self': mb.user_id == request.user.pk}
        for mb in members
    ]
    return render(request, 'portal/org_admin_vault_item.html', {
        'pwd': pwd,
        'rows': rows,
        'organization': m.organization,
    })


@portal_required
def preferences(request):
    """v3.17.233: portal user notification preferences."""
    from accounts.models import UserProfile
    profile, _ = UserProfile.objects.get_or_create(user=request.user)
    if request.method == 'POST':
        profile.portal_notify_ticket_reply = request.POST.get('reply') == 'on'
        profile.portal_notify_status_change = request.POST.get('status') == 'on'
        profile.portal_notify_csat_invite = request.POST.get('csat') == 'on'
        profile.portal_notify_sms_status_change = request.POST.get('sms_status') == 'on'
        # v3.17.238: portal user can supply / update phone for SMS.
        new_phone = (request.POST.get('phone') or '').strip()[:50]
        if new_phone != profile.phone:
            profile.phone = new_phone
        profile.save(update_fields=[
            'portal_notify_ticket_reply',
            'portal_notify_status_change',
            'portal_notify_csat_invite',
            'portal_notify_sms_status_change',
            'phone',
            'updated_at',
        ])
        # Phase 9.4: this customer's weekly security alert digest (opt-in).
        if request.user.email:
            _set_security_digest(request, request.POST.get('security_digest') == 'on')
        messages.success(request, 'Preferences saved.')
        return redirect('portal:preferences')
    digest_sub = _security_digest_sub(request)
    return render(request, 'portal/preferences.html', {
        'profile': profile,
        'organization': request.portal_membership.organization,
        'security_digest_on': bool(digest_sub and digest_sub.is_subscribed),
    })


def _security_digest_sub(request):
    from security_alerts.models import SecurityDigestSubscription
    email = (request.user.email or '').strip().lower()
    if not email:
        return None
    return SecurityDigestSubscription.objects.filter(
        organization=request.portal_membership.organization, email=email).first()


def _set_security_digest(request, on):
    """Opt this portal user in or out for the current customer. A row is
    only created when opting in."""
    from security_alerts.models import SecurityDigestSubscription
    sub = _security_digest_sub(request)
    if sub is None:
        if not on:
            return
        sub = SecurityDigestSubscription(organization=request.portal_membership.organization,
                                         email=request.user.email.strip().lower())
    if sub.user_id is None:
        sub.user = request.user
    if sub.pk is None or sub.is_subscribed != on:
        sub.set_subscribed(on, via='portal', by=request.user)
        AuditLog.log(
            user=request.user, action='update', organization=sub.organization,
            object_type='security_alerts.SecurityDigestSubscription', object_id=sub.pk,
            object_repr=sub.email,
            description=f'{sub.email} turned the security digest {"on" if on else "off"} in the portal',
            path=request.path,
            extra_data={'event': 'security_digest_subscription', 'action': 'on' if on else 'off'},
        )


SERVICE_REQUEST_APPROVAL_TYPE = 'psa.ServiceCatalogItem'


def _visible_approvals_q(request):
    """Client approvals this portal user may see listed: their own requests,
    approvals on tickets they can see, and — when the role shows the whole
    organization's tickets — approvals not tied to a ticket."""
    from psa.visibility import portal_sees_org_tickets
    q = Q(requested_by=request.user) | Q(related_ticket__in=portal_tickets(request).values('pk'))
    from .locations import is_restricted
    if portal_sees_org_tickets(request.portal_membership) and not is_restricted(request.portal_membership):
        q |= Q(related_ticket__isnull=True)  # 77.3: unplaced approvals only for unrestricted members
    return q


def can_decide_client_approval(approval, membership, user):
    """Who may approve a client approval in the portal.

    Service-request approvals (created by "Request a service") need a
    customer approver who is not the person who asked: one of the request
    type's named approvers for this customer when it has any, otherwise an
    org admin of the customer (psa/service_requests.py:approvers_for).
    Other client approvals: a portal user of the customer whose role grants
    `portal_approve_requests` (an explicit grant, see PORTAL_APPROVE_REQUESTS).
    """
    if membership is None or membership.organization_id != approval.organization_id:
        return False
    if approval.object_type != SERVICE_REQUEST_APPROVAL_TYPE:
        from psa.visibility import membership_flag
        return membership_flag(membership, PORTAL_APPROVE_REQUESTS, False)
    from psa.service_requests import can_approve_service_request
    return can_approve_service_request(approval, user)


def _awaiting_approver_label(approval, organization):
    """Who a pending approval waits on, for someone who can't decide it:
    "Awaiting approval by <name(s) or role>"."""
    if approval.object_type == SERVICE_REQUEST_APPROVAL_TYPE:
        from psa.service_requests import SOURCE_NAMED, approvers_for_approval
        info = approvers_for_approval(approval)
        names = [u.get_full_name() or u.username for u in info['users']]
        if info['source'] == SOURCE_NAMED and names:
            return 'Awaiting approval by ' + ', '.join(names)
        return f'Awaiting approval by an administrator of {organization.name}'
    return (f'Awaiting approval by someone at {organization.name} '
            'whose role allows approving requests')


def _approver_display(approval):
    """Waiting-on text for a service-request approval in the portal list."""
    from psa.service_requests import SOURCE_NAMED, SOURCE_REQUESTER_ONLY, approvers_for_approval
    info = approvers_for_approval(approval)
    names = [u.get_full_name() or u.username for u in info['users']]
    if info['source'] == SOURCE_NAMED:
        return 'Approver: ' + ', '.join(names)
    if info['source'] == SOURCE_REQUESTER_ONLY:
        return ("The requester is this request type's only named approver, "
                "so your organization's admins approve it.")
    return ''


@portal_psa_required
def approvals_list(request):
    """
    Phase 12 v9 (v3.17.239): pending customer approvals routed to the
    portal user's org. Shows kind, requested_at, related_ticket, and
    accept/reject buttons.
    """
    if not _portal_feature_enabled('psa_portal_customer_approvals_enabled'):
        raise Http404('Customer approvals are not enabled')
    from psa.models import PSAApproval
    m = request.portal_membership
    visible = _visible_approvals_q(request)
    pending = (PSAApproval.objects
               .filter(organization=m.organization,
                       is_client_approval=True,
                       status='pending')
               .select_related('related_ticket', 'requested_by')
               .order_by('-requested_at'))
    decided = (PSAApproval.objects
               .filter(organization=m.organization,
                       is_client_approval=True)
               .filter(visible | Q(decided_by=request.user))
               .exclude(status='pending')
               .select_related('related_ticket', 'decided_by')
               .order_by('-decided_at')[:25])
    visible_ids = set(PSAApproval.objects.filter(
        organization=m.organization, is_client_approval=True, status='pending').filter(visible)
        .values_list('pk', flat=True))
    shown = []
    for a in pending:
        a.can_decide = can_decide_client_approval(a, m, request.user)
        # Someone else's request on a ticket this person can't see is only
        # listed when they are the one who has to decide it.
        if a.can_decide or a.pk in visible_ids:
            shown.append(a)
    pending = shown
    for a in pending:
        a.approver_note = (_approver_display(a)
                           if a.object_type == SERVICE_REQUEST_APPROVAL_TYPE else '')
        a.awaiting_label = ('' if a.can_decide
                            else _awaiting_approver_label(a, m.organization))
    # The ones this person can act on come first, under their own heading.
    pending.sort(key=lambda a: not a.can_decide)
    return render(request, 'portal/approvals_list.html', {
        'pending': pending,
        'pending_mine': [a for a in pending if a.can_decide],
        'pending_others': [a for a in pending if not a.can_decide],
        'decided': decided,
        'organization': m.organization,
    })


def _service_request_decided(approval, user, approved, comment):
    from psa.service_requests import on_approval_decided
    on_approval_decided(approval, user, approved)


def _roadmap_item_decided(approval, user, approved, comment):
    # 116.20: the customer's decision on a technology roadmap item.
    from customer360.roadmap_conversions import on_approval_decided
    on_approval_decided(approval, user, approved)


def _change_order_decided(approval, user, approved, comment):
    # 104.3: the customer's decision on a change order (project or agreement).
    from psa.billing import change_orders
    change_orders.on_approval_decided(approval, user, approved, comment)


def _extra_work_decided(approval, user, approved, comment):
    # Phase 102.9: the customer's decision on extra work; its time and items bill only once approved.
    from psa.billing.extra_work import on_approval_decided
    on_approval_decided(approval, user, approved, comment)


# Client approval object type -> (label for the log, follow-up run by the feature that asked).
APPROVAL_FOLLOW_UPS = {
    SERVICE_REQUEST_APPROVAL_TYPE: ('service request', _service_request_decided),
    'customer360.TechnologyRoadmapItem': ('roadmap', _roadmap_item_decided),
    'psa.ChangeOrder': ('change order', _change_order_decided),
    'psa.ExtraWorkRequest': ('extra work', _extra_work_decided),
}


def _approval_follow_up(approval, user, approved, comment):
    """The decision is recorded already; a failing follow-up is logged and never undoes it."""
    label, hook = APPROVAL_FOLLOW_UPS.get(approval.object_type, (None, None))
    if hook is None:
        return
    try:
        hook(approval, user, approved, comment)
    except Exception:
        logger.exception('%s approval follow-up failed for #%s', label, approval.pk)


@portal_psa_required
@require_http_methods(['POST'])
def approval_decide(request, pk):
    """v3.17.239: portal user approves/denies a client-side approval."""
    if not _portal_feature_enabled('psa_portal_customer_approvals_enabled'):
        raise Http404('Customer approvals are not enabled')
    from psa.models import PSAApproval
    m = request.portal_membership
    approval = get_object_or_404(
        PSAApproval,
        pk=pk, organization=m.organization,
        is_client_approval=True, status='pending',
    )
    decision = request.POST.get('decision') or ''
    comment = (request.POST.get('comment') or '').strip()[:5000]
    if decision not in ('approve', 'deny'):
        messages.error(request, 'Pick Approve or Deny.')
        return redirect('portal:approvals_list')
    if not can_decide_client_approval(approval, m, request.user):
        AuditLog.log(
            user=request.user, action='update', organization=m.organization,
            object_type='psa.PSAApproval', object_id=approval.pk,
            object_repr=str(approval)[:255],
            description=f'Refused portal {decision} of approval #{approval.pk}: '
                        f'{request.user.username} is not an approver for it',
            path=request.path, success=False,
        )
        messages.error(request, 'This request needs approval from another '
                                'approver at your organization.')
        return redirect('portal:approvals_list')
    try:
        approval.decide(user=request.user, approved=(decision == 'approve'),
                        comment=comment)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect('portal:approvals_list')
    _approval_follow_up(approval, request.user, decision == 'approve', comment)
    if (approval.object_type == SERVICE_REQUEST_APPROVAL_TYPE
            and approval.related_ticket_id):
        # Put the decision on the request's timeline where the requester
        # and the support team both see it.
        who = request.user.get_full_name() or request.user.username
        verdict = 'approved' if decision == 'approve' else 'declined'
        body = f'[Approval] {who} {verdict} this request.'
        if comment:
            body += f'\n\n{comment}'
        TicketComment.objects.create(
            ticket=approval.related_ticket, author=request.user, body=body,
            is_internal=False, source='portal',
            author_name=who, author_email=request.user.email or '',
        )
    messages.success(
        request,
        f'Approval marked as {"Approved" if decision == "approve" else "Denied"}.',
    )
    return redirect('portal:approvals_list')


@portal_psa_required
@require_http_methods(['GET', 'POST'])
def change_orders(request):
    """104.3: the customer's change orders (no cost or margin); dispute one
    with a reason. Approving or declining is on the Approvals page."""
    from psa.billing import change_orders as svc
    from psa.models import ChangeOrder
    m = request.portal_membership
    if request.method == 'POST':
        co = get_object_or_404(ChangeOrder, pk=request.POST.get('change_order') or 0, client_org=m.organization)
        try:
            svc.dispute(co, request.user, request.POST.get('reason', ''))
        except svc.ChangeOrderError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f'Your dispute of {co.number} is recorded; we will be in touch.')
        return redirect('portal:change_orders')
    return render(request, 'portal/change_orders.html', {
        'organization': m.organization, 'change_orders': svc.for_portal(m.organization)})
