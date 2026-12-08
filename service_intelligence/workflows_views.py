"""Workflow Intelligence pages (115.7 / 115.8): a ticket's checklist and
process flow, and checklist template management. No AI.

Every ticket is resolved through the PSA ticket scope
(psa.views._scoped_ticket_qs, 404 outside it); every id posted (another
ticket, a template, an article, an attachment, a step, a technician) is
looked up inside what that ticket or user may reach, never trusted.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from core.decorators import require_write
from psa.feature_flags import require_psa_enabled

from . import workflows as wf
from .models import ChecklistTemplate, ChecklistTemplateStep
from .workflows_forms import TemplateForm, TemplateStepForm


def _staff(request):
    from psa.visibility import is_msp_staff
    if not is_msp_staff(request.user):
        raise PermissionDenied('MSP staff only.')


def _ticket(request, ticket_number):
    from psa.views import _scoped_ticket_qs
    _staff(request)
    return get_object_or_404(_scoped_ticket_qs(request), ticket_number=ticket_number)


def _ticket_for_work(request, ticket_number):
    ticket = _ticket(request, ticket_number)
    if not wf.can_work_ticket(request.user, ticket):
        raise PermissionDenied("Your role does not include 'tickets_edit' for this customer.")
    return ticket


def _back(ticket, anchor=''):
    url = reverse('service_intelligence:ticket_checklist', args=[ticket.ticket_number])
    return redirect(url + (f'#{anchor}' if anchor else ''))


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _minutes(value):
    value = (value or '').strip()
    if not value:
        return None
    n = _int(value)
    if n is None or n < 0 or n > 100000:
        raise wf.WorkflowRuleError('Minutes must be a whole number between 0 and 100000.')
    return n


def _bool(request, name):
    return (request.POST.get(name) or '').lower() in ('1', 'true', 'on', 'yes')


def _ticket_items(ticket):
    return list(ticket.checklist_items.select_related(
        'depends_on', 'assigned_to', 'completed_by', 'approved_by', 'evidence_attachment', 'kb_article',
        'asset', 'source_template').prefetch_related('si_subtasks'))


def _assignable(ticket):
    from psa.visibility import msp_technicians
    return [u for u in msp_technicians()[:200] if wf.can_work_ticket(u, ticket)]


# --- ticket checklist --------------------------------------------------------------------

@login_required
@require_psa_enabled
@require_http_methods(['GET'])
def ticket_checklist(request, ticket_number):
    """The ticket's checklist (default) or its read-only process flow
    (?view=flow)."""
    ticket = _ticket(request, ticket_number)
    items = _ticket_items(ticket)
    view = 'flow' if request.GET.get('view') == 'flow' else 'list'
    can_work = wf.can_work_ticket(request.user, ticket)
    ctx = {
        'ticket': ticket,
        'items': wf.ordered_for_display(items),
        'flow': wf.flow_tree(items) if view == 'flow' else None,
        'progress': wf.progress(items),
        'view': view,
        'can_work': can_work,
        'can_approve': wf.can_approve_step(request.user, ticket),
        'can_create_templates': wf.can_create_templates(request.user),
        'is_closed': bool(ticket.status and ticket.status.is_terminal),
        'template_categories': ChecklistTemplate.CATEGORY_CHOICES,
    }
    if can_work and view == 'list':
        ctx.update({
            'templates': list(wf.applicable_templates().order_by('name')),
            'kb_articles': list(wf.kb_articles_for(ticket).only('pk', 'title')[:300]),
            'attachments': list(ticket.attachments.only('pk', 'filename', 'ticket_id')[:100]),
            'technicians': _assignable(ticket),
            'branch_choices': ChecklistTemplateStep.BRANCH_CHOICES,
            'phase_choices': ChecklistTemplateStep._meta.get_field('phase').choices,
        })
        # 115.7 recommendations; 115.10 OPTIONAL AI proposed workflow.
        from . import workflow_generation as wg
        from .models import IntelligenceOutput
        ctx['recommended'] = wf.recommended_templates(ticket)
        ctx['gen'] = wg.switches(request.user, ticket)
        ctx['proposal'] = IntelligenceOutput.objects.filter(
            ticket=ticket, kind=IntelligenceOutput.KIND_WORKFLOW,
            status__in=(IntelligenceOutput.STATUS_PENDING, IntelligenceOutput.STATUS_ACCEPTED)).first()
        if ctx['proposal'] is not None:
            p = ctx['proposal']
            ctx['proposal_needs_answers'] = wg.needs_answers(p.result or {})
            applied = set((p.result or {}).get('applied_items') or [])
            repl = (p.result or {}).get('replacements') or {}
            ctx['proposal_items'] = [
                {'item': i, 'replacement': repl.get(str(i.pk))} for i in items
                if i.pk in applied and i.status == 'pending']
    return render(request, 'service_intelligence/workflows/ticket_checklist.html', ctx)


def perform_step_action(request, ticket, item):
    """Apply the posted change (`action` and its fields) to one step under the
    rules in service_intelligence.workflows. Returns the other steps whose
    state changed (branches). Raises WorkflowRuleError. Shared by the
    checklist page and the visit sheet (115.9), whose offline queue posts the
    same fields later; the caller has resolved `ticket` through the ticket
    scope and checked wf.can_work_ticket."""
    action = request.POST.get('action') or ''
    reason = request.POST.get('reason') or ''
    attachment = None
    att_id = _int(request.POST.get('evidence_attachment'))
    if att_id:
        attachment = ticket.attachments.filter(pk=att_id).first()
        if attachment is None:
            raise wf.WorkflowRuleError('That attachment is not on this ticket.')
    evidence = request.POST.get('evidence_note')
    actual = _minutes(request.POST.get('actual_minutes')) if 'actual_minutes' in request.POST else None
    common = {'evidence_note': evidence, 'evidence_attachment': attachment, 'actual_minutes': actual,
              'customer_acknowledged': True if _bool(request, 'customer_acknowledged') else None}
    if action == 'done':
        return wf.set_step_status(item, 'done', user=request.user, outcome=request.POST.get('outcome') or '',
                                  request=request, **common)
    if action == 'fail':
        return wf.set_step_status(item, 'failed', user=request.user, reason=reason, request=request, **common)
    if action == 'skip':
        return wf.set_step_status(item, 'skipped', user=request.user, reason=reason, request=request)
    if action == 'na':
        return wf.set_step_status(item, 'not_applicable', user=request.user, reason=reason, request=request)
    if action == 'reopen':
        return wf.set_step_status(item, 'pending', user=request.user, request=request)
    if action == 'approve':
        wf.approve_step(item, user=request.user, request=request)
        return []
    if action == 'evidence':
        # Record evidence / acknowledgment / time without settling the step.
        wf.record_details(item, user=request.user, request=request, **common)
        return []
    if action == 'assign':
        assignee = None
        uid = _int(request.POST.get('assigned_to'))
        if uid:
            assignee = next((u for u in _assignable(ticket) if u.pk == uid), None)
            if assignee is None:
                raise wf.WorkflowRuleError("That person cannot work on this customer's tickets.")
        wf.assign_step(item, assignee, user=request.user, request=request)
        return []
    raise wf.WorkflowRuleError('Unknown action.')


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def step_action(request, ticket_number, item_pk):
    """One change to one step: done / fail / skip / na / reopen / approve /
    ack / assign / evidence."""
    ticket = _ticket_for_work(request, ticket_number)
    item = get_object_or_404(ticket.checklist_items.select_related('ticket', 'depends_on'), pk=item_pk)
    try:
        perform_step_action(request, ticket, item)
    except wf.WorkflowRuleError as exc:
        messages.error(request, f'{item.label}: {exc}')
    return _back(ticket, f'step-{item.pk}')


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def step_add(request, ticket_number):
    ticket = _ticket_for_work(request, ticket_number)
    try:
        parent = None
        pid = _int(request.POST.get('depends_on'))
        if pid:
            parent = ticket.checklist_items.filter(pk=pid).first()
            if parent is None:
                raise wf.WorkflowRuleError('That step is not on this ticket.')
        kb = None
        kid = _int(request.POST.get('kb_article'))
        if kid:
            kb = wf.kb_articles_for(ticket).filter(pk=kid).first()
            if kb is None:
                raise wf.WorkflowRuleError('That knowledge base article is not available for this ticket.')
        assignee = None
        uid = _int(request.POST.get('assigned_to'))
        if uid:
            assignee = next((u for u in _assignable(ticket) if u.pk == uid), None)
            if assignee is None:
                raise wf.WorkflowRuleError("That person cannot work on this customer's tickets.")
        item = wf.add_step(
            ticket, user=request.user, request=request, label=request.POST.get('label'),
            depends_on=parent, branch_on=request.POST.get('branch_on') or '',
            description=(request.POST.get('description') or '')[:10000],
            instructions=(request.POST.get('instructions') or '')[:20000],
            rollback_instructions=(request.POST.get('rollback_instructions') or '')[:10000],
            is_required=_bool(request, 'is_required'),
            estimated_minutes=_minutes(request.POST.get('estimated_minutes')),
            requires_evidence=_bool(request, 'requires_evidence'),
            requires_customer_ack=_bool(request, 'requires_customer_ack'),
            requires_approval=_bool(request, 'requires_approval'),
            assigned_to=assignee, kb_article=kb, phase=request.POST.get('phase') or '',
        )
        messages.success(request, f'Added step "{item.label}".')
    except wf.WorkflowRuleError as exc:
        messages.error(request, str(exc))
    return _back(ticket)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def apply_template(request, ticket_number):
    ticket = _ticket_for_work(request, ticket_number)
    template = wf.applicable_templates().filter(pk=_int(request.POST.get('template'))).first()
    if template is None:
        messages.error(request, 'Pick an approved, active template.')
        return _back(ticket)
    try:
        made = wf.apply_template(ticket, template, user=request.user, request=request)
        messages.success(request, f'Added {len(made)} steps from "{template.name}" v{template.version}.')
    except wf.WorkflowRuleError as exc:
        messages.error(request, str(exc))
    return _back(ticket)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def copy_from_ticket(request, ticket_number):
    """Copy another ticket's checklist. The source is looked up in the user's
    ticket scope and must belong to the same customer; the same message is
    shown for a ticket that doesn't exist and one outside that boundary."""
    from psa.views import _scoped_ticket_qs
    ticket = _ticket_for_work(request, ticket_number)
    number = (request.POST.get('source_ticket') or '').strip()[:50]
    source = (_scoped_ticket_qs(request).filter(ticket_number=number,
                                                organization_id=ticket.organization_id).first()
              if number else None)
    if source is None or not wf.can_work_ticket(request.user, source):
        messages.error(request, "No ticket with that number for this customer that you can work on.")
        return _back(ticket)
    try:
        made = wf.copy_from_ticket(ticket, source, user=request.user, request=request)
        messages.success(request, f'Copied {len(made)} steps from {source.ticket_number}.')
    except wf.WorkflowRuleError as exc:
        messages.error(request, str(exc))
    return _back(ticket)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def from_kb(request, ticket_number):
    """Build steps from a KB article: GET proposes one step per numbered or
    bulleted line for review; POST adds the reviewed steps."""
    ticket = _ticket_for_work(request, ticket_number)
    article = wf.kb_articles_for(ticket).filter(
        pk=_int(request.GET.get('article') or request.POST.get('article'))).first()
    if article is None:
        messages.error(request, 'Pick a knowledge base article available for this ticket.')
        return _back(ticket)
    if request.method == 'POST':
        titles = [request.POST.get(f'step_{n}', '') for n in range(wf.MAX_KB_STEPS)
                  if _bool(request, f'include_{n}')]
        try:
            made = wf.add_steps_from_kb(ticket, article, titles, user=request.user,
                                        required=_bool(request, 'is_required'), request=request)
            messages.success(request, f'Added {len(made)} steps from "{article.title}".')
            return _back(ticket)
        except wf.WorkflowRuleError as exc:
            messages.error(request, str(exc))
    steps = wf.kb_steps(article)
    return render(request, 'service_intelligence/workflows/from_kb.html', {
        'ticket': ticket, 'article': article, 'steps': steps,
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def save_as_template(request, ticket_number):
    ticket = _ticket_for_work(request, ticket_number)
    try:
        template = wf.template_from_ticket(ticket, user=request.user, name=request.POST.get('name'),
                                           category=request.POST.get('category') or 'other',
                                           description=request.POST.get('description') or '',
                                           request=request)
    except wf.WorkflowRuleError as exc:
        messages.error(request, str(exc))
        return _back(ticket)
    messages.success(request, f'Saved draft template "{template.name}". An administrator approves it before use.')
    return redirect('service_intelligence:workflow_template_detail', pk=template.pk)


# --- templates -----------------------------------------------------------------------------

def _template_or_404(pk):
    return get_object_or_404(ChecklistTemplate.objects.select_related('created_by', 'approved_by'), pk=pk)


@login_required
@require_psa_enabled
@require_http_methods(['GET'])
def template_list(request):
    _staff(request)
    show = request.GET.get('show') or 'current'
    qs = ChecklistTemplate.objects.select_related('created_by', 'approved_by').order_by('name', '-version')
    if show != 'all':
        qs = qs.exclude(status=ChecklistTemplate.STATUS_RETIRED)
    return render(request, 'service_intelligence/workflows/template_list.html', {
        'templates': list(qs[:500]), 'show': show,
        'can_create': wf.can_create_templates(request.user),
        'can_manage': wf.can_manage_templates(request.user),
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def template_create(request):
    _staff(request)
    if not wf.can_create_templates(request.user):
        raise PermissionDenied('You may not create checklist templates.')
    form = TemplateForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        template = form.save(commit=False)
        template.created_by = request.user
        template.save()
        form.save_m2m()
        wf._audit_template(request.user, template, f'Created template draft "{template.name}"',
                           request=request, action='create')
        messages.success(request, 'Draft created. Add its steps.')
        return redirect('service_intelligence:workflow_template_detail', pk=template.pk)
    return render(request, 'service_intelligence/workflows/template_form.html', {'form': form, 'template': None})


@login_required
@require_psa_enabled
@require_http_methods(['GET'])
def template_detail(request, pk):
    _staff(request)
    template = _template_or_404(pk)
    steps = list(template.steps.select_related('depends_on', 'kb_article'))
    versions = list(ChecklistTemplate.objects.filter(family=template.family)
                    .select_related('approved_by').order_by('-version'))
    # 115.8: the same read-only process flow as on a ticket (?view=flow).
    view = 'flow' if request.GET.get('view') == 'flow' else 'list'
    return render(request, 'service_intelligence/workflows/template_detail.html', {
        'template': template, 'steps': steps, 'versions': versions,
        'view': view, 'flow': wf.flow_tree(steps) if view == 'flow' else None,
        'can_edit': wf.can_edit_template(request.user, template),
        'can_manage': wf.can_manage_templates(request.user),
        'tickets_using': template.ticket_steps.values('ticket_id').distinct().count(),
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def template_edit(request, pk):
    """Edit a draft's name, category and description. An approved or
    retired version is never edited: the user is sent to start a version."""
    _staff(request)
    template = _template_or_404(pk)
    if not wf.can_edit_template(request.user, template):
        raise PermissionDenied('You may not edit this template.')
    if not template.is_draft:
        messages.info(request, 'Approved and retired versions are not edited. Start a new version instead.')
        return redirect('service_intelligence:workflow_template_detail', pk=template.pk)
    form = TemplateForm(request.POST or None, instance=template)
    if request.method == 'POST' and form.is_valid():
        form.save()
        wf._audit_template(request.user, template, f'Edited template draft "{template.name}"', request=request)
        messages.success(request, 'Saved.')
        return redirect('service_intelligence:workflow_template_detail', pk=template.pk)
    return render(request, 'service_intelligence/workflows/template_form.html', {'form': form, 'template': template})


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def template_new_version(request, pk):
    """Start (or open) the draft of the next version — also how an older
    version is restored: its steps become the new draft."""
    _staff(request)
    template = _template_or_404(pk)
    try:
        draft = wf.editable_version(template, user=request.user, request=request)
    except wf.WorkflowRuleError as exc:
        raise PermissionDenied(str(exc))
    if draft.pk != template.pk:
        messages.success(request, f'Editing draft v{draft.version}. Tickets keep the version they started with.')
    return redirect('service_intelligence:workflow_template_detail', pk=draft.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def template_status(request, pk):
    """approve / retire / activate / deactivate (administrators)."""
    _staff(request)
    template = _template_or_404(pk)
    action = request.POST.get('action')
    try:
        if action == 'approve':
            wf.approve_template(template, user=request.user, request=request)
            messages.success(request, f'Approved v{template.version}.')
        elif action == 'retire':
            wf.retire_template(template, user=request.user, request=request)
            messages.success(request, f'Retired v{template.version}.')
        elif action in ('activate', 'deactivate'):
            wf.set_template_active(template, action == 'activate', user=request.user, request=request)
            messages.success(request, 'Saved.')
        else:
            messages.error(request, 'Unknown action.')
    except wf.WorkflowRuleError as exc:
        messages.error(request, str(exc))
    return redirect('service_intelligence:workflow_template_detail', pk=template.pk)


def _draft_for_steps(request, pk):
    _staff(request)
    template = _template_or_404(pk)
    if not wf.can_edit_template(request.user, template):
        raise PermissionDenied('You may not edit this template.')
    if not template.is_draft:
        raise PermissionDenied('Only a draft version is edited; start a new version first.')
    return template


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def template_step_edit(request, pk, step_pk=None):
    template = _draft_for_steps(request, pk)
    step = get_object_or_404(template.steps, pk=step_pk) if step_pk else None
    form = TemplateStepForm(request.POST or None, instance=step, template=template)
    if request.method == 'POST' and form.is_valid():
        obj = form.save(commit=False)
        obj.template = template
        if not obj.depends_on_id:
            obj.branch_on = ''
        if obj.pk is None:
            last = template.steps.order_by('-order').first()
            obj.order = (last.order + 1) if last else 1
        obj.save()
        wf._audit_template(request.user, template, f'{"Edited" if step else "Added"} step "{obj.title}"',
                           request=request)
        messages.success(request, 'Step saved.')
        return redirect('service_intelligence:workflow_template_detail', pk=template.pk)
    return render(request, 'service_intelligence/workflows/template_step_form.html', {
        'form': form, 'template': template, 'step': step,
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def template_step_delete(request, pk, step_pk):
    template = _draft_for_steps(request, pk)
    step = get_object_or_404(template.steps, pk=step_pk)
    for child in step.dependents.all():
        child.depends_on, child.branch_on = None, ''
        child.save(update_fields=['depends_on', 'branch_on'])
    title = step.title
    step.delete()
    wf._audit_template(request.user, template, f'Removed step "{title}"', request=request)
    return redirect('service_intelligence:workflow_template_detail', pk=template.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def template_step_move(request, pk, step_pk):
    template = _draft_for_steps(request, pk)
    steps = list(template.steps.all())
    idx = next((n for n, s in enumerate(steps) if s.pk == step_pk), None)
    if idx is None:
        raise PermissionDenied('Not a step of this template.')
    other = idx - 1 if request.POST.get('direction') == 'up' else idx + 1
    if 0 <= other < len(steps):
        steps[idx], steps[other] = steps[other], steps[idx]
        for n, s in enumerate(steps, 1):
            if s.order != n:
                s.order = n
                s.save(update_fields=['order'])
    return redirect('service_intelligence:workflow_template_detail', pk=template.pk)

