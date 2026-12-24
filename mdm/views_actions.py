"""106.4 Device action pages (mdm/device_actions.py has the rules)."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import device_actions as da
from .access import MANAGE, VIEW, can_act_on, visible
from .models import MdmConnection, MdmDevice, MdmDeviceAction
from .views import _ctx, require


def _reauth(request):
    from integrations.m365_tenant.views import _reauth as reauth
    return reauth(request)


@login_required
@require(MANAGE)
def action_new(request, pk):
    d = get_object_or_404(MdmDevice.objects.filter(visible(request.user, MANAGE)).select_related(
        'connection', 'organization'), pk=pk)
    if request.method == 'POST':
        try:
            act = da.request(request.user, d, request.POST.get('action', ''), request.POST.get('reason', ''),
                             http_request=request)
        except da.DeviceActionError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, 'Requested. A second person approves it on the RMM Approvals page.')
            return redirect('mdm:device_action', pk=act.pk)
    return render(request, 'mdm/device_action_new.html', _ctx(request, d=d, actions=MdmDeviceAction.ACTION_CHOICES))


def _visible_action(request, pk):
    act = get_object_or_404(MdmDeviceAction.objects.select_related('device', 'connection', 'organization'), pk=pk)
    if not can_act_on(request.user, act.organization_id, VIEW):
        raise Http404()
    return act


@login_required
@require(VIEW)
def action_detail(request, pk):
    act = _visible_action(request, pk)
    da.refresh_status(act)
    return render(request, 'mdm/device_action.html', _ctx(request, a=act, mine=act.requested_by_id == request.user.pk))


@login_required
@require(VIEW)
@require_POST
def action_op(request, pk):
    act = _visible_action(request, pk)
    op = request.POST.get('op')
    try:
        if op == 'send':
            if not _reauth(request):
                raise da.DeviceActionError('Confirm your password (step-up) to send.')
            act = da.send(request, act, request.POST.get('confirm_name', ''))
            messages.info(request, act.result_message or act.get_status_display())
        elif op == 'check':
            act = da.check(request, act)
            messages.info(request, act.result_message)
        elif op == 'cancel':
            da.cancel(request, act)
            messages.success(request, 'Cancelled.')
        else:
            raise PermissionDenied()
    except da.DeviceActionError as exc:
        messages.error(request, str(exc))
    return redirect('mdm:device_action', pk=act.pk)


@login_required
@require(MANAGE)
def actions_access(request, pk):
    """The separate app registration used for device actions (Intune)."""
    conn = get_object_or_404(MdmConnection.objects.filter(visible(request.user, MANAGE)), pk=pk)
    if conn.provider != 'intune':
        raise Http404()
    if request.method == 'POST' and _save_access(request, conn):
        messages.success(request, 'Saved.')
        return redirect('mdm:actions_access', pk=conn.pk)
    creds = conn.get_action_credentials()
    return render(request, 'mdm/actions_access.html', _ctx(
        request, conn=conn, has_creds=bool(creds.get('client_id')), client_id=creds.get('client_id', ''),
        tenant_mismatch=bool(creds) and creds.get('tenant_id') != (conn.account_ref or '').strip()))


def _save_access(request, conn):
    from integrations.m365_tenant.views import registration_refusal
    client_id = request.POST.get('client_id', '').strip()
    secret = request.POST.get('client_secret', '').strip()
    enable = request.POST.get('actions_enabled') == 'on'
    why = registration_refusal(request, conn.actions_enabled, conn.get_credentials().get('client_id'),
                               client_id, secret, enable)
    if why:
        messages.error(request, why)
        return False
    if client_id:
        conn.set_action_credentials({'client_id': client_id, 'client_secret': secret,
                                     'tenant_id': (conn.account_ref or '').strip()})
    if enable and not conn.get_action_credentials():
        messages.error(request, 'Enter the action app registration first.')
        return False
    conn.actions_enabled = enable
    conn.save()
    from audit.models import AuditLog
    AuditLog.log(user=request.user, action='update', organization=conn.organization, object_type='mdm.MdmConnection',
                 object_id=conn.pk, object_repr=str(conn)[:200], path=request.path,
                 description=f'Device actions {"on" if enable else "off"}'
                             + ('; action app registration replaced' if client_id else ''),
                 extra_data={'event': 'mdm_actions_access', 'enabled': enable, 'replaced': bool(client_id)})
    return True
