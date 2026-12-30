"""Administration → Security → Security Center (docs/SECURITY_CENTER.md).

Superusers only on every URL: the page names accounts and connections. The
report and the export are always the redacted version. Views and exports are
recorded in the audit log without any result; every answer is ``no-store``."""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_GET, require_POST

from audit.guard import audit_or_report, audited_change, audited_export, require_audit
from core.models import SecurityCheckException
from core.security_center import engine, report
from core.security_center.base import STATES
from core.security_center.catalog import BY_ID
from vault.disclosure import no_store_view

REPOSITORY = 'https://github.com/agit8or1/clientst0r'
HISTORY_SHOWN = 50


def _fields(request, action, description, **extra):
    return {'request': request, 'user': request.user, 'action': action, 'object_type': 'security_center',
            'object_repr': 'Security Center', 'description': description, 'extra_data': extra}


def _release_links(version):
    """Public pages about the released product; plain links, nothing is fetched."""
    return [(f'Release notes of v{version}', f'{REPOSITORY}/releases/tag/v{version}'),
            ('Security policy and supported versions', f'{REPOSITORY}/blob/main/SECURITY.md'),
            ('Published security advisories', f'{REPOSITORY}/security/advisories'),
            ('Security evidence', f'{REPOSITORY}/blob/main/docs/security/trust/EVIDENCE.md'),
            ('Automated checks', f'{REPOSITORY}/actions')]


def _customer_links():
    from core.feature_gates import feature_on
    links = (('client_health_enabled', 'Customer Health', 'health_score:list'),
             ('backup_monitoring_enabled', 'Customer backup monitoring', 'backup_monitoring:dashboard'),
             ('monitoring_enabled', 'Customer website monitors', 'monitoring:website_monitor_list'))
    return [(label, name) for flag, label, name in links if feature_on(flag)]


def _anchor(check_id):
    from django.urls import reverse
    return redirect(reverse('core:security_center') + (f'#check-{check_id}' if check_id else ''))


@login_required
@no_store_view
@require_GET
def security_center(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    audit_or_report('security_center_view', **_fields(request, 'read', 'Opened the Security Center'))
    data = engine.overview()
    return render(request, 'core/security_center.html', {
        'data': data, 'states': [(k, *STATES[k], data['counts'][k]) for k in engine.STATE_ORDER],
        'history': data['history'][:HISTORY_SHOWN], 'history_total': len(data['history']), 'titles': BY_ID,
        'owners': list(engine.eligible_owners()), 'max_days': engine.MAX_EXCEPTION_DAYS,
        'reason_min': engine.REASON_MIN, 'reason_max': engine.REASON_MAX,
        'release_links': _release_links(data['version']), 'customer_links': _customer_links(),
    })


@login_required
@no_store_view
@require_POST
def security_center_recheck(request):
    """Run every check again, or one (``check``). Reads only."""
    if not request.user.is_superuser:
        raise PermissionDenied
    check_id = request.POST.get('check') or ''
    if check_id and check_id not in BY_ID:
        messages.error(request, 'Unknown check.')
        return _anchor('')
    if check_id:
        data = engine.run_check(check_id)
        state = STATES[data['results'][check_id]['state']][0]
        messages.info(request, f'{BY_ID[check_id].title}: checked again. Result: {state}.')
    else:
        engine.run_all()
        messages.info(request, 'Every check ran again.')
    audit_or_report('security_center_recheck', **_fields(request, 'read', 'Ran Security Center checks again',
                                                         check=check_id or 'all'))
    return _anchor(check_id)


@login_required
@no_store_view
@audited_export('security_center_report', object_type='security_center', own_entry=True)
@require_GET
def security_center_report(request):
    """The printable report: a page of its own, without the menu, account or
    customer names of the normal pages."""
    if not request.user.is_superuser:
        raise PermissionDenied
    data = report.build()
    require_audit('security_center_report', **_fields(request, 'export', 'Opened the redacted Security Center report',
                                                      format='html'))
    for row in data['checks']:
        row['stateLabel'] = STATES[row['state']][0]
        row['checked'] = parse_datetime(row['checkedAt'])
    for row in data['exceptions']:
        row['title'] = BY_ID[row['checkId']].title if row['checkId'] in BY_ID else row['checkId']
        row['statusLabel'] = SecurityCheckException.STATUS_LABELS[row['status']]
        row['accepted'], row['expires'] = parse_datetime(row['acceptedAt']), parse_datetime(row['expiresAt'])
    return render(request, 'core/security_center_report.html', {
        'report': data, 'generated': parse_datetime(data['generatedAt']), 'oldest': parse_datetime(data['oldestCheckAt']),
        'summary': [(STATES[s][0], data['summary'][s], STATES[s][2]) for s in engine.STATE_ORDER]})


@login_required
@no_store_view
@audited_export('security_center_export', object_type='security_center', own_entry=True)
@require_GET
def security_center_export(request):
    """The same redacted report as JSON."""
    if not request.user.is_superuser:
        raise PermissionDenied
    data = report.build()
    require_audit('security_center_export', **_fields(request, 'export', 'Exported the redacted Security Center report',
                                                      format='json'))
    response = JsonResponse(data, json_dumps_params={'indent': 2})
    response['Content-Disposition'] = (
        f'attachment; filename="clientst0r-security-center-{timezone.now():%Y%m%d-%H%M}.json"')
    return response


@login_required
@no_store_view
@require_POST
@audited_change('security_center_exception')
def security_center_exception_add(request):
    """Accept one result for a limited time. The reason stays on the page; the
    audit entry names the check, the owner's id and the end date."""
    if not request.user.is_superuser:
        raise PermissionDenied
    check_id = request.POST.get('check') or ''
    row, error = engine.add_exception(check_id, reason=request.POST.get('reason'), owner_id=request.POST.get('owner'),
                                      days=request.POST.get('days'), by=request.user)
    if error:
        messages.error(request, error)
        return _anchor(check_id if check_id in BY_ID else '')
    require_audit('security_center_exception', **_fields(
        request, 'create', f'Accepted Security Center result {check_id} until {row.expires_at:%Y-%m-%d}',
        event='security_exception_added', check=check_id, exception_id=row.pk, owner_id=row.owner_id,
        state=row.state_at_start, expires_at=row.expires_at.isoformat()))
    messages.success(request, f'Exception recorded until {row.expires_at:%Y-%m-%d}. It ends by itself.')
    return _anchor(check_id)


@login_required
@no_store_view
@require_POST
@audited_change('security_center_exception')
def security_center_exception_end(request, pk):
    """End an exception before its date. It stays in the history."""
    if not request.user.is_superuser:
        raise PermissionDenied
    row = get_object_or_404(SecurityCheckException, pk=pk)
    if engine.end_exception(row, request.user):
        require_audit('security_center_exception', **_fields(
            request, 'update', f'Ended the Security Center exception for {row.check_id}',
            event='security_exception_ended', check=row.check_id, exception_id=row.pk))
        messages.success(request, 'The exception ended. The item counts again.')
    else:
        messages.info(request, 'This exception had already ended.')
    return _anchor(row.check_id if row.check_id in BY_ID else '')
