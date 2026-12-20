"""119.5 Inventory writers: one per existing source of technology facts.

Every writer reads rows Clientst0r already stores (no outside call, nothing
scanned) and returns `writer.Item`s for one customer, plus the health line of
each source connection and the connections to hold (disconnected or failing:
their earlier observations are kept and marked stale, never retired, never
shown as current).

| Key | Source | Facts |
|---|---|---|
| `assets` | documented assets (manual documentation, first-class) | operating system, hardware model, firmware |
| `external_services` | Threat & Exposure external services | application and version, operating system |
| `business_apps` | Customer 360 business applications | application and version (per server asset) |
| `cloud_services` | Customer 360 cloud services | cloud platform in use |
| `rmm` | RMM devices and software of every RMM connection (resolved owner only) | operating system, hardware, installed software |
| `mdm` | device management devices (mapped customer only) | operating system, hardware, apps |
| `network_controllers` | UniFi / Omada / Grandstream devices imported as assets | hardware model, firmware |
| `netconfig` | network configuration backup targets | network operating system / firmware version |
| `endpoint_protection` | 118.8 endpoint protection states (RMM, MDM, asset and alert records) | security product per endpoint |
| `backup_systems` | backup monitoring protected systems confirmed to an asset | backup product protecting the asset |

RMM devices that are network appliances (the RMM's network device class, or a
known firewall / network vendor such as SonicWall or Fortinet) give a firmware
fact, not an operating system (119.25).

`stamps(now)` returns {customer id: stamp} with one or two aggregate queries
for every customer at once; the runner skips a customer whose stamp did not
change since the last successful run (incremental by source sync time).
`collect(org, ctx)` runs a fixed number of queries per customer.

Freshness: documented records are fresh for the module's "default
freshness" days after their last edit (audit G2: documentation is not fresh
forever); synchronized records for `FRESH_DAYS` after the source's last
successful sync. A connection that is inactive or whose last sync failed is
held (spec 7; an expired NinjaOne token, audit G5, reads stale).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta

from django.db.models import Count, F, Max, OuterRef, Q, Subquery
from django.urls import NoReverseMatch, reverse

from . import fingerprints as FP
from .writer import Item, fingerprint, legacy_fingerprint

FAILED_STATUSES = ('failed', 'error', 'auth_failed', 'unauthorized')


def _path(name, *args):
    try:
        return reverse(name, args=args)
    except NoReverseMatch:   # pragma: no cover - an app not installed
        return ''


def _ct_id(app_label, model):
    from django.apps import apps
    from django.contrib.contenttypes.models import ContentType
    try:
        return ContentType.objects.get_for_model(apps.get_model(app_label, model)).pk
    except LookupError:   # pragma: no cover
        return None


def _iso(dt):
    return dt.isoformat() if dt else None


def connection_state(conn, now, fresh_days):
    """(connected, stale, note) of a connection row with is_active /
    last_sync_at / last_sync_status (RMM, network controllers, MDM)."""
    active = getattr(conn, 'is_active', getattr(conn, 'active', True))
    status = (getattr(conn, 'last_sync_status', '') or '').lower()
    failed = (not active) or status in FAILED_STATUSES
    last = getattr(conn, 'last_sync_at', None)
    stale = failed or last is None or last < now - timedelta(days=fresh_days)
    if not active:
        note = 'connection disabled'
    elif status in FAILED_STATUSES:
        note = 'last synchronization failed'
    elif last is None:
        note = 'never synchronized'
    elif stale:
        note = f'no successful synchronization for more than {fresh_days} days'
    else:
        note = ''
    return (not failed), stale, note


@dataclass
class Collected:
    items: list = field(default_factory=list)
    hold: set = field(default_factory=set)          # (content type id, object id)
    health: list = field(default_factory=list)      # [{name, at, connected, stale, note}]
    identity_records: list = field(default_factory=list)


class Writer:
    key = ''
    label = ''
    source = 'integration'
    identity = False          # contributes records to asset consolidation
    fresh_days = 7

    def stamps(self, now):   # pragma: no cover - interface
        raise NotImplementedError

    def collect(self, org, ctx):   # pragma: no cover - interface
        raise NotImplementedError


def _group_stamps(qs, *fields):
    """{organization id: tuple of rows} from a values('organization', ...).annotate(...) queryset."""
    out = {}
    for row in qs:
        org = row.pop('organization')
        if org is None:
            continue
        out.setdefault(org, []).append(tuple(str(row[k]) for k in sorted(row)))
    return {k: tuple(sorted(v)) for k, v in out.items()}


# --- documentation -----------------------------------------------------------------------------------------------

class AssetsWriter(Writer):
    key, label, source, identity = 'assets', 'Documented assets', 'clientst0r_record', True

    def stamps(self, now):
        from assets.models import Asset
        return _group_stamps(Asset.objects.order_by().values('organization').annotate(n=Count('pk'),
                                                                                       at=Max('updated_at')))

    def collect(self, org, ctx):
        from assets.models import Asset
        out = Collected()
        days = ctx['doc_days']
        for a in Asset.objects.filter(organization=org).order_by('pk').only(
                'pk', 'name', 'manufacturer', 'model', 'os_name', 'os_version', 'firmware_version', 'serial_number',
                'mac_address', 'updated_at', 'asset_type'):
            rec = f'asset:{a.pk}'
            ident = ('asset', rec)
            base = dict(organization_id=org.pk, source_record_id=rec, asset_id=a.pk, identity_key=ident,
                        source=self.source, observed_at=a.updated_at, last_sync_at=a.updated_at,
                        fresh_until=a.updated_at + timedelta(days=days), confidence=60,
                        evidence_reference=_path('assets:asset_detail', a.pk), source_label='Documented asset')
            hw = ' '.join(x for x in (a.manufacturer, a.model) if x)
            if hw:
                out.items.append(Item(kind='hardware', fingerprint='hardware', vendor=a.manufacturer, product=hw,
                                      **base))
            if a.firmware_version:
                out.items.append(Item(kind='firmware', fingerprint='firmware', vendor=a.manufacturer,
                                      product=hw or a.get_asset_type_display(), version=a.firmware_version, **base))
            if a.os_name:
                out.items.append(Item(kind='os', fingerprint='os', product=a.os_name, version=a.os_version, **base))
            out.identity_records.append(ctx['record']('asset', rec, label=a.name, serial=a.serial_number,
                                                      macs=[a.mac_address], asset_id=a.pk, last_seen=a.updated_at))
        out.health.append({'name': 'Documented assets', 'at': None, 'connected': True, 'stale': False,
                           'note': f'documentation is fresh for {days} days after its last edit'})
        return out


class ExternalServicesWriter(Writer):
    key, label, source = 'external_services', 'External services (Threat & Exposure)', 'clientst0r_record'

    def stamps(self, now):
        from ..models import ExternalService
        return _group_stamps(ExternalService.objects.filter(is_archived=False).order_by().values('organization')
                             .annotate(n=Count('pk'), at=Max('updated_at')))

    def collect(self, org, ctx):
        from ..models import ExternalService
        out = Collected()
        days = ctx['doc_days']
        for s in ExternalService.objects.filter(organization=org, is_archived=False).order_by('pk').only(
                'pk', 'name', 'app_type_other', 'app_version', 'os_name', 'os_version', 'updated_at'):
            rec = f'external-service:{s.pk}'
            base = dict(organization_id=org.pk, source_record_id=rec, external_service_id=s.pk,
                        subject_label=s.name, source=self.source, observed_at=s.updated_at,
                        last_sync_at=s.updated_at, fresh_until=s.updated_at + timedelta(days=days), confidence=60,
                        evidence_reference=_path('threat_exposure:exposure_list', org.pk),
                        source_label='External service')
            out.items.append(Item(kind='service', fingerprint='app',
                                  product=' '.join(x for x in (s.name, s.app_type_other) if x),
                                  version=s.app_version, **base))
            if s.os_name:
                out.items.append(Item(kind='os', fingerprint='os', product=s.os_name, version=s.os_version, **base))
        return out


class BusinessAppsWriter(Writer):
    key, label, source = 'business_apps', 'Business applications (Customer 360)', 'clientst0r_record'

    def stamps(self, now):
        from customer360.models import BusinessApplication
        return _group_stamps(BusinessApplication.objects.filter(archived=False).order_by()
                             .values(organization=F('service__organization'))
                             .annotate(n=Count('pk'), at=Max('updated_at')))

    def collect(self, org, ctx):
        from customer360.models import BusinessApplication
        out = Collected()
        days = ctx['doc_days']
        qs = (BusinessApplication.objects.filter(service__organization=org, archived=False)
              .select_related('service', 'vendor_account__vendor').prefetch_related('server_assets').order_by('pk'))
        for app in qs:
            rec = f'business-app:{app.pk}'
            vendor = getattr(getattr(app.vendor_account, 'vendor', None), 'name', '') if app.vendor_account_id else ''
            base = dict(organization_id=org.pk, source_record_id=rec, kind='software', vendor=vendor,
                        product=app.service.name, version=app.version, subject_label=app.service.name,
                        source=self.source, observed_at=app.updated_at, last_sync_at=app.updated_at,
                        fresh_until=app.updated_at + timedelta(days=days), confidence=55,
                        source_label='Business application')
            servers = [a for a in app.server_assets.all() if a.organization_id == org.pk]
            if not servers:
                out.items.append(Item(fingerprint='app', **base))
            for a in servers:
                out.items.append(Item(fingerprint=f'asset:{a.pk}', asset_id=a.pk,
                                      identity_key=('asset', f'asset:{a.pk}'),
                                      evidence_reference=_path('assets:asset_detail', a.pk), **base))
        return out


class CloudServicesWriter(Writer):
    key, label, source = 'cloud_services', 'Cloud services (Customer 360)', 'clientst0r_record'

    def stamps(self, now):
        from customer360.models import CloudService
        return _group_stamps(CloudService.objects.filter(archived=False).order_by().values('organization')
                             .annotate(n=Count('pk'), at=Max('updated_at')))

    def collect(self, org, ctx):
        from customer360.models import CloudService
        out = Collected()
        days = ctx['doc_days']
        for c in CloudService.objects.filter(organization=org, archived=False).order_by('pk').only(
                'pk', 'name', 'platform', 'updated_at'):
            out.items.append(Item(
                organization_id=org.pk, source_record_id=f'cloud-service:{c.pk}', kind='service',
                fingerprint='platform', product=c.get_platform_display(), subject_label=c.name, source=self.source,
                observed_at=c.updated_at, last_sync_at=c.updated_at, fresh_until=c.updated_at + timedelta(days=days),
                confidence=60, source_label='Cloud service'))
        return out


# --- synchronized sources ----------------------------------------------------------------------------------------

def _software_items(base, rows):
    """Software facts of one device: fingerprint = vendor and name, plus the
    version when one device reports several installs of the same product."""
    out, seen = [], set()
    for vendor, name, version, observed in rows:
        if not name:
            continue
        fp, lfp = fingerprint(vendor, name), legacy_fingerprint(vendor, name)
        if fp in seen:
            fp, lfp = FP.with_version(fp, version), FP.legacy_with_version(lfp, version)
        seen.add(fp)
        out.append(Item(kind='software', fingerprint=fp, legacy_fingerprint=lfp, vendor=vendor or '', product=name,
                        version=version or '',
                        **dict(base, observed_at=observed or base['observed_at'])))
    return out


# 119.25: network appliances reported by an RMM (NinjaOne NETWORK_DEVICE, a Datto RMM device made by SonicWall
# ...): normalized vendor -> (vendor, firmware product). The version is the RMM's OS / firmware string with the
# product name stripped; an empty value stays "version unknown".
NETWORK_VENDORS = {
    'sonicwall': ('SonicWall', 'SonicOS'), 'fortinet': ('Fortinet', 'FortiOS'),
    'palo alto networks': ('Palo Alto Networks', 'PAN-OS'), 'watchguard': ('WatchGuard', 'Fireware'),
    'cisco meraki': ('Cisco Meraki', 'Meraki firmware'), 'meraki': ('Cisco Meraki', 'Meraki firmware'),
    'cisco': ('Cisco', 'Cisco IOS'), 'mikrotik': ('MikroTik', 'RouterOS'), 'netgate': ('Netgate', 'pfSense'),
    'sophos': ('Sophos', 'Sophos Firewall OS'), 'juniper networks': ('Juniper', 'Junos'), 'juniper': ('Juniper', 'Junos'),
    'ubiquiti': ('Ubiquiti', 'UniFi OS'), 'tp link': ('TP-Link', 'Omada firmware'), 'draytek': ('DrayTek', 'DrayOS'),
}
FIRMWARE_PREFIXES = ('sonicos', 'fortios', 'pan-os', 'panos', 'fireware', 'routeros', 'junos', 'ios-xe', 'ios',
                     'pfsense', 'sfos')


def network_firmware(device_type, manufacturer, model, os_version):
    """(vendor, product, version) when an RMM device is a network appliance, else None."""
    import re as _re
    key = _re.sub(r'\s+', ' ', _re.sub(r'[^a-z0-9 ]+', ' ', (manufacturer or '').lower())).strip()
    key = _re.sub(r'\b(inc|corp|corporation|ltd|llc|co|technologies|systems)\b', '', key).strip()
    vendor = NETWORK_VENDORS.get(key)
    text = (os_version or '').strip()
    low = text.lower()
    if vendor is None:
        for prefix, (v, prod) in {'sonicos': ('SonicWall', 'SonicOS'), 'fortios': ('Fortinet', 'FortiOS'),
                                  'pan-os': ('Palo Alto Networks', 'PAN-OS'), 'routeros': ('MikroTik', 'RouterOS'),
                                  'fireware': ('WatchGuard', 'Fireware')}.items():
            if low.startswith(prefix):
                vendor = (v, prod)
                break
    if vendor is None and device_type != 'network':
        return None
    v, prod = vendor or (manufacturer or '', ' '.join(x for x in (manufacturer, model) if x) or 'Network device')
    version = text
    for prefix in FIRMWARE_PREFIXES + ((prod.lower(),) if prod else ()):
        if version.lower().startswith(prefix):
            version = version[len(prefix):].strip(' :-v')
            break
    return v, prod, version[:120]


def _fresh_until(last_sync, observed, days):
    ref = min(x for x in (last_sync, observed) if x) if (last_sync or observed) else None
    return ref + timedelta(days=days) if ref else None


class RMMWriter(Writer):
    key, label, identity = 'rmm', 'RMM device and software inventory', True
    fresh_days = 7

    def stamps(self, now):
        from integrations.models import RMMConnection, RMMDevice, RMMSoftware
        conns = {c['pk']: c for c in RMMConnection.objects.values('pk', 'is_active', 'last_sync_status',
                                                                  'last_sync_at')}
        out = {}
        for row in (RMMDevice.objects.filter(ownership_status='resolved', organization__isnull=False).order_by()
                    .values('organization', 'connection').annotate(n=Count('pk'), at=Max('last_synced_at'))):
            c = conns.get(row['connection'], {})
            out.setdefault(row['organization'], []).append(
                ('d', row['connection'], row['n'], str(row['at']), c.get('is_active'), c.get('last_sync_status'),
                 str(c.get('last_sync_at'))))
        for row in (RMMSoftware.objects.filter(device__ownership_status='resolved',
                                               device__organization__isnull=False).order_by()
                    .values(org=F('device__organization')).annotate(n=Count('pk'), at=Max('last_synced_at'))):
            out.setdefault(row['org'], []).append(('s', row['n'], str(row['at'])))
        # Moved / unresolved devices change the stamp of the customer they left.
        for row in (RMMDevice.objects.exclude(ownership_status='resolved').exclude(organization__isnull=True)
                    .order_by().values('organization').annotate(n=Count('pk'))):
            out.setdefault(row['organization'], []).append(('u', row['n']))
        return {k: tuple(sorted(map(str, v))) for k, v in out.items()}

    def collect(self, org, ctx):
        from integrations.models import RMMConnection, RMMDevice, RMMSoftware
        out = Collected()
        now = ctx['now']
        ct = ctx['ct']('integrations', 'RMMConnection')
        dev_ct = ctx['ct']('integrations', 'RMMDevice')
        devices = list(RMMDevice.objects.filter(organization=org, ownership_status='resolved').order_by('pk').values(
            'pk', 'connection_id', 'device_name', 'manufacturer', 'model', 'serial_number', 'os_type', 'os_version',
            'mac_address', 'last_synced_at', 'last_seen', 'linked_asset_id', 'linked_asset__organization_id',
            'external_id', 'device_type'))
        conns = {c.pk: c for c in RMMConnection.objects.filter(pk__in={d['connection_id'] for d in devices})}
        state = {}
        for pk, c in conns.items():
            connected, stale, note = connection_state(c, now, self.fresh_days)
            state[pk] = connected
            if not connected:
                out.hold.add((ct, pk))
            out.health.append({'name': f'{c.get_provider_type_display()} · {c.name}', 'at': _iso(c.last_sync_at),
                               'connected': connected, 'stale': stale, 'note': note})
        software = {}
        for dev_id, vendor, name, version, synced in (
                RMMSoftware.objects.filter(device__organization=org, device__ownership_status='resolved')
                .order_by('device_id', 'pk').values_list('device_id', 'vendor', 'name', 'version', 'last_synced_at')
                .iterator(chunk_size=2000)):
            software.setdefault(dev_id, []).append((vendor, name, version, synced))
        os_labels = dict(RMMDevice.OS_TYPES)
        for d in devices:
            conn = conns.get(d['connection_id'])
            rec = f'rmm-device:{d["pk"]}'
            asset_id = d['linked_asset_id'] if d['linked_asset__organization_id'] == org.pk else None
            links = [('asset', f'asset:{asset_id}')] if asset_id else []
            out.identity_records.append(ctx['record'](
                'rmm', rec, label=d['device_name'], serial=d['serial_number'], macs=[d['mac_address']],
                rmm_id=f'{d["connection_id"]}:{d["external_id"]}', links=links,
                last_seen=d['last_seen'] or d['last_synced_at'], source_content_type_id=dev_ct,
                source_object_id=d['pk']))
            if conn is None or not state.get(conn.pk):
                continue     # held: earlier rows are kept and marked stale by the writer
            last_sync = conn.last_sync_at or d['last_synced_at']
            base = dict(organization_id=org.pk, source_record_id=rec, asset_id=asset_id, identity_key=('rmm', rec),
                        rmm_device_id=str(d['pk']), subject_label=d['device_name'], source='integration',
                        observed_at=d['last_synced_at'], last_sync_at=last_sync,
                        fresh_until=_fresh_until(last_sync, d['last_synced_at'], self.fresh_days), confidence=80,
                        evidence_reference=_path('integrations:rmm_device_detail', d['pk']),
                        source_content_type_id=ct, source_object_id=conn.pk,
                        source_label=f'{conn.get_provider_type_display()} · {conn.name}')
            net = network_firmware(d['device_type'], d['manufacturer'], d['model'], d['os_version'])
            if net is not None:
                vendor, product, version = net
                out.items.append(Item(kind='firmware', fingerprint='firmware', vendor=vendor, product=product,
                                      version=version, **base))
            elif d['os_version'] or d['os_type']:
                out.items.append(Item(kind='os', fingerprint='os',
                                      product=d['os_version'] or os_labels.get(d['os_type'], d['os_type']),
                                      **base))
            hw = ' '.join(x for x in (d['manufacturer'], d['model']) if x)
            if hw:
                out.items.append(Item(kind='hardware', fingerprint='hardware', vendor=d['manufacturer'], product=hw,
                                      **base))
            out.items.extend(_software_items(base, software.get(d['pk'], ())))
        return out


class MDMWriter(Writer):
    key, label, identity = 'mdm', 'Device management devices and apps', True
    fresh_days = 14

    def stamps(self, now):
        from mdm.models import MdmConnection, MdmDevice
        conns = {c['pk']: c for c in MdmConnection.objects.values('pk', 'active', 'last_sync_status', 'last_sync_at')}
        out = {}
        for row in (MdmDevice.objects.filter(organization__isnull=False, removed_at__isnull=True).order_by()
                    .values('organization', 'connection').annotate(n=Count('pk'), at=Max('observed_at'))):
            c = conns.get(row['connection'], {})
            out.setdefault(row['organization'], []).append(
                (row['connection'], row['n'], str(row['at']), c.get('active'), c.get('last_sync_status'),
                 str(c.get('last_sync_at'))))
        return {k: tuple(sorted(map(str, v))) for k, v in out.items()}

    def collect(self, org, ctx):
        from mdm.models import MdmConnection, MdmDevice
        out = Collected()
        now = ctx['now']
        ct = ctx['ct']('mdm', 'MdmConnection')
        dev_ct = ctx['ct']('mdm', 'MdmDevice')
        devices = list(MdmDevice.objects.filter(organization=org, removed_at__isnull=True).order_by('pk').values(
            'pk', 'connection_id', 'provider_id', 'name', 'manufacturer', 'model', 'serial_number', 'os_name',
            'os_version', 'apps', 'observed_at', 'last_checkin_at', 'asset_id', 'asset__organization_id',
            'rmm_device_id', 'rmm_device__organization_id'))
        conns = {c.pk: c for c in MdmConnection.objects.filter(pk__in={d['connection_id'] for d in devices})}
        state = {}
        for pk, c in conns.items():
            connected, stale, note = connection_state(c, now, self.fresh_days)
            state[pk] = connected
            if not connected:
                out.hold.add((ct, pk))
            out.health.append({'name': f'{c.get_provider_display()} · {c.name}', 'at': _iso(c.last_sync_at),
                               'connected': connected, 'stale': stale, 'note': note})
        for d in devices:
            conn = conns.get(d['connection_id'])
            rec = f'mdm-device:{d["pk"]}'
            asset_id = d['asset_id'] if d['asset__organization_id'] == org.pk else None
            rmm_id = d['rmm_device_id'] if d['rmm_device__organization_id'] == org.pk else None
            links = ([('asset', f'asset:{asset_id}')] if asset_id else []) + \
                    ([('rmm', f'rmm-device:{rmm_id}')] if rmm_id else [])
            out.identity_records.append(ctx['record'](
                'mdm', rec, label=d['name'], serial=d['serial_number'], mdm_id=f'{d["connection_id"]}:{d["provider_id"]}',
                intune_id=d['provider_id'] if conn is not None and conn.provider == 'intune' else '', links=links,
                last_seen=d['last_checkin_at'] or d['observed_at'], source_content_type_id=dev_ct,
                source_object_id=d['pk']))
            if conn is None or not state.get(conn.pk):
                continue
            label = f'{conn.get_provider_display()} · {conn.name}'
            base = dict(organization_id=org.pk, source_record_id=rec, asset_id=asset_id, identity_key=('mdm', rec),
                        mdm_device_id=str(d['pk']), subject_label=d['name'], source='integration',
                        observed_at=d['observed_at'], last_sync_at=conn.last_sync_at,
                        fresh_until=_fresh_until(conn.last_sync_at, d['observed_at'], self.fresh_days),
                        confidence=80, evidence_reference=_path('mdm:device_detail', d['pk']),
                        source_content_type_id=ct, source_object_id=conn.pk, source_label=label)
            if d['os_name']:
                out.items.append(Item(kind='os', fingerprint='os', product=d['os_name'], version=d['os_version'],
                                      **base))
            hw = ' '.join(x for x in (d['manufacturer'], d['model']) if x)
            if hw:
                out.items.append(Item(kind='hardware', fingerprint='hardware', vendor=d['manufacturer'], product=hw,
                                      **base))
            apps = [(a.get('vendor') or a.get('publisher') or '', a.get('name') or '', a.get('version') or '', None)
                    for a in (d['apps'] or []) if isinstance(a, dict)]
            out.items.extend(_software_items(base, apps))
        return out


class M365DevicesWriter(Writer):
    """119.24: Entra ID devices of the customer's Microsoft 365 connections
    (the operating system and version Entra records per device), from the
    data the full sync or the scheduled security refresh stored. Read-only;
    a disconnected or failed connection is held (its facts age into stale)."""
    key, label = 'm365_devices', 'Microsoft 365 / Entra ID devices'
    fresh_days = 7
    MAX_DEVICES = 5000

    def stamps(self, now):
        from integrations.models import M365Connection
        out = {}
        for c in M365Connection.objects.filter(organization__isnull=False).only(
                'pk', 'organization_id', 'is_active', 'last_sync_at', 'last_sync_status', 'cached_data'):
            meta = (c.cached_data or {}).get('security_refresh') or {}
            out.setdefault(c.organization_id, []).append(
                (c.pk, c.is_active, c.last_sync_status, str(c.last_sync_at),
                 str(meta.get('at') if isinstance(meta, dict) else ''),
                 len((c.cached_data or {}).get('devices') or [])))
        return {k: tuple(sorted(map(str, v))) for k, v in out.items()}

    def _note(self, c, failed, stale, synced):
        return ('connection disabled' if not c.is_active else 'last synchronization failed' if failed else
                'never synchronized' if synced is None else
                f'no successful synchronization for more than {self.fresh_days} days' if stale else '')

    def _device_item(self, org, c, ct, synced, d):
        name = str(d.get('displayName') or '').strip()[:200]
        os_name = str(d.get('operatingSystem') or '').strip()[:200]
        if not name or not os_name:
            return None
        rec = f'm365-device:{c.pk}:{name.casefold()}'[:200]
        return Item(
            organization_id=org.pk, source_record_id=rec, kind='os', fingerprint='os', product=os_name,
            version=str(d.get('operatingSystemVersion') or '').strip()[:120], subject_label=name,
            source='integration', observed_at=synced, last_sync_at=synced,
            fresh_until=_fresh_until(synced, synced, self.fresh_days), confidence=60,
            evidence_reference=_path('integrations:m365_detail', c.pk), source_content_type_id=ct,
            source_object_id=c.pk, source_label=f'Microsoft 365 · {c.name}')

    def _device_items(self, org, c, ct, synced):
        devices = [d for d in ((c.cached_data or {}).get('devices') or []) if isinstance(d, dict)]
        items = [self._device_item(org, c, ct, synced, d) for d in devices[:self.MAX_DEVICES]]
        return [i for i in items if i is not None]

    def collect(self, org, ctx):
        from integrations.models import M365Connection

        from .m365_refresh import security_synced_at
        out = Collected()
        now = ctx['now']
        ct = ctx['ct']('integrations', 'M365Connection')
        for c in M365Connection.objects.filter(organization=org).order_by('pk'):
            synced = security_synced_at(c)
            failed = (not c.is_active) or (c.last_sync_status or '').lower() in FAILED_STATUSES
            stale = failed or synced is None or synced < now - timedelta(days=self.fresh_days)
            note = self._note(c, failed, stale, synced)
            out.health.append({'name': f'Microsoft 365 · {c.name}', 'at': _iso(synced), 'connected': not failed,
                               'stale': stale, 'note': note})
            if failed or synced is None:
                out.hold.add((ct, c.pk))
                continue
            out.items.extend(self._device_items(org, c, ct, synced))
        return out


NETWORK_SOURCES = {'unifi': ('integrations', 'UnifiConnection', 'UniFi'),
                   'omada': ('integrations', 'OmadaConnection', 'Omada'),
                   'grandstream': ('integrations', 'GrandstreamConnection', 'Grandstream')}


class NetworkControllersWriter(Writer):
    key, label = 'network_controllers', 'Network controllers (UniFi, Omada, Grandstream)'
    fresh_days = 7

    def _conns(self):
        from django.apps import apps
        out = {}
        for source, (app_label, model, _label) in NETWORK_SOURCES.items():
            try:
                m = apps.get_model(app_label, model)
            except LookupError:   # pragma: no cover
                continue
            for c in m.objects.all():
                out[(source, c.pk)] = c
        return out

    def stamps(self, now):
        from integrations.models import NetworkAssetLink
        conns = {k: (c.is_active, c.last_sync_status, str(c.last_sync_at)) for k, c in self._conns().items()}
        out = {}
        for row in (NetworkAssetLink.objects.order_by().values('organization', 'source', 'connection_id')
                    .annotate(n=Count('pk'), at=Max('last_seen_at'), changed=Max('asset__updated_at'))):
            out.setdefault(row['organization'], []).append(
                (row['source'], row['connection_id'], row['n'], str(row['at']), str(row['changed']),
                 conns.get((row['source'], row['connection_id']))))
        return {k: tuple(sorted(map(str, v))) for k, v in out.items()}

    def collect(self, org, ctx):
        from integrations.models import NetworkAssetLink
        out = Collected()
        now = ctx['now']
        conns = ctx.setdefault('_network_conns', None) or self._conns()
        ctx['_network_conns'] = conns
        state = {}
        links = list(NetworkAssetLink.objects.filter(organization=org, asset__organization=org).order_by('pk').values(
            'pk', 'source', 'connection_id', 'last_seen_at', 'asset_id', 'asset__name', 'asset__manufacturer',
            'asset__model', 'asset__os_version', 'asset__firmware_version'))
        for key in sorted({(lk['source'], lk['connection_id']) for lk in links}):
            c = conns.get(key)
            app_label, model, plabel = NETWORK_SOURCES.get(key[0], ('', '', key[0]))
            ct = ctx['ct'](app_label, model) if app_label else None
            if c is None:
                state[key] = (False, ct, plabel)
                out.health.append({'name': f'{plabel} connection #{key[1]}', 'at': None, 'connected': False,
                                   'stale': True, 'note': 'connection removed'})
                out.hold.add((ct, key[1]))
                continue
            connected, stale, note = connection_state(c, now, self.fresh_days)
            state[key] = (connected, ct, f'{plabel} · {getattr(c, "name", key[1])}')
            if not connected:
                out.hold.add((ct, c.pk))
            out.health.append({'name': state[key][2], 'at': _iso(c.last_sync_at), 'connected': connected,
                               'stale': stale, 'note': note})
        for lk in links:
            key = (lk['source'], lk['connection_id'])
            connected, ct, label = state[key]
            if not connected:
                continue
            c = conns[key]
            rec = f'asset:{lk["asset_id"]}'
            hw = ' '.join(x for x in (lk['asset__manufacturer'], lk['asset__model']) if x)
            base = dict(organization_id=org.pk, source_record_id=f'network-device:{lk["pk"]}',
                        asset_id=lk['asset_id'], identity_key=('asset', rec), subject_label=lk['asset__name'],
                        observed_at=lk['last_seen_at'], last_sync_at=c.last_sync_at,
                        fresh_until=_fresh_until(c.last_sync_at, lk['last_seen_at'], self.fresh_days),
                        confidence=80, evidence_reference=_path('assets:asset_detail', lk['asset_id']),
                        source_content_type_id=ct, source_object_id=c.pk, source_label=label)
            if hw:
                out.items.append(Item(kind='hardware', fingerprint='hardware', vendor=lk['asset__manufacturer'],
                                      product=hw, **base))
            # Controllers store the firmware in the asset's OS version field; an empty value is
            # "version unknown", never "current".
            out.items.append(Item(kind='firmware', fingerprint='firmware', vendor=lk['asset__manufacturer'],
                                  product=hw or lk['asset__name'],
                                  version=lk['asset__os_version'] or lk['asset__firmware_version'], **base))
        return out


NETCONFIG_PRODUCTS = {'fortios': ('Fortinet', 'FortiOS'), 'cisco_ios': ('Cisco', 'Cisco IOS'),
                      'cisco_asa': ('Cisco', 'Cisco ASA'), 'arista_eos': ('Arista', 'Arista EOS'),
                      'juniper_junos': ('Juniper', 'Junos'), 'mikrotik': ('MikroTik', 'RouterOS'),
                      'hp_procurve': ('HP', 'ProCurve')}


class NetconfigWriter(Writer):
    key, label = 'netconfig', 'Network configuration backups (firmware)'
    fresh_days = 7

    def stamps(self, now):
        from netconfig.models import BackupTarget
        return _group_stamps(BackupTarget.objects.order_by().values('organization').annotate(
            n=Count('pk'), ok=Max('last_success_at'), tried=Max('last_attempt_at'), changed=Max('updated_at'),
            on=Count('pk', filter=Q(is_enabled=True))))

    @staticmethod
    def target_state(t, now, fresh_days):
        failing = bool(t.last_error) and (t.last_success_at is None or (t.last_attempt_at or now) > t.last_success_at)
        window = max(timedelta(days=fresh_days), timedelta(hours=3 * (t.cadence_hours or 24)))
        connected = t.is_enabled and not failing
        stale = (not connected) or t.last_success_at is None or t.last_success_at < now - window
        note = ('collection disabled' if not t.is_enabled else 'last collection failed' if failing
                else 'never collected' if t.last_success_at is None else
                'no successful collection recently' if stale else '')
        return connected, stale, window, note

    def collect(self, org, ctx):
        from netconfig.models import BackupTarget, ConfigBackup
        out = Collected()
        now = ctx['now']
        ct = ctx['ct']('netconfig', 'BackupTarget')
        latest = (ConfigBackup.objects.filter(asset=OuterRef('asset'), organization=org).exclude(firmware_version='')
                  .order_by('-captured_at'))
        targets = (BackupTarget.objects.filter(organization=org, asset__organization=org).select_related('asset')
                   .annotate(fw=Subquery(latest.values('firmware_version')[:1]),
                             fw_at=Subquery(latest.values('last_seen_at')[:1])).order_by('pk'))
        for t in targets:
            connected, stale, window, note = self.target_state(t, now, self.fresh_days)
            out.health.append({'name': f'Configuration backup · {t.asset.name}', 'at': _iso(t.last_success_at),
                               'connected': connected, 'stale': stale, 'note': note})
            if not connected:
                out.hold.add((ct, t.pk))
                continue
            vendor, product = NETCONFIG_PRODUCTS.get(t.adapter, (t.asset.manufacturer, t.asset.manufacturer))
            ref = t.fw_at or t.last_success_at
            out.items.append(Item(
                organization_id=org.pk, source_record_id=f'netconfig-target:{t.pk}', kind='firmware',
                fingerprint='firmware', vendor=vendor or '', product=product or t.asset.model or t.asset.name,
                version=t.fw or '', asset_id=t.asset_id, identity_key=('asset', f'asset:{t.asset_id}'),
                subject_label=t.asset.name, observed_at=ref, last_sync_at=t.last_success_at,
                fresh_until=(min(x for x in (ref, t.last_success_at) if x) + window) if (ref or t.last_success_at)
                else None,
                confidence=85, evidence_reference=_path('assets:asset_detail', t.asset_id),
                source_content_type_id=ct, source_object_id=t.pk, source_label='Network configuration backup'))
        return out


# --- 119.24: protection already captured by existing integrations -------------------------------------------

class EndpointProtectionWriter(Writer):
    """Security products per endpoint from the 118.8 protection states
    (themselves read from RMM, device management, asset and security alert
    records). A state whose source is disconnected is held: its earlier
    observation is kept and reads stale, never current."""
    key, label = 'endpoint_protection', 'Endpoint protection states (RMM, MDM, assets)'
    fresh_days = 7

    def stamps(self, now):
        from ..models import EndpointProtectionState
        return _group_stamps(EndpointProtectionState.objects.order_by().values('organization').annotate(
            n=Count('pk'), at=Max('updated_at'), seen=Max('observed_at')))

    def collect(self, org, ctx):
        from ..models import EndpointProtectionState
        out = Collected()
        ct = ctx['ct']('threat_exposure', 'EndpointProtectionState')
        rows = list(EndpointProtectionState.objects.filter(organization=org).order_by('pk').values(
            'pk', 'asset_id', 'asset__organization_id', 'rmm_device_id', 'endpoint_key', 'endpoint_name', 'product',
            'product_kind', 'observed_at', 'updated_at', 'source_connected', 'provenance'))
        held = 0
        for r in rows:
            if r['source_connected'] is False:
                out.hold.add((ct, r['pk']))
                held += 1
                continue
            asset_id = r['asset_id'] if r['asset__organization_id'] == org.pk else None
            observed = r['observed_at'] or r['updated_at']
            synced = r['provenance'] == 'integration_observed'
            ident = (('asset', f'asset:{asset_id}') if asset_id else
                     ('rmm', f'rmm-device:{r["rmm_device_id"]}') if r['rmm_device_id'] else None)
            out.items.append(Item(
                organization_id=org.pk, source_record_id=f'protection:{r["endpoint_key"]}', kind='protection',
                fingerprint=fingerprint(r['product'], r['product_kind']),
                legacy_fingerprint=legacy_fingerprint(r['product'], r['product_kind']), product=r['product'],
                asset_id=asset_id, identity_key=ident,
                rmm_device_id=str(r['rmm_device_id'] or ''), subject_label=r['endpoint_name'] or r['endpoint_key'],
                source='integration' if synced else 'clientst0r_record', observed_at=observed,
                last_sync_at=observed,
                fresh_until=(observed + timedelta(days=self.fresh_days if synced else ctx['doc_days']))
                if observed else None,
                confidence=75 if synced else 60, source_content_type_id=ct, source_object_id=r['pk'],
                source_label='Endpoint protection state'))
        latest = max((r['observed_at'] for r in rows if r['observed_at']), default=None)
        out.health.append({'name': 'Endpoint protection states', 'at': _iso(latest),
                           'connected': held < len(rows) or not rows, 'stale': bool(held),
                           'note': f'{held} state(s) from a disconnected source kept as stale' if held else ''})
        return out


BACKUP_PRODUCTS = {'pbs': ('Proxmox', 'Proxmox Backup Server'), 'comet': ('Comet', 'Comet Backup'),
                   'veeam': ('Veeam', 'Veeam Backup & Replication'), 'restic': ('restic', 'restic'),
                   'borg': ('BorgBackup', 'BorgBackup'), 'kopia': ('Kopia', 'Kopia')}


class BackupSystemsWriter(Writer):
    """The backup product protecting each asset, from backup monitoring
    systems a technician confirmed to an asset (a suggestion never counts).
    The providers do not report agent versions, so the version stays unknown."""
    key, label = 'backup_systems', 'Backup monitoring (protected systems)'
    fresh_days = 7

    @staticmethod
    def _installed():
        from django.apps import apps
        return apps.is_installed('backup_monitoring')

    def stamps(self, now):
        if not self._installed():
            return {}
        from backup_monitoring.models import ProtectedSystem
        out = {}
        for row in (ProtectedSystem.objects.filter(match_state='confirmed', asset__isnull=False).order_by()
                    .values('asset__organization', 'connection', 'connection__active', 'connection__last_poll_status',
                            'connection__last_poll_at', 'connection__last_ingest_at').annotate(n=Count('pk'))):
            org = row.pop('asset__organization')
            if org is not None:
                out.setdefault(org, []).append(tuple(str(row[k]) for k in sorted(row)))
        return {k: tuple(sorted(v)) for k, v in out.items()}

    @staticmethod
    def state(conn, now, fresh_days):
        last = max((x for x in (conn.last_poll_at, conn.last_ingest_at) if x), default=None)
        failed = (not conn.active) or (conn.last_poll_status or '').lower() == 'error'
        stale = failed or last is None or last < now - timedelta(days=fresh_days)
        note = ('connection disabled' if not conn.active else 'last poll failed' if failed
                else 'never reported' if last is None else
                f'no report for more than {fresh_days} days' if stale else '')
        return (not failed), stale, last, note

    def collect(self, org, ctx):
        out = Collected()
        if not self._installed():
            return out
        from backup_monitoring.models import ProtectedSystem
        now = ctx['now']
        ct = ctx['ct']('backup_monitoring', 'BackupConnection')
        systems = list(ProtectedSystem.objects.filter(match_state='confirmed', asset__organization=org)
                       .select_related('connection', 'asset').order_by('pk'))
        conns = {}
        for s_ in systems:
            c = s_.connection
            if c.pk in conns:
                continue
            connected, stale, last, note = self.state(c, now, self.fresh_days)
            conns[c.pk] = (connected, last)
            if not connected:
                out.hold.add((ct, c.pk))
            out.health.append({'name': f'{c.get_provider_display()} · {c.name}', 'at': _iso(last),
                               'connected': connected, 'stale': stale, 'note': note})
        for s_ in systems:
            c = s_.connection
            # Never across customers: the system's own mapping, else the connection's pinned customer.
            owner = s_.customer_id or c.customer_id or c.organization_id
            if owner not in (None, org.pk):
                continue
            connected, last = conns[c.pk]
            if not connected:
                continue
            vendor, product = BACKUP_PRODUCTS.get(c.provider, ('', c.get_provider_display()))
            out.items.append(Item(
                organization_id=org.pk, source_record_id=f'backup-system:{s_.pk}', kind='protection',
                fingerprint=fingerprint('backup', c.provider),
                legacy_fingerprint=legacy_fingerprint('backup', c.provider),
                vendor=vendor, product=product, edition='Backup',
                asset_id=s_.asset_id, identity_key=('asset', f'asset:{s_.asset_id}'), subject_label=s_.asset.name,
                source='integration', observed_at=last, last_sync_at=last,
                fresh_until=(last + timedelta(days=self.fresh_days)) if last else None, confidence=80,
                evidence_reference=_path('assets:asset_detail', s_.asset_id), source_content_type_id=ct,
                source_object_id=c.pk, source_label=f'{c.get_provider_display()} · {c.name}'))
        return out


WRITERS = (AssetsWriter(), ExternalServicesWriter(), BusinessAppsWriter(), CloudServicesWriter(), RMMWriter(),
           MDMWriter(), NetworkControllersWriter(), NetconfigWriter(), EndpointProtectionWriter(),
           BackupSystemsWriter(), M365DevicesWriter())
BY_KEY = {w.key: w for w in WRITERS}
IDENTITY_WRITERS = tuple(w.key for w in WRITERS if w.identity)


def setting_key(writer_key):
    """`AdapterSetting.adapter_key` / `AdapterRun.adapter_key` of a writer."""
    return f'inventory.{writer_key}'
