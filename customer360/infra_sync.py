"""116.14: integrations fill the infrastructure records (optional providers).

Reads only what each integration's own sync already stored — no extra
outbound call, nothing on a page-render path:

* RMM devices (integrations.RMMDevice, integrations.sync.RMMSync):
  - placement: a device's RMM site whose name matches exactly one of the
    customer's locations (case-insensitive, like the subnet backfill) places
    the linked asset at that location;
  - Active Directory: the domain a device reports it is joined to becomes a
    DirectoryEnvironment (kind AD) with the sites of its members.
* UniFi controllers (integrations.UnifiConnection.cached_data):
  networks with a DHCP server become DHCP scopes, site-to-site / remote-user
  / client VPN networks become VPN connections, at the location whose name
  matches the controller site.
* Microsoft 365 connections owned by a customer: the Entra tenant becomes a
  DirectoryEnvironment (kind Entra) with its tenant ID.

Directory and cloud environments, VPN and DHCP are what these integrations
report; nothing reports high-availability groups, so those stay manual.

Every value goes through customer360.provenance.sync_field: empty fields are
filled, values a person changed or verified are proposed in the
reconciliation queue, never overwritten. A record created from a source and
deleted by a person afterwards is not created again. Platform-owned
connections fill a customer only through their own customer mapping
(RMM device ownership, the controller's site → customer map).

``fill_customer(org)`` runs everything for one customer from stored data
(the Infrastructure page's "Fill from integrations"); ``after_rmm_sync`` /
``after_unifi_sync`` / ``after_m365_sync`` are the integration hooks and never
raise.
"""
from __future__ import annotations

import ipaddress
import logging
import re
import uuid
from collections import defaultdict

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import DHCPScope, DirectoryEnvironment, VPNConnection
from .models.provenance import FieldProvenance as FP
from .provenance import Source, link_record, linked_record, sync_asset_location, sync_field

logger = logging.getLogger('customer360')

NOT_A_DOMAIN = {'', 'workgroup', 'none', 'n/a', 'null', 'unknown', 'local'}
_DOMAIN_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9.-]{0,252}$')


def _empty_stats():
    return {'placed': 0, 'directories': 0, 'dhcp_scopes': 0, 'vpns': 0, 'conflicts': 0, 'skipped': 0}


def _locations_by_name(org):
    from .sites import customer_locations
    out = defaultdict(list)
    for loc in customer_locations(org):
        out[loc.name.strip().casefold()].append(loc)
    return out


def _match_location(by_name, name):
    rows = by_name.get((name or '').strip().casefold()) or []
    return rows[0] if len(rows) == 1 else None


def _conflicts(org):
    return FP.objects.filter(organization=org, status=FP.STATUS_CONFLICT).count()


# -- RMM -----------------------------------------------------------------------------------

def device_domain(raw):
    """The Windows domain an RMM device reports it is joined to, or ''."""
    if not isinstance(raw, dict):
        return ''
    candidates = [raw.get(k) for k in ('domain', 'Domain', 'DomainName', 'domain_name', 'adDomain', 'ad_domain')]
    system = raw.get('system')
    if isinstance(system, dict):
        candidates += [system.get('domain'), system.get('Domain')]
    for value in candidates:
        if not isinstance(value, str):
            continue
        value = value.strip().rstrip('.')
        if value.casefold() in NOT_A_DOMAIN or not _DOMAIN_RE.match(value):
            continue
        if raw.get('domainRole') in ('Workgroup', 'workgroup'):
            continue
        return value.lower() if '.' in value else value.upper()
    return ''


def _rmm_devices(org, connection=None):
    from integrations.models import RMMDevice
    qs = RMMDevice.objects.filter(organization=org, ownership_status=RMMDevice.OWNERSHIP_RESOLVED,
                                  connection__is_active=True).select_related('connection', 'linked_asset')
    if connection is not None:
        qs = qs.filter(connection=connection)
    return qs


def fill_from_rmm(org, connection=None, stats=None):
    stats = stats if stats is not None else _empty_stats()
    by_name = _locations_by_name(org)
    now = timezone.now()
    domains = defaultdict(lambda: {'devices': [], 'locations': set()})
    for device in _rmm_devices(org, connection):
        label = f'{device.connection.get_provider_type_display()}: {device.connection.name}'
        loc = _match_location(by_name, device.site_name)
        asset = device.linked_asset
        if loc is not None and asset is not None and asset.organization_id == org.pk:
            src = Source(FP.SOURCE_RMM, f'rmm:{device.connection_id}:{device.external_id}',
                         f'{label} ({device.device_name}, site {device.site_name})')
            if sync_asset_location(asset, loc, src, now=now):
                stats['placed'] += 1
        domain = device_domain(device.raw_data)
        if domain:
            entry = domains[(device.connection_id, domain)]
            entry['devices'].append(device)
            entry['label'] = label
            if loc is not None:
                entry['locations'].add(loc.pk)
    for (conn_id, domain), entry in domains.items():
        src = Source(FP.SOURCE_RMM, f'rmm:{conn_id}:ad:{domain.casefold()}',
                     f'{entry["label"]} ({len(entry["devices"])} joined device'
                     f'{"s" if len(entry["devices"]) != 1 else ""})')
        values = {'name': domain}
        if '.' not in domain:
            values['primary_domain'] = domain
        _upsert_record(org, DirectoryEnvironment, src, stats, 'directories',
                       find=lambda d=domain: DirectoryEnvironment.objects.filter(
                           organization=org, kind=DirectoryEnvironment.KIND_AD).filter(
                           Q(name__iexact=d) | Q(primary_domain__iexact=d)).first(),
                       create={'kind': DirectoryEnvironment.KIND_AD, 'name': domain,
                               'notes': f'Created from {src.label}.'},
                       values=values, m2m={'locations': entry['locations']}, now=now)
    return stats


# -- UniFi ---------------------------------------------------------------------------------

def _net(subnet):
    try:
        return ipaddress.ip_network(subnet, strict=False)
    except (TypeError, ValueError):
        return None


VPN_PURPOSES = {'site-vpn': 'site_to_site', 'remote-user-vpn': 'remote_access', 'vpn-client': 'remote_access'}


def _vpn_protocol(net):
    for key in ('vpn_type', 'vpn_protocol', 'protocol'):
        value = net.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:60]
    return ''


def _subnet_for(org, network):
    if network is None:
        return None
    from monitoring.models import Subnet
    for s in Subnet.objects.filter(organization=org).only('id', 'network'):
        if _net(s.network) == network:
            return s
    return None


def fill_from_unifi_site(org, connection, site, stats=None):
    """One controller site already resolved to `org`."""
    stats = stats if stats is not None else _empty_stats()
    now = timezone.now()
    loc = _match_location(_locations_by_name(org), site.get('name'))
    site_key = str(site.get('id') or site.get('name') or 'default')
    for net in site.get('vlans') or []:
        if not isinstance(net, dict) or not net.get('name'):
            continue
        net_id = str(net.get('_id') or net.get('id') or net.get('name'))
        name = str(net['name'])[:255]
        ref = f'unifi:{connection.pk}:{site_key}:{net_id}'
        purpose = (net.get('purpose') or '').strip()
        label = f'UniFi: {connection.name} (site {site.get("name") or site_key}, network {name})'
        if purpose in VPN_PURPOSES:
            src = Source(FP.SOURCE_UNIFI, ref, label)
            values = {'name': name, 'vpn_type': VPN_PURPOSES[purpose], 'protocol': _vpn_protocol(net),
                      'remote_endpoint': str(net.get('ipsec_peer_ip') or net.get('server_address') or '')[:255],
                      'local_endpoint': str(net.get('ipsec_local_ip') or '')[:255]}
            _upsert_record(org, VPNConnection, src, stats, 'vpns',
                           find=lambda n=name: VPNConnection.objects.filter(organization=org, name__iexact=n).first(),
                           create={'name': name, 'vpn_type': VPN_PURPOSES[purpose],
                                   'notes': f'Created from {label}.'},
                           values=values, m2m={'locations': {loc.pk} if loc else set()}, now=now)
            continue
        if not net.get('dhcpd_enabled'):
            continue
        start, end = net.get('dhcpd_start'), net.get('dhcpd_stop')
        try:
            a, b = ipaddress.ip_address(start), ipaddress.ip_address(end)
        except (TypeError, ValueError):
            stats['skipped'] += 1
            continue
        if a.version != b.version or b < a:
            stats['skipped'] += 1
            continue
        network = _net(net.get('ip_subnet'))
        subnet = _subnet_for(org, network)
        if subnet is not None and network is not None and (a not in network or b not in network):
            subnet = None
        lease = net.get('dhcpd_leasetime')
        values = {'name': name, 'range_start': str(a), 'range_end': str(b),
                  'lease_time': f'{int(lease)} seconds' if str(lease or '').isdigit() else '',
                  'location_id': loc.pk if loc else None, 'subnet_id': subnet.pk if subnet else None}
        src = Source(FP.SOURCE_UNIFI, ref, label)
        _upsert_record(org, DHCPScope, src, stats, 'dhcp_scopes',
                       find=lambda x=str(a), y=str(b): DHCPScope.objects.filter(
                           organization=org, range_start=x, range_end=y).first(),
                       create={'name': name, 'range_start': str(a), 'range_end': str(b),
                               'location_id': loc.pk if loc else None, 'subnet_id': subnet.pk if subnet else None,
                               'notes': f'Created from {label}.'},
                       values=values, now=now)
    return stats


def _unifi_connections(org=None):
    from integrations.models import UnifiConnection
    qs = UnifiConnection.objects.filter(is_active=True)
    if org is not None:
        # The customer's own controllers, and platform controllers that map a site to it.
        qs = qs.filter(Q(organization=org) | Q(organization__isnull=True))
    return qs


def fill_from_unifi(connection, org=None, stats=None):
    """Every site of `connection` that resolves to a customer (only `org`'s
    when given)."""
    from integrations.network_assets import resolve_unifi_sites
    stats = stats if stats is not None else _empty_stats()
    data = connection.cached_data or {}
    sites = [s for s in (data.get('sites') or []) if isinstance(s, dict)]
    if not sites:
        return stats
    for res in resolve_unifi_sites(connection, sites):
        if not res.importable or (org is not None and res.organization.pk != org.pk):
            continue
        site = next((s for s in sites if str(s.get('id') or '') == res.site_id
                     or (not res.site_id and s.get('name') == res.site_name)), None)
        if site is not None:
            fill_from_unifi_site(res.organization, connection, site, stats)
    return stats


# -- Microsoft 365 ---------------------------------------------------------------------------

def _primary_domain(data):
    counts = defaultdict(int)
    for u in (data or {}).get('users') or []:
        upn = (u.get('userPrincipalName') or '') if isinstance(u, dict) else ''
        if '@' in upn:
            domain = upn.rsplit('@', 1)[1].lower()
            if not domain.endswith('.onmicrosoft.com'):
                counts[domain] += 1
    return max(counts, key=counts.get) if counts else ''


def fill_from_m365(connection, stats=None):
    """A customer's own Microsoft 365 connection → its Entra tenant."""
    stats = stats if stats is not None else _empty_stats()
    org = connection.organization
    if org is None or not connection.is_active:
        return stats
    try:
        tenant = str(uuid.UUID(str(connection.tenant_id).strip())).lower()
    except ValueError:
        stats['skipped'] += 1
        return stats
    src = Source(FP.SOURCE_M365, f'm365:{connection.pk}:{tenant}', f'Microsoft 365: {connection.name}')
    values = {'tenant_id': tenant, 'primary_domain': _primary_domain(connection.cached_data)}
    _upsert_record(org, DirectoryEnvironment, src, stats, 'directories',
                   find=lambda: DirectoryEnvironment.objects.filter(organization=org, tenant_id__iexact=tenant).first(),
                   create={'kind': DirectoryEnvironment.KIND_ENTRA, 'name': connection.name[:255],
                           'tenant_id': tenant, 'notes': f'Created from {src.label}.'},
                   values=values)
    return stats


# -- shared --------------------------------------------------------------------------------

def _upsert_record(org, model, src, stats, counter, *, find, create, values, m2m=None, now=None):
    """The record tied to `src` (or a matching one, adopted), else a new one;
    then every value through sync_field. A tied record a person deleted is
    left deleted."""
    now = now or timezone.now()
    obj, row = linked_record(model, src)
    if row is not None and obj is None:
        stats['skipped'] += 1
        return None
    if obj is not None and obj.organization_id != org.pk:
        stats['skipped'] += 1
        return None
    try:
        return _upsert_in_tx(org, model, src, stats, counter, obj, find, create, values, m2m, now)
    except ValidationError as exc:
        logger.info('Customer 360 fill skipped %s from %s: %s', model.__name__, src.ref, exc)
        stats['skipped'] += 1
        return None


def _upsert_in_tx(org, model, src, stats, counter, obj, find, create, values, m2m, now):
    with transaction.atomic():
        created = False
        if obj is None:
            obj = find()
            if obj is None:
                obj = model(organization=org, **create)
                obj.full_clean()
                obj.save()
                created = True
                stats[counter] += 1
            link_record(obj, src, now=now)
        changed = []
        for field, value in values.items():
            if value in (None, ''):
                continue
            if sync_field(obj, field, value, src, now=now):
                changed.append(field)
        if changed:
            obj.full_clean()
            obj.save()
        for name, ids in (m2m or {}).items():
            ids = set(ids or ())
            if ids and (created or not _verified(obj)):
                getattr(obj, name).add(*ids)
    return obj


def _verified(obj):
    from .provenance import _record_verified
    return _record_verified(obj)


def fill_customer(org):
    """Everything for one customer, from stored integration data. Returns stats."""
    stats = _empty_stats()
    fill_from_rmm(org, stats=stats)
    for conn in _unifi_connections(org):
        try:
            fill_from_unifi(conn, org=org, stats=stats)
        except Exception:  # noqa: BLE001
            logger.exception('UniFi fill failed for %s / %s', org.pk, conn.pk)
    from integrations.models import M365Connection
    for conn in M365Connection.objects.filter(organization=org, is_active=True):
        fill_from_m365(conn, stats=stats)
    stats['conflicts'] = _conflicts(org)
    return stats


# -- integration hooks (never raise) --------------------------------------------------------

def after_rmm_sync(connection):
    try:
        from core.models import Organization
        org_ids = (connection.devices.filter(organization__isnull=False)
                   .values_list('organization_id', flat=True).distinct())
        for org in Organization.objects.filter(pk__in=list(org_ids)):
            fill_from_rmm(org, connection=connection)
    except Exception:  # noqa: BLE001
        logger.exception('Customer 360 fill after RMM sync failed for %s', connection)


def after_unifi_sync(connection):
    try:
        fill_from_unifi(connection)
    except Exception:  # noqa: BLE001
        logger.exception('Customer 360 fill after UniFi sync failed for %s', connection)


def after_m365_sync(connection):
    try:
        fill_from_m365(connection)
    except Exception:  # noqa: BLE001
        logger.exception('Customer 360 fill after Microsoft 365 sync failed for %s', connection)


def has_sources(org):
    """Any integration that can fill this customer's records is configured:
    the "Fill from integrations" control is shown only then (standalone
    installs see nothing about integrations here)."""
    from integrations.models import M365Connection, RMMDevice
    return (RMMDevice.objects.filter(organization=org, connection__is_active=True).exists()
            or _unifi_connections(org).exists()
            or M365Connection.objects.filter(organization=org, is_active=True).exists())
