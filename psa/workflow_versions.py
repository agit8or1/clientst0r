"""Workflow rule version history (roadmap 91.2).

Every create and every change of a rule's definition stores an immutable
WorkflowRuleVersion (number 1, 2, ...). It is written from the WorkflowRule
post_save signal, so every path that saves a rule (the form, templates,
accepted suggestions, seed commands, the admin) is covered; the engine's own
bookkeeping saves (last fired, fire count, last error) are not changes and are
skipped. A save that leaves the definition as it was adds no version.

Who made the change: the rule form sets ``rule._version_user`` before saving;
other paths record no user. The form also writes an AuditLog entry.

Run records (WorkflowRuleRun.rule_version) and pending steps point at the
version that was current when they started.
"""
from __future__ import annotations

import logging

from django.db import IntegrityError, transaction

logger = logging.getLogger('psa.workflow_versions')

# Fields the engine writes on every firing: never a new version.
BOOKKEEPING_FIELDS = frozenset({'last_fired_at', 'fire_count', 'last_error', 'timer_last_slot', 'updated_at'})


def definition(rule) -> dict:
    """What a version stores: everything that decides what the rule does."""
    limit = getattr(rule, 'charge_auto_limit', None)
    return {
        'name': rule.name or '',
        'description': rule.description or '',
        'trigger': rule.trigger or '',
        'organization_id': rule.organization_id,
        'conditions': rule.conditions or {},
        'actions': rule.actions or [],
        'else_actions': rule.else_actions or [],
        'timer_config': getattr(rule, 'timer_config', None) or {},
        'fire_once_per_ticket': bool(rule.fire_once_per_ticket),
        'is_active': bool(rule.is_active),
        'sort_order': rule.sort_order or 0,
        'max_fires_per_hour': rule.max_fires_per_hour,
        'max_fires_per_ticket_per_hour': rule.max_fires_per_ticket_per_hour,
        'charge_auto_limit': str(limit) if limit is not None else None,
    }


def latest(rule):
    from .models import WorkflowRuleVersion
    return WorkflowRuleVersion.objects.filter(rule_id=rule.pk).order_by('-number').first()


def record(rule, user=None):
    """Store a new version when the definition differs from the latest one.
    Returns the current version (new or unchanged). Never raises."""
    from .models import WorkflowRuleVersion
    from .workflow_runs import fingerprint
    try:
        snap = definition(rule)
        for _ in range(3):  # two editors at once: the loser takes the next number
            last = latest(rule)
            if last is not None and last.definition == snap:
                return last
            try:
                with transaction.atomic():
                    return WorkflowRuleVersion.objects.create(
                        rule_id=rule.pk, number=(last.number + 1) if last else 1,
                        fingerprint=fingerprint(rule), definition=snap,
                        created_by=user if getattr(user, 'pk', None) else None)
            except IntegrityError:
                continue
    except Exception:
        logger.exception('workflow rule %s: could not record a version', getattr(rule, 'pk', None))
    return None


def current_id(rule):
    """The id of the rule's current version, recording one if the rule has
    none yet (a rule saved before versions existed)."""
    try:
        cached = getattr(rule, '_current_version_id', None)
        if cached:
            return cached
        v = latest(rule) or record(rule)
        if v is not None:
            rule._current_version_id = v.pk
            return v.pk
    except Exception:
        logger.exception('workflow rule %s: no current version', getattr(rule, 'pk', None))
    return None


def on_rule_saved(sender, instance, created, update_fields=None, **kwargs):
    """post_save receiver (connected in psa.signals)."""
    if kwargs.get('raw'):
        return
    if update_fields is not None and set(update_fields) <= BOOKKEEPING_FIELDS:
        return
    instance._current_version_id = None
    record(instance, getattr(instance, '_version_user', None))


def changes(older: dict, newer: dict):
    """[(field, before, after)] between two version definitions."""
    keys = list(dict.fromkeys(list(older or {}) + list(newer or {})))
    return [(k, (older or {}).get(k), (newer or {}).get(k)) for k in keys
            if (older or {}).get(k) != (newer or {}).get(k)]
