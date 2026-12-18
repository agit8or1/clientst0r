"""Reports home, report templates, report generation, generated reports, schedules and analytics.

reports.views.generation: moved verbatim from reports/views.py (roadmap 153.71).
"""
from django.shortcuts import render, redirect, get_object_or_404
from audit.guard import audited_export
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import FileResponse
from django.views.decorators.http import require_http_methods
from django.db.models import Count, Q
from django.utils import timezone
from datetime import timedelta
from accounts.permission_utils import user_has_perm, require_perm
from ..access import has_msp_wide_perm
from ..models import Dashboard, ReportTemplate, GeneratedReport, ScheduledReport, AnalyticsEvent
from ..generators import REPORT_GENERATORS
from .common import _global_templates_ok, _working_org, get_user_organizations


def _generatable_types():
    """Report types a template can use: the ones with a generator."""
    from ..generators import EXTRA_REPORT_TYPES
    out = [(k, label) for k, label in ReportTemplate.REPORT_TYPES if k in REPORT_GENERATORS]
    for key, (label, visible) in EXTRA_REPORT_TYPES.items():
        try:
            shown = visible is None or visible()
        except Exception:  # noqa: BLE001 - an optional app never breaks the form
            shown = False
        if shown and key in REPORT_GENERATORS:
            out.append((key, label))
    return out


def _template_from_post(request, template, org):
    """Fill `template` from the form; return a list of errors."""
    errors = []
    template.name = (request.POST.get('name') or '').strip()[:200]
    template.description = request.POST.get('description', '').strip()
    template.report_type = request.POST.get('report_type') or ''
    if not template.name:
        errors.append('Enter a name.')
    if template.report_type not in dict(_generatable_types()):
        errors.append('Choose a report type.')
    template.is_global = request.POST.get('is_global') == 'on' and _global_templates_ok(request.user)
    template.organization = None if template.is_global else org
    if template.query_template is None:
        template.query_template = ''
    return errors


def _schedule_from_post(request, schedule, orgs):
    """Fill `schedule` from the form; return a list of errors."""
    from django.core.validators import validate_email
    from django.core.exceptions import ValidationError
    from ..generators import OUTPUT_FORMATS

    errors = []
    schedule.name = (request.POST.get('name') or '').strip()[:200]
    if not schedule.name:
        errors.append('Enter a name.')
    template = ReportTemplate.objects.filter(
        Q(organization__in=orgs) | Q(is_global=True),
        pk=request.POST.get('template') or None,
    ).first() if (request.POST.get('template') or '').isdigit() else None
    if template is None:
        errors.append('Choose a report template.')
    else:
        from ..access import may_see_report_type, report_type_perm
        if not may_see_report_type(request.user, template.report_type, schedule.organization):
            # The schedule e-mails this data on its own later; nobody may
            # schedule a report they couldn't generate themselves.
            errors.append(f"Your role does not include the "
                          f"'{report_type_perm(template.report_type)}' permission for this customer.")
        else:
            schedule.template = template
    schedule.frequency = request.POST.get('frequency') or ''
    if schedule.frequency not in dict(ScheduledReport.FREQUENCY_CHOICES):
        errors.append('Choose a frequency.')
    schedule.delivery_method = request.POST.get('delivery_method') or ''
    if schedule.delivery_method not in dict(ScheduledReport.DELIVERY_METHODS):
        errors.append('Choose a delivery method.')
    schedule.output_format = request.POST.get('output_format') or 'pdf'
    if schedule.output_format not in OUTPUT_FORMATS:
        errors.append('Choose a format.')
    recipients = [e.strip() for e in (request.POST.get('recipients') or '').replace(';', ',').split(',')
                  if e.strip()]
    for address in recipients:
        try:
            validate_email(address)
        except ValidationError:
            errors.append(f'"{address}" is not a valid email address.')
    schedule.recipients = recipients
    if schedule.delivery_method in ('email', 'both') and not recipients:
        errors.append('Add at least one recipient, or choose Download Only.')
    return errors


def _schedule_context(request, schedule, orgs, action):
    from ..generators import FORMAT_CHOICES
    return {
        'schedule': schedule,
        'action': action,
        'templates': ReportTemplate.objects.filter(
            Q(organization__in=orgs) | Q(is_global=True)).order_by('name'),
        'frequencies': ScheduledReport.FREQUENCY_CHOICES,
        'delivery_methods': ScheduledReport.DELIVERY_METHODS,
        'formats': FORMAT_CHOICES,
        'recipients_str': ', '.join(schedule.recipients or []),
    }


@login_required
@require_perm('reports_view_dashboards')
def reports_home(request):
    """Reports and Analytics home page"""
    orgs = get_user_organizations(request.user)

    perm = {
        'view_dashboards': True,  # we got past require_perm above
        'view_financial': user_has_perm(request.user, 'reports_view_financial'),
        'view_profitability': has_msp_wide_perm(request.user, 'view_profitability'),
        'view_sla': user_has_perm(request.user, 'reports_view_sla'),
        'view_capacity': user_has_perm(request.user, 'reports_view_capacity'),
        'manage_dashboards': user_has_perm(request.user, 'reports_manage_dashboards'),
        'manage_scheduled': user_has_perm(request.user, 'reports_manage_scheduled'),
        'crm_view_forecast': user_has_perm(request.user, 'crm_view_forecast'),
    }

    context = {
        'recent_reports': GeneratedReport.objects.filter(
            organization__in=orgs
        ).select_related('template', 'generated_by')[:10],
        'active_schedules': ScheduledReport.objects.filter(
            organization__in=orgs,
            is_active=True
        ).count(),
        'total_dashboards': Dashboard.objects.filter(
            Q(organization__in=orgs) | Q(is_global=True)
        ).count(),
        'templates_count': ReportTemplate.objects.filter(
            Q(organization__in=orgs) | Q(is_global=True)
        ).count(),
        'perm': perm,
    }

    return render(request, 'reports/home.html', context)


@login_required
@require_perm('reports_view_dashboards')
def template_list(request):
    """List all report templates"""
    orgs = get_user_organizations(request.user)

    templates = ReportTemplate.objects.filter(
        Q(organization__in=orgs) | Q(is_global=True)
    ).select_related('created_by')

    # Group by report type
    templates_by_type = {}
    for template in templates:
        report_type = template.get_report_type_display()
        if report_type not in templates_by_type:
            templates_by_type[report_type] = []
        templates_by_type[report_type].append(template)

    from accounts.permission_utils import user_has_perm
    context = {
        'templates': templates,
        'templates_by_type': templates_by_type,
        # template_create's own rule (117.44: not the Django admin-site flag).
        'can_create_template': bool(
            user_has_perm(request.user, 'reports_manage_dashboards')
            and (_working_org(request) is not None or _global_templates_ok(request.user))),
    }

    return render(request, 'reports/template_list.html', context)


@login_required
@require_perm('reports_view_dashboards')
def template_detail(request, pk):
    """View a report template"""
    orgs = get_user_organizations(request.user)

    template = get_object_or_404(
        ReportTemplate,
        Q(organization__in=orgs) | Q(organization__isnull=True),
        pk=pk
    )

    recent_reports = GeneratedReport.objects.filter(
        template=template,
        organization__in=orgs
    )[:10]

    context = {
        'template': template,
        'recent_reports': recent_reports,
        # Global (built-in) templates are not editable here; template_edit
        # only finds templates in the user's organizations.
        'can_edit': (template.organization_id is not None
                     and template.organization_id in set(orgs.values_list('id', flat=True))
                     and user_has_perm(request.user, 'reports_manage_dashboards')),
    }

    return render(request, 'reports/template_detail.html', context)


@login_required
@require_perm('reports_manage_dashboards')
def template_create(request):
    """Create a new report template"""
    org = _working_org(request)
    if not org and not _global_templates_ok(request.user):
        messages.error(request, 'You must be a member of an organization to create templates.')
        return redirect('reports:template_list')

    template = ReportTemplate(created_by=request.user, query_template='')
    if request.method == 'POST':
        errors = _template_from_post(request, template, org)
        if template.organization is None and not template.is_global:
            errors.append('Select an organization first, or make the template global.')
        if not errors:
            template.save()
            messages.success(request, f'Report template "{template.name}" created successfully.')
            return redirect('reports:template_detail', pk=template.pk)
        for e in errors:
            messages.error(request, e)

    context = {
        'template': template,
        'action': 'Create',
        'report_types': _generatable_types(),
        'can_make_global': _global_templates_ok(request.user),
    }

    return render(request, 'reports/template_form.html', context)


@login_required
@require_perm('reports_manage_dashboards')
def template_edit(request, pk):
    """Edit a report template"""
    orgs = get_user_organizations(request.user)
    template = get_object_or_404(
        ReportTemplate,
        pk=pk,
        organization__in=orgs
    )

    if request.method == 'POST':
        org = template.organization
        errors = _template_from_post(request, template, org)
        if not errors:
            template.save()
            messages.success(request, f'Report template "{template.name}" updated successfully.')
            return redirect('reports:template_detail', pk=template.pk)
        for e in errors:
            messages.error(request, e)

    context = {
        'template': template,
        'action': 'Edit',
        'report_types': _generatable_types(),
        'can_make_global': _global_templates_ok(request.user),
    }

    return render(request, 'reports/template_form.html', context)


@login_required
@require_perm('reports_manage_dashboards')
def template_delete(request, pk):
    """Delete a report template"""
    orgs = get_user_organizations(request.user)
    template = get_object_or_404(
        ReportTemplate,
        pk=pk,
        organization__in=orgs
    )

    if request.method == 'POST':
        name = template.name
        template.delete()
        messages.success(request, f'Report template "{name}" deleted successfully.')
        return redirect('reports:template_list')

    context = {'template': template}
    return render(request, 'reports/template_confirm_delete.html', context)


@login_required
@require_perm('reports_view_dashboards')
def generate_report(request, pk):
    """Generate a report from a template"""
    from ..generators import FORMAT_CHOICES, OUTPUT_FORMATS
    org = _working_org(request)
    if not org:
        messages.error(request, 'You must be a member of an organization to generate reports.')
        return redirect('reports:template_list')

    orgs = get_user_organizations(request.user)
    template = get_object_or_404(
        ReportTemplate,
        Q(organization__in=orgs) | Q(organization__isnull=True),
        pk=pk
    )

    from ..access import may_see_report_type, report_type_perm
    if not may_see_report_type(request.user, template.report_type, org):
        messages.error(request, f"Your role does not include the "
                                f"'{report_type_perm(template.report_type)}' permission for this customer.")
        return redirect('reports:template_list')

    if request.method == 'POST':
        report_format = (request.POST.get('format') or 'pdf').lower()
        if report_format not in OUTPUT_FORMATS:
            messages.error(request, 'Choose PDF, CSV or JSON.')
            return redirect('reports:generate_report', pk=template.pk)
        # Vault figures only for viewers who may see this customer's vault.
        from accounts.permission_utils import has_perm_for_org
        parameters = {'include_vault': has_perm_for_org(request.user, org, 'vault_view')}
        if template.report_type == 'password_audit' and not parameters['include_vault']:
            messages.error(request, "Your role does not include the 'vault_view' permission for this customer.")
            return redirect('reports:generate_report', pk=template.pk)

        # Create the report generation task
        report = GeneratedReport.objects.create(
            template=template,
            organization=org,
            generated_by=request.user,
            format=report_format,
            parameters=parameters,
            status='pending'
        )

        # In a real implementation, this would trigger a Celery task
        # For now, we'll generate synchronously and write to the FileField.
        from django.core.files.base import ContentFile
        from ..generators import generate_report as _generate_report

        try:
            filename, bytes_data = _generate_report(
                template,
                output_format=report_format,
                organization=org,
                parameters=parameters,
            )
            report.file.save(filename, ContentFile(bytes_data), save=False)
            report.file_size = len(bytes_data) if bytes_data else 0
            report.status = 'completed'
            report.completed_at = timezone.now()
            report.save()

            messages.success(request, f'Report "{template.name}" generated successfully.')
        except Exception as e:
            report.status = 'failed'
            report.error_message = str(e)
            report.save()
            messages.error(request, f'Failed to generate report: {str(e)}')

        return redirect('reports:generated_detail', pk=report.pk)

    context = {
        'template': template,
        'formats': FORMAT_CHOICES,
        'organization': org,
    }

    return render(request, 'reports/generate_form.html', context)


def _require_generated_report_access(request, report):
    """A generated report is a copy of the data behind its type, so whoever
    opens it needs the same per-customer view flag the generator needed
    (vault_view for a password audit, audit_view for user activity...)."""
    from ..access import may_see_report_type, report_type_perm
    rtype = getattr(report.template, 'report_type', None)
    if not may_see_report_type(request.user, rtype, report.organization):
        raise PermissionDenied(
            f"Your role does not include the '{report_type_perm(rtype)}' permission for this customer.")


@login_required
@require_perm('reports_view_dashboards')
def generated_list(request):
    """List all generated reports"""
    orgs = get_user_organizations(request.user)

    reports = GeneratedReport.objects.filter(
        organization__in=orgs
    ).select_related('template', 'generated_by').order_by('-created_at')

    context = {
        'reports': reports,
    }

    return render(request, 'reports/generated_list.html', context)


@login_required
@require_perm('reports_view_dashboards')
def generated_detail(request, pk):
    """View a generated report"""
    orgs = get_user_organizations(request.user)
    report = get_object_or_404(
        GeneratedReport,
        pk=pk,
        organization__in=orgs
    )
    _require_generated_report_access(request, report)

    context = {
        'report': report,
    }

    return render(request, 'reports/generated_detail.html', context)


@login_required
@require_perm('reports_view_dashboards')
@audited_export('report_export:generated_download')
def generated_download(request, pk):
    """View / download a generated report. PDFs render inline in a new
    window (the calling template uses target=_blank); CSV / XLSX / etc.
    download as attachments."""
    orgs = get_user_organizations(request.user)
    report = get_object_or_404(
        GeneratedReport,
        pk=pk,
        organization__in=orgs
    )
    _require_generated_report_access(request, report)

    if not report.file:
        messages.error(request, 'Report file not found.')
        return redirect('reports:generated_detail', pk=pk)

    fmt = (report.format or '').lower()
    is_pdf = fmt == 'pdf' or report.file.name.lower().endswith('.pdf')
    response = FileResponse(report.file.open('rb'), as_attachment=not is_pdf)
    if is_pdf:
        # Force inline rendering in browser
        filename = report.file.name.split('/')[-1]
        response['Content-Disposition'] = f'inline; filename="{filename}"'
        response['Content-Type'] = 'application/pdf'
    return response


@login_required
@require_perm('reports_view_dashboards')
def generated_delete(request, pk):
    """Delete a generated report"""
    orgs = get_user_organizations(request.user)
    report = get_object_or_404(
        GeneratedReport,
        pk=pk,
        organization__in=orgs
    )

    if request.method == 'POST':
        report.delete()
        messages.success(request, 'Report deleted successfully.')
        return redirect('reports:generated_list')

    context = {'report': report}
    return render(request, 'reports/generated_confirm_delete.html', context)


@login_required
@require_perm('reports_manage_scheduled')
def scheduled_list(request):
    """List all scheduled reports"""
    orgs = get_user_organizations(request.user)

    schedules = list(ScheduledReport.objects.filter(
        organization__in=orgs
    ).select_related('template', 'created_by').order_by('next_run'))

    context = {
        'schedules': schedules,
        # Phase 110.6: schedules whose last run did not deliver.
        'failing': [s for s in schedules if s.is_active and s.is_failing],
    }

    return render(request, 'reports/scheduled_list.html', context)


@login_required
@require_perm('reports_manage_scheduled')
@require_http_methods(['POST'])
def scheduled_retry(request, pk):
    """Phase 110.6: run a failing schedule again on the scheduler's next
    tick (within 15 minutes). Nothing runs in the request: the scheduler
    re-checks its owner's access and delivers as usual."""
    orgs = get_user_organizations(request.user)
    schedule = get_object_or_404(ScheduledReport, pk=pk, organization__in=orgs)
    from accounts.permission_utils import has_perm_for_org
    if not has_perm_for_org(request.user, schedule.organization_id, 'reports_manage_scheduled'):
        raise PermissionDenied('You do not manage scheduled reports for this customer.')
    if schedule.is_active:
        schedule.next_run = timezone.now()
        schedule.save(update_fields=['next_run'])
        messages.success(request, f'"{schedule.name}" will run again within 15 minutes.')
    return redirect('reports:scheduled_list')


@login_required
@require_perm('reports_manage_scheduled')
def scheduled_create(request):
    """Create a new scheduled report"""
    org = _working_org(request)
    if not org:
        messages.error(request, 'You must be a member of an organization to create scheduled reports.')
        return redirect('reports:scheduled_list')

    orgs = get_user_organizations(request.user)
    schedule = ScheduledReport(organization=org, created_by=request.user,
                               frequency='weekly', delivery_method='email', output_format='pdf')

    if request.method == 'POST':
        errors = _schedule_from_post(request, schedule, orgs)
        if not errors:
            # save() sets next_run from the frequency.
            schedule.save()
            messages.success(request, f'Scheduled report "{schedule.name}" created successfully.')
            return redirect('reports:scheduled_list')
        for e in errors:
            messages.error(request, e)

    return render(request, 'reports/scheduled_form.html',
                  _schedule_context(request, schedule, orgs, 'Create'))


@login_required
@require_perm('reports_manage_scheduled')
def scheduled_edit(request, pk):
    """Edit a scheduled report"""
    orgs = get_user_organizations(request.user)
    schedule = get_object_or_404(
        ScheduledReport,
        pk=pk,
        organization__in=orgs
    )

    if request.method == 'POST':
        old_frequency = schedule.frequency
        errors = _schedule_from_post(request, schedule, orgs)
        if not errors:
            if schedule.frequency != old_frequency:
                schedule.next_run = None  # save() recomputes it
            schedule.save()
            messages.success(request, f'Scheduled report "{schedule.name}" updated successfully.')
            return redirect('reports:scheduled_list')
        for e in errors:
            messages.error(request, e)

    return render(request, 'reports/scheduled_form.html',
                  _schedule_context(request, schedule, orgs, 'Edit'))


@login_required
@require_perm('reports_manage_scheduled')
def scheduled_delete(request, pk):
    """Delete a scheduled report"""
    orgs = get_user_organizations(request.user)
    schedule = get_object_or_404(
        ScheduledReport,
        pk=pk,
        organization__in=orgs
    )

    if request.method == 'POST':
        name = schedule.name
        schedule.delete()
        messages.success(request, f'Scheduled report "{name}" deleted successfully.')
        return redirect('reports:scheduled_list')

    context = {'schedule': schedule}
    return render(request, 'reports/scheduled_confirm_delete.html', context)


@login_required
@require_perm('reports_manage_scheduled')
@require_http_methods(['POST'])
def scheduled_toggle(request, pk):
    """Toggle a scheduled report active/inactive"""
    orgs = get_user_organizations(request.user)
    schedule = get_object_or_404(
        ScheduledReport,
        pk=pk,
        organization__in=orgs
    )

    schedule.is_active = not schedule.is_active
    schedule.save()

    status = 'enabled' if schedule.is_active else 'disabled'
    messages.success(request, f'Scheduled report "{schedule.name}" {status}.')

    return redirect('reports:scheduled_list')


@login_required
@require_perm('reports_view_dashboards')
def analytics_overview(request):
    """Analytics overview dashboard"""
    orgs = get_user_organizations(request.user)

    # Get recent events
    recent_events = AnalyticsEvent.objects.filter(
        organization__in=orgs
    ).select_related('user')[:100]

    # Event counts by category
    events_by_category = AnalyticsEvent.objects.filter(
        organization__in=orgs,
        timestamp__gte=timezone.now() - timedelta(days=30)
    ).values('event_category').annotate(count=Count('id'))

    # Most active users
    active_users = AnalyticsEvent.objects.filter(
        organization__in=orgs,
        timestamp__gte=timezone.now() - timedelta(days=7)
    ).values('user__username').annotate(count=Count('id')).order_by('-count')[:10]

    context = {
        'recent_events': recent_events,
        'events_by_category': events_by_category,
        'active_users': active_users,
    }

    return render(request, 'reports/analytics_overview.html', context)


@login_required
@require_perm('reports_view_dashboards')
def analytics_events(request):
    """Detailed analytics events list"""
    orgs = get_user_organizations(request.user)

    events = AnalyticsEvent.objects.filter(
        organization__in=orgs
    ).select_related('user').order_by('-timestamp')

    # Apply filters
    category = request.GET.get('category')
    if category:
        events = events.filter(event_category=category)

    event_name = request.GET.get('event')
    if event_name:
        events = events.filter(event_name__icontains=event_name)

    # Pagination
    events = events[:500]  # Limit to 500 most recent

    context = {
        'events': events,
        'categories': AnalyticsEvent.EVENT_CATEGORIES,
    }

    return render(request, 'reports/analytics_events.html', context)
