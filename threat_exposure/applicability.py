"""Category-level not applicable: the one service every area page uses
(SCORING.md "Not applicable"; model ``CategoryApplicabilityDecision``).

Rules:

* Requesting needs ``threat_edit_assessments`` and a written justification.
  At most one pending or approved decision exists per customer and category.
* Approving or rejecting needs ``threat_approve_exceptions``, held by someone
  other than the requester. A superuser may approve a request they made
  (single-administrator installs have nobody else).
* Revoking an approved decision, or withdrawing a pending request, needs
  ``threat_edit_assessments`` or ``threat_approve_exceptions``. Revoking makes
  the category count again, which never lowers the score unchecked.
* Only approved decisions reach the engine (``engine_applicability``).
* Every step is audited (``threat_category_na_requested`` / ``_approved`` /
  ``_rejected`` / ``_revoked``); approving and revoking an approved decision
  queue a recalculation. Rows are never deleted.
"""
from __future__ import annotations

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from . import access, audit

EDIT_PERM = 'threat_edit_assessments'
APPROVE_PERM = 'threat_approve_exceptions'
DECISIONS = ('approve', 'reject', 'revoke')


def _model():
    from .models import CategoryApplicabilityDecision
    return CategoryApplicabilityDecision


def decisions(org, categories=None):
    """Every decision of the customer (history included), newest first per category."""
    qs = _model().objects.filter(organization=org).select_related('requested_by', 'decided_by')
    if categories is not None:
        qs = qs.filter(category__in=list(categories))
    return qs.order_by('category', '-created_at')


def open_decisions(org, categories=None):
    """{category: decision} for pending and approved decisions."""
    return {d.category: d for d in decisions(org, categories).filter(status__in=_model().OPEN_STATUSES)}


def active_categories(org, categories=None):
    """{category: decision} for approved decisions only."""
    return {d.category: d for d in decisions(org, categories).filter(status='approved')}


def request_na(user, org, category, justification, *, request=None):
    Decision = _model()
    if not access.has_perm(user, org, EDIT_PERM):
        raise PermissionDenied('Marking a category not applicable needs the "Edit assessments" permission.')
    row = Decision(organization=org, category=category, justification=(justification or '').strip(),
                   requested_by=user, created_by=user, updated_by=user)
    row.full_clean(exclude=['organization'])
    try:
        with transaction.atomic():
            if Decision.objects.select_for_update().filter(
                    organization=org, category=category, status__in=Decision.OPEN_STATUSES).exists():
                raise ValidationError('This category already has an open not-applicable request or decision.')
            row.save()
    except IntegrityError:
        raise ValidationError('This category already has an open not-applicable request or decision.')
    audit.record(user, 'create', row, f'Requested: {row}', event='threat_category_na_requested',
                 organization=org, request=request,
                 extra={'category': category, 'justification': row.justification[:500]})
    return row


def decide(user, row, decision, note='', *, request=None):
    """decision: approve | reject | revoke. Returns the updated row."""
    from . import recalc
    Decision = _model()
    org = row.organization
    if decision not in DECISIONS:
        raise ValidationError('Unknown decision.')
    if decision == 'revoke':
        if not (access.has_perm(user, org, APPROVE_PERM) or access.has_perm(user, org, EDIT_PERM)):
            raise PermissionDenied('Revoking needs the "Edit assessments" permission.')
        allowed_from = Decision.OPEN_STATUSES
        new_status = 'revoked'
    else:
        if not access.has_perm(user, org, APPROVE_PERM):
            raise PermissionDenied('Deciding needs the "Approve risk exceptions" permission.')
        if decision == 'approve' and row.requested_by_id == user.pk and not user.is_superuser:
            raise PermissionDenied('Someone other than the requester approves a not-applicable category.')
        allowed_from = ('pending',)
        new_status = 'approved' if decision == 'approve' else 'rejected'
    with transaction.atomic():
        row = Decision.objects.select_for_update().get(pk=row.pk)
        before = row.status
        if before not in allowed_from:
            raise ValidationError(f'A {row.get_status_display().lower()} decision cannot be changed that way.')
        row.status = new_status
        row.decided_by = user
        row.decided_at = timezone.now()
        row.decision_note = (note or '')[:500]
        row.updated_by = user
        row.save()
        audit.record(user, 'update', row, str(row), event=f'threat_category_na_{new_status}', organization=org,
                     request=request, changes={'status': {'from': before, 'to': new_status}},
                     extra={'category': row.category})
        if 'approved' in (before, new_status):
            recalc.request(org, 'category applicability changed', user)
    return row


def engine_applicability(org):
    """Approved decisions as ``scoring.CategoryApplicability`` inputs, sorted by category."""
    return tuple(d.to_engine() for d in _model().objects.filter(organization=org, status='approved')
                 .select_related('decided_by').order_by('category'))
