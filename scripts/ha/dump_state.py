"""Lease and task rows after the HA failover test (roadmap 59.12), as JSON.

    HA_STATE=state.json HA_DB_OUT=db.json python manage.py shell -c "exec(open('scripts/ha/dump_state.py').read())"
"""
import json
import os

from core.models import ScheduledTask, SchedulerLease

with open(os.environ['HA_STATE']) as f:
    ha_tasks = json.load(f)['ha_tasks']


def _iso(v):
    return v.isoformat() if v else None


out = {
    'stale_run_minutes': ScheduledTask.STALE_RUN_MINUTES,
    'leases': [{'name': x.name, 'holder': x.holder, 'previous_holder': x.previous_holder,
                'takeovers': x.takeovers, 'taken_over_from': x.taken_over_from,
                'taken_over_at': _iso(x.taken_over_at), 'expires_at': _iso(x.expires_at)}
               for x in SchedulerLease.objects.all()],
    'tasks': {t.task_type: {'last_status': t.last_status, 'run_count': t.run_count,
                            'claimed_by': t.claimed_by, 'claim_renewed_at': _iso(t.claim_renewed_at),
                            'last_run_at': _iso(t.last_run_at), 'next_run_at': _iso(t.next_run_at)}
              for t in ScheduledTask.objects.filter(task_type__in=list(ha_tasks))},
}
with open(os.environ['HA_DB_OUT'], 'w') as f:
    json.dump(out, f, indent=2)
print(json.dumps(out, indent=2))
