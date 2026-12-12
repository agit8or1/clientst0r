"""AI score adjustment: effective mode and decisions (OPTIONAL AI, owner
direction 2026-12-11, section 4).

The AI call that proposes an adjustment and its UI are 118.26. This module
holds the parts every caller shares: the effective mode for a customer
(install setting, per-customer override, `psa_ai_enabled` and the module's AI
assistance switch) and the audited accept / reject / revert decisions, which
need `threat_approve_ai_adjustments` at the customer. The engine (118.3)
enforces the bounds; a decision only changes the engine input `decision`.
"""
from __future__ import annotations

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from . import access, audit
from .scoring import constants as C

APPROVE_PERM = 'threat_approve_ai_adjustments'

# action -> (allowed current statuses, new decision, new status)
_TRANSITIONS = {
    'accept': ({'proposed'}, C.ADJ_ACCEPTED, 'accepted'),
    'reject': ({'proposed'}, C.ADJ_REJECTED, 'rejected'),
    'revert': ({'accepted', 'auto_applied'}, C.ADJ_REVERTED, 'reverted'),
}


def effective_ai_adjustment(organization):
    """(mode, max_points) for a customer. Off unless AI is available and the
    module's AI assistance switch is on; a customer override wins over the
    install setting."""
    st = access.module_settings()
    max_points = int(st.ai_adjustment_max_points)
    if not access.feature_enabled('ai_assistance_enabled'):
        return C.AI_ADJUST_OFF, max_points
    mode = st.ai_adjustment_mode or C.AI_ADJUST_OFF
    from .models import CustomerThreatSettings
    override = CustomerThreatSettings.objects.filter(organization=organization).first()
    if override is not None:
        if override.ai_adjustment_mode:
            mode = override.ai_adjustment_mode
        if override.ai_adjustment_max_points is not None:
            max_points = int(override.ai_adjustment_max_points)
    return mode, max_points


def decide(user, adjustment, action, request=None, note=''):
    """Accept, reject or revert an adjustment; audited. The score result is
    recomputed by the caller (or the background recalculation)."""
    if action not in _TRANSITIONS:
        raise ValidationError(f'Unknown decision {action!r}.')
    if not access.has_perm(user, adjustment.organization, APPROVE_PERM):
        raise PermissionDenied('Deciding on AI score adjustments needs the "Approve AI score adjustments" '
                               'permission.')
    allowed, decision, status = _TRANSITIONS[action]
    with transaction.atomic():
        adj = type(adjustment).objects.select_for_update().get(pk=adjustment.pk)
        if adj.status not in allowed:
            raise ValidationError(f'A {adj.get_status_display().lower()} adjustment cannot be {status}.')
        before = {'decision': adj.decision, 'status': adj.status}
        adj.decision = decision
        adj.status = status
        adj.decided_by = user
        adj.decided_at = timezone.now()
        adj.updated_by = user
        adj.save()
        audit.record(user, 'update', adj, f'AI score adjustment {status}', event=f'threat_ai_adjustment_{action}',
                     request=request, changes=audit.diff(before, {'decision': adj.decision, 'status': adj.status}),
                     extra={'points': adj.points, 'engine_score': adj.engine_score,
                            'final_score': adj.final_score, 'note': (note or '')[:500]})
    return adj
