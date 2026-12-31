"""State of the module for administrators (158). Counts, dates and names of settings only."""
from __future__ import annotations

from datetime import timedelta

from django.db.models import Count, Max, Q
from django.utils import timezone

from core.models import DeliveryOutbox, ScheduledTask

from . import policies, retention, sources
from .models import (
    FEATURE_SWITCHES,
    Alert,
    CollectionAuthorization,
    CryptoRecord,
    CryptoReport,
    CryptoSecuritySettings,
    Finding,
    ImportRun,
    Observation,
    ReportSchedule,
    ScopeSwitch,
    Snapshot,
    StandardVersion,
)

LATE = timedelta(minutes=30)
DAY = timedelta(days=1)


def _jobs(now):
    task = ScheduledTask.objects.filter(task_type='crypto_security_run').first()
    failed = ScopeSwitch.objects.filter(site_key=0, enabled=True, attempted_at__isnull=False).filter(
        Q(assessed_at=None) | Q(assessed_at__lt=timezone.now() - 2 * DAY)).count()
    waiting = DeliveryOutbox.objects.filter(kind__in=('crypto_alerts', 'crypto_report'))
    return {
        'Background work ran last': task.last_run_at if task else None,
        'Background work is late': 'Yes' if task is None or task.last_run_at is None or task.last_run_at < now - LATE else 'No',
        'Imports in the queue': ImportRun.objects.filter(status=ImportRun.QUEUED).count(),
        'Imports that failed in 30 days': ImportRun.objects.filter(status=ImportRun.FAILED, created_at__gte=now - 30 * DAY).count(),
        'Customers without an assessment in 2 days': failed,
        'Report schedules whose last run failed': ReportSchedule.objects.filter(active=True, last_result__startswith='Not made').count(),
        'Messages waiting': waiting.filter(status=DeliveryOutbox.STATUS_PENDING).count(),
        'Messages given up': waiting.filter(status=DeliveryOutbox.STATUS_DEAD).count()}


def _data(now):
    records = CryptoRecord.objects.filter(retired_at=None)
    seen = records.aggregate(newest=Max('last_seen_at'), expired=Count('pk', filter=Q(current__fresh_until__lte=now)), all=Count('pk'))
    return {
        'Customers switched on': ScopeSwitch.objects.filter(site_key=0, enabled=True).count(),
        'Current authorizations': CollectionAuthorization.objects.filter(
            status=CollectionAuthorization.APPROVED, effective_from__lte=now, expires_at__gt=now).count(),
        'Authorizations ending in 30 days': CollectionAuthorization.objects.filter(
            status=CollectionAuthorization.APPROVED, expires_at__gt=now, expires_at__lte=now + 30 * DAY).count(),
        'Newest evidence': seen['newest'], 'Records': seen['all'], 'Records with expired evidence': seen['expired'],
        'Observations': Observation.objects.count(), 'Findings': Finding.objects.count(), 'Assessments': Snapshot.objects.count(),
        'Last assessment': Snapshot.objects.aggregate(Max('taken_at'))['taken_at__max'],
        'Reports': CryptoReport.objects.count(), 'Open alerts': Alert.objects.filter(status=Alert.OPEN).count(),
        'Customers on hold': retention.held().count()}


def _policies(now):
    today, rows = timezone.localdate(now), {}
    for key, title in policies.usable():
        profile = policies.active(key)
        rows[title] = f'{profile.version}, not checked for a long time' if policies.stale(profile, today) else profile.version
    rows['Versions waiting for a decision'] = StandardVersion.objects.filter(status=StandardVersion.PROPOSED).count()
    rows['Official sources that changed'] = sources.waiting()
    return rows


def report(now=None):
    now, conf = now or timezone.now(), CryptoSecuritySettings.get()
    return {
        'Features': {'Emergency stop': 'Used' if conf.suspended_at else 'Not used', 'Cleaning up': 'On' if conf.cleanup_enabled else 'Off',
                     'Cleaned up last': conf.cleaned_at,
                     **{label: 'On' if getattr(conf, key) else 'Off' for key, label in FEATURE_SWITCHES}},
        'Work': _jobs(now), 'Data': _data(now), 'Policies': _policies(now)}
