"""Recurring ticket schedules."""
# Moved verbatim from psa/views.py (roadmap 153.70); every name stays importable from psa.views.
from django.contrib.auth.decorators import login_required
from ..feature_flags import require_psa_enabled
from core.middleware import get_request_organization
from django.shortcuts import render, get_object_or_404, redirect
from ..models import RecurringTicketSchedule, Queue, TicketPriority, TicketType
from core.tenancy import is_cross_tenant_user
from core.decorators import require_write
from django.views.decorators.http import require_http_methods
from django.contrib import messages
from django.utils import timezone
from ._common import _can_assign, _customer_orgs, _eligible_assignees, _for_customer, _require_write_at


@login_required
@require_psa_enabled
def recurring_list(request):
    """Tenant-scoped list of recurring ticket schedules."""
    org = get_request_organization(request)
    qs = RecurringTicketSchedule.objects.select_related('queue', 'priority', 'ticket_type', 'assigned_to')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # Global View: every-customer reach only
        qs = qs.none()
    return render(request, 'psa/recurring_list.html', {
        'schedules': qs.order_by('next_run_at')[:200],
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def recurring_form(request, pk=None):
    from core.models import Organization
    if pk:
        item = get_object_or_404(_for_customer(request, RecurringTicketSchedule.objects.all()), pk=pk)
        _require_write_at(request, item.organization_id)
        org = item.organization
    else:
        item = None
        org = get_request_organization(request)

    queues = Queue.objects.filter(is_active=True)
    priorities = TicketPriority.objects.all()
    types = TicketType.objects.all()
    client_orgs = _customer_orgs(request).filter(is_active=True).order_by('name')

    def _render(selected_org_id=None):
        # v3.17.129 — admins can pre-pick a default assignee for the schedule.
        scope_org_id = (selected_org_id if selected_org_id is not None
                        else (item.organization_id if item else (org.pk if org else None)))
        scope_org = None
        if scope_org_id:
            scope_org = _customer_orgs(request).filter(pk=scope_org_id).first()
        can_assign = _can_assign(request, scope_org) if scope_org else (
            request.user.is_superuser or getattr(request, 'is_staff_user', False)
        )
        eligible_assignees = _eligible_assignees(scope_org).select_related('profile') if can_assign else []
        return render(request, 'psa/recurring_form.html', {
            'item': item,
            'queues': queues, 'priorities': priorities, 'types': types,
            'frequency_choices': RecurringTicketSchedule.FREQUENCY_CHOICES,
            'client_orgs': client_orgs,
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
            messages.error(request, 'Please choose a client for this schedule.')
            return _render()

        client_org_id = request.POST.get('client_org') or ''
        client_org = (_customer_orgs(request).filter(pk=client_org_id).first() if client_org_id else None)
        _require_write_at(request, item_org, client_org)

        name = (request.POST.get('name') or '').strip()
        subject = (request.POST.get('template_subject') or '').strip()
        if not name or not subject:
            messages.error(request, 'Name and template subject are required.')
            return _render(selected_org_id=item_org.pk)
        try:
            queue = queues.get(pk=request.POST.get('queue'))
            priority = priorities.get(pk=request.POST.get('priority'))
            ticket_type = types.get(pk=request.POST.get('ticket_type'))
        except (Queue.DoesNotExist, TicketPriority.DoesNotExist,
                TicketType.DoesNotExist, ValueError):
            messages.error(request, 'Pick a valid queue / priority / type.')
            return _render(selected_org_id=item_org.pk)

        if item is None:
            item = RecurringTicketSchedule(
                organization=item_org,
                queue=queue, priority=priority, ticket_type=ticket_type,
                next_run_at=timezone.now(),
                created_by=request.user,
            )
        else:
            item.organization = item_org
            item.queue = queue
            item.priority = priority
            item.ticket_type = ticket_type
        item.name = name
        item.template_subject = subject
        item.template_body = (request.POST.get('template_body') or '').strip()
        item.frequency = request.POST.get('frequency') or 'monthly'
        try:
            item.interval = max(1, int(request.POST.get('interval') or 1))
        except ValueError:
            item.interval = 1
        item.is_active = request.POST.get('is_active') == 'on'

        first_run = request.POST.get('next_run_at')
        if first_run:
            try:
                from django.utils.dateparse import parse_datetime
                parsed = parse_datetime(first_run)
                if parsed:
                    item.next_run_at = parsed
            except (TypeError, ValueError):
                pass

        item.client_org = client_org

        # v3.17.129 — admins can set the default assignee for generated tickets.
        if 'assigned_to' in request.POST and _can_assign(request, item_org):
            from django.contrib.auth.models import User
            posted = (request.POST.get('assigned_to') or '').strip()
            if posted in ('', '0', 'unassigned'):
                item.assigned_to = None
            else:
                try:
                    cand = User.objects.get(pk=int(posted), is_active=True)
                    eligible_ids = set(
                        _eligible_assignees(item_org).values_list('id', flat=True)
                    )
                    if cand.id in eligible_ids:
                        item.assigned_to = cand
                except (User.DoesNotExist, ValueError, TypeError):
                    pass

        item.save()
        messages.success(request, f'Saved schedule "{item.name}".')
        return redirect('psa:recurring_list')

    return _render()
