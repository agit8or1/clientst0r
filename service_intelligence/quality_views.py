"""115.11 Quality Intelligence pages: closure requirement policies (with the
configuration preview) and a ticket's closure readiness (record what the
requirements need, approve, override with a reason).

MSP staff only. Policy administration and overrides need
service_intelligence.quality.OVERRIDE_PERMISSION; rules that reach every
customer (installation, queue, category, priority) need it for every customer.
Tickets are always resolved through the caller's own ticket scope (404
outside it), so nobody reads or overrides another customer's ticket.
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from core.decorators import require_write
from psa.feature_flags import require_psa_enabled
from service_intelligence import quality
from service_intelligence.models.quality import (
    REQUIREMENT_CHOICES, REQUIREMENT_KEYS, SCOPE_CHOICES, SCOPE_CUSTOMER, SCOPE_INSTALLATION, SCOPE_PRECEDENCE,
    SCOPE_TARGET_FIELD, ClosureRequirementPolicy, TicketClosureRecord,
)


def _staff_or_403(request):
    from psa.visibility import is_msp_staff
    if not is_msp_staff(request.user):
        raise PermissionDenied('MSP staff only.')


def _require_manager(request):
    _staff_or_403(request)
    if not quality.can_manage_policies(request.user):
        raise PermissionDenied('You may not manage closure requirements.')


def _reach(user):
    """None = every customer, else the set of customer ids the user may set
    customer rules for."""
    from accounts.permission_utils import orgs_with_perm
    return orgs_with_perm(user, quality.OVERRIDE_PERMISSION)


def _may_edit_policy(user, policy_scope, org_id):
    reach = _reach(user)
    if reach is None:
        return True
    return policy_scope == SCOPE_CUSTOMER and org_id in reach


def _visible_policies(user):
    """Every rule, except customer rules for customers outside the user's reach."""
    from django.db.models import Q
    qs = ClosureRequirementPolicy.objects.select_related(
        'organization', 'queue', 'ticket_type', 'priority', 'updated_by')
    reach = _reach(user)
    if reach is not None:
        qs = qs.filter(~Q(scope=SCOPE_CUSTOMER) | Q(organization_id__in=reach))
    return qs


def _write_on_post(view):
    """core.decorators.require_write (read-only roles can't change
    anything), applied to POST only so read-only staff can still look."""
    from functools import wraps
    guarded = require_write(view)

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if request.method == 'POST':
            return guarded(request, *args, **kwargs)
        return view(request, *args, **kwargs)
    return wrapper


def _form_choices(user):
    from core.models import Organization
    from psa.models import Queue, TicketPriority, TicketType
    reach = _reach(user)
    orgs = Organization.objects.filter(is_active=True).order_by('name')
    if reach is not None:
        orgs = orgs.filter(pk__in=reach)
    return {
        'scope_choices': SCOPE_CHOICES if reach is None else [c for c in SCOPE_CHOICES if c[0] == SCOPE_CUSTOMER],
        'requirement_choices': REQUIREMENT_CHOICES,
        'organizations': list(orgs.only('pk', 'name')),
        'queues': list(Queue.objects.order_by('name').only('pk', 'name')),
        'ticket_types': list(TicketType.objects.order_by('name').only('pk', 'name')),
        'priorities': list(TicketPriority.objects.order_by('sort_order', 'code').only('pk', 'code', 'name')),
    }


def _int(value):
    value = (value or '').strip()
    return int(value) if value.isdigit() else None


def _apply_post(policy, post):
    """Fill `policy` from the form; returns it (unsaved)."""
    scope = (post.get('scope') or '').strip()
    if scope not in dict(SCOPE_CHOICES):
        raise ValidationError('Pick a scope.')
    policy.scope = scope
    policy.organization_id = policy.queue_id = policy.ticket_type_id = policy.priority_id = None
    field = SCOPE_TARGET_FIELD[scope]
    if field:
        setattr(policy, f'{field}_id', _int(post.get(field)))
    requirement = (post.get('requirement') or '').strip()
    if requirement not in REQUIREMENT_KEYS:
        raise ValidationError('Pick a requirement.')
    policy.requirement = requirement
    policy.enabled = post.get('enabled') == 'on'
    policy.mandatory = post.get('mandatory') == 'on' and scope == SCOPE_INSTALLATION
    policy.guidance = (post.get('guidance') or '').strip()[:500]
    policy.full_clean(validate_unique=False)
    return policy


def _duplicate(policy):
    qs = ClosureRequirementPolicy.objects.filter(
        scope=policy.scope, requirement=policy.requirement, organization_id=policy.organization_id,
        queue_id=policy.queue_id, ticket_type_id=policy.ticket_type_id, priority_id=policy.priority_id)
    if policy.pk:
        qs = qs.exclude(pk=policy.pk)
    return qs.exists()


def _audit_policy(request, policy, verb):
    from audit.models import AuditLog
    from core.client_ip import get_client_ip
    AuditLog.log(
        user=request.user, action='delete' if verb == 'deleted' else ('create' if verb == 'created' else 'update'),
        organization=policy.organization if policy.scope == SCOPE_CUSTOMER else None,
        object_type='service_intelligence.ClosureRequirementPolicy', object_id=policy.pk,
        object_repr=str(policy)[:255],
        description=f'Closure requirement {verb}: {policy}',
        ip_address=get_client_ip(request), path=request.path,
        extra_data={'scope': policy.scope, 'requirement': policy.requirement, 'enabled': policy.enabled,
                    'mandatory': policy.mandatory},
    )


def _save_policy(request, policy, verb):
    try:
        _apply_post(policy, request.POST)
    except ValidationError as exc:
        for msg in exc.messages:
            messages.error(request, msg)
        return False
    if not _may_edit_policy(request.user, policy.scope, policy.organization_id):
        raise PermissionDenied('Rules for every customer need this permission for every customer.')
    if _duplicate(policy):
        messages.error(request, 'That requirement already has a rule at this scope; edit it instead.')
        return False
    policy.updated_by = request.user
    if not policy.pk:
        policy.created_by = request.user
    try:
        with transaction.atomic():
            policy.save()
    except IntegrityError:
        messages.error(request, 'That requirement already has a rule at this scope; edit it instead.')
        return False
    _audit_policy(request, policy, verb)
    messages.success(request, f'Closure requirement {verb}: {policy}.')
    return True


@login_required
@_write_on_post
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def policy_list(request):
    _require_manager(request)
    if request.method == 'POST':
        _save_policy(request, ClosureRequirementPolicy(), 'created')
        return redirect('service_intelligence:quality_policies')
    rows = sorted(_visible_policies(request.user),
                  key=lambda p: (dict((k, i) for i, (k, _) in enumerate(REQUIREMENT_CHOICES))[p.requirement],
                                 SCOPE_PRECEDENCE[::-1].index(p.scope), p.pk))
    ctx = {
        'policies': rows,
        'every_customer': _reach(request.user) is None,
        'precedence': [dict(SCOPE_CHOICES)[s] for s in SCOPE_PRECEDENCE],
        'not_overridable': [dict(REQUIREMENT_CHOICES)[k] for k in sorted(quality.NOT_OVERRIDABLE)],
        'min_resolution_chars': quality.MIN_RESOLUTION_CHARS,
        'form': {'enabled': True},
    }
    ctx.update(_form_choices(request.user))
    return render(request, 'service_intelligence/quality/policies.html', ctx)


def _policy_for(request, pk):
    policy = get_object_or_404(ClosureRequirementPolicy.objects.select_related('organization'), pk=pk)
    if not _may_edit_policy(request.user, policy.scope, policy.organization_id):
        raise Http404
    return policy


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def policy_edit(request, pk):
    _require_manager(request)
    policy = _policy_for(request, pk)
    if request.method == 'POST':
        if _save_policy(request, policy, 'updated'):
            return redirect('service_intelligence:quality_policies')
        policy.refresh_from_db()
    ctx = {'policy': policy, 'form': policy}
    ctx.update(_form_choices(request.user))
    return render(request, 'service_intelligence/quality/policy_edit.html', ctx)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def policy_delete(request, pk):
    _require_manager(request)
    policy = _policy_for(request, pk)
    label = str(policy)
    _audit_policy(request, policy, 'deleted')
    policy.delete()
    messages.success(request, f'Closure requirement removed: {label}.')
    return redirect('service_intelligence:quality_policies')


def _scoped_ticket(request, ticket_number):
    from psa.views import _scoped_ticket_qs
    return get_object_or_404(_scoped_ticket_qs(request), ticket_number=ticket_number)


@login_required
@require_psa_enabled
@require_http_methods(['GET'])
def policy_preview(request):
    """Configuration preview: which requirements apply to a ticket and where
    each comes from."""
    _require_manager(request)
    number = (request.GET.get('ticket') or '').strip()
    ticket = resolved = status = None
    if number:
        from psa.views import _scoped_ticket_qs
        ticket = _scoped_ticket_qs(request).filter(ticket_number=number).first()
        if ticket is None:
            messages.error(request, f'No ticket {number} in your scope.')
        else:
            resolved = list(quality.resolve_policy(ticket).values())
            status = {r['key']: r['state'] for r in quality.closure_status(ticket, request.user)}
    return render(request, 'service_intelligence/quality/preview.html', {
        'number': number, 'ticket': ticket, 'resolved': resolved, 'status': status or {},
        'precedence': [dict(SCOPE_CHOICES)[s] for s in SCOPE_PRECEDENCE],
    })


def _ticket_url(ticket, anchor=''):
    return reverse('service_intelligence:quality_ticket', kwargs={'ticket_number': ticket.ticket_number}) + anchor


@login_required
@_write_on_post
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def ticket_readiness(request, ticket_number):
    """A ticket's closure readiness: every requirement, its source, what is
    missing, and the forms that record it."""
    _staff_or_403(request)
    ticket = _scoped_ticket(request, ticket_number)
    if request.method == 'POST':
        return _readiness_post(request, ticket)
    record = TicketClosureRecord.objects.filter(ticket=ticket).select_related(
        'root_cause_by', 'customer_confirmed_by', 'supervisor_approved_by', 'documentation_updated_by',
        'post_test_by').first() or TicketClosureRecord(ticket=ticket)
    rows = quality.closure_status(ticket, request.user)
    overrides = quality.active_overrides(ticket, record)
    from accounts.permission_utils import user_has_org_perm
    from . import closure_review  # 115.11 closure review (built-in; OPTIONAL AI)
    ai_review_ok = closure_review.ai_available(request.user, ticket)
    return render(request, 'service_intelligence/quality/ticket.html', {
        'review': closure_review.builtin_review(ticket),
        'ai_review': closure_review.latest_ai_review(ticket) if ai_review_ok else None,
        'ai_review_ok': ai_review_ok,
        'ticket': ticket, 'record': record, 'rows': rows,
        'missing': [r for r in rows if r['state'] == 'missing'],
        'overridable_missing': [r for r in rows if r['state'] == 'missing' and r['overridable']],
        'overrides': overrides,
        'can_edit': user_has_org_perm(request.user, ticket.organization_id, 'tickets_edit'),
        'can_override': quality.can_override(request.user, ticket),
        'can_approve': quality.can_approve(request.user, ticket),
        'approval_in_cycle': record.in_cycle(record.supervisor_approved_at),
        'confirmed_in_cycle': record.in_cycle(record.customer_confirmed_at),
        'test_in_cycle': record.in_cycle(record.post_test_at),
    })


def _readiness_post(request, ticket):
    from accounts.permission_utils import user_has_org_perm
    action = (request.POST.get('action') or '').strip()
    user = request.user
    now = timezone.now()

    if action == 'override':
        try:
            quality.record_override(ticket, user, request.POST.getlist('requirements'),
                                    request.POST.get('reason'), request=request)
        except ValueError as exc:
            messages.error(request, str(exc))
            return redirect(_ticket_url(ticket, '#override'))
        messages.success(request, 'Override recorded. The ticket can be closed without those requirements.')
        return redirect(_ticket_url(ticket))

    if action == 'supervisor_approval':
        if not quality.can_approve(user, ticket):
            raise PermissionDenied('You may not approve closing this ticket.')
    elif action in ('root_cause', 'documentation', 'customer_confirmed', 'post_test'):
        if not user_has_org_perm(user, ticket.organization_id, 'tickets_edit'):
            raise PermissionDenied("You don't have permission to edit this ticket.")
    else:
        messages.error(request, 'Unknown action.')
        return redirect(_ticket_url(ticket))

    note = (request.POST.get('note') or '').strip()
    record, _ = TicketClosureRecord.objects.get_or_create(ticket=ticket)
    if action == 'root_cause':
        text = (request.POST.get('root_cause') or '').strip()
        record.root_cause = text[:10000]
        record.root_cause_by = user if text else None
        record.root_cause_at = now if text else None
        fields = ['root_cause', 'root_cause_by', 'root_cause_at']
        done = 'Root cause saved.' if text else 'Root cause cleared.'
    elif action == 'documentation':
        if not note:
            messages.error(request, 'Say what documentation was updated.')
            return redirect(_ticket_url(ticket, '#req-documentation_updated'))
        record.documentation_note = note[:1000]
        record.documentation_updated_by = user
        record.documentation_updated_at = now
        fields = ['documentation_note', 'documentation_updated_by', 'documentation_updated_at']
        done = 'Documentation update recorded.'
    elif action == 'customer_confirmed':
        if not note:
            messages.error(request, 'Say how the customer confirmed (who, when, by what means).')
            return redirect(_ticket_url(ticket, '#req-customer_confirmed'))
        record.customer_confirmation_note = note[:1000]
        record.customer_confirmed_by = user
        record.customer_confirmed_at = now
        fields = ['customer_confirmation_note', 'customer_confirmed_by', 'customer_confirmed_at']
        done = 'Customer confirmation recorded.'
    elif action == 'post_test':
        passed = request.POST.get('passed') == 'on'
        if not note:
            messages.error(request, 'Describe the test and its result.')
            return redirect(_ticket_url(ticket, '#req-post_resolution_test'))
        record.post_test_note = note[:1000]
        record.post_test_passed = passed
        record.post_test_by = user
        record.post_test_at = now
        fields = ['post_test_note', 'post_test_passed', 'post_test_by', 'post_test_at']
        done = 'Post-resolution test recorded' + (' (passed).' if passed else ' (failed).')
    else:  # supervisor_approval
        record.supervisor_approval_note = note[:1000]
        record.supervisor_approved_by = user
        record.supervisor_approved_at = now
        fields = ['supervisor_approval_note', 'supervisor_approved_by', 'supervisor_approved_at']
        done = 'Closure approved.'
    record.save(update_fields=fields + ['updated_at'])
    quality.audit_record_change(
        request, ticket, f'{done.rstrip(".")} on {ticket.ticket_number}',
        {'event': f'closure_{action}', 'note': note[:500]})
    messages.success(request, done)
    return redirect(_ticket_url(ticket))


BLOCKED_CLOSE_DAYS = 90
BLOCKED_CLOSE_ROWS = 200


@login_required
@require_psa_enabled
@require_http_methods(['GET'])
def blocked_closes(request):
    """115.18: open tickets an automatic close (customer follow-up, alert
    recovery, connected application recovery) left open because closure
    requirements were not met, in the current closure cycle, newest first.

    MSP staff; tickets come from the caller's own ticket scope, so nobody
    sees another customer's tickets. A ticket drops off once it is closed
    (by a person, or by the automatic close once the requirements are met)
    or reopened into a new cycle."""
    from datetime import timedelta

    from audit.models import AuditLog
    from psa.views import _scoped_ticket_qs
    _staff_or_403(request)
    since = timezone.now() - timedelta(days=BLOCKED_CLOSE_DAYS)
    entries = list(AuditLog.objects.filter(
        object_type='psa.Ticket', extra_data__event=quality.AUTOMATIC_CLOSE_EVENT, timestamp__gte=since,
    ).order_by('-timestamp').values('object_id', 'timestamp', 'extra_data')[:5000])
    ids = {e['object_id'] for e in entries if e['object_id']}
    tickets = {t.pk: t for t in _scoped_ticket_qs(request).filter(pk__in=ids).exclude(
        status__is_terminal=True).select_related('organization', 'status')}
    cycles = dict(TicketClosureRecord.objects.filter(ticket_id__in=list(tickets)).values_list(
        'ticket_id', 'cycle_started_at'))
    labels = dict(REQUIREMENT_CHOICES)
    labels['unavailable'] = 'Closure requirements could not be checked'
    rows, seen = [], set()
    for e in entries:
        ticket = tickets.get(e['object_id'])
        extra = e['extra_data'] or {}
        source = extra.get('source') or ''
        if ticket is None or (ticket.pk, source) in seen:
            continue
        cycle = cycles.get(ticket.pk)
        if cycle is not None and e['timestamp'] < cycle:
            continue
        seen.add((ticket.pk, source))
        rows.append({
            'ticket': ticket, 'at': e['timestamp'],
            'source': quality.AUTOMATIC_CLOSE_SOURCES.get(source, source or 'automatic close'),
            'requirements': [labels.get(k, k) for k in extra.get('requirements') or []],
            'readiness_url': _ticket_url(ticket),
        })
        if len(rows) >= BLOCKED_CLOSE_ROWS:
            break
    return render(request, 'service_intelligence/quality/blocked.html', {
        'rows': rows, 'days': BLOCKED_CLOSE_DAYS, 'limit': BLOCKED_CLOSE_ROWS,
        'can_manage': quality.can_manage_policies(request.user),
    })
