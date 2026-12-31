"""Scope and table of a report dataset (158)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import cached_property

from django.utils import timezone

from core.models import Organization

from .. import assessment, policies, readiness, vendors
from ..models import CryptoRecord

MAX_ROWS = 5000


@dataclass
class Scope:
    """What a report may read. `sees`: the permission groups of the person it is made for."""
    orgs: list
    sees: frozenset = frozenset()
    asset_ids: set | None = None
    start: date | None = None
    end: date | None = None
    now: datetime = field(default_factory=timezone.now)
    whole: bool = False         # may hold entries of the installation itself

    @property
    def today(self):
        return timezone.localdate(self.now)

    @property
    def single(self):
        return self.orgs[0] if len(self.orgs) == 1 else None

    @cached_property
    def names(self):
        return {org.pk: org.name for org in self.orgs}

    @cached_property
    def profiles(self):
        return policies.profiles_for(self.orgs)

    @cached_property
    def directory(self):
        return vendors.Directory()

    @cached_property
    def readiness(self):
        """{customer id: its readiness report}, worked out once for the whole report."""
        return {org.pk: readiness.build(org, self.now, self.profiles[org.pk], self.directory) for org in self.orgs}

    def records(self):
        rows = CryptoRecord.objects.filter(organization__in=self.orgs, retired_at=None)
        if self.asset_ids is not None:
            rows = rows.filter(asset_id__in=self.asset_ids)
        return rows.select_related('current').order_by('organization_id', 'asset_name', 'component', 'pk')

    @cached_property
    def judged(self):
        """[(record, Result)] against each customer's own policy."""
        return [(r, assessment.judge(r, self.profiles[r.organization_id], self.now)) for r in self.records()]

    def judged_by(self, key):
        """The same records against a named policy."""
        profile = policies.active(key)
        return [(record, assessment.judge(record, profile, self.now)) for record, _own in self.judged]

    def in_period(self, rows, name):
        """Rows of a queryset whose date-time field lies in the reporting period."""
        if self.start:
            rows = rows.filter(**{f'{name}__date__gte': self.start})
        if self.end:
            rows = rows.filter(**{f'{name}__date__lte': self.end})
        return rows


@dataclass
class Table:
    header: list
    rows: list
    text: str = ''
    empty: str = 'Nothing to list.'


@dataclass(frozen=True)
class Dataset:
    key: str
    title: str
    make: Callable
    columns: tuple
    needs: frozenset
    portfolio: bool
    filters: tuple


DATASETS: dict[str, Dataset] = {}


def dataset(key, title, columns, *, needs=(), portfolio=True, filters=()):
    """Register a dataset. The function gets (scope, **filters) and returns rows,
    or (rows, text). A 'Customer' column is dropped in a report about one customer."""
    def register(make):
        DATASETS[key] = Dataset(key, title, make, tuple(columns), frozenset(needs), portfolio, tuple(filters))
        return make
    return register


def _plain(value):
    if isinstance(value, datetime):
        return timezone.localtime(value).strftime('%Y-%m-%d %H:%M')
    if isinstance(value, date):
        return value.isoformat()
    return '' if value is None else value if isinstance(value, (int, str)) else str(value)


def _picked(columns, wanted, single):
    names = [name for name in columns if not (single and name == 'Customer')]
    chosen = [name for name in wanted if name in names] if wanted else names
    return chosen or names


def make_table(key, scope, *, columns=(), limit=MAX_ROWS, **filters):
    """The Table of a dataset, cut to the wanted columns and rows."""
    found = DATASETS[key]
    if not found.needs <= scope.sees:
        return Table([], [], empty='Your role does not show this.')
    made = found.make(scope, **filters)
    rows, text = made if isinstance(made, tuple) else (made, '')
    rows = list(rows)
    names = _picked(found.columns, columns, scope.single)
    places = [found.columns.index(name) for name in names]
    if len(rows) > limit:
        text = f'{text} Only the first {limit} of {len(rows)} rows are shown.'.strip()
    return Table(names, [[_plain(row[place]) for place in places] for row in rows[:limit]], text)


def customers(ids=None):
    rows = Organization.objects.filter(is_active=True).order_by('name')
    return list(rows if ids is None else rows.filter(pk__in=ids))
