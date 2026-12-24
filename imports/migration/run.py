"""Whole-MSP migration run (95.9).

One run lists every customer of one source (``list_customers`` on the source's
stager) and walks the selected ones through the existing one-customer flow:

    1. customers   each source customer is mapped to a Clientst0r customer (or
                   created on request) - before anything else is staged;
    2. dry run     every selected customer is staged and planned in its own
                   MigrationPlan; ONE report covers them all (nothing written);
    3. review      every plan is frozen (any problem blocks the whole run);
    4. apply       customers are applied one after another, each plan in the
                   dependency order of the one-customer flow (locations,
                   contacts, assets, contracts, tickets, comments, time);
    5. reconcile   one summary per customer.

Customer matching never merges by name alone. An existing customer is used
only when (a) the same source customer was imported before, (b) the tax id is
the same, (c) the website domain identifies exactly one customer, or (d) the
operator chose it explicitly. A similar name is shown as a suggestion that
the operator must confirm; an unmatched customer cannot be selected until it
is mapped (or "create" is chosen on a run that allows creating customers).

Every step is resumable: a customer whose plan is already staged / applied is
skipped, a failure in one customer is recorded on it and never stops the
others, and the apply of each plan resumes where it stopped.
"""
from __future__ import annotations

import logging
from types import SimpleNamespace

from django.db import transaction
from django.utils.text import slugify

from core.models import Organization

from . import planner
from .applier import apply_plan
from .canon import domain_of
from .redact import redact_text
from .sources import stager_for
from .undo import rollback_plan
from .verification import verify

logger = logging.getLogger('imports')

RUN_SOURCES = ('connectwise', 'autotask', 'halo', 'syncro', 'atera')


class RunError(Exception):
    pass


def _job_for(run, org):
    from imports.models import ImportJob
    return ImportJob.objects.create(
        source_type=run.source_type, source_url=run.source_url, source_api_key=run.source_api_key,
        target_organization=org, started_by=run.created_by, dry_run=True, use_fuzzy_matching=False,
        skip_duplicates=True, field_mappings=dict(run.settings or {}),
        import_contacts=True, import_locations=True, import_networks=True)


def _normalized(name):
    from imports.org_matcher import OrganizationMatcher
    return OrganizationMatcher().normalize_name(name)


# ---------------------------------------------------------------------------
# 1. customers
# ---------------------------------------------------------------------------

def discover(run, transport=None):
    """List the source's customers (read-only) and match each one by strong key.
    Re-running keeps selections and explicit mappings already made."""
    if run.source_type not in RUN_SOURCES:
        raise RunError(f'whole-MSP runs are not available for {run.source_type}')
    stub = SimpleNamespace(import_job=_unsaved_job(run), source_organization_id='', source_system=run.source_type)
    entries = stager_for(stub, transport).list_customers()
    from django.utils import timezone

    from imports.models import MigrationRunCustomer
    with transaction.atomic():
        for n, entry in enumerate(sorted(entries, key=lambda e: (e['name'].lower(), e['id']))):
            if not entry['id']:
                continue
            rc, _ = MigrationRunCustomer.objects.get_or_create(
                run=run, source_id=entry['id'], defaults={'source_name': entry['name'][:255]})
            rc.source_name, rc.source_keys, rc.position = entry['name'][:255], entry['keys'], n
            if rc.match_basis not in ('explicit', 'create'):
                match(run, rc)
            rc.save()
        run.status = 'discovered' if run.status == 'draft' else run.status
        run.discovered_at = timezone.now()
        run.save()
    return run


def _unsaved_job(run):
    from imports.models import ImportJob
    return ImportJob(source_type=run.source_type, source_url=run.source_url, source_api_key=run.source_api_key,
                     field_mappings=dict(run.settings or {}))


def match(run, rc):
    """Set target / basis / suggestion on ``rc`` from strong keys only."""
    rc.target_organization, rc.match_basis, rc.suggestion = None, 'unmatched', None
    org = _prior_import(run, rc)
    if org is not None:
        rc.target_organization, rc.match_basis = org, 'prior_import'
        return
    for key, basis in (('tax_id', 'tax_id'), ('website', 'website')):
        org = _unique_by_key(key, (rc.source_keys or {}).get(key))
        if org is not None:
            rc.target_organization, rc.match_basis = org, basis
            return
    rc.suggestion = _name_suggestion(rc.source_name)


def _prior_import(run, rc):
    from imports.models import MigrationPlan
    plan = (MigrationPlan.objects.filter(
        import_job__source_type=run.source_type, source_account=run.source_account,
        source_organization_id=rc.source_id, status__in=('applied', 'partially_applied'))
        .exclude(run_customer__run=run).select_related('import_job__target_organization')
        .order_by('-applied_at').first())
    return plan.import_job.target_organization if plan else None


def _unique_by_key(key, value):
    """The one customer whose tax id / website domain equals ``value``; None for none or several."""
    if not value:
        return None
    found = []
    qs = Organization.objects.exclude(**{'tax_id' if key == 'tax_id' else 'website': ''})
    for org in qs.only('id', 'tax_id', 'website'):
        if key == 'tax_id':
            mine = ''.join(ch for ch in org.tax_id.lower() if ch.isalnum())
        else:
            mine = domain_of(org.website)
        if mine == value:
            found.append(org)
    return found[0] if len(found) == 1 else None


def _name_suggestion(name):
    wanted = _normalized(name)
    if not wanted:
        return None
    for org in Organization.objects.filter(is_active=True).only('id', 'name'):
        if _normalized(org.name) == wanted:
            return org
    return None


def map_customer(rc, org=None, create=False):
    """The operator's explicit choice: an existing customer, or 'create'."""
    if org is not None:
        rc.target_organization, rc.match_basis = org, 'explicit'
    elif create and rc.run.create_missing_customers:
        rc.target_organization, rc.match_basis = None, 'create'
    else:
        raise RunError('choose a customer, or allow creating customers on this run')
    rc.selected = True
    rc.save()


def select(rc, selected=True):
    if selected and rc.match_basis == 'unmatched':
        raise RunError(f'"{rc.source_name}" needs a customer mapping before it can be selected '
                       '(a similar name alone is never enough)')
    rc.selected = selected
    rc.save(update_fields=['selected'])


def _new_organization(run, rc):
    name = rc.source_name or f'Customer {rc.source_id}'
    base, n = name[:240], 1
    while Organization.objects.filter(name__iexact=name).exists() or \
            Organization.objects.filter(slug=slugify(name)[:240]).exists():
        n += 1
        name = f'{base} ({n})'
    return Organization.objects.create(name=name, slug=slugify(name)[:240] or f'customer-{rc.source_id}')


# ---------------------------------------------------------------------------
# 2. dry run
# ---------------------------------------------------------------------------

def _selected(run):
    return list(run.customers.filter(selected=True).select_related('plan', 'target_organization')
                .order_by('position', 'id'))


def prepare_plans(run):
    """A MigrationPlan per selected customer (creating customers where chosen)."""
    from imports.models import MigrationPlan
    for rc in _selected(run):
        if rc.plan_id:
            continue
        if rc.match_basis == 'unmatched':
            raise RunError(f'"{rc.source_name}" is selected but not mapped to a customer')
        with transaction.atomic():
            if rc.match_basis == 'create' and rc.target_organization_id is None:
                rc.target_organization = _new_organization(run, rc)
            job = _job_for(run, rc.target_organization)
            rc.plan = MigrationPlan.objects.create(
                import_job=job, source_account=run.source_account, source_organization_id=rc.source_id,
                source_organization_name=rc.source_name[:255])
            rc.save()


def stage_all(run, transport=None, force=False):
    """Fetch and plan every selected customer that is not staged yet. A failure
    is recorded on that customer; the others continue. Returns {failed: [...]}"""
    prepare_plans(run)
    failed = []
    for rc in _selected(run):
        plan = rc.plan
        if plan.staged_at and plan.status != 'draft' and not force:
            continue
        try:
            stager_for(plan, transport).stage()
            planner.build_plan(plan)
            rc.error = ''
        except Exception as exc:  # noqa: BLE001 - recorded per customer
            rc.error = redact_text(f'{type(exc).__name__}: {exc}', [run.source_api_key])[:1000]
            failed.append(rc.source_name)
            logger.warning('Run %s: staging %s failed: %s', run.pk, rc.source_id, type(exc).__name__)
        rc.save(update_fields=['error'])
    run.status = 'staged'
    run.save(update_fields=['status'])
    return {'failed': failed}


def _report_row(rc):
    plan = rc.plan
    row = {'customer': rc.source_name, 'source_id': rc.source_id, 'basis': rc.get_match_basis_display(),
           'target': rc.target_organization.name if rc.target_organization_id else '(new customer)',
           'error': rc.error, 'status': plan.status if plan else 'not planned'}
    if plan is not None and plan.planned_at:
        summary = planner.summary(plan)
        row.update(totals=summary['totals'], unavailable=summary['unavailable_endpoints'],
                   kinds={r['kind']: {k: r[k] for k in ('create', 'update', 'unchanged', 'unavailable')}
                          for r in summary['rows']})
    return row


def dry_run_report(run):
    """One report for the whole run: per customer, what the plan would do; nothing is written."""
    rows, blockers = [], []
    for rc in _selected(run):
        rows.append(_report_row(rc))
        if rc.error or rc.plan is None or not rc.plan.planned_at:
            blockers.append(f'{rc.source_name}: {rc.error or "no plan yet"}')
    total = {k: sum((r.get('totals') or {}).get(k, 0) for r in rows) for k in ('create', 'update', 'unchanged')}
    return {'run': run.pk, 'source': run.source_type, 'customers': rows, 'totals': total,
            'blockers': blockers, 'skipped_unselected': run.customers.filter(selected=False).count()}


# ---------------------------------------------------------------------------
# 3-5. review, apply, reconcile
# ---------------------------------------------------------------------------

def freeze_all(run, user):
    report = dry_run_report(run)
    if report['blockers']:
        raise RunError('fix every customer before review: ' + '; '.join(report['blockers'][:5]))
    for rc in _selected(run):
        if rc.plan.status in ('planned', 'reviewed'):
            planner.freeze(rc.plan, user)
    run.status = 'reviewed'
    run.save(update_fields=['status'])


def apply_all(run, user):
    """Apply each reviewed plan, one customer after another. A customer that
    fails is recorded and skipped; running this again resumes the unfinished ones."""
    if run.status not in ('reviewed', 'applying', 'partially_applied'):
        raise RunError('review the run before applying it')
    run.status = 'applying'
    run.save(update_fields=['status'])
    for rc in _selected(run):
        plan = rc.plan
        if plan.status in ('applied', 'rolled_back'):
            continue
        try:
            apply_plan(plan, user)
            rc.error = ''
        except Exception as exc:  # noqa: BLE001 - recorded per customer
            rc.error = redact_text(f'{type(exc).__name__}: {exc}', [run.source_api_key])[:1000]
        rc.save(update_fields=['error'])
    return _settle(run)


def _settle(run):
    plans = [rc.plan for rc in _selected(run)]
    for plan in plans:
        plan.refresh_from_db()
    done = [p for p in plans if p.status == 'applied']
    run.status = ('applied' if plans and len(done) == len(plans)
                  else 'partially_applied' if any(p.status in ('applied', 'partially_applied') for p in plans)
                  else 'applying')
    run.save(update_fields=['status'])
    return run.status


def rollback_all(run, user):
    """Roll back every applied customer (each keeps its own report of records kept)."""
    out = {}
    for rc in _selected(run):
        if rc.plan.status in ('applied', 'partially_applied', 'applying'):
            out[rc.source_name] = rollback_plan(rc.plan, user)
    if all(rc.plan.status == 'rolled_back' for rc in _selected(run)):
        run.status = 'rolled_back'
        run.save(update_fields=['status'])
    return out


def reconciliation(run):
    """One summary per customer: what the source had, what was imported, what was not and why."""
    rows = []
    for rc in _selected(run):
        plan = rc.plan
        entry = {'customer': rc.source_name, 'target': rc.target_organization.name if rc.target_organization_id
                 else '', 'status': plan.status if plan else 'not planned', 'error': rc.error}
        if plan is not None and plan.status in ('applied', 'partially_applied', 'applying'):
            result = verify(plan)
            entry['verification'] = {'complete': result['complete'], 'totals': result['totals'],
                                     'not_imported': len(result['not_imported']),
                                     'types': {r['kind']: {k: r[k] for k in ('source', 'imported', 'failed',
                                                                              'unavailable', 'in_clientst0r')}
                                               for r in result['rows']}}
        rows.append(entry)
    return {'run': run.pk, 'status': run.status, 'customers': rows}
