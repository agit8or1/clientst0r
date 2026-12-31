"""Migration scenarios for a set of findings (158). Pure: data in, plan out.

Every scenario picks a wanted date per item. Three rules then apply to all of
them, whatever the budget: something not allowed today is immediate, nothing
is planned after its policy date, and what an item depends on comes no later
than the item itself. A budget never moves work: it only shows what is short.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

PHASES = (('now', 'Immediately', 7), ('d30', 'First 30 days', 30), ('d90', 'First 90 days', 90),
          ('m6', 'Within 6 months', 183), ('m12', 'Within 12 months', 365), ('m24', 'Within 24 months', 730),
          ('later', 'Later', None))
SCENARIOS = (
    ('minimum', 'Only what cannot wait'), ('risk', 'Highest risk first'), ('cost', 'As late as the policy allows'),
    ('fast', 'Everything within a year'), ('refresh', 'Together with hardware replacement'),
    ('vendor', 'When the vendor supports it'), ('own', 'Own dates'),
)
BY_LEVEL = {'critical': 7, 'high': 90, 'medium': 365}
LEVEL_ORDER = ('critical', 'high', 'medium', 'low', 'unknown', 'informational')
LATER = 1095
SERIOUS = frozenset({'critical', 'high', 'medium'})


@dataclass(frozen=True)
class Item:
    id: int
    title: str
    level: str
    urgent: bool = False
    deadline: date | None = None
    hours: Decimal | None = None
    cost: Decimal | None = None
    monthly: Decimal | None = None
    downtime: int | None = None
    refresh_on: date | None = None
    vendor: str = 'unknown'             # available, not_available, unknown
    vendor_on: date | None = None
    wanted_on: date | None = None
    needs: frozenset = frozenset()


@dataclass
class Plan:
    scenario: str
    dates: dict = field(default_factory=dict)       # item id -> date
    phases: list = field(default_factory=list)      # [(key, label, [Item])]
    totals: dict = field(default_factory=dict)
    unmet: list = field(default_factory=list)       # [(Item, why)]
    blockers: list = field(default_factory=list)
    remaining: list = field(default_factory=list)   # serious items left after a year
    shortfall: Decimal | None = None


def _wanted(item, scenario, today):
    """The date a scenario would like, before the common rules."""
    by_level = today + timedelta(days=BY_LEVEL.get(item.level, 730))
    late = today + timedelta(days=LATER)
    return {
        'minimum': late, 'risk': by_level, 'cost': item.deadline or late, 'fast': min(by_level, today + timedelta(365)),
        'refresh': item.refresh_on or by_level, 'vendor': item.vendor_on or by_level, 'own': item.wanted_on or by_level,
    }[scenario]


def _date(item, scenario, today):
    if item.urgent:
        return today
    wanted = max(_wanted(item, scenario, today), today)
    return min(wanted, max(item.deadline, today)) if item.deadline else wanted


def _pull_forward(items, dates):
    """A prerequisite is due no later than what needs it. Dates only move
    earlier, so this ends even when items depend on each other in a circle."""
    moved = True
    while moved:
        moved = False
        for item in items:
            for need in item.needs & dates.keys():
                if dates[need] > dates[item.id]:
                    dates[need], moved = dates[item.id], True


def _phase(day, today):
    return next(key for key, _label, limit in PHASES if limit is None or (day - today).days <= limit)


def price(item, rate):
    """One-time price, or None when a part of it is unknown."""
    if item.cost is None or item.hours is None or (item.hours and rate is None):
        return None
    return (item.cost + item.hours * (rate or Decimal(0))).quantize(Decimal('0.01'), ROUND_HALF_UP)


def _sum(values):
    return sum((value for value in values if value is not None), Decimal(0))


def _totals(items, dates, rate, today):
    prices = {item.id: price(item, rate) for item in items}
    year = today + timedelta(days=365)
    return {'items': len(items), 'known': _sum(prices.values()), 'unpriced': list(prices.values()).count(None),
            'first_year': _sum(prices[i.id] for i in items if dates[i.id] <= year),
            'monthly': _sum(i.monthly for i in items), 'hours': _sum(i.hours for i in items),
            'no_hours': sum(i.hours is None for i in items), 'downtime': sum(i.downtime or 0 for i in items),
            'no_downtime': sum(i.downtime is None for i in items)}


def _unmet(items, today):
    for item in items:
        if item.urgent:
            yield item, 'Not allowed today'
        elif item.deadline and item.deadline <= today:
            yield item, f'The policy date {item.deadline:%Y-%m-%d} has passed'
        elif item.deadline and item.vendor_on and item.vendor_on > item.deadline:
            yield item, f'The vendor date {item.vendor_on:%Y-%m-%d} is after the policy date {item.deadline:%Y-%m-%d}'


def _blockers(items):
    known = {item.id for item in items}
    for item in items:
        if item.vendor == 'not_available':
            yield item, 'The vendor has no released support'
        elif item.vendor == 'unknown':
            yield item, 'Not known what the vendor supports'
        if item.needs - known:
            yield item, 'It depends on work that is not in this plan'


def build(items, scenario, today, budget=None, rate=None):
    items = sorted(items, key=lambda i: (LEVEL_ORDER.index(i.level), i.deadline or date.max, i.id))
    dates = {item.id: _date(item, scenario, today) for item in items}
    _pull_forward(items, dates)
    totals = _totals(items, dates, rate, today)
    grouped = {key: [] for key, _label, _limit in PHASES}
    for item in items:
        grouped[_phase(dates[item.id], today)].append(item)
    year = today + timedelta(days=365)
    return Plan(
        scenario=scenario, dates=dates, phases=[(key, label, grouped[key]) for key, label, _limit in PHASES],
        totals=totals, unmet=list(_unmet(items, today)), blockers=list(_blockers(items)),
        remaining=[i for i in items if i.level in SERIOUS and dates[i.id] > year],
        shortfall=None if budget is None else max(totals['known'] - budget, Decimal(0)))
