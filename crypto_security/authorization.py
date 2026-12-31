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
from django.utils.functional import cached_property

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


def current(organization_id, now=None):
    now = now or timezone.now()
    return CollectionAuthorization.objects.filter(
        organization_id=organization_id, status=CollectionAuthorization.APPROVED,
        effective_from__lte=now, expires_at__gt=now)


class Gate:
    """The switches and authorizations of one customer as they are right now.
    Whoever handles many records makes a new one for every block, so a stop
    or a revocation holds from the next block on."""

    def __init__(self, organization_id, now=None):
        self.organization_id = organization_id
        self.rows = list(current(organization_id, now).select_related('organization', 'location'))
        self._refusals, self._covered = {}, {}

    @cached_property
    def _customer_on(self):
        return switches.scope_enabled(self.organization_id)

    @cached_property
    def _off(self):
        return switches.switched_off_asset_ids(self.organization_id)

    @cached_property
    def _never(self):
        """An exclusion in any current scope wins over every inclusion."""
        return set(CollectionAuthorization.excluded_assets.through.objects.filter(
            collectionauthorization_id__in=[r.pk for r in self.rows]).values_list('asset_id', flat=True))

    def _switches(self, source, category):
        key = (source, category)
        if key not in self._refusals:
            self._refusals[key] = _install_refusal(source, category) or ('' if self._customer_on else 'customer_off')
        return self._refusals[key]

    def _assets_of(self, row):
        """Asset ids of a scope; None = every asset of the customer."""
        if row.pk not in self._covered:
            chosen = None if row.all_assets else set(row.assets.values_list('pk', flat=True))
            if row.location_id:
                here = set(site_asset_ids(row.organization, row.location))
                chosen = here if chosen is None else chosen & here
            self._covered[row.pk] = chosen
        return self._covered[row.pk]

    def _covers(self, row, asset):
        if asset is None:
            # A record without an asset is covered only by a customer-wide scope.
            return row.all_assets and row.location_id is None
        chosen = self._assets_of(row)
        return chosen is None or asset.pk in chosen

    def _refusal(self, source, category, asset):
        if source not in vocab.SOURCE_KEYS or category not in vocab.CATEGORY_KEYS:
            return 'unknown_source_or_category'
        if asset is not None and asset.organization_id != self.organization_id:
            return 'other_customer'
        refusal = self._switches(source, category)
        if refusal or asset is None:
            return refusal
        return 'site_off' if asset.pk in self._off else 'excluded' if asset.pk in self._never else ''

    def decide(self, source, category, asset=None, source_ref='', data_class='') -> Decision:
        refusal = self._refusal(source, category, asset)
        if refusal:
            return _refuse(refusal)
        for row in self.rows:
            if _names(row, source, source_ref, category, data_class) and self._covers(row, asset):
                return Decision(True, 'authorized', row.pk)
        return _refuse('not_authorized')


def decide(organization_id, source, category, asset=None, source_ref='', data_class='', now=None) -> Decision:
    return Gate(organization_id, now).decide(source, category, asset, source_ref, data_class)


def _names(row, source, source_ref, category, data_class):
    """Whether a scope names this source, kind of record and data class."""
    return (row.source == source and category in row.categories and row.source_ref in ('', source_ref)
            and (not data_class or data_class in row.data_classes))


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
