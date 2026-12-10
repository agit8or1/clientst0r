"""Writing what providers report into MdmDevice rows (106.2).

* Idempotent upsert by (connection, provider ID): re-running a sync changes
  nothing that did not change upstream.
* Only a complete, successful sync moves `last_sync_at` and marks devices the
  provider no longer returns as removed (kept, never deleted); a failed sync
  records the error and leaves the data as it was, aging in the UI.
* Customer: the connection's customer, or for an MSP-wide connection the
  mapping of the device's scope (unmapped scopes are recorded for mapping).
* Personal devices are skipped unless the customer allows them; their app
  lists are never stored. Apps of corporate devices only when allowed.
* Never on the page-render path: the scheduler (mdm_sync) or an explicit
  "Sync now" POST runs it.
"""
import logging

from django.db import transaction
from django.utils import timezone

from .matching import associate
from .models import MdmCustomerMapping, MdmDevice, MdmPolicy

logger = logging.getLogger('mdm')

FIELDS = ('name', 'scope_key', 'platform', 'manufacturer', 'model', 'serial_number', 'os_name', 'os_version',
          'enrollment', 'enrolled_at', 'last_checkin_at', 'compliance', 'compliance_detail', 'encrypted',
          'policy_state', 'ownership', 'assigned_user_name', 'assigned_user_email')
LIMITS = {f: MdmDevice._meta.get_field(f).max_length for f in FIELDS
          if getattr(MdmDevice._meta.get_field(f), 'max_length', None)}


def _org_for(connection, info, mappings):
    if not connection.is_msp_wide:
        return connection.organization_id
    m = mappings.get(info.scope_key or '')
    if m is None:
        m, _ = MdmCustomerMapping.objects.get_or_create(
            connection=connection, scope_key=(info.scope_key or '')[:255],
            defaults={'scope_label': (info.scope_label or info.scope_key or 'All devices')[:255]})
        mappings[m.scope_key] = m
    return m.organization_id


def record_devices(connection, infos, now=None):
    """Upsert a complete device list. Returns counts."""
    now = now or timezone.now()
    mappings = {m.scope_key: m for m in connection.mappings.all()}
    policies = {}
    seen, stats = set(), {'created': 0, 'updated': 0, 'skipped_personal': 0, 'removed': 0}
    with transaction.atomic():
        for info in infos:
            org_id = _org_for(connection, info, mappings)
            if org_id not in policies:
                policies[org_id] = MdmPolicy.for_org(org_id)
            policy = policies[org_id]
            if info.ownership == 'personal' and not policy.include_personal_devices:
                stats['skipped_personal'] += 1
                continue
            pid = str(info.provider_id)[:255]
            seen.add(pid)
            values = {}
            for f in FIELDS:
                v = getattr(info, f)
                if f in LIMITS and isinstance(v, str):
                    v = v[:LIMITS[f]]
                values[f] = v if v is not None or f in ('enrolled_at', 'last_checkin_at', 'encrypted') else ''
            keep_apps = info.apps is not None and info.ownership == 'corporate' and policy.collect_apps
            values['apps'] = (info.apps or [])[:500] if keep_apps else []
            values['apps_supported'] = info.apps is not None
            values['extra'] = {k: v for k, v in (info.extra or {}).items() if isinstance(v, (str, int, float, bool))}
            device = MdmDevice.objects.filter(connection=connection, provider_id=pid).first()
            if device is None:
                device = MdmDevice(connection=connection, provider_id=pid, organization_id=org_id,
                                   first_seen_at=now, observed_at=now, **values)
                device.save()
                stats['created'] += 1
            else:
                moved = device.organization_id != org_id
                for k, v in values.items():
                    setattr(device, k, v)
                device.organization_id, device.observed_at, device.removed_at = org_id, now, None
                if moved:
                    device.asset, device.rmm_device, device.link_status = None, None, ''
                    device.link_note, device.link_candidates = '', []
                device.save()
                stats['updated'] += 1
            associate(device)
        gone = MdmDevice.objects.filter(connection=connection, removed_at__isnull=True).exclude(provider_id__in=seen)
        stats['removed'] = gone.update(removed_at=now)
    return stats


def sync_connection(connection, now=None):
    """One sync. Always records the attempt. Returns {'ok', 'message', ...counts}."""
    from .providers import ProviderError, get_mdm_provider
    now = now or timezone.now()
    connection.last_sync_attempt_at = now
    try:
        infos = get_mdm_provider(connection).list_devices()
    except ProviderError as exc:
        connection.last_sync_status, connection.last_sync_error = 'error', exc.public_message
        connection.save(update_fields=['last_sync_attempt_at', 'last_sync_status', 'last_sync_error'])
        _health(connection, now, error=exc.public_message)
        return {'ok': False, 'message': exc.public_message}
    except Exception as exc:  # a provider bug must not stop the other connections
        logger.exception('MDM sync failed for connection %s', connection.pk)
        connection.last_sync_status = 'error'
        connection.last_sync_error = f'Unexpected error while syncing ({exc.__class__.__name__}). See the server log.'
        connection.save(update_fields=['last_sync_attempt_at', 'last_sync_status', 'last_sync_error'])
        _health(connection, now, error=connection.last_sync_error)
        return {'ok': False, 'message': connection.last_sync_error}
    stats = record_devices(connection, infos, now)
    connection.last_sync_at, connection.last_sync_status, connection.last_sync_error = now, 'ok', ''
    connection.last_sync_count = len(infos) - stats['skipped_personal']
    connection.save(update_fields=['last_sync_attempt_at', 'last_sync_at', 'last_sync_status', 'last_sync_error',
                                   'last_sync_count'])
    _health(connection, now, stats=stats)
    return {'ok': True, 'message': 'ok', **stats}


def _health(connection, now, *, error='', stats=None):
    """The connection's row on the integration health page (63.21). The
    connection keeps its own last_sync_* fields; this only adds the history
    they cannot hold (last failure after a later success). Never raises."""
    from integrations import health
    stats = stats or {}
    health.record_sync(connection, 'mdm', status=health.STATUS_ERROR if error else health.STATUS_SUCCESS,
                       created=stats.get('created', 0), updated=stats.get('updated', 0),
                       skipped=stats.get('skipped_personal', 0), error=error, update_connection=False, when=now)


def test_and_record(connection, user=None):
    """Run the provider's connection test and keep what it found (106.1)."""
    from .providers import ProviderError, get_mdm_provider
    from .providers.base import TestResult
    try:
        result = get_mdm_provider(connection).test_connection()
    except ProviderError as exc:
        result = TestResult(False, exc.public_message)
    except Exception as exc:
        logger.exception('MDM connection test failed for %s', connection.pk)
        result = TestResult(False, f'Unexpected error ({exc.__class__.__name__}). See the server log.')
    connection.last_test_at, connection.last_test_ok = timezone.now(), result.ok
    connection.last_test_message = result.message[:500]
    if result.ok or result.permissions:
        connection.granted_permissions = list(result.permissions)[:100]
        connection.capabilities = dict(result.capabilities)
        connection.excess_permissions = list(result.excess)[:50]
    if result.version:
        connection.provider_version = result.version[:100]
    connection.save(update_fields=['last_test_at', 'last_test_ok', 'last_test_message', 'granted_permissions',
                                   'capabilities', 'excess_permissions', 'provider_version'])
    if user is not None:
        from audit.models import AuditLog
        AuditLog.log(user=user, action='update', organization=connection.organization,
                     object_type='mdm.MdmConnection', object_id=connection.pk, object_repr=connection.name[:200],
                     description=f'MDM connection "{connection.name}" tested: {"ok" if result.ok else "failed"}',
                     extra_data={'event': 'mdm_connection_test', 'ok': result.ok,
                                 'permissions': connection.granted_permissions})
    return result
