"""Pages and endpoints for the later Service Intelligence parts:

  overview                     115.17 the Service Intelligence product page (what each capability does, its
                               switches and where to find it)
  communication_report         115.4  communication quality reporting (+ OPTIONAL AI coaching summary)
  knowledge                    115.12 template success rates, improvement / duplicate suggestions, recurring
                               issues (+ OPTIONAL AI KB suggestions)
  subtask                      115.7  add / tick / untick / remove a step's subtasks
  workflow_*                   115.10 OPTIONAL AI proposed workflow: propose, approve, dismiss, regenerate a step,
                               replacement for a pending step
  closure_ai_review            115.11 OPTIONAL AI closure review (the built-in review is on the readiness page)

Tickets are resolved through the PSA ticket scope (404 outside it); every id
posted is looked up inside that ticket. AI endpoints answer 404 when their
switch is off, like a page that doesn't exist.
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from core.decorators import require_write
from psa.feature_flags import require_psa_enabled

from . import ai_path, branding
from . import workflows as wf


def _staff(request):
    from psa.visibility import is_msp_staff
    if not is_msp_staff(request.user):
        raise Http404()


def _ticket(request, ticket_number):
    from psa.views import _scoped_ticket_qs
    _staff(request)
    return get_object_or_404(_scoped_ticket_qs(request), ticket_number=ticket_number)


def _checklist_url(ticket, anchor=''):
    return reverse('service_intelligence:ticket_checklist', args=[ticket.ticket_number]) + (
        f'#{anchor}' if anchor else '')


# --- 115.17 product page -------------------------------------------------------------------

CAPABILITY_PAGES = {
    'communication': [('Reply rules', 'service_intelligence:communication_rules', 'reply_rules'),
                      ('Communication preferences', 'service_intelligence:communication_preferences',
                       'preferences'),
                      ('Held replies', 'service_intelligence:communication_held', 'reply_rules')],
    'resolution': [('Resolution Intelligence settings', 'service_intelligence:resolution_settings', 'resolution')],
    'workflow': [('Checklist templates', 'service_intelligence:workflow_template_list', 'templates')],
    'field_service': [],
    'quality': [('Closure requirements', 'service_intelligence:quality_policies', 'closure'),
                ('Blocked automatic closes', 'service_intelligence:quality_blocked', 'closure')],
    'insights': [('Communication quality', 'service_intelligence:communication_report', 'quality_reporting'),
                 ('Knowledge reuse', 'service_intelligence:knowledge', 'knowledge')],
}

CAPABILITY_AI = {
    'communication': ('response_analysis', 'quality_scoring', 'response_rewriting'),
    'resolution': ('troubleshooting_suggestions', 'automatic_internal_notes', 'kb_recommendations_ai'),
    'workflow': ('checklist_generation', 'process_flow_generation'),
    'field_service': ('onsite_preparation_ai',),
    'quality': ('closure_review_ai',),
    'insights': ('management_reporting_ai',),
}


@login_required
def overview(request):
    """What Service Intelligence is, capability by capability, with what is
    switched on and where each part lives. MSP staff only."""
    from core.ai_gate import ai_features_enabled
    from .models import ServiceIntelligenceSettings
    from .views import _SWITCH_LABELS
    _staff(request)
    si = ServiceIntelligenceSettings.load()
    ai_on = ai_features_enabled()
    caps = []
    for key, title, text in branding.CAPABILITIES:
        links = []
        for label, name, _help in CAPABILITY_PAGES.get(key, []):
            links.append({'label': label, 'url': reverse(name)})
        switches = [{'label': _SWITCH_LABELS[n], 'on': ai_on and bool(getattr(si, n)),
                     'available': n in ServiceIntelligenceSettings.AVAILABLE_AI_SWITCHES}
                    for n in CAPABILITY_AI.get(key, ())]
        caps.append({'key': key, 'title': title, 'text': text, 'links': links, 'switches': switches,
                     'help_key': next((h for _l, _n, h in CAPABILITY_PAGES.get(key, [])), 'settings')
                     if key != 'field_service' else 'visit'})
    return render(request, 'service_intelligence/overview.html', {
        'capabilities': caps, 'ai_on': ai_on, 'si_name': branding.NAME, 'si_tagline': branding.TAGLINE,
        'si_icon': branding.ICON, 'is_admin': request.user.is_superuser,
    })


# --- 115.4 communication quality reporting ----------------------------------------------------

def _int(v, default=None):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


@login_required
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def communication_report(request):
    from django.contrib.auth import get_user_model
    from core.models import Organization
    from . import communication_reporting as cr
    if not cr.can_view(request.user):
        raise Http404()
    scope = cr.scope_ids(request.user)
    orgs = Organization.objects.filter(is_active=True).order_by('name')
    if scope is not None:
        orgs = orgs.filter(pk__in=scope)
    orgs = list(orgs.only('pk', 'name')[:2000])
    days = _int(request.GET.get('days'), 30)
    days = days if days in (7, 30, 90, 180, 365) else 30
    org_id = _int(request.GET.get('customer') or request.POST.get('customer'))
    if org_id is not None and org_id not in {o.pk for o in orgs}:
        raise Http404()
    tech_id = _int(request.GET.get('technician'))
    data = cr.report(request.user, days=days, organization_id=org_id, technician_id=tech_id)
    org = next((o for o in orgs if o.pk == org_id), None)
    if request.method == 'POST':
        if org is None:
            messages.error(request, 'Choose one customer for an AI coaching summary.')
        else:
            try:
                cr.ai_summary(request.user, org, data)
                messages.success(request, 'AI coaching summary written. Read it as input, not as a verdict.')
            except ai_path.Refused as e:
                messages.error(request, e.message)
        return redirect(reverse('service_intelligence:communication_report')
                        + f'?days={days}' + (f'&customer={org_id}' if org_id else ''))
    from .models import IntelligenceOutput
    summary = None
    ai_ok = False
    if org is not None:
        summary = IntelligenceOutput.objects.filter(kind=IntelligenceOutput.KIND_COACHING, organization=org,
                                                    status=IntelligenceOutput.STATUS_PENDING).first()
        ai_ok = ai_path.available(request.user, 'management_reporting_ai', org)[0]
    from psa.visibility import msp_technicians
    return render(request, 'service_intelligence/insights/communication_report.html', {
        'data': data, 'orgs': orgs, 'org': org, 'days': days, 'technician_id': tech_id,
        'technicians': list(msp_technicians()[:300]),
        'summary': summary, 'ai_ok': ai_ok, 'si_name': branding.NAME, 'si_icon': branding.ICON,
    })


# --- 115.12 knowledge reuse ----------------------------------------------------------------------

@login_required
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def knowledge(request):
    from . import communication_reporting as cr
    from . import knowledge as kn
    from .models import IntelligenceOutput
    _staff(request)
    if not (wf.can_create_templates(request.user) or cr.can_view(request.user)):
        raise Http404()
    recurring = kn.recurring_issues(request.user)
    if request.method == 'POST':
        idx = _int(request.POST.get('group'), -1)
        if not 0 <= idx < len(recurring):
            raise Http404()
        group = recurring[idx]
        try:
            kn.ai_recurring_suggestion(request.user, group['organization'], group['tickets'])
            messages.success(request, 'AI knowledge base suggestions written. Review them before drafting anything.')
        except ai_path.Refused as e:
            messages.error(request, e.message)
        return redirect(reverse('service_intelligence:knowledge') + '#recurring')
    stats = kn.template_stats()
    for i, g in enumerate(recurring):
        g['index'] = i
        g['ai_ok'] = ai_path.available(request.user, 'kb_recommendations_ai', g['organization'])[0]
    scope = cr.scope_ids(request.user)
    ai_outputs = IntelligenceOutput.objects.filter(kind=IntelligenceOutput.KIND_KNOWLEDGE,
                                                   status=IntelligenceOutput.STATUS_PENDING)
    if scope is not None:
        ai_outputs = ai_outputs.filter(organization_id__in=scope)
    return render(request, 'service_intelligence/insights/knowledge.html', {
        'stats': stats, 'suggestions': kn.improvement_suggestions(stats), 'duplicates': kn.duplicate_templates(),
        'recurring': recurring, 'ai_outputs': list(ai_outputs.select_related('organization')[:20]),
        'can_manage': wf.can_manage_templates(request.user), 'si_name': branding.NAME, 'si_icon': branding.ICON,
    })


@login_required
@require_POST
def knowledge_dismiss(request, pk):
    from django.utils import timezone
    from . import communication_reporting as cr
    from .models import IntelligenceOutput
    _staff(request)
    out = get_object_or_404(IntelligenceOutput, pk=pk, kind__in=(IntelligenceOutput.KIND_KNOWLEDGE,
                                                                  IntelligenceOutput.KIND_COACHING))
    scope = cr.scope_ids(request.user)
    if scope is not None and out.organization_id not in scope:
        raise Http404()
    if not (wf.can_create_templates(request.user) or cr.can_view(request.user)):
        raise Http404()
    IntelligenceOutput.objects.filter(pk=out.pk, status=IntelligenceOutput.STATUS_PENDING).update(
        status=IntelligenceOutput.STATUS_DISMISSED, reviewed_by=request.user, reviewed_at=timezone.now())
    allowed = {reverse('service_intelligence:knowledge'), reverse('service_intelligence:communication_report')}
    target = next((u for u in allowed if u == request.POST.get('next')), reverse('service_intelligence:knowledge'))
    return redirect(target)


# --- 115.7 subtasks ------------------------------------------------------------------------------

@login_required
@require_write
@require_psa_enabled
@require_POST
def subtask(request, ticket_number, item_pk):
    from .models import ChecklistSubtask
    ticket = _ticket(request, ticket_number)
    if not wf.can_work_ticket(request.user, ticket):
        raise PermissionDenied("Your role does not include 'tickets_edit' for this customer.")
    item = get_object_or_404(ticket.checklist_items.select_related('ticket'), pk=item_pk)
    action = request.POST.get('action') or ''
    try:
        if action == 'add':
            wf.add_subtask(item, user=request.user, title=request.POST.get('title'),
                           required=request.POST.get('optional') != '1', request=request)
        else:
            sub = get_object_or_404(ChecklistSubtask.objects.select_related('item', 'item__ticket'),
                                    pk=_int(request.POST.get('subtask'), 0), item=item)
            if action in ('done', 'undo'):
                wf.set_subtask_done(sub, action == 'done', user=request.user, request=request)
            elif action == 'delete':
                wf.delete_subtask(sub, user=request.user, request=request)
            else:
                raise wf.WorkflowRuleError('Unknown action.')
    except wf.WorkflowRuleError as e:
        messages.error(request, f'{item.label}: {e}')
    return redirect(_checklist_url(ticket, f'step-{item.pk}'))


# --- 115.10 workflow generation (OPTIONAL AI) ------------------------------------------------------

def _gen_gate(request, ticket):
    from . import workflow_generation as wg
    if not wf.can_work_ticket(request.user, ticket):
        raise PermissionDenied("Your role does not include 'tickets_edit' for this customer.")
    if not wg.switches(request.user, ticket)['generate']:
        raise Http404()


def _proposal(request, ticket, pk):
    from .models import IntelligenceOutput
    return get_object_or_404(IntelligenceOutput, pk=pk, ticket=ticket, kind=IntelligenceOutput.KIND_WORKFLOW)


@login_required
@require_write
@require_psa_enabled
@require_POST
def workflow_propose(request, ticket_number):
    from . import workflow_generation as wg
    ticket = _ticket(request, ticket_number)
    _gen_gate(request, ticket)
    try:
        wg.propose(request.user, ticket)
        messages.success(request, 'Workflow proposed. It changes nothing until you approve it.')
    except ai_path.Refused as e:
        messages.error(request, e.message)
    return redirect(_checklist_url(ticket, 'si-proposal'))


@login_required
@require_write
@require_psa_enabled
@require_POST
def workflow_action(request, ticket_number, pk):
    """approve / dismiss / regenerate_step / suggest / accept_replacement /
    discard_replacement on one proposal."""
    from . import workflow_generation as wg
    ticket = _ticket(request, ticket_number)
    if not wf.can_work_ticket(request.user, ticket):
        raise PermissionDenied("Your role does not include 'tickets_edit' for this customer.")
    output = _proposal(request, ticket, pk)
    action = request.POST.get('action') or ''
    index = -1
    if action.startswith('regenerate_step_'):
        action, index = 'regenerate_step', _int(action[len('regenerate_step_'):], -1)
    ai_actions = ('regenerate_step', 'suggest')
    if action in ai_actions:
        _gen_gate(request, ticket)
    try:
        if action == 'approve':
            items = wg.approve(request.user, output, request.POST.getlist('answer'), request=request)
            messages.success(request, f'{len(items)} step(s) added. Disruptive steps need an approval before '
                                      'they can be completed.')
        elif action == 'dismiss':
            wg.dismiss(request.user, output)
            messages.info(request, 'Proposal dismissed.')
        elif action == 'regenerate_step':
            wg.regenerate_step(request.user, output, index)
            messages.success(request, 'Step regenerated; the other steps are unchanged.')
        elif action == 'suggest':
            wg.suggest_replacement(request.user, output, _int(request.POST.get('item'), 0))
            messages.success(request, 'A regenerated text is waiting for your decision.')
        elif action == 'accept_replacement':
            wg.accept_replacement(request.user, output, _int(request.POST.get('item'), 0), request=request)
            messages.success(request, 'Step updated.')
        elif action == 'discard_replacement':
            wg.discard_replacement(request.user, output, _int(request.POST.get('item'), 0))
        else:
            raise Http404()
    except ai_path.Refused as e:
        messages.error(request, e.message)
    return redirect(_checklist_url(ticket, 'si-proposal'))


# --- 115.11 closure review (OPTIONAL AI part) -------------------------------------------------------

@login_required
@require_psa_enabled
@require_POST
def closure_ai_review(request, ticket_number):
    from . import closure_review as cr
    ticket = _ticket(request, ticket_number)
    if not cr.ai_available(request.user, ticket):
        raise Http404()
    url = reverse('service_intelligence:quality_ticket', args=[ticket.ticket_number]) + '#closure-review'
    if request.POST.get('action') == 'dismiss':
        out = cr.latest_ai_review(ticket)
        if out is not None:
            cr.dismiss(request.user, out)
        return redirect(url)
    try:
        cr.ai_review(request.user, ticket)
        messages.success(request, 'AI closure review written. It is advice only; the closure requirements decide.')
    except ai_path.Refused as e:
        messages.error(request, e.message)
    return redirect(url)
