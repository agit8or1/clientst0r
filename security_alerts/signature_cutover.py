"""Roadmap 51.88 (SR-08 residual): dated cut-over to required signatures.

Vendor connections and SIEM endpoints made before signatures were required
keep accepting token-only posts. An administrator can set a "require
signatures from" date on each one: before that date unsigned posts are still
accepted (and the connection pages warn), from that date on they are refused.
Nothing changes for an existing install until a date is set.
"""
import logging

from django.db.models import F
from django.utils import timezone

logger = logging.getLogger('security_alerts.webhook')

AUDIT_EVENT = 'webhook_signature_cutover'


def signature_required(always, required_from, today=None):
    """True when posts must be signed: always, or on/after the cut-over date."""
    if always:
        return True
    if required_from is None:
        return False
    return (today or timezone.localdate()) >= required_from


def cutover_state(always, required_from, today=None):
    """'always' / 'enforced' (date reached) / 'scheduled' / 'none'."""
    if always:
        return 'always'
    if required_from is None:
        return 'none'
    return 'enforced' if signature_required(False, required_from, today) else 'scheduled'


def record_unsigned_refusal(obj, receiver):
    """Count and log an unsigned post refused by a signature requirement.
    The response to the sender stays generic."""
    type(obj).objects.filter(pk=obj.pk).update(
        unsigned_refused_count=F('unsigned_refused_count') + 1,
        unsigned_refused_at=timezone.now())
    logger.warning('Unsigned webhook post refused (%s)', receiver)


def audit_cutover_change(request, obj, old, new):
    """Audit a set, changed or cleared cut-over date (who and when)."""
    if old == new:
        return
    from audit.models import AuditLog
    from core.client_ip import get_client_ip
    if new is None:
        what = 'cleared'
        desc = f'Cleared the signature cut-over date for {obj.name} (was {old.isoformat()})'
    elif old is None:
        what = 'set'
        desc = f'Set signatures required from {new.isoformat()} for {obj.name}'
    else:
        what = 'changed'
        desc = f'Changed signatures required from {old.isoformat()} to {new.isoformat()} for {obj.name}'
    AuditLog.log(
        user=request.user,
        action=AUDIT_EVENT,
        organization=obj.organization,
        object_type=f'security_alerts.{type(obj).__name__}',
        object_id=obj.pk,
        object_repr=obj.name,
        description=desc,
        ip_address=get_client_ip(request) or None,
        path=request.path,
        extra_data={'event': AUDIT_EVENT, 'change': what,
                    'from': old.isoformat() if old else None,
                    'to': new.isoformat() if new else None},
    )
