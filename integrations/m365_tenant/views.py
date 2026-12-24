"""Pages for the tenant inventory (109.1/109.2), the administrative access
settings and the provisioning proposals (109.3)."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from audit.guard import audited_change

from ..models import M365AdminProposal, M365Connection
from ..ownership import get_connection_or_404, integration_access
from . import proposals as props
from . import reports


def _reauth(request):
    """Password (+ authenticator code) in the same form, or a fresh step-up."""
    from tech_access.protected import has_fresh_auth, reauthenticate
    pw = request.POST.get('password', '')
    if pw:
        err = reauthenticate(request, pw, request.POST.get('otp', ''))
        if err:
            messages.error(request, err)
            return False
    return has_fresh_auth(request)


# -- inventory and reports ------------------------------------------------------------

@login_required
@integration_access('read')
def tenant_report(request, pk):
    conn = get_connection_or_404(request, M365Connection, pk, 'read')
    tab = request.GET.get('tab') or 'users'
    if tab not in dict(reports.TABS):
        tab = 'users'
    ctx = {'connection': conn, 'tabs': reports.TABS, 'tab': tab, 'platform_owned': conn.organization_id is None}
    if conn.organization_id is not None:
        snap = reports.latest_snapshot(conn)
        ctx.update(snapshot=snap, sections=[reports.freshness(snap, k) for k in reports.TAB_SECTIONS[tab]],
                   proposals=M365AdminProposal.objects.filter(connection=conn).select_related(
                       'ticket', 'requested_by')[:20])
        ctx.update(reports.tab_context(conn, tab, snap))
    return render(request, 'integrations/m365_tenant.html', ctx)


@login_required
@integration_access('write')
@require_POST
def tenant_sync(request, pk):
    from .sync import TenantInventoryError, sync_tenant
    conn = get_connection_or_404(request, M365Connection, pk, 'write')
    try:
        snap = sync_tenant(conn, user=request.user)
    except TenantInventoryError as exc:
        messages.error(request, str(exc))
    else:
        (messages.success if snap.status == 'ok' else messages.warning)(
            request, f'Tenant inventory read: {snap.get_status_display().lower()} — {snap.counts.get("users", 0)} '
                     f'users, {snap.counts.get("groups", 0)} groups, {snap.changes.count()} change(s).')
    return redirect('integrations:m365_tenant', pk=conn.pk)


# -- administrative access ---------------------------------------------------------------

def registration_refusal(request, current_enabled, read_client_id, client_id, secret, enable):
    """'' when a posted separate app registration may be saved, else why
    not. Turning access on or replacing the registration needs a step-up.
    Shared by the Microsoft 365 and the Intune device-action pages."""
    widening = (enable and not current_enabled) or bool(client_id or secret)
    if widening and not _reauth(request):
        return 'Confirm your password to turn on or change administrative access.'
    if bool(client_id) != bool(secret):
        return 'Enter both the client ID and the secret of the separate app registration.'
    if client_id and client_id == read_client_id:
        return 'Use a separate app registration, not the read one.'
    return ''


def _apply_settings(conn, post):
    days = str(post.get('dormant_days') or '90')
    if days.isdigit():
        conn.dormant_days = max(7, min(int(days), 3650))
    usage = post.get('default_usage_location', '').strip().upper()
    conn.default_usage_location = usage if len(usage) == 2 and usage.isalpha() else ''


def _save_admin_access(request, conn):
    """Apply the posted settings (see registration_refusal)."""
    post = request.POST
    client_id, secret = post.get('admin_client_id', '').strip(), post.get('admin_client_secret', '').strip()
    enable = post.get('admin_enabled') == 'on'
    why = registration_refusal(request, conn.admin_enabled, (conn.get_credentials() or {}).get('client_id'),
                               client_id, secret, enable)
    if why:
        messages.error(request, why)
        return False
    if client_id:
        conn.set_admin_credentials({'client_id': client_id, 'client_secret': secret, 'tenant_id': conn.tenant_id})
    if enable and not conn.get_admin_credentials():
        messages.error(request, 'Enter the administrative app registration first.')
        return False
    conn.admin_enabled = enable
    _apply_settings(conn, post)
    conn.save()
    from audit.models import AuditLog
    AuditLog.log(user=request.user, action='update', organization=conn.organization,
                 object_type='integrations.M365Connection', object_id=conn.pk, object_repr=str(conn)[:200],
                 description=(f'Microsoft 365 administrative access {"on" if enable else "off"}'
                              + ('; administrative app registration replaced' if client_id else '')),
                 path=request.path, extra_data={'event': 'm365_admin_access', 'enabled': enable,
                                                'registration_replaced': bool(client_id)})
    return True


@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def admin_access(request, pk):
    conn = get_connection_or_404(request, M365Connection, pk, 'admin')
    if conn.organization_id is None:
        raise Http404()
    if request.method == 'POST' and _save_admin_access(request, conn):
        messages.success(request, 'Saved.')
        return redirect('integrations:m365_admin_access', pk=conn.pk)
    creds = conn.get_admin_credentials()
    return render(request, 'integrations/m365_admin_access.html', {
        'connection': conn, 'has_admin_creds': bool(creds.get('client_id')),
        'admin_client_id': creds.get('client_id', ''),
        'tenant_mismatch': bool(creds) and creds.get('tenant_id') != conn.tenant_id})


# -- proposals ---------------------------------------------------------------------------

def _ticket_for(request, ticket_number):
    from mdm.access import VIEW, can_act_on
    from psa.models import Ticket
    from psa.visibility import user_can_view_ticket
    ticket = Ticket.objects.select_related('organization').filter(ticket_number=ticket_number).first()
    if ticket is None or not can_act_on(request.user, ticket.organization_id, VIEW) or \
            not user_can_view_ticket(request.user, ticket):
        raise Http404()
    return ticket


def _form_data(post):
    return {'upn': post.get('upn', ''), 'display_name': post.get('display_name', ''),
            'given_name': post.get('given_name', ''), 'surname': post.get('surname', ''),
            'job_title': post.get('job_title', ''), 'department': post.get('department', ''),
            'usage_location': post.get('usage_location', ''), 'sku_ids': post.getlist('sku_ids'),
            'group_ids': post.getlist('group_ids'), 'mailbox': post.get('mailbox', ''),
            'device_action': post.get('device_action', 'none')}


def _choices(conn):
    from integrations.models import M365TenantGroup
    from licensing.models import LicenseSubscription
    return {'skus': LicenseSubscription.objects.filter(organization_id=conn.organization_id, source='m365')
            .exclude(status='expired').select_related('product').order_by('product__name'),
            'groups': M365TenantGroup.objects.filter(connection=conn, removed_at__isnull=True, dynamic=False)
            .order_by('display_name')[:500]}


@login_required
def proposal_new(request, ticket_number):
    ticket = _ticket_for(request, ticket_number)
    conns = M365Connection.objects.filter(organization_id=ticket.organization_id, is_active=True).order_by('name')
    data = request.POST if request.method == 'POST' else request.GET
    conn = conns.filter(pk=data.get('connection')).first() if str(data.get('connection', '')).isdigit() else (
        conns.first() if conns.count() == 1 else None)
    ctx = {'ticket': ticket, 'connections': conns, 'connection': conn,
           'mailbox_options': props.MAILBOX_OPTIONS, 'device_actions': props.DEVICE_ACTIONS}
    if conn is None:
        return render(request, 'integrations/m365_proposal_new.html', ctx)
    suggested, initial = props.suggest(ticket, conn)
    kind = data.get('kind') or suggested or 'onboard'
    ctx.update(kind=kind, values=_form_data(request.POST) if request.method == 'POST' else initial,
               **_choices(conn))
    if request.method == 'POST':
        done = _proposal_post(request, ticket, conn, kind, ctx)
        if done is not None:
            return done
    return render(request, 'integrations/m365_proposal_new.html', ctx)


def _proposal_post(request, ticket, conn, kind, ctx):
    try:
        if request.POST.get('step') == 'submit':
            prop = props.submit(request, ticket, conn, kind, _form_data(request.POST),
                                request.POST.get('reason', ''), request.POST.get('digest', ''))
            messages.success(request, 'Proposal recorded. A second person approves it on the RMM Approvals '
                                      'page; nothing has been changed in the tenant.')
            return redirect('integrations:m365_proposal', pk=prop.pk)
        ctx['preview'] = props.preview(request.user, ticket, conn, kind, _form_data(request.POST))
    except props.ProposalError as exc:
        messages.error(request, str(exc))
    return None


def _visible_proposal(request, pk):
    from mdm.access import VIEW, can_act_on
    prop = get_object_or_404(M365AdminProposal.objects.select_related('organization', 'connection', 'ticket'),
                             pk=pk)
    if not can_act_on(request.user, prop.organization_id, VIEW):
        raise Http404()
    return prop


@login_required
def proposal_detail(request, pk):
    prop = _visible_proposal(request, pk)
    props.refresh_status(prop)
    return render(request, 'integrations/m365_proposal_detail.html', {
        'p': prop, 'steps': prop.steps.all(), 'history': props.history(prop),
        'mine': prop.requested_by_id == request.user.pk, 'device_actions': prop.device_actions.all()})


@login_required
@require_POST
def proposal_action(request, pk):
    prop = _visible_proposal(request, pk)
    op = request.POST.get('op')
    try:
        if op == 'execute':
            if not _reauth(request):
                raise props.ProposalError('Confirm your password (step-up) to execute.')
            prop = props.execute(request, prop)
            (messages.success if prop.status == M365AdminProposal.COMPLETED else messages.warning)(
                request, f'Run finished: {prop.get_status_display()}.')
        elif op == 'cancel':
            props.cancel(request, prop)
            messages.success(request, 'Cancelled.')
        else:
            raise PermissionDenied()
    except props.ProposalError as exc:
        messages.error(request, str(exc))
    return redirect('integrations:m365_proposal', pk=prop.pk)
