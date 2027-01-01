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


# Looked up when they run, one after the other.
PARTS = (
    ('imports', lambda: importing.run_queue()), ('collected', lambda: collect.run_due()),
    ('customers assessed', lambda: assess_due()), ('reports made', lambda: reports.run_schedules()),
    ('alerts checked', lambda: alerts.check_due()), ('sent', lambda: alerts.send_due()),
    ('official sources read', lambda: sources.run_due()), ('expired records deleted', lambda: retention.run()),
)


def run():
    """Exceptions end even during an emergency stop: a stop must not extend them.
    The stop is read again before each part, so it also ends a run on its way."""
    if not switches.module_enabled():
        return 'off'
    ended = exceptions.end_due()
    policies.sync()
    done = [f'exceptions ended: {ended}']
    for label, part in PARTS:
        if switches.suspended():
            return f'stopped; {", ".join(done)}'
        done.append(f'{label}: {part()}')
    return ', '.join(done)
