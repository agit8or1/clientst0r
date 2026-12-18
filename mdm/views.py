import csv
import logging
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .access import MANAGE, VIEW, allowed_orgs, can_act_on, has_any, has_global_reach, visible
from .alerts import connection_freshness, evaluate_connection
from .forms import LifecycleForm, MappingForm, MdmConnectionForm, MdmPolicyForm
from .models import (ALERT_ACK, ALERT_RESOLVED, COMPLIANCE_CHOICES, OWNERSHIP_CHOICES, PLATFORM_CHOICES, MdmAlert,
                     MdmConnection, MdmCustomerMapping, MdmDevice, MdmPolicy)
from .providers import PROVIDER_FIELDS, UNAVAILABLE
from .summary import age_text, customer_summary, customers_with_data, device_counts, device_row, unified_rows
from .sync import sync_connection, test_and_record
from core import csv_safe
from audit.guard import audited_change
from audit.guard import audited_export

logger = logging.getLogger('mdm')


def require(perm):
    def deco(fn):
        @wraps(fn)
        def inner(request, *a, **kw):
            if not has_any(request.user, perm):
                raise PermissionDenied('You do not have access to device management at any customer.')
            return fn(request, *a, **kw)
        return inner
    return deco


def _ctx(request, **extra):
    extra.setdefault('can_manage', has_any(request.user, MANAGE))
    return extra


def _back(request, fallback):
    target = request.POST.get('next') or ''
    if target and '\\' not in target and url_has_allowed_host_and_scheme(
            target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return target
    return fallback


def _audit(request, obj, description, action='update', **extra):
    from audit.models import AuditLog
    AuditLog.log(user=request.user, action=action, organization=getattr(obj, 'organization', None),
                 object_type=f'mdm.{obj.__class__.__name__}', object_id=obj.pk, object_repr=str(obj)[:200],
                 description=description, extra_data={'event': 'mdm', **extra})


def _scoped_orgs(request):
    """Customers in the page's scope: ?customer=<id>, ?customer=all, else the
    current customer context when there is one."""
    orgs = allowed_orgs(request.user)
    wanted = request.GET.get('customer') or ''
    current = getattr(request, 'current_organization', None)
    if wanted.isdigit():
        return orgs.filter(pk=int(wanted)), wanted
    if wanted != 'all' and current is not None:
        return orgs.filter(pk=current.pk), str(current.pk)
    return orgs, 'all'


# ---------------------------------------------------------------- dashboard

@login_required
@require(VIEW)
def dashboard(request):
    orgs, wanted = _scoped_orgs(request)
    rows = [customer_summary(o) for o in customers_with_data(orgs)]
    unmapped = 0
    if has_global_reach(request.user) and wanted == 'all':
        unmapped = MdmDevice.objects.filter(organization__isnull=True, removed_at__isnull=True).count()
    rows.sort(key=lambda r: (-(r['noncompliant'] + r['unencrypted']), -r['stale'], str(r['org'])))
    conns = MdmConnection.objects.filter(visible(request.user)).select_related('organization')
    conn_rows = [{'c': c, 'freshness': connection_freshness(c), 'age': age_text(c.last_sync_at)} for c in conns]
    return render(request, 'mdm/dashboard.html', _ctx(
        request, rows=rows, unmapped=unmapped, conn_rows=conn_rows, wanted=wanted,
        customers=allowed_orgs(request.user).order_by('name')))


# ---------------------------------------------------------------- devices

def _device_qs(request):
    qs = MdmDevice.objects.filter(visible(request.user)).select_related('connection', 'organization', 'asset')
    g = request.GET
    if g.get('customer', '').isdigit():
        qs = qs.filter(organization_id=int(g['customer']))
    elif g.get('customer') == 'unmapped':
        qs = qs.filter(organization__isnull=True)
    if g.get('platform'):
        qs = qs.filter(platform=g['platform'])
    if g.get('compliance'):
        qs = qs.filter(compliance=g['compliance'])
    if g.get('ownership'):
        qs = qs.filter(ownership=g['ownership'])
    if g.get('encryption') == 'off':
        qs = qs.filter(encrypted=False)
    match = g.get('match')
    if match == 'unmatched':
        qs = qs.filter(asset__isnull=True)
    elif match == 'review':
        qs = qs.filter(link_status=MdmDevice.LINK_REVIEW)
    elif match == 'matched':
        qs = qs.filter(asset__isnull=False)
    if g.get('show') != 'removed':
        qs = qs.filter(removed_at__isnull=True)
    if g.get('q'):
        q = g['q'].strip()[:100]
        qs = qs.filter(Q(name__icontains=q) | Q(serial_number__icontains=q) | Q(assigned_user_email__icontains=q)
                       | Q(assigned_user_name__icontains=q) | Q(model__icontains=q))
    return qs.order_by('organization__name', 'name')


@login_required
@require(VIEW)
@audited_export('mdm_devices_export', object_type='mdm.device')
def device_list(request):
    qs = _device_qs(request)
    if request.GET.get('format') == 'csv':
        return _devices_csv(qs)
    page = Paginator(qs, 100).get_page(request.GET.get('page'))
    now = timezone.now()
    page.object_list = [device_row(d, now) for d in page.object_list]
    return render(request, 'mdm/device_list.html', _ctx(
        request, page=page, f=request.GET, platforms=PLATFORM_CHOICES, compliances=COMPLIANCE_CHOICES,
        ownerships=OWNERSHIP_CHOICES, customers=allowed_orgs(request.user).order_by('name'),
        global_reach=has_global_reach(request.user)))


def _safe_cell(v):
    text = '' if v is None else str(v)
    return "'" + text if text[:1] in ('=', '+', '-', '@', '\t', '\r') else text


def _devices_csv(qs):
    # Streamed (153.82) with the customer, asset and connection read with each
    # row (they were three queries per device): same rows, order and bytes.
    def rows():
        yield ['Customer', 'Device', 'Platform', 'OS version', 'Serial', 'Model', 'Ownership', 'Assigned user',
               'Compliance', 'Encrypted', 'Last check-in (UTC)', 'Enrollment', 'Asset', 'Match', 'Source',
               'Last sync (UTC)']
        # Chunks by key (csv_safe.iter_rows): bounded memory on MariaDB as well.
        for d in csv_safe.iter_rows(qs.select_related('organization', 'asset', 'connection'), 20000):
            yield [_safe_cell(x) for x in (
                d.organization.name if d.organization_id else 'Unmapped', d.name, d.get_platform_display(),
                d.os_version, d.serial_number, d.model, d.get_ownership_display(),
                d.assigned_user_email or d.assigned_user_name,
                d.get_compliance_display(), {True: 'yes', False: 'no'}.get(d.encrypted, 'not reported'),
                d.last_checkin_at.strftime('%Y-%m-%d %H:%M') if d.last_checkin_at else '',
                d.enrollment, d.asset.name if d.asset_id else '', d.get_link_status_display(),
                d.connection.get_provider_display(),
                d.connection.last_sync_at.strftime('%Y-%m-%d %H:%M') if d.connection.last_sync_at else '')]
    return csv_safe.streaming_response(rows(), 'managed-devices.csv', make_writer=csv.writer)


@login_required
@require(VIEW)
def device_detail(request, pk):
    d = get_object_or_404(MdmDevice.objects.filter(visible(request.user))
                          .select_related('connection', 'organization', 'asset', 'rmm_device'), pk=pk)
    from assets.models import Asset
    candidates = list(Asset.objects.filter(pk__in=d.link_candidates or [], organization_id=d.organization_id))
    same = (MdmDevice.objects.filter(asset_id=d.asset_id, organization_id=d.organization_id).exclude(pk=d.pk)
            .select_related('connection') if d.asset_id else [])
    rmm = None
    if d.rmm_device_id and d.rmm_device.is_exposed and d.rmm_device.organization_id == d.organization_id:
        from integrations.rmm_association import summary
        rmm = summary(d.rmm_device)
    return render(request, 'mdm/device_detail.html', _ctx(
        request, d=d, row=device_row(d), candidates=candidates, same=[device_row(x) for x in same], rmm=rmm,
        alerts=d.alerts.filter(status__in=['open', 'acknowledged']),
        can_manage_here=d.organization_id is not None and can_act_on(request.user, d.organization_id)))


@login_required
@require(MANAGE)
@require_POST
def device_match(request, pk):
    from . import matching
    d = get_object_or_404(MdmDevice.objects.filter(visible(request.user, MANAGE)), pk=pk)
    if d.organization_id is None:
        messages.error(request, 'Map this device to a customer first.')
        return redirect('mdm:device_detail', pk=d.pk)
    action = request.POST.get('action')
    if action == 'confirm':
        from assets.models import Asset
        asset_id = request.POST.get('asset') or ''
        asset = Asset.objects.filter(pk=int(asset_id), organization_id=d.organization_id).first() \
            if asset_id.isdigit() else None
        if asset is None:
            messages.error(request, 'Choose an asset of this customer.')
        else:
            matching.confirm_asset(d, asset, request.user)
            messages.success(request, f'Matched to {asset.name}.')
    elif action == 'unmatch':
        matching.leave_unmatched(d, request.user)
        messages.info(request, 'Left unmatched. Later syncs keep this decision.')
    elif action == 'rematch':
        matching.rematch(d, request.user)
        messages.info(request, f'Matched again automatically: {d.get_link_status_display()}.')
    return redirect('mdm:device_detail', pk=d.pk)


# ---------------------------------------------------------------- compliance

@login_required
@require(VIEW)
def compliance(request):
    qs = MdmAlert.objects.filter(visible(request.user)).select_related('organization', 'connection', 'device', 'ticket')
    show = request.GET.get('show', 'live')
    if show == 'live':
        qs = qs.filter(status__in=['open', 'acknowledged'])
    kind = request.GET.get('kind') or ''
    if kind:
        qs = qs.filter(kind=kind)
    if (request.GET.get('customer') or '').isdigit():
        qs = qs.filter(organization_id=int(request.GET['customer']))
    manage_ids = set(allowed_orgs(request.user, MANAGE).values_list('pk', flat=True))
    global_manage = has_global_reach(request.user, MANAGE)
    alerts = list(qs.order_by('-last_seen_at')[:500])
    for a in alerts:
        a.can_act = global_manage if a.organization_id is None else a.organization_id in manage_ids
    from .models import ALERT_KINDS
    return render(request, 'mdm/compliance.html', _ctx(
        request, alerts=alerts, show=show, kind=kind, kinds=ALERT_KINDS,
        customers=allowed_orgs(request.user).order_by('name')))


@login_required
@require(MANAGE)
@require_POST
def alert_decide(request, pk):
    alert = get_object_or_404(MdmAlert.objects.filter(visible(request.user, MANAGE)), pk=pk)
    decision = request.POST.get('decision')
    now = timezone.now()
    if decision == 'acknowledge' and alert.status == 'open':
        alert.status, alert.acknowledged_by, alert.acknowledged_at = ALERT_ACK, request.user, now
        alert.save(update_fields=['status', 'acknowledged_by', 'acknowledged_at'])
    elif decision == 'resolve' and alert.status != ALERT_RESOLVED:
        alert.status, alert.resolved_at = ALERT_RESOLVED, now
        alert.save(update_fields=['status', 'resolved_at'])
        messages.info(request, 'Resolved. It reopens on the next check if the condition is still present.')
    elif decision == 'ticket':
        from .tickets import TicketSetupError, create_ticket_for_alert
        try:
            ticket, created = create_ticket_for_alert(alert, request.user)
        except TicketSetupError as exc:
            messages.error(request, str(exc))
            return redirect(_back(request, 'mdm:compliance'))
        messages.success(request, f"{'Created' if created else 'Already linked to'} ticket {ticket.ticket_number}.")
    return redirect(_back(request, 'mdm:compliance'))


# ---------------------------------------------------------------- unified report

@login_required
@require(VIEW)
@audited_export('mdm_report_export', object_type='mdm.device')
def report(request):
    orgs, wanted = _scoped_orgs(request)
    org_ids = list(orgs.values_list('pk', flat=True))
    rows = unified_rows(org_ids, user=request.user)
    if request.GET.get('format') == 'csv':
        resp = HttpResponse(content_type='text/csv')
        resp['Content-Disposition'] = 'attachment; filename="device-report.csv"'
        w = csv.writer(resp)
        w.writerow(['Customer', 'Device', 'Serial', 'Asset', 'RMM sources', 'MDM sources', 'Compliance',
                    'Encrypted', 'MDM data current'])
        for r in rows:
            w.writerow([_safe_cell(x) for x in (
                r['customer'].name if r['customer'] else 'Unmapped', r['name'], r['serial'],
                'yes' if r['asset'] else 'no (unmatched)',
                '; '.join(f"{x['source']} ({x['age']})" for x in r['rmm']),
                '; '.join(f"{x['source']} ({x['synced']})" for x in r['mdm']),
                '; '.join(x['device'].get_compliance_display() for x in r['mdm']),
                '; '.join({True: 'yes', False: 'no'}.get(x['device'].encrypted, 'not reported') for x in r['mdm']),
                'yes' if r['mdm'] and all(x['current'] for x in r['mdm']) else 'no')])
        return resp
    counts = [(o, device_counts(o)) for o in customers_with_data(orgs)]
    return render(request, 'mdm/report.html', _ctx(
        request, rows=rows[:500], total=len(rows), counts=counts, wanted=wanted,
        customers=allowed_orgs(request.user).order_by('name')))


# ---------------------------------------------------------------- connections

def _can_allow_private(user):
    from accounts.permission_utils import is_msp_staff
    return bool(user.is_superuser or (is_msp_staff(user) and has_global_reach(user, MANAGE)))


@login_required
@require(MANAGE)
def connection_list(request):
    conns = MdmConnection.objects.filter(visible(request.user, MANAGE)).select_related('organization') \
        .prefetch_related('mappings__organization')
    rows = [{'c': c, 'freshness': connection_freshness(c), 'age': age_text(c.last_sync_at),
             'cred_age': age_text(c.credentials_updated_at), 'unavailable': UNAVAILABLE.get(c.provider, '')}
            for c in conns]
    map_orgs = allowed_orgs(request.user, MANAGE).order_by('name') if has_global_reach(request.user, MANAGE) else []
    from .provider_screens import MDM
    return render(request, 'mdm/connection_list.html', _ctx(request, rows=rows, unavailable=UNAVAILABLE,
                                                           map_orgs=map_orgs, category=MDM,
                                                           provider_tiles=MDM.tiles(list(conns))))


@login_required
@require(MANAGE)
@audited_change('integration_settings_change')
def connection_create(request):
    """The old generic "New connection" URL: GET opens the provider picker
    (or, with ?provider=, that provider's screen); a POST naming a provider
    is still handled as that provider's screen."""
    from integrations.provider_screens import redirect_to_picker
    from .provider_screens import MDM
    if request.method != 'POST':
        return redirect_to_picker(request, MDM)
    spec = MDM.get(request.POST.get('provider') or '')
    if spec is None:
        messages.error(request, 'Choose an available MDM provider.')
        return redirect('mdm:connection_list')
    return connection_form(request, spec=spec)


@login_required
@require(MANAGE)
@audited_change('integration_settings_change')
def connection_provider_new(request, provider):
    """One MDM provider's own configuration screen (new connection)."""
    from .provider_screens import MDM
    spec = MDM.get(provider)
    if spec is None:
        raise Http404('Unknown MDM provider')
    return connection_form(request, spec=spec)


@login_required
@require(MANAGE)
@audited_change('integration_settings_change')
def connection_form(request, pk=None, spec=None):
    from .provider_screens import MDM
    orgs = allowed_orgs(request.user, MANAGE)
    instance = get_object_or_404(MdmConnection.objects.filter(visible(request.user, MANAGE)), pk=pk) if pk else None
    if instance is not None:
        spec = MDM.for_connection(instance)
    if spec is None:   # reached without a provider: pick one first
        return redirect('mdm:connection_list')
    kw = dict(orgs=orgs, msp_wide=has_global_reach(request.user, MANAGE),
              can_allow_private=_can_allow_private(request.user), provider_spec=spec)
    if request.method == 'POST':
        form = MdmConnectionForm(request.POST, instance=instance, **kw)
        if form.is_valid():
            rotated = bool(form.new_credentials) and instance is not None
            obj = form.save(commit=False)
            if not instance:
                obj.created_by = request.user
            obj.save()
            if instance is None:
                _audit(request, obj, f'MDM connection "{obj.name}" created ({obj.get_provider_display()})', 'create')
            elif rotated:
                _audit(request, obj, f'MDM connection "{obj.name}": credentials rotated', event='mdm_credentials_rotated')
            from core.credential_destination import audit_destination_change
            audit_destination_change(request, obj, getattr(form, 'destination_changes', None), 'mdm.MdmConnection')
            if 'allow_private_address' in form.changed_data:
                _audit(request, obj, f'MDM connection "{obj.name}": private network address '
                                     f'{"allowed" if obj.allow_private_address else "not allowed"}')
            if form.new_credentials:
                result = test_and_record(obj, request.user)
                (messages.success if result.ok else messages.warning)(
                    request, f'Saved. Connection test: {result.message}')
            else:
                messages.success(request, 'Connection saved.')
            return redirect('mdm:connection_list')
    else:
        initial = {}
        current = getattr(request, 'current_organization', None)
        if not instance and current is not None and orgs.filter(pk=current.pk).exists():
            initial['organization'] = current
        form = MdmConnectionForm(instance=instance, initial=initial, **kw)
    return render(request, 'mdm/connection_form.html', _ctx(
        request, form=form, instance=instance, provider_fields=PROVIDER_FIELDS,
        **MDM.screen_context(spec, item=instance)))


@login_required
@require(MANAGE)
@require_POST
def connection_test(request, pk):
    conn = get_object_or_404(MdmConnection.objects.filter(visible(request.user, MANAGE)), pk=pk)
    result = test_and_record(conn, request.user)
    (messages.success if result.ok else messages.error)(request, f'{conn.name}: {result.message}')
    return redirect('mdm:connection_list')


@login_required
@require(MANAGE)
@require_POST
def connection_sync(request, pk):
    conn = get_object_or_404(MdmConnection.objects.filter(visible(request.user, MANAGE)), pk=pk)
    result = sync_connection(conn)
    stats = evaluate_connection(conn)
    if result['ok']:
        messages.success(request, f"{conn.name}: synced, {result['created']} new and {result['updated']} updated "
                                  f"device(s), {result['removed']} no longer reported; {stats['opened']} alert(s) opened.")
    else:
        messages.error(request, f"{conn.name}: {result['message']}")
    return redirect('mdm:connection_list')


@login_required
@require(MANAGE)
@require_POST
@audited_change('integration_settings_change')
def connection_delete(request, pk):
    conn = get_object_or_404(MdmConnection.objects.filter(visible(request.user, MANAGE)), pk=pk)
    _audit(request, conn, f'MDM connection "{conn.name}" deleted', 'delete')
    name = conn.name
    conn.delete()
    messages.success(request, f'Deleted connection {name} and the device data it collected. Assets, tickets and '
                              f'audit records are kept.')
    return redirect('mdm:connection_list')


@login_required
@require(MANAGE)
@require_POST
def mapping_edit(request, pk):
    m = get_object_or_404(MdmCustomerMapping.objects.select_related('connection'), pk=pk)
    if not m.connection.is_msp_wide or not has_global_reach(request.user, MANAGE):
        raise Http404()
    form = MappingForm(request.POST, instance=m, orgs=allowed_orgs(request.user, MANAGE))
    if form.is_valid():
        m = form.save()
        devices = MdmDevice.objects.filter(connection=m.connection, scope_key=m.scope_key)
        from .matching import associate
        for d in devices:
            if d.organization_id != m.organization_id:
                d.organization_id, d.asset, d.rmm_device, d.link_status = m.organization_id, None, None, ''
                d.link_note, d.link_candidates = '', []
                d.save()
                associate(d)
        MdmAlert.objects.filter(device__in=devices).update(organization_id=m.organization_id)
        _audit(request, m.connection, f'MDM scope "{m}" mapped to {m.organization or "no customer"}')
        messages.success(request, f'{m}: {m.organization or "not mapped"}.')
    return redirect('mdm:connection_list')


@login_required
@require(MANAGE)
def policy_edit(request, org_id):
    org = get_object_or_404(allowed_orgs(request.user, MANAGE), pk=org_id)
    instance = MdmPolicy.objects.filter(organization=org).first()
    base = instance or MdmPolicy.for_org(org)
    form = MdmPolicyForm(request.POST or None, instance=instance,
                         initial={f: getattr(base, f) for f in MdmPolicy.DEFAULTS})
    if request.method == 'POST' and form.is_valid():
        obj = form.save(commit=False)
        obj.organization = org
        obj.save()
        _audit(request, obj, f'Device-management policy saved for {org.name}')
        messages.success(request, f'Device-management policy saved for {org.name}.')
        return redirect('mdm:dashboard')
    return render(request, 'mdm/policy_form.html', _ctx(request, form=form, org=org))


# ---------------------------------------------------------------- leaver / joiner

@login_required
@require(VIEW)
def lifecycle(request, ticket_number):
    from psa.models import Ticket
    from . import lifecycle as lc
    ticket = Ticket.objects.select_related('organization', 'contact').filter(ticket_number=ticket_number).first()
    if ticket is None or not can_act_on(request.user, ticket.organization_id, VIEW):
        raise Http404()
    from psa.visibility import user_can_view_ticket
    if not user_can_view_ticket(request.user, ticket):
        raise Http404()
    kind, email, name = lc.suggested(ticket)
    if request.method == 'POST':
        form = LifecycleForm(request.POST)
        if form.is_valid():
            try:
                run, added = lc.add_steps(ticket, form.cleaned_data['kind'], form.cleaned_data['email'],
                                          user=request.user, name=form.cleaned_data['name'], request=request)
            except lc.LifecycleError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, f'Added {len(added)} checklist step(s) to {ticket.ticket_number}.'
                                 if added else 'Nothing to add: every device is already covered.')
                return redirect('mdm:lifecycle', ticket_number=ticket.ticket_number)
    else:
        form = LifecycleForm(initial={'kind': kind or 'leaver', 'email': email, 'name': name})
    show_email = (form['email'].value() or email or '').strip()
    devices = [device_row(d) for d in lc.devices_for(ticket, show_email)]
    return render(request, 'mdm/lifecycle.html', _ctx(
        request, ticket=ticket, form=form, devices=devices, email=show_email,
        runs=ticket.mdm_lifecycle_runs.all()))
