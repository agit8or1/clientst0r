"""A scheduler runner that is killed in the middle of a task (roadmap 59.12 failover test).

    python manage.py shell -c "exec(open('scripts/ha/stuck_runner.py').read())"

Runs the real `run_scheduler` command (lease, heartbeat, task claim) with one
change: the first task it runs never returns, as if the work hung or the host
lost power during it. The test then kills this process with SIGKILL and checks
that the other host's runner stands by while the lease is renewed, takes over
only after it expires, and (59.17) hands the claimed task over once the killed
runner's lease expired and its claim was not renewed, never while it was alive.
Prints `STUCK-IN <task_type>` once a task is claimed. Exits at once (printing
the standby line) when another runner holds the lease; the caller retries.
CI only: never run against a real install.
"""
import sys
import time
from unittest.mock import patch

from django.core.management import call_command

from core.management.commands import run_scheduler


def _hang(self, task):
    print(f'STUCK-IN {task.task_type}', flush=True)
    while True:
        time.sleep(60)


with patch.object(run_scheduler.Command, 'run_task', _hang):
    call_command('run_scheduler', stdout=sys.stdout)
