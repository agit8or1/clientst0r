"""116.13 site sheet and facility details; 116.14 infrastructure by location.

Access rules: customer360.sites (staff only, customer in reach, assets_view
to read, assets_edit to change; module rules on top for racks / IPAM,
diagrams and vault references). Every change writes an AuditLog entry.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from customer360 import site_photos, sites
from customer360 import verification as V
from customer360.forms_sites import (DHCPScopeForm, DirectoryEnvironmentForm, HAGroupForm, LocationFacilityForm,
                                     VPNConnectionForm)
from customer360.models import DHCPScope, DirectoryEnvironment, HAGroup, LocationFacility, VPNConnection
from core.client_ip import get_client_ip

# kind (URL) -> (model, form, label, audit object_type)
RECORD_KINDS = {
    'directory': (DirectoryEnvironment, DirectoryEnvironmentForm, 'Directory / tenant', 'c360_directory'),
    'vpn': (VPNConnection, VPNConnectionForm, 'VPN / private link', 'c360_vpn'),
    'dhcp': (DHCPScope, DHCPScopeForm, 'DHCP scope', 'c360_dhcp_scope'),
    'ha': (HAGroup, HAGroupForm, 'HA group / cluster', 'c360_ha_group'),
}


def _kind_or_404(kind):
    if kind not in RECORD_KINDS:
        raise Http404('Unknown record type.')
    return RECORD_KINDS[kind]


def _audit(request, action, org, object_type, obj, description, extra=None):
    from audit.models import AuditLog
    AuditLog.log(
        user=request.user, action=action, organization=org, object_type=object_type, object_id=obj.pk,
        object_repr=str(obj)[:255], description=description,
        ip_address=get_client_ip(request) or None,
        user_agent=(request.META.get('HTTP_USER_AGENT') or '')[:500], path=request.path[:500],
        extra_data=extra or {})


def _changed(form):
    return sorted(form.changed_data)


def _module_perms(request, org):
    return {
        'monitoring': sites.has_perm(request, org, 'monitoring_view'),
        'docs': sites.has_perm(request, org, 'docs_view'),
    }


def _site_phone(request, org, location):
    from customer360 import phone
    return phone.site_phone(request, org, location)


# -- 116.13 site sheet ----------------------------------------------------------------

@login_required
def site_sheet(request, org_id, location_id):
    org = sites.org_or_404(request, org_id)
    location = sites.location_or_404(org, location_id)
    perms = _module_perms(request, org)
    facility = sites.facility_for(org, location)
    assets, assets_truncated = sites.site_assets(org, location)
    racks = sites.site_racks(org, location) if perms['monitoring'] else []
    floor_plans = sites.site_floor_plans(location)
    access_codes, hidden_codes = ([], 0)
    if facility is not None:
        access_codes, hidden_codes = sites.vault_references(
            request.user, org, list(facility.access_codes.values_list('pk', flat=True)))
    can_edit = sites.can_edit(request, org)
    return render(request, 'customer360/site_sheet.html', {
        'organization': org,
        'location': location,
        'facility': facility,
        'facility_v': V.verification_for(facility) if facility is not None else None,
        'onsite_contacts': list(facility.onsite_contacts.all()) if facility is not None else [],
        'access_codes': access_codes,
        'hidden_access_codes': hidden_codes,
        'assets': assets,
        'assets_truncated': assets_truncated,
        'racks': racks,
        'wans': sites.site_wans(org, location),
        'floor_plans': floor_plans,
        'diagrams': sites.site_diagrams(org, location, floor_plans) if perms['docs'] else [],
        'photos': sites.site_photos(location, racks, assets),
        'uploaded_photos': (list(site_photos.for_location(org, location))
                            if site_photos.can_see(request, org) else []),
        'can_upload_photos': site_photos.can_upload(request, org),
        'can_delete_photos': site_photos.can_delete(request, org),
        'phone': _site_phone(request, org, location),  # 116.38
        'physical': _physical(request, org, location),
        'perms': perms,
        'can_edit': can_edit,
        'shared': location.organization_id != org.pk,
        'return_to': request.get_full_path(),
    })


def _physical(request, org, location):
    """116.39: access control, video and alarm systems at this site."""
    from customer360 import physical_security
    data = physical_security.overview(request, org, location)
    data['any'] = bool(data['access'] or data['video'] or data['alarms'])
    return data


@login_required
def facility_edit(request, org_id, location_id):
    org = sites.org_or_404(request, org_id)
    location = sites.location_or_404(org, location_id)
    sites.require_edit(request, org)
    instance = LocationFacility.objects.filter(organization=org, location=location).first()
    creating = instance is None
    if creating:
        instance = LocationFacility(organization=org, location=location)
    if request.method == 'POST':
        form = LocationFacilityForm(request.POST, instance=instance, organization=org, user=request.user)
        if form.is_valid():
            with transaction.atomic():
                facility = form.save(commit=False)
                if creating:
                    facility.created_by = request.user
                facility.updated_by = request.user
                facility.save()
                form.save_m2m()
                _audit(request, 'create' if creating else 'update', org, 'c360_location_facility', facility,
                       f'Facility details {"added" if creating else "updated"}: {location.name}',
                       {'location_id': location.pk, 'changed': _changed(form)})
            messages.success(request, f'Facility details for {location.name} saved.')
            return redirect('customer360:site_sheet', org_id=org.pk, location_id=location.pk)
    else:
        form = LocationFacilityForm(instance=instance, organization=org, user=request.user)
    return render(request, 'customer360/facility_form.html', {
        'organization': org, 'location': location, 'form': form, 'creating': creating,
    })


# -- 116.14 infrastructure ----------------------------------------------------------------

@login_required
def site_infrastructure(request, org_id, location_id):
    org = sites.org_or_404(request, org_id)
    location = sites.location_or_404(org, location_id)
    perms = _module_perms(request, org)
    assets, truncated = sites.site_assets(org, location)
    floor_plans = sites.site_floor_plans(location)
    subnets = sites.site_subnets(org, location) if perms['monitoring'] else []
    records = sites.site_records(org, location)
    return render(request, 'customer360/site_infrastructure.html', {
        'organization': org,
        'location': location,
        'asset_groups': sites.assets_by_type(assets),
        'asset_count': len(assets),
        'assets_truncated': truncated,
        'hardware': sites.site_hardware(org, location),
        'racks': sites.site_racks(org, location) if perms['monitoring'] else [],
        'subnets': subnets,
        'vlans': sites.site_vlans(org, location, subnets) if perms['monitoring'] else [],
        'wans': sites.site_wans(org, location),
        'floor_plans': floor_plans,
        'diagrams': sites.site_diagrams(org, location, floor_plans) if perms['docs'] else [],
        'discovery': sites.site_discovery(org, location),
        'config_backups': sites.config_backups(org, assets),
        'config_stale_days': sites.CONFIG_STALE_DAYS,
        'config_on': sites.config_backups_on(),
        'records': _with_verification(records),
        'perms': perms,
        'can_edit': sites.can_edit(request, org),
        'return_to': request.get_full_path(),
    })


def _with_verification(records):
    from customer360 import provenance
    out = {}
    for key, rows in records.items():
        infos = V.verifications_for(rows) if rows else {}
        srcs = provenance.sources_for(rows) if rows else {}  # 116.25: which integration filled it
        out[key] = [{'obj': r, 'v': infos.get(r.pk), 'sources': srcs.get(r.pk, [])} for r in rows]
    return out


@login_required
def infrastructure(request, org_id):
    """Customer-wide: every structured record, the sites and their link to the
    per-site view, customer diagrams and subnets not yet linked to a site."""
    org = sites.org_or_404(request, org_id)
    perms = _module_perms(request, org)
    records = {
        'directories': list(DirectoryEnvironment.objects.filter(organization=org)
                            .prefetch_related('locations', 'domain_controllers').order_by('kind', 'name')),
        'vpns': list(VPNConnection.objects.filter(organization=org).select_related('gateway_asset')
                     .prefetch_related('locations').order_by('name')),
        'dhcp_scopes': list(DHCPScope.objects.filter(organization=org)
                            .select_related('server', 'subnet', 'location').order_by('name')),
        'ha_groups': list(HAGroup.objects.filter(organization=org).select_related('location')
                          .prefetch_related('members').order_by('name')),
    }
    unlinked = 0
    if perms['monitoring']:
        from monitoring.models import Subnet
        unlinked = Subnet.objects.filter(organization=org, site__isnull=True).count()
    from django.db.models import Count, Q
    locations = list(sites.customer_locations(org).annotate(
        wan_count=Count('wan_connections', filter=Q(wan_connections__organization=org), distinct=True)))
    config_rows, config_truncated = sites.customer_config_backups(org)
    return render(request, 'customer360/infrastructure.html', {
        'organization': org,
        'config_backups': config_rows,
        'config_truncated': config_truncated,
        'config_stale_days': sites.CONFIG_STALE_DAYS,
        'config_on': sites.config_backups_on(),
        'locations': locations,
        'records': _with_verification(records),
        'diagrams': sites.customer_diagrams(org) if perms['docs'] else [],
        'unlinked_subnets': unlinked,
        'perms': perms,
        'can_edit': sites.can_edit(request, org),
        'can_link_subnets': perms['monitoring'] and sites.can_edit(request, org)
                            and sites.has_perm(request, org, 'monitoring_edit'),
        'kinds': [(k, v[2]) for k, v in RECORD_KINDS.items()],
        'return_to': request.get_full_path(),
        'sync_conflicts': _sync_conflicts(org),  # 116.25
        'fill_available': _fill_available(org),  # 116.14
    })


def _fill_available(org):
    from customer360 import infra_sync
    return infra_sync.has_sources(org)


def _sync_conflicts(org):
    from customer360 import provenance
    return provenance.conflict_count(org)


def _record_redirect(request, org, obj=None):
    loc = request.POST.get('return_location') or request.GET.get('location') or ''
    if loc.isdigit():
        try:
            sites.location_or_404(org, int(loc))
            return redirect('customer360:site_infrastructure', org_id=org.pk, location_id=int(loc))
        except Http404:
            pass
    return redirect('customer360:infrastructure', org_id=org.pk)


@login_required
def record_edit(request, org_id, kind, pk=None):
    org = sites.org_or_404(request, org_id)
    model, form_class, label, object_type = _kind_or_404(kind)
    sites.require_edit(request, org)
    instance = sites.record_or_404(model, org, pk) if pk else model(organization=org)
    creating = pk is None
    if request.method == 'POST':
        form = form_class(request.POST, instance=instance, organization=org, user=request.user)
        if form.is_valid():
            with transaction.atomic():
                obj = form.save(commit=False)
                if creating:
                    obj.created_by = request.user
                obj.updated_by = request.user
                obj.save()
                form.save_m2m()
                _audit(request, 'create' if creating else 'update', org, object_type, obj,
                       f'{label} {"added" if creating else "updated"}: {obj}', {'changed': _changed(form)})
            messages.success(request, f'{label} "{obj}" saved.')
            return _record_redirect(request, org, obj)
    else:
        initial = {}
        loc = request.GET.get('location') or ''
        if creating and loc.isdigit():
            if kind in ('dhcp', 'ha'):
                initial['location'] = int(loc)
            else:
                initial['locations'] = [int(loc)]
        form = form_class(instance=instance, organization=org, user=request.user, initial=initial)
    return render(request, 'customer360/infra_record_form.html', {
        'organization': org, 'form': form, 'kind': kind, 'label': label, 'record': None if creating else instance,
        'return_location': request.GET.get('location') or request.POST.get('return_location') or '',
    })


@login_required
@require_POST
def record_delete(request, org_id, kind, pk):
    org = sites.org_or_404(request, org_id)
    model, _form, label, object_type = _kind_or_404(kind)
    sites.require_edit(request, org)
    obj = sites.record_or_404(model, org, pk)
    from django.contrib.contenttypes.models import ContentType
    from customer360.models import RecordVerification
    with transaction.atomic():
        _audit(request, 'delete', org, object_type, obj, f'{label} deleted: {obj}')
        RecordVerification.objects.filter(content_type=ContentType.objects.get_for_model(model),
                                          object_id=obj.pk).delete()
        obj.delete()
    messages.success(request, f'{label} deleted.')
    return _record_redirect(request, org)


# -- 116.14 link subnets to sites --------------------------------------------------------------

@login_required
def subnet_link(request, org_id):
    """Preview, then link this customer's subnets to sites on an exact name
    match (customer360.subnet_links). Needs assets_edit and monitoring_edit."""
    from django.core.exceptions import PermissionDenied
    from monitoring.models import Subnet
    from customer360 import subnet_links
    org = sites.org_or_404(request, org_id)
    if not sites.has_perm(request, org, 'monitoring_view'):
        raise Http404
    sites.require_edit(request, org)
    if not sites.has_perm(request, org, 'monitoring_edit'):
        raise PermissionDenied('Linking subnets changes IPAM records (monitoring_edit).')
    qs = Subnet.objects.filter(organization=org).select_related('site', 'organization').order_by('network')
    if request.method == 'POST':
        linked = subnet_links.apply(qs, user=request.user, request=request)
        messages.success(request, f'{len(linked)} subnet{"s" if len(linked) != 1 else ""} linked to sites.')
        return redirect('customer360:infrastructure', org_id=org.pk)
    proposals = subnet_links.preview(qs)
    return render(request, 'customer360/subnet_link.html', {
        'organization': org,
        'proposals': proposals,
        'will_link': sum(1 for p in proposals if p.will_link),
    })


# -- 116.13 site photo uploads ------------------------------------------------------------

@login_required
@require_POST
def site_photo_upload(request, org_id, location_id):
    from django.core.exceptions import ValidationError

    org = sites.org_or_404(request, org_id)
    location = sites.location_or_404(org, location_id)
    if not site_photos.can_upload(request, org):
        raise Http404('No such page.')
    uploads = request.FILES.getlist('photo')[:10]
    if not uploads:
        messages.error(request, 'Choose a photo to upload.')
    caption = request.POST.get('caption', '')
    saved = 0
    for upload in uploads:
        try:
            att = site_photos.store(request, org, location, upload, caption)
        except ValidationError as exc:
            messages.error(request, f'{(upload.name or "Photo")[:80]}: {" ".join(exc.messages)}')
            continue
        saved += 1
        _audit(request, 'create', org, 'c360_site_photo', att, f'Site photo added: {location.name}',
               {'location_id': location.pk, 'caption': att.description})
    if saved:
        messages.success(request, f'{saved} photo{"s" if saved != 1 else ""} added to {location.name}.')
    return redirect(f"{_sheet_url(org, location)}#sheet-photos-h")


@login_required
@require_POST
def site_photo_delete(request, org_id, location_id, pk):
    org = sites.org_or_404(request, org_id)
    location = sites.location_or_404(org, location_id)
    if not site_photos.can_delete(request, org):
        raise Http404('No such page.')
    att = site_photos.for_location(org, location).filter(pk=pk).first()
    if att is None:
        raise Http404('No such photo.')
    _audit(request, 'delete', org, 'c360_site_photo', att, f'Site photo deleted: {location.name}',
           {'location_id': location.pk, 'caption': att.description})
    att.file.delete(save=False)
    att.delete()
    messages.success(request, 'Photo deleted.')
    return redirect(f"{_sheet_url(org, location)}#sheet-photos-h")


def _sheet_url(org, location):
    from django.urls import reverse
    return reverse('customer360:site_sheet', args=[org.pk, location.pk])
