"""Warranty provider connections and the per-asset warranty check.

integrations.views.warranty: moved verbatim from integrations/views.py (roadmap 153.71).
"""
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required, user_passes_test
from django.views.decorators.http import require_POST
from django.contrib import messages
from django.http import Http404
from django.db import IntegrityError
from django.core.exceptions import PermissionDenied
from core.safe_redirect import redirect_to_current_path
from ..ownership import can_manage_platform
from audit.guard import audited_change


# ---------------------------------------------------------------------------
# 73.5 — Warranty connections: the single warranty credential store
# ---------------------------------------------------------------------------

def _warranty_staff(user):
    # Platform warranty-provider settings: platform administrators (117.44:
    # superusers, or MSP technicians whose global role grants
    # integrations_configure; not the Django admin-site flag).
    return can_manage_platform(user)


WARRANTY_FIELDS = {
    'dell': ('client_id', 'client_secret', 'api_key'),
    'hp': ('client_id', 'client_secret'),
    'lenovo': ('client_id',),
    'hpe': (),
    'manual': (),
}


def _audit_warranty(request, conn, description):
    from audit.models import AuditLog
    AuditLog.log(user=request.user, action='update', organization=conn.organization,
                 object_type='integrations.WarrantyConnection', object_id=conn.pk, object_repr=conn.name[:200],
                 description=description, path=request.path)


@login_required
@user_passes_test(_warranty_staff)
def warranty_list(request):
    from ..models import WarrantyConnection
    from ..provider_catalog import WARRANTY
    if request.method == 'POST':
        # The old inline "Add" form; still accepted, handled as the posted
        # vendor's screen.
        return _warranty_save(request, None)
    rows = list(WarrantyConnection.objects.select_related('organization').order_by('provider_type', 'name'))
    return render(request, 'integrations/warranty_list.html', {
        'connections': rows,
        'category': WARRANTY,
        'provider_tiles': WARRANTY.tiles(rows),
    })


@login_required
@user_passes_test(_warranty_staff)
@audited_change('integration_settings_change')
def warranty_provider_new(request, provider):
    """One warranty vendor's own configuration screen (new connection)."""
    from core.models import Organization
    from ..provider_catalog import WARRANTY
    spec = WARRANTY.get(provider)
    if spec is None:
        raise Http404('Unknown warranty vendor')
    if request.method == 'POST':
        return _warranty_save(request, None, spec=spec)
    return render(request, 'integrations/warranty_form.html', WARRANTY.screen_context(
        spec, conn=None, item=None, fields=WARRANTY_FIELDS.get(spec.key, ()), stored=[],
        organizations=Organization.objects.filter(is_active=True).order_by('name')))


@login_required
@user_passes_test(_warranty_staff)
@audited_change('integration_settings_change')
def warranty_edit(request, pk):
    from ..models import WarrantyConnection
    from ..provider_catalog import WARRANTY
    conn = get_object_or_404(WarrantyConnection, pk=pk)
    if request.method == 'POST':
        return _warranty_save(request, conn)
    return render(request, 'integrations/warranty_form.html', WARRANTY.screen_context(
        WARRANTY.for_connection(conn), conn=conn, item=conn,
        fields=WARRANTY_FIELDS.get(conn.provider_type, ()),
        stored=sorted(k for k, v in conn.get_credentials().items() if v)))


def _warranty_save(request, conn, spec=None):
    from core.models import Organization
    from ..models import WarrantyConnection
    from ..provider_catalog import WARRANTY
    created = conn is None
    if created:
        # The provider comes from the vendor's screen URL; the old inline
        # form (POST to the list) still names it in provider_type.
        if spec is None:
            spec = WARRANTY.get(request.POST.get('provider_type') or '')
        if spec is None or spec.key not in dict(WarrantyConnection.PROVIDER_TYPES):
            messages.error(request, 'Choose a vendor.')
            return redirect('integrations:warranty_list')
        provider = spec.key
        missing = WARRANTY.missing_required(spec, request.POST, creating=True)
        if missing:
            messages.error(request, f'{spec.label}: required: ' + ', '.join(missing) + '.')
            return redirect_to_current_path(request)
        org = None
        org_id = (request.POST.get('organization') or '').strip()
        if org_id:
            org = Organization.objects.filter(pk=org_id if org_id.isdigit() else 0, is_active=True).first()
            if org is None:
                messages.error(request, 'Pick a valid owner.')
                return redirect('integrations:warranty_list')
        conn = WarrantyConnection(provider_type=provider, organization=org)
    name = (request.POST.get('name') or '').strip()[:200]
    if not name:
        messages.error(request, 'A name is required.')
        if created:
            return redirect('integrations:warranty_list')
        return redirect_to_current_path(request)
    conn.name = name
    conn.is_active = request.POST.get('is_active') == 'on' if not created else True
    creds = conn.get_credentials() if not created else {}
    for field in WARRANTY_FIELDS.get(conn.provider_type, ()):
        value = (request.POST.get(field) or '').strip()
        if value:   # blank keeps the stored value
            creds[field] = value
        if request.POST.get(f'clear_{field}') == 'on':
            creds.pop(field, None)
    conn.set_credentials(creds)
    try:
        conn.save()
    except IntegrityError:
        messages.error(request, 'A connection with that name already exists for this owner.')
        return redirect('integrations:warranty_list')
    _audit_warranty(request, conn, f'{"Created" if created else "Updated"} warranty connection {conn.name} '
                                   f'({conn.get_provider_type_display()}); credential fields set: '
                                   f'{", ".join(sorted(k for k, v in creds.items() if v)) or "none"}')
    messages.success(request, f'Saved "{conn.name}".')
    return redirect('integrations:warranty_list')


@login_required
@user_passes_test(_warranty_staff)
@require_POST
@audited_change('integration_settings_change')
def warranty_delete(request, pk):
    from ..models import WarrantyConnection
    conn = get_object_or_404(WarrantyConnection, pk=pk)
    _audit_warranty(request, conn, f'Deleted warranty connection {conn.name}')
    conn.delete()
    messages.success(request, 'Warranty connection deleted. Warranty dates already on assets are kept.')
    return redirect('integrations:warranty_list')


@login_required
@user_passes_test(_warranty_staff)
@require_POST
def warranty_test(request, pk):
    """Look up one serial number with this connection (nothing is saved to
    an asset)."""
    from ..models import WarrantyConnection
    from ..warranty_lookup import lookup_serial
    conn = get_object_or_404(WarrantyConnection, pk=pk)
    serial = (request.POST.get('serial') or '').strip()[:100]
    if not serial:
        messages.error(request, 'Enter a serial number to test with.')
        return redirect('integrations:warranty_list')
    res = lookup_serial(conn, serial)
    if res.get('success'):
        messages.success(request, f'{conn.name}: {serial} — {res.get("service_level") or "found"}, '
                                  f'expires {res.get("expires_on") or "unknown"}.')
    else:
        messages.error(request, f'{conn.name}: {res.get("error")}')
    return redirect('integrations:warranty_list')


@login_required
@require_POST
def warranty_check_asset(request, asset_id):
    """'Check warranty now' on the asset page. Needs assets_edit for the
    asset's customer; other customers' assets are 404."""
    from accounts.permission_utils import can_act_on_record, can_view_row
    from assets.models import Asset
    from ..warranty_lookup import lookup_asset
    asset = get_object_or_404(Asset.objects.select_related('organization'), pk=asset_id)
    # 117.4 / 117.41: the asset itself must be in reach (an own / assigned-records
    # grant reaches only those assets), with assets_edit on it.
    if not can_view_row(request.user, asset, 'assets_view'):
        raise Http404
    if not can_act_on_record(request.user, asset, 'assets_edit'):
        raise PermissionDenied
    out = lookup_asset(asset)
    level = {'updated': messages.success, 'error': messages.error}.get(out['state'], messages.info)
    level(request, f'Warranty: {out["message"]}')
    return redirect('assets:asset_detail', pk=asset.pk)
