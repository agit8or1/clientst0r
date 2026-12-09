"""Read models for pages and other modules (no provider calls here).

* customer_summary   — dashboard row per customer (106.3)
* device_counts      — verified managed-device counts per customer, for
                       billing review (92.7): only current devices from
                       connections whose last sync is fresh count; anything
                       else is reported as unverified, never guessed.
* asset_mdm_panel    — MDM facts for one asset with source and age (106.6)
* unified_rows       — asset / RMM / MDM per device for the unified report (106.6)
"""
from collections import Counter
from datetime import timedelta

from django.utils import timezone

from .access import VIEW
from .alerts import connection_freshness
from .models import MdmAlert, MdmConnection, MdmDevice, MdmPolicy


def age_text(when, now=None):
    if when is None:
        return 'never'
    now = now or timezone.now()
    secs = max(int((now - when).total_seconds()), 0)
    if secs < 3600:
        return f'{secs // 60} min ago'
    if secs < 86400:
        return f'{secs // 3600} h ago'
    return f'{secs // 86400} d ago'


def _fresh_connection_ids(now):
    return {c.pk for c in MdmConnection.objects.filter(active=True) if connection_freshness(c, now) == 'fresh'}


def customer_summary(org, now=None):
    now = now or timezone.now()
    org_id = getattr(org, 'pk', org)
    devices = list(MdmDevice.objects.filter(organization_id=org_id, removed_at__isnull=True)
                   .select_related('connection'))
    policy = MdmPolicy.for_org(org_id)
    fresh = _fresh_connection_ids(now)
    stale_cutoff = now - timedelta(days=policy.stale_days)
    conns = {d.connection_id for d in devices}
    return {
        'org': org, 'org_id': org_id, 'total': len(devices),
        'noncompliant': sum(1 for d in devices if d.compliance in ('noncompliant', 'error')),
        'unencrypted': sum(1 for d in devices if d.encrypted is False),
        'stale': sum(1 for d in devices if d.last_checkin_at and d.last_checkin_at < stale_cutoff),
        'unmatched': sum(1 for d in devices if not d.asset_id),
        'review': sum(1 for d in devices if d.link_status == MdmDevice.LINK_REVIEW),
        'open_alerts': MdmAlert.objects.filter(organization_id=org_id, status__in=['open', 'acknowledged']).count(),
        'data_current': bool(conns) and conns <= fresh,
        'platforms': Counter(d.get_platform_display() for d in devices).most_common(),
    }


def customers_with_data(orgs):
    from core.models import Organization
    ids = set(MdmDevice.objects.filter(organization__in=orgs).values_list('organization_id', flat=True))
    ids |= set(MdmConnection.objects.filter(organization__in=orgs).values_list('organization_id', flat=True))
    return Organization.objects.filter(pk__in=ids).order_by('name')


def device_counts(org, now=None):
    """Verified device counts for one customer (92.7 billing review input).

    One physical device enrolled in two providers counts once: devices matched
    to the same asset are folded together; unmatched devices count by serial
    (or by provider ID when no serial). Returns
    {'verified': bool, 'total', 'by_platform', 'by_ownership', 'unverified_connections', 'as_of'}."""
    now = now or timezone.now()
    org_id = getattr(org, 'pk', org)
    devices = list(MdmDevice.objects.filter(organization_id=org_id, removed_at__isnull=True)
                   .select_related('connection'))
    fresh = _fresh_connection_ids(now)
    stale_conns = sorted({d.connection.name for d in devices if d.connection_id not in fresh})
    seen, platforms, owners = set(), Counter(), Counter()
    for d in devices:
        if d.connection_id not in fresh:
            continue
        key = (f'asset:{d.asset_id}' if d.asset_id else
               f'serial:{d.serial_number.strip().casefold()}' if d.serial_number.strip() else f'id:{d.pk}')
        if key in seen:
            continue
        seen.add(key)
        platforms[d.platform] += 1
        owners[d.ownership] += 1
    syncs = [c.last_sync_at for c in MdmConnection.objects.filter(pk__in={d.connection_id for d in devices} & fresh)]
    return {'verified': not stale_conns and bool(devices), 'total': len(seen), 'by_platform': dict(platforms),
            'by_ownership': dict(owners), 'unverified_connections': stale_conns,
            'as_of': min(syncs) if syncs else None}


def device_row(d, now=None):
    now = now or timezone.now()
    freshness = connection_freshness(d.connection, now)
    return {'device': d, 'source': d.connection.get_provider_display(), 'connection': d.connection.name,
            'synced': age_text(d.connection.last_sync_at, now), 'checkin': age_text(d.last_checkin_at, now)
            if d.last_checkin_at else 'not reported',
            'current': freshness == 'fresh' and d.removed_at is None, 'freshness': freshness}


def asset_mdm_panel(asset, user, now=None):
    """MDM devices matched to this asset, each with source and data age.
    None when the user may not see MDM data at the asset's customer."""
    from .access import can_act_on
    if not can_act_on(user, asset.organization_id, VIEW):
        return None
    devices = list(asset.mdm_devices.filter(organization_id=asset.organization_id).select_related('connection'))
    if not devices:
        return None
    now = now or timezone.now()
    return [device_row(d, now) for d in devices]


def unified_rows(org_ids, limit=2000, user=None):
    """One row per device across sources: assets with whatever RMM and MDM
    report about them, then MDM devices matched to no asset. With `user`,
    RMM devices follow the RMM data rule (integrations.rmm_visibility)."""
    from assets.models import Asset
    from integrations.models import RMMDevice
    now = timezone.now()
    mdm = list(MdmDevice.objects.filter(organization_id__in=org_ids, removed_at__isnull=True)
               .select_related('connection', 'organization', 'asset'))
    by_asset = {}
    for d in mdm:
        if d.asset_id:
            by_asset.setdefault(d.asset_id, []).append(d)
    rmm_by_asset = {}
    rmm_qs = RMMDevice.objects.filter(organization_id__in=org_ids, linked_asset__isnull=False)
    if user is not None:
        from integrations.rmm_visibility import scope_devices
        rmm_qs = scope_devices(rmm_qs, user)
    for r in rmm_qs.select_related('connection'):
        if r.is_exposed:
            rmm_by_asset.setdefault(r.linked_asset_id, []).append(r)
    asset_ids = set(by_asset) | set(rmm_by_asset)
    rows = []
    for a in Asset.objects.filter(pk__in=asset_ids, organization_id__in=org_ids).select_related('organization') \
            .order_by('organization__name', 'name')[:limit]:
        rows.append({'customer': a.organization, 'asset': a, 'name': a.name, 'serial': a.serial_number,
                     'rmm': [{'device': r, 'source': r.connection.get_provider_type_display(),
                              'age': age_text(r.data_refreshed_at or r.last_seen, now)} for r in rmm_by_asset.get(a.pk, [])],
                     'mdm': [device_row(d, now) for d in by_asset.get(a.pk, [])]})
    for d in mdm:
        if not d.asset_id and len(rows) < limit:
            rows.append({'customer': d.organization, 'asset': None, 'name': str(d), 'serial': d.serial_number,
                         'rmm': [], 'mdm': [device_row(d, now)]})
    return rows
