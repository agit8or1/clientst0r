"""Bulk edit of selected assets (107.3): which fields, validation, a preview of every change, and the audited apply.

Only the fields in FIELDS can be bulk edited; each is a plain value of one asset (never a secret, a relationship or a
file). A plan lists, per asset, the fields that would really change; applying re-validates and re-plans from the
stored rows, so what was previewed is never trusted. Each asset is saved on its own (so history and the webhook
signals fire as for a single edit) and gets its own audit entry. Assets the person may not edit are skipped and
reported; nothing outside the selected customer is ever touched.
"""
from __future__ import annotations

import uuid

from django.core.exceptions import ValidationError

from . import history
from .models import Asset

MAX_ASSETS = 200

# name -> label. A name starting `custom_fields.` sets that key of the asset's custom fields.
FIELDS = {
    'asset_type': 'Type',
    'manufacturer': 'Manufacturer',
    'model': 'Model',
    'os_name': 'Operating system',
    'os_version': 'OS version',
    'firmware_version': 'Firmware version',
    'needs_reorder': 'Needs reorder',
    'warranty_expiry': 'Warranty expiry',
    'purchased_from': 'Purchased from',
    'custom_fields.status': 'Status',
    'custom_fields.location': 'Location',
}


def _model_field(name):
    return Asset._meta.get_field(name)


def _clean_model_value(name, raw):
    field = _model_field(name)
    if field.get_internal_type() == 'BooleanField':
        if raw not in ('true', 'false'):
            raise ValidationError('Choose yes or no.')
        return raw == 'true'
    if not raw:
        if not field.blank:
            raise ValidationError('Choose a value.')
        return None if field.null else ''
    if name == 'asset_type':
        from .custom_types import asset_type_choices
        if raw not in dict(asset_type_choices()):
            raise ValidationError('Choose a type from the list.')
        return raw
    value = field.to_python(raw)
    field.clean(value, None)
    return value


def clean_value(name, raw):
    """The value to store for field `name` from the posted text. Raises ValidationError."""
    raw = '' if raw is None else str(raw).strip()
    if name.startswith('custom_fields.'):
        if len(raw) > 200:
            raise ValidationError('At most 200 characters.')
        return raw
    return _clean_model_value(name, raw)


def chosen_fields(post) -> tuple[dict, dict]:
    """({field: cleaned value}, {field: error}) for the fields ticked on the form."""
    values, errors = {}, {}
    for name in FIELDS:
        if post.get(f'use_{name}') != '1':
            continue
        try:
            values[name] = clean_value(name, post.get(f'val_{name}'))
        except ValidationError as exc:
            errors[name] = ' '.join(exc.messages)
    return values, errors


def _current(asset, name):
    if name.startswith('custom_fields.'):
        return (asset.custom_fields or {}).get(name.split('.', 1)[1], '')
    return getattr(asset, name)


def _apply_to(asset, name, value):
    if name.startswith('custom_fields.'):
        data = dict(asset.custom_fields or {})
        if value == '':
            data.pop(name.split('.', 1)[1], None)
        else:
            data[name.split('.', 1)[1]] = value
        asset.custom_fields = data
    else:
        setattr(asset, name, value)


def _shown(value):
    return '' if value is None else str(value)


def plan(assets, values) -> list[dict]:
    """Per asset: the fields whose value would change, as (field, old, new)."""
    rows = []
    for asset in assets:
        changes = [(f, _shown(_current(asset, f)), _shown(v)) for f, v in values.items()
                   if _shown(_current(asset, f)) != _shown(v)]
        rows.append({'asset': asset, 'changes': changes})
    return rows


def editable_assets(user, organization, ids):
    """(assets the person may edit, ids skipped) among `ids` of `organization` (and its sites)."""
    from accounts.permission_utils import can_act_on_record
    found = list(Asset.objects.for_organization(organization).filter(pk__in=ids).order_by('name'))
    allowed = [a for a in found if can_act_on_record(user, a, 'assets_edit')]
    skipped = sorted(set(ids) - {a.pk for a in allowed})
    return allowed, skipped


def _audit(user, asset, changes, batch, request):
    from audit.models import AuditLog
    from core.client_ip import get_client_ip
    AuditLog.log(
        user=user, action='update', organization=asset.organization, object_type='assets.Asset',
        object_id=asset.pk, object_repr=asset.name[:255],
        description=f'Bulk edit changed {", ".join(f for f, _, _ in changes)}'[:1000],
        ip_address=get_client_ip(request), path=request.path[:500],
        extra_data={'batch': str(batch), 'changes': [{'field': f, 'from': history.HIDDEN if history._SECRET_KEY.search(f) else o,
                                                      'to': history.HIDDEN if history._SECRET_KEY.search(f) else n}
                                                     for f, o, n in changes]})


def apply(user, rows, values, request) -> int:
    """Save every planned change, one asset at a time; returns the number of assets changed."""
    batch, done = uuid.uuid4(), 0
    for row in rows:
        if not row['changes']:
            continue
        asset = row['asset']
        for name in values:
            _apply_to(asset, name, values[name])
        asset._change_actor, asset._change_source, asset._change_batch = user, 'bulk', batch
        asset.save()
        _audit(user, asset, row['changes'], batch, request)
        done += 1
    return done
