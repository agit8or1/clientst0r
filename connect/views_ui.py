"""
Administration → Integrations → Connected Applications.

  index            catalog, connections, pending approvals, kill switch
  connect_app      wizard (outbound): Connect Application → Verify Identity → Pair
  invite           inbound: invitation code + QR for the other app to enter
  request_review   inbound: compare the code, approve permissions, select customers
  detail           status, approve (outbound), customers, test, keys, activity,
                   rotate, suspend / resume (through testing), disconnect, revoke,
                   health and diagnostics, failed events (requeue), Network section
                   (this connection's source rules, observed sources, refusals);
                   network authorization (approve the other application's
                   address), the commit-gate test, staged permission changes (C3);
                   alerts: mute (time limited, never Security Blocked), one
                   ticket per incident, current incident (E)
  diagnostics      the diagnostics tab: a run step by step against the one
                   before it, run history, run now (E)
  diagnostics_export  redacted JSON / text of one run (manage, audited) (E)
  network          installation-level source allowlist, staged changes, test
                   an address, observe period (Quick Connect B1)
  change           approve / reject / roll back one staged network change

GET needs view_app_connections, POST manage_app_connections (MSP staff
only). Every page 404s while AGIT8OR_CONNECT_ENABLED is off. No page ever
renders a private key; a pairing code is shown once, when it is created.
"""
from __future__ import annotations

import functools

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from core.safe_redirect import safe_redirect
from accounts.permission_utils import user_has_perm
from agit8or_connect import pairing as sdk_pairing
from agit8or_connect.errors import ConnectError
from agit8or_connect.scopes import Catalog, RISKS

from . import catalog, identity, lifecycle, pairing
from audit.guard import audited_export

RISK_LABELS = {'read': 'Read', 'write': 'Change', 'high_risk': 'High risk — needs a second administrator',
               'admin': 'Administration — needs a second administrator'}
STEPS = ['Select application', 'Connect application', 'Verify identity', 'Pair', 'Approve permissions',
         'Select customers', 'Allow network access', 'Test connection', 'Complete']


def page(manage=False):
    def deco(fn):
        @login_required
        @functools.wraps(fn)
        def wrapper(request, *args, **kwargs):
            if not identity.enabled():
                raise Http404
            need = 'manage_app_connections' if (manage or request.method == 'POST') else 'view_app_connections'
            if not user_has_perm(request.user, need):
                raise PermissionDenied
            return fn(request, *args, **kwargs)
        return wrapper
    return deco


def _audit_first(request, what, object_id=None, **extra):
    """117.99: write the audit entry for a pairing decision before anything
    changes. None when written; otherwise the 117.10 503 answer (nothing done).
    The outcome is recorded in the Connect audit chain as before."""
    from audit.guard import AuditUnavailable, require_audit, unavailable_response
    try:
        data = {k: (str(v) if v is not None and not isinstance(v, (list, int, bool)) else v)
                for k, v in extra.items()}
        if object_id is not None:
            data['record'] = str(object_id)  # Connect ids are UUIDs
        require_audit('connect_pairing', request=request, user=request.user, action='update',
                      object_type='connect.pairing', object_repr=what[:255],
                      description=f'Connect: {what} requested', extra_data=dict(data, step=what))
    except AuditUnavailable:
        return unavailable_response(request)
    return None


def _ctx(request, **extra):
    from .models import InstallationIdentity
    ident = identity.get()
    out = {'identity': ident, 'can_manage': user_has_perm(request.user, 'manage_app_connections'),
           'kill_switch': InstallationIdentity.objects.filter(pk=ident.pk, kill_switch_engaged=True).exists(),
           'steps': STEPS, 'active_page': 'connect'}
    out.update(extra)
    return out


def _grouped(cat: Catalog, names=None):
    return [{'risk': r, 'label': RISK_LABELS[r], 'scopes': cat.grouped(names)[r]} for r in RISKS
            if cat.grouped(names)[r]]


def _orgs(request):
    from core.models import Organization
    return Organization.objects.filter(is_active=True).order_by('name') \
        if hasattr(Organization, 'is_active') else Organization.objects.order_by('name')


def _dashboard_rows(conns):
    """One row per connection for the dashboard, from local records only: a
    fixed number of grouped queries however many connections there are (no
    per-connection queries, and never a call to the other application)."""
    from django.db.models import Count, Max
    from .models import CustomerLink, InboundEvent, OutboundEvent, SyncConflict, TenantGrant
    from . import status
    ids = [c.pk for c in conns]

    def grouped(qs, **aggs):
        return {r['connection']: r for r in qs.filter(connection__in=ids).values('connection').annotate(**aggs)}

    grants = grouped(TenantGrant.objects.filter(active=True), n=Count('pk'))
    links = grouped(CustomerLink.objects.all(), n=Count('pk'))
    out = grouped(OutboundEvent.objects.all(), last=Max('delivered_at'))
    states = {}
    for r in OutboundEvent.objects.filter(connection__in=ids, status__in=(OutboundEvent.QUEUED,
                                                                          OutboundEvent.DEAD)) \
            .values('connection', 'status').annotate(n=Count('pk')):
        states[(r['connection'], r['status'])] = r['n']
    inbound = grouped(InboundEvent.objects.all(), last=Max('received_at'))
    sync_conflicts = grouped(SyncConflict.objects.filter(resolved_at__isnull=True), n=Count('pk'))
    from django.utils import timezone
    from . import sync_review
    now = timezone.now()
    rows = []
    for c in conns:
        rows.append({
            'conn': c, 'display': status.display(c),
            'label': catalog.app_type_label(c.remote_app_type),
            'icon': (catalog.APPLICATIONS_BY_TYPE.get(c.remote_app_type) or {}).get('icon', 'fa-plug'),
            'capabilities': sorted((c.negotiated_extensions or {}).items()),
            'grants': (grants.get(c.pk) or {}).get('n', 0),
            'links': (links.get(c.pk) or {}).get('n', 0),
            'queued': states.get((c.pk, OutboundEvent.QUEUED), 0),
            'dead': states.get((c.pk, OutboundEvent.DEAD), 0),
            'last_in': (inbound.get(c.pk) or {}).get('last'),
            'last_out': (out.get(c.pk) or {}).get('last'),
            'conflicts': (c.directory_last_counts or {}).get('conflict', 0),
            'sync_conflicts': (sync_conflicts.get(c.pk) or {}).get('n', 0),
            'cert': sync_review.certificate(c, now), 'compat': sync_review.compatibility(c),
        })
    return rows


@page()
def index(request):
    from .models import Connection, PairingInvitation, PairingRequest
    from . import status
    conns = list(Connection.objects.exclude(state=Connection.FAILED).order_by('remote_display_name'))
    for c in conns:
        c.display = status.display(c)
    return render(request, 'connect/index.html', _ctx(
        request, applications=catalog.APPLICATIONS, connections=conns, rows=_dashboard_rows(conns),
        failed=Connection.objects.filter(state=Connection.FAILED)[:10],
        pending=PairingRequest.objects.filter(status__in=(PairingRequest.PENDING, PairingRequest.AWAITING_SECOND))
        .select_related('connection'),
        invitations=PairingInvitation.objects.all()[:10], qc_enabled=_qc_on()))


def _qc_on():
    from . import quick_connect
    return quick_connect.enabled_here()


ROTATION_DAYS_ERROR = 'Key rotation must be a whole number of days between 7 and 365.'


def _rotation_days(raw):
    """Key rotation interval in days (7-365, default 90), or None when what
    was entered is not a whole number in range: the form shows an error
    instead of a server error (review I5)."""
    text = str(raw or '').strip()
    if not text:
        return 90
    try:
        days = int(text)
    except ValueError:
        return None
    return days if 7 <= days <= 365 else None


def _advanced(request):
    return {'allow_private': request.POST.get('allow_private') == 'on',
            'ca_pem': (request.POST.get('ca_pem') or '').strip()[:20000],
            'rotation_days': _rotation_days(request.POST.get('rotation_days'))}


@page()
def connect_app(request, app_type):
    app = catalog.APPLICATIONS_BY_TYPE.get(app_type)
    if app is None or app['status'] != 'available':
        raise Http404
    ctx = _ctx(request, app=app, step=1, url=request.POST.get('url', ''))
    problem = identity.public_url_problem()
    if problem:   # pairing would send this installation's address; refuse without it
        ctx.update(error=problem, not_configured=True)
        return render(request, 'connect/wizard.html', ctx)
    if request.method != 'POST':
        return render(request, 'connect/wizard.html', ctx)
    adv = _advanced(request)
    ctx.update(adv, peer_sources=request.POST.get('peer_sources', '')[:300])
    op = request.POST.get('op')
    if adv['rotation_days'] is None:
        ctx.update(error=ROTATION_DAYS_ERROR, rotation_days=request.POST.get('rotation_days', '')[:10])
        return render(request, 'connect/wizard.html', ctx, status=400)
    try:
        pv = pairing.preview_destination(request.POST.get('url', ''), allow_private=adv['allow_private'],
                                         ca_pem=adv['ca_pem'], user=request.user)
        ctx.update(destination=pv, dest_name=app['name'],
                   destination_addresses=request.POST.get('destination_addresses', '')[:600]
                   or ', '.join(pv.addresses))
        info = pairing.discover(request.POST.get('url', ''), allow_private=adv['allow_private'],
                                ca_pem=adv['ca_pem'], addresses=pv.addresses)
        if app_type != 'other' and info.app_type != app_type:
            raise pairing.PairingFailed(f'That address is a "{info.app_type}" application, not {app["name"]}.')
        ctx.update(step=2, info=info, groups=_grouped(info.catalog), defaults=info.catalog.default_set(),
                   organizations=_orgs(request))
        if op == 'pair':
            scopes = request.POST.getlist('scopes')
            refused = _audit_first(request, 'outbound pairing', None, app_type=info.app_type,
                                   scopes=sorted(scopes)[:100])
            if refused is not None:
                return refused
            orgs = list(_orgs(request).filter(pk__in=[int(x) for x in request.POST.getlist('orgs') if x.isdigit()]))
            conn = pairing.start_outbound(info, request.POST.get('pairing_secret', ''), requested_scopes=scopes,
                                          organizations=orgs, user=request.user,
                                          allow_private=adv['allow_private'], ca_pem=adv['ca_pem'],
                                          rotation_interval_days=adv['rotation_days'],
                                          peer_sources=request.POST.get('peer_sources', ''),
                                          private_sources=request.POST.get('private_sources') == 'on',
                                          destination_addresses=request.POST.get('destination_addresses', ''),
                                          spki_pin=(request.POST.get('spki_pin') or '').strip()[:60])
            messages.success(request, 'Pairing request sent. Compare the code below with the one the other '
                                      'application shows, then ask its administrator to approve.')
            return redirect('connect:detail', pk=conn.pk)
    except pairing.PairingFailed as e:
        ctx['error'] = e.message
    return render(request, 'connect/wizard.html', ctx)


def _qr_svg(text):
    import qrcode
    import qrcode.image.svg
    return qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, box_size=8).to_string().decode()


@page()
def invite(request):
    ctx = _ctx(request)
    problem = identity.public_url_problem()
    if problem:
        ctx['error'] = problem
        return render(request, 'connect/invite.html', ctx)
    if request.method == 'POST':
        refused = _audit_first(request, 'pairing invitation')
        if refused is not None:
            return refused
        try:
            inv, code = pairing.create_invitation(request.user, label=request.POST.get('label', ''),
                                                  peer_sources=request.POST.get('peer_sources', ''),
                                                  private_sources=request.POST.get('private_sources') == 'on')
        except pairing.PairingFailed as e:
            messages.error(request, e.message)
            return redirect('connect:index')
        ctx['sources'] = [{'network': r.network, 'installation_ok': _installation_allows(r.network)}
                          for r in inv.source_rules.all()]
        base = identity.configured_public_url()
        ctx.update(invitation=inv, code=code, discovery_url=base,
                   qr=_qr_svg(sdk_pairing.qr_payload(base, code, identity.installation_id())))
    return render(request, 'connect/invite.html', ctx)


def _parse_grants(request, allowed):
    """Rows of the customer table: org_<i> (our org pk), tenant_<i>, scope_<i>
    (multi). A row's scopes are limited to `allowed` (the connection-level
    selection), so unticking a permission above also removes it per customer."""
    allowed = set(allowed)
    out = []
    for i in range(min(int(request.POST.get('grant_rows') or 0), 500)):
        org = request.POST.get(f'org_{i}', '')
        tenant = (request.POST.get(f'tenant_{i}') or '').strip()
        if org.isdigit() and tenant:
            out.append((int(org), tenant, [x for x in request.POST.getlist(f'scope_{i}') if x in allowed]))
    return out


def _with_org_pk(rows):
    out = []
    for r in rows or []:
        r = dict(r)
        rt = str(r.get('remote_tenant') or '')
        r['org_pk'] = int(rt[4:]) if rt.startswith('org-') and rt[4:].isdigit() else None
        r.setdefault('id', str(r.get('local_tenant') or ''))   # the peer's id for that customer
        r.setdefault('label', '')
        out.append(r)
    return out


@page()
def request_review(request, pk):
    from .models import PairingRequest
    preq = get_object_or_404(PairingRequest.objects.select_related('connection'), pk=pk)
    conn = preq.connection
    asked = [s for s in conn.peer_requested_scopes if catalog.CATALOG.get(s)]
    ctx = _ctx(request, preq=preq, conn=conn, groups=_grouped(catalog.CATALOG, asked),
               unknown=[s for s in conn.peer_requested_scopes if not catalog.CATALOG.get(s)],
               organizations=_orgs(request), proposed=conn.proposed_tenants, step=4,
               duplicates=list(pairing.duplicate_connections(conn)) if preq.status == PairingRequest.PENDING else [],
               public_url_problem=identity.public_url_problem(),
               qc_grant=getattr(conn, 'qc_grant', None) if conn.qc_revision else None)
    if request.method == 'POST':
        try:
            if request.POST.get('op') == 'lookup':
                # An explicit administrator action (never on GET): contact the
                # address the code holder supplied and offer its permissions.
                if preq.status != PairingRequest.PENDING:
                    raise pairing.PairingFailed('This pairing request is no longer waiting for a decision.')
                if identity.kill_switch_engaged():
                    raise pairing.PairingFailed(pairing.FRIENDLY['kill_switch'], 'kill_switch')
                conn.allow_private_network = request.POST.get('allow_private') == 'on'
                conn.tls_ca_bundle = (request.POST.get('ca_pem') or '').strip()[:20000]
                pv = pairing.preview_destination(conn.base_url, allow_private=conn.allow_private_network,
                                                 ca_pem=conn.tls_ca_bundle, user=request.user)
                request.session[f'connect_dest_preview_{preq.pk}'] = {
                    'host': pv.host, 'port': pv.port, 'addresses': pv.addresses, 'cert_names': pv.cert_names,
                    'spki': pv.spki, 'error': pv.error}
                try:
                    pairing.refresh_remote_discovery(conn, addresses=pv.addresses)
                except ConnectError as e:
                    raise pairing.PairingFailed('Clientst0r could not look up the other application: '
                                                + pairing.friendly(e), e.code) from e
                conn.save(update_fields=['remote_endpoints', 'remote_catalog', 'remote_protocol_version',
                                         'remote_app_version', 'allow_private_network', 'tls_ca_bundle',
                                         'updated_at'])
                messages.success(request, 'Looked up the other application. Choose what Clientst0r asks in '
                                          'return, if anything.')
                return redirect('connect:request_review', pk=preq.pk)
            # 117.99: an approval or rejection writes its audit entry first.
            decision = 'reject' if request.POST.get('op') == 'reject' else 'approve'
            refused = _audit_first(request, f'inbound pairing {decision}', preq.pk, connection=conn.pk,
                                   scopes=sorted(request.POST.getlist('scopes'))[:100])
            if refused is not None:
                return refused
            if decision == 'reject':
                pairing.reject_inbound(preq, request.user)
                messages.info(request, 'Pairing rejected. The other application will be told.')
                return redirect('connect:index')
            change = pairing.approve_inbound(
                preq, scopes=request.POST.getlist('scopes'), grants=_parse_grants(request, request.POST.getlist('scopes')),
                requested_scopes=request.POST.getlist('requested_scopes'), user=request.user, request=request,
                allow_private=request.POST.get('allow_private') == 'on',
                ca_pem=(request.POST.get('ca_pem') or '').strip()[:20000],
                destination_addresses=request.POST.get('destination_addresses', ''),
                spki_pin=(request.POST.get('spki_pin') or '').strip()[:60])
            if change is not None:
                messages.warning(request, 'This approval needs a second administrator (high-risk permissions, '
                                          'or an installation id that is already connected here). Confirm the '
                                          'protected change, then another approver approves it.')
                return redirect('tech_access:change_detail', pk=change.pk)
            messages.success(request, 'Approved. The other application completes the pairing on its next check. '
                                      'The connection becomes active only after the connection test on this '
                                      'page passed' + (' (first allow its address for the connection).'
                                                       if conn.qc_revision else '.'))
            return redirect('connect:detail', pk=conn.pk)
        except pairing.PairingFailed as e:
            ctx['error'] = e.message
        conn.refresh_from_db()
    # GET never contacts the other application (QC-11): the "Look up the other
    # application" button posts op=lookup.
    if conn.remote_catalog:
        ctx['remote_groups'] = _grouped(pairing.catalog_for(conn))
    pv = request.session.get(f'connect_dest_preview_{preq.pk}')
    if pv:
        ctx.update(destination=pv, destination_addresses=request.POST.get('destination_addresses', '')[:600]
                   or ', '.join(pv.get('addresses', [])))
    ctx['dest_name'] = conn.remote_display_name or conn.remote_app_type
    return render(request, 'connect/request_review.html', ctx)


@page()
def detail(request, pk):
    from .models import Connection, ConnectAuditEvent
    conn = get_object_or_404(Connection, pk=pk)
    if request.method == 'POST':
        if request.POST.get('op', '') in ('propose_rule', 'propose_remove', 'approve_observed',
                                          'propose_destination'):
            _network_post(request, conn)
            return redirect('connect:detail', pk=conn.pk)
        return _detail_post(request, conn)
    cat = pairing.catalog_for(conn)
    activity = ConnectAuditEvent.objects.filter(connection_id=str(conn.pk))[:30]
    ctx = _ctx(request, conn=conn, keys=conn.keys.all()[:10], grants=conn.tenant_grants.select_related(
        'organization').order_by('-active', 'organization__name'), activity=activity,
        deliveries=conn.outbound_events.all()[:15], inbound=conn.inbound_events.all()[:15],
        inbound_groups=_grouped(catalog.CATALOG, conn.inbound_scopes),
        outbound_groups=_grouped(cat, conn.outbound_scopes),
        approve_groups=_grouped(catalog.CATALOG, [s for s in _requestable(conn) if catalog.CATALOG.get(s)]),
        organizations=_orgs(request), remote_grants=_with_org_pk(conn.remote_tenant_grants),
        qc_grant=getattr(conn, 'qc_grant', None) if conn.qc_revision else None,
        qc_invitation=getattr(conn, 'qc_invitation', None) if conn.qc_revision else None,
        step={Connection.AWAITING_REMOTE: 3, Connection.AWAITING_LOCAL: 4, Connection.AWAITING_SECOND: 4,
              Connection.AWAITING_NETWORK: 6, Connection.TESTING: 7,
              Connection.ACTIVE: 8}.get(conn.state, 0), **_network_ctx(conn), **_destination_ctx(conn),
        **_activation_ctx(conn), **_health_ctx(conn), **_alerts_ctx(conn))
    return render(request, 'connect/detail.html', ctx)


@page()
def diagnostics_page(request, pk):
    """Diagnostics tab: the selected run step by step (latest by default),
    compared with the run before it, the run history, run now and the
    redacted export. GET needs view_app_connections; running and exporting
    need manage_app_connections."""
    from .models import Connection
    from . import diagnostics, status
    conn = get_object_or_404(Connection, pk=pk)
    if request.method == 'POST':
        if request.POST.get('op') == 'diagnose':
            try:
                row = diagnostics.run(conn, request.user)
            except diagnostics.DiagnosticsRefused as e:
                messages.error(request, e.message)
                return redirect('connect:diagnostics', pk=conn.pk)
            (messages.success if row.result == 'pass' else messages.warning)(
                request, 'Diagnostics passed.' if row.result == 'pass' else
                'Diagnostics found a problem — see the steps below.')
            return safe_redirect(request, f'{request.path}?run={row.pk}')
        return redirect('connect:diagnostics', pk=conn.pk)
    history = list(conn.diagnostic_runs.select_related('run_by')[:50])
    selected = None
    run_pk = request.GET.get('run', '')
    if run_pk.isdigit():
        selected = conn.diagnostic_runs.filter(pk=int(run_pk)).first()
    if selected is None and history:
        selected = history[0]
    previous = (conn.diagnostic_runs.filter(started_at__lt=selected.started_at).first()
                if selected is not None else None)
    rows = []
    if selected is not None:
        before = {s.get('id'): s for s in (previous.steps if previous else [])}
        for s in selected.steps or []:
            p = before.get(s.get('id'))
            rows.append({**s, 'previous_status': p.get('status') if p else None,
                         'changed': bool(p and p.get('status') != s.get('status'))})
    gate_ok, gate_fail = diagnostics.gate(selected, conn) if selected is not None else (None, [])
    return render(request, 'connect/diagnostics.html', _ctx(
        request, conn=conn, display=status.display(conn), history=history, selected=selected, previous=previous,
        rows=rows, gate_ok=gate_ok, gate_failing=[f.get('id') for f in gate_fail],
        required=diagnostics.required_steps(conn)))


@page(manage=True)
@audited_export('connect_diagnostics_export', object_type='connect.DiagnosticRun')
def diagnostics_export(request, pk, run_pk):
    """Redacted JSON / text download of one run (audited)."""
    from django.http import HttpResponse
    from .models import Connection, DiagnosticRun
    from . import diagnostics
    conn = get_object_or_404(Connection, pk=pk)
    row = get_object_or_404(DiagnosticRun, pk=run_pk, connection=conn)
    fmt = 'text' if request.GET.get('format') == 'text' else 'json'
    name, ctype, body = diagnostics.export(row, request.user, fmt=fmt)
    resp = HttpResponse(body, content_type=ctype)
    resp['Content-Disposition'] = f'attachment; filename="{name}"'
    resp['Cache-Control'] = 'no-store'
    resp['X-Content-Type-Options'] = 'nosniff'
    return resp


def _requestable(conn):
    """Scopes the other application asked for, plus customers:discover when
    customer-directory/1 is negotiated (granting it is still a decision)."""
    from . import directory
    out = list(conn.peer_requested_scopes or [])
    if directory.negotiated(conn) and directory.SCOPE not in out:
        out.append(directory.SCOPE)
    return out


def _health_ctx(conn):
    """Displayed status, health dimensions, schedule and diagnostics (D)."""
    from .models import OutboundEvent
    from . import directory, health, status
    runs = list(conn.diagnostic_runs.all()[:2])
    dims = conn.health_dims or {}
    return {'display': status.display(conn),
            'dims': [{'id': d, 'label': {'transport': 'Network', 'tls': 'TLS and certificate',
                                         'authenticated': 'Authentication', 'authorised': 'Authorisation',
                                         'operational': 'Events'}[d], **(dims.get(d) or {})} for d in health.DIMS],
            'diag_latest': runs[0] if runs else None, 'diag_previous': runs[1] if len(runs) > 1 else None,
            'dead_letters': conn.outbound_events.filter(status=OutboundEvent.DEAD).order_by('-next_attempt_at')[:20],
            'failed_count': conn.outbound_events.filter(status=OutboundEvent.DEAD).count()
            if conn.state not in (conn.REVOKED, conn.FAILED) else 0,
            'directory_sync': conn.state == conn.ACTIVE and directory.negotiated(conn),
            'queued_count': conn.outbound_events.filter(status=OutboundEvent.QUEUED).count(),
            'cancelled_count': conn.outbound_events.filter(status=OutboundEvent.CANCELLED).count()}


def _alerts_ctx(conn):
    from django.utils import timezone
    from . import alerts, incidents
    return {'alert_mute_choices': alerts.MUTE_CHOICES,
            'alert_muted': bool(conn.alert_mute_until and conn.alert_mute_until > timezone.now()),
            'incident': incidents.current(conn),
            'recent_incidents': conn.incidents.all()[:5]}


def _activation_ctx(conn):
    from .models import ConnectChange, Connection
    from . import activation
    out = {'activation_hint': activation.status_hint(conn)}
    if conn.state == Connection.AWAITING_NETWORK:
        out['peer_networks'] = activation.suggested_networks(conn)
        out['peer_networks_text'] = '\n'.join(n['net'] for n in out['peer_networks'])
    out['approved_network_changes'] = ConnectChange.objects.filter(connection=conn, status=ConnectChange.APPROVED)
    if conn.state == Connection.ACTIVE:
        out['permission_groups'] = _grouped(catalog.CATALOG, [s for s in conn.peer_requested_scopes
                                                              if catalog.CATALOG.get(s)])
        out['permission_rows'] = [{'id': g.remote_tenant_id, 'label': g.organization.name, 'org_pk': g.organization_id}
                                  for g in conn.tenant_grants.filter(active=True).select_related('organization')]
    return out


def _detail_post(request, conn):
    from .models import TenantGrant
    op = request.POST.get('op', '')
    back = redirect('connect:detail', pk=conn.pk)
    try:
        if op == 'poll':
            status = pairing.poll(conn)
            {'pending': lambda: messages.info(request, 'Still waiting for the other administrator to approve.'),
             'approved': lambda: messages.success(request, 'Approved by the other application. Now approve '
                                                           'what it asks for here and select customers.'),
             'rejected': lambda: messages.error(request, 'The other application\'s administrator rejected '
                                                         'the pairing.')}.get(status, lambda: None)()
        elif op == 'approve_local':
            refused = _audit_first(request, 'pairing approval', conn.pk,
                                   scopes=sorted(request.POST.getlist('scopes'))[:100])
            if refused is not None:
                return refused
            change = pairing.approve_local(conn, scopes=request.POST.getlist('scopes'),
                                           grants=_parse_grants(request, request.POST.getlist('scopes')), user=request.user,
                                           request=request)
            if change is not None:
                messages.warning(request, 'High-risk permissions need a second administrator.')
                return redirect('tech_access:change_detail', pk=change.pk)
            messages.success(request, 'Connected. Run Test connection to check every part of the link.')
        elif op == 'approve_network':
            from django.core.exceptions import ValidationError
            from . import activation, source_policy
            try:
                _reauth(request)
                from tech_access.protected import has_fresh_auth
                if not has_fresh_auth(request):
                    raise _Refused('Re-enter your password to approve the other application\'s address.')
                change = activation.propose_peer_sources(
                    conn, request.POST.get('networks', ''), request.user,
                    purpose=request.POST.get('purpose', 'all'), private=request.POST.get('private') == 'on')
                pc = activation.approve_change(change, request)
            except (_Refused, ValidationError, source_policy.ChangeRefused) as e:
                messages.error(request, ' '.join(e.messages) if isinstance(e, ValidationError) else
                               getattr(e, 'message', str(e)))
                return back
            except activation.ActivationRefused as e:
                messages.error(request, e.message)
                return back
            if pc is not None:
                messages.warning(request, 'This address widens access (another address, a range or a private '
                                          'address): confirm the protected change, then a second administrator '
                                          'approves it. The connection test runs after that.')
                return redirect('tech_access:change_detail', pk=pc.pk)
            _commit_test(request, conn)
        elif op == 'commit_test':
            _commit_test(request, conn)
        elif op == 'propose_permissions':
            from . import permissions
            scopes = request.POST.getlist('scopes')
            try:
                ch = permissions.propose(conn, scopes=scopes, grants=_parse_grants(request, scopes), user=request.user,
                                         note=request.POST.get('note', ''))
            except permissions.PermissionChangeRefused as e:
                messages.error(request, e.message)
                return back
            messages.info(request, f'Permission change #{ch.pk} staged. Review what it gains and loses below, then '
                                   'approve it' + (' (a second administrator approves high-risk permissions).'
                                                   if ch.preview.get('second_admin') else '.'))
        elif op == 'test':
            report = lifecycle.test_connection(conn, request.user)
            (messages.success if report['ok'] else messages.warning)(
                request, 'All checks passed.' if report['ok'] else 'Some checks failed — see the report below.')
        elif op == 'retest':
            from tech_access.protected import has_fresh_auth
            from . import destinations
            try:
                _reauth(request)
            except _Refused as e:
                messages.error(request, str(e))
                return back
            if not has_fresh_auth(request):
                messages.error(request, 'Re-enter your password to retest a Security Blocked connection.')
                return back
            ok = destinations.retest(conn, request.user)
            conn.refresh_from_db()
            (messages.success if ok else messages.warning)(
                request, 'Retest passed; the connection is active again.' if ok else
                ('Still testing: the connection becomes active only when every check passes; it is retested '
                 'automatically for a while.' if conn.state == conn.TESTING else
                 'Still blocked: approve the new address first (for an address or certificate change), and every '
                 'check must pass.'))
        elif op == 'diagnose':
            from . import diagnostics
            try:
                row = diagnostics.run(conn, request.user)
            except diagnostics.DiagnosticsRefused as e:
                messages.error(request, e.message)
                return back
            (messages.success if row.result == 'pass' else messages.warning)(
                request, 'Diagnostics passed.' if row.result == 'pass' else
                'Diagnostics found a problem — see the steps below.')
        elif op in ('mute', 'unmute', 'alert_ticket'):
            from core.models import Organization
            from . import alerts
            try:
                if op == 'mute':
                    until = alerts.mute(conn, request.POST.get('hours'), request.user, request.POST.get('reason', ''))
                    messages.info(request, f'Alerts muted until {until:%Y-%m-%d %H:%M} UTC. Security Blocked is '
                                           'never muted: it still e-mails and raises a system warning.')
                elif op == 'unmute':
                    alerts.unmute(conn, request.user)
                    messages.info(request, 'Alerts are no longer muted.')
                else:
                    org_pk = request.POST.get('organization', '')
                    org = Organization.objects.filter(pk=org_pk).first() if org_pk.isdigit() else None
                    alerts.set_ticket_option(conn, request.POST.get('enabled') == 'on', org, request.user)
                    messages.info(request, 'Alert settings saved.')
            except alerts.MuteRefused as e:
                messages.error(request, str(e))
            return back
        elif op == 'requeue':
            from .models import OutboundEvent
            from . import events
            ev = get_object_or_404(OutboundEvent, pk=request.POST.get('event'), connection=conn)
            events.requeue(ev, request.user)
            messages.info(request, 'Requeued with the same event id; it is delivered in order with the rest.')
        elif op == 'sync':
            # 79.74: "Synchronize now" = one customer directory preview (reviewed,
            # nothing is imported by it).
            from . import directory
            if conn.state != conn.ACTIVE or not directory.negotiated(conn):
                messages.warning(request, 'Synchronization needs an active connection whose other application '
                                          'offers customer directory sharing.')
                return back
            refused = _audit_first(request, 'directory synchronize now', conn.pk)
            if refused is not None:
                return refused
            pv = directory.preview(conn, request.user)
            if pv.error:
                messages.warning(request, f'Synchronization failed: {pv.error}')
            else:
                messages.success(request, 'Synchronized: review the result under Customers.')
        elif op == 'retry_failed':
            from .models import OutboundEvent
            from . import events
            refused = _audit_first(request, 'retry failed events', conn.pk)
            if refused is not None:
                return refused
            n = 0
            for ev in conn.outbound_events.filter(status=OutboundEvent.DEAD).select_related('connection')[:500]:
                events.requeue(ev, request.user)
                n += 1
            messages.info(request, f'{n} failed event(s) requeued with their original ids.' if n else
                                   'There are no failed events.')
        elif op == 'rotate':
            ok = lifecycle.rotate(conn, request.user)
            (messages.success if ok else messages.warning)(
                request, 'New key in use; the old key is accepted until the overlap ends.' if ok else
                'The other application did not accept the new key. The current key stays in use.')
        elif op == 'suspend':
            lifecycle.suspend(conn, request.user)
            messages.info(request, 'Suspended. Nothing is exchanged until you resume it.')
        elif op == 'resume':
            # Undoing a suspension (by hand, by the kill switch or for a
            # security reason) needs a fresh re-authentication, like retest
            # (security review L3, 2026-12-08).
            if not _fresh_or_refuse(request, 'Re-enter your password to resume this connection.'):
                return back
            lifecycle.resume(conn, request.user)
            conn.refresh_from_db()
            if conn.state == conn.ACTIVE:
                messages.success(request, 'Resumed: every check passed and the connection is active again.')
            else:
                messages.warning(request, 'Resuming: the connection test has not passed yet, so it stays in '
                                          'Testing and is retested automatically. See the last test below.')
        elif op == 'disconnect':
            notified = lifecycle.disconnect(conn, request.user)
            messages.info(request, 'Disconnected. Customer records and history are kept.' +
                          ('' if notified else ' The other application could not be told; revoke it there too.'))
        elif op == 'revoke':
            lifecycle.revoke(conn, request.user)
            messages.warning(request, 'Revoked immediately. Customer records and history are kept.')
        elif op == 'revoke_grant':
            g = get_object_or_404(TenantGrant, pk=request.POST.get('grant'), connection=conn)
            lifecycle.revoke_grant(g, request.user)
            messages.info(request, f'{g.organization.name} is no longer reachable through this connection.')
        elif op == 'add_grant':
            # A new customer is a permission change: staged, previewed and
            # approved like any other (C3), never applied directly.
            from . import permissions
            if conn.state != conn.ACTIVE:
                raise pairing.PairingFailed('Customers can be added only to an active connection.')
            current = [(g.organization_id, g.remote_tenant_id, list(g.scopes or []))
                       for g in conn.tenant_grants.filter(active=True)]
            try:
                ch = permissions.propose(conn, scopes=conn.inbound_scopes,
                                         grants=current + _parse_grants(request, conn.inbound_scopes),
                                         user=request.user, note='Add a customer')
            except permissions.PermissionChangeRefused as e:
                raise pairing.PairingFailed(e.message)
            messages.info(request, f'Change #{ch.pk} staged: approve it below to grant the customer.')
        else:
            raise Http404
    except pairing.PairingFailed as e:
        messages.error(request, e.message)
    except ConnectError as e:
        messages.error(request, pairing.friendly(e))
    return back


@page(manage=True)
@require_POST
def kill_switch(request):
    if request.POST.get('op') == 'release':
        if not _fresh_or_refuse(request, 'Re-enter your password to release the kill switch.'):
            return redirect('connect:index')
        lifecycle.release_kill_switch(request.user)
        messages.success(request, 'Kill switch released. Resume each connection you want back.')
    else:
        n = lifecycle.engage_kill_switch(request.user)
        messages.warning(request, f'Kill switch engaged: {n} connection(s) suspended, every Connect API call '
                                  'is refused.')
    return redirect('connect:index')


# --- Network: source rules (Quick Connect B1) ------------------------------------------

def _installation_allows(network) -> bool:
    from . import source_policy
    return source_policy.installation_allows(network)


def _reauth(request):
    """Inline re-authentication for approving network changes."""
    password = request.POST.get('password', '')
    if password:
        from tech_access.protected import reauthenticate
        error = reauthenticate(request, password, request.POST.get('otp', ''))
        if error:
            raise _Refused(error)


class _Refused(Exception):
    pass


def _fresh_or_refuse(request, message) -> bool:
    """Inline password (and authenticator code) or a re-authentication in
    the last few minutes; otherwise an error message and False."""
    from tech_access.protected import has_fresh_auth
    try:
        _reauth(request)
    except _Refused as e:
        messages.error(request, str(e))
        return False
    if not has_fresh_auth(request):
        messages.error(request, message)
        return False
    return True


def _entry_from_post(request, layer, connection=None):
    from datetime import timedelta
    from django.utils import timezone
    hours = request.POST.get('expires_hours', '').strip()
    expires = None
    if hours:
        try:
            expires = timezone.now() + timedelta(hours=max(1, min(24 * 90, int(hours))))
        except ValueError:
            raise _Refused('Expiry must be a number of hours.')
    return {'layer': layer, 'connection': str(connection.pk) if connection else '',
            'network': request.POST.get('network', ''), 'action': request.POST.get('action', 'allow'),
            'private': request.POST.get('private') == 'on', 'purpose': 'all', 'expires_at': expires,
            'description': request.POST.get('description', '')}


def _network_post(request, connection=None):
    """Shared POST handling for the Network page and a connection's Network
    section. Returns None (caller redirects)."""
    from django.core.exceptions import ValidationError
    from .models import SourceRule
    from . import source_policy
    op = request.POST.get('op', '')
    layer = SourceRule.CONNECTION if connection is not None else SourceRule.INSTALLATION
    try:
        if op == 'propose_rule':
            change = source_policy.propose(add=[_entry_from_post(request, layer, connection)], user=request.user,
                                           connection=connection, note=request.POST.get('description', ''))
            messages.info(request, f'Change #{change.pk} staged. Review the preview below and approve it.')
        elif op == 'propose_remove':
            rule = get_object_or_404(SourceRule, pk=request.POST.get('rule'), layer=layer,
                                     connection=connection, status__in=(SourceRule.ACTIVE, SourceRule.TEMPORARY))
            change = source_policy.propose(remove=[rule.pk], user=request.user, connection=connection)
            messages.info(request, f'Change #{change.pk} staged (removes {rule.network}).')
        elif op == 'approve_observed' and connection is not None:
            obs = get_object_or_404(SourceRule, pk=request.POST.get('rule'), connection=connection,
                                    status=SourceRule.OBSERVED)
            add = [{'layer': SourceRule.CONNECTION, 'connection': str(connection.pk), 'network': obs.network,
                    'private': request.POST.get('private') == 'on', 'description': 'Approved observed address'}]
            if not _installation_allows(obs.network):
                add.append({'layer': SourceRule.INSTALLATION, 'network': obs.network,
                            'private': request.POST.get('private') == 'on',
                            'description': f'Observed for {connection.remote_display_name or connection.pk}'})
            change = source_policy.propose(add=add, user=request.user, connection=connection,
                                           note='Approve observed address')
            messages.info(request, f'Change #{change.pk} staged. It widens access, so a second administrator '
                                   'approves it.')
        elif op == 'propose_destination' and connection is not None:
            from . import destinations
            change = destinations.propose_change(connection, request.POST.get('destination_addresses', ''),
                                                 request.user,
                                                 private=request.POST.get('private_destination') == 'on')
            messages.info(request, f'Destination change #{change.pk} staged. Review it below and approve it'
                                   + (' (a second administrator approves a private address or a range).'
                                      if change.widening else '.'))
        elif op == 'set_egress' and connection is None:
            from . import quick_connect
            quick_connect.set_own_egress(quick_connect.parse_egress_text(request.POST.get('egress', '')),
                                         request.user)
            messages.success(request, 'Egress address saved.')
        elif op in ('qc_on', 'qc_off') and connection is None:
            from . import quick_connect
            if op == 'qc_on':
                _reauth(request)
                from tech_access.protected import has_fresh_auth
                if not has_fresh_auth(request):
                    raise _Refused('Re-enter your password to turn Quick Connect on.')
            quick_connect.set_enabled(op == 'qc_on', request.user)
            messages.success(request, 'Quick Connect is ' + ('on.' if op == 'qc_on' else 'off.'))
        elif op in ('qc_port_add', 'qc_port_remove') and connection is None:
            # 79.28: another initiator port needs a second administrator;
            # removing one narrows and applies at once. Both need a fresh password.
            from . import qc_ports
            _reauth(request)
            try:
                if op == 'qc_port_add':
                    pc = qc_ports.propose_add(request.POST.get('port', ''), request)
                    messages.info(request, f'Waiting for a second administrator to approve it (protected change '
                                           f'#{pc.pk}). Until then the port is not accepted.')
                else:
                    port = qc_ports.remove(request.POST.get('port', ''), request)
                    messages.success(request, f'Quick Connect no longer accepts initiators on port {port}.')
            except qc_ports.PortRefused as e:
                raise _Refused(e.message)
        elif op == 'enforce' and connection is None:
            _reauth(request)
            from tech_access.protected import has_fresh_auth
            if not has_fresh_auth(request):
                raise _Refused('Re-enter your password to end the observe period.')
            source_policy.enforce_now(request.user)
            messages.warning(request, 'Source rules are enforced now for every connection.')
        else:
            raise Http404
    except ValidationError as e:
        messages.error(request, ' '.join(e.messages))
    except (_Refused, source_policy.ChangeRefused) as e:
        messages.error(request, str(e) if isinstance(e, _Refused) else e.message)
    return None


def _commit_test(request, conn):
    from . import activation
    try:
        report = activation.run_commit_test(conn, request.user)
    except activation.ActivationRefused as e:
        messages.error(request, e.message)
        return
    conn.refresh_from_db()
    if conn.state == conn.ACTIVE:
        messages.success(request, 'Every check passed. The connection is active.')
    else:
        messages.warning(request, report.get('commit_error') or conn.last_error or
                         'Some checks failed — see the report below. Nothing was activated.')


def _destination_ctx(conn):
    from . import destinations
    d = destinations.get(conn)
    ev = conn.security_block_detail or {}
    return {'dest': d, 'block_message': destinations.message(conn.security_block_code, conn, ev)
            if conn.security_block_code else '',
            'suggested_addresses': ', '.join(ev.get('addresses', [])) if conn.state == conn.SECURITY_BLOCKED
            else ', '.join(d.nets if d else [])}


def _network_ctx(connection=None):
    from .models import ConnectChange, SourceRule
    from . import source_policy
    rules = SourceRule.objects.filter(connection=connection) if connection is not None else \
        SourceRule.objects.filter(layer=SourceRule.INSTALLATION)
    changes = ConnectChange.objects.filter(connection=connection) if connection is not None else \
        ConnectChange.objects.filter(connection__isnull=True)
    return {'source_rules': rules.filter(status__in=(SourceRule.ACTIVE, SourceRule.TEMPORARY)).order_by(
                'action', 'network'),
            'observed': rules.filter(status=SourceRule.OBSERVED).order_by('-last_matched_at'),
            'staged_changes': changes.filter(status__in=(ConnectChange.STAGED, ConnectChange.AWAITING_SECOND)),
            'applied_changes': changes.filter(status__in=(ConnectChange.APPLIED, ConnectChange.ROLLED_BACK))[:10],
            'refusals': source_policy.recent_refusals(connection),
            'observe': source_policy.observe_status(),
            'qc_ports': _qc_ports() if connection is None else []}


def _qc_ports():
    from . import qc_ports
    return qc_ports.approved_ports()


@page()
def network(request):
    from . import source_policy
    if request.method == 'POST':
        _network_post(request)
        return redirect('connect:network')
    ctx = _ctx(request, **_network_ctx())
    ip = request.GET.get('test_ip', '').strip()
    if ip:
        from django.core.exceptions import ValidationError
        try:
            ctx['test_result'] = source_policy.test_address(ip, request.GET.get('test_connection', ''))
        except ValidationError as e:
            ctx['test_error'] = ' '.join(e.messages)
        except source_policy.PolicyUnavailable:
            ctx['test_error'] = 'The policy could not be loaded.'
    from .models import Connection
    ctx['connections'] = Connection.objects.exclude(state__in=(Connection.REVOKED, Connection.FAILED))
    return render(request, 'connect/network.html', ctx)


@page(manage=True)
@require_POST
def change(request, pk):
    from .models import ConnectChange
    from . import source_policy
    ch = get_object_or_404(ConnectChange, pk=pk)
    back = redirect('connect:detail', pk=ch.connection_id) if ch.connection_id else redirect('connect:network')
    op = request.POST.get('op')
    try:
        _reauth(request)
        if ch.kind == ConnectChange.DESTINATION:
            from . import destinations
            mod = destinations
        elif ch.kind == ConnectChange.PERMISSIONS:
            from . import permissions
            mod = permissions
        else:
            mod = source_policy
        if op == 'approve':
            pc = mod.approve(ch, request)
            if pc is not None:
                messages.warning(request, 'This change widens access: confirm the protected change, then a second '
                                          'administrator approves it.')
                return redirect('tech_access:change_detail', pk=pc.pk)
            ch.refresh_from_db()
            messages.success(request, f'Change #{ch.pk} ' + ('approved.' if ch.status == ConnectChange.APPROVED
                                                                else 'applied.'))
            if ch.status == ConnectChange.APPROVED and ch.connection_id:
                _commit_test(request, ch.connection)
            if ch.kind == ConnectChange.DESTINATION and ch.connection_id:
                from . import destinations
                if destinations.retest(ch.connection, request.user):
                    messages.success(request, 'Retest passed: the connection is active again.')
        elif op == 'reject':
            mod.reject(ch, request.user)
            messages.info(request, f'Change #{ch.pk} rejected.')
        elif op == 'rollback' and ch.kind in (ConnectChange.SOURCE_RULES, ConnectChange.PERMISSIONS):
            rb = mod.rollback(ch, request)
            messages.info(request, f'Rolled back (change #{rb.pk}). Rollback only ever narrows access.')
        else:
            raise Http404
    except (_Refused, source_policy.ChangeRefused) as e:
        messages.error(request, str(e) if isinstance(e, _Refused) else e.message)
    return back
