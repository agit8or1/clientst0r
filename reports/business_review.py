"""Consolidated customer business review (roadmap 89.2, 77.1).

One customer-facing report per customer and period that ASSEMBLES what the
product already knows; nothing is computed by a new engine:

  tickets    ticket counts and SLA breaches by priority
             (reports.queries.sla_trend_by_priority; counts from psa.Ticket)
  security   the customer-audience security reviews already RELEASED for the
             period (threat_exposure.ThreatReport, their frozen cover section)
  it_plan    the IT roadmap and budget (reports.it_roadmap_section, 116.43)
  assets     lifecycle and warranty findings (customer360.lifecycle)
  backup     backup jobs and their state (pricing.portal_views._backup_rows,
             the same function the portal services page uses)
  agreement  active agreements: term, billing frequency, next billing date,
             included hours and hours left. Customer-facing amounts only:
             never rates, cost, margin or notes.

Honesty rule: a section with no data says so ("No data recorded for this
period") and shows no figures. A zero is shown only when the source
genuinely reports zero. Staff add the narrative (summary) and the
recommendations; both are plain text.

Content shape = threat_exposure.report_builder's frozen shape, so the same
page template and PDF renderer display it:
{'meta': {...}, 'sections': [{'key','title','intro','paragraphs','kv','tables','empty'}], 'ai': None}
"""
from __future__ import annotations

from datetime import timedelta

from django.utils import timezone

LIST_LIMIT = 25
DEFAULT_PERIOD_DAYS = 90

SECTION_TITLES = {
    'summary': 'Summary',
    'tickets': 'Service desk and SLA',
    'security': 'Security',
    'it_plan': 'IT roadmap and budget',
    'assets': 'Asset lifecycle and warranty',
    'backup': 'Backup coverage',
    'agreement': 'Agreement and billing summary',
    'recommendations': 'Recommendations',
}
SOURCE_SECTIONS = ('tickets', 'security', 'it_plan', 'assets', 'backup', 'agreement')
ALL_SECTIONS = ('summary',) + SOURCE_SECTIONS + ('recommendations',)
NO_DATA = 'No data recorded for this period.'
DIRECTION_NOTE = 'Figures come from the records held for this customer; a section without records says so.'


def default_period(today=None, days=DEFAULT_PERIOD_DAYS):
    today = today or timezone.localdate()
    return today - timedelta(days=days), today


def _section(key, *, intro='', paragraphs=(), kv=(), tables=(), empty=''):
    return {'key': key, 'title': SECTION_TITLES[key], 'intro': intro, 'paragraphs': list(paragraphs),
            'kv': [list(r) for r in kv], 'tables': list(tables), 'empty': empty, 'bars': []}


def _empty(key, message=NO_DATA):
    return _section(key, empty=message)


# --- sources -----------------------------------------------------------------------------------

def _pct(value):
    return f'{value:.1f}%'


def sec_tickets(org, start, end):
    from psa.models import Ticket
    from reports import queries
    created = Ticket.objects.filter(organization=org, created_at__date__gte=start, created_at__date__lte=end)
    opened = created.count()
    resolved = Ticket.objects.filter(organization=org, resolved_at__date__gte=start,
                                     resolved_at__date__lte=end).count()
    if not opened and not resolved:
        return _empty('tickets', 'No tickets were opened or resolved in this period.')
    still_open = Ticket.objects.filter(organization=org, status__is_terminal=False).count()
    kv = [['Tickets opened', str(opened)], ['Tickets resolved', str(resolved)],
          ['Open now', str(still_open)]]
    sla = queries.sla_trend_by_priority(start, end, organization=org, bucket='month')['totals_by_priority']
    rows = [[p, str(t['tickets']), f'{t["response_breaches"]} ({_pct(t["response_pct"])})',
             f'{t["resolution_breaches"]} ({_pct(t["resolution_pct"])})']
            for p, t in sla.items() if t['tickets']]
    table = {'heading': 'SLA by priority', 'header': ['Priority', 'Tickets', 'Response breaches',
                                                      'Resolution breaches'], 'rows': rows,
             'empty': 'No prioritised tickets in this period.'}
    return _section('tickets', kv=kv, tables=[table])


def _security_reports(org, start, end):
    try:
        from threat_exposure import access
        from threat_exposure.models import ThreatReport
    except ImportError:  # pragma: no cover
        return []
    if not (access.feature_enabled('customer_reports_enabled')
            and access.feature_enabled('customer_visibility_enabled')):
        return []
    return list(ThreatReport.objects.filter(organization=org, audience='customer', status='released',
                                            report_type__in=('qbr', 'executive'), period_end__gte=start,
                                            period_start__lte=end).order_by('-released_at')[:3])


def _cover_of(report):
    return next((s for s in (report.content or {}).get('sections') or () if s.get('key') == 'cover'), None)


def sec_security(org, start, end):
    reports = _security_reports(org, start, end)
    if not reports:
        return _empty('security', 'No security review has been released for this period.')
    latest = reports[0]
    rows = [[r.title, f'{r.period_start} to {r.period_end}', f'{r.released_at:%Y-%m-%d}' if r.released_at else '']
            for r in reports]
    sec = _section('security', intro=f'From the released security review "{latest.title}".',
                   tables=[{'heading': 'Released security reviews', 'header': ['Report', 'Period', 'Released'],
                            'rows': rows}])
    cover = _cover_of(latest) or {}
    sec['paragraphs'] = list(cover.get('paragraphs') or ())
    sec['kv'] = list(cover.get('kv') or ())
    return sec


def sec_it_plan(org, start, end):
    from reports import it_roadmap_section
    data = it_roadmap_section.section(org, audience='customer')
    if not data:
        return _empty('it_plan', 'No initiative is on the IT roadmap yet.')
    return _section('it_plan', intro=data.get('intro', ''), paragraphs=data.get('paragraphs') or (),
                    kv=data.get('kv') or (),
                    tables=[{'heading': 'Initiatives', 'header': data.get('header') or [],
                             'rows': data.get('rows') or []}])


def sec_assets(org, start, end):
    from customer360 import lifecycle
    findings, truncated = lifecycle.findings_for(org, limit=500)
    if not findings:
        return _empty('assets', 'No lifecycle or warranty findings are recorded for this customer\'s assets.')
    kv = [[s['label'], str(s['count'])] for s in lifecycle.summary(findings)]
    rows = [[f.asset.name, f.label, f'{f.when:%Y-%m-%d}' if getattr(f, 'when', None) else '']
            for f in findings[:LIST_LIMIT]]
    paragraphs = []
    if truncated or len(findings) > LIST_LIMIT:
        paragraphs.append(f'The first {LIST_LIMIT} findings are listed.')
    return _section('assets', kv=kv, paragraphs=paragraphs,
                    tables=[{'heading': 'Findings', 'header': ['Asset', 'Finding', 'Date'], 'rows': rows}])


_BACKUP_STATE = {'ok': 'Healthy', 'warning': 'Warning', 'failed': 'Failed', 'overdue': 'Overdue',
                 'never': 'Never succeeded'}


def sec_backup(org, start, end):
    from pricing.portal_views import _backup_rows
    rows = _backup_rows(org)
    if not rows:
        return _empty('backup', 'No backup jobs are monitored for this customer.')
    counts = {}
    for r in rows:
        counts[r['state']] = counts.get(r['state'], 0) + 1
    kv = [['Backup jobs monitored', str(len(rows))]] + [[_BACKUP_STATE.get(k, k), str(v)]
                                                        for k, v in sorted(counts.items())]
    table_rows = [[r['name'], _BACKUP_STATE.get(r['state'], r['state']),
                   f'{r["last_success_at"]:%Y-%m-%d %H:%M}' if r['last_success_at'] else 'Never',
                   f'{r["synced_at"]:%Y-%m-%d %H:%M}' if r['synced_at'] else 'Unknown'] for r in rows[:LIST_LIMIT]]
    return _section('backup', kv=kv,
                    paragraphs=['The last data sync time is shown so stale results are not read as current.'],
                    tables=[{'heading': 'Backup jobs', 'header': ['Job', 'State', 'Last success', 'Data synced'],
                             'rows': table_rows}])


def _agreement_row(c):
    billed = c.billing_frequency != 'none'
    hours = (f'{c.total_hours} included, {c.effective_hours_remaining()} left' if c.total_hours else '')
    return [c.name, c.term_label or '', f'{c.end_date:%Y-%m-%d}' if c.end_date else 'Open-ended',
            c.get_billing_frequency_display() if billed else '',
            f'{c.next_billing_date:%Y-%m-%d}' if billed and c.next_billing_date else '', hours]


def sec_agreement(org, start, end):
    from psa.models import Contract
    contracts = [c for c in Contract.objects.filter(client_org=org, status='active').order_by('name')
                 if not (c.end_date and c.end_date < end)]
    if not contracts:
        return _empty('agreement', 'No active agreement is recorded for this customer.')
    return _section('agreement', kv=[['Active agreements', str(len(contracts))]],
                    paragraphs=['Amounts, rates and internal notes are not part of this review.'],
                    tables=[{'heading': 'Agreements',
                             'header': ['Agreement', 'Term', 'Ends', 'Billing', 'Next billing', 'Hours'],
                             'rows': [_agreement_row(c) for c in contracts[:LIST_LIMIT]]}])


SOURCE_BUILDERS = {'tickets': sec_tickets, 'security': sec_security, 'it_plan': sec_it_plan,
                   'assets': sec_assets, 'backup': sec_backup, 'agreement': sec_agreement}


def _text_section(key, text, none_message):
    text = (text or '').strip()
    if not text:
        return _empty(key, none_message)
    return _section(key, paragraphs=[p.strip() for p in text.split('\n') if p.strip()])


def build(org, *, title, period_start, period_end, sections=None, summary='', recommendations='', now=None):
    """The content of a review (JSON-serialisable). A failing source never
    breaks the review: it shows as "not available" with no figures."""
    import logging
    now = now or timezone.now()
    chosen = [s for s in ALL_SECTIONS if sections is None or s in sections or s in ('summary', 'recommendations')]
    out = []
    for key in chosen:
        if key == 'summary':
            out.append(_text_section(key, summary, 'No summary has been written.'))
        elif key == 'recommendations':
            out.append(_text_section(key, recommendations, 'No recommendations have been recorded.'))
        else:
            try:
                out.append(SOURCE_BUILDERS[key](org, period_start, period_end))
            except Exception:  # one failing source never takes the review down
                logging.getLogger(__name__).exception('business review source %s failed', key)
                out.append(_empty(key, 'This section could not be built; no figures are shown.'))
    meta = {'title': title, 'report_type': 'business_review', 'audience': 'customer', 'customer': org.name,
            'period_start': period_start.isoformat(), 'period_end': period_end.isoformat(),
            'generated_at': timezone.localtime(now).strftime('%Y-%m-%d %H:%M'), 'direction_note': DIRECTION_NOTE}
    return {'meta': meta, 'sections': out, 'ai': None}
