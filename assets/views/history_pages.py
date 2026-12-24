"""Asset history, compare and bulk edit pages (107.3). Logic lives in assets.history and assets.bulk."""
from __future__ import annotations

from datetime import datetime

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from accounts.permission_utils import can_view_row
from core.middleware import get_request_organization
from core.org_handoff import org_handoff
from core.tenancy import get_org_object_or_404, is_cross_tenant_user

from .. import bulk, history
from ..models import Asset


def _viewable_asset(request, pk):
    """The asset, by the same rules as the detail page."""
    org = get_request_organization(request)
    if not org and is_cross_tenant_user(request):
        asset = get_object_or_404(Asset.objects.select_related('organization'), pk=pk)
    else:
        asset = get_org_object_or_404(Asset, org, pk=pk)
    if not can_view_row(request.user, asset, 'assets_view'):
        raise Http404
    return asset


def _parse_moment(text):
    """An aware datetime from `YYYY-MM-DD` or `YYYY-MM-DDTHH:MM`, or None."""
    for fmt in ('%Y-%m-%dT%H:%M', '%Y-%m-%d'):
        try:
            naive = datetime.strptime((text or '').strip(), fmt)
        except ValueError:
            continue
        if fmt == '%Y-%m-%d':
            naive = naive.replace(hour=23, minute=59, second=59)
        return timezone.make_aware(naive)
    return None


@login_required
@org_handoff
def asset_history(request, pk):
    """The asset's field-level change log; `?at=` also compares today's values with an earlier moment."""
    asset = _viewable_asset(request, pk)
    page = Paginator(history.history_for(asset), 100).get_page(request.GET.get('page'))
    at_text = request.GET.get('at', '')
    at = _parse_moment(at_text)
    rows = None
    if at is not None:
        rows = history.compare(history.state_at(asset, at), history.state_at(asset, timezone.now()))
    elif at_text:
        messages.error(request, 'Enter the date as YYYY-MM-DD or YYYY-MM-DDTHH:MM.')
    others = (Asset.objects.filter(organization_id=asset.organization_id).exclude(pk=asset.pk)
              .order_by('name').values('pk', 'name')[:300])
    return render(request, 'assets/asset_history.html', {
        'asset': asset, 'page': page, 'others': list(others), 'at_text': at_text, 'at': at, 'rows': rows,
        'changed_only': [r for r in rows if not r['same']] if rows else []})


@login_required
@org_handoff
def asset_compare(request):
    """Two assets of the same customer side by side (`?a=<id>&b=<id>`)."""
    ids = [request.GET.get('a', ''), request.GET.get('b', '')]
    if not all(i.isdigit() for i in ids):
        raise Http404
    left, right = (_viewable_asset(request, int(i)) for i in ids)
    if left.organization_id != right.organization_id:
        raise PermissionDenied('Assets of different customers are not compared.')
    rows = history.compare(history.compare_state(left), history.compare_state(right))
    return render(request, 'assets/asset_compare.html', {
        'left': left, 'right': right, 'rows': rows, 'differences': sum(1 for r in rows if not r['same'])})


def _is_staff(request):
    from psa.visibility import is_msp_staff
    return bool(is_msp_staff(request.user))


@login_required
@require_http_methods(['POST'])
def asset_bulk_edit(request):
    """Edit the selected assets: `step` choose (the form), preview (every change listed), apply."""
    org = get_request_organization(request)
    if not _is_staff(request):
        raise PermissionDenied('Bulk editing is for staff.')
    if org is None:
        messages.error(request, 'Select a customer first; bulk edit works on one customer at a time.')
        return redirect('assets:asset_list')
    ids = sorted({int(i) for i in request.POST.getlist('ids') if i.isdigit()})[:bulk.MAX_ASSETS + 1]
    if not ids or len(ids) > bulk.MAX_ASSETS:
        messages.error(request, f'Select between 1 and {bulk.MAX_ASSETS} assets.')
        return redirect('assets:asset_list')
    assets, skipped = bulk.editable_assets(request.user, org, ids)
    if not assets:
        messages.error(request, 'None of the selected assets can be edited by you.')
        return redirect('assets:asset_list')
    return _bulk_step(request, org, assets, skipped, ids)


def _bulk_values(request, context):
    """(values, error response or None) from the ticked fields."""
    values, errors = bulk.chosen_fields(request.POST)
    if not values and not errors:
        errors = {'': 'Tick at least one field to change.'}
    if errors:
        return None, render(request, 'assets/asset_bulk_edit.html', {**context, 'errors': errors}, status=400)
    return values, None


def _bulk_step(request, org, assets, skipped, ids):
    step = request.POST.get('step', 'choose')
    context = {'assets': assets, 'skipped': skipped, 'ids': [a.pk for a in assets], 'fields': bulk.FIELDS,
               'org': org}
    if step == 'choose':
        return render(request, 'assets/asset_bulk_edit.html', context)
    values, refused = _bulk_values(request, context)
    if refused is not None:
        return refused
    rows = bulk.plan(assets, values)
    changed = sum(1 for r in rows if r['changes'])
    if step == 'apply':
        done = bulk.apply(request.user, rows, values, request)
        messages.success(request, f'Updated {done} asset{"s" if done != 1 else ""}.'
                         + (f' {len(skipped)} skipped (no permission or not found).' if skipped else ''))
        return redirect('assets:asset_list')
    hidden = [(n, request.POST.get(f'val_{n}', '')) for n in values]
    return render(request, 'assets/asset_bulk_preview.html', {
        **context, 'rows': rows, 'hidden': hidden, 'changed': changed, 'unchanged': len(rows) - changed})
