"""Figures of the dashboard (158). Reads only, and never judges on the page.

Totals of the last stored assessment come from its snapshot; everything else
is counted in the database, so the number of queries doesn't grow with the
number of customers. A customer that was never assessed is counted as that,
not as a customer without findings.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta
from urllib.parse import urlencode

from django.db.models import Count, Max, Q, Sum
from django.db.models.functions import TruncMonth
from django.urls import reverse
from django.utils import timezone

from . import policies, vocab
from .engine import risk
from .engine.taxonomy import get
from .models import CryptoException, Estimate, Finding, FindingImpact, Snapshot

SHOWN_LEVELS = ('critical', 'high', 'medium', 'low', 'unknown')
LEVELS, MONTHS, TOP = dict(risk.CLASSES), 12, 10
WIDTH, HEIGHT, LEFT, BOTTOM = 640, 180, 36, 22


def _link(filters, **extra):
    """The findings behind a figure, with the filters that are set."""
    values = {name: value for name, value in {**filters.values, **extra}.items() if value}
    return f'{reverse("crypto_security:finding_search")}?{urlencode(values)}'


def _bars(rows):
    """[{label, value, width, url, kind}]: the longest is 100 wide."""
    rows = [row for row in rows if row[1]]
    top = max((row[1] for row in rows), default=0)
    return [{'label': label, 'value': value, 'width': round(value * 100 / top, 1), 'url': url, 'kind': kind}
            for label, value, url, kind in rows]


# --- assessments -------------------------------------------------------------------

def _latest(organizations, before=None):
    rows = Snapshot.objects.filter(organization__in=organizations)
    rows = rows.filter(taken_at__lt=before) if before else rows
    newest = rows.order_by().values('organization').annotate(pk_=Max('pk')).values('pk_')
    return {row.organization_id: row for row in Snapshot.objects.filter(pk__in=newest).only('organization_id', 'taken_at', 'figures')}


def _total(latest, part, name):
    return sum(row.figures[part][name] for row in latest.values())


def _totals(latest, organizations):
    add = lambda part, name: _total(latest, part, name)
    places = add('metrics', 'places')
    return [
        ('Customers assessed', len(latest), len(organizations), 'The others have no result yet.'),
        ('Assets with current evidence', add('coverage', 'covered'), add('coverage', 'assets'), 'Nothing is known about the others.'),
        ('Records that meet the policy', add('compliance', 'compliant'), add('compliance', 'records'),
         f'{add("compliance", "unknown")} can\'t be judged.'),
        ('Places that can do post-quantum', add('metrics', 'capable'), places, 'Capability, not use.'),
        ('Places where it is switched on', add('metrics', 'deployed'), places, 'Configured, not yet seen in use.'),
        ('Places where its use was seen', add('metrics', 'verified'), places, 'Finished work.')]


SHOWN_CUSTOMERS = 100


def _customers(organizations, latest, open_rows, filters):
    counts = defaultdict(Counter)
    for org_id, level, number in open_rows.order_by().values_list('organization_id', 'level').annotate(Count('pk')):
        counts[org_id][level] = number
    rows = []
    for org in organizations:
        last = latest.get(org.pk)
        rows.append({
            'org': org, 'assessed': last.taken_at if last else None, 'levels': [counts[org.pk][key] for key in SHOWN_LEVELS],
            'covered': last.figures['coverage'] if last else None, 'metrics': last.figures['metrics'] if last else None,
            'url': _link(filters, customer=str(org.pk))})
    return sorted(rows, key=lambda row: ([-n for n in row['levels'][:3]], row['org'].name))[:SHOWN_CUSTOMERS]


# --- trend -------------------------------------------------------------------------

def _month_ends(organizations, now):
    """{month: {organization: figures}} of the last assessment in each month."""
    rows = Snapshot.objects.filter(organization__in=organizations, taken_at__gte=now - timedelta(days=31 * MONTHS))
    newest = rows.order_by().annotate(month=TruncMonth('taken_at')).values('organization', 'month').annotate(pk_=Max('pk')).values('pk_')
    found = defaultdict(dict)
    for org, taken, figures in Snapshot.objects.filter(pk__in=newest).order_by('taken_at').values_list(
            'organization_id', 'taken_at', 'figures'):
        found[timezone.localtime(taken).strftime('%Y-%m')][org] = figures
    return found


def _series(organizations, now):
    """One point per month. A customer without a result in a month keeps the one before."""
    known, points = {}, []
    for month, results in sorted(_month_ends(organizations, now).items()):
        known.update(results)
        points.append({
            'month': month, 'customers': len(known),
            'serious': sum(f['findings'].get('critical', 0) + f['findings'].get('high', 0) for f in known.values()),
            'remaining': sum(f['metrics']['remaining'] for f in known.values()),
            'verified': sum(f['metrics']['verified'] for f in known.values())})
    return points[-MONTHS:]


LINES = (('serious', 'Critical and high findings', 'serious'), ('remaining', 'Places left to migrate', 'remaining'),
         ('verified', 'Places where post-quantum use was seen', 'verified'))


def _trend(points):
    top = max((point[key] for point in points for key, _label, _kind in LINES), default=0) or 1
    step = (WIDTH - LEFT - 12) / max(len(points) - 1, 1)

    def place(number, value):
        return round(LEFT + number * step, 1), round(8 + (HEIGHT - BOTTOM - 8) * (1 - value / top), 1)
    lines = []
    for key, label, kind in LINES:
        dots = [(*place(n, point[key]), point['month'], point[key]) for n, point in enumerate(points)]
        lines.append({'label': label, 'kind': kind, 'dots': dots, 'path': ' '.join(f'{x},{y}' for x, y, *_rest in dots)})
    return {'points': points, 'lines': lines, 'top': top, 'width': WIDTH, 'height': HEIGHT, 'left': LEFT, 'base': HEIGHT - BOTTOM}


# --- counted now -------------------------------------------------------------------

def _dates(rows, filters):
    today = filters.today
    counted = rows.aggregate(
        late=Count('pk', filter=Q(deadline__lt=today)),
        soon=Count('pk', filter=Q(deadline__gte=today, deadline__lte=today + timedelta(days=90))),
        year=Count('pk', filter=Q(deadline__gte=today, deadline__lte=today + timedelta(days=365))), none=Count('pk', filter=Q(deadline=None)))
    return _bars([('Policy date passed', counted['late'], _link(filters, due='late'), 'critical'),
                  ('Within 90 days', counted['soon'], _link(filters, due='90'), 'high'),
                  ('Within a year', counted['year'], _link(filters, due='365'), 'medium'),
                  ('No date', counted['none'], _link(filters, due='none'), 'unknown')])


def _grouped(rows, field, labels, filters, name):
    found = rows.order_by().values_list(field).annotate(n=Count('pk')).order_by('-n')
    return _bars([(labels.get(key, key), number, _link(filters, **{name: key}), '') for key, number in found[:TOP]])


def _algorithms(records):
    """The most used, with what a quantum computer would mean for them."""
    kinds = {'vulnerable': 'high', 'resistant': 'good', 'hybrid': 'good'}
    found = Counter()
    for key, name, number in records.order_by().values_list('algorithm_key', 'algorithm_name').annotate(Count('pk')):
        found[(key, get(key).label if get(key) else f'{name} (not recognized)')] += number
    return _bars([(label, number, '', kinds.get(get(key).quantum if key and get(key) else '', '')) for (key, label), number in found.most_common(TOP)])


def _evidence(records, now):
    counted = records.aggregate(
        fresh=Count('pk', filter=Q(current__fresh_until__gt=now, conflicting=False)), old=Count('pk', filter=Q(current__fresh_until__lte=now)),
        disputed=Count('pk', filter=Q(current__fresh_until__gt=now, conflicting=True)), none=Count('pk', filter=Q(current=None)))
    return _bars([('Current', counted['fresh'], '', 'good'), ('Too old', counted['old'], '', 'medium'),
                  ('Sources disagree', counted['disputed'], '', 'high'), ('No evidence left', counted['none'], '', 'unknown')])


def _categories(rows, filters):
    found = (FindingImpact.objects.filter(finding__in=rows, cleared_at=None).order_by().values_list('record__category')
             .annotate(n=Count('finding', distinct=True)).order_by('-n'))
    labels = dict(vocab.COLLECTION_CATEGORIES)
    return _bars([(labels.get(key, key), number, _link(filters, category=key), '') for key, number in found])


def _certificates(organizations, now):
    from monitoring.models import WebsiteMonitor
    day = lambda days: now + timedelta(days=days)
    counted = WebsiteMonitor.objects.filter(organization__in=organizations, ssl_enabled=True).aggregate(
        over=Count('pk', filter=Q(ssl_expires_at__lt=now)), month=Count('pk', filter=Q(ssl_expires_at__gte=now, ssl_expires_at__lt=day(30))),
        quarter=Count('pk', filter=Q(ssl_expires_at__gte=day(30), ssl_expires_at__lt=day(90))),
        later=Count('pk', filter=Q(ssl_expires_at__gte=day(90))))
    return _bars([('Expired', counted['over'], '', 'critical'), ('Within 30 days', counted['month'], '', 'high'),
                  ('30 to 90 days', counted['quarter'], '', 'medium'), ('Later', counted['later'], '', 'good')])


def _exceptions(organizations, today):
    return CryptoException.objects.filter(
        organization__in=organizations, status=CryptoException.APPROVED, expires_on__gte=today,
        expires_on__lte=today + timedelta(days=60)).select_related('organization', 'finding').order_by('expires_on')[:TOP]


def _costs(rows):
    estimates = Estimate.objects.filter(finding__in=rows)
    sums = estimates.aggregate(planned=Sum('hours'), other=Sum('cost'), hardware=Sum('cost', filter=Q(category='hardware')),
                               spent=Sum('actual_hours'), paid=Sum('actual_cost'), known=Count('pk'))
    return [('Estimated hours', sums['planned']), ('Hours spent', sums['spent']), ('Estimated other costs', sums['other']),
            ('Of these, new hardware', sums['hardware']), ('Costs so far', sums['paid']), ('Findings with an estimate', sums['known'])]


def build(filters, now=None, costs=False):
    now, organizations = now or timezone.now(), filters.chosen
    rows, records, latest = filters.findings(), filters.records(), _latest(organizations)
    levels = dict(rows.order_by().values_list('level').annotate(Count('pk')))
    return {
        'totals': None if filters.narrowed else _totals(latest, organizations), 'records': records.count(), 'open': rows.count(),
        'levels': _bars([(LEVELS[key], levels.get(key, 0), _link(filters, level=key), key) for key in SHOWN_LEVELS]),
        'dates': _dates(rows, filters), 'trend': None if filters.narrowed else _trend(_series(organizations, now)),
        'states': _bars([(dict(Finding.STATUSES)[key], number, '', '') for key, number in
                         rows.order_by().values_list('status').annotate(n=Count('pk')).order_by('-n')]),
        'purposes': _grouped(rows, 'purpose', dict(vocab.PURPOSES), filters, 'purpose'),
        'policies': _grouped(rows, 'profile_key', dict(policies.usable()), filters, 'policy'),
        'categories': _categories(rows, filters), 'algorithms': _algorithms(records), 'evidence': _evidence(records, now),
        'certificates': _certificates(organizations, now), 'exceptions': _exceptions(organizations, filters.today),
        'costs': _costs(rows) if costs else None, 'customers': _customers(organizations, latest, rows, filters),
        'more_customers': max(0, len(organizations) - SHOWN_CUSTOMERS)}


