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
}


def job_allowed(switch='automated_scoring_enabled'):
    """True while the module and the job's feature switch are on."""
    return access.feature_enabled(switch)
