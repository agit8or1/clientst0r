"""119.5 Manual documentation as a first-class source (spec 6).

A technician adds a missing fact (product, version, kind, on an asset or a
named subject) straight from the inventory page; it is an
`InventoryObservation` with source "manual" (no writer key, so no writer
ever retires it), resolved through the catalog like every other row (an
unknown string goes to the review queue), fresh for the module's default
freshness period. Verifying marks an observation technician verified (it
settles a version conflict); removing a manual fact retires it (kept as
history). Every action is audited.
"""
from __future__ import annotations

from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone

from .. import access, audit
from .writer import UNMATCHED_CONFIDENCE_CAP, clean

EVIDENCE_PERM = 'threat_manage_evidence'


def _require(user, org):
    if not access.has_perm(user, org, EVIDENCE_PERM):
        raise PermissionDenied('This needs the "Add and manage observations and evidence" permission.')


def add(org, user, *, kind, product, vendor='', version='', asset=None, subject_label='', request=None):
    from ..catalog import resolver, review
    from ..models import AssetIdentity, InventoryObservation, ThreatExposureSettings
    _require(user, org)
    if asset is not None and asset.organization_id != org.pk:
        raise ValidationError('This asset belongs to another customer.')
    product = clean(product, 300)
    if not product:
        raise ValidationError('Name the product.')
    if asset is None and not clean(subject_label, 200):
        raise ValidationError('Choose the asset or name what it runs on.')
    now = timezone.now()
    match = resolver.resolve(vendor, product, version)
    days = int(ThreatExposureSettings.get().default_freshness_days or 180)
    ident = (AssetIdentity.objects.filter(organization=org, primary_asset=asset).values_list('pk', flat=True).first()
             if asset is not None else None)
    obs = InventoryObservation(
        organization=org, kind=kind, source='manual', adapter_key='', asset=asset, asset_identity_id=ident,
        subject_label=clean(subject_label, 200) or (asset.name if asset else ''),
        vendor_reported=clean(vendor, 200), product_reported=product, version_reported=clean(version, 120),
        normalized_version=clean(match.version or version, 120),
        product=match.product if match.deterministic else None,
        edition=match.edition if match.deterministic else None,
        match_basis='exact' if match.deterministic else (match.basis if match.basis in ('fuzzy', 'ambiguous')
                                                          else 'unmatched'),
        confidence=60 if match.deterministic else min(60, UNMATCHED_CONFIDENCE_CAP), observed_at=now,
        last_sync_at=now, fresh_until=now + timedelta(days=days), source_label=f'Added by {user.get_username()}',
        created_by=user, updated_by=user)
    obs.full_clean()
    obs.save()
    if obs.product_id is None:
        review.record_unmatched([{'vendor': obs.vendor_reported, 'product': obs.product_reported, 'kind': kind,
                                  'source': 'manual', 'organization_id': org.pk, 'match': match}], now=now)
    audit.record(user, 'create', obs, f'Technology inventory: added {obs}', event='threat_inventory_added',
                 organization=org, request=request,
                 extra={'kind': kind, 'product_id': obs.product_id, 'match_basis': obs.match_basis})
    return obs


def verify(obs, user, request=None):
    _require(user, obs.organization)
    if not obs.is_current:
        raise ValidationError('Only a current observation can be verified.')
    before = obs.verification
    obs.verification = 'technician_verified'
    obs.verified_by = user
    obs.verified_at = timezone.now()
    obs.updated_by = user
    obs.save(update_fields=['verification', 'verified_by', 'verified_at', 'updated_by', 'updated_at'])
    audit.record(user, 'update', obs, f'Technology inventory: verified {obs}', event='threat_inventory_verified',
                 organization=obs.organization, request=request,
                 changes={'verification': {'from': before, 'to': 'technician_verified'}})
    from . import conflicts
    conflicts.detect(obs.organization_id)
    return obs


def retire(obs, user, request=None):
    _require(user, obs.organization)
    if obs.adapter_key or obs.source != 'manual':
        raise ValidationError('Only a fact added by hand can be removed; synchronized facts follow their source.')
    obs.is_current = False
    obs.updated_by = user
    obs.save(update_fields=['is_current', 'updated_by', 'updated_at'])
    audit.record(user, 'update', obs, f'Technology inventory: removed {obs} (kept as history)',
                 event='threat_inventory_removed', organization=obs.organization, request=request)
    return obs
