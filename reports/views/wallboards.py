"""Wallboard, its data feed and configurable wallboards.

reports.views.wallboards: moved verbatim from reports/views.py (roadmap 153.71).
"""
from django.shortcuts import render, redirect, get_object_or_404
from core.safe_redirect import redirect_to_current_path
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods
from django.db.models import Count, Q
from django.utils import timezone
from datetime import timedelta
from accounts.permission_utils import require_perm
from ..models import Wallboard, WallboardWidget
import json
from core.json_embed import jsonable
from .common import get_user_organizations


# ---------------------------------------------------------------------------
# Phase 3.6 wave A — Wallboard + Executive scorecard
# ---------------------------------------------------------------------------

@login_required
@require_perm('reports_view_dashboards')
def wallboard(request):
    """TV-ready wallboard view. Refreshes via JS poll to /reports/wallboard/data/."""
    try:
        refresh = int(request.GET.get('refresh') or 30)
    except (TypeError, ValueError):
        refresh = 30
    refresh = max(5, min(refresh, 600))
    return render(request, 'reports/wallboard.html', {
        'refresh_interval_seconds': refresh,
    })


def _local_day_bounds(day, tz):
    """(first instant of the local date `day` in `tz`, first instant of the
    next day), or None when the computed bounds are not exactly those (then
    callers use the date lookup)."""
    from datetime import datetime as _dt, time as _time
    nxt = day + timedelta(days=1)
    start = _dt.combine(day, _time.min, tzinfo=tz)
    end = _dt.combine(nxt, _time.min, tzinfo=tz)
    tick = timedelta(microseconds=1)

    def first_instant(bound, d):
        return (timezone.localtime(bound, tz).date() == d
                and timezone.localtime(bound - tick, tz).date() < d)

    if first_instant(start, day) and first_instant(end, nxt):
        return start, end
    return None


def _on_local_day(field, day):
    """Q for `field` falling on the local date `day` (current timezone):
    the same rows as `<field>__date=day`, written as a range on the stored
    instant so no per-row timezone conversion runs (153.10, OPT-007: the cast
    took 127 ms per count at 10,000 tickets)."""
    bounds = _local_day_bounds(day, timezone.get_current_timezone())
    if bounds is None:
        return Q(**{f'{field}__date': day})
    return Q(**{f'{field}__gte': bounds[0], f'{field}__lt': bounds[1]})


@login_required
@require_perm('reports_view_dashboards')
def wallboard_data(request):
    """JSON endpoint polled by the wallboard page every N seconds."""
    from psa.models import Ticket
    from django.contrib.auth.models import User

    from accounts.permission_utils import filter_by_org_perm

    today = timezone.localdate()
    # Only the customers whose tickets this viewer may see (tickets_view):
    # the board shows ticket subjects and client names.
    tickets = filter_by_org_perm(Ticket.objects.all(), request.user, 'tickets_view')

    # Mega-tile counts (153.10; were six COUNT queries over every ticket).
    # Same filters as before: open = a non-terminal status; "today" is the
    # local date in the current timezone. Two conditional aggregations, each
    # over only the rows it can count: the open tickets, and the tickets
    # created or closed today (an index range on created_at / closed_at;
    # measured 45 + 6 ms against 236 ms for one aggregation over all
    # 100,000 tickets of the medium benchmark, docs/optimization/DATABASE.md).
    created_today = _on_local_day('created_at', today)
    closed_today_q = _on_local_day('closed_at', today) & Q(status__is_terminal=True)
    counts = tickets.filter(status__is_terminal=False).aggregate(
        open_total=Count('pk'),
        sla_overdue=Count('pk', filter=Q(resolution_due_at__lt=timezone.now())),
        unassigned=Count('pk', filter=Q(assigned_to__isnull=True)),
        p1=Count('pk', filter=Q(priority__code='P1')),
    )
    counts.update(tickets.filter(created_today | _on_local_day('closed_at', today)).aggregate(
        opened_today=Count('pk', filter=created_today),
        closed_today=Count('pk', filter=closed_today_q),
    ))
    open_total = counts['open_total']
    sla_overdue = counts['sla_overdue']
    unassigned = counts['unassigned']
    p1 = counts['p1']
    opened_today = counts['opened_today']
    closed_today = counts['closed_today']

    # Tile color logic — green/amber/red banding
    def color(n, low, high):
        if n < low:
            return 'success'
        if n < high:
            return 'warning'
        return 'danger'

    tiles = [
        {'label': 'Open Tickets', 'value': open_total,
         'color': color(open_total, 50, 100), 'icon': 'fa-ticket'},
        {'label': 'SLA Overdue', 'value': sla_overdue,
         'color': color(sla_overdue, 1, 5), 'icon': 'fa-triangle-exclamation'},
        {'label': 'Unassigned', 'value': unassigned,
         'color': color(unassigned, 5, 15), 'icon': 'fa-circle-question'},
        {'label': 'P1 Open', 'value': p1,
         'color': color(p1, 1, 3), 'icon': 'fa-fire'},
        {'label': 'Opened Today', 'value': opened_today,
         'color': 'info', 'icon': 'fa-arrow-up'},
        {'label': 'Closed Today', 'value': closed_today,
         'color': 'success', 'icon': 'fa-check'},
    ]

    # Recent tickets ticker (5 most recent)
    recent = (
        tickets
        .select_related('priority', 'organization')
        .order_by('-created_at')[:5]
    )
    recent_data = []
    for t in recent:
        pcode = t.priority.code if t.priority_id else ''
        priority_color = {
            'P1': 'danger', 'P2': 'warning', 'P3': 'info',
            'P4': 'secondary', 'P5': 'light',
        }.get(pcode, 'secondary')
        recent_data.append({
            'ticket_number': t.ticket_number,
            'subject': (t.subject or '')[:80],
            'priority': pcode,
            'priority_color': priority_color,
            'organization': t.organization.name if t.organization_id else '—',
            'created_ago_min': int(
                (timezone.now() - t.created_at).total_seconds() / 60
            ),
        })

    # On-shift techs — uses UserProfile.is_working_now()
    techs_on_shift = []
    from psa.visibility import msp_staff_q
    # 153.11: profiles and working hours loaded with the users, not per user.
    for u in (User.objects.filter(msp_staff_q(), is_active=True  # 117.44
                                  ).exclude(username='AnonymousUser')
              .select_related('profile').prefetch_related('resourcing_working_hours')):
        profile = getattr(u, 'profile', None)
        if profile is None:
            continue
        try:
            if profile.is_working_now():
                techs_on_shift.append({'username': u.username})
        except Exception:
            # Be defensive — never let a bad profile break the wallboard.
            continue

    return JsonResponse({
        'tiles': tiles,
        'recent_tickets': recent_data,
        'techs_on_shift': techs_on_shift,
        'as_of': timezone.localtime().strftime('%Y-%m-%d %H:%M:%S'),
    })


# ---------------------------------------------------------------------------
# v3.17.211 — Configurable wallboards
# ---------------------------------------------------------------------------

def _global_wallboards_ok(user):
    """Global wallboards (no customer): superusers and MSP staff holding
    reports_view_dashboards for every customer (117.44)."""
    from accounts.permission_utils import staff_holds_everywhere
    return bool(user.is_authenticated and staff_holds_everywhere(user, 'reports_view_dashboards'))


def _user_can_see_wallboards(user, organization):
    """
    Wallboards are visible to:
      - superusers — always (any org board, plus globals).
      - MSP staff — global boards when they hold reports_view_dashboards
        for every customer (_global_wallboards_ok); a customer's board when
        their grants hold it at that customer.
      - any other user — only their own active-membership orgs.

    `organization=None` means a v3.17.216 "global" board. Plain org members
    never see globals. 117.44: the Django admin-site flag grants nothing.
    """
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    if organization is None:
        return _global_wallboards_ok(user)
    from accounts.permission_utils import staff_holds_at
    if staff_holds_at(user, getattr(organization, 'pk', organization), 'reports_view_dashboards'):
        return True
    return user.memberships.filter(
        organization=organization, is_active=True,
    ).exists()


@login_required
@require_perm('reports_view_dashboards')
def wallboard_list(request):
    """
    List wallboards. Org-scoped boards are filtered to the user's accessible
    orgs; global boards (organization=NULL, v3.17.216) are added for
    _global_wallboards_ok only.
    """
    orgs = get_user_organizations(request.user)
    user = request.user
    is_staff_like = _global_wallboards_ok(user)
    qs = Wallboard.objects.filter(
        Q(organization__in=orgs) | (Q(organization__isnull=True) if is_staff_like else Q(pk__in=[]))
    ).select_related('organization')
    return render(request, 'reports/wallboard_list.html', {
        'wallboards': qs.order_by('organization__name', 'order', 'name'),
        'can_create_global': is_staff_like,
    })


@login_required
@require_perm('reports_view_dashboards')
def wallboard_view(request, pk):
    """
    Render a single wallboard full-screen.

    The page meta-refreshes every `refresh_seconds` for whole-page updates.
    Per-widget refresh_seconds overrides aren't enforced server-side (one
    refresh applies to the whole rendered page); they're informational
    until the JS-side per-widget refresher ships in a future sub-phase.
    """
    from ..widget_sources import get_widget_data_shared, viewer_for

    board = get_object_or_404(Wallboard, pk=pk)
    if not _user_can_see_wallboards(request.user, board.organization):
        from django.http import Http404
        raise Http404('Wallboard not found')

    from ..widget_sources import get_categories, default_category
    viewer = viewer_for(request.user, getattr(request, 'is_staff_user', False))
    rendered_widgets = []
    has_chart = False
    shared = {}
    for w in board.widgets.order_by('order', 'created_at'):
        params = dict(w.query_params or {})
        cats = get_categories(w.data_source)
        active_cat = None
        if cats:
            active_cat = params.get('category') or default_category(w.data_source)
            params['category'] = active_cat
        data = get_widget_data_shared(shared, w.data_source, params, viewer)
        if w.widget_type in ('chart_line', 'chart_bar', 'chart_pie'):
            has_chart = True
        rendered_widgets.append({
            'widget': w,
            'data': data,
            # json_script-embedded (escapes <, > and &): widget data includes
            # ticket subjects and client names.
            'data_payload': jsonable(data),
            'data_dom_id': f'wb-data-{w.pk}',
            'categories': cats,
            'active_category': active_cat,
        })

    return render(request, 'reports/wallboard_view.html', {
        'wallboard': board,
        'rendered_widgets': rendered_widgets,
        'refresh_seconds': board.refresh_seconds,
        'has_chart': has_chart,
    })


@login_required
@require_perm('reports_view_dashboards')
def wallboard_rotate(request, pk):
    """
    NOC-TV mode: render the wallboard, but on the next page-refresh
    (after `rotate_seconds`) navigate to the NEXT wallboard in the org's
    rotation. Boards with rotate_seconds=0 are skipped from rotation.

    Implementation is a meta-refresh redirect chain — works on any TV
    browser, no JS or cookies required.
    """
    board = get_object_or_404(Wallboard, pk=pk)
    if not _user_can_see_wallboards(request.user, board.organization):
        from django.http import Http404
        raise Http404('Wallboard not found')

    # Compute the rotation target. If rotation isn't enabled on this
    # board, fall through and the page refreshes itself (no redirect).
    if board.rotate_seconds > 0:
        next_board = board.next_in_rotation()
        rotate_target_pk = next_board.pk
        rotate_seconds = board.rotate_seconds
    else:
        rotate_target_pk = None
        rotate_seconds = 0

    from ..widget_sources import get_widget_data_shared, viewer_for
    from ..widget_sources import get_categories, default_category
    viewer = viewer_for(request.user, getattr(request, 'is_staff_user', False))
    rendered_widgets = []
    has_chart = False
    shared = {}
    for w in board.widgets.order_by('order', 'created_at'):
        params = dict(w.query_params or {})
        cats = get_categories(w.data_source)
        active_cat = None
        if cats:
            active_cat = params.get('category') or default_category(w.data_source)
            params['category'] = active_cat
        data = get_widget_data_shared(shared, w.data_source, params, viewer)
        if w.widget_type in ('chart_line', 'chart_bar', 'chart_pie'):
            has_chart = True
        rendered_widgets.append({
            'widget': w,
            'data': data,
            # json_script-embedded (escapes <, > and &): widget data includes
            # ticket subjects and client names.
            'data_payload': jsonable(data),
            'data_dom_id': f'wb-data-{w.pk}',
            'categories': cats,
            'active_category': active_cat,
        })

    return render(request, 'reports/wallboard_view.html', {
        'wallboard': board,
        'rendered_widgets': rendered_widgets,
        'refresh_seconds': board.refresh_seconds,
        'rotate_target_pk': rotate_target_pk,
        'rotate_seconds': rotate_seconds,
        'has_chart': has_chart,
    })


@login_required
@require_perm('reports_manage_dashboards')
def wallboard_form(request, pk=None):
    """Create or edit a wallboard. Widget editing is admin-only via the
    Django admin for now; this form covers the wallboard fields only."""
    instance = None
    if pk is not None:
        instance = get_object_or_404(Wallboard, pk=pk)
        if not _user_can_see_wallboards(request.user, instance.organization):
            from django.http import Http404
            raise Http404('Wallboard not found')

    orgs = get_user_organizations(request.user)
    is_staff_like = _global_wallboards_ok(request.user)

    if request.method == 'POST':
        org_id = request.POST.get('organization')
        name = (request.POST.get('name') or '').strip()
        description = (request.POST.get('description') or '').strip()
        try:
            refresh_seconds = max(0, int(request.POST.get('refresh_seconds') or 60))
            rotate_seconds = max(0, int(request.POST.get('rotate_seconds') or 0))
            order = max(0, int(request.POST.get('order') or 100))
        except ValueError:
            messages.error(request, 'Refresh / rotate / order must be integers.')
            return redirect_to_current_path(request)
        is_active = bool(request.POST.get('is_active'))

        if not name:
            messages.error(request, 'Name is required.')
            return redirect_to_current_path(request)

        if instance is None:
            # v3.17.216: org_id == "" or "global" + staff-like user → null org
            from core.models import Organization
            if (org_id in ('', 'global', None)) and is_staff_like:
                org = None
            else:
                try:
                    org = orgs.get(pk=org_id)
                except (Organization.DoesNotExist, ValueError, TypeError):
                    messages.error(request, 'Pick an organization you belong to.')
                    return redirect_to_current_path(request)
            instance = Wallboard.objects.create(
                organization=org, name=name, description=description,
                refresh_seconds=refresh_seconds, rotate_seconds=rotate_seconds,
                order=order, is_active=is_active,
                created_by=request.user,
            )
            # v3.17.220: optional starter-template populates initial widgets.
            template_key = (request.POST.get('template') or '').strip()
            if template_key:
                from ..widget_sources import get_template
                tpl = get_template(template_key)
                if tpl and tpl['widgets']:
                    rank = 10
                    for w in tpl['widgets']:
                        WallboardWidget.objects.create(
                            wallboard=instance,
                            title=w['title'][:200],
                            widget_type=w['widget_type'],
                            data_source=w['data_source'],
                            order=rank,
                            # A template may give a widget a grid width (12 = full row).
                            position={'width': w['width']} if w.get('width') else {},
                        )
                        rank += 10
            label = instance.name + (' (Global)' if org is None else '')
            messages.success(request, f'Wallboard "{label}" created.')
        else:
            instance.name = name
            instance.description = description
            instance.refresh_seconds = refresh_seconds
            instance.rotate_seconds = rotate_seconds
            instance.order = order
            instance.is_active = is_active
            instance.save()
            messages.success(request, f'Wallboard "{instance.name}" updated.')
        return redirect('reports:wallboard_list')

    from ..widget_sources import (
        DATA_SOURCE_CHOICES, WALLBOARD_TEMPLATES,
    )
    return render(request, 'reports/wallboard_form.html', {
        'wallboard': instance,
        'organizations': orgs,
        'can_create_global': is_staff_like,
        'data_source_choices': DATA_SOURCE_CHOICES,
        'wallboard_templates': WALLBOARD_TEMPLATES,
    })


@login_required
@require_perm('reports_manage_dashboards')
@require_http_methods(['POST'])
def wallboard_widget_add(request, pk):
    """
    Add a widget to an existing wallboard.

    Widget type is derived from the data source's recommended type in
    `DATA_SOURCE_CHOICES` (v3.17.221) — the form no longer asks the
    user, since picking a metric source and a `table` widget_type
    produces a confusing "no rows" render. Source-implied type is
    always correct; manual override goes through Django admin.
    """
    from ..widget_sources import REGISTRY, DATA_SOURCE_CHOICES
    board = get_object_or_404(Wallboard, pk=pk)
    if not _user_can_see_wallboards(request.user, board.organization):
        from django.http import Http404
        raise Http404('Wallboard not found')

    title = (request.POST.get('title') or '').strip()
    data_source = (request.POST.get('data_source') or '').strip()

    if not title or not data_source:
        messages.error(request, 'Title and data source are required.')
        return redirect('reports:wallboard_edit', pk=board.pk)
    if data_source not in REGISTRY:
        messages.error(request, f'Unknown data source "{data_source}".')
        return redirect('reports:wallboard_edit', pk=board.pk)

    widget_type = next(
        (t for k, _label, t in DATA_SOURCE_CHOICES if k == data_source),
        None,
    )
    valid_types = {t[0] for t in WallboardWidget.WIDGET_TYPES}
    if widget_type not in valid_types:
        messages.error(
            request,
            f'Data source "{data_source}" has no recommended widget type registered.',
        )
        return redirect('reports:wallboard_edit', pk=board.pk)

    last = board.widgets.order_by('-order').first()
    next_order = (last.order if last else 0) + 10
    WallboardWidget.objects.create(
        wallboard=board,
        title=title[:200],
        widget_type=widget_type,
        data_source=data_source,
        order=next_order,
    )
    messages.success(request, f'Added widget "{title}".')
    return redirect('reports:wallboard_edit', pk=board.pk)


@login_required
@require_perm('reports_manage_dashboards')
@require_http_methods(['POST'])
def wallboard_widget_delete(request, pk):
    """v3.17.220: remove a widget from its wallboard. Tenant-ACL'd."""
    widget = get_object_or_404(WallboardWidget.objects.select_related('wallboard'), pk=pk)
    board = widget.wallboard
    if not _user_can_see_wallboards(request.user, board.organization):
        from django.http import Http404
        raise Http404('Wallboard not found')
    title = widget.title
    widget.delete()
    messages.success(request, f'Removed widget "{title}".')
    return redirect('reports:wallboard_edit', pk=board.pk)


@login_required
@require_perm('reports_manage_dashboards')
def wallboard_widget_reorder(request, pk):
    """
    v3.17.215: persist a new widget order for a wallboard.

    Accepts POST with body `{"order": [<widget_pk>, <widget_pk>, ...]}`
    (JSON) or form-encoded `order=<pk>&order=<pk>&...`. Updates
    `WallboardWidget.order` to match the supplied sequence (10, 20, 30,
    … so manually-edited order values stay legible). Returns JSON
    `{ok: True, count: N}`.

    Tenant-scoped: cross-org wallboard pks 404. Rejects non-POST.
    """
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    board = get_object_or_404(Wallboard, pk=pk)
    if not _user_can_see_wallboards(request.user, board.organization):
        from django.http import Http404
        raise Http404('Wallboard not found')

    # Accept either JSON body or form-encoded list.
    ids = []
    ctype = (request.META.get('CONTENT_TYPE') or '').lower()
    if 'application/json' in ctype:
        try:
            payload = json.loads(request.body.decode('utf-8') or '{}')
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({'error': 'invalid JSON'}, status=400)
        ids = payload.get('order') or []
    else:
        ids = request.POST.getlist('order')

    try:
        ids = [int(x) for x in ids]
    except (TypeError, ValueError):
        return JsonResponse({'error': 'order must be a list of widget pks'}, status=400)

    valid_ids = set(board.widgets.values_list('pk', flat=True))
    if not set(ids).issubset(valid_ids):
        return JsonResponse(
            {'error': 'one or more widget pks do not belong to this wallboard'},
            status=400,
        )

    rank = 10
    for wid in ids:
        WallboardWidget.objects.filter(pk=wid, wallboard=board).update(order=rank)
        rank += 10
    return JsonResponse({'ok': True, 'count': len(ids)})


@login_required
@require_perm('reports_view_dashboards')
def wallboard_widget_data(request, pk):
    """
    v3.17.217: re-fetch one wallboard widget with a different category.

    Used by the per-widget category dropdown — JS posts the new category
    and we return JSON of the same shape as `widget_sources` produce.
    The wallboard template's renderer uses this to swap the tile
    contents in place (no full-page reload).

    Path: GET /reports/wallboards/widgets/<pk>/data/?category=<value>
    Tenant ACL'd via the parent wallboard.
    """
    from ..widget_sources import (
        get_widget_data, get_categories, is_valid_category, default_category,
        viewer_for,
    )
    widget = get_object_or_404(WallboardWidget.objects.select_related('wallboard'), pk=pk)
    if not _user_can_see_wallboards(request.user, widget.wallboard.organization):
        from django.http import Http404
        raise Http404('Wallboard not found')

    params = dict(widget.query_params or {})
    cats = get_categories(widget.data_source)
    if cats:
        category = request.GET.get('category')
        if category and not is_valid_category(widget.data_source, category):
            return JsonResponse({'error': 'unknown category'}, status=400)
        params['category'] = category or default_category(widget.data_source)

    data = get_widget_data(
        widget.data_source, params,
        viewer_for(request.user, getattr(request, 'is_staff_user', False)),
    )
    return JsonResponse({
        'widget_type': widget.widget_type,
        'data': data,
    })
