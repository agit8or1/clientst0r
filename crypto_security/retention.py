"""How long things are kept, and removing a customer's data (158).

    preview(now)              what a run would delete, per customer; changes nothing
    run(now)                  deletes it, at most once a day, only while cleaning up is switched on
    remove_customer(org)      everything of one customer, after it was switched off

Never deleted by a run: evidence that is shown now, anything an open finding
rests on, authorizations, the audit log, and anything of a customer on hold.
Expiry is measured by the date an authorization, or the settings, name.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, ProtectedError
from django.db.models.signals import pre_delete
from django.utils import timezone

from core.models import Organization

from .models import (
    AIText,
    Alert,
    AlertSubscription,
    BusinessContext,
    CollectionAuthorization,
    CryptoException,
    CryptoRecord,
    CryptoReport,
    CryptoSecuritySettings,
    CustomerRequest,
    Finding,
    FindingImpact,
    ImportRun,
    MigrationPlan,
    Observation,
    PeerState,
    ProfileChoice,
    ReportSchedule,
    ReportTemplate,
    ScopeSwitch,
    Snapshot,
    SnapshotContent,
)

EVERY = timedelta(days=1)
BATCH = 2000
DAILY_SNAPSHOTS = timedelta(days=90)      # after that, one a month is kept
LABELS = {'evidence': 'Older evidence', 'records': 'Records not seen any more', 'snapshots': 'Assessments', 'findings': 'Settled findings',
          'reports': 'Reports', 'imports': 'Import entries', 'alerts': 'Alerts that are over', 'texts': 'Texts written with AI'}


def held():
    return ScopeSwitch.objects.filter(site_key=0, on_hold=True).values('organization_id')


def _evidence_limits(now):
    """(authorization ids, day) for every retention period in use."""
    periods = defaultdict(list)
    for pk, days in CollectionAuthorization.objects.values_list('pk', 'retention_days'):
        periods[days].append(pk)
    return [(ids, now - timedelta(days=days)) for days, ids in periods.items()]


def _evidence(now):
    shown = CryptoRecord.objects.exclude(current=None).values('current_id')
    for ids, day in _evidence_limits(now):
        yield Observation.objects.filter(authorization__in=ids, last_seen_at__lt=day).exclude(pk__in=shown).exclude(
            record__organization__in=held()), 'record__organization'


def _records(now):
    needed = FindingImpact.objects.filter(cleared_at=None).exclude(finding__status__in=Finding.CLOSED).values('record_id')
    for ids, day in _evidence_limits(now):
        yield CryptoRecord.objects.filter(current__authorization__in=ids, last_seen_at__lt=day).exclude(
            pk__in=needed).exclude(organization__in=held()), 'organization'


def _thinned(now, last_day):
    """Snapshots to delete: older than the limit, or not the last of their month once they are older than 90 days."""
    kept, gone = set(), []
    for pk, org, day in Snapshot.objects.filter(taken_at__lt=now - DAILY_SNAPSHOTS).exclude(organization__in=held()).order_by(
            '-taken_at', '-pk').values_list('pk', 'organization_id', 'taken_at'):
        month = (org, day.year, day.month)
        if day < last_day or month in kept:
            gone.append(pk)
        kept.add(month)
    return gone


def _snapshots(now, conf):
    gone = _thinned(now, now - timedelta(days=conf.keep_snapshots_days))
    for start in range(0, len(gone), 500):
        yield Snapshot.objects.filter(pk__in=gone[start:start + 500]), 'organization'


def _by_age(now, conf):
    day = {name: now - timedelta(days=getattr(conf, f'keep_{name}_days')) for name in ('findings', 'reports', 'imports')}
    waiting = (ImportRun.PREVIEW, ImportRun.QUEUED, ImportRun.RUNNING)
    yield 'findings', Finding.objects.filter(status__in=Finding.CLOSED, updated_at__lt=day['findings'])
    yield 'reports', CryptoReport.objects.filter(created_at__lt=day['reports']).exclude(
        pk__in=_shared_with(held().values_list('organization_id', flat=True))).exclude(
        status=CryptoReport.PUBLISHED, available_until__gte=timezone.localdate(now))
    yield 'texts', AIText.objects.filter(created_at__lt=day['reports'])
    yield 'imports', ImportRun.objects.filter(created_at__lt=day['imports']).exclude(status__in=waiting)
    yield 'alerts', Alert.objects.filter(status=Alert.ENDED, ended_at__lt=day['imports'])


def _shared_with(ids):
    """Reports across customers that hold figures of one of these customers."""
    ids = set(ids)
    return [pk for pk, inside in CryptoReport.objects.filter(organization=None).values_list('pk', 'organizations') if ids & set(inside)]


def _expired(now):
    """(kind, queryset, path to the customer)"""
    conf = CryptoSecuritySettings.get()
    for kind, found in (('evidence', _evidence(now)), ('records', _records(now)), ('snapshots', _snapshots(now, conf))):
        for rows, path in found:
            yield kind, rows, path
    for kind, rows in _by_age(now, conf):
        # Rows without a customer belong to no hold.
        yield kind, rows.exclude(organization__isnull=False, organization__in=held()), 'organization'


def preview(now=None):
    """[(customer name or '', {kind: number})]"""
    found = defaultdict(lambda: defaultdict(int))
    for kind, rows, path in _expired(now or timezone.now()):
        for name, count in rows.order_by().values_list(f'{path}__name').annotate(Count('pk')):
            found[name or ''][LABELS[kind]] += count
    return sorted((name, dict(kinds)) for name, kinds in found.items())


def _delete(rows):
    """In batches, so one run never holds the database for long."""
    done = 0
    while ids := list(rows.order_by('pk').values_list('pk', flat=True)[:BATCH]):
        with transaction.atomic():
            rows.model.objects.filter(pk__in=ids).delete()
        done += len(ids)
        if len(ids) < BATCH:
            break
    return done


def _log(description, data, organization=None):
    from audit.models import AuditLog
    AuditLog.log(user=None, action='delete', organization=organization,
                 object_type='crypto_security.Retention', description=description, extra_data=data)


def clean(now=None):
    now, done = now or timezone.now(), defaultdict(int)
    for kind, rows, _path in _expired(now):
        done[kind] += _delete(rows)
    SnapshotContent.objects.exclude(pk__in=Snapshot.objects.values('content_id')).delete()
    done = {kind: count for kind, count in done.items() if count}
    if done:
        _log('Expired cryptographic records were deleted', {'event': 'crypto_retention_run', 'deleted': done})
    return done


def run(now=None):
    now, conf = now or timezone.now(), CryptoSecuritySettings.get()
    if not conf.cleanup_enabled or (conf.cleaned_at and conf.cleaned_at > now - EVERY):
        return 0
    # Claimed first: a second scheduler doesn't repeat it.
    if not CryptoSecuritySettings.objects.filter(pk=conf.pk, cleaned_at=conf.cleaned_at).update(cleaned_at=now):
        return 0
    return sum(clean(now).values())


# --- one customer ------------------------------------------------------------------

# In this order: evidence protects the authorization it was collected with.
OWNED = (AIText, PeerState, CustomerRequest, CryptoException, MigrationPlan, Finding, CryptoRecord, Snapshot, SnapshotContent, CryptoReport,
         ReportSchedule, ReportTemplate, ImportRun, Alert, AlertSubscription, BusinessContext, ProfileChoice,
         CollectionAuthorization)


def owned(organization):
    """[(what, number)] of everything stored about a customer."""
    rows = [(model._meta.verbose_name.capitalize(), model.objects.filter(organization=organization).count()) for model in OWNED]
    return [(label, count) for label, count in rows if count]


def remove_customer(organization):
    """Deletes everything this module stored about the customer. The audit log, tickets, projects and quotes stay."""
    with transaction.atomic():
        row = ScopeSwitch.objects.select_for_update().filter(organization=organization, site_key=0).first()
        if row is not None and row.on_hold:
            raise ValidationError('This customer is on hold. Nothing may be deleted.')
        if row is not None and row.enabled:
            raise ValidationError('Switch the module off for this customer first.')
        shared = _shared_with([organization.pk])
        if set(shared) & set(_shared_with(held().values_list('organization_id', flat=True))):
            raise ValidationError('A report across customers also holds figures of a customer on hold. It may not be deleted, so neither may this.')
        gone = {model._meta.label: model.objects.filter(organization=organization).delete()[0] for model in OWNED}
        ScopeSwitch.objects.filter(organization=organization).delete()
        # A report across customers holds this customer's figures too.
        gone['across customers'] = CryptoReport.objects.filter(pk__in=shared).delete()[0]
    return {label: count for label, count in gone.items() if count}


def _refuse_delete(sender, instance, **kwargs):
    if held().filter(organization=instance).exists():
        raise ProtectedError(f"Customer '{instance.name}' is on hold in Cryptographic Security and cannot be deleted.", set())


def protect_held():
    pre_delete.connect(_refuse_delete, sender=Organization, dispatch_uid='crypto_security.keep_held')
