"""Report center (158): catalog, stored reports, own templates and schedules."""
from __future__ import annotations

import re

from django.contrib import messages
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from audit.guard import audited_export
from core.models import Organization

from . import access, audit, distribution, exporting, reports, switches
from .forms import ReportForm, ScheduleForm, TemplateForm
from .models import CryptoReport, ReportSchedule, ReportTemplate
from .reporting import build as builder
from .reporting.catalog import GROUPS, REPORTS, available

MANAGE_TEMPLATES, SCHEDULE = 'crypto_generate_reports', 'crypto_schedule_reports'
LISTED = 500


def _say(request, exc):
    messages.error(request, exc.messages[0] if isinstance(exc, ValidationError) else str(exc))


def _target(request, org_id):
    """The customer of the address (None: across customers), or 404 / 403."""
    if not switches.feature_enabled('reports_enabled'):
        raise Http404('Reports are switched off.')
    if not org_id:
        if not access.org_ids(request.user, reports.PORTFOLIO) and access.org_ids(request.user, reports.PORTFOLIO) is not None:
            raise PermissionDenied('This needs the permission to see several customers.')
        return None
    org = get_object_or_404(Organization, pk=org_id)
    if not access.has_perm(request.user, org, reports.READ):
        raise Http404('No such customer.')
    return org


def _back(org, name='report_center', **kwargs):
    return redirect(f'crypto_security:{name}', org_id=org.pk if org else 0, **kwargs)


def _held(user, org):
    if org is not None:
        return reports.sees(user, org)
    found = reports.portfolio(user)
    return reports.sees_at_all(user, found) if found else frozenset()


def _catalog(held, org, query):
    words = query.casefold()
    for key, label in GROUPS:
        rows = [r for r in REPORTS.values() if r.group == key and words in r.title.casefold()
                and (available(r, held) or r.unavailable) and (org is None or not r.portfolio)]
        if rows:
            yield label, rows


@access.require_staff_perm(reports.READ)
def report_center(request, org_id):
    org, query = _target(request, org_id), request.GET.get('q', '').strip()[:100]
    made = CryptoReport.objects.filter(organization=org).select_related('created_by').defer('content')
    held = _held(request.user, org)
    shown = [row for row in made[:LISTED] if (reports.can_read(request.user, row) if org is None else set(row.needs) <= held)]
    templates = ReportTemplate.objects.filter(organization=None)
    if org is not None:
        templates = templates | ReportTemplate.objects.filter(organization=org)
    return render(request, 'crypto_security/report_center.html', {
        'org': org, 'org_key': org.pk if org else 0, 'query': query,
        'groups': list(_catalog(held, org, query)), 'templates': templates,
        'page': Paginator(shown, 25).get_page(request.GET.get('page')),
        'can_make': org is None or access.has_perm(request.user, org, reports.MAKE),
        'can_schedule': access.org_ids(request.user, SCHEDULE) != set(),
        'can_share': access.can_manage_install(request.user, MANAGE_TEMPLATES)})


@access.require_staff_perm(reports.MAKE)
def report_new(request, org_id, key):
    org = _target(request, org_id)
    plan = builder.plan_for(key, org)
    if plan is None:
        raise Http404('No such report.')
    for_customer = org is not None and (key[0] == 't' or REPORTS[key].customer)
    form = ReportForm(request.POST or None, organization=org, for_customer=for_customer)
    if request.method == 'POST' and form.is_valid():
        try:
            with transaction.atomic():
                made = reports.make(request.user, key, org, **form.cleaned_data)
                audit.record(request, 'create', made, f'Report made: {made.title}', event='crypto_report_made')
        except (ValidationError, PermissionDenied) as exc:
            _say(request, exc)
        else:
            return _back(org, 'report_detail', pk=made.pk)
    return render(request, 'crypto_security/report_form.html', {'org': org, 'org_key': org_id, 'plan': plan, 'form': form,
                                                                'unavailable': getattr(REPORTS.get(key), 'unavailable', '')})


def _report(request, org, pk):
    row = get_object_or_404(CryptoReport.objects.select_related('organization', 'created_by', 'reviewed_by'),
                            organization=org, pk=pk)
    if not reports.can_read(request.user, row):
        raise Http404('No such report.')
    return row


def _brand(report):
    from threat_exposure.views_reports import _branding
    return _branding(report, report.organization)


@access.require_staff_perm(reports.READ)
def report_detail(request, org_id, pk):
    org = _target(request, org_id)
    row = _report(request, org, pk)
    name, logos = _brand(row)
    audit.record(request, 'read', row, f'Report opened: {row.title}', event='crypto_report_viewed')
    response = render(request, 'crypto_security/report_detail.html', {
        'org': org, 'org_key': org_id, 'report': row, 'c': row.content, 'msp_name': name, 'logos': logos,
        'intact': builder.digest(row.content) == row.sha256, 'can_export': _may_export(request.user, row),
        'can_publish': org is not None and access.has_perm(request.user, org, reports.PUBLISH),
        'people': distribution.candidates(row) if _may_tell(request, org) else [], 'told': row.deliveries.select_related('user')[:50],
        'cbom': org is not None and row.source_key == 'r23'})
    response['Cache-Control'] = 'no-store, private'
    return response


def _may_export(user, row):
    if row.organization_id:
        return access.has_perm(user, row.organization, reports.EXPORT)
    held = access.org_ids(user, reports.EXPORT)
    return held is None or set(row.organizations) <= held


def file_of(row, kind):
    """(content type, bytes) of a stored report."""
    if kind == 'pdf':
        from .reporting.pdf import render as pdf
        name, logos = _brand(row)
        return 'application/pdf', pdf(row.content, msp_name=name, logos=[path for _url, path, _alt in logos if path])
    if kind == 'cbom' and row.organization_id and row.source_key == 'r23':
        return 'application/vnd.cyclonedx+json; version=1.6', builder.to_json(exporting.cbom(row.organization, timezone.now()))
    if kind not in builder.FORMATS:
        raise Http404('No such format.')
    content_type, write = builder.FORMATS[kind]
    return content_type, write(row.content)


def attachment(request, row, kind):
    """The download, with its audit entry written before the file leaves."""
    content_type, body = file_of(row, kind)
    audit.record(request, 'export', row, f'Report downloaded ({kind}): {row.title}', event='crypto_report_downloaded')
    response = HttpResponse(body, content_type=content_type)
    slug = re.sub(r'[^a-z0-9]+', '-', row.title.lower()).strip('-')[:60] or 'report'
    ending = 'cdx.json' if kind == 'cbom' else kind
    response['Content-Disposition'] = f'attachment; filename="{slug}-{row.pk}.{ending}"'
    response['Cache-Control'] = 'no-store, private'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@access.require_staff_perm(reports.READ)
@audited_export('crypto_report_download', object_type='crypto_security.CryptoReport', own_entry=True)
def report_file(request, org_id, pk, kind):
    row = _report(request, _target(request, org_id), pk)
    if not _may_export(request.user, row):
        raise PermissionDenied('Downloading needs the export permission.')
    return attachment(request, row, kind)


def _may_tell(request, org):
    if not switches.feature_enabled('notifications_enabled'):
        return False
    return access.has_perm(request.user, org, SCHEDULE) if org else access.can_manage_install(request.user, SCHEDULE)


@access.require_staff_perm(SCHEDULE)
@require_POST
def report_tell(request, org_id, pk):
    """E-mail chosen people a link to this report."""
    org = _target(request, org_id)
    row = _report(request, org, pk)
    if not _may_tell(request, org):
        raise PermissionDenied('You may not send this report.')
    users = User.objects.filter(pk__in=[n for n in request.POST.getlist('person') if n.isdigit()])
    try:
        with transaction.atomic():
            sent = distribution.send(row, users, request.user)
            audit.record(request, 'update', row, f'Report sent to {len(sent)} people: {row.title}', event='crypto_report_distributed',
                         changes={'people': [user.pk for user in users]})
    except ValidationError as exc:
        _say(request, exc)
    else:
        messages.success(request, f'Messages that wait until the emergency stop is lifted: {len(sent)}.' if switches.suspended()
                         else f'Messages on their way: {len(sent)}.')
    return _back(org, 'report_detail', pk=pk)


@access.require_org_perm(reports.PUBLISH)
@require_POST
def report_publish(request, org_id, pk):
    org = _target(request, org_id)
    row = _report(request, org, pk)
    try:
        with transaction.atomic():
            row = reports.publish(row, request.user) if request.POST.get('action') == 'publish' else reports.withdraw(row)
            audit.record(request, 'update', row, f'Report {row.status}: {row.title}', event=f'crypto_report_{row.status}')
    except ValidationError as exc:
        _say(request, exc)
    return _back(org, 'report_detail', pk=pk)


# --- own templates -----------------------------------------------------------------

@access.require_staff_perm(MANAGE_TEMPLATES)
def template_edit(request, org_id, pk=None):
    """Put a report together from the fixed datasets."""
    org = _target(request, org_id)
    if org is None and not access.can_manage_install(request.user, MANAGE_TEMPLATES):
        raise PermissionDenied('A shared template needs the permission for every customer.')
    if org is not None and not access.has_perm(request.user, org, MANAGE_TEMPLATES):
        raise Http404('No such customer.')
    row = get_object_or_404(ReportTemplate, organization=org, pk=pk) if pk else ReportTemplate(organization=org)
    form = TemplateForm(request.POST or None, instance=row)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            saved = form.store(request.user)
            audit.record(request, 'update' if pk else 'create', saved, f'Report template saved: {saved.name}',
                         event='crypto_template_saved')
        messages.success(request, 'Saved.')
        return _back(org)
    return render(request, 'crypto_security/template_form.html', {'org': org, 'org_key': org_id, 'form': form})


# --- schedules ---------------------------------------------------------------------

def _may_schedule(request, org):
    if org is not None and not access.has_perm(request.user, org, SCHEDULE):
        raise Http404('No such customer.')


@access.require_staff_perm(SCHEDULE)
def schedule_list(request, org_id):
    org = _target(request, org_id)
    _may_schedule(request, org)
    form = ScheduleForm(request.POST or None, organization=org, user=request.user)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            row = form.save()
            audit.record(request, 'create', row, 'Report schedule created', event='crypto_schedule_saved')
        messages.success(request, 'Saved.')
        return _back(org, 'schedule_list')
    rows = ReportSchedule.objects.filter(organization=org).select_related('owner')
    for row in rows:
        plan = builder.plan_for(row.source_key, row.organization)
        row.title = plan.title if plan else 'A template that no longer exists'
    return render(request, 'crypto_security/schedule_list.html', {'org': org, 'org_key': org_id, 'rows': rows, 'form': form})


@access.require_staff_perm(SCHEDULE)
@require_POST
def schedule_switch(request, org_id, pk):
    org = _target(request, org_id)
    _may_schedule(request, org)
    row = get_object_or_404(ReportSchedule, organization=org, pk=pk)
    row.active = not row.active
    row.save(update_fields=['active'])
    audit.record(request, 'update', row, f'Report schedule switched {"on" if row.active else "off"}', event='crypto_schedule_saved')
    return _back(org, 'schedule_list')
