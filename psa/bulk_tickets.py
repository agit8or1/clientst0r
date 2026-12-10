"""Bulk ticket actions from the ticket list (113.23 / 113.24).

Assign, set status, set priority, close and merge-into for several tickets at
once, always in three steps:

1. **Preview** — every selected ticket with what will happen to it: the
   change (from -> to), or why it will be skipped (outside your access, no
   permission at that customer, already in that state, closed, close-out
   requirements not met, different customer for a merge). Nothing changes.
2. **Confirm** — the preview's button posts the same fields with
   ``bulk_step=confirm``. Any other POST (no step, an API client, a script)
   only ever gets the preview: a bulk change always needs the confirmation.
3. **Results** — each ticket is changed through the same view a single
   ticket uses (psa.views.ticket_quick_action / ticket_merge), so every
   permission check, close-out rule, system note and audit entry is the one
   that action always runs. The plan is worked out again at confirm time
   (state may have moved since the preview); each ticket is reported as
   changed, skipped (with the reason) or failed (with the message the action
   gave).
"""
from __future__ import annotations

import copy

from django.contrib.auth.decorators import login_required
from django.contrib.messages import constants as message_levels
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, QueryDict
from django.shortcuts import render
from django.urls import reverse
from django.utils.datastructures import MultiValueDict
from django.views.decorators.http import require_POST

from core.decorators import require_write

from .feature_flags import require_psa_enabled

ACTIONS = {
    'assign': 'Assign',
    'status': 'Set status',
    'priority': 'Set priority',
    'close': 'Close',
    'merge': 'Merge into another ticket',
}
MAX_TICKETS = 200
STEP_CONFIRM = 'confirm'


class _Collector:
    """Stands in for the messages storage of a per-ticket sub-request."""

    def __init__(self):
        self.items = []

    def add(self, level, message, extra_tags=''):
        self.items.append((level, str(message)))

    def __iter__(self):
        return iter(self.items)

    def __len__(self):
        return len(self.items)


def _sub_request(request, data):
    sub = copy.copy(request)
    qd = QueryDict(mutable=True)
    for k, v in data.items():
        qd[k] = v
    sub._post = qd
    sub._files = MultiValueDict()
    sub._messages = _Collector()
    sub.method = 'POST'
    return sub


def _name(user):
    if user is None:
        return 'unassigned'
    return user.get_full_name() or user.username


def _closed(t):
    return bool(t.closed_at or (t.status_id and t.status.is_terminal))


def _params(post):
    return {
        'assignee_id': (post.get('assignee_id') or '').strip(),
        'status': (post.get('status') or '').strip(),
        'priority': (post.get('priority') or '').strip(),
        'resolution_summary': (post.get('resolution_summary') or '').strip()[:10000],
        'closure_category': (post.get('closure_category') or '').strip()[:30],
        'target': (post.get('target') or '').strip()[:32],
    }


def plan(request, numbers, action, p):
    """[{number, subject, ticket, outcome: change|skip, detail}] in the order
    selected. Never changes anything."""
    from django.contrib.auth.models import User

    from .closeout import closeout_errors
    from .models import TicketPriority, TicketStatus
    from .views import _can_assign, _eligible_assignees, _org_perm, _scoped_ticket_qs

    scoped = {t.ticket_number: t for t in _scoped_ticket_qs(request).filter(ticket_number__in=numbers)
              .select_related('organization', 'status', 'priority', 'assigned_to')}
    rows = []
    # Targets, resolved once.
    target_user, target_status, target_priority, merge_target, close_status = None, None, None, None, None
    problem = ''
    if action == 'assign':
        if p['assignee_id'] in ('', '0', 'unassigned'):
            target_user = None
        elif p['assignee_id'] == 'me':
            target_user = request.user
        else:
            target_user = User.objects.filter(pk=int(p['assignee_id']) if p['assignee_id'].isdigit() else 0,
                                              is_active=True).first()
            if target_user is None or not _eligible_assignees(None).filter(pk=target_user.pk).exists():
                problem = 'That person cannot be assigned tickets.'
    elif action == 'status':
        target_status = TicketStatus.objects.filter(pk=int(p['status']) if p['status'].isdigit() else 0).first()
        if target_status is None:
            problem = 'Pick a status.'
    elif action == 'priority':
        target_priority = TicketPriority.objects.filter(
            pk=int(p['priority']) if p['priority'].isdigit() else 0).first()
        if target_priority is None:
            problem = 'Pick a priority.'
    elif action == 'close':
        close_status = (TicketStatus.objects.filter(slug='closed').first()
                        or TicketStatus.objects.filter(is_terminal=True).order_by('sort_order').first())
        if close_status is None:
            problem = 'No closed status is set up.'
    elif action == 'merge':
        merge_target = (_scoped_ticket_qs(request).filter(ticket_number=p['target'])
                        .select_related('status').first() if p['target'] else None)
        if merge_target is None:
            problem = 'Pick a ticket to merge into (one you can open).'
        elif _closed(merge_target):
            problem = f'{merge_target.ticket_number} is closed; tickets cannot be merged into it.'
        close_status = (TicketStatus.objects.filter(slug='closed').first()
                        or TicketStatus.objects.filter(is_terminal=True).order_by('sort_order').first())
    else:
        problem = 'Pick an action.'

    for n in numbers:
        t = scoped.get(n)
        row = {'number': n, 'subject': t.subject if t else '', 'ticket': t, 'outcome': 'skip', 'detail': ''}
        rows.append(row)
        if t is None:
            row['detail'] = 'Not found, or outside your access.'
            continue
        row['customer'] = t.organization.name
        if problem:
            row['detail'] = problem
            continue
        if action == 'assign':
            if not _can_assign(request, t.organization):
                row['detail'] = "You can't reassign tickets at this customer."
            elif _closed(t):
                row['detail'] = 'Closed.'
            elif t.assigned_to_id == (target_user.pk if target_user else None):
                row['detail'] = f'Already {"with " + _name(target_user) if target_user else "unassigned"}.'
            else:
                row.update(outcome='change', detail=f'Owner: {_name(t.assigned_to)} → {_name(target_user)}')
        elif action == 'status':
            flag = 'tickets_close' if target_status.is_terminal else 'tickets_edit'
            if not _org_perm(request, t.organization_id, flag):
                row['detail'] = f"Your role doesn't include {'closing' if target_status.is_terminal else 'editing'} tickets at this customer."
            elif _closed(t):
                row['detail'] = 'Closed. Reopen it on the ticket page first.'
            elif t.status_id == target_status.pk:
                row['detail'] = f'Already {target_status.name}.'
            else:
                errs = (closeout_errors(t, target_status, p['resolution_summary'] or t.resolution_summary,
                                        p['closure_category'] or t.closure_category)
                        if target_status.is_terminal else [])
                if errs:
                    row['detail'] = 'Close-out not met: ' + ' '.join(errs)
                else:
                    row.update(outcome='change', detail=f'Status: {t.status.name} → {target_status.name}')
        elif action == 'priority':
            if not _org_perm(request, t.organization_id, 'tickets_edit'):
                row['detail'] = "Your role doesn't include editing tickets at this customer."
            elif _closed(t):
                row['detail'] = 'Closed.'
            elif t.priority_id == target_priority.pk:
                row['detail'] = f'Already {target_priority.code}.'
            else:
                row.update(outcome='change', detail=f'Priority: {t.priority.code} → {target_priority.code} '
                                                    '(SLA deadlines follow the new priority)')
        elif action == 'close':
            if not _org_perm(request, t.organization_id, 'tickets_close'):
                row['detail'] = "Your role doesn't include closing tickets at this customer."
            elif _closed(t):
                row['detail'] = 'Already closed.'
            else:
                errs = closeout_errors(t, close_status, p['resolution_summary'] or t.resolution_summary,
                                       p['closure_category'] or t.closure_category)
                if errs:
                    row['detail'] = 'Close-out not met: ' + ' '.join(errs)
                else:
                    row.update(outcome='change', detail=f'Close ({t.status.name} → {close_status.name})')
        elif action == 'merge':
            if not _org_perm(request, t.organization_id, 'tickets_close'):
                row['detail'] = "Your role doesn't include closing tickets at this customer."
            elif t.pk == merge_target.pk:
                row['detail'] = 'This is the ticket the others merge into.'
            elif _closed(t):
                row['detail'] = 'Already closed.'
            elif t.organization_id != merge_target.organization_id:
                row['detail'] = f'Different customer from {merge_target.ticket_number}.'
            else:
                errs = (closeout_errors(t, close_status, f'Merged into {merge_target.ticket_number}', 'duplicate',
                                        check_time=False) if close_status else [])
                if errs:
                    row['detail'] = 'Cannot merge yet: ' + ' '.join(errs)
                else:
                    row.update(outcome='change',
                               detail=f'Merge into {merge_target.ticket_number}: messages and files move, '
                                      'this ticket closes as a duplicate')
    return rows


def _apply_one(request, action, number, p):
    """Run the single-ticket action. Returns (outcome, detail)."""
    from . import views
    if action == 'merge':
        data, fn = {'target': p['target']}, views.ticket_merge
    else:
        fn = views.ticket_quick_action
        if action == 'assign':
            target = request.user.pk if p['assignee_id'] == 'me' else p['assignee_id']
            data = {'action': 'set_assignee', 'assignee_id': str(target or '')}
        elif action == 'status':
            data = {'action': 'set_status', 'status': p['status'],
                    'resolution_summary': p['resolution_summary'], 'closure_category': p['closure_category']}
        elif action == 'priority':
            data = {'action': 'set_priority', 'priority': p['priority']}
        else:
            data = {'action': 'close', 'resolution_summary': p['resolution_summary'],
                    'closure_category': p['closure_category']}
    sub = _sub_request(request, data)
    try:
        response = fn(sub, number)
    except (PermissionDenied, Http404):
        return 'failed', 'Refused: no permission, or no longer in your access.'
    except ValidationError as exc:
        return 'failed', ' '.join(exc.messages)
    errors = [m for lvl, m in sub._messages if lvl >= message_levels.ERROR]
    if errors:
        return 'failed', ' '.join(errors)
    url = getattr(response, 'url', '') or ''
    if 'closeout=' in url:
        return 'failed', 'Needs the close-out on the ticket page.'
    success = [m for lvl, m in sub._messages if lvl == message_levels.SUCCESS]
    if success:
        return 'changed', ' '.join(success)
    info = ' '.join(m for _lvl, m in sub._messages)
    return 'skipped', info or 'Nothing to change.'


def _safe_next(request):
    from django.utils.http import url_has_allowed_host_and_scheme
    nxt = request.POST.get('next') or ''
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()},
                                               require_https=request.is_secure()):
        return nxt
    return reverse('psa:ticket_list')


@login_required
@require_write
@require_psa_enabled
@require_POST
def ticket_bulk(request):
    from .views import _staff_or_403
    _staff_or_403(request)
    action = request.POST.get('action') or ''
    numbers = []
    for n in request.POST.getlist('ticket'):
        n = n.strip()[:32]
        if n and n not in numbers:
            numbers.append(n)
    numbers = numbers[:MAX_TICKETS]
    p = _params(request.POST)
    back = _safe_next(request)
    if action not in ACTIONS or not numbers:
        return render(request, 'psa/ticket_bulk.html', {
            'mode': 'preview', 'rows': [], 'action_label': ACTIONS.get(action, 'Bulk action'),
            'error': 'Pick at least one ticket and an action.', 'back': back, 'fields': []}, status=400)

    rows = plan(request, numbers, action, p)
    if request.POST.get('bulk_step') != STEP_CONFIRM:
        fields = [('action', action), ('next', back)] + [('ticket', n) for n in numbers]
        fields += [(k, v) for k, v in p.items() if v]
        return render(request, 'psa/ticket_bulk.html', {
            'mode': 'preview', 'rows': rows, 'action': action, 'action_label': ACTIONS[action],
            'change_count': sum(1 for r in rows if r['outcome'] == 'change'),
            'skip_count': sum(1 for r in rows if r['outcome'] == 'skip'),
            'fields': fields, 'back': back, 'params': p,
        })

    results = []
    for r in rows:
        if r['outcome'] != 'change':
            results.append(dict(r, outcome='skipped'))
            continue
        outcome, detail = _apply_one(request, action, r['number'], p)
        results.append(dict(r, outcome=outcome, detail=detail if outcome != 'changed' else r['detail']))
    _audit(request, action, results)
    return render(request, 'psa/ticket_bulk.html', {
        'mode': 'results', 'rows': results, 'action': action, 'action_label': ACTIONS[action], 'back': back,
        'changed_count': sum(1 for r in results if r['outcome'] == 'changed'),
        'skipped_count': sum(1 for r in results if r['outcome'] == 'skipped'),
        'failed_count': sum(1 for r in results if r['outcome'] == 'failed'),
    })


def _audit(request, action, results):
    """One summary entry; each changed ticket also has its own entry from the
    single-ticket action."""
    try:
        from audit.models import AuditLog
        AuditLog.log(user=request.user, action='update', object_type='psa.Ticket', object_id=None,
                     object_repr=f'bulk {action}',
                     description=f'Bulk {ACTIONS[action].lower()}: '
                                 f'{sum(1 for r in results if r["outcome"] == "changed")} changed, '
                                 f'{sum(1 for r in results if r["outcome"] == "skipped")} skipped, '
                                 f'{sum(1 for r in results if r["outcome"] == "failed")} failed',
                     path=request.path,
                     extra_data={'tickets': {r['number']: r['outcome'] for r in results}})
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger('psa').exception('bulk ticket audit failed')
