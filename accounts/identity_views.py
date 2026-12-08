"""Identity lifecycle pages (roadmap 111.2-111.4).

Every check is server side; see accounts.offboarding, accounts.access_reviews
and accounts.break_glass for the rules. Refusals answer 403 (no permission)
or 404 (a review of a customer outside the reviewer's reach).
"""
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import access_reviews, break_glass, offboarding

User = get_user_model()


def _forbid(request, reason, perm='identity_lifecycle'):
    from .role_audit import record_denied
    record_denied(request, perm)
    return HttpResponseForbidden(reason)


def _fresh_auth(request):
    """'' when the administrator confirmed their password recently (or just
    now with this POST), else the error to show."""
    from tech_access.protected import has_fresh_auth, reauthenticate
    password = request.POST.get('password', '')
    if password:
        err = reauthenticate(request, password, request.POST.get('otp', ''))
        if err:
            return err
    if not has_fresh_auth(request):
        return 'Confirm your password (and authenticator code) to continue.'
    return ''


# --- offboarding (111.3) ---------------------------------------------------------

@login_required
def offboard(request, user_id):
    if not request.user.is_superuser:
        return _forbid(request, 'Only a superuser can offboard a technician.')
    target = get_object_or_404(User, pk=user_id)
    reason = offboarding.refusal(request.user, target)
    from psa.visibility import msp_staff_q
    candidates = (User.objects.filter(is_active=True).filter(msp_staff_q()).exclude(pk=target.pk)
                  .distinct().order_by('username'))
    if request.method == 'POST':
        if reason:
            messages.error(request, reason)
            return redirect('accounts:offboard', user_id=target.pk)
        err = _fresh_auth(request)
        if err:
            messages.error(request, err)
            return redirect('accounts:offboard', user_id=target.pk)
        if request.POST.get('confirm') != target.get_username():
            messages.error(request, 'Type the username to confirm.')
            return redirect('accounts:offboard', user_id=target.pk)
        new_owner = None
        owner_id = request.POST.get('reassign_to', '')
        if owner_id:
            new_owner = User.objects.filter(pk=owner_id if owner_id.isdigit() else 0).first()
            if new_owner is None:
                messages.error(request, 'Unknown technician.')
                return redirect('accounts:offboard', user_id=target.pk)
        problem = offboarding.reassign_refusal(target, new_owner)
        if problem:
            messages.error(request, problem)
            return redirect('accounts:offboard', user_id=target.pk)
        rec = offboarding.offboard(request.user, target, new_owner=new_owner,
                                   reason=request.POST.get('reason', ''), request=request)
        messages.success(request, f'{target.get_username()} was offboarded.')
        return redirect('accounts:offboarding_record', pk=rec.pk)
    return render(request, 'accounts/identity/offboard.html', {
        'target': target, 'refusal': reason, 'preview': None if reason else offboarding.preview(target),
        'candidates': candidates, 'records': target.offboarding_records.all()[:5],
    })


@login_required
def offboarding_record(request, pk):
    if not request.user.is_superuser:
        return _forbid(request, 'Only a superuser can view offboarding records.')
    from .models import OffboardingRecord
    rec = get_object_or_404(OffboardingRecord.objects.select_related('performed_by', 'reassigned_to'), pk=pk)
    return render(request, 'accounts/identity/offboarding_record.html', {
        'rec': rec, 'tasks': rec.rotation_tasks.select_related('password', 'organization'),
    })


@login_required
def rotation_queue(request):
    from psa.visibility import is_msp_staff
    from .permission_utils import user_has_perm_any_org
    if not (is_msp_staff(request.user) and user_has_perm_any_org(request.user, 'vault_edit')):
        return _forbid(request, 'The rotation queue needs vault_edit.', 'vault_edit')
    qs = offboarding.rotation_queue_for(request.user)
    show = request.GET.get('show', 'open')
    if show != 'all':
        qs = qs.filter(status='open')
    return render(request, 'accounts/identity/rotation_queue.html', {'tasks': qs[:500], 'show': show})


@login_required
@require_POST
def rotation_resolve(request, pk):
    task = offboarding.rotation_queue_for(request.user).filter(pk=pk).first()
    if task is None:  # unknown, or at a customer outside the user's vault_edit reach
        raise Http404
    err = offboarding.resolve_rotation(request.user, task, request.POST.get('status', ''),
                                       request.POST.get('note', ''), request=request)
    if err:
        messages.error(request, err)
    else:
        messages.success(request, 'Rotation task updated.')
    return redirect('accounts:rotation_queue')


# --- break-glass (111.4) ----------------------------------------------------------

@login_required
@require_POST
def break_glass_set(request, user_id):
    target = get_object_or_404(User, pk=user_id)
    value = request.POST.get('value') == '1'
    reason = break_glass.set_flag_refusal(request.user, target, value)
    if reason:
        return _forbid(request, reason)
    err = _fresh_auth(request)
    if err:
        messages.error(request, err)
        return redirect('accounts:user_detail', user_id=target.pk)
    break_glass.set_flag(request.user, target, value, request=request)
    messages.success(request, f'{target.get_username()} is {"now" if value else "no longer"} a break-glass account.')
    return redirect('accounts:user_detail', user_id=target.pk)


@login_required
def break_glass_list(request):
    if not request.user.is_superuser:
        return _forbid(request, 'Only a superuser can review break-glass uses.')
    from .models import BreakGlassUse, UserProfile
    return render(request, 'accounts/identity/break_glass.html', {
        'accounts': UserProfile.objects.filter(is_break_glass=True).select_related('user', 'break_glass_set_by'),
        'uses': BreakGlassUse.objects.select_related('acknowledged_by')[:200],
    })


@login_required
@require_POST
def break_glass_acknowledge(request, pk):
    from .models import BreakGlassUse
    use = get_object_or_404(BreakGlassUse, pk=pk)
    reason = break_glass.acknowledge_refusal(request.user, use)
    if reason:
        return _forbid(request, reason)
    break_glass.acknowledge(request.user, use, request.POST.get('note', ''), request=request)
    messages.success(request, 'Acknowledged.')
    return redirect('accounts:break_glass')


# --- access reviews (111.2) --------------------------------------------------------

def _review_or_404(request, pk):
    from .models import AccessReview
    review = get_object_or_404(AccessReview.objects.select_related('organization'), pk=pk)
    if not access_reviews.can_review(request.user, review.organization):
        raise Http404
    return review


@login_required
def access_review_list(request):
    if not access_reviews.can_review(request.user):
        return _forbid(request, 'Access reviews need the roles_manage permission across every customer.',
                       'roles_manage')
    from core.models import Organization
    from .models import AccessReview, AccessReviewSchedule
    orgs = [o for o in Organization.objects.filter(is_active=True).order_by('name')
            if access_reviews.can_review(request.user, o)]
    schedules = {s.organization_id: s for s in AccessReviewSchedule.objects.filter(
        organization__in=orgs).select_related('reviewer')}
    open_reviews = {r.organization_id: r for r in AccessReview.objects.filter(status='open', organization__in=orgs)}
    last = {}
    for r in AccessReview.objects.filter(status='completed', organization__in=orgs).order_by('completed_at'):
        last[r.organization_id] = r
    rows = [{'org': o, 'schedule': schedules.get(o.pk), 'open': open_reviews.get(o.pk), 'last': last.get(o.pk)}
            for o in orgs]
    from psa.visibility import msp_staff_q
    reviewers = User.objects.filter(is_active=True).filter(msp_staff_q()).distinct().order_by('username')
    return render(request, 'accounts/identity/access_review_list.html', {
        'rows': rows, 'reviewers': reviewers, 'active_page': 'access_reviews',
    })


def _org_for_review(request, org_id):
    from core.models import Organization
    org = get_object_or_404(Organization, pk=org_id, is_active=True)
    if not access_reviews.can_review(request.user, org):
        raise Http404
    return org


@login_required
@require_POST
def access_review_open(request, org_id):
    if not access_reviews.can_review(request.user):
        return _forbid(request, 'Access reviews need roles_manage across every customer.', 'roles_manage')
    org = _org_for_review(request, org_id)
    review, created = access_reviews.open_review(org, by=request.user)
    if created:
        messages.success(request, f'Access review opened for {org.name}.')
    return redirect('accounts:access_review_detail', pk=review.pk)


@login_required
@require_POST
def access_review_schedule(request, org_id):
    if not access_reviews.can_review(request.user):
        return _forbid(request, 'Access reviews need roles_manage across every customer.', 'roles_manage')
    org = _org_for_review(request, org_id)
    reviewer = None
    rid = request.POST.get('reviewer', '')
    if rid:
        reviewer = User.objects.filter(pk=rid if rid.isdigit() else 0).first()
        if reviewer is None:
            messages.error(request, 'Unknown reviewer.')
            return redirect('accounts:access_review_list')
    err = access_reviews.save_schedule(request.user, org, enabled=request.POST.get('enabled') == '1',
                                       interval_days=request.POST.get('interval_days'),
                                       due_days=request.POST.get('due_days'), reviewer=reviewer)
    if err:
        messages.error(request, err)
    else:
        messages.success(request, f'Review schedule saved for {org.name}.')
    return redirect('accounts:access_review_list')


@login_required
def access_review_detail(request, pk):
    if not access_reviews.can_review(request.user):
        return _forbid(request, 'Access reviews need roles_manage across every customer.', 'roles_manage')
    review = _review_or_404(request, pk)
    items = review.items.select_related('decided_by')
    return render(request, 'accounts/identity/access_review_detail.html', {
        'review': review, 'items': items, 'pending': items.filter(decision='pending').count(),
        'active_page': 'access_reviews',
    })


@login_required
@require_POST
def access_review_decide(request, pk, item_pk):
    if not access_reviews.can_review(request.user):
        return _forbid(request, 'Access reviews need roles_manage across every customer.', 'roles_manage')
    review = _review_or_404(request, pk)
    item = get_object_or_404(review.items, pk=item_pk)
    err = access_reviews.decide(request.user, item, request.POST.get('decision', ''),
                                request.POST.get('note', ''), request=request)
    if err:
        messages.error(request, f'{item.username}: {err}')
    return redirect('accounts:access_review_detail', pk=review.pk)


@login_required
@require_POST
def access_review_complete(request, pk):
    if not access_reviews.can_review(request.user):
        return _forbid(request, 'Access reviews need roles_manage across every customer.', 'roles_manage')
    review = _review_or_404(request, pk)
    err = access_reviews.complete(request.user, review, request.POST.get('attestation', ''), request=request)
    if err:
        messages.error(request, err)
    else:
        messages.success(request, 'Access review completed and attested.')
    return redirect('accounts:access_review_detail', pk=review.pk)
