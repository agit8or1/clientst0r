"""Synthetic data for the HA failover test (roadmap 59.12). Disposable data only.

Run after scripts/upgrade_rehearsal/seed.py, inside the install under test:

    HA_STATE=/path/state.json HA_USERS=6 python manage.py shell -c "exec(open('scripts/ha/seed_ha.py').read())"

Adds HA_USERS superusers, each with its own confirmed TOTP device (a TOTP code
is accepted once per 30 s step per device, so every load worker signs in as its
own user), and makes three cheap local scheduler tasks due every minute so
both scheduler runners have work to compete for.
"""
import json
import os
from datetime import timedelta

from django.contrib.auth.models import User
from django.utils import timezone
from django_otp.plugins.otp_totp.models import TOTPDevice

from core.models import ScheduledTask

STATE = os.environ['HA_STATE']
count = int(os.environ.get('HA_USERS', '6'))
with open(STATE) as f:
    state = json.load(f)

state['ha_users'] = []
for i in range(1, count + 1):
    name = f'ha_user_{i}'
    user = User.objects.filter(username=name).first() or User.objects.create_superuser(
        name, f'{name}@example.invalid', state['password'])
    device = TOTPDevice.objects.filter(user=user).first() or TOTPDevice.objects.create(
        user=user, name='default', confirmed=True)
    state['ha_users'].append({'username': name, 'totp_key': device.key})

HA_TASKS = ['cleanup_stuck_scans', 'webhook_outbox', 'vault_rotation_tick']
ScheduledTask.get_or_create_defaults()
ScheduledTask.objects.exclude(task_type__in=HA_TASKS).update(enabled=False)
ScheduledTask.objects.filter(task_type__in=HA_TASKS).update(
    enabled=True, interval_minutes=1, last_status='success', last_error='', run_count=0,
    last_run_at=timezone.now() - timedelta(minutes=2), next_run_at=timezone.now() - timedelta(minutes=1))
state['ha_tasks'] = {t.task_type: t.get_task_type_display()
                     for t in ScheduledTask.objects.filter(task_type__in=HA_TASKS)}

with open(STATE, 'w') as f:
    json.dump(state, f, indent=2)
os.chmod(STATE, 0o600)
print(f"HA seed: {len(state['ha_users'])} users with TOTP, scheduler tasks {sorted(state['ha_tasks'])}")
