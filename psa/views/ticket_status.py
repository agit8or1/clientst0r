"""Ticket closeout and quick actions (status transitions).

Moved verbatim from psa/views.py (roadmap 153.70); every name stays importable from psa.views.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods
from audit.models import AuditLog
from core.decorators import require_write
from ..feature_flags import require_psa_enabled
from ..models import Ticket, TicketComment, TicketPriority, TicketStatus
from ..sla import DUE_DATE_FIELDS, recompute_for_priority_change
from ..visibility import is_msp_staff
from ..closeout import closeout_errors as _closeout_errors
from ._common import (
    _can_assign, _client_ip, _eligible_assignees, _require_ticket_perm, _scoped_ticket_for_write, _staff_or_403,
    _wants_json,
)
from .tickets import _asset_for_ticket


# ---------------------------------------------------------------------------
# Unified closeout — every transition into a terminal status runs these checks
# ---------------------------------------------------------------------------

# Shared with the mobile API, AI actions and change verification.


def _closeout_transition(request, ticket, target_status, *, mark_closed):
    """Validate + apply a move into a terminal status.

    Returns ``(description, audit_extra)`` on success, or ``None`` after
    queueing error messages. Never raises for a business-rule refusal: the
    pre_save sign-off/checklist gate (psa/signals.py) raises ValidationError,
    which becomes a message instead of an HTTP 500.
    """
    from django.core.exceptions import ValidationError

    posted_summary = (request.POST.get('resolution_summary') or '').strip()
    posted_category = (request.POST.get('closure_category') or '').strip()
    # A ticket that already carries a resolution (e.g. Resolved → Closed)
    # keeps it unless the form supplies a new one.
    summary = posted_summary or (ticket.resolution_summary or '').strip()
    category = posted_category or (ticket.closure_category or '')

    from ..visibility import is_msp_staff
    errors = _closeout_errors(ticket, target_status, summary, category,
                              show_labels=is_msp_staff(request.user))
    if errors:
        for msg in errors:
            messages.error(request, msg)
        return None

    now = timezone.now()
    prev = ticket.status.name if ticket.status_id else '—'
    resolution_changed = (summary != (ticket.resolution_summary or '').strip()
                          or category != (ticket.closure_category or ''))
    ticket.status = target_status
    ticket.closure_category = category
    ticket.resolution_summary = summary
    if not ticket.resolved_at:
        ticket.resolved_at = now
    update_fields = ['status', 'closure_category', 'resolution_summary',
                     'resolved_at', 'updated_by', 'updated_at']
    if mark_closed:
        ticket.closed_at = now
        update_fields.append('closed_at')
    ticket.updated_by = request.user
    try:
        ticket.save(update_fields=update_fields)
    except ValidationError as exc:
        for msg in exc.messages:
            messages.error(request, msg)
        return None

    label = dict(Ticket.CLOSURE_CATEGORIES).get(category, category)
    if mark_closed or resolution_changed:
        TicketComment.objects.create(
            ticket=ticket, author=request.user,
            body=(f'{"Closed" if mark_closed else target_status.name} ({label}). '
                  f'Resolution: {summary}'),
            is_internal=False, is_system=True,
        )
    if not mark_closed:
        TicketComment.objects.create(
            ticket=ticket, author=request.user,
            body=f'Status changed: {prev} → {target_status.name}',
            is_internal=True, is_system=True,
        )
    request.session.pop(f'psa_closeout_prefill_{ticket.pk}', None)
    if mark_closed:
        description = f'Closed {ticket.ticket_number} ({category})'
    else:
        description = f'Status of {ticket.ticket_number}: {prev} → {target_status.name}'
    return description, {
        'from': prev, 'to': target_status.name,
        'closure_category': category, 'summary_length': len(summary),
    }


def _closeout_refused_redirect(request, ticket, target_status):
    """Back to the ticket with the closeout panel re-opened and what the user
    typed preserved (summary + category ride in the session for one view)."""
    request.session[f'psa_closeout_prefill_{ticket.pk}'] = {
        'resolution_summary': (request.POST.get('resolution_summary') or '')[:10000],
        'closure_category': (request.POST.get('closure_category') or '')[:30],
    }
    url = reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number})
    return redirect(f'{url}?closeout={target_status.pk}')


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_quick_action(request, ticket_number):
    """One-button actions: assign_me, set_status, reopen, close.

    A business-rule refusal raised from a model signal (ValidationError —
    the sign-off / checklist gate) is shown as a message, never a 500.
    """
    _staff_or_403(request)  # technician operation; customers use the portal
    from django.core.exceptions import ValidationError
    # 113.22: a form that says when it was shown (seen_rev) is held when
    # others changed the ticket since, unless the user confirmed.
    from ..desk import as_json, changes_since, markers_from_post, summary_text
    last_seen_id, seen_rev, confirmed = markers_from_post(request.POST)
    if (seen_rev is not None or last_seen_id is not None) and not confirmed:
        held_ticket = _scoped_ticket_for_write(request, ticket_number)
        changes = changes_since(held_ticket, request.user, last_seen_comment_id=last_seen_id, seen_rev=seen_rev)
        if changes:
            if _wants_json(request):
                from ..desk import fresh_markers
                return JsonResponse({'ok': False, 'conflict': True, 'changes': as_json(changes),
                                     'markers': fresh_markers(held_ticket, request.user),
                                     'message': 'Others changed this ticket since you opened it.'}, status=409)
            messages.warning(request, f'Not changed yet: others changed this ticket since you opened it '
                                      f'({summary_text(changes)}). Review it and try again.')
            return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket_number}))
    try:
        response = _ticket_quick_action(request, ticket_number)
    except ValidationError as exc:
        for msg in exc.messages:
            messages.error(request, msg)
        response = redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket_number}))
    if 'application/json' in request.headers.get('Accept', ''):
        # Phase 114.6: the dispatch board's quick view asks for JSON. The
        # outcome is the message the action left (the same text the ticket
        # page would show); an error message means nothing was changed.
        from django.contrib.messages import constants as _mc
        stored = list(messages.get_messages(request))
        errors = [str(m) for m in stored if m.level >= _mc.ERROR]
        if errors:
            out = {'ok': False, 'message': ' '.join(errors)}
            if 'closeout=' in response.url:
                out['url'] = response.url  # the ticket page with the close-out panel open
            return JsonResponse(out, status=400)
        text = ' '.join(str(m) for m in stored)
        if not response.url.startswith(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket_number})):
            # Refused into another page (the close-out checklist): open it.
            return JsonResponse({'ok': False, 'message': text or 'Finish this on the ticket page.',
                                 'url': response.url}, status=400)
        return JsonResponse({'ok': True, 'message': text})
    return response


def _ticket_quick_action(request, ticket_number):
    ticket = _scoped_ticket_for_write(request, ticket_number)
    action = request.POST.get('action') or ''
    # Role flags per action, on the ticket's own customer: closing (and any
    # move into a terminal status) needs tickets_close, reassignment
    # tickets_assign (checked in _can_assign), everything else tickets_edit.
    if action == 'close':
        _require_ticket_perm(request, ticket, 'tickets_close')
    elif action == 'set_status':
        target_status = TicketStatus.objects.filter(
            pk=request.POST.get('status') if str(request.POST.get('status') or '').isdigit() else 0).first()
        _require_ticket_perm(request, ticket, 'tickets_close' if (
            target_status is not None and target_status.is_terminal) else 'tickets_edit')
    elif action != 'set_assignee':
        _require_ticket_perm(request, ticket, 'tickets_edit')
    audit_extra = {'action': action}
    description = ''

    if action == 'assign_me':
        if not is_msp_staff(request.user):
            from django.core.exceptions import ValidationError as _VE
            raise _VE('Only MSP technicians can be assigned tickets.')
        prev = ticket.assigned_to_id
        ticket.assigned_to = request.user
        ticket.updated_by = request.user
        ticket.save(update_fields=['assigned_to', 'updated_by', 'updated_at'])
        TicketComment.objects.create(
            ticket=ticket, author=request.user,
            body=f'Assigned to {request.user.username}.',
            is_internal=True, is_system=True,
        )
        description = f'Assigned {ticket.ticket_number} to {request.user.username}'
        audit_extra['previous_assignee_id'] = prev

    elif action == 'set_assignee':
        # Admin-only: assign the ticket to any eligible tech (or unassign).
        if not _can_assign(request, ticket.organization):
            messages.error(request, "You don't have permission to reassign this ticket.")
            return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
        from django.contrib.auth.models import User
        prev = ticket.assigned_to
        prev_id = ticket.assigned_to_id
        target_id = (request.POST.get('assignee_id') or '').strip()
        if target_id in ('', '0', 'unassigned'):
            ticket.assigned_to = None
            new_label = 'unassigned'
        else:
            try:
                target = User.objects.get(pk=int(target_id), is_active=True)
            except (User.DoesNotExist, ValueError, TypeError):
                messages.error(request, 'Invalid assignee.')
                return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
            # Defence-in-depth: the target must be staff/superuser OR a member
            # of the ticket's org. Prevents arbitrary user IDs from being
            # injected via the form.
            eligible_ids = set(_eligible_assignees(ticket.organization).values_list('id', flat=True))
            if target.id not in eligible_ids:
                messages.error(request, 'That user cannot be assigned to this ticket.')
                return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
            ticket.assigned_to = target
            new_label = target.username
        ticket.updated_by = request.user
        ticket.save(update_fields=['assigned_to', 'updated_by', 'updated_at'])
        TicketComment.objects.create(
            ticket=ticket, author=request.user,
            body=f'Reassigned: {prev.username if prev else "unassigned"} → {new_label}.',
            is_internal=True, is_system=True,
        )
        description = (
            f'Reassigned {ticket.ticket_number}: '
            f'{prev.username if prev else "unassigned"} → {new_label}'
        )
        audit_extra['previous_assignee_id'] = prev_id

    elif action == 'set_asset':
        if not is_msp_staff(request.user):
            from django.core.exceptions import ValidationError as _VE
            raise _VE('Only MSP technicians can change the ticket asset.')
        try:
            asset = _asset_for_ticket(ticket.organization, (request.POST.get('asset') or '').strip())
        except ValueError as exc:
            messages.error(request, str(exc))
            return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
        prev = ticket.related_asset
        ticket.related_asset = asset
        ticket.updated_by = request.user
        ticket.save(update_fields=['related_asset', 'updated_by', 'updated_at'])
        TicketComment.objects.create(
            ticket=ticket, author=request.user,
            body=f'Asset: {prev.name if prev else "none"} → {asset.name if asset else "none"}.',
            is_internal=True, is_system=True,
        )
        description = f'Asset of {ticket.ticket_number}: {prev.name if prev else "none"} → {asset.name if asset else "none"}'
        audit_extra['previous_asset_id'] = prev.pk if prev else None

    elif action == 'set_site':
        # Phase 60.6. Changes the site only — never the customer, access,
        # assignment or SLA. Routing does not re-run because of it.
        if not is_msp_staff(request.user):
            from django.core.exceptions import ValidationError as _VE
            raise _VE('Only MSP technicians can change the ticket site.')
        from locations.models import Location
        from psa.ticket_site import SOURCE_MANUAL, remember_default, site_allowed
        raw = (request.POST.get('site') or '').strip()
        site = None
        if raw:
            site = Location.objects.filter(pk=int(raw) if raw.isdigit() else 0).first()
            if site is None or not site_allowed(ticket.organization, site):
                messages.error(request, "That site doesn't belong to this ticket's customer.")
                return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
        prev = ticket.site if ticket.site_id else None
        ticket.site = site
        ticket.site_source = SOURCE_MANUAL if site else ''
        ticket.updated_by = request.user
        ticket.save(update_fields=['site', 'site_source', 'updated_by', 'updated_at'])
        remembered = ''
        if site is not None and request.POST.get('remember') == 'on':
            remembered = remember_default(ticket, site, actor=request.user)
        TicketComment.objects.create(
            ticket=ticket, author=request.user,
            body=(f'Site: {prev.name if prev else "none"} → {site.name if site else "none"}.'
                  + (f' Remembered as the {remembered}.' if remembered else '')),
            is_internal=True, is_system=True,
        )
        description = f'Site of {ticket.ticket_number}: {prev.name if prev else "none"} → {site.name if site else "none"}'
        audit_extra['previous_site_id'] = prev.pk if prev else None
        if remembered:
            audit_extra['remembered'] = remembered

    elif action == 'set_status':
        try:
            new_status = TicketStatus.objects.get(pk=request.POST.get('status') or '')
        except (TicketStatus.DoesNotExist, ValueError):
            messages.error(request, 'Invalid status.')
            return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
        if new_status.is_terminal:
            # Every way into a resolved/closed status goes through the same
            # closeout checks as the Close button.
            result = _closeout_transition(request, ticket, new_status, mark_closed=False)
            if result is None:
                return _closeout_refused_redirect(request, ticket, new_status)
            description, extra = result
            audit_extra.update(extra)
        else:
            from django.core.exceptions import ValidationError
            prev = ticket.status.name if ticket.status_id else '—'
            ticket.status = new_status
            ticket.updated_by = request.user
            try:
                ticket.save(update_fields=['status', 'updated_by', 'updated_at'])
            except ValidationError as exc:
                # e.g. the status requires an operational sign-off.
                for msg in exc.messages:
                    messages.error(request, msg)
                return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
            TicketComment.objects.create(
                ticket=ticket, author=request.user,
                body=f'Status changed: {prev} → {new_status.name}',
                is_internal=True, is_system=True,
            )
            description = f'Status of {ticket.ticket_number}: {prev} → {new_status.name}'
            audit_extra['from'] = prev
            audit_extra['to'] = new_status.name

    elif action == 'set_customer_visible':
        # Share the ticket with the customer's portal users, or stop sharing
        # it. Needs tickets_edit on the ticket's customer (checked above).
        visible = (request.POST.get('visible') or '') in ('1', 'on', 'true')
        prev = bool(ticket.client_can_view)
        ticket.client_can_view = visible
        ticket.visibility = 'client' if visible else 'staff'
        ticket.updated_by = request.user
        ticket.save(update_fields=['client_can_view', 'visibility', 'updated_by', 'updated_at'])
        TicketComment.objects.create(
            ticket=ticket, author=request.user,
            body=('Shared with the customer: now visible in the portal.' if visible
                  else 'No longer shared with the customer: hidden from the portal.'),
            is_internal=True, is_system=True,
        )
        description = (f'{ticket.ticket_number} '
                       + ('shared with the customer' if visible else 'no longer shared with the customer'))
        audit_extra['from'] = prev
        audit_extra['to'] = visible

    elif action == 'reopen':
        target = (
            TicketStatus.objects.filter(slug='in-progress').first()
            or TicketStatus.objects.filter(is_terminal=False).order_by('sort_order').first()
        )
        if not target:
            messages.error(request, 'No non-terminal status defined to reopen into.')
            return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
        prev = ticket.status.name if ticket.status_id else '—'
        ticket.status = target
        ticket.resolved_at = None
        ticket.closed_at = None
        ticket.closure_category = ''
        ticket.updated_by = request.user
        ticket.save(update_fields=['status', 'resolved_at', 'closed_at', 'closure_category', 'updated_by', 'updated_at'])
        TicketComment.objects.create(
            ticket=ticket, author=request.user,
            body=f'Reopened. Status: {prev} → {target.name}',
            is_internal=True, is_system=True,
        )
        description = f'Reopened {ticket.ticket_number}'

    elif action == 'close':
        status_id = (request.POST.get('status') or '').strip()
        if status_id:
            target = (TicketStatus.objects.filter(pk=status_id, is_terminal=True).first()
                      if status_id.isdigit() else None)
            if target is None:
                messages.error(request, 'Pick a resolved/closed status.')
                return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
        else:
            target = (
                TicketStatus.objects.filter(slug='closed').first()
                or TicketStatus.objects.filter(is_terminal=True).order_by('sort_order').first()
            )
        if not target:
            messages.error(request, 'No terminal status defined.')
            return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
        result = _closeout_transition(request, ticket, target, mark_closed=True)
        if result is None:
            return _closeout_refused_redirect(request, ticket, target)
        description, extra = result
        audit_extra.update(extra)

    elif action == 'set_priority':
        # Phase 114.6: from the dispatch board's quick view. The SLA deadlines
        # follow the new priority (psa.sla.recompute_for_priority_change: the
        # contract SLA matrix and customer overrides as on create, pause
        # credit kept — 93.4), written in the same save as the priority.
        target = TicketPriority.objects.filter(
            pk=request.POST.get('priority') if str(request.POST.get('priority') or '').isdigit() else 0).first()
        if target is None:
            messages.error(request, 'Invalid priority.')
            return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
        prev = ticket.priority
        if prev and prev.pk == target.pk:
            messages.info(request, f'{ticket.ticket_number} is already {target.code}.')
            return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
        ticket.priority = target
        ticket.updated_by = request.user
        recompute_for_priority_change(ticket, prev.pk if prev else None, save=False)
        ticket.save(update_fields=['priority', *DUE_DATE_FIELDS, 'updated_by', 'updated_at'])
        due = ticket.resolution_due_at or ticket.first_response_due_at
        TicketComment.objects.create(
            ticket=ticket, author=request.user,
            body=(f'Priority: {prev.code if prev else "—"} → {target.code}.'
                  + (f' Due {timezone.localtime(due):%Y-%m-%d %H:%M}.' if due else ' No SLA deadline.')),
            is_internal=True, is_system=True,
        )
        description = f'Priority of {ticket.ticket_number}: {prev.code if prev else "—"} → {target.code}'
        audit_extra.update({'from': prev.code if prev else None, 'to': target.code})

    else:
        messages.error(request, 'Unknown action.')
        return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))

    AuditLog.log(
        user=request.user, action='update', organization=ticket.organization,
        object_type='psa.Ticket', object_id=ticket.pk,
        object_repr=ticket.ticket_number, description=description,
        ip_address=_client_ip(request), path=request.path, extra_data=audit_extra,
    )
    messages.success(request, description)
    return redirect(reverse('psa:ticket_detail', kwargs={'ticket_number': ticket.ticket_number}))
