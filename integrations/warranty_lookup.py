"""73.5: the one warranty lookup path.

Credentials live only in `WarrantyConnection` (sealed JSON). The vendor
credentials that used to sit on System Settings (dell_api_key, hp_client_*,
lenovo_client_*) were moved into platform-owned connections by migration
integrations 0046 and are no longer read.

Connection choice for an asset: an active connection of the vendor's type
owned by the asset's customer, else the platform-owned (MSP-wide) one. Every
caller — the scheduled `warranty_check` task, the asset page's "Check
warranty" action and the connection test — goes through `lookup_asset` /
`lookup_serial`.
"""
import logging

from django.db.models import Q
from django.utils import timezone

logger = logging.getLogger('integrations.warranty')

# Asset types worth a warranty lookup (PCs and servers).
WARRANTY_CHECK_TYPES = ['desktop', 'laptop', 'workstation', 'server', 'thin_client', 'tablet']

# Checked in order: HPE before HP so enterprise kit never goes to HP Inc.
VENDOR_IDENTIFIERS = [
    ('dell', ('dell', 'alienware')),
    ('hpe', ('hewlett packard enterprise', 'hewlett-packard enterprise', 'hpe')),
    ('hp', ('hp', 'hewlett-packard', 'hewlett packard')),
    ('lenovo', ('lenovo', 'thinkpad', 'thinkcentre', 'thinkstation')),
]


def vendor_for(manufacturer):
    m = (manufacturer or '').lower().strip()
    if not m:
        return None
    for vendor, idents in VENDOR_IDENTIFIERS:
        for ident in idents:
            if ident == 'hp' or ident == 'hpe':
                # short tokens must be a whole word ("hp", "HP Inc.", "hpe")
                words = m.replace(',', ' ').replace('.', ' ').split()
                if ident in words:
                    return vendor
            elif ident in m:
                return vendor
    return None


def connection_for(vendor, organization_id=None):
    from .models import WarrantyConnection
    qs = WarrantyConnection.objects.filter(is_active=True, provider_type=vendor)
    if organization_id is not None:
        own = qs.filter(organization_id=organization_id).order_by('pk').first()
        if own is not None:
            return own
    return qs.filter(organization__isnull=True).order_by('pk').first()


def lookup_serial(connection, serial):
    """Run one lookup on a connection and record the outcome on it."""
    from .providers.warranty import get_warranty_provider
    provider = get_warranty_provider(connection)
    if provider is None:
        res = {'success': False, 'expires_on': None, 'service_level': '',
               'error': 'This connection type has no lookup adapter.'}
    else:
        try:
            res = provider.lookup_warranty(serial)
        except Exception as exc:  # adapter bug: recorded, never shown raw
            logger.exception('warranty lookup failed on connection %s', connection.pk)
            res = {'success': False, 'expires_on': None, 'service_level': '',
                   'error': f'Lookup failed ({exc.__class__.__name__}).'}
    connection.last_lookup_at = timezone.now()
    connection.last_error = '' if res.get('success') else str(res.get('error') or '')[:1000]
    connection.save(update_fields=['last_lookup_at', 'last_error', 'updated_at'])
    return res


def lookup_asset(asset, save=True):
    """Look up and (by default) store the asset's warranty.
    Returns {'state': 'updated'|'skipped'|'error', 'message', 'result'}."""
    serial = (asset.serial_number or '').strip()
    if not serial:
        return {'state': 'skipped', 'message': 'The asset has no serial number.', 'result': None}
    vendor = vendor_for(asset.manufacturer)
    if vendor is None:
        return {'state': 'skipped', 'message': 'No warranty lookup for this manufacturer.', 'result': None}
    conn = connection_for(vendor, asset.organization_id)
    if conn is None:
        return {'state': 'skipped', 'result': None,
                'message': f'No active {vendor.upper()} warranty connection (Integrations → Warranty).'}
    res = lookup_serial(conn, serial)
    if not res.get('success'):
        return {'state': 'error', 'message': res.get('error') or 'Lookup failed.', 'result': res}
    if save:
        asset.warranty_expiry = res.get('expires_on')
        asset.warranty_status = (res.get('service_level') or '')[:100]
        asset.warranty_checked_at = timezone.now()
        asset.save(update_fields=['warranty_expiry', 'warranty_status', 'warranty_checked_at'])
    return {'state': 'updated', 'message': res.get('service_level') or 'Updated.', 'result': res}


def check_all(queryset=None):
    """Scheduled pass over every eligible asset. Returns counts."""
    from assets.models import Asset
    qs = queryset if queryset is not None else Asset.objects.all()
    qs = qs.filter(asset_type__in=WARRANTY_CHECK_TYPES).exclude(serial_number='').exclude(manufacturer='')
    counts = {'updated': 0, 'error': 0, 'skipped': 0}
    for asset in qs.iterator():
        out = lookup_asset(asset)
        counts[out['state']] += 1
    return counts


def connections_visible_q(user):
    """Platform connections for staff who reach every customer, plus their
    customers' own."""
    from accounts.permission_utils import orgs_with_perm
    ids = orgs_with_perm(user, 'assets_view')
    if ids is None:
        return Q()
    return Q(organization_id__in=ids)
