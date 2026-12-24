"""Roadmap 91.2: version 1 for every workflow rule that exists before versions
did, so run records and the version history start from the current definition.
Small table (one row per rule); no ticket data is touched."""
import hashlib
import json

from django.db import migrations


def _fingerprint(rule):
    body = json.dumps({
        'trigger': rule.trigger, 'organization': rule.organization_id,
        'conditions': rule.conditions or {}, 'actions': rule.actions or [],
        'else_actions': rule.else_actions or [],
        'fire_once_per_ticket': bool(rule.fire_once_per_ticket),
    }, sort_keys=True, default=str)
    return hashlib.sha256(body.encode()).hexdigest()[:12]


def forwards(apps, schema_editor):
    WorkflowRule = apps.get_model('psa', 'WorkflowRule')
    WorkflowRuleVersion = apps.get_model('psa', 'WorkflowRuleVersion')
    have = set(WorkflowRuleVersion.objects.values_list('rule_id', flat=True))
    rows = []
    for rule in WorkflowRule.objects.exclude(pk__in=have).iterator():
        limit = rule.charge_auto_limit
        rows.append(WorkflowRuleVersion(
            rule_id=rule.pk, number=1, fingerprint=_fingerprint(rule), created_by_id=rule.created_by_id,
            definition={
                'name': rule.name or '', 'description': rule.description or '', 'trigger': rule.trigger or '',
                'organization_id': rule.organization_id, 'conditions': rule.conditions or {},
                'actions': rule.actions or [], 'else_actions': rule.else_actions or [],
                'timer_config': rule.timer_config or {}, 'fire_once_per_ticket': bool(rule.fire_once_per_ticket),
                'is_active': bool(rule.is_active), 'sort_order': rule.sort_order or 0,
                'max_fires_per_hour': rule.max_fires_per_hour,
                'max_fires_per_ticket_per_hour': rule.max_fires_per_ticket_per_hour,
                'charge_auto_limit': str(limit) if limit is not None else None,
            }))
    WorkflowRuleVersion.objects.bulk_create(rows, batch_size=200)


class Migration(migrations.Migration):

    dependencies = [
        ('psa', '0123_workflow_timers'),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
