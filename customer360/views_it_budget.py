"""116.43 IT roadmap and budget pages.

* ``it_budget`` — the multi-year budget of the customer's initiatives
  (roadmap items) by category, year and quarter, and the suggestions
  computed from lifecycle replacements, technology-standard gaps and risk
  findings (customer360.it_budget). Customer 360 read rule
  (customer360.access: MSP staff, the customer inside the user's reach; 404
  otherwise); suggestions also need the source's own read permission.
* ``it_budget_accept`` — POST only, the roadmap edit rule (``assets_edit``,
  403 otherwise): the suggestion named by its key is recomputed on the
  server and becomes a proposed roadmap item linked to its source record.
  Audited (customer360.finance.audit).
* ``it_budget_export`` — CSV of the initiatives and suggestions, the read
  rule plus ``reports_export`` at the customer (403 otherwise), formula-safe
  (core.csv_safe) and audited before the file leaves
  (audit.guard.audited_export).
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.http import require_POST

from audit.guard import audited_export

from . import access, finance, it_budget


def _years(request):
    return it_budget.horizon(it_budget.parse_years(request.GET.get('years') or request.POST.get('years')))


def _money_or_none(value, currency):
    return finance.money(value, currency) if value is not None else ''


@login_required
def it_budget_page(request, org_id):
    org = access.get_org_or_404(request, org_id)
    years = _years(request)
    plans, counted, apart = it_budget.plan_for(org, years)
    suggestions, notes = it_budget.suggestions_for(request, org, years)
    for s in suggestions:
        s.one_time_display = _money_or_none(s.one_time, s.currency)
        s.recurring_display = _money_or_none(s.recurring, s.currency)
    for i in counted + apart:
        i.cost_display = _money_or_none(i.estimated_cost, i.currency)
        i.recurring_display = _money_or_none(i.recurring_cost, i.currency)
    suggested_plans = it_budget.build_plan([s.line() for s in suggestions], years)
    return render(request, 'customer360/finance/it_budget.html', {
        'organization': org, 'years': years, 'year_count': len(years), 'year_choices': it_budget.YEAR_CHOICES,
        'plans': plans, 'items': counted, 'apart': apart,
        'suggestions': suggestions, 'suggested_plans': suggested_plans,
        'suggestions_missing': sum(1 for s in suggestions if not s.has_estimate), 'notes': notes,
        'can_edit': access.can_edit(request, org), 'can_export': it_budget.can_export(request, org),
    })


@login_required
@require_POST
def it_budget_accept(request, org_id):
    org = access.get_org_or_404(request, org_id)
    access.require_edit(request, org)
    key = (request.POST.get('key') or '')[:80]
    years = _years(request)
    item = it_budget.accept(request, org, key, years)
    if item is None:
        messages.info(request, 'That suggestion is no longer open: it is already on the roadmap or its source '
                               'record changed.')
        return redirect(f"{_page_url(org)}?years={len(years)}")
    messages.success(request, f'"{item}" added to the roadmap as a proposed item. Review its estimate and target.')
    return redirect('customer360:roadmap_detail', org_id=org.pk, pk=item.pk)


def _page_url(org):
    from django.urls import reverse
    return reverse('customer360:it_budget', args=[org.pk])


CSV_HEADER = ['Type', 'Title', 'Category', 'Status', 'Priority', 'Target year', 'Target quarter', 'One-time cost',
              'Recurring cost', 'Recurring period', 'Recurring per year', 'Currency', 'Has estimate',
              'Estimate basis', 'Source', 'Owner']


def _item_row(item, categories):
    return ['Initiative', item.title, categories.get(item.category, item.category), item.get_status_display(),
            item.get_priority_display(), item.target_year or '', item.target_quarter or '',
            _num(item.estimated_cost), _num(item.recurring_cost),
            item.get_recurring_period_display() if item.recurring_cost is not None else '',
            _num(item.recurring_annual), item.currency, 'yes' if item.has_estimate else 'no', '',
            item.get_source_kind_display() if item.source_kind else '',
            item.owner.get_username() if item.owner_id else '']


def _suggestion_row(s, categories):
    return ['Suggestion', s.title, categories.get(s.category, s.category), 'Not accepted', s.priority.title(),
            s.year, s.quarter, _num(s.one_time), _num(s.recurring),
            ('Per month' if s.recurring_period == 'monthly' else 'Per year') if s.recurring is not None else '',
            _num(s.recurring_annual), s.currency, 'yes' if s.has_estimate else 'no', s.basis,
            f'{s.kind_label}: {s.source_label}', '']


def _num(value):
    return '' if value is None else str(value)


@login_required
@audited_export('customer360_it_budget_export', object_type='customer360.it_budget')
def it_budget_export(request, org_id):
    import io

    from core import csv_safe
    from .models.finance import CATEGORY_CHOICES
    org = access.get_org_or_404(request, org_id)
    if not it_budget.can_export(request, org):
        raise PermissionDenied('Your role may not export reports for this customer.')
    years = _years(request)
    counted, apart = it_budget.budget_items(org)
    suggestions, _notes = it_budget.suggestions_for(request, org, years)
    categories = dict(CATEGORY_CHOICES)
    buf = io.StringIO()
    writer = csv_safe.writer(buf)
    writer.writerow(CSV_HEADER)
    for item in counted + apart:
        writer.writerow(_item_row(item, categories))
    for s in suggestions:
        writer.writerow(_suggestion_row(s, categories))
    response = HttpResponse(buf.getvalue(), content_type='text/csv; charset=utf-8')
    name = slugify(org.name) or f'customer-{org.pk}'
    response['Content-Disposition'] = (f'attachment; filename="it-budget-{name}-'
                                       f'{timezone.localdate().isoformat()}.csv"')
    response['Cache-Control'] = 'no-store'
    return response
