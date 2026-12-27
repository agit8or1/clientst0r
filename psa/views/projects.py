"""Projects, project tasks, project templates and the timeline."""
# Moved verbatim from psa/views.py (roadmap 153.70); every name stays importable from psa.views.
from django.contrib.auth.decorators import login_required
from ..feature_flags import require_psa_enabled
from core.middleware import get_request_organization
from django.shortcuts import render, get_object_or_404, redirect
from ..models import Project
from core.tenancy import is_cross_tenant_user
from core.decorators import require_write
from django.views.decorators.http import require_http_methods
from audit.models import AuditLog
from django.contrib import messages
from django.utils import timezone
from ._common import (
    _can_assign, _client_ip, _customer_orgs, _eligible_assignees, _for_customer, _may_see_margin, _require_org_perm,
    _require_write_at,
)


# ---------------------------------------------------------------------------
# Phase 3 — Projects, Recurring Tickets, KB linking, Approvals
# ---------------------------------------------------------------------------


@login_required
@require_psa_enabled
def project_list(request):
    """Tenant-scoped list of PSA projects with status filter."""
    org = get_request_organization(request)
    qs = Project.objects.select_related('client_org', 'owner')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # Global View: every-customer reach only
        qs = qs.none()
    status = request.GET.get('status')
    if status in {'planning', 'active', 'on_hold', 'completed', 'cancelled'}:
        qs = qs.filter(status=status)
    return render(request, 'psa/project_list.html', {
        'projects': qs.order_by('-created_at')[:200],
        'status_filter': status or '',
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def project_form(request, pk=None):
    from core.models import Organization
    if pk:
        item = get_object_or_404(_for_customer(request, Project.objects.all()), pk=pk)
        _require_write_at(request, item.organization_id)
        org = item.organization
    else:
        item = None
        org = get_request_organization(request)

    client_orgs = _customer_orgs(request).filter(is_active=True).order_by('name')

    def _render(selected_org_id=None):
        # v3.17.129 — admin-only Owner picker. Show eligible techs for
        # whichever org is currently picked (falls back to current org or
        # the project's saved org).
        scope_org_id = (selected_org_id if selected_org_id is not None
                        else (item.organization_id if item else (org.pk if org else None)))
        scope_org = None
        if scope_org_id:
            scope_org = _customer_orgs(request).filter(pk=scope_org_id).first()
        can_assign = _can_assign(request, scope_org) if scope_org else (
            request.user.is_superuser or getattr(request, 'is_staff_user', False)
        )
        eligible_assignees = _eligible_assignees(scope_org).select_related('profile') if can_assign else []
        return render(request, 'psa/project_form.html', {
            'item': item,
            'client_orgs': client_orgs,
            'status_choices': Project.STATUS_CHOICES,
            'selected_client_org_id': scope_org_id,
            'can_assign': can_assign,
            'eligible_assignees': eligible_assignees,
        })

    if request.method == 'POST':
        posted_org_id = (request.POST.get('client_org_id') or '').strip()
        if posted_org_id:
            try:
                item_org = _customer_orgs(request).get(pk=int(posted_org_id), is_active=True)
            except (Organization.DoesNotExist, ValueError, TypeError):
                messages.error(request, 'Invalid client.')
                return _render()
        else:
            item_org = org

        if item_org is None:
            messages.error(request, 'Please choose a client for this project.')
            return _render()

        client_org_id = request.POST.get('client_org') or ''
        client_org = (_customer_orgs(request).filter(pk=client_org_id).first() if client_org_id else None)
        _require_write_at(request, item_org, client_org)

        name = (request.POST.get('name') or '').strip()
        if not name:
            messages.error(request, 'Name is required.')
            return _render(selected_org_id=item_org.pk)
        if item is None:
            item = Project(organization=item_org, name=name)
        else:
            item.organization = item_org
            item.name = name
        item.description = (request.POST.get('description') or '').strip()
        item.status = request.POST.get('status') or 'planning'
        item.start_date = request.POST.get('start_date') or None
        item.due_date = request.POST.get('due_date') or None
        item.is_billable = request.POST.get('is_billable') == 'on'
        try:
            item.estimated_hours = request.POST.get('estimated_hours') or None
        except (TypeError, ValueError):
            item.estimated_hours = None
        # Phase 35.2 (v3.17.549) — budget. Blank clears the budget; 0 is a
        # real (if unusual) budget and is kept, so `.strip()` decides rather
        # than falsiness.
        for field in ('budget_hours', 'budget_amount'):
            raw = (request.POST.get(field) or '').strip()
            try:
                setattr(item, field, raw if raw else None)
            except (TypeError, ValueError):
                setattr(item, field, None)
        # Phase 35.6 (v3.17.555) — billing type and fixed fee.
        billing_type = request.POST.get('billing_type')
        if billing_type in dict(Project.BILLING_TYPES):
            item.billing_type = billing_type
        fee_raw = (request.POST.get('fixed_fee_amount') or '').strip()
        try:
            item.fixed_fee_amount = fee_raw if fee_raw else None
        except (TypeError, ValueError):
            item.fixed_fee_amount = None
        warn_raw = (request.POST.get('budget_warn_at_percent') or '').strip()
        try:
            item.budget_warn_at_percent = max(1, min(int(warn_raw), 100)) if warn_raw else 80
        except (TypeError, ValueError):
            item.budget_warn_at_percent = 80
        item.client_org = client_org
        # v3.17.129 — admins can choose an owner; otherwise default to creator.
        owner_id = (request.POST.get('owner_id') or '').strip()
        if owner_id and _can_assign(request, item_org):
            from django.contrib.auth.models import User
            try:
                cand = User.objects.get(pk=int(owner_id), is_active=True)
                eligible_ids = set(_eligible_assignees(item_org).values_list('id', flat=True))
                if cand.id in eligible_ids:
                    item.owner = cand
            except (User.DoesNotExist, ValueError, TypeError):
                pass
        if not item.owner_id:
            item.owner = request.user
        item.save()

        AuditLog.log(
            user=request.user, action='update' if pk else 'create',
            organization=item_org,
            object_type='psa.Project', object_id=item.pk,
            object_repr=item.name,
            description=f'{"Updated" if pk else "Created"} PSA project "{item.name}"',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Saved "{item.name}".')
        return redirect('psa:project_detail', pk=item.pk)

    return _render()


@login_required
@require_psa_enabled
def project_detail(request, pk):
    org = get_request_organization(request)
    qs = Project.objects.select_related('client_org', 'owner')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    item = get_object_or_404(qs, pk=pk)
    tickets = item.tickets.select_related('status', 'priority').order_by('-created_at')[:100]
    tasks = item.tasks.select_related('assigned_to').order_by('sort_order', 'created_at')
    from ..models import ProjectTask
    # v3.17.129 — surface assignee picker on tasks for admins of the
    # project's org.
    can_assign = _can_assign(request, item.organization)
    eligible_assignees = _eligible_assignees(item.organization).select_related('profile') if can_assign else []
    # Phase 35.1 (v3.17.548) — templates available to apply to this project.
    from ..models import ProjectTemplate
    templates = ProjectTemplate.objects.filter(
        organization=item.organization, is_active=True).order_by('name')
    return render(request, 'psa/project_detail.html', {
        'item': item,
        'tickets': tickets,
        'tasks': tasks,
        'task_status_choices': ProjectTask.STATUS_CHOICES,
        'can_assign': can_assign,
        'eligible_assignees': eligible_assignees,
        'project_templates': templates,
        # Phase 35.2 (v3.17.549) — budget vs actuals.
        'budget': item.budget_summary(),
        # Phase 35.3 (v3.17.553) — revenue, cost and margin: provider cost
        # data, so MSP staff whose role includes view_profitability for
        # this customer only — never a customer user.
        'profit': item.profitability() if _may_see_margin(request, item.organization_id) else None,
        # Phase 35.6 (v3.17.555) — what is waiting to be billed.
        'billable': item.billable_summary(),
        'billing_types': Project.BILLING_TYPES,
    })


# ---------------------------------------------------------------------------
# Project tasks (Workstream 3 expansion)
# ---------------------------------------------------------------------------


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def project_task_add(request, pk):
    org = get_request_organization(request)
    qs = Project.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    project = get_object_or_404(qs, pk=pk)

    title = (request.POST.get('title') or '').strip()
    if not title:
        messages.error(request, 'Task title is required.')
        return redirect('psa:project_detail', pk=project.pk)

    # v3.17.129 — admins can pick the task's assignee from any eligible tech
    # in the project's org (falls back to creator-assignment if not allowed).
    initial_assignee = None
    posted_assignee = (request.POST.get('assigned_to') or '').strip()
    if posted_assignee and _can_assign(request, project.organization):
        from django.contrib.auth.models import User
        try:
            cand = User.objects.get(pk=int(posted_assignee), is_active=True)
            eligible_ids = set(
                _eligible_assignees(project.organization).values_list('id', flat=True)
            )
            if cand.id in eligible_ids:
                initial_assignee = cand
        except (User.DoesNotExist, ValueError, TypeError):
            pass

    from ..models import ProjectTask
    ProjectTask.objects.create(
        project=project,
        title=title[:300],
        description=(request.POST.get('description') or '').strip()[:5000],
        is_milestone=request.POST.get('is_milestone') == 'on',
        due_date=request.POST.get('due_date') or None,
        created_by=request.user,
        assigned_to=initial_assignee,
        sort_order=project.tasks.count(),
    )
    messages.success(request, f'Added task "{title}".')
    return redirect('psa:project_detail', pk=project.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def project_task_update(request, task_pk):
    from ..models import ProjectTask
    org = get_request_organization(request)
    qs = ProjectTask.objects.select_related('project')
    if org is not None:
        qs = qs.filter(project__organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    task = get_object_or_404(qs, pk=task_pk)

    new_status = request.POST.get('status')
    changed = False
    if new_status in {'todo', 'in_progress', 'blocked', 'done', 'cancelled'}:
        task.status = new_status
        changed = True
    # v3.17.129 — admins can reassign a project task. Posting `assigned_to`
    # with empty value clears the assignee.
    if 'assigned_to' in request.POST and _can_assign(request, task.project.organization):
        from django.contrib.auth.models import User
        posted = (request.POST.get('assigned_to') or '').strip()
        if posted in ('', '0', 'unassigned'):
            task.assigned_to = None
            changed = True
        else:
            try:
                cand = User.objects.get(pk=int(posted), is_active=True)
                eligible_ids = set(
                    _eligible_assignees(task.project.organization).values_list('id', flat=True)
                )
                if cand.id in eligible_ids:
                    task.assigned_to = cand
                    changed = True
            except (User.DoesNotExist, ValueError, TypeError):
                pass
    if changed:
        task.save()
        messages.success(request, f'Updated "{task.title}".')
    return redirect('psa:project_detail', pk=task.project.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def project_task_delete(request, task_pk):
    from ..models import ProjectTask
    org = get_request_organization(request)
    qs = ProjectTask.objects.select_related('project')
    if org is not None:
        qs = qs.filter(project__organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    task = get_object_or_404(qs, pk=task_pk)
    project_pk = task.project_id
    title = task.title
    task.delete()
    messages.success(request, f'Deleted "{title}".')
    return redirect('psa:project_detail', pk=project_pk)


# ---------------------------------------------------------------------------
# Phase 35.1 (v3.17.548) — project templates
# ---------------------------------------------------------------------------

@login_required
@require_psa_enabled
def project_template_list(request):
    from ..models import ProjectTemplate
    org = get_request_organization(request)
    qs = ProjectTemplate.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    return render(request, 'psa/project_template_list.html', {
        'templates': qs.prefetch_related('template_tasks').order_by('name'),
    })


@login_required
@require_psa_enabled
def project_template_detail(request, pk):
    from ..models import ProjectTemplate, ProjectTemplateTask

    org = get_request_organization(request)
    qs = ProjectTemplate.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    template = get_object_or_404(qs, pk=pk)

    if request.method == 'POST':
        _require_write_at(request, template.organization_id)
        action = request.POST.get('action') or 'save'

        if action == 'add_task':
            title = (request.POST.get('title') or '').strip()[:300]
            if not title:
                messages.error(request, 'A task needs a title.')
                return redirect('psa:project_template_detail', pk=template.pk)
            hours = request.POST.get('estimated_hours') or None
            offset = request.POST.get('due_offset_days')
            ProjectTemplateTask.objects.create(
                template=template,
                title=title,
                description=(request.POST.get('description') or '').strip(),
                is_milestone=request.POST.get('is_milestone') == 'on',
                estimated_hours=hours or None,
                # Written out rather than `or None`, which would read a
                # submitted 0 — "due on the start date" — as "no date".
                due_offset_days=(int(offset) if (offset or '').strip() else None),
                sort_order=template.template_tasks.count(),
            )
            messages.success(request, 'Task added to the template.')
            return redirect('psa:project_template_detail', pk=template.pk)

        if action == 'delete_task':
            task = template.template_tasks.filter(
                pk=request.POST.get('task_id')).first()
            if task:
                task.delete()
                messages.success(request, 'Task removed from the template.')
            return redirect('psa:project_template_detail', pk=template.pk)

        if action == 'delete':
            template.delete()
            messages.success(
                request,
                'Template deleted. Projects already built from it keep their '
                'tasks — they were copied, not linked.')
            return redirect('psa:project_template_list')

        template.name = (request.POST.get('name') or template.name).strip()[:200]
        template.description = (request.POST.get('description') or '').strip()
        template.is_active = request.POST.get('is_active') == 'on'
        template.save()
        messages.success(request, 'Template saved.')
        return redirect('psa:project_template_detail', pk=template.pk)

    return render(request, 'psa/project_template_detail.html', {
        'template': template,
        'tasks': template.template_tasks.order_by('sort_order', 'id'),
    })


@login_required
@require_psa_enabled
def project_template_create(request):
    from ..models import ProjectTemplate

    org = get_request_organization(request)
    if request.method == 'POST':
        _require_write_at(request, org)
        name = (request.POST.get('name') or '').strip()[:200]
        if not name:
            messages.error(request, 'A template needs a name.')
            return redirect('psa:project_template_list')
        if org is None:
            messages.error(
                request,
                'Pick an organization before creating a template — a template '
                'belongs to the MSP that owns it.')
            return redirect('psa:project_template_list')
        if ProjectTemplate.objects.filter(organization=org, name=name).exists():
            messages.error(request, 'A template with that name already exists.')
            return redirect('psa:project_template_list')
        template = ProjectTemplate.objects.create(
            organization=org, name=name,
            description=(request.POST.get('description') or '').strip(),
            created_by=request.user,
        )
        messages.success(request, 'Template created. Add its tasks below.')
        return redirect('psa:project_template_detail', pk=template.pk)
    return redirect('psa:project_template_list')


@login_required
@require_psa_enabled
def project_apply_template(request, pk):
    """Copy a template's tasks onto an existing project."""
    from ..models import Project, ProjectTemplate

    org = get_request_organization(request)
    qs = Project.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    project = get_object_or_404(qs, pk=pk)

    if request.method != 'POST':
        return redirect('psa:project_detail', pk=project.pk)
    _require_write_at(request, project.organization_id)

    template = ProjectTemplate.objects.filter(
        pk=request.POST.get('template'),
        organization=project.organization).first()
    if template is None:
        messages.error(request, 'That template is not available for this project.')
        return redirect('psa:project_detail', pk=project.pk)

    created = template.apply_to(project, created_by=request.user)
    messages.success(
        request,
        f'Added {len(created)} task(s) from "{template.name}". They are copies — '
        f'editing the template later will not change this project.')
    return redirect('psa:project_detail', pk=project.pk)


# ---------------------------------------------------------------------------
# Phase 35.4 (v3.17.550) — spawn a ticket from a project task
# ---------------------------------------------------------------------------

@login_required
@require_psa_enabled
def project_task_to_ticket(request, task_pk):
    """Create a ticket for a project task, and link the two.

    A task and a ticket are not the same thing and this does not try to merge
    them: the task stays the unit of project planning, the ticket becomes the
    unit of work with time, SLA and comments hanging off it. The link is the
    task's existing `related_ticket`.
    """
    from ..models import ProjectTask, Queue, Ticket, TicketPriority, TicketStatus, TicketType

    org = get_request_organization(request)
    qs = ProjectTask.objects.select_related('project', 'assigned_to')
    if org is not None:
        qs = qs.filter(project__organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    task = get_object_or_404(qs, pk=task_pk)

    if request.method != 'POST':
        return redirect('psa:project_detail', pk=task.project_id)
    _require_org_perm(request, task.project.organization_id, 'tickets_create')

    # One ticket per task. A second would split the time entries across two
    # records and quietly break the project's actual-hours figure.
    if task.related_ticket_id:
        messages.info(
            request,
            f'This task already has ticket {task.related_ticket.ticket_number}.')
        return redirect('psa:project_detail', pk=task.project_id)

    project = task.project
    status = (TicketStatus.objects.filter(slug='new').first()
              or TicketStatus.objects.first())
    queue = Queue.objects.first()
    priority = TicketPriority.objects.first()
    ticket_type = TicketType.objects.first()
    if not all([status, queue, priority, ticket_type]):
        messages.error(
            request,
            'Ticket defaults are missing — seed the PSA reference data first.')
        return redirect('psa:project_detail', pk=project.pk)

    ticket = Ticket.objects.create(
        organization=project.organization,
        subject=task.title[:300],
        description=task.description,
        project=project,
        status=status,
        queue=queue,
        priority=priority,
        ticket_type=ticket_type,
        assigned_to=task.assigned_to,
        source='manual',
    )
    # The ticket inherits the task's due date as its resolution target: a task
    # due Friday whose ticket has no date would drop off every SLA view.
    if task.due_date:
        from datetime import datetime, time as _time
        ticket.resolution_due_at = timezone.make_aware(
            datetime.combine(task.due_date, _time(17, 0)))
        ticket.save(update_fields=['resolution_due_at'])

    task.related_ticket = ticket
    task.save(update_fields=['related_ticket', 'updated_at'])

    AuditLog.log(
        user=request.user, action='create',
        organization=project.organization,
        object_type='psa.Ticket', object_id=ticket.pk,
        object_repr=ticket.ticket_number,
        description=f'Created from project task "{task.title}"',
        ip_address=_client_ip(request), path=request.path,
    )

    messages.success(
        request,
        f'Created {ticket.ticket_number} from "{task.title}". Time logged on it '
        f'counts towards this project\'s actuals.')
    return redirect('psa:ticket_detail', ticket_number=ticket.ticket_number)


# ---------------------------------------------------------------------------
# Phase 35.5 (v3.17.554) — timeline / Gantt view
# ---------------------------------------------------------------------------

def _timeline_rows(project):
    """Task bars positioned as percentages across the project's date span.

    Percentages rather than pixels so the chart is responsive without
    JavaScript having to lay it out — the browser already knows how wide the
    container is and CSS can do the rest.
    """
    from datetime import timedelta

    tasks = list(
        project.tasks.select_related('assigned_to')
        .prefetch_related('depends_on')
        .order_by('sort_order', 'id')
    )
    scheduled = [t for t in tasks if t.is_scheduled]
    if not scheduled:
        return {'rows': [], 'unscheduled': tasks, 'start': None, 'end': None,
                'days': 0, 'months': []}

    start = min(t.bar_start for t in scheduled)
    end = max(t.bar_end for t in scheduled)
    # A project whose tasks all fall on one day would divide by zero; give it
    # a day of width so the bar has somewhere to sit.
    span_days = max((end - start).days + 1, 1)

    rows = []
    index_by_id = {}
    for position, task in enumerate(scheduled):
        offset = (task.bar_start - start).days
        width = max((task.bar_end - task.bar_start).days + 1, 1)
        index_by_id[task.pk] = position
        rows.append({
            'task': task,
            'left_percent': round(offset * 100.0 / span_days, 4),
            'width_percent': round(width * 100.0 / span_days, 4),
            'position': position,
            'is_blocked': task.is_blocked,
            'depends_on_ids': [d.pk for d in task.depends_on.all()],
        })

    # Dependency arrows, as (from_row, to_row) pairs the template can draw
    # between. Edges pointing at an unscheduled task are dropped rather than
    # drawn to nowhere.
    edges = []
    for row in rows:
        for dep_id in row['depends_on_ids']:
            if dep_id in index_by_id:
                edges.append({'from': index_by_id[dep_id], 'to': row['position']})

    # Month labels across the top.
    months = []
    cursor = start.replace(day=1)
    while cursor <= end:
        offset = max((cursor - start).days, 0)
        months.append({
            'label': cursor.strftime('%b %Y'),
            'left_percent': round(offset * 100.0 / span_days, 4),
        })
        cursor = (cursor + timedelta(days=32)).replace(day=1)

    return {
        'rows': rows,
        'edges': edges,
        'unscheduled': [t for t in tasks if not t.is_scheduled],
        'start': start,
        'end': end,
        'days': span_days,
        'months': months,
    }


@login_required
@require_psa_enabled
def project_timeline(request, pk):
    """Gantt-style plan for one project."""
    org = get_request_organization(request)
    qs = Project.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    project = get_object_or_404(qs, pk=pk)

    context = _timeline_rows(project)
    context['item'] = project
    return render(request, 'psa/project_timeline.html', context)


@login_required
@require_psa_enabled
def project_task_reschedule(request, task_pk):
    """Move a task's bar. Backs the drag handler and the date inputs alike."""
    from datetime import date as _date

    from ..models import ProjectTask

    org = get_request_organization(request)
    qs = ProjectTask.objects.select_related('project')
    if org is not None:
        qs = qs.filter(project__organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    task = get_object_or_404(qs, pk=task_pk)

    if request.method != 'POST':
        return redirect('psa:project_timeline', pk=task.project_id)
    _require_write_at(request, task.project.organization_id)

    def _parse(name):
        raw = (request.POST.get(name) or '').strip()
        if not raw:
            return None, False
        try:
            return _date.fromisoformat(raw), True
        except ValueError:
            return None, False

    start, start_ok = _parse('start_date')
    due, due_ok = _parse('due_date')

    if not start_ok and not due_ok:
        messages.error(request, 'Give the task a start date, a due date, or both.')
        return redirect('psa:project_timeline', pk=task.project_id)

    if start and due and due < start:
        messages.error(request, 'A task cannot be due before it starts.')
        return redirect('psa:project_timeline', pk=task.project_id)

    task.start_date = start
    task.due_date = due
    task.save(update_fields=['start_date', 'due_date', 'updated_at'])

    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        from django.http import JsonResponse
        return JsonResponse({
            'ok': True,
            'start_date': start.isoformat() if start else None,
            'due_date': due.isoformat() if due else None,
        })

    messages.success(request, f'Rescheduled "{task.title}".')
    return redirect('psa:project_timeline', pk=task.project_id)


@login_required
@require_psa_enabled
def project_task_dependency(request, task_pk):
    """Add or remove a "must finish first" edge between two tasks."""
    from ..models import ProjectTask

    org = get_request_organization(request)
    qs = ProjectTask.objects.select_related('project')
    if org is not None:
        qs = qs.filter(project__organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    task = get_object_or_404(qs, pk=task_pk)

    if request.method != 'POST':
        return redirect('psa:project_timeline', pk=task.project_id)
    _require_write_at(request, task.project.organization_id)

    other = ProjectTask.objects.filter(
        pk=request.POST.get('depends_on'), project=task.project).first()
    if other is None:
        messages.error(request, 'That task is not part of this project.')
        return redirect('psa:project_timeline', pk=task.project_id)

    if request.POST.get('action') == 'remove':
        task.depends_on.remove(other)
        messages.success(request, 'Dependency removed.')
        return redirect('psa:project_timeline', pk=task.project_id)

    if task.add_dependency(other):
        messages.success(
            request, f'"{task.title}" now waits for "{other.title}".')
    else:
        messages.error(
            request,
            'That would create a circular dependency — the two tasks would '
            'each be waiting for the other.')
    return redirect('psa:project_timeline', pk=task.project_id)


@login_required
@require_psa_enabled
def project_generate_invoice(request, pk):
    """Phase 35.6 (v3.17.555): raise a draft invoice from a project."""
    org = get_request_organization(request)
    qs = Project.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    project = get_object_or_404(_for_customer(request, qs), pk=pk)
    _require_org_perm(request, project.client_org_id or project.organization_id, 'billing_send_invoices')

    if request.method != 'POST':
        return redirect('psa:project_detail', pk=project.pk)

    invoice, message = project.generate_invoice(created_by=request.user)
    if invoice is None:
        messages.error(request, message)
        return redirect('psa:project_detail', pk=project.pk)

    AuditLog.log(
        user=request.user, action='create',
        organization=project.organization,
        object_type='psa.Invoice', object_id=invoice.pk,
        object_repr=invoice.invoice_number,
        description=f'Generated from project "{project.name}"',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'{message} It is a draft — nothing has been sent.')
    return redirect('psa:invoice_detail', pk=invoice.pk)
