"""May this evidence be processed? The only place that decides it (158).

    decide(organization_id, source, category, asset=None, source_ref='', data_class='', now=None) -> Decision
    preview(authorization) -> {assets, excluded, total}
    approve / revoke

Call `decide` when a job is created, before it starts, before each batch,
before data is stored and before a queued job resumes: it reads the current
state every time, so a revocation or the emergency stop takes effect on the
next check. Everything is refused unless an approved, current authorization
names it; an exclusion in any current authorization of the customer wins.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from customer360.sites import site_asset_ids

from . import switches, vocab
from .models import AuthorizationEvent, CollectionAuthorization, CryptoSecuritySettings

INTEGRATION_SOURCES = frozenset({'connect', 'rmm', 'mdm'})


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str
    authorization_id: int | None = None

    def __bool__(self):
        return self.allowed


def _refuse(reason):
    return Decision(False, reason)


def _install_refusal(source, category):
    row = CryptoSecuritySettings.get()
    if not switches.module_enabled():
        return 'module_off'
    if row.suspended_at is not None:
        return 'suspended'
    if not switches.feature_enabled('collection_enabled'):
        return 'collection_off'
    if source in INTEGRATION_SOURCES and not switches.feature_enabled('integrations_enabled'):
        return 'integrations_off'
    if category in (row.disabled_categories or []):
        return 'category_off'
    return ''


def _switch_refusal(organization_id, asset, source, category):
    refusal = _install_refusal(source, category)
    if refusal:
        return refusal
    if not switches.scope_enabled(organization_id):
        return 'customer_off'
    if asset is not None and asset.pk in switches.switched_off_asset_ids(organization_id):
        return 'site_off'
    return ''


def current(organization_id, now=None):
    now = now or timezone.now()
    return CollectionAuthorization.objects.filter(
        organization_id=organization_id, status=CollectionAuthorization.APPROVED,
        effective_from__lte=now, expires_at__gt=now)


def decide(organization_id, source, category, asset=None, source_ref='', data_class='', now=None) -> Decision:
    if source not in vocab.SOURCE_KEYS or category not in vocab.CATEGORY_KEYS:
        return _refuse('unknown_source_or_category')
    if asset is not None and asset.organization_id != organization_id:
        return _refuse('other_customer')
    refusal = _switch_refusal(organization_id, asset, source, category)
    if refusal:
        return _refuse(refusal)
    rows = list(current(organization_id, now))
    if _excluded(rows, asset):
        return _refuse('excluded')
    for row in rows:
        if _names(row, source, source_ref, category, data_class) and _covers(row, asset):
            return Decision(True, 'authorized', row.pk)
    return _refuse('not_authorized')


def _excluded(rows, asset):
    """An exclusion in any current scope wins over every inclusion."""
    return asset is not None and CollectionAuthorization.excluded_assets.through.objects.filter(
        collectionauthorization_id__in=[r.pk for r in rows], asset_id=asset.pk).exists()


def _names(row, source, source_ref, category, data_class):
    """Whether a scope names this source, kind of record and data class."""
    return (row.source == source and category in row.categories and row.source_ref in ('', source_ref)
            and (not data_class or data_class in row.data_classes))


def _covers(row, asset):
    if asset is None:
        # A record without an asset is covered only by a customer-wide scope.
        return row.all_assets and row.location_id is None
    if row.location_id and asset.pk not in site_asset_ids(row.organization, row.location):
        return False
    return row.all_assets or row.assets.filter(pk=asset.pk).exists()


def preview(row):
    """Exactly which assets the scope covers now, exclusions removed."""
    from assets.models import Asset
    qs = Asset.objects.filter(organization_id=row.organization_id)
    if not row.all_assets:
        qs = qs.filter(pk__in=row.assets.values('pk'))
    if row.location_id:
        qs = qs.filter(pk__in=site_asset_ids(row.organization, row.location))
    excluded = row.excluded_assets.values('pk')
    return {'assets': qs.exclude(pk__in=excluded).order_by('name', 'pk'),
            'excluded': qs.filter(pk__in=excluded).order_by('name', 'pk')}


def _scope(row):
    return {'location': row.location_id, 'all_assets': row.all_assets, 'source': row.source,
            'source_ref': row.source_ref, 'categories': row.categories, 'data_classes': row.data_classes,
            'assets': sorted(row.assets.values_list('pk', flat=True)),
            'excluded': sorted(row.excluded_assets.values_list('pk', flat=True)),
            'from': row.effective_from.isoformat(), 'until': row.expires_at.isoformat()}


def record_event(row, action, actor, note=''):
    return AuthorizationEvent.objects.create(authorization=row, action=action, actor=actor, note=note[:300],
                                             scope=_scope(row))


@transaction.atomic
def approve(row, user):
    """The caller has checked the permission and the step-up."""
    row = CollectionAuthorization.objects.select_for_update().get(pk=row.pk)
    if row.status != CollectionAuthorization.DRAFT:
        raise ValidationError('Only a waiting authorization can be approved.')
    conf = CryptoSecuritySettings.get()
    if conf.two_person_approval and (row.requested_by_id is None or row.requested_by_id == user.pk):
        raise PermissionDenied('Someone other than the requester must approve this.')
    row.full_clean()
    if row.expires_at - row.effective_from > timedelta(days=conf.max_authorization_days):
        raise ValidationError(f'An authorization can run for at most {conf.max_authorization_days} days.')
    ids = list(row.assets.values_list('organization_id', flat=True)) + list(
        row.excluded_assets.values_list('organization_id', flat=True))
    if any(i != row.organization_id for i in ids):
        raise ValidationError('An asset in this scope belongs to another customer.')
    row.status, row.approved_by, row.approved_at = CollectionAuthorization.APPROVED, user, timezone.now()
    row.save()
    record_event(row, 'approved', user)
    return row


@transaction.atomic
def revoke(row, user, note=''):
    row = CollectionAuthorization.objects.select_for_update().get(pk=row.pk)
    if row.status == CollectionAuthorization.REVOKED:
        return row
    row.status, row.revoked_by, row.revoked_at = CollectionAuthorization.REVOKED, user, timezone.now()
    row.save(update_fields=['status', 'revoked_by', 'revoked_at', 'updated_at'])
    record_event(row, 'revoked', user, note)
    return row
