"""
Resourcing views — Phase 2.1.

* /resourcing/me/                         — three-card profile (skills, certs, hours)
* /resourcing/{skill,cert,hours}/...      — 9 simple CRUD views
* /resourcing/roster/                     — staff/superuser-only tech roster

Permission rule for the CRUD views: a user may manage only their own rows,
EXCEPT superusers and MSP technicians holding resourcing_view_team (the
roster permission), who can manage anyone's by passing ?user=<id> (or
POSTing user=<id>). The Django admin-site flag alone grants nothing here
(117.44). The check is centralized in `_resolve_target_user`.
"""
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from core.tenancy import get_scoped_object_or_404, scope_to_request
from django.urls import reverse
from django.utils import timezone

from accounts.permission_utils import require_perm_any_org, user_has_perm
from .forms import (
    BillableTargetForm, HolidayForm, LeaveRequestForm, TechCostRateForm,
    UserCertificationForm, UserSkillForm, WorkingHoursForm,
)
from .models import (
    BillableTarget, Holiday, LeaveRequest, TechCostRate,
    UserCertification, UserSkill, WorkingHours,
)
from core.client_ip import get_client_ip

User = get_user_model()


# ---------------------------------------------------------------------------
# Permission helpers
# ---------------------------------------------------------------------------

def _resolve_target_user(request, instance=None):
    """
    Return (user, can_edit). For new rows, the target is determined from
    `?user=<id>` (only honoured for superuser/staff) or falls back to
    request.user. For existing rows, the target is always the row's owner.

    `can_edit` is True if the requester is the owner OR may manage the team
    (_can_manage_team).
    """
    if instance is not None:
        target = instance.user
    else:
        target_id = request.GET.get('user') or request.POST.get('user')
        if target_id and _can_manage_team(request.user):
            target = get_object_or_404(User, pk=int(target_id))
        else:
            target = request.user
    can_edit = (
        request.user.id == target.id
        or _can_manage_team(request.user)
    )
    return target, can_edit


def _is_msp_tech(user):
    from psa.visibility import is_msp_staff
    return bool(user.is_authenticated and user.is_active and is_msp_staff(user))


def has_msp_perm(user, perm_name):
    """`perm_name` for the MSP's own team data: only MSP technicians hold it.

    Roster, leave approvals, capacity, billable targets and loaded cost rates
    describe the MSP's staff, not a customer's. Customer roles (Owner/Admin)
    carry the resourcing_* flags too, and `require_perm` accepts a flag from
    any membership, so until the roles/permissions program a customer
    administrator could read and change MSP technicians' cost rates and
    approve their leave.
    """
    return _is_msp_tech(user) and user_has_perm(user, perm_name)


def require_msp_perm(perm_name):
    def decorator(view_fn):
        from functools import wraps

        @wraps(view_fn)
        def _wrapped(request, *args, **kwargs):
            if not has_msp_perm(request.user, perm_name):
                raise PermissionDenied(f"You don't have the '{perm_name}' permission.")
            return view_fn(request, *args, **kwargs)
        return _wrapped
    return decorator


def _can_manage_team(user):
    """Another technician's skills, certifications, working hours and
    billable target: superusers, and MSP technicians holding the roster
    permission (resourcing_view_team). 117.44: no Django admin-site flag
    shortcut."""
    if not getattr(user, 'is_authenticated', False):
        return False
    return bool(user.is_superuser or has_msp_perm(user, 'resourcing_view_team'))


def _can_approve_leave(user):
    if not getattr(user, 'is_authenticated', False):
        return False
    return bool(user.is_superuser or has_msp_perm(user, 'resourcing_approve_leave'))


def _redirect_to_profile(target):
    """Where to go after CRUD success — own profile, or admin user-scoped view."""
    return redirect(reverse('resourcing:my_resourcing') + (f'?user={target.id}' if target else ''))


# ---------------------------------------------------------------------------
# My Resources (three-card profile page)
# ---------------------------------------------------------------------------

@login_required
def my_resourcing(request):
    """Profile page with Skills / Certifications / Working Hours / Leave / Billable cards."""
    target_id = request.GET.get('user')
    if target_id and _can_manage_team(request.user):
        target = get_object_or_404(User, pk=int(target_id))
        viewing_as_admin = (target.id != request.user.id)
    else:
        target = request.user
        viewing_as_admin = False

    today = timezone.localdate()
    skills = UserSkill.objects.filter(user=target)
    certifications = UserCertification.objects.filter(user=target)
    working_hours = WorkingHours.objects.filter(user=target)

    # Phase 2.2 — leave summary (this calendar year)
    year_start = today.replace(month=1, day=1)
    leave_qs_this_year = LeaveRequest.objects.filter(
        user=target, start_date__gte=year_start,
    )
    approved_this_year = leave_qs_this_year.filter(status='approved')
    pending_this_year = leave_qs_this_year.filter(status='pending')
    days_used_this_year = sum(lr.total_days for lr in approved_this_year)

    # Billable target
    billable_target = BillableTarget.objects.filter(user=target).first()

    # Phase 3.2 — current loaded cost rate ($/hr)
    current_cost_rate = TechCostRate.rate_for(target, today)
    has_explicit_cost_rate = TechCostRate.objects.filter(
        user=target, effective_from__lte=today,
    ).exists()
    # Loaded cost rates are MSP cost data: shown to MSP technicians (their own,
    # or anyone's for an admin) and never to a customer user, who would
    # otherwise see the MSP's default loaded rate here.
    show_cost_rate = _is_msp_tech(request.user)
    if not show_cost_rate:
        current_cost_rate = None
        has_explicit_cost_rate = False
    can_edit_cost_rate = has_msp_perm(request.user, 'resourcing_manage_cost_rates')

    return render(request, 'resourcing/my_resourcing.html', {
        'target': target,
        'viewing_as_admin': viewing_as_admin,
        'skills': skills,
        'certifications': certifications,
        'working_hours': working_hours,
        'today': today,
        'approved_count': approved_this_year.count(),
        'pending_count': pending_this_year.count(),
        'days_used_this_year': days_used_this_year,
        'billable_target': billable_target,
        'current_cost_rate': current_cost_rate,
        'has_explicit_cost_rate': has_explicit_cost_rate,
        'can_edit_cost_rate': can_edit_cost_rate,
        'show_cost_rate': show_cost_rate,
        'can_view_roster': has_msp_perm(request.user, 'resourcing_view_team'),
    })


# ---------------------------------------------------------------------------
# Generic add/edit/delete factory helpers
# ---------------------------------------------------------------------------

def _add(request, model_cls, form_cls, template, success_label):
    target, can_edit = _resolve_target_user(request)
    if not can_edit:
        raise PermissionDenied
    if request.method == 'POST':
        form = form_cls(request.POST, request.FILES)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.user = target
            try:
                obj.full_clean(exclude=None)
            except Exception as e:
                form.add_error(None, str(e))
            else:
                obj.save()
                messages.success(request, f'{success_label} added.')
                return _redirect_to_profile(target if target.id != request.user.id else None)
    else:
        form = form_cls()
    return render(request, template, {
        'form': form,
        'target': target,
        'mode': 'add',
        'title': f'Add {success_label}',
    })


def _edit(request, pk, model_cls, form_cls, template, success_label):
    instance = get_object_or_404(model_cls, pk=pk)
    target, can_edit = _resolve_target_user(request, instance=instance)
    if not can_edit:
        raise PermissionDenied
    if request.method == 'POST':
        form = form_cls(request.POST, request.FILES, instance=instance)
        if form.is_valid():
            obj = form.save(commit=False)
            try:
                obj.full_clean(exclude=None)
            except Exception as e:
                form.add_error(None, str(e))
            else:
                obj.save()
                messages.success(request, f'{success_label} updated.')
                return _redirect_to_profile(target if target.id != request.user.id else None)
    else:
        form = form_cls(instance=instance)
    return render(request, template, {
        'form': form,
        'target': target,
        'instance': instance,
        'mode': 'edit',
        'title': f'Edit {success_label}',
    })


def _delete(request, pk, model_cls, success_label):
    instance = get_object_or_404(model_cls, pk=pk)
    target, can_edit = _resolve_target_user(request, instance=instance)
    if not can_edit:
        raise PermissionDenied
    if request.method == 'POST':
        instance.delete()
        messages.success(request, f'{success_label} deleted.')
        return _redirect_to_profile(target if target.id != request.user.id else None)
    return render(request, 'resourcing/confirm_delete.html', {
        'instance': instance,
        'kind': success_label,
        'target': target,
    })


# ---------------------------------------------------------------------------
# Skills
# ---------------------------------------------------------------------------

@login_required
def skill_add(request):
    return _add(request, UserSkill, UserSkillForm, 'resourcing/skill_form.html', 'Skill')


@login_required
def skill_edit(request, pk):
    return _edit(request, pk, UserSkill, UserSkillForm, 'resourcing/skill_form.html', 'Skill')


@login_required
def skill_delete(request, pk):
    return _delete(request, pk, UserSkill, 'Skill')


# ---------------------------------------------------------------------------
# Certifications
# ---------------------------------------------------------------------------

@login_required
def cert_add(request):
    return _add(request, UserCertification, UserCertificationForm,
                'resourcing/cert_form.html', 'Certification')


@login_required
def cert_edit(request, pk):
    return _edit(request, pk, UserCertification, UserCertificationForm,
                 'resourcing/cert_form.html', 'Certification')


@login_required
def cert_delete(request, pk):
    return _delete(request, pk, UserCertification, 'Certification')


# ---------------------------------------------------------------------------
# Working Hours
# ---------------------------------------------------------------------------

@login_required
def hours_add(request):
    return _add(request, WorkingHours, WorkingHoursForm,
                'resourcing/hours_form.html', 'Working hours')


@login_required
def hours_edit(request, pk):
    return _edit(request, pk, WorkingHours, WorkingHoursForm,
                 'resourcing/hours_form.html', 'Working hours')


@login_required
def hours_delete(request, pk):
    return _delete(request, pk, WorkingHours, 'Working hours')


# ---------------------------------------------------------------------------
# Tech roster (staff-only)
# ---------------------------------------------------------------------------

@login_required
@require_msp_perm('resourcing_view_team')
def tech_roster(request):
    """
    List every active staff/internal user with skill counts, cert counts
    (with expiry warnings), and a "working now" indicator.
    """
    today = timezone.localdate()
    soon = today + timedelta(days=60)

    # "Internal users": MSP staff - superusers and User Type Staff (117.44:
    # not the Django admin-site flag).
    from psa.visibility import msp_staff_q
    qs = User.objects.filter(is_active=True).filter(
        msp_staff_q()
    ).distinct().select_related('profile')

    qs = qs.annotate(
        skill_count=Count('resourcing_skills', distinct=True),
        cert_count=Count('resourcing_certifications', distinct=True),
    ).order_by('username')

    # Build the "expiring / expired cert" badges per user (single query).
    expiring_by_user = {}
    expired_by_user = {}
    for cert in UserCertification.objects.filter(
        user__in=qs, expires_at__isnull=False
    ).only('user_id', 'expires_at'):
        if cert.expires_at < today:
            expired_by_user[cert.user_id] = expired_by_user.get(cert.user_id, 0) + 1
        elif cert.expires_at <= soon:
            expiring_by_user[cert.user_id] = expiring_by_user.get(cert.user_id, 0) + 1

    rows = []
    for u in qs:
        profile = getattr(u, 'profile', None)
        try:
            working_now = profile.is_working_now() if profile else True
        except Exception:
            working_now = None  # "unknown" — render as grey
        rows.append({
            'user': u,
            'profile': profile,
            'skill_count': u.skill_count,
            'cert_count': u.cert_count,
            'expiring_count': expiring_by_user.get(u.id, 0),
            'expired_count': expired_by_user.get(u.id, 0),
            'working_now': working_now,
        })

    return render(request, 'resourcing/tech_roster.html', {
        'rows': rows,
        'today': today,
    })


# ---------------------------------------------------------------------------
# Phase 2.2 — Holidays (staff/superuser only)
# ---------------------------------------------------------------------------

def _require_holiday_org(request, instance):
    """404 unless the caller holds resourcing_manage_holidays in the
    holiday's own organization (not merely in some other membership)."""
    from django.http import Http404
    from .forms import holiday_manageable_org_ids
    allowed = holiday_manageable_org_ids(request)
    if allowed is not None and instance.organization_id not in allowed:
        raise Http404('No Holiday matches the given query.')


@login_required
@require_perm_any_org('resourcing_manage_holidays')
def holiday_list(request):
    # Holidays with a NULL organization are national ones shared by every
    # tenant, so they stay visible; everything else is bounded by membership.
    holidays = scope_to_request(
        Holiday.objects.filter(calendar__isnull=True).select_related('organization'), request, include_global=True,
    )
    return render(request, 'resourcing/holiday_list.html', {
        'holidays': holidays,
        'today': timezone.localdate(),
    })


@login_required
@require_perm_any_org('resourcing_manage_holidays')
def holiday_add(request):
    if request.method == 'POST':
        form = HolidayForm(request.POST, request=request)
        if form.is_valid():
            form.save()
            messages.success(request, 'Holiday added.')
            return redirect('resourcing:holiday_list')
    else:
        form = HolidayForm(request=request)
    return render(request, 'resourcing/holiday_form.html', {
        'form': form, 'mode': 'add', 'title': 'Add Holiday',
    })


@login_required
@require_perm_any_org('resourcing_manage_holidays')
def holiday_edit(request, pk):
    # Strict scoping on the write path: a member of one tenant must not reach
    # another tenant's holiday by id, nor edit a shared national holiday,
    # which would change it for everybody.
    instance = get_scoped_object_or_404(Holiday, request, pk=pk)
    _require_holiday_org(request, instance)
    if request.method == 'POST':
        form = HolidayForm(request.POST, instance=instance, request=request)
        if form.is_valid():
            form.save()
            messages.success(request, 'Holiday updated.')
            return redirect('resourcing:holiday_list')
    else:
        form = HolidayForm(instance=instance, request=request)
    return render(request, 'resourcing/holiday_form.html', {
        'form': form, 'instance': instance, 'mode': 'edit', 'title': 'Edit Holiday',
    })


@login_required
@require_perm_any_org('resourcing_manage_holidays')
def holiday_delete(request, pk):
    instance = get_scoped_object_or_404(Holiday, request, pk=pk)
    _require_holiday_org(request, instance)
    if request.method == 'POST':
        instance.delete()
        messages.success(request, 'Holiday deleted.')
        return redirect('resourcing:holiday_list')
    return render(request, 'resourcing/confirm_delete.html', {
        'instance': instance, 'kind': 'Holiday', 'target': None,
    })


# ---------------------------------------------------------------------------
# Phase 2.2 — Leave requests
# ---------------------------------------------------------------------------

@login_required
def my_leave(request):
    """Current user's leave requests, optionally filterable by status / year."""
    status_filter = request.GET.get('status', '')
    year_filter = request.GET.get('year', '')

    qs = LeaveRequest.objects.filter(user=request.user)
    if status_filter:
        qs = qs.filter(status=status_filter)
    if year_filter:
        try:
            yr = int(year_filter)
            qs = qs.filter(start_date__year=yr)
        except (TypeError, ValueError):
            pass

    today = timezone.localdate()
    pending = qs.filter(status__in=('pending',)).order_by('start_date')
    upcoming = qs.filter(status='approved', end_date__gte=today).order_by('start_date')
    past = qs.exclude(pk__in=[lr.pk for lr in pending] + [lr.pk for lr in upcoming]).order_by('-start_date')

    return render(request, 'resourcing/my_leave.html', {
        'pending': pending,
        'upcoming': upcoming,
        'past': past,
        'status_filter': status_filter,
        'year_filter': year_filter,
        'leave_status_choices': LeaveRequest.STATUS_CHOICES,
        'can_approve_leave': has_msp_perm(request.user, 'resourcing_approve_leave'),
    })


@login_required
def leave_request_add(request):
    if request.method == 'POST':
        form = LeaveRequestForm(request.POST)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.user = request.user
            obj.status = 'pending'
            try:
                obj.full_clean(exclude=None)
            except Exception as e:
                form.add_error(None, str(e))
            else:
                obj.save()
                messages.success(request, 'Leave request submitted.')
                return redirect('resourcing:my_leave')
    else:
        form = LeaveRequestForm()
    return render(request, 'resourcing/leave_form.html', {
        'form': form, 'mode': 'add', 'title': 'Request Leave',
    })


@login_required
def leave_request_cancel(request, pk):
    """Owner can cancel their own pending leave request."""
    instance = get_object_or_404(LeaveRequest, pk=pk)
    if instance.user_id != request.user.id and not _can_approve_leave(request.user):
        raise PermissionDenied
    if instance.status != 'pending':
        messages.error(request, 'Only pending leave requests can be cancelled.')
        return redirect('resourcing:my_leave')
    if request.method == 'POST':
        instance.status = 'cancelled'
        instance.save(update_fields=['status', 'updated_at'])
        messages.success(request, 'Leave request cancelled.')
        return redirect('resourcing:my_leave')
    return render(request, 'resourcing/confirm_delete.html', {
        'instance': instance,
        'kind': 'Leave request (cancel)',
        'target': None,
    })


@login_required
@require_msp_perm('resourcing_approve_leave')
def leave_approvals(request):
    """Staff queue of pending leave requests across all users.

    Supports bulk approve/deny via POST with leave_ids[] + action=approve|deny.
    """
    if request.method == 'POST':
        action = request.POST.get('action')
        ids = request.POST.getlist('leave_ids')
        note = request.POST.get('note', '')
        if action in ('approve', 'deny') and ids:
            from audit.models import AuditLog
            new_status = 'approved' if action == 'approve' else 'denied'
            now = timezone.now()
            count = 0
            skipped_own = 0
            for lr in LeaveRequest.objects.filter(pk__in=ids, status='pending'):
                # Nobody decides their own leave (superusers excepted).
                if lr.user_id == request.user.id and not request.user.is_superuser:
                    skipped_own += 1
                    continue
                lr.status = new_status
                lr.approver = request.user
                lr.decided_at = now
                lr.decision_note = note
                lr.save(update_fields=['status', 'approver', 'decided_at',
                                       'decision_note', 'updated_at'])
                AuditLog.log(
                    user=request.user,
                    action='update',
                    object_type='LeaveRequest',
                    object_id=lr.pk,
                    object_repr=str(lr),
                    description=f'Leave {new_status} for {lr.user.username} '
                                f'({lr.start_date} → {lr.end_date})',
                    ip_address=get_client_ip(request),
                    user_agent=request.META.get('HTTP_USER_AGENT', ''),
                    path=request.path,
                    extra_data={'action': new_status, 'note': note},
                )
                count += 1
            messages.success(request, f'{count} request(s) {new_status}.')
            if skipped_own:
                messages.warning(request, 'Your own leave request was left for another approver.')
        return redirect('resourcing:leave_approvals')

    pending = LeaveRequest.objects.filter(status='pending').select_related('user').order_by('start_date')
    return render(request, 'resourcing/leave_approvals.html', {
        'pending': pending,
    })


@login_required
@require_msp_perm('resourcing_approve_leave')
def leave_decide(request, pk):
    """POST endpoint: ?action=approve|deny + optional note. Audit-logged."""
    if request.method != 'POST':
        return HttpResponseForbidden('POST required.')
    instance = get_object_or_404(LeaveRequest, pk=pk)
    if instance.user_id == request.user.id and not request.user.is_superuser:
        raise PermissionDenied('Another approver must decide your own leave request.')
    action = request.GET.get('action') or request.POST.get('action')
    note = request.POST.get('note', '')
    if action not in ('approve', 'deny'):
        messages.error(request, 'Invalid action.')
        return redirect('resourcing:leave_approvals')
    new_status = 'approved' if action == 'approve' else 'denied'
    instance.status = new_status
    instance.approver = request.user
    instance.decided_at = timezone.now()
    instance.decision_note = note
    instance.save(update_fields=['status', 'approver', 'decided_at',
                                 'decision_note', 'updated_at'])
    from audit.models import AuditLog
    AuditLog.log(
        user=request.user,
        action='update',
        object_type='LeaveRequest',
        object_id=instance.pk,
        object_repr=str(instance),
        description=f'Leave {new_status} for {instance.user.username} '
                    f'({instance.start_date} → {instance.end_date})',
        ip_address=get_client_ip(request),
        user_agent=request.META.get('HTTP_USER_AGENT', ''),
        path=request.path,
        extra_data={'action': new_status, 'note': note},
    )
    messages.success(request, f'Leave request {new_status}.')
    return redirect('resourcing:leave_approvals')


# ---------------------------------------------------------------------------
# Phase 2.2 — Billable target
# ---------------------------------------------------------------------------

@login_required
def my_billable_target(request):
    """View own billable target. Staff can view anyone via ?user=<id>."""
    target_id = request.GET.get('user')
    if target_id and _can_manage_team(request.user):
        target = get_object_or_404(User, pk=int(target_id))
    else:
        target = request.user
    bt = BillableTarget.objects.filter(user=target).first()
    from .models import BillableTargetChange
    history = list(BillableTargetChange.objects.filter(user=target).select_related('changed_by')
                   .order_by('-effective_from', '-created_at')[:20])
    # v3.17.169 — billable targets are now manager/admin-only. Even the target
    # user themselves cannot self-edit; this avoids mixed signals about whether
    # a tech is meeting their own self-set target.
    can_edit = has_msp_perm(request.user, 'resourcing_manage_cost_rates')
    return render(request, 'resourcing/billable_target_form.html', {
        'target': target,
        'billable_target': bt,
        'target_history': history,
        'can_edit': can_edit,
        'view_only': True,
    })


@login_required
def billable_target_edit(request, user_id):
    # v3.17.169 — manager/admin only. Per user request, even the target user
    # themselves cannot edit their own billable target. Only users with
    # `resourcing_manage_cost_rates` (or staff/superuser via that perm) can.
    if not has_msp_perm(request.user, 'resourcing_manage_cost_rates'):
        raise PermissionDenied
    target = get_object_or_404(User, pk=user_id)
    bt, _ = BillableTarget.objects.get_or_create(user=target)
    if request.method == 'POST':
        form = BillableTargetForm(request.POST, instance=bt)
        if form.is_valid():
            from .models import record_billable_target
            cd = form.cleaned_data
            record_billable_target(target, cd['target_hours_per_week'], effective_from=cd['effective_from'],
                                   is_active=cd['is_active'], notes=cd.get('notes') or '', by=request.user)
            messages.success(request, f'Billable target updated from {cd["effective_from"]:%Y-%m-%d}.')
            if request.user.id == target.id:
                return redirect('resourcing:my_billable_target')
            return redirect(reverse('resourcing:my_billable_target') + f'?user={target.id}')
    else:
        form = BillableTargetForm(instance=bt)
    return render(request, 'resourcing/billable_target_form.html', {
        'form': form,
        'target': target,
        'billable_target': bt,
        'mode': 'edit',
        'title': 'Edit Billable Target',
        'can_edit': True,
        'view_only': False,
    })


# ---------------------------------------------------------------------------
# Phase 2.3 — Capacity report + skill ranking
# ---------------------------------------------------------------------------

@login_required
@require_msp_perm('reports_view_capacity')
def capacity_report(request):
    """
    Capacity / utilization report for techs. Default window = current ISO
    week. Querystring: ?start=YYYY-MM-DD (optional), ?weeks=4 (default 1).
    """
    from datetime import date, timedelta
    from decimal import Decimal
    from django.db.models import Sum

    # Default: current ISO week (Monday → Sunday)
    today = date.today()
    try:
        weeks = max(1, min(12, int(request.GET.get('weeks') or 1)))
    except (ValueError, TypeError):
        weeks = 1
    start = request.GET.get('start')
    if start:
        try:
            start = date.fromisoformat(start)
        except ValueError:
            start = today - timedelta(days=today.weekday())
    else:
        start = today - timedelta(days=today.weekday())
    end = start + timedelta(days=7 * weeks - 1)

    # Roster: every active staff/internal user
    techs = User.objects.filter(is_active=True).exclude(
        username__in=['AnonymousUser']
    ).order_by('username')

    rows = []
    total_target = Decimal('0')
    total_scheduled = Decimal('0')
    total_actual = Decimal('0')
    for tech in techs:
        # Target hours = BillableTarget.target_hours_per_week × weeks
        # 69.4: the target in effect on each day of the window.
        bt = getattr(tech, 'resourcing_billable_target', None)
        from .models import billable_targets_by_day
        _days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
        _by_day = billable_targets_by_day(tech, _days)
        target_hours = sum(((v if v is not None else Decimal('32')) for v in _by_day.values()),
                           Decimal('0')) / Decimal('7')

        # Scheduled hours = sum of WorkingHours over working days in period
        whs = WorkingHours.objects.filter(user=tech, is_active=True)
        whs_by_weekday = {}
        for w in whs:
            secs = (
                (w.end_time.hour * 3600 + w.end_time.minute * 60)
                - (w.start_time.hour * 3600 + w.start_time.minute * 60)
            )
            whs_by_weekday.setdefault(w.weekday, Decimal('0'))
            whs_by_weekday[w.weekday] += Decimal(secs) / Decimal(3600)

        scheduled = Decimal('0')
        cur = start
        while cur <= end:
            wd = cur.weekday()
            if wd in whs_by_weekday:
                # subtract holiday + leave days
                if Holiday.is_holiday(cur):
                    cur += timedelta(days=1); continue
                if LeaveRequest.is_user_on_leave(tech, cur):
                    cur += timedelta(days=1); continue
                scheduled += whs_by_weekday[wd]
            cur += timedelta(days=1)

        # Actual billable hours from PSA TicketTimeEntry within window.
        # The model stores `duration_minutes` (not seconds).
        try:
            from psa.models import TicketTimeEntry
            te = TicketTimeEntry.objects.filter(
                user=tech,
                started_at__date__gte=start,
                started_at__date__lte=end,
            ).aggregate(mins=Sum('duration_minutes'))
            actual_minutes = te.get('mins') or 0
        except Exception:
            actual_minutes = 0
        actual_hours = Decimal(actual_minutes) / Decimal(60)

        utilization_pct = float((actual_hours / target_hours) * 100) if target_hours else 0.0

        rows.append({
            'user': tech,
            'target_hours': float(target_hours),
            'scheduled_hours': float(scheduled),
            'actual_hours': float(round(actual_hours, 2)),
            'utilization_pct': round(utilization_pct, 1),
            'has_billable_target': bt is not None,
        })
        total_target += target_hours
        total_scheduled += scheduled
        total_actual += actual_hours

    # Grand totals
    grand_util = float((total_actual / total_target) * 100) if total_target else 0.0

    return render(request, 'resourcing/capacity_report.html', {
        'rows': rows,
        'start': start,
        'end': end,
        'weeks': weeks,
        'total_target': float(total_target),
        'total_scheduled': float(total_scheduled),
        'total_actual': float(round(total_actual, 2)),
        'grand_utilization_pct': round(grand_util, 1),
    })


# ---------------------------------------------------------------------------
# Phase 3.2 — Tech cost-rate management (staff/superuser only)
# ---------------------------------------------------------------------------

@login_required
@require_msp_perm('resourcing_manage_cost_rates')
def tech_cost_rate_list(request):
    """List every internal/staff user with their current loaded cost rate."""
    today = timezone.localdate()
    from psa.visibility import msp_staff_q
    qs = User.objects.filter(is_active=True).filter(
        msp_staff_q()  # superusers and User Type Staff (117.44)
    ).distinct().order_by('username')

    rows = []
    for u in qs:
        current_row = TechCostRate.objects.filter(
            user=u, effective_from__lte=today,
        ).order_by('-effective_from').first()
        history_count = TechCostRate.objects.filter(user=u).count()
        rows.append({
            'user': u,
            'rate': current_row.rate_per_hour if current_row else None,
            'effective_from': current_row.effective_from if current_row else None,
            'history_count': history_count,
            'is_default': current_row is None,
        })
    return render(request, 'resourcing/tech_cost_rate_list.html', {
        'rows': rows,
        'today': today,
    })


@login_required
@require_msp_perm('resourcing_manage_cost_rates')
def tech_cost_rate_edit(request, user_id):
    """Show a user's full rate history + a form to add a new effective row."""
    target = get_object_or_404(User, pk=user_id)
    history = TechCostRate.objects.filter(user=target).order_by('-effective_from')

    if request.method == 'POST':
        form = TechCostRateForm(request.POST)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.user = target
            try:
                obj.full_clean(exclude=None)
            except Exception as e:
                form.add_error(None, str(e))
            else:
                obj.save()
                messages.success(request, 'Cost rate added.')
                return redirect('resourcing:tech_cost_rate_edit', user_id=target.id)
    else:
        form = TechCostRateForm(initial={'effective_from': timezone.localdate()})

    today = timezone.localdate()
    current_rate = TechCostRate.rate_for(target, today)
    has_explicit = TechCostRate.objects.filter(
        user=target, effective_from__lte=today,
    ).exists()
    return render(request, 'resourcing/tech_cost_rate_edit.html', {
        'target': target,
        'history': history,
        'form': form,
        'current_rate': current_rate,
        'has_explicit_cost_rate': has_explicit,
        'today': today,
    })


@login_required
@require_msp_perm('resourcing_manage_cost_rates')
def tech_cost_rate_delete(request, pk):
    """Delete a single cost-rate history row."""
    instance = get_object_or_404(TechCostRate, pk=pk)
    target = instance.user
    if request.method == 'POST':
        instance.delete()
        messages.success(request, 'Cost rate deleted.')
        return redirect('resourcing:tech_cost_rate_edit', user_id=target.id)
    return render(request, 'resourcing/confirm_delete.html', {
        'instance': instance,
        'kind': 'Cost rate',
        'target': target,
    })


from core.workspace import SLA_SOON as SLA_URGENT_WINDOW  # one at-risk window everywhere (owner decision 2026-12-10)


def customer_tech_preferences(org_ids=None, user_ids=None):
    """{org_id: {'preferred': set(user ids), 'avoid': set(user ids)}} from
    psa.CustomerTechnicianPreference (114.9), in one query."""
    from psa.models import CustomerTechnicianPreference
    qs = CustomerTechnicianPreference.objects.all()
    if org_ids is not None:
        qs = qs.filter(organization_id__in=list(org_ids))
    if user_ids is not None:
        qs = qs.filter(technician_id__in=list(user_ids))
    out = {}
    for oid, uid, kind in qs.values_list('organization_id', 'technician_id', 'kind'):
        out.setdefault(oid, {'preferred': set(), 'avoid': set()}).setdefault(kind, set()).add(uid)
    return out


def sla_urgency(ticket, now=None):
    """'' or a short label when the ticket's SLA is overdue or due within
    SLA_URGENT_WINDOW (paused SLAs and closed tickets are not urgent). The
    first-response target counts until the first response is recorded."""
    if ticket is None or getattr(ticket, 'sla_paused_at', None):
        return ''
    if getattr(getattr(ticket, 'status', None), 'is_terminal', False):
        return ''
    now = now or timezone.now()
    dues = [ticket.resolution_due_at]
    if not getattr(ticket, 'first_response_at', None):
        dues.append(ticket.first_response_due_at)
    dues = [d for d in dues if d]
    if not dues:
        return ''
    due = min(dues)
    if due < now:
        return 'SLA overdue'
    from psa.sla import soon_for
    if due <= soon_for(ticket, now, SLA_URGENT_WINDOW):
        return 'SLA due within %d h' % (SLA_URGENT_WINDOW.total_seconds() // 3600)
    return ''


def _travel(ticket, positions, cfg):
    """Straight-line travel estimate from each located technician to the
    ticket's site: {user_id: Estimate}. Empty while dispatch locations are off,
    for a ticket without a site with coordinates, or on any problem."""
    if cfg is None or not getattr(cfg, 'enabled', False) or not positions:
        return {}
    try:
        from field_ops import geo_dispatch
        point = geo_dispatch.site_point(ticket)
        if point is None:
            return {}
        return {uid: geo_dispatch.estimate(pos, point, cfg) for uid, pos in positions.items()}
    except Exception:  # noqa: BLE001 — location is advisory
        return {}


def _geo_inputs(pool):
    """(cfg, positions) for the travel points; (None, {}) while off."""
    try:
        from field_ops import geo_dispatch
        cfg = geo_dispatch.load_settings()
        if not cfg.enabled:
            return None, {}
        return cfg, geo_dispatch.positions(list(pool), cfg=cfg)
    except Exception:  # noqa: BLE001
        return None, {}


def _score(w, *, matches, member, available_now, on_leave, open_count, pref, urgency, travel):
    """Score and reasons for one technician and one ticket (114.9). Shared by
    both ranking paths so their scores agree. `w` is a RankingWeights; with
    the default weights:

      +30 per matching skill keyword in the subject or description
      +20 the technician is a member of the ticket's customer
      +15 working now (shift or working hours)
      -50 on approved leave today
      -30 at 5 or more open tickets
      +40 the customer prefers this technician
      -100 the customer asked for someone else (ranked last, still listed)
      SLA overdue or due within 2 h: +20 working now / -20 not working now,
      and -20 more when busy
      travel (dispatch locations on): up to +20, falling to 0 at 60 minutes
    """
    score, reasons, first = 0, [], []
    if matches:
        score += w.skill_match * len(matches)
        reasons.append(f"matches skills: {', '.join(matches[:3])}")
    if member:
        score += w.customer_member
        reasons.append("member of client org")
    if available_now:
        score += w.working_now
        reasons.append("on-shift now")
    if on_leave:
        score -= w.on_leave
        reasons.append("on leave today")
        available_now = False
    busy = open_count >= max(1, w.busy_threshold)
    if busy:
        score -= w.busy
        reasons.append(f"{open_count} open tickets")
    if travel is not None and w.nearby:
        limit = max(1, w.nearby_minutes)
        score += round(w.nearby * max(0.0, 1 - travel.minutes / limit))
        reasons.append(f"{travel.label} away")
    # The customer's preference and the SLA go first: the board shows the
    # first three reasons.
    if pref.get('preferred_hit'):
        score += w.preferred
        first.append('preferred by the customer')
    if pref.get('avoid_hit'):
        score -= w.avoided
        first.append('customer asked for someone else')
    if urgency:
        if available_now:
            score += w.sla_working
            first.append(f'{urgency}: working now')
        else:
            score -= w.sla_working
            first.append(f'{urgency}: not working now')
        if busy:
            score -= w.sla_busy
    return score, first + reasons, available_now


def _pref_hits(ticket, uid, prefs):
    pref = prefs.get(ticket.organization_id) or {}
    return {'preferred_hit': uid in pref.get('preferred', ()), 'avoid_hit': uid in pref.get('avoid', ())}


class RankingFacts:
    """What rank_techs_for_ticket needs about every candidate, read once in a
    fixed number of queries (113.7: the dispatch board ranked every ticket
    and read every technician's skills, memberships, shifts, leave and open
    tickets again for each one). Built from the same filters as the
    per-ticket reads it replaces; `available_now` is evaluated once, at
    construction, instead of once per ticket."""

    def __init__(self, pool=None, today=None):
        from datetime import date
        from accounts.models import Membership
        from psa.models import Ticket, TicketStatus
        from psa.visibility import msp_technicians
        self.today = today or date.today()
        self.pool = list(pool if pool is not None else msp_technicians().select_related('profile'))
        ids = [u.pk for u in self.pool]
        self.skills = {pk: [] for pk in ids}
        for s in UserSkill.objects.filter(user_id__in=ids).order_by('name', 'pk'):
            self.skills[s.user_id].append(s)
        self.member_orgs = {pk: set() for pk in ids}
        for uid, oid in Membership.objects.filter(user_id__in=ids, is_active=True).values_list(
                'user_id', 'organization_id'):
            self.member_orgs[uid].add(oid)
        try:
            from .shifts import ShiftBook
            book = ShiftBook(self.pool)
            self.available = {u.pk: book.is_working(u) for u in self.pool}
        except Exception:
            self.available = {pk: True for pk in ids}
        self.on_leave = set(LeaveRequest.objects.filter(
            user_id__in=ids, status='approved', start_date__lte=self.today, end_date__gte=self.today,
        ).values_list('user_id', flat=True))
        self.now = timezone.now()
        self.preferences = customer_tech_preferences(user_ids=ids) if ids else {}
        from .models import RankingWeights
        self.weights = RankingWeights.load()
        self.geo_cfg, self.positions = _geo_inputs(self.pool)
        try:
            self.open_counts = {r['assigned_to_id']: r['n'] for r in (
                # Status as a subquery so the (assigned_to, status, closed_at)
                # index answers it (psa 0120, 153.13); same rows as
                # status__is_terminal=False.
                Ticket.objects.filter(assigned_to_id__in=ids, status_id__in=TicketStatus.objects.filter(
                    is_terminal=False).values('pk'))
                .order_by().values('assigned_to_id').annotate(n=Count('pk')))}
        except Exception:
            self.open_counts = {}


def rank_techs_for_ticket(ticket, facts=None):
    """
    Rank candidate techs for a ticket. Returns a list of:
      {'user': User, 'score': int, 'reasons': [str], 'available_now': bool}
    sorted by score desc.

    Scoring:
      +30 for each matching UserSkill keyword in ticket subject/description
      +20 for the ticket's organization being a member org
      +15 if the tech is currently inside their WorkingHours
      -50 if the tech has an approved LeaveRequest covering today
      -30 if the tech already has 5+ open tickets
      plus the customer's preference, the ticket's SLA and travel time
      (114.9, _score); the points are the MSP's RankingWeights

    `facts`: a RankingFacts shared by several tickets (the dispatch board);
    the scores are the same as without it.
    """
    from datetime import date
    from accounts.models import Membership
    from psa.models import Ticket

    if ticket is None:
        return []
    if facts is not None:
        return _rank_with_facts(ticket, facts)

    # Pool: the MSP's technicians (customer users are never candidates).
    from psa.visibility import msp_technicians
    pool = msp_technicians()

    text = (
        (ticket.subject or '') + ' ' + (ticket.description or '')
    ).lower()

    today = date.today()
    prefs = customer_tech_preferences(org_ids=[ticket.organization_id]) if ticket.organization_id else {}
    urgency = sla_urgency(ticket)
    from .models import RankingWeights
    w = RankingWeights.load()
    pool = list(pool)
    geo_cfg, positions = _geo_inputs(pool)
    travel = _travel(ticket, positions, geo_cfg)
    rows = []
    for u in pool:
        skills = list(UserSkill.objects.filter(user=u))
        matches = [s.name for s in skills if s.name.lower() in text]
        member = Membership.objects.filter(user=u, organization=ticket.organization, is_active=True).exists()
        # Currently working — the weekly shift schedule when the tech has
        # one, otherwise WorkingHours (resourcing/shifts.py).
        try:
            from .shifts import is_working
            available_now = is_working(u)
        except Exception:
            available_now = True
        try:
            open_count = Ticket.objects.filter(assigned_to=u, status__is_terminal=False).count()
        except Exception:
            open_count = 0
        score, reasons, available_now = _score(
            w, matches=matches, member=member, available_now=available_now,
            on_leave=LeaveRequest.is_user_on_leave(u, today), open_count=open_count,
            pref=_pref_hits(ticket, u.pk, prefs), urgency=urgency, travel=travel.get(u.pk))
        rows.append({'user': u, 'score': score, 'reasons': reasons, 'available_now': available_now})
    rows.sort(key=lambda r: r['score'], reverse=True)
    return rows


def _rank_with_facts(ticket, facts):
    text = ((ticket.subject or '') + ' ' + (ticket.description or '')).lower()
    urgency = sla_urgency(ticket, now=facts.now)
    travel = _travel(ticket, facts.positions, facts.geo_cfg)
    rows = []
    for u in facts.pool:
        score, reasons, available_now = _score(
            facts.weights,
            matches=[s.name for s in facts.skills.get(u.pk, []) if s.name.lower() in text],
            member=ticket.organization_id in facts.member_orgs.get(u.pk, ()),
            available_now=facts.available.get(u.pk, True), on_leave=u.pk in facts.on_leave,
            open_count=facts.open_counts.get(u.pk, 0), pref=_pref_hits(ticket, u.pk, facts.preferences),
            urgency=urgency, travel=travel.get(u.pk))
        rows.append({'user': u, 'score': score, 'reasons': reasons, 'available_now': available_now})
    rows.sort(key=lambda r: r['score'], reverse=True)
    return rows
