"""119.12 Automatic reassessment and scheduled reconciliation (spec section 16).

Every change that can alter a customer's threat intelligence picture queues a
reassessment; the scheduler processes the queue in bounded batches. Nothing is
correlated during a page request (16.20): the "Correlate now" button, the
inventory refresh and every trigger below only add or refresh a queue row
(``models.ImpactReassessment``, one per customer plus one for threats).

Public API:

    request_customer(org, reason, *, threat_ids=None, now=None)
        Queue a (full, or limited to ``threat_ids``) re-correlation of one
        customer. Coalesces with the open row; idempotent.
    request_threats(threat_ids, reason, *, now=None)
        Queue the customers that may be affected by these threats (expanded by
        ``ti_impact.candidate_customer_ids`` when processed).
    process(write=print, *, max_customers=200, budget_seconds=240, now=None) -> dict
        The ``ti_correlate`` task: resolve pending advisory products (119.9),
        detect stale evidence and resolved remediation (16.15 / 16.17), expand
        threat requests, then correlate queued customers oldest first within
        the bounds; queue a score recalculation for each whose matches changed.
        Rows left over stay queued for the next run.
    reconcile(write=print, *, now=None, **bounds) -> dict
        The daily ``ti_reconcile`` task: queue every active customer (missed
        events, EPSS drift, documentation ageing), then ``process``.
    pending() -> dict   counts for status lines (queued customers, threats).

Triggers (spec 16.01-16.18):

| Event | How it is queued |
|---|---|
| advisory new / revised, exploitation known, a fix published (16.01-16.03, 16.05) | the 119.9 ingest's material-change hook -> ``request_threats`` |
| EPSS changes materially (16.04) | ``process``: threats whose data changed after a match was last correlated |
| customer onboarded (16.06) | a new organization -> ``request_customer`` |
| asset added, software installed / removed, firmware or update changes, integration synchronizes or disconnects (16.07-16.10, 16.14, 16.16) | the ``ti_inventory`` run that wrote changed observations for the customer; customers not inventoried yet: the daily reconciliation |
| external service documented, firewall observation, security control changes (16.11-16.13) | saves of external services, control assessments and control observations |
| evidence becomes stale (16.15) | ``process``: current matches whose observations or documentation passed their freshness |
| remediation ticket resolved (16.17) | saves of findings (the ticket lifecycle updates the finding) and ``process`` |
| technician records verification (16.18) | saves of inventory observations (verify), verification tasks and recorded match statuses |

Every trigger is a no-op while the module, "Threat intelligence",
"Customer impact assessment" or "Automatic reassessment" is off (the daily reconciliation catches up
when it is turned on). Idempotent: processing a customer twice yields the
same matches; a row is removed only if no newer trigger arrived meanwhile.
"""
from __future__ import annotations

import logging
import time

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from . import access

log = logging.getLogger(__name__)
SWITCH = 'intel_impact_enabled'
THREATS_KEY = 'threats'
MAX_THREAT_IDS = 2000
MAX_REASONS = 10
MAX_ATTEMPTS = 5


AUTO_SWITCH = 'intel_auto_reassess_enabled'


def enabled():
    """Automatic triggers queue only while "Customer impact assessment" and
    "Automatic reassessment" are on (fails closed)."""
    try:
        return access.intel_feature_enabled(SWITCH) and access.intel_feature_enabled(AUTO_SWITCH)
    except Exception:  # noqa: BLE001 - fails closed
        return False


def _merge_ids(current, new):
    """[] means every threat; a union capped at MAX_THREAT_IDS (overflow = every threat)."""
    if current == [] or new is None:
        return []
    ids = sorted(set(current or ()) | set(new))
    return [] if len(ids) > MAX_THREAT_IDS else ids


def _upsert(key, org_id, threat_ids, reason, now):
    from .models import ImpactReassessment
    with transaction.atomic():
        row = ImpactReassessment.objects.select_for_update().filter(key=key).first()
        if row is None:
            ImpactReassessment.objects.create(
                key=key, organization_id=org_id, threat_ids=[] if threat_ids is None else sorted(set(threat_ids)),
                reasons=[reason[:120]] if reason else [], requested_at=now)
            return True
        row.threat_ids = _merge_ids(row.threat_ids, threat_ids)
        if reason and reason[:120] not in row.reasons:
            row.reasons = (list(row.reasons) + [reason[:120]])[-MAX_REASONS:]
        row.requested_at = now
        row.save(update_fields=['threat_ids', 'reasons', 'requested_at'])
        return False


def request_customer(org, reason='', *, threat_ids=None, now=None, force=False):
    """Queue one customer (see the module docstring). Returns True when queued."""
    if not force and not enabled():
        return False
    org_id = getattr(org, 'pk', org)
    if not org_id:
        return False
    _upsert(f'customer:{org_id}', org_id, None if threat_ids is None else list(threat_ids), reason,
            now or timezone.now())
    return True


def request_threats(threat_ids, reason='', *, now=None, force=False):
    ids = [int(t) for t in (threat_ids or ()) if t]
    if not ids or (not force and not enabled()):
        return False
    _upsert(THREATS_KEY, None, ids, reason, now or timezone.now())
    return True


def on_material_change(threat_ids, source):
    """intel.store hook (registered in apps.ready): advisory arrived or changed."""
    try:
        request_threats(threat_ids, f'advisory changed ({getattr(source, "key", "") or "feed"})')
    except Exception:  # noqa: BLE001 - a queue failure never fails an ingest batch; reconcile catches up
        log.exception('could not queue threat intelligence reassessment')


def pending():
    from .models import ImpactReassessment
    rows = list(ImpactReassessment.objects.values_list('key', 'threat_ids'))
    return {'customers': sum(1 for k, _ in rows if k.startswith('customer:')),
            'threats': sum(len(t) for k, t in rows if k == THREATS_KEY)}


# --- detectors (one query each) -------------------------------------------------------------------------------------

def _stale_evidence_customers(now):
    """Customers with a current match that is not yet marked stale although its evidence aged out."""
    from .models import AdvisoryMatch
    obs = (AdvisoryMatch.objects.filter(is_current=True, inventory_observations__is_current=True,
                                        inventory_observations__fresh_until__lte=now)
           .exclude(evidence_state='stale').values_list('organization_id', flat=True).distinct())
    return set(obs)


def _changed_threat_customers():
    """(org id, threat id) whose threat data (EPSS, KEV, severity, fix) changed after the match was correlated."""
    from .models import AdvisoryMatch
    return set(AdvisoryMatch.objects.filter(is_current=True, threat__updated_at__gt=F('last_correlated_at'))
               .values_list('organization_id', 'threat_id').distinct())


def _resolved_finding_customers():
    """Customers whose finding raised from a match changed after the match was correlated (16.17)."""
    from .models import AdvisoryMatch
    return set(AdvisoryMatch.objects.filter(is_current=True, finding__isnull=False,
                                            finding__updated_at__gt=F('last_correlated_at'))
               .values_list('organization_id', flat=True).distinct())


# --- processing ----------------------------------------------------------------------------------------------------

def _expand_threats(now):
    from .models import ImpactReassessment
    from .ti_impact import candidate_customer_ids
    row = ImpactReassessment.objects.filter(key=THREATS_KEY).first()
    if row is None:
        return 0
    stamp = row.requested_at
    ids = row.threat_ids or []
    orgs = candidate_customer_ids(ids) if ids else None
    if orgs is None:   # every threat: every active customer, fully
        from core.models import Organization
        orgs = set(Organization.objects.filter(is_active=True).values_list('pk', flat=True))
        ids = None
    reason = (row.reasons or ['threats changed'])[-1]
    for org_id in sorted(orgs):
        _upsert(f'customer:{org_id}', org_id, ids, reason, now)
    ImpactReassessment.objects.filter(pk=row.pk, requested_at=stamp).delete()
    return len(orgs)


def process(write=print, *, max_customers=200, budget_seconds=240, now=None, **_options):
    """Run the queue (see the module docstring). Returns the summary dict."""
    from core.models import Organization

    from . import recalc
    from .intel.affected import resolve_pending
    from .models import ImpactReassessment
    from .ti_impact import correlate_customer
    now = now or timezone.now()
    started = time.monotonic()
    summary = {'resolved_products': 0, 'customers': 0, 'changed': 0, 'failed': 0, 'left': 0, 'expanded': 0}
    try:
        summary['resolved_products'] = resolve_pending(now=now)['resolved']
    except Exception:  # noqa: BLE001 - correlation still runs on what is resolved
        log.exception('advisory product resolution failed')
    for org_id in _stale_evidence_customers(now):
        _upsert(f'customer:{org_id}', org_id, None, 'evidence became stale', now)
    by_org = {}
    for org_id, tid in _changed_threat_customers():
        by_org.setdefault(org_id, set()).add(tid)
    for org_id, tids in by_org.items():
        _upsert(f'customer:{org_id}', org_id, tids, 'threat data changed (EPSS, exploitation, fix)', now)
    for org_id in _resolved_finding_customers():
        _upsert(f'customer:{org_id}', org_id, None, 'remediation finding changed', now)
    summary['expanded'] = _expand_threats(now)
    rows = list(ImpactReassessment.objects.filter(key__startswith='customer:', attempts__lt=MAX_ATTEMPTS)
                .order_by('requested_at', 'pk')[:max_customers])
    orgs = {o.pk: o for o in Organization.objects.filter(pk__in=[r.organization_id for r in rows])}
    for row in rows:
        if time.monotonic() - started > budget_seconds:
            break
        org = orgs.get(row.organization_id)
        if org is None or not org.is_active:
            ImpactReassessment.objects.filter(pk=row.pk).delete()
            continue
        try:
            res = correlate_customer(org, threat_ids=row.threat_ids or None, now=now)
        except Exception as exc:  # noqa: BLE001 - one customer never blocks the others
            log.exception('threat intelligence correlation failed for %s', org.pk)
            ImpactReassessment.objects.filter(pk=row.pk).update(attempts=row.attempts + 1,
                                                                last_error=f'{type(exc).__name__}: {exc}'[:500])
            summary['failed'] += 1
            continue
        summary['customers'] += 1
        if res['changed']:
            summary['changed'] += 1
            recalc.request(org, reason='threat intelligence matches changed', inline=False)
        ImpactReassessment.objects.filter(pk=row.pk, requested_at=row.requested_at).delete()
    summary['left'] = ImpactReassessment.objects.filter(key__startswith='customer:',
                                                        attempts__lt=MAX_ATTEMPTS).count()
    msg = (f'Customer impact correlation: {summary["customers"]} customer(s) correlated, {summary["changed"]} '
           f'changed (score recalculation queued), {summary["failed"]} failed, {summary["left"]} still queued; '
           f'{summary["resolved_products"]} advisory product(s) resolved in the catalog.')
    write(msg)
    summary['message'] = msg
    return summary


def reconcile(write=print, *, now=None, **bounds):
    """Daily reconciliation: queue every active customer, then process."""
    from core.models import Organization
    now = now or timezone.now()
    n = 0
    for org_id in Organization.objects.filter(is_active=True).values_list('pk', flat=True):
        _upsert(f'customer:{org_id}', org_id, None, 'daily reconciliation', now)
        n += 1
    write(f'Daily reconciliation: {n} customer(s) queued.')
    return process(write, now=now, **bounds)


def run_correlate(write, **options):
    """`ti_correlate` runner (jobs.TI_RUNNERS)."""
    return process(write)['message']


def run_reconcile(write, **options):
    """`ti_reconcile` runner (jobs.TI_RUNNERS)."""
    return reconcile(write)['message']


# --- signal receivers (connected in apps.ready) ------------------------------------------------------------------

def _org_of(instance):
    return getattr(instance, 'organization_id', None)


def _queue_after_commit(org_id, reason):
    if not org_id:
        return
    transaction.on_commit(lambda: request_customer(org_id, reason))


def on_record_saved(sender, instance, created=False, raw=False, **kwargs):
    if raw or not enabled():
        return
    reason = {
        'ExternalService': 'external service documented or changed',
        'ControlAssessment': 'security control changed',
        'Observation': 'control observation changed (firewall or integration)',
        'Finding': 'finding changed (remediation)',
        'InventoryObservation': 'inventory verified or changed by a technician',
        'VerificationTask': 'verification recorded',
    }.get(sender.__name__, 'record changed')
    _queue_after_commit(_org_of(instance), reason)


def on_organization_saved(sender, instance, created=False, raw=False, **kwargs):
    if raw or not created or not enabled():
        return
    _queue_after_commit(instance.pk, 'customer onboarded')


def connect():
    """Connect the receivers and the ingest hook (apps.ready)."""
    from django.db.models.signals import post_save

    from core.models import Organization

    from .intel.store import on_material_change as hook
    from .models import ControlAssessment, ExternalService, Finding, InventoryObservation, Observation, \
        VerificationTask
    hook(on_material_change)
    for model in (ExternalService, ControlAssessment, Observation, Finding, InventoryObservation, VerificationTask):
        post_save.connect(on_record_saved, sender=model, dispatch_uid=f'ti_reassess_{model.__name__}')
    post_save.connect(on_organization_saved, sender=Organization, dispatch_uid='ti_reassess_organization')

