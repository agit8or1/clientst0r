"""Skip check for the module's scheduled jobs (ARCHITECTURE section 6).

The jobs are registered with the core scheduler (core.models.ScheduledTask
TASK_TYPES, run_scheduler.COMMAND_TASKS, defaults). They run on every install
and do nothing while the module or the job's own switch is off, so turning
the module on needs no scheduler change.

    SCHEDULED_TASKS   task type -> (command, args, feature switch)
    job_allowed(switch) -> bool

Phase 119 (119.2) registers every threat intelligence task at once
(PROGRAM section 5): TI_TASKS, seeded disabled in the scheduler (an
administrator enables each once its owning id has shipped), and idle while
the module, "Threat intelligence" or the task's own switch is off. Each
command says why it skipped (AUDIT G15). The work itself is registered by
the owning id in TI_RUNNERS ("module:function"); until then the command
reports that no work is registered and exits cleanly.

    TI_TASKS          task type -> (command, args, switch, owning id)
    ti_job_state(task) -> (allowed, reason)
    run_ti_task(task, write, **options) -> str
"""
from importlib import import_module

from . import access

SCHEDULED_TASKS = {
    # 118.16: customers queued by a change (incremental; unchanged inputs are not stored again).
    'threat_exposure_recalc': ('threat_exposure_recalculate', [], 'automated_scoring_enabled'),
    # 118.16: daily pass over every customer with assessment data, so evidence ageing and
    # review dates are reflected even when nothing was edited.
    'threat_exposure_recalc_all': ('threat_exposure_recalculate', ['--all'], 'automated_scoring_enabled'),
    # 118.17 / 118.18: findings and snapshots (each command checks its switch).
    'threat_exposure_findings': ('threat_exposure_findings', [], 'automated_findings_enabled'),
    'threat_exposure_snapshots': ('threat_exposure_snapshots', [], 'snapshots_enabled'),
    # 118.26 OPTIONAL AI score adjustments (also needs psa_ai_enabled; checked by the command).
    'threat_exposure_ai_adjust': ('threat_exposure_ai_adjust', [], 'ai_assistance_enabled'),
    # 118.22: risk decision expiry and reminders (expiry runs whenever the module is on, so an
    # expired acceptance is never kept; reminders need "Risk acceptance"), assessment expiry.
    'threat_exposure_maintenance': ('threat_exposure_maintenance', [], 'risk_acceptance_enabled'),
    # 118.24: stored integration data -> observations, conflicts (needs "Integration adapters", off by default).
    'threat_exposure_adapters': ('threat_exposure_adapters', [], 'integration_adapters_enabled'),
    # 118.25: advisory correlation with stored inventory; queues recalculations.
    'threat_exposure_intel': ('threat_exposure_intel', [], 'threat_intel_enabled'),
}

# 119.2: Phase 119 threat intelligence tasks (core 0150; PROGRAM section 5).
TI_TASKS = {
    'ti_feeds_vuln': ('threat_intel_feeds', ['--kind', 'vuln'], 'intel_vuln_feeds_enabled', '119.6 / 119.7'),
    'ti_feeds_news': ('threat_intel_feeds', ['--kind', 'news'], 'intel_news_enabled', '119.8'),
    'ti_inventory': ('threat_intel_inventory', [], 'intel_impact_enabled', '119.5'),
    'ti_correlate': ('threat_intel_correlate', [], 'intel_impact_enabled', '119.10'),
    'ti_reconcile': ('threat_intel_correlate', ['--reconcile'], 'intel_impact_enabled', '119.12'),
    'ti_connectors': ('threat_intel_connectors', [], 'integration_adapters_enabled', '119.21'),
    'ti_alerts': ('threat_intel_alerts', [], 'notifications_enabled', '119.17'),
    'ti_briefings': ('threat_intel_briefings', [], 'intel_watchlists_enabled', '119.19'),
    'ti_retention': ('threat_intel_retention', [], 'threat_intel_enabled', '119.29'),
}
SCHEDULED_TASKS.update({task: (cmd, args, switch) for task, (cmd, args, switch, _owner) in TI_TASKS.items()})
# task -> "module:function(write, **options) -> str", added by the owning id (one line each).
TI_RUNNERS = {}
TI_RUNNERS['ti_inventory'] = 'threat_exposure.workflows.gaps:run_with_inventory'  # 119.5 runner, then 119.16 gaps
TI_RUNNERS['ti_feeds_vuln'] = 'threat_exposure.feeds.registry:run_vuln_feeds'  # 119.6 (also runs 119.7 sources)
TI_RUNNERS['ti_feeds_news'] = 'threat_exposure.feeds.rss:run_news'  # 119.8
TI_RUNNERS['ti_connectors'] = 'threat_exposure.connectors.schedule:run'  # 119.21
TI_RUNNERS['ti_correlate'] = 'threat_exposure.ti_reassess:run_correlate'  # 119.10 / 119.12
TI_RUNNERS['ti_reconcile'] = 'threat_exposure.ti_reassess:run_reconcile'  # 119.12
TI_RUNNERS['ti_alerts'] = 'threat_exposure.workflows.alerting:run_task'  # 119.17


def _run_bounded(task, fn, write):
    """119.29: within the configured job concurrency (ti_concurrency), then drop the cached dashboard
    results (ti_cache) because the job may have ingested or correlated intelligence."""
    from . import ti_cache, ti_concurrency
    try:
        return ti_concurrency.run_leased(task, fn, write)
    finally:
        ti_cache.bump(task)


def job_allowed(switch='automated_scoring_enabled'):
    """True while the module and the job's feature switch are on."""
    return access.feature_enabled(switch)


def ti_job_state(task):
    """(allowed, reason): the module, "Threat intelligence" and the task's
    switch (plus the Phase 118 switch it builds on) must be on."""
    _cmd, _args, switch, _owner = TI_TASKS[task]
    if not access.module_enabled():
        return False, 'skipped: Threat & Exposure Assessment is off; nothing to do.'
    if not access.feature_enabled(access.INTEL_SWITCH):
        return False, 'skipped: Threat intelligence is off; nothing to do.'
    if not access.intel_feature_enabled(switch):
        from .models.config import FEATURE_SWITCHES
        label = {f: lbl for f, lbl, _d in FEATURE_SWITCHES}.get(switch, switch)
        return False, f'skipped: "{label}" is off; nothing to do.'
    return True, ''


def run_ti_task(task, write, **options):
    """Run one Phase 119 task: idle (with the reason) while switched off,
    else the owning id's registered runner."""
    allowed, reason = ti_job_state(task)
    if not allowed:
        write(reason)
        return reason
    target = TI_RUNNERS.get(task)
    if not target:
        msg = f'idle: no work is registered for {task} yet (owned by {TI_TASKS[task][3]}); nothing was changed.'
        write(msg)
        return msg
    module, _, func = target.partition(':')
    result = _run_bounded(task, lambda: getattr(import_module(module), func)(write, **options), write)
    return result or ''
TI_RUNNERS['ti_briefings'] = 'threat_exposure.watchlists:run_briefings'  # 119.19
TI_RUNNERS['ti_retention'] = 'threat_exposure.ti_retention:run'  # 119.29
