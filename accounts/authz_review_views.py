"""Access Management -> Authorization review (117.2): accounts whose access
changed when inherited and implicit access was removed, what they had,
what they hold now, and confirmed, audited explicit grants
(accounts.authz_review). Superusers only."""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import authz_review as ar
from .models import AuthorizationRestore, RoleReviewItem, RoleTemplate

ACTIONS = ('restore', 'assign', 'reviewed', 'revert')


def _superuser(request):
    if not request.user.is_superuser:
        from .role_audit import record_denied
        record_denied(request, 'authorization_review')
        raise PermissionDenied('Superusers only.')


def _global_roles():
    return (RoleTemplate.objects.filter(organization__isnull=True, is_archived=False, rmm_tier='')
            .exclude(audience='customer').order_by('name'))


def _review_status(user_ids):
    out = {}
    for item in RoleReviewItem.objects.filter(user_id__in=user_ids, reason__in=list(ar.REVIEW_REASONS.values())):
        if out.get(item.user_id) != 'open':
            out[item.user_id] = item.status
    return out


@login_required
def authorization_review(request):
    _superuser(request)
    report = ar.impact_report()
    rows = report['accounts']
    status = _review_status([r['user_id'] for r in rows])
    for r in rows:
        r['review_status'] = status.get(r['user_id'], 'open')
    restores = AuthorizationRestore.objects.select_related('user', 'role_template', 'actor')[:100]
    return render(request, 'accounts/roles/authorization_review.html', {
        'rows': rows, 'summary': report['summary'], 'roles': _global_roles(), 'restores': restores,
        'categories': ar.CATEGORY_LABELS,
    })


@login_required
@require_POST
def authorization_review_action(request):
    """Every change is two steps: the first POST shows what will happen, the
    second (confirm=1) does it."""
    _superuser(request)
    action = request.POST.get('action')
    if action not in ACTIONS:
        raise PermissionDenied('Unknown action.')
    if action == 'revert':
        row = get_object_or_404(AuthorizationRestore, pk=request.POST.get('restore') or 0)
        target, role, impact = row.user, row.role_template, None
    else:
        row = None
        target = get_object_or_404(User, pk=request.POST.get('user') or 0)
        role = None
        if action == 'assign':
            role = get_object_or_404(_global_roles(), pk=request.POST.get('role') or 0)
        rows = ar.affected_accounts([target.pk])
        impact = rows[0] if rows else None
        if impact is None and action != 'reviewed':
            messages.info(request, f'{target.get_username()} is not affected.')
            return redirect('accounts:authorization_review')
    limit = request.POST.get('limit_to_memberships') == '1'

    if request.POST.get('confirm') != '1':
        preview = {}
        if action == 'restore' and impact is not None:
            preview['permissions'] = ar.legacy_union_keys(target)
        if action == 'assign':
            preview['permissions'] = sorted(k for k, v in role.permission_values().items() if v)
        return render(request, 'accounts/roles/authorization_review_confirm.html', {
            'action': action, 'target': target, 'role': role, 'impact': impact, 'restore': row,
            'limit_to_memberships': limit, 'preview': preview,
        })

    try:
        if action == 'restore':
            done = ar.restore_previous(target, request.user, request=request)
            messages.success(request, f'Restored the previous reach of {target.get_username()} through the '
                                      f'access group "{done.role_template.name}".')
        elif action == 'assign':
            ar.assign_global_role(target, role, request.user, limit_to_memberships=limit, request=request)
            messages.success(request, f'{target.get_username()} now has the global role "{role.name}".')
        elif action == 'revert':
            ar.revert(row, request.user, request=request)
            messages.success(request, f'Reverted the restore for {target.get_username()}.')
        else:
            n = RoleReviewItem.objects.filter(user=target, status='open',
                                              reason__in=list(ar.REVIEW_REASONS.values())).update(
                status=RoleReviewItem.RESOLVED, resolved_by=request.user, resolved_at=timezone.now())
            if not n:
                RoleReviewItem.objects.create(reason=ar.REVIEW_REASONS[impact['category']] if impact else 'other',
                                              user=target, status=RoleReviewItem.RESOLVED,
                                              resolved_by=request.user, resolved_at=timezone.now(),
                                              source='authorization_review',
                                              detail='Reviewed: the new access was accepted.')
            from .role_audit import record
            record('authz.reviewed', target_type='user', target_id=target.pk, target_repr=target.get_username(),
                   request=request, after={'accepted': True})
            messages.success(request, f'Marked {target.get_username()} as reviewed; their access is unchanged.')
    except ar.RestoreError as exc:
        messages.error(request, str(exc))
    return redirect('accounts:authorization_review')


def open_review_count():
    return RoleReviewItem.objects.filter(status='open', reason__in=list(ar.REVIEW_REASONS.values())).filter(
        Q(user__is_active=True)).count()
