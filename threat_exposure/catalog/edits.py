"""119.3 Administrator edits of the catalog. Every change is validated,
audited (``threat_exposure.audit.record``, install-wide: no customer) and
refreshes the resolver index.

    save_manufacturer(obj, user, request=None, before=None)
    save_product(obj, user, request=None, before=None)
    add_manufacturer_alias(manufacturer, alias, user, request=None)
    add_alias(product, pattern, kind, user, priority=0, manufacturer_hint=None, request=None)
    add_identifier(product, kind, value, user, request=None)
    add_edition(product, name, user, request=None)
    add_supersedence(product, update_id, supersedes_id, user, released_on=None, note='', request=None)
    delete_row(obj, user, request=None)        any alias / identifier / edition / supersedence row
"""
from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from . import normalize as N
from . import resolver


def _audit(user, action, obj, text, event, request, changes=None, extra=None):
    from threat_exposure import audit
    audit.record(user, action, obj, text, event=event, organization=None, request=request, changes=changes,
                 extra=extra)


def alias_key(kind, pattern):
    if kind == 'exact':
        return N.exact_key(pattern)
    if kind == 'token':
        return ' '.join(sorted(N.tokens(pattern)))
    return N.norm(pattern)


def _snapshot(obj, fields):
    return {f: str(getattr(obj, f)) for f in fields}


def _save(obj, user, request, before, label, event):
    created = obj.pk is None
    try:
        with transaction.atomic():
            obj.full_clean()
            obj.save()
    except IntegrityError:
        raise ValidationError(f'This {label} already exists.')
    fields = [f.name for f in obj._meta.concrete_fields if f.name not in ('created_at', 'updated_at')]
    after = _snapshot(obj, fields)
    from threat_exposure.audit import diff
    changes = diff(before or {}, after) if not created else None
    _audit(user, 'create' if created else 'update', obj, f'Catalog {label} {obj} {"added" if created else "updated"}',
           event, request, changes=changes)
    resolver.invalidate()
    return obj


def snapshot(obj):
    if obj is None or obj.pk is None:
        return {}
    fields = [f.name for f in obj._meta.concrete_fields if f.name not in ('created_at', 'updated_at')]
    return _snapshot(type(obj).objects.get(pk=obj.pk), fields)


def save_manufacturer(obj, user, request=None, before=None):
    obj.normalized_name = N.manufacturer_key(obj.name)
    if not obj.normalized_name:
        raise ValidationError({'name': 'Enter a manufacturer name.'})
    return _save(obj, user, request, before, 'manufacturer', 'threat_catalog_manufacturer')


def _family_cycle(obj):
    from threat_exposure.models import Product
    seen, cur = {obj.pk}, obj.parent_id
    while cur:
        if cur in seen:
            return True
        seen.add(cur)
        cur = Product.objects.filter(pk=cur).values_list('parent_id', flat=True).first()
    return False


def save_product(obj, user, request=None, before=None):
    obj.normalized_name = N.norm(obj.name)
    if not obj.normalized_name:
        raise ValidationError({'name': 'Enter a product name.'})
    if obj.version_scheme != 'vendor':
        obj.vendor_scheme = ''
    if obj.pk and obj.parent_id and _family_cycle(obj):
        raise ValidationError({'parent': 'That family would contain this product twice (a loop).'})
    return _save(obj, user, request, before, 'product', 'threat_catalog_product')


def _create(obj, user, request, label, event, extra=None):
    try:
        with transaction.atomic():
            obj.full_clean(validate_unique=False)
            obj.save()
    except IntegrityError:
        raise ValidationError(f'This {label} already exists.')
    _audit(user, 'create', obj, f'Catalog {label} "{obj}" added', event, request, extra=extra)
    resolver.invalidate()
    return obj


def add_manufacturer_alias(manufacturer, alias, user, request=None):
    from threat_exposure.models import ManufacturerAlias
    key = N.manufacturer_key(alias)
    if not key:
        raise ValidationError('Enter the alias text.')
    if key == manufacturer.normalized_name:
        raise ValidationError('That is already the manufacturer\'s name.')
    other = ManufacturerAlias.objects.filter(normalized_alias=key).select_related('manufacturer').first()
    if other is not None:
        raise ValidationError(f'"{alias}" is already an alias of {other.manufacturer}.')
    return _create(ManufacturerAlias(manufacturer=manufacturer, alias=alias.strip()[:160], normalized_alias=key,
                                     origin='admin'), user, request, 'manufacturer alias',
                   'threat_catalog_manufacturer_alias', extra={'manufacturer_id': manufacturer.pk})


def add_alias(product, pattern, kind, user, priority=0, manufacturer_hint=None, request=None):
    from threat_exposure.models import ProductAlias
    from threat_exposure.models.catalog import ALIAS_PATTERN_KINDS
    if kind not in dict(ALIAS_PATTERN_KINDS):
        raise ValidationError('Choose an alias kind.')
    key = alias_key(kind, pattern)
    if not key:
        raise ValidationError('Enter the alias text.')
    if kind == 'token' and len(key.split()) < 2:
        # A one-word token pattern would match any string containing that word (audit B7).
        raise ValidationError('A token alias needs at least two words.')
    return _create(ProductAlias(product=product, pattern=pattern.strip()[:300], pattern_kind=kind,
                                normalized_pattern=key, priority=priority or 0, manufacturer_hint=manufacturer_hint,
                                origin='admin'), user, request, 'product alias', 'threat_catalog_alias',
                   extra={'product_id': product.pk, 'kind': kind})


def add_identifier(product, kind, value, user, request=None):
    from threat_exposure.models import ProductIdentifier
    from threat_exposure.models.catalog import IDENTIFIER_KINDS
    if kind not in dict(IDENTIFIER_KINDS):
        raise ValidationError('Choose an identifier kind.')
    canon, _version = N.canonical_identifier(kind, value)
    if not canon:
        hint = {'cpe23': 'a CPE such as cpe:2.3:a:vendor:product', 'purl': 'a package URL such as pkg:npm/name'}
        raise ValidationError(f'Enter {hint.get(kind, "the identifier")}.')
    other = ProductIdentifier.objects.filter(kind=kind, value=canon).select_related('product').first()
    if other is not None:
        raise ValidationError(f'{canon} already identifies {other.product}.')
    return _create(ProductIdentifier(product=product, kind=kind, value=canon, origin='admin'), user, request,
                   'identifier', 'threat_catalog_identifier', extra={'product_id': product.pk})


def add_edition(product, name, user, request=None):
    from threat_exposure.models import ProductEdition
    key = N.norm(name)
    if not key:
        raise ValidationError('Enter the edition name.')
    return _create(ProductEdition(product=product, name=name.strip()[:120], normalized_name=key), user, request,
                   'edition', 'threat_catalog_edition', extra={'product_id': product.pk})


def add_supersedence(product, update_id, supersedes_id, user, released_on=None, note='', request=None):
    from threat_exposure.models import PatchSupersedence
    new, old = N.normalize_update_id(update_id), N.normalize_update_id(supersedes_id)
    if not new or not old:
        raise ValidationError('Enter both update ids.')
    if new == old:
        raise ValidationError('An update cannot supersede itself.')
    return _create(PatchSupersedence(product=product, update_id=new, supersedes_id=old, released_on=released_on,
                                     note=(note or '')[:300], origin='admin'), user, request, 'supersedence',
                   'threat_catalog_supersedence', extra={'product_id': getattr(product, 'pk', None)})


def delete_row(obj, user, request=None):
    label = type(obj).__name__
    text = str(obj)
    _audit(user, 'delete', obj, f'Catalog {label} "{text}" removed', 'threat_catalog_removed', request,
           extra={'product_id': getattr(obj, 'product_id', None),
                  'manufacturer_id': getattr(obj, 'manufacturer_id', None)})
    obj.delete()
    resolver.invalidate()
