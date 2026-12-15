"""Triage actions on threats (119.14, spec 13.28-13.30).

    follow / bookmark      personal, toggled; threat_view_intel anywhere
    acknowledge /          for one customer: threat_manage_findings there;
    investigating /        for every customer (organization empty): that
    assign                 permission for every customer
    dismiss                threat_mark_not_affected (same scoping); a reason is
                           required; audited
    review (dismissal)     threat_mark_not_affected where the dismissal applies,
                           by someone other than the person who dismissed
    revoke (dismissal)     the dismisser or a reviewer; audited

A material change of a threat (a new revision, a change in exploitation, the
119.9 `material_change` hook) reopens every active acknowledgement and
dismissal of it: the row stays (history), `is_active` turns off and
`reopened_at` / `reopen_reason` say why, so the review appears again.
"""
from __future__ import annotations

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from . import access, audit

PERSONAL = ('follow', 'bookmark')
WORKFLOW = ('acknowledge', 'investigating', 'assign')
MANAGE_PERM = 'threat_manage_findings'
DISMISS_PERM = access.INTEL_NOT_AFFECTED_PERM
REOPENED_ACTIONS = ('acknowledge', 'dismiss', 'investigating')


def perm_for(action):
    if action in PERSONAL:
        return access.INTEL_VIEW_PERM
    if action == 'dismiss':
        return DISMISS_PERM
    if action in WORKFLOW:
        return MANAGE_PERM
    raise ValidationError('Unknown action.')


def may(user, action, org=None):
    """True when `user` may take `action` for `org` (None = every customer)."""
    perm = perm_for(action)
    if action in PERSONAL:
        return access.holds_anywhere(user, perm)
    if org is None:
        return access.can_manage_install(user, perm)
    return access.has_perm(user, org, perm)


def visible_q(org_ids):
    """Q on ThreatTriage: rows the viewer may see (install-wide ones and those
    at their customers)."""
    from django.db.models import Q
    if org_ids is None:
        return Q()
    return Q(organization__isnull=True) | Q(organization_id__in=org_ids)


def act(user, threat, action, *, org=None, reason='', assignee=None, request=None):
    """Record `action`; returns (row, created). Raises PermissionDenied or
    ValidationError."""
    from .models import ThreatTriage
    if not may(user, action, org):
        raise PermissionDenied('You may not do that here.')
    reason = (reason or '').strip()[:2000]
    if action in PERSONAL:
        existing = ThreatTriage.objects.filter(threat=threat, user=user, action=action, is_active=True)
        if existing.exists():
            existing.update(is_active=False, updated_at=timezone.now())
            return None, False
        return ThreatTriage.objects.create(threat=threat, user=user, action=action, organization=None,
                                           created_by=user, updated_by=user), True
    if action == 'dismiss' and not reason:
        raise ValidationError('A dismissal needs a reason.')
    if action == 'assign':
        if assignee is None:
            raise ValidationError('Choose a technician.')
        ok = (access.has_perm(assignee, org, access.INTEL_IMPACT_PERM) if org is not None
              else access.can_manage_install(assignee, access.INTEL_IMPACT_PERM))
        if not ok:
            raise ValidationError('That technician cannot see this customer.')
    with transaction.atomic():
        # One active row per action and scope: a new one supersedes the last.
        ThreatTriage.objects.filter(threat=threat, action=action, organization=org, is_active=True) \
            .update(is_active=False, updated_at=timezone.now())
        row = ThreatTriage.objects.create(threat=threat, user=user, action=action, organization=org,
                                          reason=reason, assigned_to=assignee if action == 'assign' else None,
                                          created_by=user, updated_by=user)
        audit.record(user, 'create', row, f'{threat.canonical_key}: {row.get_action_display()}'
                     + (f' for {org.name}' if org is not None else ' for every customer'),
                     event=f'threat_intel_triage_{action}', organization=org, request=request,
                     extra={'threat': threat.canonical_key, 'reason': reason[:300],
                            'assigned_to': getattr(assignee, 'pk', None)})
    return row, True


def may_review(user, row):
    return may(user, 'dismiss', row.organization)


def review(user, row, *, request=None):
    if row.action != 'dismiss' or not row.is_active:
        raise ValidationError('Only an active dismissal can be reviewed.')
    if not may_review(user, row):
        raise PermissionDenied('You may not review this dismissal.')
    if row.user_id == user.pk:
        raise ValidationError('A dismissal is reviewed by someone other than the person who dismissed it.')
    row.reviewed_by = user
    row.reviewed_at = timezone.now()
    row.updated_by = user
    row.save(update_fields=['reviewed_by', 'reviewed_at', 'updated_by', 'updated_at'])
    audit.record(user, 'update', row, f'{row.threat.canonical_key}: dismissal reviewed',
                 event='threat_intel_dismissal_reviewed', organization=row.organization, request=request)


def revoke(user, row, *, request=None):
    if not row.is_active or row.action not in ('dismiss', 'acknowledge', 'investigating', 'assign'):
        raise ValidationError('Nothing to withdraw.')
    if row.user_id != user.pk and not may(user, row.action, row.organization):
        raise PermissionDenied('You may not withdraw this.')
    row.is_active = False
    row.updated_by = user
    row.save(update_fields=['is_active', 'updated_by', 'updated_at'])
    audit.record(user, 'update', row, f'{row.threat.canonical_key}: {row.get_action_display()} withdrawn',
                 event='threat_intel_triage_withdrawn', organization=row.organization, request=request)


def reopen_for_threats(threat_ids, reason='The threat changed materially (new revision or exploitation status).'):
    """Reopen the review of every active acknowledgement and dismissal of
    `threat_ids`. Returns the number reopened. Audited per row."""
    from .models import ThreatTriage
    if not threat_ids:
        return 0
    now = timezone.now()
    rows = list(ThreatTriage.objects.filter(threat_id__in=list(threat_ids), action__in=REOPENED_ACTIONS,
                                            is_active=True, created_at__lt=now).select_related('threat'))
    for row in rows:
        row.is_active = False
        row.reopened_at = now
        row.reopen_reason = reason[:300]
        row.save(update_fields=['is_active', 'reopened_at', 'reopen_reason', 'updated_at'])
        audit.record(None, 'update', row, f'{row.threat.canonical_key}: {row.get_action_display()} reopened',
                     event='threat_intel_triage_reopened', organization=row.organization,
                     extra={'reason': reason[:300]})
    return len(rows)


def _on_material_change(threat_ids, source):
    reopen_for_threats(threat_ids)


def register():
    """Called from AppConfig.ready: reopen reviews on material change (119.9 hook)."""
    from .intel.store import on_material_change
    on_material_change(_on_material_change)
