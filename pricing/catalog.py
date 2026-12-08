"""Catalog lookups and plan application (roadmap 68.1-68.4, 70.1).

* `lookup_items` — the quote / invoice / contract editors' item picker: price
  book items that apply to a customer, with the customer's resolved price
  (pricing.services.resolve_price). Internal cost and margin are returned only
  to someone holding `pricing_view_internal_cost_rates` (75.5).
* `link_line` — put a picked item on a quote, invoice or contract line: the
  price book reference and the price snapshot (cost, list price, source),
  keeping the price the person entered. Nothing re-prices an existing line.
* `apply_plan` — a billing contract references a service plan (68.2): the
  plan's hours, SLA, term and prices are copied onto the contract, with the
  plan fee and per-unit prices as bundled services.

Money is Decimal throughout; nothing invents a price: a missing price is
reported missing.
"""
from __future__ import annotations

from decimal import Decimal

from django.db.models import Q

from . import permissions as perms
from .models import ClientServicePlan, PriceBookItem, ServicePlan
from .services import apply_price_to_line, resolve_price

LOOKUP_LIMIT = 25


def items_for_client(client):
    """Active items of active books that apply to `client` (install-wide books
    and the customer's own)."""
    qs = PriceBookItem.objects.filter(is_active=True, price_book__is_active=True).select_related('price_book')
    if client is None:
        return qs.filter(price_book__organization__isnull=True)
    return qs.filter(Q(price_book__organization__isnull=True) | Q(price_book__organization=client))


def _money(v):
    return None if v is None else f'{Decimal(v):.2f}'


def item_row(item, client, user, *, qty=1, contract=None, on_date=None):
    """JSON-safe dict for the picker. Cost and margin only with the cost permission."""
    res = resolve_price(item, client=client, contract=contract, on_date=on_date, qty=qty)
    unit_price = None if res.missing else f'{Decimal(res.unit_price).quantize(Decimal("0.01")):.2f}'
    row = {
        'id': item.pk, 'sku': item.sku, 'name': item.name, 'description': item.description[:300],
        'category': item.category, 'unit': item.unit_of_measure, 'currency': item.effective_currency,
        'recurring': bool(item.is_recurring), 'billing_frequency': item.billing_frequency,
        'billing_frequency_label': item.get_billing_frequency_display() if item.is_recurring else '',
        'unit_price': unit_price, 'missing': res.missing, 'reason': res.reason,
        'source': res.source, 'warnings': list(res.warnings), 'below_minimum': res.below_minimum,
        'book': item.price_book.name, 'has_distributor': bool(item.distributor and item.distributor != 'other'
                                                              and item.vendor_sku),
    }
    if perms.can_view_costs(user):
        row['unit_cost'] = _money(res.unit_cost)
        if res.unit_cost is not None and not res.missing and res.unit_price:
            margin = (Decimal(res.unit_price) - Decimal(res.unit_cost))
            row['margin_pct'] = f'{(margin / Decimal(res.unit_price) * 100).quantize(Decimal("0.1"))}'
    return row


def lookup_items(user, client, query='', *, qty=1, contract=None, limit=LOOKUP_LIMIT):
    qs = items_for_client(client)
    query = (query or '').strip()
    if query:
        qs = qs.filter(Q(sku__icontains=query) | Q(name__icontains=query) | Q(category__icontains=query))
    qs = qs.order_by('category', 'name', 'pk')[:limit]
    return [item_row(i, client, user, qty=qty, contract=contract) for i in qs]


def item_for_client(item_id, client):
    """The PriceBookItem `item_id` if it may be used for `client`, else None."""
    try:
        pk = int(item_id)
    except (TypeError, ValueError):
        return None
    return items_for_client(client).filter(pk=pk).first()


def link_line(line, item, client, *, contract=None, on_date=None):
    """Point `line` at `item` with a fresh price snapshot, keeping the unit
    price already on the line (the editor filled it from the lookup and the
    person may have changed it). Does not save. Returns the PriceResult."""
    return apply_price_to_line(line, item, client=client, contract=contract, on_date=on_date,
                               set_unit_price=False)


def copy_snapshot(src, dst):
    """Carry the snapshot of a line already priced from the catalog."""
    for f in ('price_book_item_id', 'unit_cost', 'list_price_snapshot', 'price_source', 'price_resolved_at'):
        setattr(dst, f, getattr(src, f))


def clear_link(line):
    line.price_book_item = None
    line.unit_cost = None
    line.list_price_snapshot = None
    line.price_source = ''
    line.price_resolved_at = None


# ---------------------------------------------------------------------------
# Service plan -> billing contract (68.2)
# ---------------------------------------------------------------------------

class PlanError(Exception):
    """The plan cannot be applied as asked; the message is for the user."""


MONTHS = {'monthly': 1, 'quarterly': 3, 'yearly': 12}


def plans_for_client(client):
    qs = ServicePlan.objects.filter(is_active=True)
    if client is None:
        return qs.filter(organization__isnull=True)
    return qs.filter(Q(organization__isnull=True) | Q(organization=client))


def plan_fee_rows(plan, client):
    """[(name, quantity, unit_label, unit_price)] of the plan's prices for this
    customer: the negotiated prices and counts of the customer's live
    subscription to the plan when there is one, else the plan's own prices and
    minimums. Prices left blank are not billed."""
    sub = (ClientServicePlan.objects.filter(client_org=client, plan=plan,
                                            status__in=ClientServicePlan.LIVE_STATUSES)
           .order_by('-start_date', '-pk').first()) if client is not None else None

    def price(field):
        return sub.effective(field) if sub is not None else getattr(plan, field)

    def count(field, minimum):
        v = getattr(sub, field, None) if sub is not None else None
        if v is None:
            v = getattr(plan, minimum)
        return Decimal(v) if v else None

    rows = []
    if price('monthly_price') is not None:
        rows.append((f'{plan.name} plan', Decimal('1'), '', Decimal(price('monthly_price'))))
    for field, cnt, minimum, label in (('per_user_price', 'users', 'minimum_users', 'user'),
                                       ('per_device_price', 'devices', 'minimum_devices', 'device'),
                                       ('per_server_price', 'servers', 'minimum_servers', 'server')):
        p = price(field)
        if p is None:
            continue
        q = count(cnt, minimum)
        if q is None:
            continue
        rows.append((f'{plan.name} — per {label}', q, label, Decimal(p)))
    return rows, sub


def apply_plan(contract, plan, user, *, add_fees=True):
    """Make `contract` reference `plan` and copy its terms. Returns a list of
    what changed (for the message and the audit entry). Fees are added only
    once: a fee already on the contract (same name) is not added again."""
    from audit.models import AuditLog
    from psa.models import ContractBundleItem
    if not plan.applies_to(contract.client_org_id):
        raise PlanError('That plan is another customer\'s own plan.')
    if not plan.is_active:
        raise PlanError('That plan is inactive.')
    changes = []
    contract.service_plan = plan
    months = MONTHS.get(contract.billing_frequency, 1)
    if plan.included_support_hours is not None:
        hours = (Decimal(plan.included_support_hours) * months).quantize(Decimal('0.01'))
        if contract.total_hours != hours:
            contract.total_hours = hours
            changes.append(f'included hours {hours} per billing period')
    if plan.sla_matrix and not contract.sla_matrix:
        contract.sla_matrix = dict(plan.sla_matrix)
        changes.append('SLA')
    included = [pi for pi in plan.plan_items.select_related('item').order_by('sort_order', 'pk')
                if pi.is_included]
    if included and not contract.inclusions:
        contract.inclusions = '\n'.join(f'{pi.item.name} × {pi.quantity}' for pi in included)
        changes.append('inclusions')
    contract.save()
    if add_fees:
        existing = set(contract.bundle_items.values_list('name', flat=True))
        rows, _sub = plan_fee_rows(plan, contract.client_org)
        order = contract.bundle_items.count()
        added = 0
        for name, qty, unit, price in rows:
            if name[:200] in existing:
                continue
            ContractBundleItem.objects.create(
                contract=contract, name=name[:200], quantity=qty, unit_label=unit[:40], unit_price=price,
                recurring_period='monthly', sort_order=order, price_source='pricing:service_plan')
            order += 1
            added += 1
        if added:
            changes.append(f'{added} plan fee line(s)')
    ClientServicePlan.objects.filter(client_org=contract.client_org, plan=plan, contract__isnull=True,
                                     status__in=ClientServicePlan.LIVE_STATUSES).update(contract=contract)
    AuditLog.log(user=user, action='update', organization=contract.organization, object_type='psa.Contract',
                 object_id=contract.pk, object_repr=contract.name[:200],
                 description=f'Service plan "{plan.name}" applied: ' + (', '.join(changes) or 'no changes'),
                 extra_data={'service_plan_id': plan.pk})
    return changes
