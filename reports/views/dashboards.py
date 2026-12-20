"""Report dashboards and their widgets.

reports.views.dashboards: moved verbatim from reports/views.py (roadmap 153.71).
"""
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from accounts.permission_utils import user_has_perm, require_perm
from ..models import Dashboard, DashboardWidget
from core.json_embed import jsonable
from .common import get_user_organizations, get_user_primary_organization


@login_required
@require_perm('reports_view_dashboards')
def dashboard_list(request):
    """List all available dashboards"""
    orgs = get_user_organizations(request.user)

    dashboards = Dashboard.objects.filter(
        Q(organization__in=orgs) | Q(is_global=True)
    ).prefetch_related('widgets')

    # The edit button is offered where the edit view would accept it: the
    # dashboard belongs to one of the viewer's customers and the viewer may
    # change it (it used to compare with a `user.organization` that does not
    # exist, so the button never appeared).
    org_ids = set(orgs.values_list('pk', flat=True))
    dashboards = list(dashboards)
    for d in dashboards:
        d.can_edit = (d.organization_id in org_ids and _may_change_dashboard(request.user, d)
                      and user_has_perm(request.user, 'reports_manage_dashboards'))

    context = {
        'dashboards': dashboards,
    }

    return render(request, 'reports/dashboard_list.html', context)


@login_required
@require_perm('reports_view_dashboards')
def dashboard_detail(request, pk):
    """View a specific dashboard.

    v3.17.142: each widget is rendered server-side via the
    `reports.widget_sources` registry so the template just emits HTML
    based on the prepared `widget.rendered` payload.
    """
    from ..widget_sources import get_widget_data_shared, viewer_for
    orgs = get_user_organizations(request.user)

    dashboard = get_object_or_404(
        Dashboard,
        # The user's customers, or a global dashboard (the list shows the ones
        # flagged is_global, so the page must open them too).
        Q(organization__in=orgs) | Q(organization__isnull=True) | Q(is_global=True),
        pk=pk
    )

    widgets = list(dashboard.widgets.all())
    # Sort by position {x, y} when present, fall back to pk for stable order.
    def _pos_key(w):
        pos = w.position or {}
        return (pos.get('y', 0), pos.get('x', 0), w.pk)
    widgets.sort(key=_pos_key)

    # Render data for each widget. Errors are captured per-widget so a
    # single misbehaving data source can't blow up the whole page.
    has_chart = False
    # Who is looking decides both which widgets render at all and whose
    # clients they aggregate — a dashboard can be shared (or global) and is
    # not itself a statement about what its viewer may see.
    viewer = viewer_for(request.user, getattr(request, 'is_staff_user', False))
    shared = {}
    for w in widgets:
        params = dict(w.query_params or {})
        w.rendered = get_widget_data_shared(shared, w.data_source, params, viewer)
        # Pre-serialize chart payload so the template can drop it into a
        # <script type="application/json"> tag without re-encoding.
        if w.widget_type in ('chart_line', 'chart_bar', 'chart_pie'):
            has_chart = True
            # Embedded with json_script (escapes <, > and &), not json.dumps|safe.
            w.rendered_payload = jsonable(w.rendered)
            w.rendered_dom_id = f'widget-data-{w.pk}'

    # The buttons shown are the ones the widget and edit views accept: the
    # dashboard's creator or a manager at its customer, who also holds
    # reports_manage_dashboards (any Django staff account used to see them
    # and get a 403).
    can_manage = (user_has_perm(request.user, 'reports_manage_dashboards')
                  and _may_change_dashboard(request.user, dashboard))

    context = {
        'dashboard': dashboard,
        'widgets': widgets,
        'has_chart': has_chart,
        'can_manage': can_manage,
    }

    return render(request, 'reports/dashboard_detail.html', context)


@login_required
@require_perm('reports_manage_dashboards')
def dashboard_create(request):
    """Create a new dashboard"""
    org = get_user_primary_organization(request.user)
    if not org:
        messages.error(request, 'You must be a member of an organization to create dashboards.')
        return redirect('reports:home')

    if request.method == 'POST':
        name = request.POST.get('name')
        description = request.POST.get('description', '')
        is_default = request.POST.get('is_default') == 'on'

        dashboard = Dashboard.objects.create(
            name=name,
            description=description,
            is_default=is_default,
            organization=org,
            created_by=request.user
        )

        messages.success(request, f'Dashboard "{name}" created successfully.')
        return redirect('reports:dashboard_detail', pk=dashboard.pk)

    return render(request, 'reports/dashboard_form.html', {'action': 'Create'})


@login_required
@require_perm('reports_manage_dashboards')
def dashboard_edit(request, pk):
    """Edit an existing dashboard"""
    orgs = get_user_organizations(request.user)
    dashboard = get_object_or_404(
        Dashboard,
        pk=pk,
        organization__in=orgs
    )

    if request.method == 'POST':
        dashboard.name = request.POST.get('name')
        dashboard.description = request.POST.get('description', '')
        dashboard.is_default = request.POST.get('is_default') == 'on'
        dashboard.save()

        messages.success(request, f'Dashboard "{dashboard.name}" updated successfully.')
        return redirect('reports:dashboard_detail', pk=dashboard.pk)

    context = {
        'dashboard': dashboard,
        'action': 'Edit'
    }

    return render(request, 'reports/dashboard_form.html', context)


@login_required
@require_perm('reports_manage_dashboards')
def dashboard_delete(request, pk):
    """Delete a dashboard"""
    orgs = get_user_organizations(request.user)
    dashboard = get_object_or_404(
        Dashboard,
        pk=pk,
        organization__in=orgs
    )

    if request.method == 'POST':
        name = dashboard.name
        dashboard.delete()
        messages.success(request, f'Dashboard "{name}" deleted successfully.')
        return redirect('reports:dashboard_list')

    context = {'dashboard': dashboard}
    return render(request, 'reports/dashboard_confirm_delete.html', context)


# ---------------------------------------------------------------------------
# Dashboard widget CRUD (v3.17.142)
# ---------------------------------------------------------------------------

def _may_change_dashboard(user, dashboard):
    """SR-14: the dashboard's creator, or someone who manages dashboards at
    its customer (an install-wide dashboard: at every customer). Before
    v3.17.729 any Django staff account could change any dashboard."""
    if user.is_superuser or dashboard.created_by_id == user.id:
        return True
    from accounts.permission_utils import orgs_with_perm, user_has_org_perm
    if dashboard.organization_id is None:
        return orgs_with_perm(user, 'reports_manage_dashboards') is None
    return user_has_org_perm(user, dashboard.organization_id, 'reports_manage_dashboards')


@login_required
@require_perm('reports_manage_dashboards')
def dashboard_widget_add(request, dashboard_pk):
    """Add a widget to a dashboard. Owner or staff only."""
    dashboard = get_object_or_404(Dashboard, pk=dashboard_pk)
    if not _may_change_dashboard(request.user, dashboard):
        raise PermissionDenied
    from ..widget_sources import DATA_SOURCE_CHOICES
    if request.method == 'POST':
        title = (request.POST.get('title') or '').strip()
        data_source = (request.POST.get('data_source') or '').strip()
        wt = next(
            (wt for k, _, wt in DATA_SOURCE_CHOICES if k == data_source),
            'metric',
        )
        DashboardWidget.objects.create(
            dashboard=dashboard, title=title or data_source,
            widget_type=wt, data_source=data_source,
            query_params={}, position={},
        )
        messages.success(request, 'Widget added.')
        return redirect('reports:dashboard_detail', pk=dashboard.pk)
    return render(request, 'reports/dashboard_widget_form.html', {
        'dashboard': dashboard,
        'data_source_choices': DATA_SOURCE_CHOICES,
        'action': 'Add',
    })


@login_required
@require_perm('reports_manage_dashboards')
def dashboard_widget_edit(request, pk):
    """Edit an existing widget. Owner or staff only."""
    widget = get_object_or_404(DashboardWidget, pk=pk)
    dashboard = widget.dashboard
    if not _may_change_dashboard(request.user, dashboard):
        raise PermissionDenied
    from ..widget_sources import DATA_SOURCE_CHOICES
    if request.method == 'POST':
        widget.title = (request.POST.get('title') or '').strip() or widget.title
        new_ds = (request.POST.get('data_source') or '').strip()
        if new_ds:
            widget.data_source = new_ds
            widget.widget_type = next(
                (wt for k, _, wt in DATA_SOURCE_CHOICES if k == new_ds),
                widget.widget_type,
            )
        widget.save()
        messages.success(request, 'Widget updated.')
        return redirect('reports:dashboard_detail', pk=dashboard.pk)
    return render(request, 'reports/dashboard_widget_form.html', {
        'dashboard': dashboard, 'widget': widget,
        'data_source_choices': DATA_SOURCE_CHOICES,
        'action': 'Edit',
    })


@login_required
@require_perm('reports_manage_dashboards')
def dashboard_widget_delete(request, pk):
    """Delete a widget. Owner or staff only."""
    widget = get_object_or_404(DashboardWidget, pk=pk)
    dashboard = widget.dashboard
    if not _may_change_dashboard(request.user, dashboard):
        raise PermissionDenied
    if request.method == 'POST':
        widget.delete()
        messages.success(request, 'Widget deleted.')
        return redirect('reports:dashboard_detail', pk=dashboard.pk)
    return render(request, 'reports/dashboard_widget_confirm_delete.html', {
        'widget': widget, 'dashboard': dashboard,
    })
