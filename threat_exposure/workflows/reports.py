"""119.28 Threat intelligence reports, QBR sections and exports (spec section 22).

Customer reports: the 118.23 report builder gains a "Threat intelligence"
report type and nine sections (report_builder.INTEL_SECTIONS), filled here
through register_provider from stored rows only (impact adapter, campaigns,
gaps, inventory). The QBR may include the summary, campaigns and history
sections. Customer-facing versions carry counts, threat names and business
wording only; technical versions add affected items, versions and
technicians (never addresses or evidence text).

MSP-wide: `msp_summary(org_ids)` (one row per customer the viewer may see)
and `threat_rows(org_ids)` (per threat), shown on the MSP-wide report page
and exported as CSV (core.csv_safe) or XLSX (core.xlsx_safe); exports are
audit-first (audit.guard.audited_export) and limited to customers where the
viewer holds threat_export.

    customer_tables(org, audience) -> [(title, header, rows)]   the export of one customer
"""
from __future__ import annotations

from collections import Counter
from datetime import timedelta

from django.db.models import Count, Min, Q
from django.utils import timezone

from .. import access
from ..report_builder import INTERNAL
from . import gaps, impact

AGE_BUCKETS = ((7, '0-7 days'), (30, '8-30 days'), (90, '31-90 days'), (None, 'over 90 days'))
STATUS_LABELS = {'confirmed_affected': 'Confirmed affected', 'potentially_affected': 'Potentially affected',
                 'version_unknown': 'Version unknown', 'patch_status_unknown': 'Patch status unknown',
                 'requires_verification': 'Requires verification', 'mitigated': 'Mitigated',
                 'remediated': 'Remediated', 'not_affected': 'Not affected'}


def available():
    return access.intel_feature_enabled()


def _bucket(days):
    for limit, label in AGE_BUCKETS:
        if limit is None or days <= limit:
            return label
    return AGE_BUCKETS[-1][1]


def _age(first, now):
    return max((now - first).days, 0) if first else 0


def _threat_rows(org, statuses=impact.OPEN, extra_q=None):
    qs = impact.current_matches([org.pk], statuses=statuses).select_related('threat', 'external_service', 'advisory')
    if extra_q is not None:
        qs = qs.filter(extra_q)
    per = {}
    for m in qs.order_by('threat__canonical_key', 'inventory_label')[:2000]:
        d = per.setdefault(m.threat_id, {'threat': m.threat, 'items': [], 'first': m.first_seen_at,
                                         'internet': False, 'exploited': False, 'status': set()})
        d['items'].append(m)
        d['status'].add(m.status)
        d['first'] = min(filter(None, (d['first'], m.first_seen_at)), default=None)
        d['internet'] = d['internet'] or impact.is_internet_facing(m)
        d['exploited'] = d['exploited'] or impact.is_exploited(m.threat, m.advisory)
    return sorted(per.values(), key=lambda d: (not d['exploited'], d['threat'].severity != 'critical',
                                               d['threat'].canonical_key))


def _worst(statuses):
    for s in ('confirmed_affected', 'potentially_affected', 'requires_verification', 'version_unknown',
              'patch_status_unknown', 'mitigated'):
        if s in statuses:
            return STATUS_LABELS[s]
    return '—'


def _threat_table(rows, audience, now):
    header = ['Threat', 'Severity', 'Status', 'Known exploited', 'Days open']
    if audience == INTERNAL:
        header += ['Affected items']
    out = []
    for d in rows[:50]:
        t = d['threat']
        row = [f'{t.canonical_key} {t.title}'.strip()[:200] if not t.canonical_key.startswith('TI-') else t.title[:200],
               t.get_severity_display() or '—', _worst(d['status']), 'Yes' if d['exploited'] else 'No',
               str(_age(d['first'], now))]
        if audience == INTERNAL:
            row.append(', '.join(f'{m.inventory_label}' + (f' {m.detected_version}' if m.detected_version else '')
                                 for m in d['items'][:10]) + (' …' if len(d['items']) > 10 else ''))
        out.append(row)
    return header, out


# --- section providers (fn(org, *, audience) -> dict | None) --------------------------------------------------------

def p_summary(org, *, audience):
    if not available():
        return None
    rows = _threat_rows(org)
    affected = [d for d in rows if d['status'] & set(impact.AFFECTED_STATUSES)]
    cov = gaps.coverage_for(org.pk)
    kv = [['Threats currently affecting you', str(len(affected))],
          ['Known exploited among them', str(sum(1 for d in affected if d['exploited']))],
          ['Affecting internet-facing services', str(sum(1 for d in affected if d['internet']))],
          ['Awaiting verification (version or patch unknown)', str(len(rows) - len(affected))],
          ['Open documentation gaps', str(cov['open'])]]
    paragraphs = []
    if cov['state'] != 'complete':
        paragraphs.append('Some information is missing, so these figures may understate the exposure: an '
                          'unknown version is never counted as safe.')
    chart = {'title': 'Current threats', 'unit': 'threats', 'labels': [r[0] for r in kv[:4]],
             'values': [int(r[1]) for r in kv[:4]]}
    return {'intro': 'Public threats matched against your documented and monitored technology.', 'kv': kv,
            'paragraphs': paragraphs, 'empty': 'No current threat matches your recorded technology.'
            if not rows else '', 'charts': [chart] if rows else []}


def p_kev(org, *, audience):
    if not available():
        return None
    rows = [d for d in _threat_rows(org) if d['exploited']]
    header, table = _threat_table(rows, audience, timezone.now())
    return {'intro': 'Threats known to be exploited by attackers, which are fixed first.', 'header': header,
            'rows': table, 'empty': 'None of your recorded technology is affected by a known exploited threat.'}


def p_exposure(org, *, audience):
    if not available():
        return None
    rows = [d for d in _threat_rows(org) if d['internet']]
    header, table = _threat_table(rows, audience, timezone.now())
    return {'intro': 'Threats affecting services reachable from the internet.', 'header': header, 'rows': table,
            'empty': 'No current threat affects an internet-facing service.'}


def p_patches(org, *, audience):
    if not available():
        return None
    rows = [d for d in _threat_rows(org, statuses=impact.AFFECTED_STATUSES)
            if d['threat'].severity in ('critical', 'high') and d['threat'].patch_available is not False]
    header, table = _threat_table(rows, audience, timezone.now())
    return {'intro': 'Critical and high-severity threats with an update available or not yet known to be '
                     'unfixable.', 'header': header, 'rows': table, 'empty': 'No critical update is outstanding.'}


def p_campaigns(org, *, audience):
    if not available():
        return None
    from ..models import CampaignTarget
    from . import campaigns as camp
    now = timezone.now()
    rows = []
    for t in (CampaignTarget.objects.filter(organization=org).select_related('campaign', 'technician')
              .exclude(campaign__status__in=('draft', 'cancelled')).order_by('-campaign__created_at')[:50]):
        m = camp.target_metrics(t, t.campaign.deadline, now)
        row = [t.campaign.title[:200], t.get_status_display(), t.campaign.deadline.isoformat() if t.campaign.deadline
               else '—', {True: 'Met', False: 'Missed', None: '—'}[m['sla_met']],
               '—' if m['exposure_days'] is None else f'{m["exposure_days"]:.0f}']
        if audience == INTERNAL:
            row.append(t.technician.get_username() if t.technician_id else 'Unassigned')
        rows.append(row)
    header = ['Campaign', 'Status', 'Deadline', 'Deadline met', 'Exposure (days)']
    if audience == INTERNAL:
        header.append('Technician')
    return {'intro': 'Coordinated remediation work for threats affecting you.', 'header': header, 'rows': rows,
            'empty': 'No remediation campaign includes you.'}


def p_aging(org, *, audience):
    if not available():
        return None
    now = timezone.now()
    rows = _threat_rows(org, statuses=impact.AFFECTED_STATUSES)
    buckets = Counter(_bucket(_age(d['first'], now)) for d in rows)
    from ..models import CampaignTarget
    met = missed = 0
    from . import campaigns as camp
    for t in CampaignTarget.objects.filter(organization=org).select_related('campaign'):
        m = camp.target_metrics(t, t.campaign.deadline, now)
        met += m['sla_met'] is True
        missed += m['sla_met'] is False
    kv = [[label, str(buckets.get(label, 0))] for _l, label in AGE_BUCKETS]
    kv.append(['Remediation deadlines met / missed', f'{met} / {missed}'])
    charts = [{'title': 'Age of open threats', 'unit': 'threats', 'labels': [label for _l, label in AGE_BUCKETS],
               'values': [buckets.get(label, 0) for _l, label in AGE_BUCKETS]}] if rows else []
    if met or missed:
        charts.append({'title': 'Remediation deadlines', 'unit': 'targets', 'labels': ['Met', 'Missed'],
                       'values': [met, missed]})
    return {'intro': 'How long current threats have been open, and whether remediation met its deadlines.',
            'kv': kv, 'charts': charts}


def p_history(org, *, audience):
    if not available():
        return None
    from ..models import AdvisoryMatch
    now = timezone.now()
    since = now - timedelta(days=90)
    base = AdvisoryMatch.objects.filter(organization=org)
    new = base.filter(first_seen_at__gte=since).values('threat').distinct().count()
    closed = (base.filter(Q(status__in=('remediated', 'not_affected', 'mitigated')) | Q(is_current=False),
                          updated_at__gte=since).values('threat').distinct().count())
    current = impact.affected([org.pk]).values('threat').distinct().count()
    from ..models import CampaignTarget
    verified = CampaignTarget.objects.filter(organization=org, verified_at__gte=since).count()
    kv = [['New threats matched (last 90 days)', str(new)],
          ['Threats remediated, mitigated or no longer matching (last 90 days)', str(closed)],
          ['Campaign remediations verified (last 90 days)', str(verified)],
          ['Threats affecting you today', str(current)]]
    direction = ('improved' if closed > new else 'deteriorated' if new > closed else 'unchanged')
    chart = {'title': 'Last 90 days', 'unit': 'threats', 'values': [new, closed, current],
             'labels': ['Newly matched', 'Remediated, mitigated or gone', 'Affecting you today']}
    return {'intro': 'Before and after: what was newly found and what was closed over the last 90 days.', 'kv': kv,
            'paragraphs': [f'Overall exposure to tracked threats {direction} over the period.'],
            'charts': [chart] if (new or closed or current) else []}


def p_vendor(org, *, audience):
    if not available():
        return None
    from .alerting import VENDOR_KINDS
    rows = [d for d in _threat_rows(org) if d['threat'].kind in VENDOR_KINDS]
    header, table = _threat_table(rows, audience, timezone.now())
    return {'intro': 'Compromises and incidents at vendors and providers you rely on.', 'header': header,
            'rows': table, 'empty': 'No vendor incident matches your recorded vendors and technology.'}


def p_coverage(org, *, audience):
    if not available():
        return None
    from ..inventory import queries
    s = queries.customer_summary(org.pk)
    cov = gaps.coverage_for(org.pk)
    total = s.get('total') or 0
    kv = [['Technology records', str(total)],
          ['Identified products', f'{s.get("identified") or 0} of {total}'],
          ['Past their freshness (stale)', str(s.get('stale') or 0)],
          ['Open documentation gaps', str(cov['open'])],
          ['Assessment coverage', {'complete': 'Complete', 'incomplete': 'Incomplete',
                                   'reduced_confidence': 'Reduced confidence'}[cov['state']]]]
    tables = []
    if audience == INTERNAL:
        from ..models import DocumentationGap
        rows = (DocumentationGap.objects.filter(organization=org, status='open').order_by().values('rule_key')
                .annotate(n=Count('pk')).order_by('-n'))
        tables.append({'heading': 'Open documentation gaps', 'header': ['Gap', 'Count'],
                       'rows': [[gaps.RULES.get(r['rule_key'], (r['rule_key'],))[0], str(r['n'])] for r in rows]})
        lines = [[w['writer'].label, str(w['disconnected']), str(w['stale']),
                  w['run'].ran_at.strftime('%Y-%m-%d %H:%M') if w['run'] else 'not run']
                 for w in queries.sources(org.pk)]
        tables.append({'heading': 'Integration coverage', 'header': ['Source', 'Disconnected', 'Stale', 'Last run'],
                       'rows': lines})
    return {'intro': 'How complete the information behind this assessment is. Missing information is reported, '
                     'never treated as safe.', 'kv': kv, 'tables': tables}


PROVIDERS = {'intel_summary': p_summary, 'intel_kev': p_kev, 'intel_exposure': p_exposure,
             'intel_patches': p_patches, 'intel_campaigns': p_campaigns, 'intel_aging': p_aging,
             'intel_history': p_history, 'intel_vendor': p_vendor, 'intel_coverage': p_coverage}


def register():
    from .. import report_builder as rb
    for key, fn in PROVIDERS.items():
        rb.register_provider(key, fn)


# --- MSP-wide ----------------------------------------------------------------------------------------------------

def msp_summary(org_ids, now=None):
    """One row per customer in `org_ids` (None = all) with matches, campaigns or gaps."""
    from core.models import Organization

    from ..models import CampaignTarget
    from . import campaigns as camp
    now = now or timezone.now()
    m = impact.current_matches(org_ids).order_by().values('organization_id').annotate(
        affected=Count('threat', filter=Q(status__in=impact.AFFECTED_STATUSES), distinct=True),
        unverified=Count('threat', filter=Q(status__in=impact.VERIFY_STATUSES), distinct=True),
        kev=Count('threat', filter=Q(status__in=impact.AFFECTED_STATUSES) & (
            Q(threat__kev_listed=True) | Q(threat__exploitation_status__in=('active', 'widespread'))), distinct=True),
        critical=Count('threat', filter=Q(status__in=impact.AFFECTED_STATUSES, threat__severity='critical'),
                       distinct=True),
        oldest=Min('first_seen_at', filter=Q(status__in=impact.AFFECTED_STATUSES)))
    rows = {r['organization_id']: r for r in m}
    targets = CampaignTarget.objects.select_related('campaign')
    if org_ids is not None:
        targets = targets.filter(organization_id__in=org_ids)
    camp_stats = {}
    for t in targets:
        d = camp_stats.setdefault(t.organization_id, {'open': 0, 'met': 0, 'missed': 0})
        mt = camp.target_metrics(t, t.campaign.deadline, now)
        d['open'] += 1 if mt['open'] else 0
        d['met'] += mt['sla_met'] is True
        d['missed'] += mt['sla_met'] is False
    cov = gaps.coverage(org_ids)
    ids = set(rows) | set(camp_stats) | set(cov)
    names = dict(Organization.objects.filter(pk__in=ids).values_list('pk', 'name'))
    out = []
    for org_id in sorted(ids, key=lambda i: (names.get(i, '').lower(), i)):
        r = rows.get(org_id, {})
        c = camp_stats.get(org_id, {'open': 0, 'met': 0, 'missed': 0})
        g = cov.get(org_id, {'open': 0, 'state': 'complete'})
        out.append({'org_id': org_id, 'name': names.get(org_id, str(org_id)), 'affected': r.get('affected', 0),
                    'kev': r.get('kev', 0), 'critical': r.get('critical', 0), 'unverified': r.get('unverified', 0),
                    'oldest_days': _age(r.get('oldest'), now) if r.get('oldest') else None,
                    'campaigns_open': c['open'], 'sla_met': c['met'], 'sla_missed': c['missed'],
                    'gaps': g['open'], 'coverage': g['state']})
    return out


def threat_rows(org_ids, limit=200):
    """Per threat across the customers in scope: customers and items affected."""
    from ..models import Threat
    agg = (impact.affected(org_ids).order_by().values('threat_id')
           .annotate(customers=Count('organization', distinct=True), items=Count('pk'), first=Min('first_seen_at'))
           .order_by('-customers', '-items')[:limit])
    threats = Threat.objects.in_bulk([a['threat_id'] for a in agg])
    out = []
    for a in agg:
        t = threats.get(a['threat_id'])
        if t is not None:
            out.append({'threat': t, 'customers': a['customers'], 'items': a['items'], 'first': a['first'],
                        'exploited': impact.is_exploited(t), 'url': impact.threat_link(t)})
    return out


COVERAGE_LABELS = {'complete': 'Complete', 'incomplete': 'Incomplete', 'reduced_confidence': 'Reduced confidence'}
SUMMARY_HEADER = ['Customer', 'Threats affecting', 'Known exploited', 'Critical', 'Awaiting verification',
                  'Oldest open (days)', 'Open campaign targets', 'Deadlines met', 'Deadlines missed',
                  'Documentation gaps', 'Assessment coverage']


def summary_table(rows):
    return SUMMARY_HEADER, [[r['name'], r['affected'], r['kev'], r['critical'], r['unverified'],
                             '' if r['oldest_days'] is None else r['oldest_days'], r['campaigns_open'], r['sla_met'],
                             r['sla_missed'], r['gaps'], COVERAGE_LABELS[r['coverage']]] for r in rows]


def threats_table(rows):
    return (['Threat', 'Title', 'Severity', 'Known exploited', 'Customers', 'Affected items', 'First matched'],
            [[r['threat'].canonical_key, r['threat'].title, r['threat'].get_severity_display(),
              'Yes' if r['exploited'] else 'No', r['customers'], r['items'],
              r['first'].date() if r['first'] else ''] for r in rows])


def customer_tables(org, audience):
    """The customer's intelligence data as (title, header, rows) sheets."""
    now = timezone.now()
    out = []
    header, rows = _threat_table(_threat_rows(org), audience, now)
    out.append(('Current threats', header, rows))
    for key in ('intel_campaigns', 'intel_coverage'):
        d = PROVIDERS[key](org, audience=audience) or {}
        if d.get('rows'):
            out.append((key.replace('intel_', '').title(), d.get('header') or [], d['rows']))
        if d.get('kv'):
            out.append((f'{key.replace("intel_", "").title()} summary', ['Measure', 'Value'], d['kv']))
        for t in d.get('tables') or ():
            out.append((t['heading'][:31] or key, t['header'], t['rows']))
    return out
