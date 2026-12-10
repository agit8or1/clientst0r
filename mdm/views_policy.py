"""63.23 Policy assignment pages (mdm/policy_assignment.py has the rules)."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import policy_assignment as pa
from .access import MANAGE, VIEW, allowed_orgs
from .models import PolicyAssignmentRequest as PAR, PolicyAssignmentTarget as PAT
from .views import _ctx, require


def _visible_requests(user):
    return PAR.objects.filter(organization__in=allowed_orgs(user, VIEW))


@login_required
@require(VIEW)
def request_list(request):
    rows = list(_visible_requests(request.user).select_related('organization', 'requested_by', 'mdm_connection',
                                                                'rmm_connection')[:200])
    for r in rows:
        pa.refresh_status(r)
    return render(request, 'mdm/policy_list.html', _ctx(
        request, rows=rows, can_request=allowed_orgs(request.user, MANAGE).exists()))


def _pick_connection(request, org, value):
    """'mdm:<pk>' / 'rmm:<pk>' among the connections this user may use for `org`."""
    try:
        source, pk = (value or '').split(':', 1)
        pk = int(pk)
    except ValueError:
        return None, None
    if source == PAR.SOURCE_MDM:
        return source, pa.mdm_connections(request.user, org).filter(pk=pk).first()
    if source == PAR.SOURCE_RMM:
        return source, pa.rmm_connections(request.user, org).filter(pk=pk).first()
    return None, None


@login_required
@require(MANAGE)
def request_new(request):
    data = request.POST if request.method == 'POST' else request.GET
    customers = allowed_orgs(request.user, MANAGE).order_by('name')
    org = customers.filter(pk=data.get('customer')).first() if str(data.get('customer', '')).isdigit() else None
    ctx = _ctx(request, customers=customers, org=org, data=data)
    if org is None:
        return render(request, 'mdm/policy_new.html', ctx)
    decision = pa.can_request(request.user, org)
    conns = ([('mdm:%d' % c.pk, c, pa.support_for('mdm', c.provider)) for c in pa.mdm_connections(request.user, org)]
             + [('rmm:%d' % c.pk, c, pa.support_for('rmm', c.provider_type))
                for c in pa.rmm_connections(request.user, org)])
    ctx.update(decision=decision, connections=conns)
    source, conn = _pick_connection(request, org, data.get('connection'))
    ctx.update(source=source, connection=conn, connection_value=data.get('connection', ''))
    if conn is None:
        return render(request, 'mdm/policy_new.html', ctx)
    ctx['devices'] = list(pa.candidate_devices(source, conn, org)[:pa.MAX_TARGETS])
    ctx['support'] = pa.support_for(source, conn.provider if source == 'mdm' else conn.provider_type)
    ctx['chosen'] = {int(i) for i in request.POST.getlist('devices') if str(i).isdigit()}
    if request.method != 'POST':
        return render(request, 'mdm/policy_new.html', ctx)
    step = request.POST.get('step')
    args = (request.POST.getlist('devices'), request.POST.get('operation', ''), request.POST.get('policy_ref', ''))
    try:
        if step == 'submit':
            par = pa.submit(request, org, source, conn, args[0], args[1], args[2], request.POST.get('policy_name', ''),
                            request.POST.get('reason', ''), request.POST.get('digest', ''))
            if par.status == PAR.PENDING_APPROVAL:
                messages.success(request, 'Request recorded. It needs a second technician\'s approval on the RMM '
                                          'Approvals page before it can be sent.')
            else:
                messages.success(request, 'Request recorded.')
            return redirect('mdm:policy_detail', pk=par.pk)
        ctx['preview'] = pa.preview(request.user, org, source, conn, *args)
    except pa.PolicyRequestError as exc:
        messages.error(request, str(exc))
    return render(request, 'mdm/policy_new.html', ctx)


def _get(request, pk):
    par = get_object_or_404(_visible_requests(request.user).select_related(
        'organization', 'requested_by', 'approval', 'mdm_connection', 'rmm_connection', 'sent_by'), pk=pk)
    return pa.refresh_status(par)


@login_required
@require(VIEW)
def request_detail(request, pk):
    par = _get(request, pk)
    targets = list(par.targets.select_related('result_by'))
    return render(request, 'mdm/policy_detail.html', _ctx(request, **{
        'par': par, 'targets': targets, 'support': pa.support_for(par.source, par.provider),
        'history': pa.history(par), 'can_record': pa.can_record(request.user, par),
        'is_requester': par.requested_by_id == request.user.pk,
        'final_choices': [(k, v) for k, v in PAT.RESULT_CHOICES if k in PAT.FINAL],
    }))


@login_required
@require(MANAGE)
@require_POST
def request_action(request, pk):
    par = _get(request, pk)
    op = request.POST.get('op', '')
    try:
        if op == 'send':
            pa.send(request, par)
            messages.success(request, 'Handed off: carry the assignment out in the provider console, then record '
                                      'each device\'s result below.')
        elif op == 'cancel':
            pa.cancel(request, par)
            messages.success(request, 'Request cancelled.')
        elif op == 'result':
            target = par.targets.filter(pk=request.POST.get('target')).first()
            if target is None:
                raise Http404
            pa.record_result(request, par, target, request.POST.get('result', ''), request.POST.get('message', ''))
            messages.success(request, f'Result recorded for {target.device_name}.')
        else:
            messages.error(request, 'Unknown action.')
    except pa.PolicyRequestError as exc:
        messages.error(request, str(exc))
    return redirect('mdm:policy_detail', pk=par.pk)
