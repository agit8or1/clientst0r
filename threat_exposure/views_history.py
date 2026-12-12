"""118.18 History pages: the customer-meeting improvement timeline with the
period comparison (7 days to 12 months or a custom range), the snapshot page
(scores, the AI adjustment kept apart, what changed, and a reproduction
check) and "Take a snapshot".

The timeline needs threat_view_history (customer users too, while
customer-facing visibility is on; they see the final score only). The
snapshot page needs threat_view_details; taking a snapshot
threat_edit_assessments. Comparisons reproduce two stored snapshots of one
customer; nothing is computed for other customers.
"""
from __future__ import annotations

from django.contrib import messages
from django.shortcuts import redirect, render
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST

from . import access, snapshots, vocab
from .models import AssessmentSnapshot

HISTORY_PERM = 'threat_view_history'
DETAIL_PERM = 'threat_view_details'
TAKE_PERM = 'threat_edit_assessments'


@access.require_org_perm(HISTORY_PERM)
def history_home(request, org_id):
    org = request.threat_org
    user = request.user
    staff = user.is_superuser or access.is_msp_staff(user)
    period = request.GET.get('period') or '30d'
    start = parse_date(request.GET.get('start') or '')
    end = parse_date(request.GET.get('end') or '')
    if period == 'custom':
        cmp = snapshots.comparison(org, start=start, end=end)
    else:
        if period not in snapshots.PERIOD_DAYS:
            period = '30d'
        cmp = snapshots.comparison(org, period=period)
    ctx = {
        'org': org, 'area': 'history', 'staff': staff, 'timeline': snapshots.timeline(org),
        'periods': snapshots.PERIODS, 'period': period, 'start': start, 'end': end, 'cmp': cmp,
        'can_detail': access.has_perm(user, org, DETAIL_PERM),
        'can_take': access.has_perm(user, org, TAKE_PERM) and access.feature_enabled(snapshots.SWITCH),
        'snapshots_on': access.feature_enabled(snapshots.SWITCH),
        'manual_kinds': [(k, l) for k, l in vocab.SNAPSHOT_KINDS if k in snapshots.MANUAL_KINDS],
    }
    return render(request, 'threat_exposure/history/home.html', ctx)


@access.require_org_perm(DETAIL_PERM)
def snapshot_detail(request, org_id, pk):
    org = request.threat_org
    snap = access.get_object_or_404(
        AssessmentSnapshot.objects.filter(organization=org).select_related('previous', 'created_by',
                                                                          'adjustment_decided_by'),
        request.user, DETAIL_PERM, pk=pk)
    changes = (snap.payload or {}).get('changes', {})
    check = snapshots.reproduction_check(snap) if request.GET.get('reproduce') == '1' else None
    return render(request, 'threat_exposure/history/snapshot.html', {
        'org': org, 'area': 'history', 's': snap, 'changes': changes, 'cmp': changes.get('comparison'),
        'check': check, 'scores': (snap.payload or {}).get('scores', {}),
    })


@require_POST
@access.require_org_perm(TAKE_PERM)
def snapshot_new(request, org_id):
    org = request.threat_org
    kind = request.POST.get('kind') or 'manual'
    if kind not in snapshots.MANUAL_KINDS:
        messages.error(request, 'Pick a snapshot kind.')
        return redirect('threat_exposure:history_home', org.pk)
    if not access.feature_enabled(snapshots.SWITCH):
        messages.warning(request, 'Historical snapshots are turned off in the module settings.')
        return redirect('threat_exposure:history_home', org.pk)
    snap = snapshots.take(org, kind, user=request.user, reason=(request.POST.get('reason') or '').strip()[:255])
    if snap is None:
        messages.warning(request, 'No snapshot was taken.')
        return redirect('threat_exposure:history_home', org.pk)
    messages.success(request, f'{snap.get_kind_display()} snapshot taken.')
    return redirect('threat_exposure:snapshot_detail', org.pk, snap.pk)
