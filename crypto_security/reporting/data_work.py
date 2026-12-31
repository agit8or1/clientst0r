"""Datasets about findings, exceptions, plans, money and the audit trail (158)."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal
from statistics import median

from django.db.models import Count, Q, Sum

from .. import authorization, plans
from ..engine import planning
from ..models import (
    CATEGORIES,
    CollectionAuthorization,
    CryptoException,
    Estimate,
    Finding,
    FindingEvent,
    FindingImpact,
    FindingTicket,
    ImportRun,
    MigrationPlan,
    Snapshot,
)
from .base import dataset

CATEGORY = dict(CATEGORIES)
CAPITAL = frozenset({'hardware'})
RECALCULATED = ('Worked out from today\'s open findings and estimates, by the approach of the newest approved plan, or '
                '"Highest risk first" without one.')


def _name(user):
    return (user.get_full_name() or user.username) if user else ''


def _known(value):
    return 'Unknown' if value is None else value


def _findings(scope, *, levels=(), statuses=(), state='open'):
    rows = Finding.objects.filter(organization__in=scope.orgs)
    if state == 'open':
        rows = rows.exclude(status__in=Finding.CLOSED)
    if levels:
        rows = rows.filter(level__in=levels)
    if statuses:
        rows = rows.filter(status__in=statuses)
    if scope.asset_ids is not None:
        rows = rows.filter(pk__in=FindingImpact.objects.filter(record__asset_id__in=scope.asset_ids).values('finding_id'))
    return rows


# --- findings ----------------------------------------------------------------------

@dataset('findings', 'Findings', ('Customer', 'Finding', 'Class', 'State', 'Affected records', 'Policy date',
                                  'Assigned to', 'What to do'), filters=('levels', 'statuses'))
def finding_table(scope, within=None, overdue=False, **wanted):
    rows = _findings(scope, **wanted).select_related('assignee').annotate(
        affected=Count('impacts', filter=Q(impacts__cleared_at=None)))
    if within is not None:
        rows = rows.filter(deadline__lte=scope.today + timedelta(days=within))
    if overdue:
        rows = rows.filter(deadline__lt=scope.today)
    order = planning.LEVEL_ORDER
    return [(scope.names[f.organization_id], str(f), f.get_level_display(), f.get_status_display(), f.affected, f.deadline,
             _name(f.assignee), f.explanation.get('action', ''))
            for f in sorted(rows, key=lambda f: (order.index(f.level), -f.points, f.number))]


BY = {'technician': lambda scope, f: _name(f.assignee) or 'Nobody',
      'customer': lambda scope, f: scope.names[f.organization_id]}


def _count_line(name, members, today):
    levels = Counter(f.level for f in members)
    return (name, len(members), levels['critical'], levels['high'], levels['medium'],
            sum(bool(f.deadline and f.deadline < today) for f in members),
            sum(f.status == 'pending_verification' for f in members))


@dataset('workload', 'Open findings by group', ('Name', 'Open', 'Critical', 'High', 'Medium', 'Past the policy date',
                                                'Waiting for evidence'))
def workload(scope, by='technician'):
    groups = defaultdict(list)
    for finding in _findings(scope).select_related('assignee'):
        groups[BY[by](scope, finding)].append(finding)
    return [_count_line(name, members, scope.today) for name, members in sorted(groups.items())]


@dataset('by_site', 'Open findings by site', ('Customer', 'Site', 'Open', 'Critical', 'High', 'Medium',
                                              'Past the policy date', 'Waiting for evidence'))
def by_site(scope):
    from customer360.sites import customer_locations, site_asset_ids
    for org in scope.orgs:
        for site in customer_locations(org):
            rows = _findings(scope).filter(organization=org, pk__in=FindingImpact.objects.filter(
                cleared_at=None, record__asset_id__in=site_asset_ids(org, site)).values('finding_id'))
            yield (org.name, *_count_line(site.name, list(rows), scope.today))


@dataset('changes', 'What happened to findings', ('Customer', 'When', 'Finding', 'What', 'Before', 'After', 'Note', 'Person'))
def changes(scope, kinds=(), after=()):
    rows = FindingEvent.objects.filter(finding__in=_findings(scope, state='all')).select_related('finding', 'actor')
    if kinds:
        rows = rows.filter(kind__in=kinds)
    if after:
        rows = rows.filter(after__in=after)
    return [(scope.names[e.finding.organization_id], e.at, str(e.finding), e.kind, e.before, e.after, e.note,
             _name(e.actor)) for e in scope.in_period(rows, 'at')]


@dataset('effectiveness', 'Results of the work', ('Customer', 'Resolved', 'Came back', 'Still open', 'Median days to resolve'))
def effectiveness(scope):
    for org in scope.orgs:
        solved = [f for f in scope.in_period(_findings(scope, state='all').filter(organization=org), 'resolved_at')
                  if f.resolved_at]
        back = scope.in_period(FindingEvent.objects.filter(finding__organization=org, after='reopened'), 'at').count()
        days = [(f.resolved_at - f.first_seen_at).days for f in solved]
        yield (org.name, len(solved), back, _findings(scope).filter(organization=org).count(),
               round(median(days)) if days else 'None resolved')


@dataset('exceptions', 'Exceptions', ('Customer', 'Finding', 'State', 'Reason', 'Risk', 'Other protection', 'Responsible',
                                      'Until', 'Approved by'))
def exceptions(scope, statuses=(), within=None, compensated=False):
    rows = CryptoException.objects.filter(finding__in=_findings(scope, state='all')).select_related('finding', 'decided_by')
    if statuses:
        rows = rows.filter(status__in=statuses)
    if within is not None:
        rows = rows.filter(expires_on__lte=scope.today + timedelta(days=within))
    if compensated:
        rows = rows.exclude(compensating_controls='')
    return [(scope.names[e.organization_id], str(e.finding), e.get_status_display(), e.justification, e.risk_description,
             e.compensating_controls, e.responsible_owner, e.expires_on, _name(e.decided_by)) for e in rows]


@dataset('tickets', 'Tickets', ('Customer', 'Ticket', 'Status', 'Finding', 'Class', 'Created'))
def tickets(scope, state='open'):
    rows = FindingTicket.objects.filter(finding__in=_findings(scope, state='all')).select_related('ticket__status', 'finding')
    if state == 'open':
        rows = rows.filter(ticket__status__is_terminal=False)
    return [(scope.names[t.finding.organization_id], t.ticket.ticket_number, t.ticket.status.name, str(t.finding),
             t.finding.get_level_display(), t.created_at) for t in rows]


# --- plans -------------------------------------------------------------------------

def _plan_of(org):
    return (MigrationPlan.objects.filter(organization=org, status=MigrationPlan.APPROVED).order_by('-approved_at').first()
            or MigrationPlan(organization=org, scenario='risk'))


def _built(scope):
    """[(customer, MigrationPlan, planning.Plan, [Item])] worked out for today."""
    for org in scope.orgs:
        plan = _plan_of(org)
        rows = plans.items(plan, scope.directory)
        if scope.asset_ids is not None:
            kept = set(_findings(scope).filter(organization=org).values_list('pk', flat=True))
            rows = [item for item in rows if item.id in kept]
        yield org, plan, planning.build(rows, plan.scenario, scope.today, plan.budget, plan.hourly_rate), rows


@dataset('schedule', 'Work and when', ('Customer', 'When', 'By', 'Work', 'Class', 'Hours', 'Vendor support'))
def schedule(scope, days=None):
    limit = scope.today + timedelta(days=days) if days is not None else None
    rows = [(org.name, label, built.dates[item.id], item.title, item.level.capitalize(), _known(item.hours),
             item.vendor.replace('_', ' ').capitalize())
            for org, _plan, built, _items in _built(scope) for _key, label, items in built.phases for item in items
            if limit is None or built.dates[item.id] <= limit]
    return rows, RECALCULATED


@dataset('obstacles', 'What stands in the way', ('Customer', 'Work', 'Reason'))
def obstacles(scope, kind='blockers'):
    return [(org.name, item.title, why) for org, _plan, built, _items in _built(scope) for item, why in getattr(built, kind)]


@dataset('dependencies', 'What has to be done first', ('Customer', 'Work', 'Needs first'))
def dependencies(scope):
    rows = Estimate.objects.filter(finding__in=_findings(scope)).prefetch_related('needs').select_related('finding')
    return [(scope.names[e.finding.organization_id], str(e.finding), str(need)) for e in rows for need in e.needs.all()]


@dataset('progress', 'Progress', ('Customer', 'Assessed', 'Critical', 'High', 'Medium', 'Left to migrate', 'Places',
                                  'Assets with evidence', 'Policy version'))
def progress(scope):
    rows = scope.in_period(Snapshot.objects.filter(organization__in=scope.orgs), 'taken_at')
    return [(scope.names[s.organization_id], s.taken_at, *(s.figures['findings'].get(k, 0) for k in ('critical', 'high', 'medium')),
             s.figures['metrics']['remaining'], s.figures['metrics']['places'], s.figures['coverage']['covered'],
             s.profile_version) for s in rows.defer('content')]


@dataset('plans', 'Migration plans', ('Customer', 'Plan', 'State', 'Approach', 'Approved', 'Person', 'Project', 'Quote'))
def plan_table(scope, status=''):
    rows = MigrationPlan.objects.filter(organization__in=scope.orgs).select_related('approved_by', 'project', 'quote')
    if status:
        rows = rows.filter(status=status)
    return [(scope.names[p.organization_id], p.name, p.get_status_display(), p.get_scenario_display(), p.approved_at,
             _name(p.approved_by), p.project.get_status_display() if p.project else 'None',
             p.quote.get_status_display() if p.quote else 'None') for p in rows]


# --- money -------------------------------------------------------------------------

MONEY = frozenset({'costs'})


def _estimates(scope):
    return {e.finding_id: e for e in Estimate.objects.filter(finding__organization__in=scope.orgs)}


def _category(estimates, item):
    row = estimates.get(item.id)
    return row.category if row else ''


@dataset('costs', 'Costs', ('Customer', 'Work', 'Kind', 'By', 'Hours', 'Other one-time costs', 'Price', 'Per month',
                            'Source of the price'), needs=MONEY)
def costs(scope, categories=()):
    known, rows = _estimates(scope), []
    for org, plan, built, items in _built(scope):
        for item in items:
            kind = _category(known, item)
            if categories and kind not in categories:
                continue
            price = planning.price(item, plan.hourly_rate)
            rows.append((org.name, item.title, CATEGORY.get(kind, 'Not stated'), built.dates[item.id], _known(item.hours),
                         _known(item.cost), _known(price), _known(item.monthly),
                         known[item.id].get_price_kind_display() if item.id in known else ''))
    return rows, 'Work without a price is listed as unknown and is not in any sum.'


def _part(item, rate, kind, part):
    """The one-time amount of an item in a part of the budget, or None when unknown."""
    if part == 'capital':
        return item.cost if kind in CAPITAL else Decimal(0)
    price = planning.price(item, rate)
    if part == 'operating' and price is not None and kind in CAPITAL:
        return price - item.cost
    return price


def _period(day, by):
    return str(day.year) if by == 'year' else f'{day.year} Q{(day.month + 2) // 3}'


FORECAST_TEXT = {'capital': 'Capital: one-time costs of hardware replacement.',
                 'operating': 'Operating: everything else, that is hours, software, services and monthly costs.', 'all': ''}


@dataset('forecast', 'Forecast', ('Customer', 'Period', 'One-time', 'New monthly costs', 'Hours', 'Items without a price'),
         needs=MONEY)
def forecast(scope, by='quarter', part='all'):
    known, sums = _estimates(scope), defaultdict(lambda: [Decimal(0), Decimal(0), Decimal(0), 0])
    for org, plan, built, items in _built(scope):
        for item in items:
            line = sums[(org.name, _period(built.dates[item.id], by))]
            amount = _part(item, plan.hourly_rate, _category(known, item), part)
            line[0] += amount or 0
            line[1] += (item.monthly or 0) if part != 'capital' else 0
            line[2] += item.hours or 0
            line[3] += amount is None
    return [(*key, *line) for key, line in sorted(sums.items())], FORECAST_TEXT[part]


@dataset('budgets', 'Budgets', ('Customer', 'Budget', 'Known price', 'Short by', 'Per month', 'Hours', 'Items without a price'),
         needs=MONEY)
def budgets(scope):
    return [(org.name, 'None set' if plan.budget is None else plan.budget, built.totals['known'],
             '' if built.shortfall is None else built.shortfall, built.totals['monthly'], built.totals['hours'],
             built.totals['unpriced']) for org, plan, built, _items in _built(scope)], RECALCULATED


@dataset('actuals', 'Planned and actual', ('Customer', 'Work', 'Planned hours', 'Actual hours', 'Planned costs', 'Actual costs',
                                           'Difference in costs'), needs=MONEY)
def actuals(scope):
    rows = Estimate.objects.filter(finding__in=_findings(scope, state='all')).exclude(
        actual_cost=None, actual_hours=None).select_related('finding')
    return [(scope.names[e.finding.organization_id], str(e.finding), _known(e.hours), _known(e.actual_hours), _known(e.cost),
             _known(e.actual_cost),
             'Unknown' if None in (e.cost, e.actual_cost) else e.actual_cost - e.cost) for e in rows]


@dataset('approaches', 'Approaches compared', ('Customer', 'Approach', 'Known price', 'Known price in a year', 'Dates not met',
                                               'Serious findings after a year'), needs=MONEY)
def approaches(scope):
    for org, plan, _built_plan, items in _built(scope):
        for _key, label, built in plans.scenarios(plan, items, scope.today):
            yield (org.name, label, built.totals['known'], built.totals['first_year'], len(built.unmet), len(built.remaining))


@dataset('quotes', 'Quotes', ('Customer', 'Quote', 'Title', 'State', 'Total', 'Valid until'), needs=MONEY)
def quotes(scope, statuses=()):
    rows = MigrationPlan.objects.filter(organization__in=scope.orgs).exclude(quote=None).select_related('quote')
    if statuses:
        rows = rows.filter(quote__status__in=statuses)
    return [(scope.names[p.organization_id], p.quote.quote_number, p.quote.title, p.quote.get_status_display(),
             p.quote.total, p.quote.valid_until) for p in rows]


@dataset('hours', 'Time on tickets', ('Customer', 'Ticket', 'Billable hours', 'Other hours'), needs=MONEY)
def hours(scope):
    found = FindingTicket.objects.filter(finding__in=_findings(scope, state='all')).values_list(
        'finding__organization_id', 'ticket_id', 'ticket__ticket_number').distinct()
    from psa.models import TicketTimeEntry
    spent = defaultdict(dict)
    for row in TicketTimeEntry.objects.filter(ticket_id__in=[ticket for _o, ticket, _n in found]).values(
            'ticket_id', 'is_billable').annotate(minutes=Sum('duration_minutes')):
        spent[row['ticket_id']][row['is_billable']] = round(Decimal(row['minutes']) / 60, 2)
    return [(scope.names[org], number, spent[ticket].get(True, 0), spent[ticket].get(False, 0)) for org, ticket, number in found]


@dataset('contracts', 'Contracts', ('Customer', 'Contract', 'Type', 'From', 'Until'), needs=MONEY)
def contracts(scope):
    from psa.models import Contract
    rows = Contract.objects.filter(client_org__in=scope.orgs, status='active').order_by('client_org__name', 'name')
    return ([(scope.names[c.client_org_id], c.name, c.get_contract_type_display(), c.start_date, c.end_date) for c in rows],
            'Active contracts. Whether one covers this work is for a person to decide.')


# --- operation and audit -----------------------------------------------------------

@dataset('scopes', 'Collection authorizations', ('Customer', 'Source', 'State', 'What', 'From', 'Until', 'Why', 'Approved by'),
         needs=('authorizations',))
def scopes(scope, within=None, current=False):
    rows = CollectionAuthorization.objects.filter(organization__in=scope.orgs).select_related('approved_by')
    if current:
        rows = rows.filter(pk__in=[row.pk for org in scope.orgs for row in authorization.current(org.pk)])
    if within is not None:
        rows = rows.filter(expires_at__range=(scope.now, scope.now + timedelta(days=within)))
    return [(scope.names[a.organization_id], a.get_source_display(), a.get_status_display(), ', '.join(a.categories),
             a.effective_from, a.expires_at, a.justification, _name(a.approved_by)) for a in rows]


@dataset('imports', 'Imports', ('Customer', 'When', 'File', 'Source', 'State', 'Note', 'Person'))
def imports(scope, failed=False):
    rows = ImportRun.objects.filter(organization__in=scope.orgs).select_related('created_by')
    if failed:
        rows = rows.filter(status=ImportRun.FAILED)
    return [(scope.names[r.organization_id], r.created_at, r.filename, r.source, r.get_status_display(), r.note,
             _name(r.created_by)) for r in scope.in_period(rows, 'created_at')]


@dataset('audit', 'Audit entries', ('Customer', 'When', 'Person', 'What', 'Record'), needs=('audit',))
def audit_entries(scope, events=()):
    from audit.models import AuditLog
    rows = AuditLog.objects.filter(extra_data__event__startswith='crypto_')
    rows = rows.filter(Q(organization__in=scope.orgs) | Q(organization=None)) if scope.whole else rows.filter(
        organization__in=scope.orgs)
    if events:
        rows = rows.filter(extra_data__event__in=events)
    return [(scope.names.get(e.organization_id, 'Whole installation'), e.timestamp, e.username, e.description, e.object_repr)
            for e in scope.in_period(rows, 'timestamp').order_by('-timestamp')[:5001]]
