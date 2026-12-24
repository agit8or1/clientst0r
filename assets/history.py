"""Asset field history (107.3): a change log written from the Asset save signal, and the readers built on it.

Every save of an existing asset compares the stored row with the new values and writes one AssetChange per field
that changed (custom fields one per key), whoever saved it. Who saved comes from `asset._change_actor`
(`_serial_actor` for older call sites) and `asset._change_source` / `asset._change_batch`; saves without them are
recorded as `system`. Writing history never blocks the save.

`state_at()` rebuilds an asset's tracked values at a point in time by undoing the later changes, and `compare()`
sets two assets, or one asset at two moments, side by side.
"""
from __future__ import annotations

import logging
import re

from django.db.models.signals import post_save, pre_save

logger = logging.getLogger('assets')

# Bookkeeping that changes on every sync or scan: not a change anyone made.
EXCLUDED = frozenset({
    'id', 'created_at', 'updated_at', 'organization', 'created_by', 'firmware_checked_at', 'warranty_checked_at',
    'last_warranty_alert_sent_at', 'ports', 'vlans', 'photo', 'image_source', 'profile_document', 'ai_document',
})
HIDDEN = '[hidden]'
_SECRET_KEY = re.compile(r'pass|secret|token|key|credential|pwd', re.IGNORECASE)


def tracked_fields():
    from .models import Asset
    return [f.attname for f in Asset._meta.concrete_fields
            if f.name not in EXCLUDED and f.attname not in EXCLUDED]


def _text(value) -> str:
    return '' if value is None else str(value)


def _flat(values: dict) -> dict:
    """Field name -> text, with custom_fields spread into `custom_fields.<key>`."""
    flat = {}
    for name, value in values.items():
        if name == 'custom_fields':
            for key, item in (value or {}).items():
                flat[f'custom_fields.{key}'] = HIDDEN if _SECRET_KEY.search(str(key)) else _text(item)
        else:
            flat[name] = _text(value)
    return flat


def diff(old: dict, new: dict) -> list[tuple[str, str, str]]:
    """(field, old, new) for every tracked field that differs; `old` and `new` are model value dicts."""
    a, b = _flat(old), _flat(new)
    return [(f, a.get(f, ''), b.get(f, '')) for f in sorted(set(a) | set(b)) if a.get(f, '') != b.get(f, '')]


def _values(asset) -> dict:
    return {name: getattr(asset, name) for name in tracked_fields()}


def _pre_save(sender, instance, raw=False, **kwargs):
    instance._history_prev = None
    if raw or not instance.pk:
        return
    try:
        instance._history_prev = sender._base_manager.filter(pk=instance.pk).values(*tracked_fields()).first()
    except Exception:
        logger.exception('Asset history snapshot for %s failed', instance.pk)


def _post_save(sender, instance, created, raw=False, **kwargs):
    prev = getattr(instance, '_history_prev', None)
    if raw or created or not prev:
        return
    try:
        changes = diff(prev, _values(instance))
        if changes:
            record(instance, changes)
    except Exception:
        logger.exception('Asset history for %s failed', instance.pk)


def record(asset, changes):
    from .models import AssetChange
    actor = getattr(asset, '_change_actor', None) or getattr(asset, '_serial_actor', None)
    if not getattr(actor, 'is_authenticated', False):
        actor = None
    source = getattr(asset, '_change_source', None) or ('web' if actor else 'system')
    batch = getattr(asset, '_change_batch', None)
    AssetChange.objects.bulk_create([
        AssetChange(organization_id=asset.organization_id, asset=asset, asset_name=asset.name[:255], field=f[:120],
                    old_value=o, new_value=n, changed_by=actor, source=source, batch=batch)
        for f, o, n in changes])


def history_for(asset):
    from .models import AssetChange
    return (AssetChange.objects.filter(organization_id=asset.organization_id, asset=asset)
            .select_related('changed_by'))


def state_at(asset, when) -> dict:
    """The asset's tracked values (flat, as text) at `when`: today's values with every later change undone."""
    from .models import AssetChange
    state = _flat(_values(asset))
    later = (AssetChange.objects.filter(organization_id=asset.organization_id, asset=asset, created_at__gt=when)
             .order_by('-created_at', '-id'))
    for change in later:
        state[change.field] = change.old_value
    return state


def compare_state(asset) -> dict:
    """The asset's tracked values now, flat and as text, for `compare`."""
    return _flat(_values(asset))


def compare(left: dict, right: dict) -> list[dict]:
    """Rows for two flat states: every field either has, marked `same` or not."""
    rows = []
    for field in sorted(set(left) | set(right)):
        a, b = left.get(field, ''), right.get(field, '')
        rows.append({'field': field, 'left': a, 'right': b, 'same': a == b})
    return rows


def connect():
    from .models import Asset
    pre_save.connect(_pre_save, sender=Asset, dispatch_uid='asset_history_pre')
    post_save.connect(_post_save, sender=Asset, dispatch_uid='asset_history_post')
