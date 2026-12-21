"""116.19 budget lines and 116.20 lifecycle findings, technology roadmap and
roadmap conversions.

Every view answers 404 to customer users, for customers outside the user's
reach (customer360.access.get_org_or_404) and for a record of another
customer reached through this customer's URL. Budget pages also answer 404
without the financial permission (customer360.finance.FINANCE_PERM), so
nothing about budget lines is shown; changes need ``assets_edit`` (403
otherwise). Every change writes an AuditLog entry; nothing is hard-deleted
(archive / restore). Conversions run only on an explicit POST.
"""
from datetime import timedelta
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import access, finance, it_budget, lifecycle, roadmap_conversions as conversions
from .forms_finance import BudgetLineForm, RoadmapItemForm
from .models import TechnologyBudgetLine, TechnologyRoadmapItem

BUDGET_AUDITED = ('title', 'kind', 'category', 'amount', 'currency', 'fiscal_year', 'fiscal_quarter', 'status',
                  'quote_id', 'requisition_id', 'roadmap_item_id', 'notes')
ROADMAP_AUDITED = ('title', 'description', 'category', 'priority', 'status', 'target_year', 'target_quarter',
                   'target_date', 'estimated_cost', 'source_finding', 'source_asset_id', 'quote_id', 'ticket_id',
                   'project_id', 'opportunity_id', 'requisition_id', 'approval_id',
                   # 116.43
                   'recurring_cost', 'recurring_period', 'owner_id', 'source_kind', 'source_key')


def _snapshot(obj, fields, m2m=()):
    out = {f: (None if getattr(obj, f) is None else str(getattr(obj, f))) for f in fields}
    for name in m2m:
        out[name] = sorted(getattr(obj, name).values_list('pk', flat=True))
    return out


def _diff(before, after):
    changed = sorted(k for k in after if after[k] != before.get(k))
    return {'changed': changed, 'before': {k: before.get(k) for k in changed},
            'after': {k: after[k] for k in changed}}


def _set_archived(obj, user, restore):
    obj.archived = not restore
    obj.archived_at = None if restore else timezone.now()
    obj.archived_by = None if restore else user
    obj.updated_by = user
    obj.save(update_fields=['archived', 'archived_at', 'archived_by', 'updated_by', 'updated_at'])


# -- 116.19 budget lines ------------------------------------------------------------------

def _require_budget_edit(request, org):
    if not finance.can_edit_budget(request, org):
        raise PermissionDenied('Your role may not change this customer\'s budget.')


def _line_or_404(org, pk):
    return get_object_or_404(TechnologyBudgetLine, pk=pk, organization=org)


@login_required
def budget_list(request, org_id):
    org = finance.budget_org_or_404(request, org_id)
    show_archived = request.GET.get('archived') == '1'
    lines = list(TechnologyBudgetLine.objects.filter(organization=org, archived=show_archived)
                 .select_related('quote', 'requisition', 'roadmap_item')
                 .order_by('fiscal_year', 'fiscal_quarter', 'title'))
    year = (request.GET.get('year') or '').strip()
    years = sorted({ln.fiscal_year for ln in lines})
    if year.isdigit():
        lines = [ln for ln in lines if ln.fiscal_year == int(year)]
    for ln in lines:
        ln.amount_display = finance.money(ln.amount, ln.currency)
    return render(request, 'customer360/finance/budget_list.html', {
        'organization': org, 'lines': lines, 'totals': finance.budget_totals(lines),
        'years': years, 'year': year, 'show_archived': show_archived,
        'can_edit': finance.can_edit_budget(request, org),
    })


@login_required
def budget_create(request, org_id):
    org = finance.budget_org_or_404(request, org_id)
    _require_budget_edit(request, org)
    if request.method == 'POST':
        form = BudgetLineForm(request.POST, organization=org)
        if form.is_valid():
            with transaction.atomic():
                line = form.save(commit=False)
                line.organization = org
                line.currency = finance.install_currency()
                line.created_by = line.updated_by = request.user
                line.save()
                finance.audit(request, 'create', org, 'budget_line', line, f'Budget line added: {line}',
                              extra={'after': _snapshot(line, BUDGET_AUDITED)})
            messages.success(request, f'Budget line "{line}" added.')
            return redirect('customer360:budget_list', org_id=org.pk)
    else:
        form = BudgetLineForm(organization=org, initial={'fiscal_year': timezone.localdate().year})
    return render(request, 'customer360/finance/budget_form.html',
                  {'organization': org, 'form': form, 'action': 'Add', 'currency': finance.install_currency()})


@login_required
def budget_edit(request, org_id, pk):
    org = finance.budget_org_or_404(request, org_id)
    line = _line_or_404(org, pk)
    _require_budget_edit(request, org)
    if line.archived:
        messages.info(request, 'Restore the budget line before editing it.')
        return redirect('customer360:budget_list', org_id=org.pk)
    before = _snapshot(line, BUDGET_AUDITED)
    if request.method == 'POST':
        form = BudgetLineForm(request.POST, instance=line, organization=org)
        if form.is_valid():
            with transaction.atomic():
                line = form.save(commit=False)
                line.updated_by = request.user
                line.save()
                finance.audit(request, 'update', org, 'budget_line', line, f'Budget line updated: {line}',
                              extra=_diff(before, _snapshot(line, BUDGET_AUDITED)))
            messages.success(request, f'Budget line "{line}" updated.')
            return redirect('customer360:budget_list', org_id=org.pk)
    else:
        form = BudgetLineForm(instance=line, organization=org)
    return render(request, 'customer360/finance/budget_form.html',
                  {'organization': org, 'form': form, 'line': line, 'action': 'Edit', 'currency': line.currency})


@login_required
@require_POST
def budget_archive(request, org_id, pk):
    org = finance.budget_org_or_404(request, org_id)
    line = _line_or_404(org, pk)
    _require_budget_edit(request, org)
    restore = request.POST.get('restore') == '1'
    with transaction.atomic():
        _set_archived(line, request.user, restore)
        finance.audit(request, 'update' if restore else 'delete', org, 'budget_line', line,
                      f'Budget line {"restored" if restore else "archived"}: {line}', extra={'archived': line.archived})
    messages.success(request, f'Budget line "{line}" {"restored" if restore else "archived"}.')
    return redirect('customer360:budget_list', org_id=org.pk)


# -- 116.20 lifecycle findings ---------------------------------------------------------------

def _linked_findings(org):
    """{(kind, asset_id): roadmap item} for findings already on the roadmap."""
    rows = (TechnologyRoadmapItem.objects.filter(organization=org, archived=False)
            .exclude(source_finding='').only('id', 'title', 'source_finding', 'source_asset_id', 'organization_id'))
    return {(r.source_finding, r.source_asset_id): r for r in rows}


@login_required
def lifecycle_findings(request, org_id):
    org = access.get_org_or_404(request, org_id)
    from accounts.permission_utils import has_perm_for_org
    if not (request.user.is_superuser or has_perm_for_org(request.user, org, 'assets_view')):
        raise PermissionDenied('Your role may not see this customer\'s assets.')
    findings, truncated = lifecycle.findings_for(org)
    linked = _linked_findings(org)
    for f in findings:
        f.roadmap_item = linked.get((f.kind, f.asset.pk))
    return render(request, 'customer360/finance/lifecycle.html', {
        'organization': org, 'findings': findings, 'truncated': truncated,
        'summary': lifecycle.summary(findings), 'can_edit': access.can_edit(request, org),
    })


# -- 116.20 roadmap items -------------------------------------------------------------------------

def _item_or_404(org, pk):
    return get_object_or_404(TechnologyRoadmapItem.objects.select_related(
        'source_asset', 'owner', 'source_content_type', 'quote', 'ticket__status', 'project', 'opportunity', 'requisition', 'approval'),
        pk=pk, organization=org)


@login_required
def roadmap_list(request, org_id):
    org = access.get_org_or_404(request, org_id)
    show_archived = request.GET.get('archived') == '1'
    status = request.GET.get('status') or ''
    qs = TechnologyRoadmapItem.objects.filter(organization=org, archived=show_archived)
    if status in dict(TechnologyRoadmapItem.STATUS_CHOICES):
        qs = qs.filter(status=status)
    items = sorted(qs.select_related('quote'),
                   key=lambda i: (i.target_year or 9999, i.target_quarter or 5,
                                  TechnologyRoadmapItem.PRIORITY_RANK.get(i.priority, 9), i.title.lower()))
    for i in items:
        i.cost_display = finance.money(i.estimated_cost, i.currency) if i.estimated_cost is not None else ''
    return render(request, 'customer360/finance/roadmap_list.html', {
        'organization': org, 'items': items, 'show_archived': show_archived, 'status': status,
        'status_choices': TechnologyRoadmapItem.STATUS_CHOICES, 'can_edit': access.can_edit(request, org),
    })


@login_required
def roadmap_detail(request, org_id, pk):
    org = access.get_org_or_404(request, org_id)
    item = _item_or_404(org, pk)
    finding = None
    if item.source_finding and item.source_asset_id:
        finding = lifecycle.find(org, item.source_finding, item.source_asset_id)
    can_budget = finance.can_view_budget(request, org)
    budget_lines = []
    if can_budget:
        budget_lines = list(item.budget_lines.filter(organization=org, archived=False))
        for ln in budget_lines:
            ln.amount_display = finance.money(ln.amount, ln.currency)
    can_edit = access.can_edit(request, org)
    return render(request, 'customer360/finance/roadmap_detail.html', {
        'organization': org, 'item': item, 'assets': item.assets.filter(organization=org).order_by('name'),
        'finding': finding,
        'finding_label': dict(TechnologyRoadmapItem.FINDING_CHOICES).get(item.source_finding, ''),
        'cost_display': finance.money(item.estimated_cost, item.currency) if item.estimated_cost is not None else '',
        'recurring_display': (finance.money(item.recurring_cost, item.currency)
                              if item.recurring_cost is not None else ''),
        'source_link': it_budget.source_link(request, item),
        'can_edit': can_edit,
        'show_budget': can_budget, 'budget_lines': budget_lines,
        'can_convert_quote': can_edit and not item.quote_id and not item.archived and finance.can_quote(request, org),
        'can_convert_budget': (not item.archived and not budget_lines and finance.can_edit_budget(request, org)),
        'can_convert': {k: (can_edit and not item.archived
                            and (getattr(item, f'{k}_id') is None
                                 or conversions.replaceable(k, getattr(item, k)))
                            and conversions.can_convert(request, org, k)) for k in conversions.KINDS},
        'conversion_links': conversions.links(request, item),
    })


def _initial_from_finding(request, org):
    """Pre-fill a new item from ?finding=<kind>&asset=<id> (this customer's
    asset only; anything else is ignored)."""
    kind = request.GET.get('finding') or ''
    asset_id = request.GET.get('asset') or ''
    if not asset_id.isdigit():
        return {}
    f = lifecycle.find(org, kind, int(asset_id))
    if f is None:
        return {}
    title = {'unsupported_os': 'Upgrade or replace', 'warranty_expired': 'Renew warranty or replace',
             'warranty_expiring': 'Renew warranty or replace'}.get(f.kind, 'Replace')
    today = timezone.localdate()
    quarter = (today.month - 1) // 3 + 1
    return {'title': f'{title}: {f.asset.name}'[:200], 'description': f'{f.label}: {f.detail}.',
            'source_finding': f.kind, 'source_asset': f.asset.pk, 'assets': [f.asset.pk],
            'priority': 'high' if f.severity == 'danger' else 'medium',
            'category': 'software' if f.kind == 'unsupported_os' else 'hardware',
            'target_year': today.year + (1 if quarter == 4 else 0), 'target_quarter': quarter % 4 + 1}


@login_required
def roadmap_create(request, org_id):
    org = access.get_org_or_404(request, org_id)
    access.require_edit(request, org)
    if request.method == 'POST':
        form = RoadmapItemForm(request.POST, organization=org)
        if form.is_valid():
            with transaction.atomic():
                item = form.save(commit=False)
                item.organization = org
                item.currency = finance.install_currency()
                item.created_by = item.updated_by = request.user
                item.save()
                form.save_m2m()
                finance.audit(request, 'create', org, 'roadmap_item', item, f'Roadmap item added: {item}',
                              extra={'after': _snapshot(item, ROADMAP_AUDITED, ('assets',))})
            messages.success(request, f'Roadmap item "{item}" added.')
            return redirect('customer360:roadmap_detail', org_id=org.pk, pk=item.pk)
    else:
        form = RoadmapItemForm(organization=org, initial=_initial_from_finding(request, org))
    return render(request, 'customer360/finance/roadmap_form.html',
                  {'organization': org, 'form': form, 'action': 'Add'})


@login_required
def roadmap_edit(request, org_id, pk):
    org = access.get_org_or_404(request, org_id)
    item = _item_or_404(org, pk)
    access.require_edit(request, org)
    if item.archived:
        messages.info(request, 'Restore the roadmap item before editing it.')
        return redirect('customer360:roadmap_detail', org_id=org.pk, pk=item.pk)
    before = _snapshot(item, ROADMAP_AUDITED, ('assets',))
    if request.method == 'POST':
        form = RoadmapItemForm(request.POST, instance=item, organization=org)
        if form.is_valid():
            with transaction.atomic():
                item = form.save(commit=False)
                item.updated_by = request.user
                item.save()
                form.save_m2m()
                finance.audit(request, 'update', org, 'roadmap_item', item, f'Roadmap item updated: {item}',
                              extra=_diff(before, _snapshot(item, ROADMAP_AUDITED, ('assets',))))
            messages.success(request, f'Roadmap item "{item}" updated.')
            return redirect('customer360:roadmap_detail', org_id=org.pk, pk=item.pk)
    else:
        form = RoadmapItemForm(instance=item, organization=org)
    return render(request, 'customer360/finance/roadmap_form.html',
                  {'organization': org, 'form': form, 'item': item, 'action': 'Edit'})


@login_required
@require_POST
def roadmap_archive(request, org_id, pk):
    org = access.get_org_or_404(request, org_id)
    item = _item_or_404(org, pk)
    access.require_edit(request, org)
    restore = request.POST.get('restore') == '1'
    with transaction.atomic():
        _set_archived(item, request.user, restore)
        finance.audit(request, 'update' if restore else 'delete', org, 'roadmap_item', item,
                      f'Roadmap item {"restored" if restore else "archived"}: {item}', extra={'archived': item.archived})
    messages.success(request, f'Roadmap item "{item}" {"restored" if restore else "archived"}.')
    if restore:
        return redirect('customer360:roadmap_detail', org_id=org.pk, pk=item.pk)
    return redirect('customer360:roadmap_list', org_id=org.pk)


# -- conversions (explicit POST only) ----------------------------------------------------------

def _detail_url(item):
    return reverse('customer360:roadmap_detail', args=[item.organization_id, item.pk])


@login_required
@require_POST
def roadmap_to_quote(request, org_id, pk):
    """Draft a psa.Quote for the customer from the roadmap item, the way the
    quote form creates one (organization and client = the customer, the
    tax.document_hooks default rate, status draft) with one line at the
    estimate. The item keeps the quote (item.quote); the quote's
    description names the item and `quote.c360_roadmap_items` leads back."""
    org = access.get_org_or_404(request, org_id)
    item = _item_or_404(org, pk)
    access.require_edit(request, org)
    if not finance.can_quote(request, org):
        raise PermissionDenied('Your role may not draft quotes for this customer.')
    if item.archived:
        messages.info(request, 'Restore the roadmap item first.')
        return redirect(_detail_url(item))
    from psa.models import Quote, QuoteLineItem
    from tax.document_hooks import default_tax_rate
    with transaction.atomic():
        item = TechnologyRoadmapItem.objects.select_for_update().get(pk=item.pk)
        if item.quote_id:
            messages.info(request, 'This roadmap item already has a quote.')
            return redirect(_detail_url(item))
        description = item.description.strip()
        description = (f'{description}\n\n' if description else '') + (
            f'Drafted from Customer 360 technology roadmap item #{item.pk} "{item.title}" ({_detail_url(item)}).')
        quote = Quote.objects.create(
            organization=org, client_org=org, title=item.title[:300], description=description, status='draft',
            created_by=request.user, tax_rate=default_tax_rate(org),
            valid_until=timezone.localdate() + timedelta(days=30))
        QuoteLineItem.objects.create(
            quote=quote, description=item.title[:300], quantity=Decimal('1'),
            unit_price=item.estimated_cost if item.estimated_cost is not None else Decimal('0'), sort_order=0)
        quote.recompute_totals()
        item.quote = quote
        item.converted_to_quote_at = timezone.now()
        item.updated_by = request.user
        item.save(update_fields=['quote', 'converted_to_quote_at', 'updated_by', 'updated_at'])
        finance.audit(request, 'update', org, 'roadmap_item', item,
                      f'Roadmap item converted to draft quote {quote.quote_number}: {item}',
                      extra={'conversion': 'quote', 'quote_id': quote.pk, 'quote_number': quote.quote_number})
        finance.audit(request, 'create', org, 'quote', quote,
                      f'Draft quote {quote.quote_number} created from roadmap item "{item}"',
                      extra={'roadmap_item_id': item.pk})
    messages.success(request, f'Draft quote {quote.quote_number} created. Review it before sending.')
    return redirect(_detail_url(item))


@login_required
@require_POST
def roadmap_to_budget(request, org_id, pk):
    """Add a planned budget line for the roadmap item (its estimate, category
    and target year/quarter). The line keeps the item (line.roadmap_item)
    and the item lists its lines (item.budget_lines)."""
    org = finance.budget_org_or_404(request, org_id)
    item = _item_or_404(org, pk)
    _require_budget_edit(request, org)
    if item.archived:
        messages.info(request, 'Restore the roadmap item first.')
        return redirect(_detail_url(item))
    with transaction.atomic():
        item = TechnologyRoadmapItem.objects.select_for_update().get(pk=item.pk)
        if item.budget_lines.filter(archived=False).exists():
            messages.info(request, 'This roadmap item already has a budget line.')
            return redirect(_detail_url(item))
        today = timezone.localdate()
        line = TechnologyBudgetLine.objects.create(
            organization=org, title=item.title[:200], kind='planned_purchase', category=item.category,
            amount=item.estimated_cost if item.estimated_cost is not None else Decimal('0'),
            currency=item.currency or finance.install_currency(),
            fiscal_year=item.target_year or (item.target_date.year if item.target_date else today.year),
            fiscal_quarter=item.target_quarter, status=TechnologyBudgetLine.STATUS_PLANNED,
            quote=item.quote if item.quote_id else None, roadmap_item=item,
            created_by=request.user, updated_by=request.user)
        finance.audit(request, 'create', org, 'budget_line', line, f'Budget line added from roadmap item "{item}"',
                      extra={'after': _snapshot(line, BUDGET_AUDITED), 'roadmap_item_id': item.pk})
        finance.audit(request, 'update', org, 'roadmap_item', item, f'Roadmap item converted to budget line: {item}',
                      extra={'conversion': 'budget_line', 'budget_line_id': line.pk})
    messages.success(request, f'Budget line "{line}" added.')
    return redirect(_detail_url(item))


@login_required
@require_POST
def roadmap_convert(request, org_id, pk, kind):
    """Create a ticket, project, opportunity, requisition or customer
    approval from the roadmap item (customer360.roadmap_conversions). The
    roadmap edit rule and the target's own rule (403 otherwise); a second
    conversion leads to the existing target."""
    if kind not in conversions.KINDS:
        from django.http import Http404
        raise Http404('No such conversion.')
    org = access.get_org_or_404(request, org_id)
    item = _item_or_404(org, pk)
    access.require_edit(request, org)
    if not conversions.can_convert(request, org, kind):
        raise PermissionDenied(f'Your role may not create a {conversions.LABELS[kind]} for this customer.')
    if item.archived:
        messages.info(request, 'Restore the roadmap item first.')
        return redirect(_detail_url(item))
    label = conversions.LABELS[kind]
    try:
        obj, created = conversions.convert(request, org, item, kind)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(_detail_url(item))
    if created:
        messages.success(request, f'{label[:1].upper()}{label[1:]} created from this roadmap item.')
    else:
        messages.info(request, f'This roadmap item already has a {label}.')
    return redirect(_detail_url(item))
