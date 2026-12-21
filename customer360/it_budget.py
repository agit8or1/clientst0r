"""116.43 Customer IT roadmap and budget.

The initiatives are the customer's technology roadmap items
(customer360.TechnologyRoadmapItem, 116.20) with a one-time and a recurring
cost, an owner and a link to the record they came from. This module adds:

* ``build_plan(items, years)`` — the multi-year budget: per currency, per
  category and year the one-time and the recurring cost, the one-time cost
  per quarter, and per year how many lines have no estimate. Only items in
  BUDGET_STATUSES count; deferred and declined ones are listed apart. A
  recurring cost counts from its target quarter on (that year pro rata by
  quarter, full years after). Currencies are never converted: each one has
  its own table.
* ``suggestions_for(request, org, years)`` — lines computed from the
  customer's records, never stored until a technician accepts one
  (``accept``):
  - lifecycle replacements: assets reaching end of life
    (``Asset.get_end_of_life_date``), end of vendor support, warranty end or
    an operating system's end of support inside the horizon (passed dates
    land in the current quarter, marked overdue). The estimate is the
    budget of the technology standard that applies to the asset
    (``TechnologyStandard.budget_amount``) or else the asset's recorded
    purchase cost, and says which; with neither it is "no estimate".
  - technology-standard gaps: assets outside their standard (prohibited, not
    approved, below the minimum specification, customer360.standards); the
    estimate is the standard's budget when it has one.
  - risk findings: open Threat & Exposure findings (not accepted risks or
    those awaiting verification) with their own one-time and monthly cost
    estimates — only while that module is on and for users who may see the
    findings (``threat_view_details``).
  Lifecycle and standard suggestions name assets and need ``assets_view``.
  An asset or finding already on the roadmap (an item that is not archived
  with that source) is not suggested again.

Nothing here invents a figure: an unknown cost stays None and every total
says how many of its lines have no estimate.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from . import access, finance

DEFAULT_YEARS = 4
YEAR_CHOICES = (3, 4, 5)
SUGGESTION_LIMIT = 300
RISK_VIEW_PERM = 'threat_view_details'
EXPORT_PERM = 'reports_export'
# Open Threat & Exposure finding statuses that still call for spending.
RISK_EXCLUDED_STATUSES = ('accepted_risk', 'pending_verification', 'remediated', 'false_positive')
SEVERITY_PRIORITY = {'critical': 'critical', 'high': 'high', 'medium': 'medium', 'low': 'low', 'info': 'low'}
KIND_LABELS = {'lifecycle': 'Lifecycle replacement', 'standard_gap': 'Technology standard gap',
               'risk_finding': 'Risk finding'}


# -- periods --------------------------------------------------------------------------

def quarter_of(d):
    return (d.month - 1) // 3 + 1


def horizon(years=DEFAULT_YEARS, today=None):
    today = today or timezone.localdate()
    years = years if years in YEAR_CHOICES else DEFAULT_YEARS
    return [today.year + i for i in range(years)]


def parse_years(value):
    try:
        n = int(value)
    except (TypeError, ValueError):
        return DEFAULT_YEARS
    return n if n in YEAR_CHOICES else DEFAULT_YEARS


def _next_quarter(today):
    q = quarter_of(today)
    return (today.year + (1 if q == 4 else 0), q % 4 + 1)


def _slot(d, today):
    """(year, quarter, overdue) for a due date: a passed date is due now."""
    if d < today:
        return today.year, quarter_of(today), True
    return d.year, quarter_of(d), False


# -- budget lines (initiatives and suggestions alike) --------------------------------------

@dataclass
class Line:
    title: str
    category: str
    year: int | None
    quarter: int | None
    one_time: Decimal | None
    recurring_annual: Decimal | None
    currency: str

    @property
    def has_estimate(self):
        return self.one_time is not None or self.recurring_annual is not None


def item_line(item):
    year = item.target_year or (item.target_date.year if item.target_date else None)
    quarter = item.target_quarter or (quarter_of(item.target_date) if item.target_date else None)
    return Line(item.title, item.category, year, quarter, item.estimated_cost, item.recurring_annual,
                item.currency or 'USD')


def _recurring_share(line, year):
    """The part of the line's annual recurring cost that falls in `year`."""
    if line.recurring_annual is None or line.year is None or year < line.year:
        return Decimal('0')
    if year == line.year and line.quarter:
        return (line.recurring_annual * Decimal(5 - line.quarter) / Decimal(4)).quantize(Decimal('0.01'))
    return line.recurring_annual


def build_plan(lines, years):
    """[{currency, years, rows, totals, quarters, unscheduled, later, missing}]
    per currency (the install currency's table first when present)."""
    from .models.finance import CATEGORY_CHOICES
    labels = dict(CATEGORY_CHOICES)
    by_currency = defaultdict(list)
    for ln in lines:
        by_currency[ln.currency].append(ln)
    out = []
    for currency, group in by_currency.items():
        out.append(_currency_plan(currency, group, years, labels))
    install = finance.install_currency()
    out.sort(key=lambda p: (p['currency'] != install, p['currency']))
    return out


def _money(value, currency):
    return finance.money(value, currency)


def _bucket_lines(lines, years):
    """Spread the lines over category/year cells and quarters; collect unscheduled and later lines."""
    first, last = years[0], years[-1]
    cells = defaultdict(lambda: defaultdict(lambda: [Decimal('0'), Decimal('0')]))  # cat -> year -> [one, rec]
    quarters = defaultdict(lambda: defaultdict(Decimal))  # year -> q (0 = none) -> one-time
    missing = defaultdict(int)
    unscheduled, later = [], []
    for ln in lines:
        if ln.year is None:
            unscheduled.append(ln)
            continue
        if ln.year > last:
            later.append(ln)
            continue
        if ln.year >= first:
            _add_one_time(ln, cells, quarters, missing)
        _add_recurring(ln, years, cells)
    return cells, quarters, missing, unscheduled, later


def _add_one_time(ln, cells, quarters, missing):
    if ln.one_time is not None:
        cells[ln.category][ln.year][0] += ln.one_time
        quarters[ln.year][ln.quarter or 0] += ln.one_time
    if not ln.has_estimate:
        missing[ln.year] += 1


def _add_recurring(ln, years, cells):
    for y in years:
        share = _recurring_share(ln, y)
        if share:
            cells[ln.category][y][1] += share


def _category_rows(cells, years, labels, currency):
    rows = []
    order = list(labels)
    for cat in sorted(cells, key=lambda c: order.index(c) if c in order else 99):
        row_cells = []
        total = Decimal('0')
        for y in years:
            one, rec = cells[cat][y]
            total += one + rec
            row_cells.append({'one_time': one, 'recurring': rec, 'one_time_display': _money(one, currency),
                              'recurring_display': _money(rec, currency)})
        rows.append({'category': cat, 'label': labels.get(cat, cat), 'cells': row_cells, 'total': total,
                     'total_display': _money(total, currency)})
    return rows


def _year_totals(cells, years, missing, currency):
    totals = []
    for y in years:
        one = sum((cells[c][y][0] for c in cells), Decimal('0'))
        rec = sum((cells[c][y][1] for c in cells), Decimal('0'))
        totals.append({'year': y, 'one_time': one, 'recurring': rec, 'total': one + rec,
                       'one_time_display': _money(one, currency), 'recurring_display': _money(rec, currency),
                       'total_display': _money(one + rec, currency), 'missing': missing.get(y, 0)})
    return totals


def _currency_plan(currency, lines, years, labels):
    cells, quarters, missing, unscheduled, later = _bucket_lines(lines, years)
    rows = _category_rows(cells, years, labels, currency)
    totals = _year_totals(cells, years, missing, currency)
    grand = sum((t['total'] for t in totals), Decimal('0'))
    quarter_rows = [{'year': y, 'cells': [_money(quarters[y].get(q, Decimal('0')), currency) for q in (1, 2, 3, 4, 0)]}
                    for y in years]
    unscheduled_missing = sum(1 for ln in unscheduled if not ln.has_estimate)
    return {
        'currency': currency, 'years': years, 'rows': rows, 'totals': totals,
        'grand_total': grand, 'grand_total_display': _money(grand, currency),
        'quarters': quarter_rows,
        'unscheduled': len(unscheduled), 'unscheduled_missing': unscheduled_missing,
        'later': len(later),
        'missing': sum(missing.values()) + unscheduled_missing,
        'line_count': len(lines),
    }

def budget_items(org):
    """The customer's initiatives that count in the budget, and those that do not."""
    from .models import TechnologyRoadmapItem
    items = list(TechnologyRoadmapItem.objects.filter(organization=org, archived=False)
                 .select_related('owner').order_by('target_year', 'target_quarter', 'title'))
    counted = [i for i in items if i.counts_in_budget]
    apart = [i for i in items if not i.counts_in_budget]
    return counted, apart


def plan_for(org, years):
    counted, apart = budget_items(org)
    return build_plan([item_line(i) for i in counted], years), counted, apart


def year_summary(org, years):
    """Compact per-year totals for the Customer 360 card (install currency
    table only; other currencies are counted)."""
    plans, counted, _apart = plan_for(org, years)
    install = finance.install_currency()
    main = next((p for p in plans if p['currency'] == install), None)
    return {'plan': main, 'other_currencies': [p['currency'] for p in plans if p is not main],
            'count': len(counted)}


# -- suggestions ---------------------------------------------------------------------------

@dataclass
class Suggestion:
    key: str
    kind: str
    title: str
    detail: str
    category: str
    year: int
    quarter: int
    priority: str = 'medium'
    overdue: bool = False
    one_time: Decimal | None = None
    recurring: Decimal | None = None
    recurring_period: str = 'monthly'
    currency: str = 'USD'
    basis: str = ''
    asset: object = None
    source_model: str = ''      # 'assets.asset' | 'customer360.technologystandard' | 'threat_exposure.finding'
    source_id: int | None = None
    source_label: str = ''
    source_url: str = ''
    source_finding: str = ''
    extra: dict = field(default_factory=dict)

    @property
    def kind_label(self):
        return KIND_LABELS.get(self.kind, self.kind)

    @property
    def recurring_annual(self):
        if self.recurring is None:
            return None
        return self.recurring if self.recurring_period == 'annual' else self.recurring * 12

    @property
    def has_estimate(self):
        return self.one_time is not None or self.recurring is not None

    @property
    def target_label(self):
        return f'Q{self.quarter} {self.year}'

    def line(self):
        return Line(self.title, self.category, self.year, self.quarter, self.one_time, self.recurring_annual,
                    self.currency)


def _perm(request, org, perm):
    if request.user.is_superuser:
        return True
    from accounts.permission_utils import has_perm_for_org
    return bool(has_perm_for_org(request.user, org, perm))


def can_see_assets(request, org):
    return access.can_view(request, org) and _perm(request, org, 'assets_view')


def can_see_risks(request, org):
    try:
        from threat_exposure import access as te_access
        return bool(te_access.has_perm(request.user, org, RISK_VIEW_PERM))
    except Exception:  # noqa: BLE001 - fail closed
        return False


def can_export(request, org):
    return access.can_view(request, org) and _perm(request, org, EXPORT_PERM)


def _taken(org):
    """(source keys, asset ids) already on the roadmap (items not archived)."""
    from .models import TechnologyRoadmapItem
    keys, assets = set(), set()
    for key, asset_id in (TechnologyRoadmapItem.objects.filter(organization=org, archived=False)
                          .values_list('source_key', 'source_asset_id')):
        if key:
            keys.add(key)
        if asset_id:
            assets.add(asset_id)
    return keys, assets


def _standard_budget(applies, currency):
    """(amount, basis, standard) of the first applying standard with a budget
    in `currency` (or no currency given), else (None, '', None)."""
    for eff in applies:
        std = eff.standard
        if std.budget_amount is not None and (std.budget_currency or currency).upper() == currency:
            unit = f' ({std.budget_unit})' if std.budget_unit else ''
            return std.budget_amount, f'{std.category.name} standard budget{unit}', std
    return None, '', None


def replacement_estimate(asset, applies, currency):
    amount, basis, _std = _standard_budget(applies, currency)
    if amount is not None:
        return amount, basis
    if asset.purchase_cost is not None:
        return asset.purchase_cost, 'original purchase cost of the asset'
    return None, ''


def _eol_trigger(asset, today, end):
    eol = asset.get_end_of_life_date()
    if not (eol and eol <= end):
        return None
    label = 'End of life' if asset.vendor_end_of_life else 'Estimated end of life'
    return (eol, 'end_of_life' if eol < today else 'end_of_life_soon', f'{label} {eol:%Y-%m-%d}')


def _support_trigger(asset, today, end):
    eos = asset.vendor_end_of_support
    if not (eos and eos <= end):
        return None
    return (eos, 'end_of_support', f'End of vendor support {eos:%Y-%m-%d}')


def _warranty_trigger(asset, today, end):
    w = asset.warranty_expiry
    if not (w and w <= end):
        return None
    return (w, 'warranty_expired' if w < today else 'warranty_expiring', f'Warranty ends {w:%Y-%m-%d}')


def _os_trigger(asset, today, end):
    from .lifecycle import os_release
    hit = os_release(asset)
    if not (hit and hit[1] <= end):
        return None
    return (hit[1], 'unsupported_os', f'{hit[0]} support ends {hit[1]:%Y-%m-%d}')


_LIFECYCLE_TRIGGERS = (_eol_trigger, _support_trigger, _warranty_trigger, _os_trigger)


def _lifecycle_triggers(asset, today, end):
    """[(due date, kind, text)] inside the horizon, earliest first."""
    out = [t for t in (fn(asset, today, end) for fn in _LIFECYCLE_TRIGGERS) if t is not None]
    out.sort(key=lambda t: t[0])
    return out


def _asset_rows(org):
    from assets.models import Asset
    from core.customer_ops import ASSET_SCAN_LIMIT
    rows = list(Asset.objects.filter(organization=org, replaced_by__isnull=True)
                .select_related('equipment_model__vendor').order_by('name')[:ASSET_SCAN_LIMIT + 1])
    return rows[:ASSET_SCAN_LIMIT], len(rows) > ASSET_SCAN_LIMIT


def _asset_url(asset):
    return reverse('assets:asset_detail', args=[asset.pk])


def _lifecycle_suggestion(asset, triggers, applies, deviations, today, currency, current_kinds):
    due, kind, _text = triggers[0]
    year, quarter, overdue = _slot(due, today)
    verb = {'unsupported_os': 'Upgrade or replace', 'warranty_expired': 'Replace or extend warranty',
            'warranty_expiring': 'Replace or extend warranty'}.get(kind, 'Replace')
    amount, basis = replacement_estimate(asset, applies, currency)
    detail = '; '.join(t[2] for t in triggers)
    if deviations:
        detail += '; outside the technology standard: ' + ' '.join(d.message for d in deviations)
    days = (due - today).days
    priority = 'high' if overdue else ('medium' if days <= 365 else 'low')
    return Suggestion(
        key=f'lifecycle:{asset.pk}', kind='lifecycle', title=f'{verb}: {asset.name}'[:200], detail=detail[:1000],
        category='software' if kind == 'unsupported_os' else 'hardware', year=year, quarter=quarter,
        priority=priority, overdue=overdue, one_time=amount, currency=currency, basis=basis, asset=asset,
        source_model='assets.asset', source_id=asset.pk, source_label=asset.name, source_url=_asset_url(asset),
        source_finding=kind if kind in current_kinds else '')


GROUP_CATEGORY = {'hardware': 'hardware', 'software': 'software', 'platform': 'cloud'}


def _gap_category(std):
    return GROUP_CATEGORY.get(getattr(std.category, 'group', '') if std else '', 'hardware')


def _gap_standard(deviations, effective):
    first = deviations[0]
    eff = effective.get(first.category_id) if first.category_id else None
    return eff.standard if eff else None


def _gap_budget(std, currency):
    """(amount, basis) from the standard's budget when it is in this currency, else (None, '')."""
    if std is None or std.budget_amount is None or (std.budget_currency or currency).upper() != currency:
        return None, ''
    unit = f' ({std.budget_unit})' if std.budget_unit else ''
    return std.budget_amount, f'{std.category.name} standard budget{unit}'


def _gap_source(asset, std, org):
    """Source fields of a standard-gap suggestion: the standard when there is one, else the asset."""
    if std is None:
        return {'source_model': 'assets.asset', 'source_id': asset.pk, 'source_label': asset.name,
                'source_url': _asset_url(asset)}
    url = reverse('customer360:customer_standard_edit', args=[org.pk, std.category.slug])
    return {'source_model': 'customer360.technologystandard', 'source_id': std.pk,
            'source_label': f'{std.category.name} standard', 'source_url': url or _asset_url(asset)}


def _gap_suggestion(asset, deviations, effective, today, currency, org):
    std = _gap_standard(deviations, effective)
    amount, basis = _gap_budget(std, currency)
    year, quarter = _next_quarter(today)
    return Suggestion(
        key=f'standard:{asset.pk}', kind='standard_gap', title=f'Bring to standard: {asset.name}'[:200],
        detail=' '.join(d.message for d in deviations)[:1000], category=_gap_category(std), year=year,
        quarter=quarter, priority='high' if any(d.kind == 'prohibited' for d in deviations) else 'medium',
        one_time=amount, currency=currency, basis=basis, asset=asset, **_gap_source(asset, std, org))


def _asset_suggestions(org, today, end, currency, taken_keys, taken_assets):
    from . import standards
    from .lifecycle import asset_findings
    rows, truncated = _asset_rows(org)
    effective = standards.load_effective(org)
    settings = _settings()
    out = []
    for asset in rows:
        if asset.pk in taken_assets:
            continue
        applies, deviations = standards.assess_asset(asset, effective) if len(effective) else ([], [])
        triggers = _lifecycle_triggers(asset, today, end)
        if triggers and f'lifecycle:{asset.pk}' not in taken_keys:
            current = {f.kind for f in asset_findings(asset, today, settings)}
            out.append(_lifecycle_suggestion(asset, triggers, applies, deviations, today, currency, current))
        elif deviations and not triggers and f'standard:{asset.pk}' not in taken_keys:
            out.append(_gap_suggestion(asset, deviations, effective, today, currency, org))
    return out, truncated


def _settings():
    from core.models import SystemSetting
    return SystemSetting.get_settings_for_request()


def _risk_suggestions(org, today, end, currency, taken_keys):
    from threat_exposure.models import Finding
    rows = (Finding.objects.filter(organization=org).exclude(status__in=RISK_EXCLUDED_STATUSES)
            .order_by('target_date', 'first_identified_at')[:SUGGESTION_LIMIT])
    out = []
    for f in rows:
        key = f'risk:{f.pk}'
        if key in taken_keys:
            continue
        if f.target_date and f.target_date > end:
            continue
        if f.target_date:
            year, quarter, overdue = _slot(f.target_date, today)
        else:
            (year, quarter), overdue = _next_quarter(today), False
        out.append(Suggestion(
            key=key, kind='risk_finding', title=f.title[:200],
            detail=(f.recommended_remediation or f.description or '')[:1000], category='security', year=year,
            quarter=quarter, priority=SEVERITY_PRIORITY.get(f.severity, 'medium'), overdue=overdue,
            one_time=f.estimated_one_time_cost, recurring=f.estimated_monthly_cost, recurring_period='monthly',
            currency=currency, basis='the finding\'s own estimate' if (
                f.estimated_one_time_cost is not None or f.estimated_monthly_cost is not None) else '',
            source_model='threat_exposure.finding', source_id=f.pk, source_label=f'Finding: {f.title}'[:200],
            source_url=reverse('threat_exposure:finding_detail', args=[org.pk, f.pk])))
    return out


def suggestions_for(request, org, years, today=None):
    """(suggestions, notes): what this user may see, worst first by date.
    `notes` lists what was left out and why."""
    today = today or timezone.localdate()
    end = date(years[-1], 12, 31)
    currency = finance.install_currency()
    taken_keys, taken_assets = _taken(org)
    out, notes = [], []
    if can_see_assets(request, org):
        assets, truncated = _asset_suggestions(org, today, end, currency, taken_keys, taken_assets)
        out.extend(assets)
        if truncated:
            notes.append('Only the first assets were checked; the customer has more.')
    else:
        notes.append('Lifecycle and standard suggestions need permission to see this customer\'s assets.')
    if can_see_risks(request, org):
        out.extend(_risk_suggestions(org, today, end, currency, taken_keys))
    out.sort(key=lambda s: (s.year, s.quarter, {'critical': 0, 'high': 1, 'medium': 2, 'low': 3}[s.priority],
                            s.title.lower()))
    return out[:SUGGESTION_LIMIT], notes


# -- accepting a suggestion ------------------------------------------------------------------

def _content_type(model_key):
    from django.contrib.contenttypes.models import ContentType
    app_label, model = model_key.split('.')
    return ContentType.objects.get_by_natural_key(app_label, model)


def accept(request, org, key, years):
    """Create the initiative for suggestion `key`, recomputed here for this
    user and customer (nothing from the browser but the key). Returns the
    new item, or None when there is no such suggestion (any more)."""
    from django.db import transaction

    from .models import TechnologyRoadmapItem
    suggestions, _notes = suggestions_for(request, org, years)
    s = next((x for x in suggestions if x.key == key), None)
    if s is None:
        return None
    with transaction.atomic():
        if TechnologyRoadmapItem.objects.select_for_update().filter(
                organization=org, archived=False, source_key=s.key).exists():
            return None
        description = s.detail
        if s.basis:
            description += f'\n\nEstimate from the {s.basis}.'
        elif not s.has_estimate:
            description += '\n\nNo cost estimate on record.'
        item = TechnologyRoadmapItem.objects.create(
            organization=org, title=s.title, description=description.strip(), category=s.category,
            priority=s.priority, status=TechnologyRoadmapItem.STATUS_PROPOSED, target_year=s.year,
            target_quarter=s.quarter, estimated_cost=s.one_time, recurring_cost=s.recurring,
            recurring_period=s.recurring_period, currency=s.currency, source_kind=s.kind, source_key=s.key,
            source_content_type=_content_type(s.source_model), source_object_id=s.source_id,
            source_finding=s.source_finding, source_asset=s.asset, created_by=request.user,
            updated_by=request.user)
        if s.asset is not None:
            item.assets.add(s.asset)
        finance.audit(request, 'create', org, 'roadmap_item', item,
                      f'Roadmap item added from a {s.kind_label.lower()} suggestion: {item}',
                      extra={'suggestion': s.key, 'source_kind': s.kind, 'source_model': s.source_model,
                             'source_id': s.source_id, 'estimated_cost': _s(s.one_time),
                             'recurring_cost': _s(s.recurring), 'basis': s.basis})
    return item


def _s(value):
    return None if value is None else str(value)


# -- the source link of an initiative ------------------------------------------------------

def source_link(request, item):
    """{'label', 'url' (or ''), 'kind_label'} for the record the item was
    accepted from, or None. The record must belong to the item's customer;
    the link is shown only to users who may open it."""
    if not item.source_kind or not item.source_content_type_id or not item.source_object_id:
        return None
    model = item.source_content_type.model_class()
    if model is None:
        return None
    obj = model._default_manager.filter(pk=item.source_object_id).first()
    kind_label = dict(item.SOURCE_KIND_CHOICES).get(item.source_kind, '')
    if obj is None:
        return {'label': 'The source record no longer exists', 'url': '', 'kind_label': kind_label}
    return _source_link_for(request, item.source_content_type.natural_key(), obj, item.organization, kind_label)


def _source_link_for(request, key, obj, org, kind_label):
    """The link for an existing source record; None when it is outside the item's customer or of no known kind."""
    org_id = getattr(obj, 'organization_id', None)
    if key == ('customer360', 'technologystandard'):
        if org_id not in (None, org.pk):
            return None
        url = reverse('customer360:customer_standard_edit', args=[org.pk, obj.category.slug])
        return {'label': f'{obj.category.name} standard', 'url': url, 'kind_label': kind_label}
    if org_id != org.pk:
        return None
    if key == ('assets', 'asset'):
        url = _asset_url(obj) if can_see_assets(request, org) else ''
        return {'label': obj.name, 'url': url, 'kind_label': kind_label}
    if key == ('threat_exposure', 'finding'):
        if not can_see_risks(request, org):
            return {'label': 'A risk finding (you may not open it)', 'url': '', 'kind_label': kind_label}
        url = reverse('threat_exposure:finding_detail', args=[org.pk, obj.pk])
        return {'label': obj.title, 'url': url, 'kind_label': kind_label}
    return None
