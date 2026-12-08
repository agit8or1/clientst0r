"""Phase 21.3 / 21.4 / 21.5 — scan an asset label from the phone.

One page (`assets:asset_scan`) reads a barcode or QR code with the camera
(the browser's BarcodeDetector, or the bundled html5-qrcode decoder where the
browser has none), an NFC tag (Web NFC, Android Chrome) or a typed value, and
asks `assets:asset_scan_resolve` which assets the code belongs to.

The lookup is the security boundary: it runs on the server, only for MSP
technicians, and only over the customers where the technician's role includes
`assets_view` (accounts.permission_utils.orgs_with_perm). A code that belongs to
another customer answers exactly like a code that matches nothing.
"""
import re

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import NoReverseMatch, reverse
from django.views.decorators.http import require_GET

from core.permissions_policy import allow_browser_features

from .models import Asset

MAX_CODES = 5          # one camera read + NDEF records + the tag serial
MAX_CODE_LENGTH = 500
MAX_RESULTS = 10
_ASSET_PATH = re.compile(r'/assets/(\d{1,12})(?:/|$)')
_HEX = re.compile(r'[^0-9a-f]')


def _staff_only(request):
    from psa.visibility import is_msp_staff
    if not is_msp_staff(request.user):
        raise PermissionDenied('The asset scanner is for MSP technicians.')


def scoped_assets(user):
    """Assets on customers where `user` may view assets."""
    from accounts.permission_utils import orgs_with_perm
    qs = Asset.objects.select_related('organization')
    allowed = orgs_with_perm(user, 'assets_view')
    if allowed is None:
        return qs
    return qs.filter(organization_id__in=allowed)


def clean_codes(raw_codes):
    """Trimmed, de-duplicated, bounded list of scanned values."""
    out = []
    for raw in raw_codes:
        code = (raw or '').strip()[:MAX_CODE_LENGTH]
        if code and code not in out:
            out.append(code)
        if len(out) >= MAX_CODES:
            break
    return out


def _mac_forms(code):
    """A scanned MAC in the shapes assets store it in (00:11:.. / 00-11-.. / 0011..)."""
    hexed = _HEX.sub('', code.lower())
    if len(hexed) != 12 or len(code) > 17:
        return []
    pairs = [hexed[i:i + 2] for i in range(0, 12, 2)]
    forms = {':'.join(pairs), '-'.join(pairs), hexed}
    return sorted(forms | {f.upper() for f in forms})


def match_codes(user, codes):
    """[(asset, matched_on, code)] for `codes`, inside the user's scope.

    Exact matches on the asset link (a printed label holding the asset's URL),
    asset tag, serial number, MAC, IP, hostname and name come first; when none
    hit, a code of four or more characters is tried as part of a tag or serial.
    """
    base = scoped_assets(user)
    found, seen = [], set()

    def add(qs, label, code):
        for asset in qs.order_by('name')[:MAX_RESULTS]:
            if asset.pk not in seen and len(found) < MAX_RESULTS:
                seen.add(asset.pk)
                found.append((asset, label, code))

    for code in codes:
        m = _ASSET_PATH.search(code)
        if m:
            add(base.filter(pk=int(m.group(1))), 'asset link', code)
        add(base.filter(asset_tag__iexact=code).exclude(asset_tag=''), 'asset tag', code)
        add(base.filter(serial_number__iexact=code).exclude(serial_number=''), 'serial number', code)
        macs = _mac_forms(code)
        if macs:
            add(base.filter(mac_address__in=macs), 'MAC address', code)
        if re.fullmatch(r'[0-9a-fA-F:.]{2,45}', code) and ('.' in code or code.count(':') >= 2) and not macs:
            try:
                add(base.filter(ip_address=code), 'IP address', code)
            except Exception:  # noqa: BLE001 — not an address the field accepts
                pass
        add(base.filter(Q(hostname__iexact=code) & ~Q(hostname='')), 'hostname', code)
        add(base.filter(name__iexact=code), 'name', code)
    if not found:
        for code in codes:
            if len(code) >= 4:
                add(base.filter(Q(asset_tag__icontains=code) | Q(serial_number__icontains=code)),
                    'partial tag or serial', code)
    return found


def _asset_row(asset, matched_on, code):
    try:
        workspace = reverse('assets:device_workspace', args=[asset.pk])
    except NoReverseMatch:  # pragma: no cover
        workspace = ''
    return {
        'id': asset.pk,
        'name': asset.name,
        'customer': asset.organization.name,
        'asset_type': asset.get_asset_type_display(),
        'asset_tag': asset.asset_tag,
        'serial_number': asset.serial_number,
        'matched_on': matched_on,
        'code': code,
        'url': reverse('assets:asset_detail', args=[asset.pk]),
        'workspace_url': workspace,
        'new_ticket_url': reverse('psa:ticket_create') + f'?asset={asset.pk}',
    }


@login_required
@require_GET
@allow_browser_features('camera')
def asset_scan(request):
    """The scanner page: camera, NFC and typed entry."""
    _staff_only(request)
    return render(request, 'assets/asset_scan.html', {
        'resolve_url': reverse('assets:asset_scan_resolve'),
    })


@login_required
@require_GET
def asset_scan_resolve(request):
    """JSON: the assets a scanned value belongs to (repeat `code` for several)."""
    _staff_only(request)
    codes = clean_codes(request.GET.getlist('code'))
    if not codes:
        return JsonResponse({'ok': False, 'error': 'Scan or type a code first.', 'results': []}, status=400)
    source = (request.GET.get('source') or 'typed').strip()[:10]
    if source not in ('camera', 'nfc', 'typed'):
        source = 'typed'
    rows = [_asset_row(a, label, code) for a, label, code in match_codes(request.user, codes)]
    return JsonResponse({'ok': True, 'codes': codes, 'source': source, 'results': rows})
