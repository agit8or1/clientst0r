"""63.21 Integration health: one page over every configured integration.

For each connection the viewer may see (RMM, PSA, MDM, backup, accounting,
distributors, security vendors, network controllers, Microsoft 365, warranty,
tax and payment lookups, e-mail intake, Connect peers) the page shows

* the last successful sync and the last attempt,
* the last failure with its (redacted) message — kept after a later success
  in IntegrationSyncHealth.last_failure_at / last_failure_error,
* duplicates and unmatched records, counted from the records the last sync
  stored (RMM, MDM, PSA, backup, network controllers, Microsoft 365) or the
  records the integration keeps (accounting customer links, distributor orders
  and webhook events); "not tracked" where nothing stored would make the count
  accurate (for example a network controller whose asset import is off),
* a permission-gated "Retry now" for the types with a per-connection sync.

Nothing here calls a provider while the page renders: rows are read from the
stored status fields and health rows (a bounded number of queries per type,
not per connection). Retry runs the existing per-connection sync after the
response, in a background thread guarded by a per-connection lock, and is
audited when requested and when it finishes.

Staleness: a last success older than the source's threshold is shown as
"Stale", never as current.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Callable, Optional

from django.conf import settings
from django.db import close_old_connections, transaction
from django.db.models import Count, Q
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from . import health

logger = logging.getLogger('integrations.health_overview')

DEFAULT_STALE = timedelta(hours=48)
RETRY_LOCK_SECONDS = 15 * 60

STATUS_LABELS = {
    'ok': ('Working', 'done'),
    'partial': ('Partial', 'warn'),
    'failing': ('Failing', 'danger'),
    'stale': ('Stale', 'warn'),
    'never': ('Never synced', 'neutral'),
    'off': ('Turned off', 'neutral'),
}


@dataclass
class HealthRow:
    source: str
    group: str
    provider: str
    name: str
    pk: object
    owner: str = ''
    active: bool = True
    state: str = 'never'
    last_success_at: object = None
    last_attempt_at: object = None
    last_failure_at: object = None
    last_failure_error: str = ''
    action: str = ''
    duplicates: Optional[int] = None
    unmatched: Optional[int] = None
    unmatched_url: str = ''
    duplicates_label: str = 'share a serial number'
    unmatched_label: str = 'to review'
    detail_url: str = ''
    can_retry: bool = False
    retry_note: str = ''
    stale_after: object = None
    note: str = ''
    last_retry: dict = field(default_factory=dict)
    # 152.13: the stored counts of the last attempt (health row only) and the
    # connection itself, for the dashboard strip (portal link, settings).
    stats: dict = field(default_factory=dict)
    conn: object = field(default=None, repr=False, compare=False)

    @property
    def state_label(self):
        return STATUS_LABELS.get(self.state, (self.state, 'neutral'))[0]

    @property
    def tone(self):
        return STATUS_LABELS.get(self.state, ('', 'neutral'))[1]

    @property
    def retry_key(self):
        return f'{self.source}:{self.pk}'


def _url(name, *args, query=''):
    try:
        return reverse(name, args=args) + query
    except NoReverseMatch:
        return ''


def _owner(conn):
    org = getattr(conn, 'organization', None)
    return org.name if org is not None else 'Platform'


def _state(active, status, last_success, now, stale_after):
    if not active:
        return 'off'
    if status == health.STATUS_ERROR:
        return 'failing'
    if status == health.STATUS_NEVER or (last_success is None and status != health.STATUS_PARTIAL):
        return 'never'
    if last_success is not None and stale_after and now - last_success > stale_after:
        return 'stale'
    if status == health.STATUS_PARTIAL:
        return 'partial'
    return 'ok'


# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Source:
    key: str
    group: str
    model: Callable            # () -> model class
    queryset: Callable         # (request) -> queryset of visible connections
    provider: Callable = lambda c: ''
    detail_url: Callable = lambda c: ''
    active: Callable = lambda c: bool(getattr(c, 'is_active', True))
    legacy: Optional[Callable] = None   # (conn) -> dict when no health row
    counts: Optional[Callable] = None   # (ids) -> {pk: {'duplicates', 'unmatched'}}
    unmatched_url: Callable = lambda c: ''
    duplicates_label: str = 'share a serial number'
    unmatched_label: str = 'to review'
    retry: Optional[Callable] = None    # (conn) -> (ok, message)
    can_retry: Callable = lambda request, c: False
    retry_note: str = 'Sync this connection from its own page.'
    stale_after: Callable = lambda c: DEFAULT_STALE
    kinds: tuple = ()                   # IntegrationSyncHealth kinds read for this source
    note: str = ''
    enabled: Callable = lambda: True


def _integrations_qs(model_name):
    def qs(request):
        from . import models as m
        from .ownership import connection_queryset
        return connection_queryset(request, getattr(m, model_name), 'read').select_related('organization')
    return qs


def _integrations_can_retry(model_name):
    def check(request, conn):
        from . import models as m
        from .ownership import ORG_FLAGS, _org_flag_allowed, connection_queryset, platform_allowed
        org = getattr(request, 'current_organization', None)
        if org is None:
            if not platform_allowed(request.user, 'write'):
                return False
        elif not _org_flag_allowed(request.user, org, ORG_FLAGS['write']):
            return False
        return connection_queryset(request, getattr(m, model_name), 'write').filter(pk=conn.pk).exists()
    return check


def _provider_display(conn):
    fn = getattr(conn, 'get_provider_type_display', None) or getattr(conn, 'get_provider_display', None)
    try:
        return fn() if callable(fn) else ''
    except Exception:
        return ''


def _connect_provider(conn):
    """Display label of a connected application's type (152.63), never the
    raw code ("other", "rem0te")."""
    from connect.catalog import app_type_label
    return app_type_label(getattr(conn, 'remote_app_type', ''))


def _legacy_fields(conn):
    """Status from the connection's own last_sync_* fields (health.health_for)."""
    h = health.health_for(conn, False)
    return {'status': h['status'], 'last_success_at': h['last_success_at'],
            'last_attempt_at': h['last_attempt_at'], 'error': h['error'], 'action': h['action']}


def _lookup_fields(at_field):
    """On-demand lookup connections (warranty, tax, payments): no scheduled
    sync; the last use and its error are what is stored."""
    def read(conn):
        at = getattr(conn, at_field, None)
        err = health.redact_for(conn, getattr(conn, 'last_error', '') or '')
        status = health.STATUS_ERROR if err else (health.STATUS_SUCCESS if at else health.STATUS_NEVER)
        return {'status': status, 'last_success_at': None if err else at, 'last_attempt_at': at,
                'error': err, 'action': health.suggest_action(err, conn) if err else ''}
    return read


def _rmm_counts(ids):
    from .models import RMMDevice
    out = {pk: {'unmatched': 0, 'duplicates': 0} for pk in ids}
    for row in (RMMDevice.objects.filter(connection_id__in=ids)
                .exclude(ownership_status=RMMDevice.OWNERSHIP_RESOLVED)
                .values('connection_id').annotate(n=Count('id'))):
        out[row['connection_id']]['unmatched'] = row['n']
    _add_duplicates(out, RMMDevice.objects.filter(connection_id__in=ids).exclude(serial_number=''))
    return out


def _add_duplicates(out, qs, conn_field='connection_id'):
    """Records sharing a serial number with another record of the same
    connection."""
    for row in (qs.values(conn_field, 'serial_number').annotate(n=Count('id')).filter(n__gt=1)):
        out[row[conn_field]]['duplicates'] += row['n']


def _psa_counts(ids):
    from .models import PSACompany
    out = {pk: {'unmatched': 0, 'duplicates': None} for pk in ids}
    for row in (PSACompany.objects.filter(connection_id__in=ids, organization__isnull=True)
                .values('connection_id').annotate(n=Count('id'))):
        out[row['connection_id']]['unmatched'] = row['n']
    return out


def _mdm_counts(ids):
    from mdm.models import MdmDevice
    out = {pk: {'unmatched': 0, 'duplicates': 0} for pk in ids}
    current = MdmDevice.objects.filter(connection_id__in=ids, removed_at__isnull=True)
    for row in current.filter(asset__isnull=True).values('connection_id').annotate(n=Count('id')):
        out[row['connection_id']]['unmatched'] = row['n']
    _add_duplicates(out, current.exclude(serial_number=''))
    return out


def _backup_counts(ids):
    from backup_monitoring.models import ProtectedSystem
    out = {pk: {'unmatched': 0, 'duplicates': None} for pk in ids}
    for row in (ProtectedSystem.objects.filter(connection_id__in=ids, asset__isnull=True)
                .values('connection_id').annotate(n=Count('id'))):
        out[row['connection_id']]['unmatched'] = row['n']
    return out


def _raw_device_key(d):
    """The NetworkAssetLink key a cached controller device was (or would be)
    imported under: the same MAC-then-serial rule as network_assets.device_key."""
    from .network_assets import device_key
    if not isinstance(d, dict):
        return ''
    mac = d.get('mac') or d.get('macAddress') or d.get('mac_address') or ''
    serial = str(d.get('serial_number') or d.get('serial') or d.get('serialNumber') or d.get('serialno') or '')
    return device_key(mac, serial)


def _network_counts(model_name, source_key):
    """63.22 network controllers, from what the last sync stored: the cached
    controller data and the asset links the import wrote.

    unmatched  — devices in the cached data that no asset of this connection
                 holds (site mapped to no customer, no MAC or serial, failed);
    duplicates — assets that more than one controller device was matched to.
    Not tracked (None) while the connection's asset import has never run."""
    def counts(ids):
        from . import models as m
        from .models import NetworkAssetLink
        model = getattr(m, model_name)
        out = {pk: {'unmatched': None, 'duplicates': None} for pk in ids}
        links = {}
        for conn_id, key in (NetworkAssetLink.objects.filter(source=source_key, connection_id__in=ids)
                             .values_list('connection_id', 'device_key')):
            links.setdefault(conn_id, set()).add(key)
        dupes = {}
        for row in (NetworkAssetLink.objects.filter(source=source_key, connection_id__in=ids)
                    .values('connection_id', 'asset_id').annotate(n=Count('id')).filter(n__gt=1)):
            dupes[row['connection_id']] = dupes.get(row['connection_id'], 0) + row['n']
        for conn in model.objects.filter(pk__in=ids).only('pk', 'cached_data', 'last_asset_sync_at'):
            if not getattr(conn, 'last_asset_sync_at', None):
                continue
            known = links.get(conn.pk, set())
            missing = 0
            for site in (conn.cached_data or {}).get('sites', []) or []:
                for d in (site.get('devices') or []) if isinstance(site, dict) else []:
                    key = _raw_device_key(d)
                    if not key or key not in known:
                        missing += 1
            out[conn.pk] = {'unmatched': missing, 'duplicates': dupes.get(conn.pk, 0)}
        return out
    return counts


def _m365_counts(ids):
    """63.22 Microsoft 365, from the users the last sync cached: enabled users
    whose address matches no contact of the connection's customer (unmatched)
    and users matched by more than one contact (duplicates). A platform-owned
    tenant has no one customer to match against: not tracked."""
    from assets.models import Contact
    from .models import M365Connection
    out = {pk: {'unmatched': None, 'duplicates': None} for pk in ids}
    conns = list(M365Connection.objects.filter(pk__in=ids, organization__isnull=False)
                 .only('pk', 'organization_id', 'cached_data', 'last_sync_at'))
    org_ids = {c.organization_id for c in conns}
    emails = {}
    for org_id, email in (Contact.objects.filter(organization_id__in=org_ids).exclude(email='')
                          .values_list('organization_id', 'email')):
        key = (org_id, email.strip().lower())
        emails[key] = emails.get(key, 0) + 1
    for c in conns:
        users = (c.cached_data or {}).get('users')
        if not c.last_sync_at or not isinstance(users, list):
            continue
        unmatched = duplicates = 0
        for u in users:
            if not isinstance(u, dict) or u.get('accountEnabled') is False:
                continue
            addrs = {str(a).strip().lower() for a in (u.get('mail'), u.get('userPrincipalName')) if a}
            hits = sum(emails.get((c.organization_id, a), 0) for a in addrs)
            if hits == 0:
                unmatched += 1
            elif hits > 1:
                duplicates += 1
        out[c.pk] = {'unmatched': unmatched, 'duplicates': duplicates}
    return out


def _accounting_counts(ids):
    """63.22 accounting: customers with a sent invoice and no customer link on
    the connection (unmatched; a customer-owned connection counts only its own
    invoices), and links whose accounting customer name another link of the
    same connection also uses (duplicates)."""
    from django.db.models.functions import Lower
    from psa.models import Invoice
    from .models import AccountingConnection, AccountingCustomerLink
    out = {pk: {'unmatched': 0, 'duplicates': 0} for pk in ids}
    linked = {}
    for conn_id, client_id in AccountingCustomerLink.objects.filter(connection_id__in=ids).values_list(
            'connection_id', 'client_org_id'):
        linked.setdefault(conn_id, set()).add(client_id)
    billed = Invoice.objects.exclude(status__in=('draft', 'void'))
    all_clients = None
    for conn in AccountingConnection.objects.filter(pk__in=ids).only('pk', 'organization_id'):
        if conn.organization_id is None:
            if all_clients is None:
                all_clients = set(billed.values_list('client_org_id', flat=True).distinct())
            clients = all_clients
        else:
            clients = set(billed.filter(organization_id=conn.organization_id)
                          .values_list('client_org_id', flat=True).distinct())
        out[conn.pk]['unmatched'] = len(clients - linked.get(conn.pk, set()))
    for row in (AccountingCustomerLink.objects.filter(connection_id__in=ids).exclude(display_name='')
                .annotate(lname=Lower('display_name')).values('connection_id', 'lname')
                .annotate(n=Count('id')).filter(n__gt=1)):
        out[row['connection_id']]['duplicates'] += row['n']
    return out


def _distributor_counts(ids):
    """63.22 distributors: webhook events that could not be applied to an
    order (unmatched) and orders sharing the distributor's order number with
    another order of the same connection (duplicates)."""
    from psa.models import DistributorOrder
    from .models import DistributorWebhookEvent
    out = {pk: {'unmatched': 0, 'duplicates': 0} for pk in ids}
    for row in (DistributorWebhookEvent.objects.filter(connection_id__in=ids, processed=False)
                .exclude(process_error='').values('connection_id').annotate(n=Count('id'))):
        out[row['connection_id']]['unmatched'] = row['n']
    for row in (DistributorOrder.objects.filter(connection_id__in=ids).exclude(external_order_id='')
                .values('connection_id', 'external_order_id').annotate(n=Count('id')).filter(n__gt=1)):
        out[row['connection_id']]['duplicates'] += row['n']
    return out


# -- retry functions (each the same per-connection sync its own page runs) ----

def _retry_psa(conn):
    from .sync import PSASync
    PSASync(conn).sync_all()
    return True, 'PSA sync finished.'


def _retry_rmm(conn):
    from .sync import RMMSync
    stats = RMMSync(conn).sync_all()
    devices = (stats or {}).get('devices', {})
    return True, f"RMM sync finished: {devices.get('created', 0)} new, {devices.get('updated', 0)} updated devices."


def _retry_unifi(conn):
    from .network_assets import summary_message, sync_unifi_connection
    result = sync_unifi_connection(conn)
    return result.get('status') != health.STATUS_ERROR, summary_message(result) if result else 'UniFi sync finished.'


def _retry_flat(kind):
    def run(conn):
        from .network_assets import summary_message, sync_flat_connection
        creds = conn.get_credentials()
        if kind == 'omada':
            from .providers.omada import OmadaProvider
            provider = OmadaProvider(host=conn.host, username=creds.get('username', ''),
                                     password=creds.get('password', ''), verify_ssl=conn.verify_ssl)
        else:
            from .providers.grandstream import GrandstreamProvider
            provider = GrandstreamProvider(host=conn.host, api_key=creds.get('api_key', ''),
                                           verify_ssl=conn.verify_ssl)
        result = sync_flat_connection(conn, kind, provider, import_assets=True)
        return result.get('status') != health.STATUS_ERROR, summary_message(result)
    return run


def _retry_mdm(conn):
    from mdm.alerts import evaluate_connection
    from mdm.sync import sync_connection
    result = sync_connection(conn)
    if result['ok']:
        evaluate_connection(conn)
        return True, f"MDM sync finished: {result.get('created', 0)} new, {result.get('updated', 0)} updated."
    return False, result['message']


def _retry_backup(conn):
    from backup_monitoring.alerts import evaluate_connection
    from backup_monitoring.recording import poll_connection
    result = poll_connection(conn)
    if result.get('ok'):
        evaluate_connection(conn)
    return bool(result.get('ok')), result.get('message', '')


def _retry_security(conn):
    from security_alerts.capabilities import api_adapter, not_implemented_message
    adapter = api_adapter(conn.provider)
    if not adapter:
        return False, not_implemented_message(conn.get_provider_display())
    result = adapter.sync(conn)
    if result.get('ok'):
        return True, f"Security sync finished: {result.get('records_imported', 0)} alert(s) imported."
    return False, health.redact_for(conn, result.get('errors') or 'Sync failed')


def _mdm_qs(request):
    from mdm.access import visible
    from mdm.models import MdmConnection
    return MdmConnection.objects.filter(visible(request.user)).select_related('organization')


def _mdm_legacy(conn):
    status = {'ok': health.STATUS_SUCCESS, 'error': health.STATUS_ERROR}.get(conn.last_sync_status,
                                                                             health.STATUS_NEVER)
    err = conn.last_sync_error if status == health.STATUS_ERROR else ''
    return {'status': status, 'last_success_at': conn.last_sync_at, 'last_attempt_at': conn.last_sync_attempt_at,
            'error': err, 'action': health.suggest_action(err, conn) if err else ''}


def _mdm_can_retry(request, conn):
    from mdm.access import MANAGE, can_act_on
    return can_act_on(request.user, conn.organization_id, MANAGE)


def _backup_qs(request):
    from backup_monitoring.access import visible
    from backup_monitoring.models import BackupConnection
    return BackupConnection.objects.filter(visible(request.user)).select_related('organization')


def _backup_legacy(conn):
    status = {'ok': health.STATUS_SUCCESS, 'error': health.STATUS_ERROR}.get(conn.last_poll_status,
                                                                             health.STATUS_NEVER)
    if conn.is_push:
        status = health.STATUS_SUCCESS if conn.last_ingest_at else health.STATUS_NEVER
    err = conn.last_poll_error if status == health.STATUS_ERROR else ''
    last_ok = conn.last_ingest_at if conn.is_push else conn.last_poll_at
    return {'status': status, 'last_success_at': last_ok,
            'last_attempt_at': conn.last_ingest_at if conn.is_push else conn.last_poll_attempt_at,
            'error': err, 'action': health.suggest_action(err, conn) if err else ''}


def _backup_can_retry(request, conn):
    from backup_monitoring.access import MANAGE, can_act_on
    return (not conn.is_push) and can_act_on(request.user, conn.organization_id, MANAGE)


def _security_qs(request):
    from accounts.permission_utils import filter_by_org_perm
    from security_alerts.models import SecurityVendorConnection
    from psa.visibility import is_msp_staff
    if not (request.user.is_superuser or is_msp_staff(request.user)):
        return SecurityVendorConnection.objects.none()
    return filter_by_org_perm(SecurityVendorConnection.objects.select_related('organization'), request.user,
                              'security_alerts_view')


def _security_can_retry(request, conn):
    from accounts.permission_utils import filter_by_org_perm
    from security_alerts.models import SecurityVendorConnection
    return filter_by_org_perm(SecurityVendorConnection.objects.filter(pk=conn.pk), request.user,
                              'security_alerts_manage_connections').exists()


def _email_qs(request):
    from accounts.permission_utils import filter_by_org_perm
    from psa.models import EmailIngestionConfig
    from psa.visibility import is_msp_staff
    org = getattr(request, 'current_organization', None)
    qs = EmailIngestionConfig.objects.select_related('organization')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not (request.user.is_superuser or is_msp_staff(request.user)):
        return qs.none()
    return filter_by_org_perm(qs, request.user, 'integrations_view')


def _email_legacy(conn):
    st = (conn.last_poll_status or '').lower()
    err = health.redact(conn.last_error or '')
    if st in ('ok', 'success'):
        status = health.STATUS_SUCCESS
    elif st or err:
        status = health.STATUS_ERROR if (err or st in ('error', 'failed')) else health.STATUS_SUCCESS
    else:
        status = health.STATUS_NEVER
    return {'status': status, 'last_success_at': conn.last_poll_at if status == health.STATUS_SUCCESS else None,
            'last_attempt_at': conn.last_poll_at, 'error': err if status == health.STATUS_ERROR else '',
            'action': health.suggest_action(err) if status == health.STATUS_ERROR else ''}


def _connect_enabled():
    try:
        from connect import identity
        return identity.enabled()
    except Exception:
        return False


def _connect_qs(request):
    from accounts.permission_utils import user_has_perm
    from connect.models import Connection
    if getattr(request, 'current_organization', None) is not None:
        return Connection.objects.none()   # Connect peers are install-wide
    if not (request.user.is_superuser or user_has_perm(request.user, 'view_app_connections')):
        return Connection.objects.none()
    return Connection.objects.all()


def _connect_legacy(conn):
    try:
        from connect import status as st
        d = st.display(conn)
        failing = d.key in (st.OFFLINE, st.SECURITY_BLOCKED, st.DEGRADED)
    except Exception:
        failing = bool(conn.last_failure_at and (not conn.last_success_at
                                                 or conn.last_failure_at > conn.last_success_at))
    status = health.STATUS_ERROR if failing else (health.STATUS_SUCCESS if conn.last_success_at
                                                 else health.STATUS_NEVER)
    return {'status': status, 'last_success_at': conn.last_success_at,
            'last_attempt_at': conn.last_check_at or conn.last_success_at,
            'error': conn.last_error if failing else '', 'action': '',
            'last_failure_at': conn.last_failure_at, 'last_failure_error': conn.last_error}


def _connect_active(conn):
    try:
        from connect import status as st
        return st.display(conn).key not in (st.SUSPENDED, st.REVOKED)
    except Exception:
        return True


def _hours(attr, default_minutes=None, factor=3):
    def stale(conn):
        minutes = getattr(conn, attr, None) or default_minutes
        return timedelta(minutes=max(int(minutes) * factor, 60)) if minutes else DEFAULT_STALE
    return stale


SOURCES = (
    Source('rmm', 'RMM', lambda: __import__('integrations.models', fromlist=['x']).RMMConnection,
           _integrations_qs('RMMConnection'), provider=_provider_display,
           detail_url=lambda c: _url('integrations:rmm_detail', c.pk), kinds=('rmm',), counts=_rmm_counts,
           unmatched_url=lambda c: _url('integrations:rmm_review', c.pk), retry=_retry_rmm,
           can_retry=_integrations_can_retry('RMMConnection'), stale_after=_hours('sync_interval_minutes', 60)),
    Source('psa', 'PSA', lambda: __import__('integrations.models', fromlist=['x']).PSAConnection,
           _integrations_qs('PSAConnection'), provider=_provider_display,
           detail_url=lambda c: _url('integrations:integration_detail', c.pk), kinds=('psa',), counts=_psa_counts,
           unmatched_url=lambda c: _url('integrations:psa_organization_mapping', c.pk), retry=_retry_psa,
           can_retry=_integrations_can_retry('PSAConnection'), stale_after=_hours('sync_interval_minutes', 60)),
    Source('mdm', 'MDM', lambda: __import__('mdm.models', fromlist=['x']).MdmConnection, _mdm_qs,
           provider=_provider_display, detail_url=lambda c: _url('mdm:connection_edit', c.pk),
           active=lambda c: c.active, legacy=_mdm_legacy, kinds=('mdm',), counts=_mdm_counts,
           unmatched_url=lambda c: _url('mdm:device_list', query='?match=unmatched'), retry=_retry_mdm,
           can_retry=_mdm_can_retry, stale_after=_hours('sync_interval_minutes', 240),
           enabled=lambda: _feature('mdm_enabled')),
    Source('backup', 'Backup', lambda: __import__('backup_monitoring.models', fromlist=['x']).BackupConnection,
           _backup_qs, provider=_provider_display, detail_url=lambda c: _url('backup_monitoring:connection_edit', c.pk),
           active=lambda c: c.active, legacy=_backup_legacy, kinds=('backup',), counts=_backup_counts,
           unmatched_url=lambda c: _url('backup_monitoring:connection_list'), retry=_retry_backup,
           can_retry=_backup_can_retry, retry_note='Push sources report by themselves; nothing to retry.',
           enabled=lambda: _feature('backup_monitoring_enabled')),
    Source('security', 'Security vendor',
           lambda: __import__('security_alerts.models', fromlist=['x']).SecurityVendorConnection, _security_qs,
           provider=_provider_display, detail_url=lambda c: _url('security_alerts:connection_edit', c.pk),
           kinds=('security',), retry=_retry_security, can_retry=_security_can_retry,
           stale_after=_hours('poll_interval_minutes', 5, factor=12)),
    Source('accounting', 'Accounting', lambda: __import__('integrations.models', fromlist=['x']).AccountingConnection,
           _integrations_qs('AccountingConnection'), provider=_provider_display,
           detail_url=lambda c: _url('integrations:accounting_edit', c.pk), kinds=('accounting',),
           counts=_accounting_counts, unmatched_url=lambda c: _url('integrations:accounting_edit', c.pk),
           duplicates_label='share a customer name', unmatched_label='billed customers not linked',
           retry_note='Accounting pushes run from the accounting queue; open the connection to retry a push.'),
    Source('distributor', 'Distributor',
           lambda: __import__('integrations.models', fromlist=['x']).DistributorConnection,
           _integrations_qs('DistributorConnection'), provider=_provider_display,
           detail_url=lambda c: _url('integrations:distributor_edit', c.pk), kinds=('distributor',),
           counts=_distributor_counts, unmatched_url=lambda c: _url('integrations:distributor_edit', c.pk),
           duplicates_label='share an order number', unmatched_label='events not applied to an order'),
    Source('unifi', 'Network', lambda: __import__('integrations.models', fromlist=['x']).UnifiConnection,
           _integrations_qs('UnifiConnection'), provider=lambda c: 'UniFi',
           detail_url=lambda c: _url('integrations:unifi_detail', c.pk), kinds=('unifi',), retry=_retry_unifi,
           counts=_network_counts('UnifiConnection', 'unifi'),
           unmatched_url=lambda c: _url('integrations:unifi_detail', c.pk),
           duplicates_label='devices matched to one asset', unmatched_label='devices not imported',
           can_retry=_integrations_can_retry('UnifiConnection'), stale_after=_hours('sync_interval_minutes', 720)),
    Source('omada', 'Network', lambda: __import__('integrations.models', fromlist=['x']).OmadaConnection,
           _integrations_qs('OmadaConnection'), provider=lambda c: 'Omada',
           detail_url=lambda c: _url('integrations:omada_detail', c.pk), kinds=('omada',), retry=_retry_flat('omada'),
           counts=_network_counts('OmadaConnection', 'omada'),
           unmatched_url=lambda c: _url('integrations:omada_detail', c.pk),
           duplicates_label='devices matched to one asset', unmatched_label='devices not imported',
           can_retry=_integrations_can_retry('OmadaConnection'), stale_after=_hours('sync_interval_minutes', 720)),
    Source('grandstream', 'Network', lambda: __import__('integrations.models', fromlist=['x']).GrandstreamConnection,
           _integrations_qs('GrandstreamConnection'), provider=lambda c: 'Grandstream',
           detail_url=lambda c: _url('integrations:grandstream_detail', c.pk), kinds=('grandstream',),
           counts=_network_counts('GrandstreamConnection', 'grandstream'),
           unmatched_url=lambda c: _url('integrations:grandstream_detail', c.pk),
           duplicates_label='devices matched to one asset', unmatched_label='devices not imported',
           retry=_retry_flat('grandstream'), can_retry=_integrations_can_retry('GrandstreamConnection'),
           stale_after=_hours('sync_interval_minutes', 720)),
    Source('m365', 'Microsoft 365', lambda: __import__('integrations.models', fromlist=['x']).M365Connection,
           _integrations_qs('M365Connection'), provider=lambda c: 'Microsoft 365',
           detail_url=lambda c: _url('integrations:m365_detail', c.pk), kinds=('m365',),
           counts=_m365_counts, unmatched_url=lambda c: _url('integrations:m365_detail', c.pk),
           duplicates_label='users matched by several contacts', unmatched_label='users without a contact',
           stale_after=lambda c: timedelta(days=8),
           retry_note='Microsoft 365 syncs from its own page (it rebuilds the tenant document).'),
    Source('warranty', 'Warranty lookup', lambda: __import__('integrations.models', fromlist=['x']).WarrantyConnection,
           _integrations_qs('WarrantyConnection'), provider=_provider_display,
           detail_url=lambda c: _url('integrations:warranty_edit', c.pk), legacy=_lookup_fields('last_lookup_at'),
           stale_after=lambda c: None, note='Looked up on demand; no scheduled sync.'),
    Source('tax', 'Tax lookup', lambda: __import__('integrations.models', fromlist=['x']).TaxConnection,
           _integrations_qs('TaxConnection'), provider=_provider_display, legacy=_lookup_fields('last_lookup_at'),
           stale_after=lambda c: None, note='Looked up on demand; no scheduled sync.'),
    Source('payment', 'Payments', lambda: __import__('integrations.models', fromlist=['x']).PaymentConnection,
           _integrations_qs('PaymentConnection'), provider=_provider_display,
           detail_url=lambda c: _url('payments:connection_edit', c.pk), legacy=_lookup_fields('last_charge_at'),
           stale_after=lambda c: None, note='Used when a payment is taken; no scheduled sync.'),
    Source('email', 'E-mail intake', lambda: __import__('psa.models', fromlist=['x']).EmailIngestionConfig, _email_qs,
           provider=lambda c: c.get_source_display() if hasattr(c, 'get_source_display') else 'Mailbox',
           detail_url=lambda c: _url('psa:email_config_edit', c.pk), legacy=_email_legacy,
           stale_after=_hours('poll_interval_minutes', 5, factor=12),
           retry_note='Mailboxes are polled by the scheduler every few minutes.'),
    Source('connect', 'Connected application', lambda: __import__('connect.models', fromlist=['x']).Connection,
           _connect_qs, provider=_connect_provider,
           detail_url=lambda c: _url('connect:detail', c.pk), active=_connect_active, legacy=_connect_legacy,
           stale_after=lambda c: None, enabled=_connect_enabled,
           retry_note='Connected applications reconnect by themselves with backoff; test from the connection page.'),
)
SOURCES_BY_KEY = {s.key: s for s in SOURCES}


def _feature(flag):
    try:
        from core.feature_gates import feature_on
        return feature_on(flag)
    except Exception:
        return True


def _name(source, conn):
    if source.key == 'connect':
        return conn.remote_display_name or conn.remote_app_type or str(conn.pk)
    return getattr(conn, 'name', '') or str(conn)


def _health_rows(conns_by_source):
    """{(content_type_id, object_id): IntegrationSyncHealth} in one query."""
    from django.contrib.contenttypes.models import ContentType
    from .models import IntegrationSyncHealth
    q = Q()
    any_ = False
    ct_ids = {}
    for source, conns in conns_by_source:
        if not conns or source.legacy is not None and not source.kinds:
            continue
        ct = ContentType.objects.get_for_model(source.model())
        ct_ids[source.key] = ct.pk
        q |= Q(content_type_id=ct.pk, object_id__in=[c.pk for c in conns], kind__in=source.kinds or ('',))
        any_ = True
    out = {}
    if any_:
        for row in IntegrationSyncHealth.objects.filter(q).order_by('updated_at'):
            out[(row.content_type_id, row.object_id)] = row
    return out, ct_ids


def _retry_history(rows):
    """The latest retry audit entry per connection, in one query."""
    from audit.models import AuditLog
    keys = {r.retry_key for r in rows}
    if not keys:
        return {}
    out = {}
    for entry in (AuditLog.objects.filter(object_type='integration_retry', object_repr__in=keys)
                  .order_by('timestamp' if hasattr(AuditLog, 'timestamp') else 'pk')):
        out[entry.object_repr] = entry
    return out


def collect(request, now=None, *, counts=True, history=True):
    """Grouped HealthRows for everything this request may see.

    `counts` / `history` False skip the duplicate / unmatched counts and the
    retry audit lookup (the dashboard strip shows neither)."""
    now = now or timezone.now()
    conns_by_source = []
    for source in SOURCES:
        if not source.enabled():
            continue
        try:
            conns = list(source.queryset(request)[:500])
        except Exception:
            logger.exception('integration health: %s connections unavailable', source.key)
            conns = []
        conns_by_source.append((source, conns))
    hrows, ct_ids = _health_rows(conns_by_source)
    rows = []
    for source, conns in conns_by_source:
        if not conns:
            continue
        conn_counts = {}
        if counts and source.counts is not None:
            try:
                conn_counts = source.counts([c.pk for c in conns])
            except Exception:
                logger.exception('integration health: %s counts unavailable', source.key)
        for conn in conns:
            h_row = hrows.get((ct_ids.get(source.key), conn.pk)) if source.key in ct_ids else None
            if h_row is not None:
                h = health.health_for(conn, h_row)
                data = {'status': h['status'], 'last_success_at': h['last_success_at'],
                        'last_attempt_at': h['last_attempt_at'], 'error': h['error'], 'action': h['action'],
                        'last_failure_at': h_row.last_failure_at,
                        'last_failure_error': health.redact_for(conn, h_row.last_failure_error)}
                if h_row.last_failure_at is None and h['status'] == health.STATUS_ERROR:
                    data['last_failure_at'], data['last_failure_error'] = h['last_attempt_at'], h['error']
            else:
                data = (source.legacy or _legacy_fields)(conn)
                if 'last_failure_at' not in data:
                    failed = data['status'] == health.STATUS_ERROR
                    data['last_failure_at'] = data['last_attempt_at'] if failed else None
                    data['last_failure_error'] = data['error'] if failed else ''
            active = source.active(conn)
            stale_after = source.stale_after(conn)
            c = conn_counts.get(conn.pk, {})
            can_retry = bool(source.retry and active and source.can_retry(request, conn))
            row = HealthRow(
                source=source.key, group=source.group, provider=source.provider(conn) or source.group,
                name=_name(source, conn), pk=conn.pk, owner=_owner(conn) if hasattr(conn, 'organization') else
                'Installation', active=active,
                state=_state(active, data['status'], data['last_success_at'], now, stale_after),
                last_success_at=data['last_success_at'], last_attempt_at=data['last_attempt_at'],
                last_failure_at=data.get('last_failure_at'),
                last_failure_error=(data.get('last_failure_error') or '')[:600],
                action=data.get('action') or '',
                duplicates=c.get('duplicates') if source.counts and counts else None,
                unmatched=c.get('unmatched') if source.counts and counts else None,
                unmatched_url=source.unmatched_url(conn) if c.get('unmatched') else '',
                duplicates_label=source.duplicates_label, unmatched_label=source.unmatched_label,
                detail_url=source.detail_url(conn), can_retry=can_retry,
                retry_note='' if can_retry else (source.retry_note if source.retry is None else
                                                 ('Turned off.' if not active else
                                                  'You may view this connection but not sync it.')),
                stale_after=stale_after, note=source.note,
                stats=({'created': h_row.created_count, 'updated': h_row.updated_count,
                        'skipped': h_row.skipped_count, 'failed': h_row.failed_count}
                       if h_row is not None else {}),
                conn=conn)
            rows.append(row)
    retry_history = _retry_history(rows) if history else {}
    for r in rows:
        entry = retry_history.get(r.retry_key)
        if entry is not None:
            r.last_retry = {'at': entry.timestamp if hasattr(entry, 'timestamp') else None,
                            'by': entry.username, 'text': entry.description, 'success': entry.success}
    order = {'failing': 0, 'stale': 1, 'partial': 2, 'never': 3, 'ok': 4, 'off': 5}
    rows.sort(key=lambda r: (order.get(r.state, 9), r.group, r.name.lower()))
    return rows


def summary(rows):
    out = {k: 0 for k in STATUS_LABELS}
    for r in rows:
        out[r.state] = out.get(r.state, 0) + 1
    out['total'] = len(rows)
    return out


# ---------------------------------------------------------------------------
# Failing count (dashboard Needs attention, system warnings)
# ---------------------------------------------------------------------------

def failing_sync_rows():
    """Health rows whose latest attempt failed (sync kinds only), cheap."""
    from .models import IntegrationSyncHealth
    return (IntegrationSyncHealth.objects.filter(status=health.STATUS_ERROR)
            .exclude(kind__in=health.SUBSYSTEM_KINDS))


def system_warnings():
    """For core.system_warnings: integrations whose latest sync failed."""
    rows = list(failing_sync_rows().order_by('-last_attempt_at')[:50])
    if not rows:
        return []
    newest = max((r.last_attempt_at for r in rows if r.last_attempt_at), default=None)
    n = len(rows)
    return [{
        'id': f'integration_sync_failing:{n}:{newest:%Y%m%d%H}' if newest else f'integration_sync_failing:{n}',
        'severity': 'medium',
        'category': 'integration',
        'title': f'{n} integration{"s" if n != 1 else ""} failing to sync',
        'detail': 'The latest sync attempt failed; data from these connections is getting older.',
        'action_url': _url('integrations:health'),
        'action_label': 'Integration health',
        'source_date': newest,
    }]


# ---------------------------------------------------------------------------
# Retry
# ---------------------------------------------------------------------------

class RetryRefused(Exception):
    pass


def _lock_key(source_key, pk):
    return f'integration-retry:{source_key}:{pk}'


def _audit(user, source, conn, description, success=True, request=None):
    from audit.models import AuditLog
    AuditLog.log(user=user, action='sync', organization=getattr(conn, 'organization', None),
                 object_type='integration_retry', object_id=conn.pk if isinstance(conn.pk, int) else None,
                 object_repr=f'{source.key}:{conn.pk}', description=description[:1000],
                 path=getattr(request, 'path', '') or '', success=success,
                 extra_data={'source': source.key, 'connection': str(conn.pk), 'name': _name(source, conn)})


def find(request, source_key, pk):
    """(source, connection) the request may see, else LookupError."""
    source = SOURCES_BY_KEY.get(source_key)
    if source is None or not source.enabled():
        raise LookupError(source_key)
    conn = source.queryset(request).filter(pk=pk).first()
    if conn is None:
        raise LookupError(pk)
    return source, conn


def request_retry(request, source_key, pk):
    """Queue one retry of a connection's sync. Raises LookupError (not
    visible) or RetryRefused (no permission, no retry for this type, turned
    off, or already running). Audited."""
    source, conn = find(request, source_key, pk)
    if source.retry is None:
        raise RetryRefused(source.retry_note)
    if not source.active(conn):
        raise RetryRefused('This connection is turned off.')
    if not source.can_retry(request, conn):
        raise RetryRefused('You may not sync this connection.')
    key = _lock_key(source.key, conn.pk)
    from core import shared_counter          # one retry per connection across workers (153.84)
    if not shared_counter.acquire(key, request.user.pk, RETRY_LOCK_SECONDS):
        raise RetryRefused('A retry of this connection is already running.')
    name = _name(source, conn)
    _audit(request.user, source, conn, f'Retry requested for {source.group} connection "{name}".', request=request)
    user = request.user

    def run():
        try:
            ok, message = source.retry(conn)
        except Exception as exc:  # recorded, never raised into the request
            logger.exception('integration retry failed for %s %s', source.key, conn.pk)
            ok, message = False, f'Retry failed ({exc.__class__.__name__}). See the server log.'
        try:
            message = health.redact_for(conn, message or '')
            _audit(user, source, conn, f'Retry of {source.group} connection "{name}" '
                                       f'{"finished" if ok else "failed"}: {message}', success=ok)
        finally:
            shared_counter.release(key)

    _dispatch(run)
    return source, conn


def _dispatch(fn):
    """Run `fn` after the current transaction commits: inline when
    INTEGRATION_RETRY_INLINE is set (tests), else in a background thread so
    the request never waits on a provider."""
    if getattr(settings, 'INTEGRATION_RETRY_INLINE', False):
        transaction.on_commit(fn)
        return

    def target():
        close_old_connections()
        try:
            fn()
        finally:
            close_old_connections()

    transaction.on_commit(lambda: threading.Thread(target=target, name='integration-retry', daemon=True).start())
