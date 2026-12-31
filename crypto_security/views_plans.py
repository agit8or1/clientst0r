"""Estimates, migration plans, and tickets, projects and quotes made from them (158)."""
from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from tech_access.protected import confirm_identity
from threat_exposure.remediation import ActionUnavailable

from . import access, assist, audit, plans, remediation, switches
from .forms import EstimateForm, PlanForm
from .models import Estimate, Finding, MigrationPlan

VIEW, WORK, APPROVE = 'crypto_view_findings', 'crypto_create_tickets', 'crypto_approve_remediation'
ERRORS = (ValidationError, PermissionDenied, ActionUnavailable)
MADE = {'project': remediation.make_project, 'quote': remediation.make_quote}


def _money(request, perm='crypto_view_costs'):
    return switches.feature_enabled('costs_enabled') and access.has_perm(request.user, request.crypto_org, perm)


def _say(request, exc):
    messages.error(request, exc.messages[0] if isinstance(exc, ValidationError) else str(exc))


def _plan(request, pk):
    return get_object_or_404(MigrationPlan.objects.select_related(
        'organization', 'location', 'created_by', 'approved_by', 'project', 'quote'), organization=request.crypto_org, pk=pk)


# --- estimates ---------------------------------------------------------------------

@access.require_org_perm(WORK)
def estimate_edit(request, org_id, number):
    finding = get_object_or_404(Finding, organization=request.crypto_org, number=number)
    row = Estimate.objects.filter(finding=finding).first() or Estimate(finding=finding)
    form = EstimateForm(request.POST or None, instance=row, finding=finding, money=_money(request, 'crypto_manage_costs'))
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            form.instance.updated_by = request.user
            form.save()
            audit.record(request, 'update', finding, 'Estimate saved', event='crypto_estimate_saved',
                         changes={name: True for name in form.changed_data})
        messages.success(request, 'Saved.')
        return redirect('crypto_security:finding_detail', org_id=org_id, number=number)
    return render(request, 'crypto_security/estimate_form.html', {'org': request.crypto_org, 'finding': finding, 'form': form})


# --- plans -------------------------------------------------------------------------

@access.require_org_perm(VIEW)
def plan_list(request, org_id):
    rows = MigrationPlan.objects.filter(organization=request.crypto_org).select_related('created_by')
    return render(request, 'crypto_security/plan_list.html', {
        'org': request.crypto_org, 'page': Paginator(rows, 50).get_page(request.GET.get('page')),
        'can_edit': access.has_perm(request.user, request.crypto_org, WORK)})


def _default_rate(organization):
    from pricing.services import resolve_labor_rate
    return resolve_labor_rate(client=organization).rate


@access.require_org_perm(WORK)
def plan_edit(request, org_id, pk=None):
    org, money = request.crypto_org, _money(request, 'crypto_manage_costs')
    row = _plan(request, pk) if pk else MigrationPlan(organization=org, created_by=request.user)
    if row.status != MigrationPlan.DRAFT:
        raise Http404('Only a draft can be changed.')
    start = {'hourly_rate': _default_rate(org)} if money and not pk else None
    form = PlanForm(request.POST or None, instance=row, money=money, initial=start)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            saved = form.save()
            audit.record(request, 'update' if pk else 'create', saved, 'Migration plan saved', event='crypto_plan_saved')
        return redirect('crypto_security:plan_detail', org_id=org_id, pk=saved.pk)
    return render(request, 'crypto_security/plan_form.html', {'org': org, 'form': form, 'plan': row if pk else None})


def _draft(plan):
    """What a draft shows: the comparison and the chosen scenario, from today's findings."""
    rows = plans.items(plan)
    compared = plans.scenarios(plan, rows)
    chosen = next(built for key, _label, built in compared if key == plan.scenario)
    return {'compared': [{'label': label, 'chosen': key == plan.scenario, 'plan': built,
                          'soon': sum(len(items) for phase, _l, items in built.phases if phase in ('now', 'd30', 'd90'))}
                         for key, label, built in compared],
            'shown': plans.freeze(plan, chosen, plan.hourly_rate), 'without_hours': chosen.totals['no_hours'],
            'gaps': sum(item.level == 'unknown' for item in rows)}


@access.require_org_perm(VIEW)
def plan_detail(request, org_id, pk):
    plan, org = _plan(request, pk), request.crypto_org
    context = {'org': org, 'plan': plan, 'money': _money(request), 'today': timezone.localdate(),
               'can_edit': access.has_perm(request.user, org, WORK),
               'ai_about': f'plan={plan.pk}', 'ai_kinds': assist.menu(request.user, org, assist.FOR_PLAN),
               'can_approve': access.has_perm(request.user, org, APPROVE)}
    if plan.status == MigrationPlan.DRAFT:
        context.update(_draft(plan))
    else:
        context.update(shown=plan.approved_plan, can_project=remediation.can_create(request.user, org, 'project'),
                       can_quote=context['money'] and remediation.can_create(request.user, org, 'quote'))
    return render(request, 'crypto_security/plan_detail.html', context)


def _make(request, plan, kind):
    made, new = MADE[kind](plan, request.user)
    if new:
        audit.record(request, 'create', plan, f'Made a {kind} from the plan', event=f'crypto_plan_{kind}')
    messages.success(request, f'{kind.capitalize()} {"created" if new else "already exists"}: {made}.')


def _decide(request, plan, action):
    if not access.has_perm(request.user, request.crypto_org, APPROVE):
        raise PermissionDenied('This needs the permission to approve remediation.')
    error = confirm_identity(request) if action == 'approve' else ''
    if error:
        raise ValidationError(error)
    row = plans.approve(plan, request.user) if action == 'approve' else plans.withdraw(plan)
    audit.record(request, 'update', row, f'Migration plan {row.status}', event=f'crypto_plan_{row.status}')


@access.require_org_perm(VIEW)
@require_POST
def plan_action(request, org_id, pk):
    plan, action = _plan(request, pk), request.POST.get('action')
    try:
        with transaction.atomic():
            if action in MADE:
                _make(request, plan, action)
            elif action in ('approve', 'withdraw'):
                _decide(request, plan, action)
    except ERRORS as exc:
        _say(request, exc)
    return redirect('crypto_security:plan_detail', org_id=org_id, pk=pk)


# --- tickets -----------------------------------------------------------------------

def _chosen(request):
    numbers = [int(n) for n in request.POST.getlist('finding')[:remediation.MAX_GROUP + 1]
               if n.isascii() and n.isdigit() and len(n) < 10]
    return list(Finding.objects.filter(organization=request.crypto_org, number__in=numbers))


@access.require_org_perm(VIEW)
@require_POST
def make_tickets(request, org_id):
    """One ticket for the chosen findings: first a preview when there are several, then the ticket."""
    org, rows = request.crypto_org, _chosen(request)
    if not rows:
        messages.error(request, 'Choose at least one finding.')
        return redirect('crypto_security:finding_list', org_id=org_id)
    if len(rows) > 1 and request.POST.get('confirmed') != '1':
        return render(request, 'crypto_security/ticket_preview.html', {
            'org': org, 'rows': [{'finding': row, 'ticket': remediation.open_ticket(row)} for row in rows]})
    try:
        with transaction.atomic():
            ticket, count = remediation.make_ticket(org, rows, request.user)
            audit.record(request, 'create', ticket, f'Ticket for {count} cryptographic findings',
                         event='crypto_ticket_created', organization=org)
    except ERRORS as exc:
        _say(request, exc)
    else:
        messages.success(request, f'Ticket {ticket.ticket_number} created for {count} finding{"s" if count != 1 else ""}.')
    if len(rows) == 1:
        return redirect('crypto_security:finding_detail', org_id=org_id, number=rows[0].number)
    return redirect('crypto_security:finding_list', org_id=org_id)


