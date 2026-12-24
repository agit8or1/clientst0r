"""Connected Applications → a connection → Synchronization.

  sync_report       reconciliation: current / stale / disconnected /
                    conflicting reported rows per schema, last successful
                    synchronization; CSV export (audited)
  sync_conflicts    conflicts of the connection (open / resolved / all)
  sync_conflict     one conflict side by side; resolve: keep local, accept
                    the other application's value, dismiss
  sync_subjects     reported devices and backup clients with suggested
                    local records (external id or serial, never a name);
                    link or leave unlinked

GET needs view_app_connections, POST manage_app_connections (``page``).
Every row is limited to the customers the user may reach
(core.tenancy.accessible_org_ids); another customer's row is a 404.
Every decision is written to the audit log before anything changes.
"""
from __future__ import annotations

from django.contrib import messages
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from audit.guard import audited_export

from . import catalog, sync_review
from .views_ui import _audit_first, _ctx, page


def _conn(pk):
    from .models import Connection
    return get_object_or_404(Connection.objects.exclude(state__in=(Connection.FAILED,
                                                                   Connection.PENDING_PAIRING)), pk=pk)


def _orgs(request):
    from core.tenancy import accessible_org_ids
    return accessible_org_ids(request)


def _base(request, conn, tab, **extra):
    return _ctx(request, conn=conn, tab=tab, app_label=catalog.app_type_label(conn.remote_app_type), **extra)


@page()
def sync_report(request, pk):
    conn = _conn(pk)
    org_ids = _orgs(request)
    return render(request, 'connect/sync_report.html', _base(
        request, conn, 'report', report=sync_review.report(conn, org_ids),
        cert=sync_review.certificate(conn), compat=sync_review.compatibility(conn)))


@page()
@audited_export('connect_sync_reconciliation_export', object_type='connect.ProfileState')
def sync_report_csv(request, pk):
    from core import csv_safe
    conn = _conn(pk)
    resp = HttpResponse(content_type='text/csv; charset=utf-8')
    resp['Content-Disposition'] = f'attachment; filename="reconciliation-{conn.pk}.csv"'
    resp['Cache-Control'] = 'no-store'
    resp['X-Content-Type-Options'] = 'nosniff'
    w = csv_safe.writer(resp)
    for row in sync_review.csv_rows(conn, _orgs(request)):
        w.writerow(row)
    return resp


@page()
def sync_conflicts(request, pk):
    conn = _conn(pk)
    view = request.GET.get('view', 'open')
    view = view if view in ('open', 'resolved', 'all') else 'open'
    rows = Paginator(sync_review.conflicts(conn, _orgs(request), view=view), 50).get_page(request.GET.get('page'))
    return render(request, 'connect/sync_conflicts.html', _base(request, conn, 'conflicts', rows=rows, view=view))


@page()
def sync_conflict(request, pk, cid):
    conn = _conn(pk)
    org_ids = _orgs(request)
    c = sync_review.conflict_for(conn, cid, org_ids)
    if c is None:
        raise Http404               # another customer's conflict: indistinguishable from a missing one
    if request.method == 'POST':
        resolution = request.POST.get('resolution', '')
        refused = _audit_first(request, f'resolve synchronization conflict ({resolution})'[:120], conn.pk,
                               conflict=c.pk, organization=c.organization_id)
        if refused:
            return refused
        try:
            messages.success(request, sync_review.resolve(c.pk, resolution, request.user,
                                                          note=request.POST.get('note', '')))
        except sync_review.Refused as e:
            messages.error(request, e.message)
            return redirect('connect:sync_conflict', pk=conn.pk, cid=c.pk)
        return redirect('connect:sync_conflicts', pk=conn.pk)
    return render(request, 'connect/sync_conflict.html', _base(
        request, conn, 'conflicts', c=c, local=sync_review.local_snapshot(c)))


def _int(value):
    value = (value or '').strip()
    return int(value) if value.isdigit() else None


def _subject_post(request, conn, org_ids):
    sid = _int(request.POST.get('state'))
    op = request.POST.get('op', '')
    refused = _audit_first(request, f'reported subject {op}'[:120], conn.pk, state=sid)
    if refused:
        return refused
    try:
        if op == 'link':
            choice = (request.POST.get('choice') or '').split(':')
            ids = dict(zip(('asset_id', 'rmm_device_id', 'protected_system_id'),
                           [_int(x) for x in choice] + [None] * 3)) if len(choice) == 3 else {}
            manual = _int(request.POST.get('asset_id'))
            if manual:
                ids['asset_id'] = manual
            sync_review.confirm_link(sid, request.user, org_ids=org_ids, **ids)
            messages.success(request, 'Linked.')
        elif op == 'unlink':
            sync_review.leave_unlinked(sid, request.user, org_ids=org_ids)
            messages.success(request, 'Left unlinked.')
    except sync_review.Refused as e:
        messages.error(request, e.message)
    return redirect('connect:sync_subjects', pk=conn.pk)


@page()
def sync_subjects(request, pk):
    conn = _conn(pk)
    org_ids = _orgs(request)
    if request.method == 'POST':
        return _subject_post(request, conn, org_ids)
    pager = Paginator(sync_review.subjects(conn, org_ids), 50).get_page(request.GET.get('page'))
    rows = [{'s': s, 'suggestions': sync_review.suggestions(s) if s.link_status == '' else []}
            for s in pager.object_list]
    return render(request, 'connect/sync_subjects.html', _base(request, conn, 'subjects', pager=pager, rows=rows,
                                                               kinds=sync_review.LINKABLE))
