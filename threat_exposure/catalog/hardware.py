"""119.3 Hardware models in the technology catalog, linked to the equipment
catalog Clientst0r already keeps (``assets.EquipmentModel``).

The equipment catalog (vendor, model name, model number, end-of-life date)
is the install's own list of hardware models, filled by technicians and the
``equipment_catalog_update`` task. ``sync_equipment_models`` mirrors it into
the threat intelligence catalog so documented and synchronized hardware is
identified deterministically and hardware advisories (CPE ``h:`` parts) can be
matched on catalog product ids (119.10):

* one catalog ``Product`` (kind ``hardware``) per equipment model, linked by
  a ``ProductIdentifier`` (kind ``vendor_id``, value ``equipment-model:<id>``);
  an existing catalog product of the same manufacturer and name is linked
  instead of duplicated;
* the manufacturer is the catalog manufacturer the vendor name resolves to
  (aliases included), else a new one (origin ``import``);
* aliases: the model name and model number ("FortiGate 60F", "FG-60F"),
  limited to the manufacturer when they are a single word;
* lifecycle: the equipment model's end-of-life date fills an empty
  ``end_of_life`` (an administrator's value is never overwritten).

Idempotent and incremental (equipment models changed since the last run are
read; ``full=True`` reads all). A fixed number of queries per call, whatever
the number of models (bulk reads and writes). Called by the ``ti_inventory``
task before the writers resolve product strings.

    sync_equipment_models(*, full=False, now=None) -> {'created', 'linked', 'aliases', 'updated'}
"""
from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from .normalize import manufacturer_key, norm

ORIGIN = 'import'
IDENT_PREFIX = 'equipment-model:'


def sync_equipment_models(*, full=False, now=None):
    """Mirror equipment models into the catalog (see the module docstring)."""
    from assets.models import EquipmentModel

    from ..models import Manufacturer, ManufacturerAlias, Product, ProductAlias, ProductIdentifier
    from . import resolver
    now = now or timezone.now()
    out = {'created': 0, 'linked': 0, 'aliases': 0, 'updated': 0}
    linked = {v[len(IDENT_PREFIX):]: pid for v, pid in ProductIdentifier.objects.filter(
        kind='vendor_id', value__startswith=IDENT_PREFIX).values_list('value', 'product_id')}
    qs = EquipmentModel.objects.select_related('vendor').order_by('pk')
    if hasattr(EquipmentModel, 'is_active'):
        qs = qs.filter(is_active=True)
    rows = list(qs.only('pk', 'model_name', 'model_number', 'eol_date', 'vendor__name'))
    if not full:
        rows = [r for r in rows if str(r.pk) not in linked] + [r for r in rows if str(r.pk) in linked
                                                               and r.eol_date]
    if not rows:
        return out
    mfr_by_key = {m.normalized_name: m.pk for m in Manufacturer.objects.only('pk', 'normalized_name')}
    for alias, mid in ManufacturerAlias.objects.values_list('normalized_alias', 'manufacturer_id'):
        mfr_by_key.setdefault(alias, mid)
    with transaction.atomic():
        # Manufacturers the catalog does not know yet (bulk).
        missing = {}
        for r in rows:
            vname = (getattr(r.vendor, 'name', '') or '').strip()
            key = manufacturer_key(vname)
            if key and key not in mfr_by_key:
                missing.setdefault(key, vname[:160])
        if missing:
            Manufacturer.objects.bulk_create([Manufacturer(name=n, normalized_name=k, origin=ORIGIN)
                                              for k, n in missing.items()], ignore_conflicts=True)
            mfr_by_key.update(dict(Manufacturer.objects.filter(normalized_name__in=list(missing))
                                   .values_list('normalized_name', 'pk')))
        # Existing products of those manufacturers by normalized name (link instead of duplicating).
        mids = {mfr_by_key.get(manufacturer_key(getattr(r.vendor, 'name', ''))) for r in rows} - {None}
        by_name = {(m, n): pid for pid, m, n in Product.objects.filter(manufacturer_id__in=mids)
                   .values_list('pk', 'manufacturer_id', 'normalized_name')}
        new_products, wanted = [], []
        for r in rows:
            mid = mfr_by_key.get(manufacturer_key(getattr(r.vendor, 'name', '')))
            name = (r.model_name or r.model_number or '').strip()[:200]
            if not mid or not name:
                continue
            nname = norm(name)
            if not nname:
                continue
            pid = linked.get(str(r.pk)) or by_name.get((mid, nname))
            if pid is None:
                p = Product(manufacturer_id=mid, name=name, normalized_name=nname, kind='hardware',
                            version_scheme='generic', end_of_life=r.eol_date, origin=ORIGIN,
                            lifecycle_source='Equipment catalog' if r.eol_date else '')
                new_products.append(p)
                by_name[(mid, nname)] = p
            wanted.append((r, mid, nname))
        if new_products:
            Product.objects.bulk_create(new_products, ignore_conflicts=True)
            out['created'] = len(new_products)
            fresh = {(m, n): pid for pid, m, n in Product.objects.filter(manufacturer_id__in=mids)
                     .values_list('pk', 'manufacturer_id', 'normalized_name')}
            by_name.update(fresh)
        idents, aliases, eol_updates = [], [], []
        def pid_of(r, m, n):
            ref = linked.get(str(r.pk)) or by_name[(m, n)]
            return ref if isinstance(ref, int) else ref.pk
        products = {p.pk: p for p in Product.objects.filter(pk__in=[pid_of(*w) for w in wanted])}
        for r, mid, nname in wanted:
            pid = pid_of(r, mid, nname)
            if str(r.pk) not in linked:
                idents.append(ProductIdentifier(product_id=pid, kind='vendor_id', value=f'{IDENT_PREFIX}{r.pk}',
                                                origin=ORIGIN))
                out['linked'] += 1
            for text in {r.model_name, r.model_number}:
                pat = norm(text)
                if pat and pat != nname:
                    aliases.append(ProductAlias(product_id=pid, pattern_kind='normalized', pattern=pat[:300],
                                                normalized_pattern=pat[:300], origin=ORIGIN, priority=0,
                                                manufacturer_hint_id=mid if len(pat.split()) == 1 else None))
            p = products.get(pid)
            if p is not None and r.eol_date and p.end_of_life is None:
                p.end_of_life = r.eol_date
                p.lifecycle_source = p.lifecycle_source or 'Equipment catalog'
                p.lifecycle_checked_at = now
                eol_updates.append(p)
        if idents:
            ProductIdentifier.objects.bulk_create(idents, ignore_conflicts=True)
        if aliases:
            before = ProductAlias.objects.count()
            ProductAlias.objects.bulk_create(aliases, ignore_conflicts=True)
            out['aliases'] = ProductAlias.objects.count() - before
        if eol_updates:
            Product.objects.bulk_update(eol_updates, ['end_of_life', 'lifecycle_source', 'lifecycle_checked_at'])
            out['updated'] = len(eol_updates)
    if any(out.values()):
        resolver.invalidate()
    return out
