"""Scheduled work of Cryptographic Security (158). Each part is safe to repeat."""
from __future__ import annotations

import logging
from datetime import timedelta

from django.db.models import F, Q
from django.utils import timezone

from . import (
    alerts,
    collect,
    exceptions,
    findings,
    importing,
    policies,
    remediation,
    reports,
    retention,
    snapshots,
    sources,
    switches,
)
from .models import ScopeSwitch

log = logging.getLogger('crypto_security.jobs')
EVERY = timedelta(hours=24)
CUSTOMERS_PER_RUN = 20


def assess_due(now=None, limit=CUSTOMERS_PER_RUN):
    """Assess customers whose last run is a day old, the longest waiting first."""
    if not switches.feature_enabled('scheduled_assessments_enabled'):
        return 0
    now, done = now or timezone.now(), 0
    due = ScopeSwitch.objects.filter(Q(attempted_at=None) | Q(attempted_at__lte=now - EVERY), site_key=0, enabled=True,
                                     organization__is_active=True).select_related('organization')
    for row in due.order_by(F('attempted_at').asc(nulls_first=True), 'pk')[:limit]:
        ScopeSwitch.objects.filter(pk=row.pk).update(attempted_at=now)
        try:
            snapshots.assess(row.organization, now)
            remediation.automatic_ticket(row.organization)
            done += 1
        except findings.NotAllowed:
            break       # stopped while running
        except Exception:
            log.exception('Cryptographic assessment failed for customer %s', row.organization_id)
    return done


def run():
    """Exceptions end even during an emergency stop: a stop must not extend them."""
    if not switches.module_enabled():
        return 'off'
    ended = exceptions.end_due()
    policies.sync()
    if switches.suspended():
        return f'stopped; exceptions ended: {ended}'
    return (f'exceptions ended: {ended}, imports: {importing.run_queue()}, '
            f'collected: {collect.run_due()}, customers assessed: {assess_due()}, '
            f'reports made: {reports.run_schedules()}, alerts checked: {alerts.check_due()}, sent: {alerts.send_due()}, '
            f'official sources read: {sources.run_due()}, expired records deleted: {retention.run()}')
