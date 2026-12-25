"""Customer portal: recovery report and restore requests (74.11, 77.8).

Both pages are off unless the MSP switches them on for the customer
(BackupAlertPolicy.portal_recovery_report / portal_restore_requests) and the
Backup monitoring module is on. Everything is read for the portal user's
active customer only (request.portal_membership.organization); provider
configuration (addresses, accounts, console links, connection names) is never
shown. Restore requests are approved by MSP staff; nothing calls the backup
product.
"""
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.http import Http404
from django.shortcuts import redirect, render

from core.feature_gates import feature_on

from .forms import RestoreRequestForm
from .models import (
    RR_OPEN,
    BackupAlertPolicy,
    ProtectedSystem,
    RecoveryPoint,
    RestoreRequest,
)


def _policy(request):
    if not feature_on('backup_monitoring_enabled'):
        return None
    membership = getattr(request, 'portal_membership', None)
    if membership is None:
        return None
    return BackupAlertPolicy.for_org(membership.organization)


def _may_request(request, policy):
    from portal.views import portal_perm
    return bool(policy and policy.portal_restore_requests and getattr(request, 'portal_psa_enabled', False)
                and portal_perm(request, 'portal_tickets_create'))


def nav_target(request):
    """URL name for the portal's Backups link, or '' when neither page is on."""
    policy = _policy(request)
    if policy is None:
        return ''
    if policy.portal_recovery_report:
        return 'portal:backup_recovery'
    return 'portal:backup_restore_request' if _may_request(request, policy) else ''


def portal_recovery_report(request):
    policy = _policy(request)
    if policy is None or not policy.portal_recovery_report:
        raise Http404('Not available')
    from .recovery import recovery_report
    org = request.portal_membership.organization
    response = render(request, 'backup_monitoring/portal_recovery.html', {
        'organization': org, 'report': recovery_report(org), 'may_request': _may_request(request, policy)})
    response['Cache-Control'] = 'no-store, private'
    return response


def _preselected(request, systems):
    """?system= when it names one of this customer's systems, else None."""
    wanted = request.GET.get('system') or ''
    if wanted.isdigit() and systems.filter(pk=int(wanted)).exists():
        return int(wanted)
    return None


def _portal_form(request, org, systems, preselected):
    from .views_recovery import points_for_form
    points = points_for_form(request, RecoveryPoint.objects.filter(
        Q(system__customer=org) | Q(job__system__customer=org)).select_related('job'), preselected)
    form = RestoreRequestForm(request.POST or None, systems=systems, points=points,
                              initial={'system': preselected} if preselected else None)
    form.fields['system'].label_from_instance = lambda s: s.asset.name if s.asset_id else s.name
    return form


def portal_restore_request(request):
    policy = _policy(request)
    if not _may_request(request, policy):
        raise Http404('Not available')
    org = request.portal_membership.organization
    systems = ProtectedSystem.objects.filter(customer=org).select_related('asset')
    preselected = _preselected(request, systems)
    form = _portal_form(request, org, systems, preselected)
    if request.method == 'POST' and form.is_valid():
        from .restore_requests import create_request
        d = form.cleaned_data
        try:
            create_request(org=org, system=d['system'], point=d['recovery_point'], scope=d['scope'],
                           target=d['target'], details=d['details'], user=request.user, via='portal')
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, 'Your restore request was sent. Your support team will confirm it before '
                                      'anything is restored.')
            return redirect('portal:backup_restore_request')
    response = render(request, 'backup_monitoring/portal_restore_request.html', {
        'organization': org, 'form': form, 'report_on': policy.portal_recovery_report,
        'systems': systems[:500], 'chosen': preselected,
        'open_requests': RestoreRequest.objects.filter(organization=org, status__in=RR_OPEN)[:50]})
    response['Cache-Control'] = 'no-store, private'
    return response
