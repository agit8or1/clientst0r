"""Ticket workspace: drafts, presence, closeout checklist, sign-off, KB draft and job kit."""
# Moved verbatim from psa/views.py (roadmap 153.70); every name stays importable from psa.views.
from core.middleware import get_request_organization
from django.shortcuts import get_object_or_404, redirect
from django.http import Http404, JsonResponse
from django.contrib.auth.decorators import login_required
from ..feature_flags import require_psa_enabled
from django.views.decorators.http import require_http_methods
from django.contrib import messages
from inventory.models import Tool, InventoryItem
from ..visibility import visible_comments
from ..closeout import requires_time as _closeout_requires_time
from ..models import TicketStatus, TicketComment, TicketKBLink
from django.urls import reverse
from django.utils import timezone
from core.decorators import require_write
from audit.models import AuditLog
from django.db import models
from django.core.exceptions import PermissionDenied
from ._common import _client_ip, _scoped_ticket_for_write, _scoped_ticket_qs, _staff_or_403


# ---------------------------------------------------------------------------
# Phase 46 (v3.17.533) — job kit: what the tech has to take to the job
# ---------------------------------------------------------------------------

def _kit_ticket(request, ticket_number):
    """Fetch a ticket for kit editing, scoped exactly as ticket_detail is.

    Reuses `_scoped_ticket_qs` plus the same cross-org refusal, so the kit
    endpoints cannot become a way to reach a ticket the detail page would hide.
    """
    org = get_request_organization(request)
    ticket = get_object_or_404(_scoped_ticket_qs(request),
                               ticket_number=ticket_number)
    if not (request.user.is_superuser or getattr(request, 'is_staff_user', False)):
        if ticket.organization_id != getattr(org, 'id', None):
            raise Http404('Ticket not found')
    return ticket


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_kit_add(request, ticket_number):
    """Add one line to the kit list."""
    _staff_or_403(request)  # technician operation; customers use the portal
    from django.core.exceptions import ValidationError
    from django.db import IntegrityError, transaction
    from psa.models import TicketKitItem

    ticket = _kit_ticket(request, ticket_number)
    kind = request.POST.get('kind') or ''
    if kind not in dict(TicketKitItem.KIND_CHOICES):
        messages.error(request, 'Pick what kind of item this is.')
        return redirect('psa:ticket_detail', ticket_number=ticket.ticket_number)

    try:
        quantity = max(1, int(request.POST.get('quantity') or 1))
    except (TypeError, ValueError):
        quantity = 1

    item = TicketKitItem(
        organization=ticket.organization, ticket=ticket, kind=kind,
        quantity=quantity,
        description=(request.POST.get('description') or '').strip()[:255],
        notes=(request.POST.get('notes') or '').strip()[:255],
    )

    # Resolve the referenced row within the ticket's own organization — a tool
    # id from another tenant must not attach here.
    if kind == TicketKitItem.KIND_TOOL:
        item.tool = Tool.objects.for_organization(
            ticket.organization).filter(pk=request.POST.get('tool') or 0).first()
    elif kind == TicketKitItem.KIND_INVENTORY:
        item.inventory_item = InventoryItem.objects.for_organization(
            ticket.organization).filter(
                pk=request.POST.get('inventory_item') or 0).first()

    try:
        item.full_clean(exclude=['organization', 'ticket'])
        # The save needs its own savepoint. Catching IntegrityError without one
        # leaves the surrounding transaction broken, so every later query in the
        # request — including rendering the redirect target — fails too. The
        # duplicate is an expected outcome here, not an exceptional one.
        with transaction.atomic():
            item.save()
    except ValidationError as exc:
        for error in exc.messages:
            messages.error(request, error)
    except IntegrityError:
        messages.warning(
            request,
            'That is already on the list — change its quantity instead of '
            'adding a second line.')
    else:
        messages.success(request, f'Added {item.label} to the kit list.')
    return redirect('psa:ticket_detail', ticket_number=ticket.ticket_number)


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_kit_remove(request, ticket_number, pk):
    _staff_or_403(request)  # technician operation; customers use the portal
    ticket = _kit_ticket(request, ticket_number)
    removed = ticket.kit_items.filter(pk=pk).first()
    if removed:
        label = removed.label
        removed.delete()
        messages.success(request, f'Removed {label}.')
    return redirect('psa:ticket_detail', ticket_number=ticket.ticket_number)


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_kit_toggle_packed(request, ticket_number, pk):
    """Tick a line off while loading the van, or untick it."""
    _staff_or_403(request)  # technician operation; customers use the portal
    from django.utils import timezone as _tz

    ticket = _kit_ticket(request, ticket_number)
    item = get_object_or_404(ticket.kit_items, pk=pk)
    item.packed = not item.packed
    item.packed_at = _tz.now() if item.packed else None
    item.packed_by = request.user if item.packed else None
    item.save(update_fields=['packed', 'packed_at', 'packed_by', 'updated_at'])

    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'packed': item.packed})
    return redirect('psa:ticket_detail', ticket_number=ticket.ticket_number)


# ---------------------------------------------------------------------------
# Ticket workspace — drafts, presence, closeout checklist, KB draft
# ---------------------------------------------------------------------------

_DRAFT_MAX_CHARS = 100_000


def _display_name(user):
    return (user.get_full_name() or user.username) if user else ''


def _ticket_workspace_context(request, ticket, visible_comment_list=None, time_entry_page=None):
    """Extra ticket-page context: the user's own draft, concurrency marker,
    who else has the ticket open, and the closeout panel's state.
    `visible_comment_list`: the page's already-read visible_comments(ticket,
    user) rows, so the concurrency marker needs no second query.
    `time_entry_page`: the page's first 30 time entries; when there are fewer
    than 30 they are all of them, so "time logged" needs no query."""
    from django.db.models import Max
    from ..models import TicketDraft, TicketPresence
    from ..visibility import is_msp_staff

    staff = is_msp_staff(request.user)
    visible = visible_comments(ticket, request.user)
    if visible_comment_list is not None:
        last_comment_id = max((c.pk for c in visible_comment_list), default=0)
    else:
        last_comment_id = visible.aggregate(m=Max('pk'))['m'] or 0

    stale_ids = []
    stale_since = (request.GET.get('stale_since') or '').strip()
    if stale_since.isdigit():
        stale_ids = list(
            visible.filter(pk__gt=int(stale_since))
            .exclude(author=request.user).values_list('pk', flat=True)
        )

    draft = TicketDraft.objects.filter(user=request.user, ticket=ticket).first()
    if draft and draft.is_internal and not staff:
        draft.is_internal = False

    presence_others = []
    checklist_items = []
    kb_links = []
    if staff:
        presence_others = [
            {'name': _display_name(p.user), 'mode': p.mode}
            for p in TicketPresence.active_for(ticket, exclude_user=request.user)
        ]
        checklist_items = list(ticket.checklist_items.select_related('completed_by', 'depends_on'))
        kb_links = list(ticket.kb_links.select_related('article'))

    closeout_status_id = (request.GET.get('closeout') or '').strip()
    all_statuses = list(TicketStatus.objects.all())  # model ordering, as before
    terminal_statuses = [s for s in all_statuses if s.is_terminal]
    default_close = next((s for s in terminal_statuses if s.slug == 'closed'),
                         terminal_statuses[0] if terminal_statuses else None)
    prefill = request.session.pop(f'psa_closeout_prefill_{ticket.pk}', None) or {}

    # 115.11: after a refused close (?closeout=) list the unmet closure
    # requirements with links to fix them; a normal page load runs no query.
    si_closure_missing, si_closure_can_override = [], False
    if staff and closeout_status_id.isdigit():
        from service_intelligence import quality as si_quality
        si_closure_missing = si_quality.closure_problems(
            ticket, request.user, summary=prefill.get('resolution_summary') or None)
        si_closure_can_override = bool(si_closure_missing) and si_quality.can_override(request.user, ticket)

    return {
        'si_closure_missing': si_closure_missing,
        'si_closure_can_override': si_closure_can_override,
        'is_msp_staff': staff,
        'last_comment_id': last_comment_id,
        'stale_comment_ids': stale_ids,
        'stale_since': stale_since if stale_ids else '',
        'stale_flag': request.GET.get('stale') == '1',
        # 113.22: when the page was built; posted back as seen_rev.
        'ticket_rev': timezone.now().isoformat(),
        'draft': draft,
        'send_email_prefill': request.GET.get('send_email') == '1',
        'presence_others': presence_others,
        'presence_stale_after': TicketPresence.STALE_AFTER_SECONDS,
        'checklist_items': checklist_items,
        'checklist_outstanding': sum(1 for i in checklist_items if i.blocks_close),
        'checklist_progress': _checklist_progress(checklist_items),
        'kb_links': kb_links,
        'terminal_statuses': terminal_statuses,
        'all_statuses': all_statuses,
        'closeout_default_status_id': getattr(default_close, 'pk', ''),
        'closeout_open_status_id': closeout_status_id if closeout_status_id.isdigit() else '',
        'closeout_prefill': prefill,
        'closeout_require_time': _closeout_requires_time(),
        'has_time_logged': (
            any(e.ended_at is not None and (e.duration_minutes or 0) > 0 for e in time_entry_page)
            if time_entry_page is not None and len(time_entry_page) < 30
            else ticket.time_entries.filter(ended_at__isnull=False, duration_minutes__gt=0).exists()),
        'requires_signoff_statuses': [s.name for s in terminal_statuses if s.requires_signoff],
        # Read by static/js/psa_ticket_workspace.js (json_script, not executed).
        'workspace_config': {
            'isStaff': staff,
            'presenceUrl': (reverse('psa:ticket_presence',
                                    kwargs={'ticket_number': ticket.ticket_number})
                            if staff else ''),
            'heartbeatSeconds': 20,
        },
    }


def _checklist_progress(items):
    """Phase 115.7: "x of y" for the ticket page's checklist card (applicable
    steps only; no queries — `depends_on` is select_related)."""
    from service_intelligence.workflows import progress
    return progress(items) if items else None


@login_required
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def ticket_draft(request, ticket_number):
    """The current user's unsent reply on this ticket (autosave target).

    GET  → {"body", "is_internal", "updated_at"} (empty body when none).
    POST → body, is_internal, action=save|discard. Saving an empty body
           discards. Always keyed on request.user, so nobody can read or
           overwrite another user's draft, and the ticket is resolved through
           the caller's ticket scope (404 outside it).
    """
    from ..models import TicketDraft
    from ..visibility import is_msp_staff

    ticket = get_object_or_404(_scoped_ticket_qs(request), ticket_number=ticket_number)
    if request.method == 'GET':
        draft = TicketDraft.objects.filter(user=request.user, ticket=ticket).first()
        return JsonResponse({
            'body': draft.body if draft else '',
            'is_internal': bool(draft and draft.is_internal and is_msp_staff(request.user)),
            'updated_at': draft.updated_at.isoformat() if draft else None,
        })

    action = request.POST.get('action') or 'save'
    body = request.POST.get('body') or ''
    if action == 'discard' or not body.strip():
        TicketDraft.objects.filter(user=request.user, ticket=ticket).delete()
        return JsonResponse({'ok': True, 'saved': False})
    if len(body) > _DRAFT_MAX_CHARS:
        return JsonResponse({'ok': False, 'error': 'Draft too long.'}, status=400)
    is_internal = ((request.POST.get('is_internal') or '').lower() in ('1', 'true', 'on', 'yes')
                   and is_msp_staff(request.user))
    draft, _ = TicketDraft.objects.update_or_create(
        user=request.user, ticket=ticket,
        defaults={'body': body, 'is_internal': is_internal},
    )
    return JsonResponse({'ok': True, 'saved': True, 'updated_at': draft.updated_at.isoformat()})


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_presence(request, ticket_number):
    """Heartbeat (~20s) from an open ticket page. MSP staff only.

    POST mode=viewing|replying records this user; mode=left removes them.
    Returns the other staff currently on the ticket.
    """
    from ..models import TicketPresence
    from ..visibility import is_msp_staff

    if not is_msp_staff(request.user):
        return JsonResponse({'ok': False, 'error': 'forbidden'}, status=403)
    ticket = get_object_or_404(_scoped_ticket_qs(request), ticket_number=ticket_number)
    mode = request.POST.get('mode') or TicketPresence.MODE_VIEWING
    now = timezone.now()
    if mode == 'left':
        TicketPresence.objects.filter(user=request.user, ticket=ticket).delete()
    else:
        if mode not in dict(TicketPresence.MODE_CHOICES):
            mode = TicketPresence.MODE_VIEWING
        TicketPresence.objects.update_or_create(
            user=request.user, ticket=ticket,
            defaults={'mode': mode, 'last_seen': now},
        )
    # Lazy prune so the table stays small without a cron job.
    TicketPresence.objects.filter(
        ticket=ticket, last_seen__lt=now - timezone.timedelta(hours=1)).delete()
    others = [
        {'name': _display_name(p.user), 'mode': p.mode}
        for p in TicketPresence.active_for(ticket, exclude_user=request.user)
    ]
    return JsonResponse({'ok': True, 'others': others})


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_checklist_add(request, ticket_number):
    """Add a closeout checklist item. MSP staff only."""
    from ..models import TicketChecklistItem
    _staff_or_403(request)
    ticket = _scoped_ticket_for_write(request, ticket_number)
    label = (request.POST.get('label') or '').strip()[:300]
    if not label:
        messages.error(request, 'Checklist item needs a label.')
    else:
        is_required = (request.POST.get('is_required') or '').lower() in ('1', 'true', 'on', 'yes')
        nxt = (ticket.checklist_items.aggregate(m=models.Max('sort_order'))['m'] or 0) + 1
        item = TicketChecklistItem.objects.create(
            ticket=ticket, label=label, is_required=is_required, sort_order=nxt)
        AuditLog.log(
            user=request.user, action='create', organization=ticket.organization,
            object_type='psa.TicketChecklistItem', object_id=item.pk,
            object_repr=label[:100],
            description=f'Added checklist item to {ticket.ticket_number}',
            ip_address=_client_ip(request), path=request.path,
            extra_data={'is_required': is_required},
        )
    return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}) + '#closeout-checklist')


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_checklist_toggle(request, ticket_number, item_pk):
    """Tick / untick a checklist item. MSP staff only.

    Phase 115.7: goes through the step rules (service_intelligence.workflows):
    a step whose dependency is open, that needs evidence, an acknowledgment or
    an approval, or that sits on a branch not taken is refused with a message;
    those steps are completed from the full checklist page."""
    from service_intelligence import workflows as wf
    _staff_or_403(request)
    ticket = _scoped_ticket_for_write(request, ticket_number)
    item = get_object_or_404(ticket.checklist_items, pk=item_pk)
    if not wf.can_work_ticket(request.user, ticket):
        raise PermissionDenied('You may not change this checklist.')
    try:
        wf.set_step_status(item, 'pending' if item.is_completed else 'done',
                           user=request.user, request=request)
    except wf.WorkflowRuleError as exc:
        messages.error(request, str(exc))
    return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}) + '#closeout-checklist')


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_checklist_delete(request, ticket_number, item_pk):
    """Remove a checklist item. MSP staff only."""
    _staff_or_403(request)
    ticket = _scoped_ticket_for_write(request, ticket_number)
    item = get_object_or_404(ticket.checklist_items, pk=item_pk)
    from service_intelligence.workflows import delete_step
    delete_step(item, user=request.user, request=request)
    return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}) + '#closeout-checklist')


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_sign_off(request, ticket_number):
    """Record the operational sign-off (Ticket.sign_off). MSP staff only."""
    _staff_or_403(request)
    ticket = _scoped_ticket_for_write(request, ticket_number)
    note = (request.POST.get('note') or '').strip()
    if ticket.sign_off(by_user=request.user, note=note):
        TicketComment.objects.create(
            ticket=ticket, author=request.user,
            body=f'Signed off by {_display_name(request.user)}.' + (f' Note: {note}' if note else ''),
            is_internal=True, is_system=True,
        )
        AuditLog.log(
            user=request.user, action='update', organization=ticket.organization,
            object_type='psa.Ticket', object_id=ticket.pk,
            object_repr=ticket.ticket_number,
            description=f'Signed off {ticket.ticket_number}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, 'Ticket signed off.')
    else:
        messages.info(request, 'This ticket was already signed off.')
    return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}) + '#closeout-checklist')


def _unique_document_slug(title):
    """Document slugs are unique per organization, but the docs views look
    articles up by slug alone, so keep KB-draft slugs globally unique."""
    from django.utils.text import slugify
    from docs.models import Document
    base = (slugify(title) or 'kb-draft')[:200]
    slug, n = base, 2
    while Document.objects.filter(slug=slug).exists():
        slug = f'{base}-{n}'
        n += 1
    return slug


def _kb_draft_body(ticket, include_internal):
    """Markdown body for a KB draft: the resolution plus the public
    conversation. Internal notes only when explicitly requested. Authors are
    labelled by role, not name, so no customer identities land in the KB."""
    from ..visibility import is_msp_staff

    def role(c):
        return 'Technician' if (c.author and is_msp_staff(c.author)) else 'Requester'

    lines = [
        f'# {ticket.subject}', '',
        f'_Draft generated from ticket {ticket.ticket_number}. Review, edit and '
        f'submit through the KB approval queue before publishing._', '',
        '## Resolution', '',
        ticket.resolution_summary.strip() or '_No resolution summary recorded._', '',
    ]
    comments = (ticket.comments.filter(is_system=False)
                .select_related('author').order_by('created_at'))
    public = [c for c in comments if not c.is_internal]
    if public:
        lines += ['## Conversation', '']
        for c in public:
            lines += [f'**{role(c)}** — {c.created_at:%Y-%m-%d}', '', c.body.strip(), '']
    if include_internal:
        internal = [c for c in comments if c.is_internal]
        if internal:
            lines += ['## Internal notes', '']
            for c in internal:
                lines += [f'**Technician** — {c.created_at:%Y-%m-%d}', '', c.body.strip(), '']
    return '\n'.join(lines).strip() + '\n'


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_kb_draft(request, ticket_number):
    """Draft a KB article from a resolved ticket. MSP staff only.

    Creates an unpublished docs.Document (is_draft=True, requires_approval)
    owned by the current user in the ticket's organization, links it to the
    ticket, and opens the editor. Publishing still goes through the KB
    approval queue (docs:kb_approve) — nothing is published here.
    """
    from docs.models import Document

    _staff_or_403(request)
    ticket = _scoped_ticket_for_write(request, ticket_number)
    detail_url = reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number})
    resolved = bool(ticket.resolved_at or ticket.closed_at
                    or (ticket.status_id and ticket.status.is_terminal))
    if not resolved or not (ticket.resolution_summary or '').strip():
        messages.error(request, 'Resolve the ticket with a resolution summary before drafting a KB article.')
        return redirect(detail_url)

    existing = (ticket.kb_links.select_related('article')
                .filter(article__is_draft=True, article__created_by=request.user).first())
    if existing:
        messages.info(request, 'You already have a KB draft from this ticket — opening it.')
        return redirect('docs:document_edit', slug=existing.article.slug)

    include_internal = (request.POST.get('include_internal') or '').lower() in ('1', 'true', 'on', 'yes')
    title = (ticket.subject or ticket.ticket_number)[:255]
    doc = Document.objects.create(
        organization=ticket.organization,
        title=title,
        slug=_unique_document_slug(title),
        body=_kb_draft_body(ticket, include_internal),
        content_type='markdown',
        is_published=False,
        is_draft=True,
        requires_approval=True,
        is_client_visible=False,
        owner=request.user,
        created_by=request.user,
        last_modified_by=request.user,
    )
    TicketKBLink.objects.get_or_create(
        ticket=ticket, article=doc,
        defaults={'linked_by': request.user, 'note': 'KB draft created from resolution'},
    )
    AuditLog.log(
        user=request.user, action='create', organization=ticket.organization,
        object_type='docs.Document', object_id=doc.pk, object_repr=doc.title,
        description=f'Drafted KB article from {ticket.ticket_number}',
        ip_address=_client_ip(request), path=request.path,
        extra_data={'include_internal': include_internal, 'ticket': ticket.ticket_number},
    )
    messages.success(request, 'KB draft created. Edit it, then submit it for review — it is not published.')
    return redirect('docs:document_edit', slug=doc.slug)
