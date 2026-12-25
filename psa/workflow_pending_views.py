"""Workflow rule versions, per-customer overrides and waiting steps (roadmap 91.2, 91.6–91.8).

GET       rules/<pk>/versions/                every stored version of a rule, with what changed
GET/POST  rules/<pk>/overrides/               per-customer switch-off / timer settings of an MSP-wide rule
POST      rules/pending/<pk>/                 action=cancel|resume|approve|reject on a waiting step
POST      t/<ticket_number>/vendor-follow-up/ waiting on vendor + vendor contact + follow-up time

Who
  * Seeing (versions, overrides, steps): MSP staff with psa_manage_workflow_rules
    who can see the rule (psa.workflow_access.visible_rules); overrides and
    steps are further limited to customers in the viewer's client scope.
  * Changing an override, or cancelling, resuming, approving or rejecting a
    step: psa_manage_workflow_rules held at that customer
    (workflow_access.can_edit_org). Out of reach = 404, indistinguishable from
    a missing row. Every change is audited.
  * The vendor follow-up: MSP staff with write access who can see the ticket.
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from .feature_flags import require_psa_enabled

PENDING_SHOWN = 50


def _audit(request, org, object_type, object_id, object_repr, description, action='update', **extra):
    from audit.models import AuditLog
    from core.client_ip import get_client_ip
    AuditLog.log(user=request.user, action=action, organization=org, object_type=object_type,
                 object_id=object_id, object_repr=str(object_repr)[:255], description=description[:1000],
                 ip_address=get_client_ip(request), path=request.path, extra_data=extra or None)


def _manager_or_404(request):
    from . import workflow_access
    from .views._common import _staff_or_403
    _staff_or_403(request)
    if not workflow_access.can_manage(request.user):
        from accounts.role_audit import record_denied
        record_denied(request, workflow_access.PERM)
        raise Http404()


def _visible_rule(request, pk):
    from . import workflow_access
    from .models import WorkflowRule
    return get_object_or_404(
        workflow_access.visible_rules(WorkflowRule.objects.select_related('organization'), request.user), pk=pk)


def _in_scope(user, qs, field='organization_id'):
    from . import workflow_access
    scope = workflow_access.visible_org_ids(user)
    return qs if scope is None else qs.filter(**{f'{field}__in': scope})


# --- versions ---------------------------------------------------------------------------

@login_required
@require_psa_enabled
def workflow_rule_versions(request, pk):
    from . import workflow_versions
    _manager_or_404(request)
    rule = _visible_rule(request, pk)
    versions = list(rule.versions.select_related('created_by').order_by('-number')[:100])
    for i, v in enumerate(versions):
        older = versions[i + 1].definition if i + 1 < len(versions) else {}
        v.changed = workflow_versions.changes(older, v.definition)
        v.run_count = v.runs.count() if i < 20 else None
    return render(request, 'psa/workflow_rule_versions.html', {'rule': rule, 'versions': versions})


# --- per-customer overrides -------------------------------------------------------------

def _override_timer(request, rule):
    """(timer settings, error) posted for a customer's override."""
    from . import workflow_timers, workflow_timing
    timer = {}
    after = (request.POST.get('after') or '').strip()[:40]
    party = (request.POST.get('party') or '').strip()
    if after:
        timer['after'] = after
    if party:
        if party not in workflow_timing.PARTIES:
            return {}, 'Pick tech, customer, vendor or any.'
        timer['party'] = party
    if not timer:
        return {}, ''
    if rule.trigger != 'no_response':
        return {}, 'Only "No reply" rules have timer settings to override.'
    problems = workflow_timers.config_errors('no_response', {**(rule.timer_config or {}), **timer})
    return timer, (problems[0] if problems else '')


def _override_org(request):
    from core.models import Organization
    from . import workflow_access
    try:
        org = Organization.objects.get(pk=int(request.POST.get('organization') or 0), is_active=True)
    except (Organization.DoesNotExist, ValueError):
        raise Http404()
    if not workflow_access.can_edit_org(request.user, org.pk):
        raise Http404()
    return org


def _override_post(request, rule):
    """Create, change or remove one customer's override. Returns an error or ''."""
    from .models import WorkflowRuleOverride
    org = _override_org(request)
    if request.POST.get('action') == 'remove':
        if WorkflowRuleOverride.objects.filter(rule=rule, organization=org).delete()[0]:
            _audit(request, org, 'psa.WorkflowRuleOverride', rule.pk, rule.name,
                   f'Removed the override of workflow rule "{rule.name}" for {org.name}', action='delete')
        return ''
    timer, error = _override_timer(request, rule)
    if error:
        return error
    disabled = request.POST.get('is_disabled') == 'on'
    note = (request.POST.get('note') or '').strip()[:300]
    WorkflowRuleOverride.objects.update_or_create(
        rule=rule, organization=org,
        defaults={'is_disabled': disabled, 'timer_config': timer, 'note': note, 'updated_by': request.user})
    _audit(request, org, 'psa.WorkflowRuleOverride', rule.pk, rule.name,
           f'Workflow rule "{rule.name}" for {org.name}: ' + ('switched off' if disabled else 'on') +
           (f', timer {timer}' if timer else ''), disabled=disabled, timer=timer)
    return ''


@login_required
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def workflow_rule_overrides(request, pk):
    from . import workflow_access
    from .models import WorkflowRuleOverride
    _manager_or_404(request)
    rule = _visible_rule(request, pk)
    if rule.organization_id is not None:
        messages.info(request, 'This rule already applies to one customer only; switch it off there instead.')
        return redirect('psa:workflow_rule_flow', pk=rule.pk)
    if request.method == 'POST':
        error = _override_post(request, rule)
        if error:
            messages.error(request, error)
        else:
            messages.success(request, 'Saved.')
        return redirect('psa:workflow_rule_overrides', pk=rule.pk)
    overrides = _in_scope(request.user, WorkflowRuleOverride.objects.filter(rule=rule)
                          .select_related('organization', 'updated_by').order_by('organization__name'))
    return render(request, 'psa/workflow_rule_overrides.html', {
        'rule': rule, 'overrides': overrides,
        'organizations': workflow_access.editable_organizations(request.user)[:500],
    })


# --- waiting steps ----------------------------------------------------------------------

def pending_for(user, rule):
    """The rule's waiting and recent steps on customers `user` may reach."""
    from .models import WorkflowPendingAction
    qs = WorkflowPendingAction.objects.filter(rule=rule).select_related('ticket', 'decided_by', 'rule_version')
    return _in_scope(user, qs).order_by('-created_at', '-pk')[:PENDING_SHOWN]


def _do_pending(request, row, action, note):
    """Run one person's decision on a step. Returns (ok, message)."""
    from . import workflow_pending
    if action == 'cancel':
        return workflow_pending.cancel(row, request.user, note), 'Step cancelled.'
    if action == 'resume':
        return workflow_pending.resume(row, request.user), 'Step put back; it is checked again before it runs.'
    approved = workflow_pending.decide(row.pk, request.user, action == 'approve', note)
    if approved is None:
        return False, ''
    if action == 'approve':
        workflow_pending.process_one(row.pk)
        return True, 'Approved; the steps after it have run (or are scheduled).'
    return True, 'Rejected; the steps after it will not run.'


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def workflow_pending_action(request, pk):
    from . import workflow_access
    from .models import WorkflowPendingAction
    _manager_or_404(request)
    row = get_object_or_404(_in_scope(request.user, WorkflowPendingAction.objects.select_related(
        'rule', 'ticket', 'organization')), pk=pk)
    if not workflow_access.can_edit_org(request.user, row.organization_id):
        raise Http404()
    action = (request.POST.get('action') or '').strip()
    note = (request.POST.get('note') or '').strip()[:500]
    if action not in ('cancel', 'resume', 'approve', 'reject'):
        messages.error(request, 'Pick cancel, resume, approve or reject.')
        return redirect('psa:workflow_rule_flow', pk=row.rule_id)
    ok, text = _do_pending(request, row, action, note)
    if not ok:
        messages.info(request, 'That step has moved on since the page was loaded; nothing was changed.')
        return redirect('psa:workflow_rule_flow', pk=row.rule_id)
    _audit(request, row.organization, 'psa.WorkflowPendingAction', row.pk,
           f'{row.get_kind_display()} on {row.ticket.ticket_number}',
           f'{action.capitalize()} waiting step {row.step_index + 1} of workflow rule "{row.rule.name}" on ticket '
           f'{row.ticket.ticket_number}' + (f': {note}' if note else ''), action=action)
    messages.success(request, text)
    return redirect('psa:workflow_rule_flow', pk=row.rule_id)


# --- vendor follow-up on a ticket ---------------------------------------------------------

def _parse_local(value):
    from datetime import datetime

    from django.utils import timezone
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError('Pick a valid follow-up date and time.')
    return timezone.make_aware(moment) if timezone.is_naive(moment) else moment


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_vendor_follow_up(request, ticket_number):
    from .views._common import _scoped_ticket_qs, _staff_or_403
    _staff_or_403(request)
    from accounts.permission_utils import has_perm_for_org
    ticket = get_object_or_404(_scoped_ticket_qs(request), ticket_number=ticket_number)
    if not has_perm_for_org(request.user, ticket.organization_id, 'tickets_edit'):
        raise Http404()
    try:
        when = _parse_local((request.POST.get('vendor_follow_up_at') or '').strip())
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect('psa:ticket_detail', ticket_number=ticket.ticket_number)
    ticket.waiting_on_vendor = request.POST.get('waiting_on_vendor') == 'on'
    ticket.vendor_contact = (request.POST.get('vendor_contact') or '').strip()[:200]
    ticket.vendor_ticket_number = (request.POST.get('vendor_ticket_number') or '').strip()[:100]
    ticket.vendor_follow_up_at = when if ticket.waiting_on_vendor else None
    ticket.updated_by = request.user
    ticket.save(update_fields=['waiting_on_vendor', 'vendor_contact', 'vendor_ticket_number',
                               'vendor_follow_up_at', 'updated_by', 'updated_at'])
    _audit(request, ticket.organization, 'psa.Ticket', ticket.pk, ticket.ticket_number,
           f'Vendor follow-up on {ticket.ticket_number}: ' +
           (f'waiting on vendor, follow up {when:%Y-%m-%d %H:%M}' if ticket.waiting_on_vendor and when
            else 'waiting on vendor' if ticket.waiting_on_vendor else 'not waiting on vendor'))
    messages.success(request, 'Vendor follow-up saved.')
    return redirect('psa:ticket_detail', ticket_number=ticket.ticket_number)
