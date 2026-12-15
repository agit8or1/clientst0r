"""Intelligence retention (119.29, spec 24.15 / 25.16): the `ti_retention`
task (`manage.py threat_intel_retention`, scheduler task `ti_retention`).

Prunes what only grows and is no longer needed, by the module settings
(ThreatExposureSettings `intel_*_retention_days`):

* finished intelligence fetch runs (IntelFetchRun, with their checkpoints);
  the newest KEEP_RUNS runs of every source are always kept, a running one
  (ok empty) is never touched;
* superseded advisory revisions (AdvisoryRevision with a newer revision of
  the same advisory); the newest revision of each advisory is always kept;
* news items (metadata only) published and fetched before the cut-off;
* finished import runs and their redacted row errors (staged upload files
  are removed by the existing import staging retention, not here).

Never pruned: advisories, threats, customer matches (current or not: they
carry manual statuses and dismissals), inventory observations, triage,
campaigns, tickets and audit records.

SQLite friendly: primary keys are selected in batches of BATCH rows and each
batch is deleted in its own short transaction, at most `max_batches`
batches per run, so a large backlog is worked off over several runs without
holding the write lock. `dry_run` only counts. Idempotent.
"""
from __future__ import annotations

from datetime import timedelta

from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from . import access

BATCH = 500
MAX_BATCHES = 200
KEEP_RUNS = 20
FINISHED_IMPORTS = ('succeeded', 'partial', 'failed')
SETTINGS = (
    ('fetch_runs', 'intel_fetch_run_retention_days', 'Fetch runs'),
    ('revisions', 'intel_revision_retention_days', 'Superseded advisory revisions'),
    ('news', 'intel_news_retention_days', 'News items'),
    ('import_runs', 'intel_import_run_retention_days', 'Import runs'),
)


def cutoffs(now=None, settings_obj=None):
    """{kind: cut-off datetime} from the module settings."""
    now = now or timezone.now()
    st = settings_obj or access.module_settings()
    return {kind: now - timedelta(days=int(getattr(st, field) or 0) or 3650) for kind, field, _l in SETTINGS}


def _fetch_runs(cutoff):
    """Finished runs before the cut-off that are not among the newest
    KEEP_RUNS of their source (one ranked subquery, whatever the number of
    sources)."""
    from django.db.models import F, Subquery, Window
    from django.db.models.functions import RowNumber

    from .models import IntelFetchRun
    ranked = IntelFetchRun.objects.annotate(rn=Window(RowNumber(), partition_by=[F('source_id')],
                                                      order_by=[F('started_at').desc(), F('pk').desc()]))
    older = ranked.filter(rn__gt=KEEP_RUNS).values('pk')
    return IntelFetchRun.objects.filter(started_at__lt=cutoff, ok__isnull=False, pk__in=Subquery(older))


def _revisions(cutoff):
    from .models import AdvisoryRevision
    newer = AdvisoryRevision.objects.filter(advisory=OuterRef('advisory')).filter(
        Q(at__gt=OuterRef('at')) | Q(at=OuterRef('at'), pk__gt=OuterRef('pk')))
    return AdvisoryRevision.objects.filter(at__lt=cutoff).filter(Exists(newer))


def _news(cutoff):
    from .models import NewsItem
    return NewsItem.objects.filter(fetched_at__lt=cutoff).filter(
        Q(published_at__lt=cutoff) | Q(published_at__isnull=True))


def _import_runs(cutoff):
    from .models import ImportRun
    return ImportRun.objects.filter(status__in=FINISHED_IMPORTS, created_at__lt=cutoff)


QUERIES = {'fetch_runs': _fetch_runs, 'revisions': _revisions, 'news': _news, 'import_runs': _import_runs}


def eligible(now=None):
    """{kind: rows the next runs would prune} (counts only; the health page)."""
    cuts = cutoffs(now)
    return {kind: QUERIES[kind](cuts[kind]).count() for kind, _f, _l in SETTINGS}


def _delete_batches(qs, budget, dry_run):
    """(deleted, batches used, more left)."""
    if dry_run:
        return qs.count(), 0, False
    deleted = used = 0
    model = qs.model
    while used < budget:
        pks = list(qs.order_by('pk').values_list('pk', flat=True)[:BATCH])
        if not pks:
            return deleted, used, False
        with transaction.atomic():
            model.objects.filter(pk__in=pks).delete()
        deleted += len(pks)
        used += 1
        if len(pks) < BATCH:
            return deleted, used, False
    return deleted, used, qs.exists()


def apply(now=None, *, dry_run=False, max_batches=MAX_BATCHES):
    """Prune every kind. Returns {kind: deleted (or eligible with dry_run)}
    plus 'more' (True when the batch budget ran out)."""
    cuts = cutoffs(now)
    out, budget, more = {}, max(1, int(max_batches)), False
    for kind, _field, _label in SETTINGS:
        n, used, left = _delete_batches(QUERIES[kind](cuts[kind]), budget, dry_run)
        out[kind] = n
        budget -= used
        more = more or left
        if budget <= 0 and not dry_run:
            more = more or any(QUERIES[k](cuts[k]).exists() for k, _f, _l in SETTINGS)
            break
    out['more'] = more
    return out


def run(write, *, dry_run=False, max_batches=MAX_BATCHES, **_options):
    """`ti_retention` runner (jobs.TI_RUNNERS)."""
    res = apply(dry_run=bool(dry_run), max_batches=max_batches or MAX_BATCHES)
    verb = 'would prune' if dry_run else 'pruned'
    parts = [f'{label.lower()} {res.get(kind, 0)}' for kind, _f, label in SETTINGS]
    msg = f'Intelligence retention: {verb} ' + ', '.join(parts) + '.'
    if res['more']:
        msg += ' More rows remain; the next run continues.'
    write(msg)
    return msg
