"""Customer synchronization wizard (customer-directory/1) and the hub view.

Connected Applications → a connection → Customers:

1. Import customers from the connected application (preview → decisions).
2. Populate the connected application with local customers (export selection).
3. Link existing customers (the import preview's new rows, with suggestions).
4. Review unmapped customers (remote rows without a link; local companies
   not linked on this connection).
5. Review synchronization conflicts.
6. Configure ongoing synchronization (scheduled previews, name authority).

Every decision is an administrator's (manage_app_connections) and is audited
before anything changes. Creating or linking a company never grants
operational access: that stays on the connection's permission page.
"""
from __future__ import annotations

from django.contrib import messages
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render

from . import catalog, directory, hub
from .views_ui import _audit_first, _ctx, page

VIEWS = {'all': 'All rows', 'attention': 'Needs a decision', 'link': 'Link existing customers',
         'unmapped': 'Unmapped customers', 'conflicts': 'Conflicts'}


def _conn(pk):
    from .models import Connection
    return get_object_or_404(Connection.objects.exclude(state=Connection.FAILED), pk=pk)


def _filter(rows, view):
    if view == 'attention':
        return [r for r in rows if r['attention']]
    if view == 'link':
        return [r for r in rows if r['action'] == 'new' and r['suggestions']]
    if view == 'unmapped':
        return [r for r in rows if r['action'] == 'new']
    if view == 'conflicts':
        return [r for r in rows if r['action'] in ('conflict', 'rename')]
    return rows



def _to_preview(conn, pv):
    from django.urls import reverse
    return redirect(reverse('connect:directory_import', args=[conn.pk]) + f'?preview={pv.pk}')

@page()
def home(request, pk):
    from .models import CustomerLink, DirectoryExportSelection, DirectoryPreview
    conn = _conn(pk)
    latest = DirectoryPreview.objects.filter(connection=conn).first()
    links = CustomerLink.objects.filter(connection=conn).select_related('organization')
    unlinked_local = _unlinked_local(conn)
    return render(request, 'connect/directory_home.html', _ctx(
        request, conn=conn, negotiated=directory.negotiated(conn), latest=latest,
        link_count=links.count(), offered=DirectoryExportSelection.objects.filter(connection=conn).count(),
        holds_scope=directory.SCOPE in (conn.outbound_scopes or []),
        grants_scope=directory.SCOPE in (conn.inbound_scopes or []),
        unlinked_local=unlinked_local[:25], unlinked_local_count=len(unlinked_local),
        app_label=catalog.app_type_label(conn.remote_app_type)))


def _unlinked_local(conn):
    from core.models import Organization
    from .models import CustomerLink
    linked = CustomerLink.objects.filter(connection=conn).values_list('organization_id', flat=True)
    return list(Organization.objects.filter(is_active=True).exclude(pk__in=linked).order_by('name')
                .values('pk', 'name'))


@page()
def check(request, pk):
    """Re-read the other application's identity-checked discovery document
    and store the negotiated extensions (connections paired before
    customer-directory/1 existed)."""
    from agit8or_connect.errors import ConnectError
    from . import pairing
    conn = _conn(pk)
    if request.method != 'POST':
        return redirect('connect:directory', pk=conn.pk)
    refused = _audit_first(request, 'directory capability check', conn.pk)
    if refused:
        return refused
    try:
        pairing.refresh_remote_discovery(conn)
        conn.save(update_fields=['remote_endpoints', 'remote_catalog', 'remote_protocol_version',
                                 'remote_app_version', 'negotiated_extensions', 'negotiated_at', 'updated_at'])
    except ConnectError as e:
        messages.error(request, 'Could not read the other application\'s capabilities: ' + pairing.friendly(e))
        return redirect('connect:directory', pk=conn.pk)
    if directory.negotiated(conn):
        messages.success(request, 'Customer directory sharing (customer-directory/1) is available on this '
                                  'connection.')
    else:
        messages.warning(request, 'The other application does not offer customer directory sharing yet.')
    return redirect('connect:directory', pk=conn.pk)


@page()
def import_view(request, pk):
    from .models import DirectoryPreview
    conn = _conn(pk)
    if request.method == 'POST':
        op = request.POST.get('op', '')
        if op == 'fetch':
            refused = _audit_first(request, 'directory preview', conn.pk)
            if refused:
                return refused
            pv = directory.preview(conn, request.user)
            if pv.error:
                messages.error(request, pv.error)
            return _to_preview(conn, pv)
        if op == 'apply':
            return _apply(request, conn)
    view = request.GET.get('view', 'attention') if request.GET.get('view') in VIEWS else 'attention'
    pv = None
    if request.GET.get('preview'):
        pv = DirectoryPreview.objects.filter(connection=conn, pk=_uuid(request.GET['preview'])).first()
    pv = pv or DirectoryPreview.objects.filter(connection=conn).first()
    rows = _filter(pv.rows if pv else [], view)
    pager = Paginator(rows, 100).get_page(request.GET.get('page'))
    return render(request, 'connect/directory_import.html', _ctx(
        request, conn=conn, preview=pv, rows=pager, view=view, views=VIEWS,
        stale=bool(pv and (pv.applied_at or _expired(pv))), negotiated=directory.negotiated(conn),
        app_label=catalog.app_type_label(conn.remote_app_type)))


def _uuid(value):
    import uuid
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def _expired(pv):
    from django.utils import timezone
    return timezone.now() - pv.created_at > directory.PREVIEW_TTL


def _apply(request, conn):
    from .models import DirectoryPreview
    pv = get_object_or_404(DirectoryPreview, connection=conn, pk=_uuid(request.POST.get('preview')))
    decisions = _decisions(request)
    if not any(d['action'] != 'skip' for d in decisions):
        messages.info(request, 'Nothing selected: every row was left at Skip.')
        return _to_preview(conn, pv)
    if request.POST.get('confirm') != 'yes':
        messages.error(request, 'Review the changes and confirm them before applying.')
        return _to_preview(conn, pv)
    counts = {a: sum(1 for d in decisions if d['action'] == a) for a in directory.DECISIONS}
    refused = _audit_first(request, 'directory apply', conn.pk, **{k: v for k, v in counts.items() if v})
    if refused:
        return refused
    try:
        out = directory.apply(conn, pv, decisions, request.user)
    except directory.DirectoryError as e:
        messages.error(request, str(e))
        return _to_preview(conn, pv)
    _apply_message(request, out)
    return _to_preview(conn, directory.preview(conn, request.user))


def _decisions(request) -> list:
    decisions = []
    for key in request.POST.getlist('key')[:directory.MAX_BATCH + 1]:
        action = request.POST.get(f'action_{key}', 'skip')
        local_id = request.POST.get(f'local_{key}', '')
        typed = (request.POST.get(f'linkname_{key}') or '').strip()[:255]
        if action == 'link' and not local_id and typed:
            # The administrator typed the exact name of the company to link:
            # an explicit choice, resolved only by an exact (case-insensitive) match.
            from core.models import Organization
            found = list(Organization.objects.filter(name__iexact=typed).values_list('pk', flat=True)[:2])
            local_id = str(found[0]) if len(found) == 1 else ''
        decisions.append({'key': key, 'action': action, 'local_id': local_id,
                          'local_name': request.POST.get(f'name_{key}', '')})
    return decisions


def _apply_message(request, out):
    msg = f"Applied {out['applied']} decision(s)."
    if out['stale']:
        msg += f" {out['stale']} changed since the preview and were not applied: fetch a new preview."
    if out['name_taken']:
        msg += (f" {out['name_taken']} could not use the proposed name because another company already has "
                f"it: enter a different local name or link the existing company.")
    (messages.warning if out['stale'] or out['name_taken'] else messages.success)(request, msg)


@page()
def offer(request, pk):
    """Populate the connected application: the explicit export selection."""
    from core.models import Organization
    from .models import DirectoryExportSelection
    conn = _conn(pk)
    blocked = directory.imported_from(conn)
    if request.method == 'POST':
        ids = [i for i in request.POST.getlist('org') if i.isdigit()]
        refused = _audit_first(request, 'directory export selection', conn.pk, offered=len(ids))
        if refused:
            return refused
        try:
            c = directory.set_export_selection(conn, ids, request.user)
            messages.success(request, f"{c['offered']} compan{'y' if c['offered'] == 1 else 'ies'} offered to "
                                      f"{catalog.app_type_label(conn.remote_app_type)} "
                                      f"({c['added']} added, {c['removed']} removed).")
        except directory.DirectoryError as e:
            messages.error(request, str(e))
        return redirect('connect:directory_offer', pk=conn.pk)
    q = (request.GET.get('q') or '').strip()[:100]
    orgs = Organization.objects.filter(is_active=True).order_by('name')
    if q:
        orgs = orgs.filter(name__icontains=q)
    selected = set(DirectoryExportSelection.objects.filter(connection=conn).values_list('organization_id',
                                                                                         flat=True))
    rows = [{'pk': o.pk, 'name': o.name, 'selected': o.pk in selected, 'blocked': o.pk in blocked}
            for o in orgs[:2000]]
    return render(request, 'connect/directory_offer.html', _ctx(
        request, conn=conn, rows=rows, q=q, selected=len(selected), max_batch=directory.MAX_BATCH,
        grants_scope=directory.SCOPE in (conn.inbound_scopes or []), negotiated=directory.negotiated(conn),
        app_label=catalog.app_type_label(conn.remote_app_type)))


@page()
def settings_view(request, pk):
    """Ongoing synchronization: scheduled previews and the name authority."""
    from .models import Connection, CustomerLink
    conn = _conn(pk)
    if request.method == 'POST':
        refused = _audit_first(request, 'directory sync settings', conn.pk)
        if refused:
            return refused
        op = request.POST.get('op', 'schedule')
        if op == 'authority':
            n = directory.set_authority(conn, request.POST.get('link'), request.POST.get('authority'),
                                        request.user)
            messages.success(request, 'Name authority updated.' if n else 'Nothing changed.')
            return redirect('connect:directory_settings', pk=conn.pk)
        try:
            hours = int(request.POST.get('hours') or 0)
        except ValueError:
            hours = -1
        authority = request.POST.get('authority', 'hub')
        if op == 'tickets':
            from . import audit_log, profiles
            if profiles.profile_id(conn) is None:
                messages.error(request, 'This connection has not negotiated a status profile.')
                return redirect('connect:directory_settings', pk=conn.pk)
            on = request.POST.get('profile_tickets') == 'on'
            Connection.objects.filter(pk=conn.pk).update(profile_tickets=on)
            audit_log.record('profile.tickets', 'ok', connection=conn, user=request.user, detail={'enabled': on})
            messages.success(request, 'Tickets for reported incidents turned ' + ('on.' if on else 'off.'))
            return redirect('connect:directory_settings', pk=conn.pk)
        if hours not in (0, 1, 6, 12, 24, 168) or authority not in ('hub', 'peer'):
            messages.error(request, 'Choose one of the offered intervals and name authorities.')
            return redirect('connect:directory_settings', pk=conn.pk)
        from django.utils import timezone
        Connection.objects.filter(pk=conn.pk).update(
            directory_preview_hours=hours, directory_default_authority=authority,
            directory_next_preview_at=timezone.now() if hours else None)
        from . import audit_log
        audit_log.record('directory.settings', 'ok', connection=conn, user=request.user,
                         detail={'hours': hours, 'authority': authority})
        messages.success(request, 'Synchronization settings saved.')
        return redirect('connect:directory_settings', pk=conn.pk)
    from . import profiles
    links = CustomerLink.objects.filter(connection=conn).select_related('organization')
    pager = Paginator(links, 100).get_page(request.GET.get('page'))
    return render(request, 'connect/directory_settings.html', _ctx(
        request, conn=conn, links=pager, intervals=[(0, 'Manual only'), (1, 'Every hour'), (6, 'Every 6 hours'),
                                                    (12, 'Every 12 hours'), (24, 'Daily'), (168, 'Weekly')],
        app_label=catalog.app_type_label(conn.remote_app_type), profile=profiles.profile_id(conn),
        profile_types=profiles.inbound_types(conn)))


@page()
def hub_view(request):
    """Organizations with connected-application relationships, limited to the
    customers this user may reach."""
    from core.tenancy import accessible_org_ids
    rows = hub.organization_rows(within=accessible_org_ids(request))
    q = (request.GET.get('q') or '').strip()[:100].casefold()
    if q:
        rows = [r for r in rows if q in r['org'].name.casefold()]
    pager = Paginator(rows, 50).get_page(request.GET.get('page'))
    return render(request, 'connect/hub.html', _ctx(request, rows=pager, q=request.GET.get('q', '')[:100],
                                                      summary=hub.summary(), apps=hub.HUB_APPS,
                                                      app_names=hub.APP_NAMES))


@page()
def hub_org(request, org_id):
    from core.models import Organization
    from core.tenancy import accessible_org_ids
    allowed = accessible_org_ids(request)
    if allowed is not None and org_id not in allowed:
        raise Http404          # another customer's page: indistinguishable from a missing one
    org = get_object_or_404(Organization, pk=org_id)
    rows = hub.organization_rows([org.pk])
    return render(request, 'connect/hub_org.html', _ctx(request, org=org, row=rows[0] if rows else None,
                                                          apps=hub.HUB_APPS, app_names=hub.APP_NAMES))
