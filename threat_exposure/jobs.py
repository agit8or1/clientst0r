"""Skip check for the module's scheduled jobs (ARCHITECTURE section 6).

The jobs are registered with the core scheduler (core.models.ScheduledTask
TASK_TYPES, run_scheduler.COMMAND_TASKS, defaults). They run on every install
and do nothing while the module or the job's own switch is off, so turning
the module on needs no scheduler change.

    SCHEDULED_TASKS   task type -> (command, args, feature switch)
    job_allowed(switch) -> bool
"""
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


def job_allowed(switch='automated_scoring_enabled'):
    """True while the module and the job's feature switch are on."""
    return access.feature_enabled(switch)
