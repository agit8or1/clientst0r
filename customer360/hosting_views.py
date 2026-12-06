"""Pages of hostnames (FQDNs) and hosting services (116.37), part of Domains & DNS.

Access is the domain register's (customer360.domain_access): MSP staff with
``monitoring_view`` at the customer see them, ``monitoring_edit`` changes them;
customer users and customers outside the user's reach get a 404, and so does
a record id of another customer. Every change is audited; nothing is
hard-deleted (archive / restore).

No view looks anything up on GET. "Check" on a hostname is a POST, needs the
edit permission, is rate-limited per hostname and runs inside the 116.9 time
budget.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db import transaction
from django.http import Http404
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from customer360 import hostnames as hn
from customer360.domain_access import can_edit, can_view, org_or_404
from customer360.domain_views import expiry_windows
from customer360.models import CustomerHostname, HostingService, HostnameObservation
from customer360.verification import verification_for, verifications_for

HOSTNAME_AUDITED = ('fqdn', 'is_internal', 'purpose', 'points_to', 'domain_id', 'asset_id', 'hosting_service_id',
                    'cloud_service_id', 'application_id', 'tls_provider', 'tls_expires_on', 'owner_contact_id',
                    'responsible', 'notes')
HOSTING_AUDITED = ('name', 'service_type', 'vendor_account_id', 'plan', 'account_id', 'control_panel_url',
                   'credential_id', 'server', 'region', 'renewal_date', 'auto_renew', 'renewal_notice_days',
                   'backup_responsibility',
                   'backup_details', 'provider_support', 'notes')
HOSTING_M2M = ('backup_plans', 'domains', 'contacts')


def _snapshot(obj, fields, m2m=()):
    out = {f: (None if getattr(obj, f) is None else str(getattr(obj, f))) for f in fields}
    for name in m2m:
        out[name] = sorted(getattr(obj, name).values_list('pk', flat=True))
    return out


def _changed(before, after):
    return sorted(k for k in after if after[k] != before.get(k))


def _record_or_404(request, model, pk, *, edit=False, related=()):
    obj = get_object_or_404(model.objects.select_related('organization', *related), pk=pk)
    if not can_view(request, obj.organization):
        raise Http404
    if edit and not can_edit(request, obj.organization):
        raise PermissionDenied
    return obj


def _archive(request, obj, label):
    archive = request.POST.get('archive', '1') == '1'
    obj.is_archived = archive
    obj.archived_at = timezone.now() if archive else None
    obj.updated_by = request.user
    obj.save(update_fields=['is_archived', 'archived_at', 'updated_by', 'updated_at'])
    hn.audit(request, 'update', obj, f'{label} {obj} {"archived" if archive else "restored"}',
             {'archived': archive})
    messages.success(request, f'{obj} {"archived" if archive else "restored"}.')


# -- hostnames ---------------------------------------------------------------------------

HOSTNAME_RELATED = ('domain', 'asset', 'hosting_service', 'cloud_service', 'application__service', 'owner_contact')


@login_required
def hostname_list(request, org_id):
    org = org_or_404(request, org_id)
    show_archived = request.GET.get('archived') == '1'
    rows_qs = (CustomerHostname.objects.filter(organization=org, is_archived=show_archived)
               .select_related(*HOSTNAME_RELATED).order_by('fqdn'))
    hostnames = list(rows_qs)
    monitors = hn.monitors_by_host(org, {h.fqdn for h in hostnames}) if hostnames else {}
    verifs = verifications_for(hostnames)
    _dom_days, cert_days = expiry_windows()
    rows = [{'h': h, 'monitors': monitors.get(h.fqdn, []), 'verification': verifs.get(h.pk),
             'tls_badge': hn.tls_badge(h, monitors.get(h.fqdn, []), cert_days)} for h in hostnames]
    return render(request, 'customer360/hostname_list.html', {
        'org': org, 'rows': rows, 'show_archived': show_archived, 'can_edit': can_edit(request, org),
        'archived_count': CustomerHostname.objects.filter(organization=org, is_archived=True).count(),
        'tab': 'hostnames',
    })


def _hostname_form_page(request, org, form, hostname=None):
    return render(request, 'customer360/hosting_form.html', {
        'org': org, 'form': form, 'obj': hostname, 'kind': 'host name',
        'title': f'Edit {hostname.display_name}' if hostname else 'Add a host name',
        'action': 'Save changes' if hostname else 'Add host name',
        'back_name': 'customer360:hostname_list', 'tab': 'hostnames',
    })


@login_required
def hostname_create(request, org_id):
    from customer360.hosting_forms import HostnameForm
    org = org_or_404(request, org_id, edit=True)
    if request.method == 'POST':
        form = HostnameForm(request.POST, organization=org, user=request.user)
        if form.is_valid():
            with transaction.atomic():
                h = form.save(commit=False)
                h.organization = org
                h.domain = hn.matching_domain(org, h.fqdn)
                h.created_by = h.updated_by = request.user
                h.save()
                hn.audit(request, 'create', h, f'Host name {h.fqdn} added',
                         {'after': _snapshot(h, HOSTNAME_AUDITED)})
            messages.success(request, f'{h.display_name} added.')
            return redirect('customer360:hostname_detail', pk=h.pk)
    else:
        initial = {}
        if request.GET.get('hosting', '').isdigit():
            initial['hosting_service'] = int(request.GET['hosting'])
        form = HostnameForm(organization=org, user=request.user, initial=initial)
    return _hostname_form_page(request, org, form)


@login_required
def hostname_edit(request, pk):
    from customer360.hosting_forms import HostnameForm
    h = _record_or_404(request, CustomerHostname, pk, edit=True)
    org = h.organization
    if h.is_archived:
        messages.info(request, 'Restore the host name before editing it.')
        return redirect('customer360:hostname_detail', pk=h.pk)
    before = _snapshot(h, HOSTNAME_AUDITED)
    if request.method == 'POST':
        form = HostnameForm(request.POST, instance=h, organization=org, user=request.user)
        if form.is_valid():
            with transaction.atomic():
                h = form.save(commit=False)
                h.domain = hn.matching_domain(org, h.fqdn)
                h.updated_by = request.user
                h.save()
                hn.audit(request, 'update', h, f'Host name {h.fqdn} updated',
                         {'changed_fields': _changed(before, _snapshot(h, HOSTNAME_AUDITED))})
            messages.success(request, 'Saved.')
            return redirect('customer360:hostname_detail', pk=h.pk)
    else:
        form = HostnameForm(instance=h, organization=org, user=request.user)
    return _hostname_form_page(request, org, form, h)


@login_required
def hostname_detail(request, pk):
    h = _record_or_404(request, CustomerHostname, pk, related=HOSTNAME_RELATED)
    org = h.organization
    monitors = hn.monitors_by_host(org, {h.fqdn}).get(h.fqdn, [])
    _dom_days, cert_days = expiry_windows()
    observations = list(HostnameObservation.objects.filter(hostname=h).order_by('-observed_at', '-id')[:5])
    latest = observations[0] if observations else None
    latest_ok = next((o for o in observations if o.status == 'ok'), None)
    return render(request, 'customer360/hostname_detail.html', {
        'org': org, 'h': h, 'can_edit': can_edit(request, org), 'monitors': monitors,
        'tls_badge': hn.tls_badge(h, monitors, cert_days),
        'latest': latest, 'latest_ok': latest_ok, 'observations': observations,
        'discovered': hn.discovered_targets(latest_ok), 'differs': hn.differs(h.points_to, latest_ok),
        'verification': verification_for(h), 'next': request.get_full_path(), 'tab': 'hostnames',
        'can_check': not h.is_archived and not h.is_internal,
    })


@login_required
@require_POST
def hostname_archive(request, pk):
    h = _record_or_404(request, CustomerHostname, pk, edit=True)
    _archive(request, h, 'Host name')
    return redirect('customer360:hostname_detail', pk=h.pk)


@login_required
@require_POST
def hostname_check(request, pk):
    h = _record_or_404(request, CustomerHostname, pk, edit=True)
    if h.is_archived or h.is_internal:
        messages.error(request, 'Archived and internal host names are not looked up.')
        return redirect('customer360:hostname_detail', pk=h.pk)
    if not cache.add(f'c360:hostname-check:{h.pk}', 1, hn.CHECK_COOLDOWN):
        messages.warning(request, 'This host name was checked less than a minute ago. Try again shortly.')
        return redirect('customer360:hostname_detail', pk=h.pk)
    obs = hn.check_hostname(h, triggered_by='check_now')
    hn.audit(request, 'update', h, f'Public DNS check run for {h.fqdn}', {'status': obs.status})
    if obs.status == 'ok':
        messages.success(request, 'Check finished.')
    else:
        messages.warning(request, f'Check {obs.get_status_display().lower()}: {obs.error}')
    return redirect('customer360:hostname_detail', pk=h.pk)


# -- hosting services ----------------------------------------------------------------------

HOSTING_RELATED = ('vendor_account__vendor',)


@login_required
def hosting_list(request, org_id):
    from django.db.models import Count, Q
    org = org_or_404(request, org_id)
    show_archived = request.GET.get('archived') == '1'
    services = list(HostingService.objects.filter(organization=org, is_archived=show_archived)
                    .select_related(*HOSTING_RELATED)
                    .annotate(hostname_count=Count('hostnames', filter=Q(hostnames__is_archived=False),
                                                   distinct=True),
                              domain_count=Count('domains', distinct=True))
                    .order_by('name'))
    verifs = verifications_for(services)
    dom_days, _cert_days = expiry_windows()
    rows = [{'s': s, 'renewal_badge': hn.renewal_badge(s, dom_days), 'verification': verifs.get(s.pk)}
            for s in services]
    return render(request, 'customer360/hosting_list.html', {
        'org': org, 'rows': rows, 'show_archived': show_archived, 'can_edit': can_edit(request, org),
        'archived_count': HostingService.objects.filter(organization=org, is_archived=True).count(),
        'tab': 'hosting',
    })


def _hosting_form_page(request, org, form, service=None):
    return render(request, 'customer360/hosting_form.html', {
        'org': org, 'form': form, 'obj': service, 'kind': 'hosting service',
        'title': f'Edit {service}' if service else 'Add a hosting service',
        'action': 'Save changes' if service else 'Add hosting service',
        'back_name': 'customer360:hosting_list', 'tab': 'hosting',
    })


@login_required
def hosting_create(request, org_id):
    from customer360.hosting_forms import HostingServiceForm
    org = org_or_404(request, org_id, edit=True)
    if request.method == 'POST':
        form = HostingServiceForm(request.POST, organization=org, user=request.user)
        if form.is_valid():
            with transaction.atomic():
                s = form.save(commit=False)
                s.organization = org
                s.created_by = s.updated_by = request.user
                s.save()
                form.save_m2m()
                hn.sync_renewal(s)
                hn.audit(request, 'create', s, f'Hosting service {s} added',
                         {'after': _snapshot(s, HOSTING_AUDITED, HOSTING_M2M)})
            messages.success(request, f'{s} added.')
            return redirect('customer360:hosting_detail', pk=s.pk)
    else:
        form = HostingServiceForm(organization=org, user=request.user)
    return _hosting_form_page(request, org, form)


@login_required
def hosting_edit(request, pk):
    from customer360.hosting_forms import HostingServiceForm
    s = _record_or_404(request, HostingService, pk, edit=True)
    org = s.organization
    if s.is_archived:
        messages.info(request, 'Restore the hosting service before editing it.')
        return redirect('customer360:hosting_detail', pk=s.pk)
    before = _snapshot(s, HOSTING_AUDITED, HOSTING_M2M)
    if request.method == 'POST':
        form = HostingServiceForm(request.POST, instance=s, organization=org, user=request.user)
        if form.is_valid():
            with transaction.atomic():
                s = form.save(commit=False)
                s.updated_by = request.user
                s.save()
                form.save_m2m()
                hn.sync_renewal(s)
                hn.audit(request, 'update', s, f'Hosting service {s} updated',
                         {'changed_fields': _changed(before, _snapshot(s, HOSTING_AUDITED, HOSTING_M2M))})
            messages.success(request, 'Saved.')
            return redirect('customer360:hosting_detail', pk=s.pk)
    else:
        form = HostingServiceForm(instance=s, organization=org, user=request.user)
    return _hosting_form_page(request, org, form, s)


@login_required
def hosting_detail(request, pk):
    s = _record_or_404(request, HostingService, pk, related=HOSTING_RELATED)
    org = s.organization
    from customer360.vendor_accounts import credential_reference
    dom_days, _cert_days = expiry_windows()
    return render(request, 'customer360/hosting_detail.html', {
        'org': org, 's': s, 'can_edit': can_edit(request, org),
        'renewal_badge': hn.renewal_badge(s, dom_days),
        'credential': credential_reference(request.user, s),
        'domains': list(s.domains.filter(organization=org).order_by('name')),
        'hostnames': list(s.hostnames.filter(organization=org, is_archived=False).order_by('fqdn')),
        'backup_plans': list(s.backup_plans.filter(organization=org).order_by('name')),
        'contacts': list(s.contacts.filter(organization=org).order_by('last_name', 'first_name')),
        'vendor_account': s.vendor_account if s.vendor_account_id and
        s.vendor_account.organization_id == org.pk else None,
        'verification': verification_for(s), 'next': request.get_full_path(), 'tab': 'hosting',
    })


@login_required
@require_POST
def hosting_archive(request, pk):
    s = _record_or_404(request, HostingService, pk, edit=True)
    with transaction.atomic():
        _archive(request, s, 'Hosting service')
        hn.sync_renewal(s)
    return redirect('customer360:hosting_detail', pk=s.pk)
