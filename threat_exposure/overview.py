"""Customer risk summary and overview visuals (118.16).

Everything here reads STORED rows only: the latest `ScoreResult` (and its
"Why this score?" breakdown), the earlier results for the trend and the
changes, and counts of findings, risk exceptions and assessments. The engine
never runs while a page renders.

Direction rule: every score is 0-100 and higher means more risk. A negative
change is an improvement, a positive change a deterioration. An empty or
insufficient result is "Insufficient data", never 0.

    risk_summary(org, *, staff, now=None) -> dict      compact summary (Customer 360 overview, portal)
    dashboard(org, *, staff, now=None) -> dict         summary plus the visuals of the overview section
    direction(delta) -> 'improved' | 'deteriorated' | 'unchanged' | None
    band_info(key) -> {'key', 'label', 'css'}
    gauge(score, thresholds, uncertainty=None) -> SVG geometry for the risk gauge
"""
from __future__ import annotations

import math
from datetime import timedelta

from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from . import vocab
from .scoring import constants as C

# Changes shown in the summary: (key, label, days).
CHANGE_WINDOWS = (('d30', '30-day change', 30), ('d90', '90-day change', 90), ('m12', '12-month change', 365))
TREND_DAYS = 365
# Upper bound of stored results read for the trend (one per recalculation);
# the newest are kept and reduced to one point per day.
TREND_MAX_ROWS = 4000
SIGNIFICANT_POINTS = 5

BAND_CSS = {
    'minimal': 'minimal', 'low': 'low', 'moderate': 'moderate', 'elevated': 'elevated', 'high': 'high',
    'critical': 'critical', C.BAND_INSUFFICIENT: 'unknown', C.BAND_NOT_APPLICABLE: 'na', 'unknown': 'unknown',
}
SEVERITY_ORDER = ('critical', 'high', 'medium', 'low', 'info')
SEVERITY_LABELS = dict(vocab.SEVERITIES)
SEVERITY_CSS = {'critical': 'critical', 'high': 'high', 'medium': 'elevated', 'low': 'low', 'info': 'unknown'}
ACTIVE_EXCEPTION_DECISIONS = ('approved', 'accepted_risk', 'temporary_exception')
# Control statuses of the engine breakdown, in display order.
STATUS_ORDER = (
    ('effective', 'Effective'), ('compensating', 'Compensating'), ('partial', 'Partial'),
    ('missing', 'Missing or failed'), ('stale', 'Stale evidence'), ('unknown', 'Unknown'),
    ('not_applicable', 'Not applicable'),
)
STATUS_CSS = {'effective': 'minimal', 'compensating': 'low', 'partial': 'moderate', 'missing': 'high',
              'stale': 'elevated', 'unknown': 'unknown', 'not_applicable': 'na'}

# The 22 sections of spec section 2, grouped for the secondary navigation.
# kind: 'overview' (this page), 'page' (a stage B category page, url name +
# kwargs), 'later' (built by a later 118.x id: an honest empty state), 'section'
# (drawn in place by its own id: threat_exposure.views_overview.section_context).
SECTION_GROUPS = (
    ('Summary', (
        ('overview', 'Executive overview', 'fa-gauge-high', 'overview', None),
        ('profile', 'Business risk profile', 'fa-building-shield', 'page', ('threat_exposure:profile', {})),
    )),
    ('Technical controls', (
        ('exposure', 'External exposure', 'fa-globe', 'page', ('threat_exposure:exposure_list', {})),
        ('network', 'Internal network security', 'fa-network-wired', 'page', ('threat_exposure:network_matrix', {})),
        ('identity', 'Identity and authentication', 'fa-user-shield', 'page',
         ('threat_exposure:area', {'area': 'identity'})),
        ('endpoint', 'Endpoint and server security', 'fa-laptop-code', 'page',
         ('threat_exposure:area', {'area': 'endpoint'})),
        ('remote', 'Remote access', 'fa-plug-circle-bolt', 'page', ('threat_exposure:remote_list', {})),
        ('email', 'Email security', 'fa-envelope-circle-check', 'page', ('threat_exposure:area', {'area': 'email'})),
        ('cloud', 'Cloud and SaaS security', 'fa-cloud', 'page', ('threat_exposure:area', {'area': 'cloud'})),
        ('data', 'Data protection', 'fa-database', 'page', ('threat_exposure:area', {'area': 'cloud'}),
         '#cat-data_protection'),
        ('backup', 'Backup and disaster recovery', 'fa-life-ring', 'page', ('threat_exposure:backup_home', {})),
        ('monitoring', 'Monitoring and incident response', 'fa-satellite-dish', 'page',
         ('threat_exposure:monitoring_home', {})),
    )),
    ('Organisation', (
        ('physical', 'Physical security', 'fa-door-closed', 'page', ('threat_exposure:governance_home', {}),
         '#cat-physical-h'),
        ('thirdparty', 'Third-party and vendor risk', 'fa-handshake', 'page',
         ('threat_exposure:governance_home', {}), '#cat-third_party-h'),
        ('human', 'Human risk and security awareness', 'fa-people-group', 'page',
         ('threat_exposure:governance_home', {}), '#cat-human-h'),
        ('governance', 'Governance and compliance', 'fa-landmark', 'page',
         ('threat_exposure:governance_home', {}), '#cat-governance-h'),
    )),
    ('Decisions and reporting', (
        # 118.20 / 118.21: drawn in place in the Customer 360 section ('section').
        ('scenarios', 'Threat scenarios', 'fa-diagram-project', 'section', '118.20'),
        # 118.17 / 118.18: their own pages.
        ('findings', 'Findings and recommendations', 'fa-list-check', 'page', ('threat_exposure:findings_home', {})),
        ('roadmap', 'Remediation roadmap', 'fa-route', 'section', '118.21'),
        # 118.22: the customer decisions register.
        ('acceptance', 'Risk acceptance and exceptions', 'fa-file-signature', 'page',
         ('threat_exposure:acceptance_register', {})),
        ('history', 'Assessment history', 'fa-clock-rotate-left', 'page', ('threat_exposure:history_home', {})),
        # 118.24: adapter status per customer and the conflicts list.
        ('integrations', 'Integration data and conflicts', 'fa-plug-circle-check', 'page',
         ('threat_exposure:adapters_status', {})),
        # 118.25: advisories affecting the customer.
        ('intel', 'Threat intelligence', 'fa-bug', 'page', ('threat_exposure:intel_customer', {})),
        ('reports', 'Reports', 'fa-file-lines', 'page', ('threat_exposure:reports', {})),  # 118.23
    )),
)
LATER_TEXT = {}  # every section has shipped; kept for a future 'later' entry

# Category -> where its controls are captured (stage B pages).
_CATEGORY_PAGE = {
    'external_exposure': ('threat_exposure:exposure_list', {}),
    'identity': ('threat_exposure:area', {'area': 'identity'}),
    'endpoint': ('threat_exposure:area', {'area': 'endpoint'}),
    'internal_network': ('threat_exposure:network_matrix', {}),
    'remote_access': ('threat_exposure:remote_list', {}),
    'backup': ('threat_exposure:backup_home', {}),
    'email': ('threat_exposure:area', {'area': 'email'}),
    'monitoring': ('threat_exposure:monitoring_home', {}),
    'cloud_saas': ('threat_exposure:area', {'area': 'cloud'}),
    'data_protection': ('threat_exposure:area', {'area': 'cloud'}),
    'third_party': ('threat_exposure:governance_home', {}),
    'human': ('threat_exposure:governance_home', {}),
    'physical': ('threat_exposure:governance_home', {}),
    'governance': ('threat_exposure:governance_home', {}),
}
_IDENTITY_AREA = {'identity': 'identity', 'endpoint': 'endpoint', 'email': 'email', 'cloud_saas': 'cloud',
                  'data_protection': 'cloud'}
_RESILIENCE_AREA = {'backup': 'backup', 'monitoring': 'monitoring', 'physical': 'governance',
                    'third_party': 'governance', 'human': 'governance', 'governance': 'governance'}


# --- small helpers ----------------------------------------------------------------------------------------------

def band_info(key):
    key = key or C.BAND_INSUFFICIENT
    return {'key': key, 'label': vocab.BAND_LABELS.get(key, key.replace('_', ' ').capitalize()),
            'css': BAND_CSS.get(key, 'unknown')}


def direction(delta):
    """Display direction of a score change. Higher = more risk, so a fall is an improvement."""
    if delta is None:
        return None
    if delta < 0:
        return 'improved'
    if delta > 0:
        return 'deteriorated'
    return 'unchanged'


def change_text(delta):
    d = direction(delta)
    if d is None:
        return '—'
    if d == 'unchanged':
        return 'No change'
    pts = abs(int(delta))
    word = 'Improved' if d == 'improved' else 'Deteriorated'
    return f'{word} {pts} point{"s" if pts != 1 else ""}'


def _url(name, org, kwargs=None, anchor=''):
    try:
        return reverse(name, kwargs=dict(kwargs or {}, org_id=org.pk)) + (anchor or '')
    except NoReverseMatch:
        return ''


def category_url(org, category):
    name, kw = _CATEGORY_PAGE.get(category, ('threat_exposure:profile', {}))
    anchor = ''
    if name == 'threat_exposure:governance_home':
        anchor = f'#cat-{category}-h'
    elif category == 'data_protection':
        anchor = '#cat-data_protection'
    return _url(name, org, kw, anchor)


def record_url(org, category, ref=None, scope_id=None, kind='control'):
    """Link to the underlying record of a contributor: the control's edit page
    where one exists, the external service for service-scoped controls,
    otherwise the category page."""
    if kind == 'control' and ref:
        if scope_id and str(scope_id).startswith('service:'):
            pk = str(scope_id).split(':', 1)[1]
            if pk.isdigit():
                return _url('threat_exposure:service_safeguards', org, {'pk': int(pk)})
        if category in _IDENTITY_AREA:
            return _url('threat_exposure:control_edit', org, {'area': _IDENTITY_AREA[category], 'control_key': ref})
        if category in _RESILIENCE_AREA:
            return _url('threat_exposure:resilience_control_edit', org, {'area': _RESILIENCE_AREA[category],
                                                                           'key': ref})
    return category_url(org, category)


def _pct(value):
    if value is None:
        return None
    return max(0.0, min(100.0, float(value)))


# --- stored rows ------------------------------------------------------------------------------------------------

def latest_result(org):
    from .models import ScoreResult
    return (ScoreResult.objects.filter(organization=org).select_related('adjustment', 'adjustment__decided_by')
            .order_by('-computed_at', '-pk').first())


def _history(org, now, current):
    """Scored results of the last year, oldest first, as small tuples (one query)."""
    from .models import ScoreResult
    since = now - timedelta(days=TREND_DAYS + 1)
    rows = list(ScoreResult.objects.filter(organization=org, computed_at__gte=since)
                .exclude(pk=current.pk if current else None)
                .order_by('-computed_at', '-pk')
                .values_list('pk', 'computed_at', 'final_score', 'engine_score', 'insufficient_data',
                             'config_revision', 'model_version')[:TREND_MAX_ROWS])
    rows.reverse()
    # The newest scored result older than the window: the 12-month baseline
    # when nothing was stored for a while (one more query).
    older = (ScoreResult.objects.filter(organization=org, computed_at__lt=since, insufficient_data=False,
                                        final_score__isnull=False)
             .order_by('-computed_at', '-pk')
             .values_list('pk', 'computed_at', 'final_score', 'engine_score', 'insufficient_data',
                          'config_revision', 'model_version').first())
    if older is not None:
        rows.insert(0, older)
    return rows


def _baseline(history, cutoff):
    """The newest scored result at or before `cutoff`."""
    best = None
    for row in history:
        if row[1] <= cutoff:
            if not row[4] and row[2] is not None:
                best = row
        else:
            break
    return best


def _counts(org, today):
    from django.db.models import Count, Q

    from .models import Assessment, Finding, RiskException
    agg = Finding.objects.filter(organization=org).aggregate(
        total=Count('pk'),
        critical=Count('pk', filter=Q(status__in=vocab.OPEN_FINDING_STATUSES, severity='critical')),
        high=Count('pk', filter=Q(status__in=vocab.OPEN_FINDING_STATUSES, severity='high')),
        medium=Count('pk', filter=Q(status__in=vocab.OPEN_FINDING_STATUSES, severity='medium')),
        low=Count('pk', filter=Q(status__in=vocab.OPEN_FINDING_STATUSES, severity='low')),
        info=Count('pk', filter=Q(status__in=vocab.OPEN_FINDING_STATUSES, severity='info')),
        open=Count('pk', filter=Q(status__in=vocab.OPEN_FINDING_STATUSES)),
        overdue=Count('pk', filter=Q(status__in=vocab.OPEN_FINDING_STATUSES - {'accepted_risk'},
                                     target_date__lt=today)),
        remediated=Count('pk', filter=Q(status='remediated')),
    )
    # 118.22: one query for the accepted risks in force and the decisions past their expiry (shown as
    # expired, never silently kept, until renewed).
    exc = RiskException.objects.filter(organization=org).aggregate(
        accepted=Count('pk', distinct=True,
                       filter=Q(decision__in=ACTIVE_EXCEPTION_DECISIONS, revoked_at__isnull=True)
                       & (Q(expires_on__isnull=True) | Q(expires_on__gte=today))),
        expired=Count('pk', distinct=True, filter=(Q(decision='expired') | Q(
            decision__in=('accepted_risk', 'temporary_exception', 'declined', 'deferred', 'transferred'),
            revoked_at__isnull=True, expires_on__lt=today)) & Q(renewals__isnull=True)))
    accepted = exc['accepted']
    agg['acceptance_expired'] = exc['expired']
    assessment = (Assessment.objects.filter(organization=org).order_by('-created_at')
                  .only('pk', 'status', 'completed_at', 'approved_at', 'next_review_on', 'created_at').first())
    return agg, accepted, assessment


def _control_counts(breakdown):
    """Unknown / unverified / stale / status counts over every control node of the breakdown."""
    unknown = unverified = stale = answered = total = 0
    by_status = {k: 0 for k, _l in STATUS_ORDER}
    for cat in breakdown.get('categories') or ():
        for node in cat.get('controls') or ():
            st = node.get('status') or 'unknown'
            by_status[st] = by_status.get(st, 0) + 1
            if st == 'not_applicable':
                continue
            total += 1
            if st == 'unknown':
                unknown += 1
                continue
            answered += 1
            if st == 'stale':
                stale += 1
            if node.get('unconfirmed') or node.get('state') == C.ENABLED_UNVERIFIED:
                unverified += 1
    return {'unknown': unknown, 'unverified': unverified, 'stale': stale, 'answered': answered, 'total': total,
            'by_status': by_status, 'fresh': max(0, answered - stale)}


def top_contributors(org, breakdown, limit=3):
    """The recommendations of the stored breakdown with the largest overall
    reduction (what contributes most to the residual score), each linked to
    the underlying record."""
    recs = sorted(breakdown.get('recommendations') or (),
                  key=lambda r: (-(1 if r.get('resolves_override') else 0), -(r.get('overall_reduction') or 0),
                                 r.get('title') or ''))
    out = []
    for r in recs[:limit]:
        cat = r.get('category') or ''
        out.append({
            'title': r.get('title') or r.get('ref') or 'Contributor', 'category': cat,
            'category_label': vocab.CATEGORY_LABELS.get(cat, cat.replace('_', ' ').capitalize()),
            'reduction': round(float(r.get('overall_reduction') or 0), 1),
            'resolves_override': bool(r.get('resolves_override')), 'kind': r.get('kind') or 'control',
            'url': record_url(org, cat, r.get('ref'), r.get('scope_id'), r.get('kind') or 'control'),
        })
    return out


# --- the summary ------------------------------------------------------------------------------------------------

def risk_summary(org, *, staff, now=None, result=None, _history_rows=None):
    """The compact risk summary of spec section 3, from stored rows only.

    `staff` adds the engine score, the AI adjustment line and the conservative
    estimate; customer-facing views see the final score only."""
    now = now or timezone.now()
    today = timezone.localdate(now)
    if result is None:
        result = latest_result(org)
    agg, accepted, assessment = _counts(org, today)
    last_assessed = None
    if assessment is not None:
        last_assessed = assessment.completed_at or assessment.approved_at
    out = {
        'org': org, 'staff': staff, 'result': result, 'computed_at': getattr(result, 'computed_at', None),
        'findings_tracked': bool(agg['total']),
        'findings': {'critical': agg['critical'], 'high': agg['high'], 'open': agg['open']},
        'overdue': agg['overdue'], 'accepted': accepted, 'acceptance_expired': agg['acceptance_expired'],
        'last_assessment': last_assessed, 'next_assessment': getattr(assessment, 'next_review_on', None),
        'assessment': assessment, 'agg': agg,
    }
    if result is None:
        out.update(state='none', band=band_info(C.BAND_INSUFFICIENT), score=None, changes=[], previous=None,
                   contributors=[], controls=_control_counts({}), inherent=None, inherent_band=None,
                   completeness=None, confidence=None)
        return out

    breakdown = result.breakdown or {}
    insufficient = bool(result.insufficient_data or result.final_score is None)
    score = None if insufficient else result.final_score
    state = 'insufficient' if insufficient else ('provisional' if result.provisional else 'scored')
    history = _history_rows if _history_rows is not None else _history(org, now, result)
    scored_hist = [h for h in history if not h[4] and h[2] is not None and h[1] <= result.computed_at]
    prev = scored_hist[-1] if scored_hist else None
    changes = []
    for key, label, days in CHANGE_WINDOWS:
        base = _baseline(history, now - timedelta(days=days))
        delta = None if (base is None or score is None) else score - base[2]
        changes.append({'key': key, 'label': label, 'delta': delta,
                        'help': f'Current score minus the newest stored score at least {days} days old. '
                                'A fall is an improvement.', 'direction': direction(delta),
                        'text': change_text(delta), 'base_score': base[2] if base else None,
                        'base_at': base[1] if base else None,
                        'methodology_changed': bool(base and (base[5] != result.config_revision
                                                              or base[6] != result.model_version))})
    prev_delta = None if (prev is None or score is None) else score - prev[2]
    adj = None
    if staff and result.adjustment_status == C.ADJ_STATUS_APPLIED:
        adj = {'points': result.applied_adjustment, 'adjustment': result.adjustment}
    out.update(
        state=state, score=score, band=band_info(C.BAND_INSUFFICIENT if insufficient else result.band),
        engine_score=None if insufficient else result.engine_score, adjustment=adj,
        inherent=result.inherent_score,
        inherent_band=band_info(vocab.band_for(result.inherent_score)) if result.inherent_score is not None else None,
        estimate=result.residual_estimate if staff else None,
        uncertainty=(result.uncertainty_low, result.uncertainty_high)
        if result.uncertainty_low is not None and result.uncertainty_high is not None else None,
        completeness=_pct(result.completeness), confidence=_pct(result.confidence),
        provisional_reasons=list(result.provisional_reasons or ()),
        previous={'score': prev[2], 'at': prev[1], 'delta': prev_delta, 'direction': direction(prev_delta),
                  'text': change_text(prev_delta)} if prev else None,
        changes=changes, controls=_control_counts(breakdown),
        contributors=top_contributors(org, breakdown, 3),
        override_floor=result.override_floor, model_version=result.model_version,
    )
    return out


# --- visuals ----------------------------------------------------------------------------------------------------

def _polar(cx, cy, r, score):
    a = math.pi * (1 - max(0.0, min(100.0, float(score))) / 100.0)
    return cx + r * math.cos(a), cy - r * math.sin(a)


def _arc(cx, cy, r, s0, s1):
    x0, y0 = _polar(cx, cy, r, s0)
    x1, y1 = _polar(cx, cy, r, s1)
    return f'M{x0:.2f} {y0:.2f} A{r} {r} 0 0 1 {x1:.2f} {y1:.2f}'


def band_ranges(thresholds=None):
    """[(key, label, low, high)] of the six bands under the configured thresholds."""
    th = thresholds or vocab.DEFAULT_BAND_THRESHOLDS
    lows = [(k, label, int(th.get(k, lo))) for k, label, lo in vocab.DEFAULT_BANDS]
    out = []
    for i, (k, label, lo) in enumerate(lows):
        hi = lows[i + 1][2] - 1 if i + 1 < len(lows) else 100
        out.append((k, label, lo, hi))
    return out


def gauge(score, thresholds=None, uncertainty=None):
    """Semicircular segmented gauge (viewBox 0 0 200 116): one arc per band,
    a marker at the score and an optional uncertainty arc."""
    cx, cy, r = 100.0, 100.0, 80.0
    segs = []
    for k, label, lo, hi in band_ranges(thresholds):
        s0 = lo + (0.6 if lo > 0 else 0)
        s1 = min(100, hi + 1) - (0.6 if hi < 100 else 0)
        segs.append({'key': k, 'label': label, 'lo': lo, 'hi': hi, 'path': _arc(cx, cy, r, s0, s1),
                     'active': score is not None and lo <= score <= hi})
    out = {'segments': segs, 'score': score, 'marker': None, 'range': None}
    if score is not None:
        x0, y0 = _polar(cx, cy, r - 17, score)
        x1, y1 = _polar(cx, cy, r + 13, score)
        out['marker'] = {'x1': round(x0, 2), 'y1': round(y0, 2), 'x2': round(x1, 2), 'y2': round(y1, 2)}
    if uncertainty and uncertainty[0] is not None and uncertainty[1] is not None and uncertainty[1] > uncertainty[0]:
        out['range'] = {'path': _arc(cx, cy, r - 14, uncertainty[0], uncertainty[1]), 'low': uncertainty[0],
                        'high': uncertainty[1]}
    return out


def trend(history, current, *, staff, now, thresholds=None, width=640, height=180):
    """Daily trend of the stored final scores (and, for staff, engine scores
    when an AI adjustment made them differ). Insufficient results are gaps."""
    pts = {}
    rows = list(history)
    if current is not None:
        rows.append((current.pk, current.computed_at, current.final_score, current.engine_score,
                     current.insufficient_data, current.config_revision, current.model_version))
    start = now - timedelta(days=TREND_DAYS)
    for row in rows:
        if row[1] < start:
            continue
        day = timezone.localdate(row[1])
        pts[day] = row  # rows are oldest first: the day's last result wins
    days = sorted(pts)
    pad_l, pad_r, pad_t, pad_b = 34, 12, 10, 24
    w, h = width - pad_l - pad_r, height - pad_t - pad_b
    first = days[0] if days else timezone.localdate(now)
    last = timezone.localdate(now)
    span = max(1, (last - first).days)

    def x(day):
        return pad_l + w * ((day - first).days / span)

    def y(score):
        return pad_t + h * (1 - score / 100.0)

    bands = [{'key': k, 'label': label, 'y': round(y(min(100, hi + 1)), 2),
              'h': round(y(lo) - y(min(100, hi + 1)), 2), 'css': BAND_CSS[k]}
             for k, label, lo, hi in band_ranges(thresholds)]
    final_segments, engine_segments, current_seg, current_eng = [], [], [], []
    points = []
    engine_differs = False
    for day in days:
        row = pts[day]
        if row[4] or row[2] is None:
            if current_seg:
                final_segments.append(current_seg)
                current_seg = []
            if current_eng:
                engine_segments.append(current_eng)
                current_eng = []
            points.append({'day': day, 'score': None, 'x': round(x(day), 2)})
            continue
        px, py = round(x(day), 2), round(y(row[2]), 2)
        current_seg.append(f'{px},{py}')
        if staff and row[3] is not None:
            current_eng.append(f'{px},{round(y(row[3]), 2)}')
            engine_differs = engine_differs or row[3] != row[2]
        points.append({'day': day, 'score': row[2], 'engine': row[3], 'x': px, 'y': py,
                       'band': band_info(vocab.band_for(row[2], thresholds))})
    if current_seg:
        final_segments.append(current_seg)
    if current_eng:
        engine_segments.append(current_eng)
    ticks = [{'v': v, 'y': round(y(v), 2)} for v in (0, 25, 50, 75, 100)]
    xlabels = []
    if days:
        xlabels = [{'x': round(x(first), 2), 'text': first.strftime('%b %Y'), 'anchor': 'start'},
                   {'x': round(x(last), 2), 'text': last.strftime('%b %Y'), 'anchor': 'end'}]
    scored = [p for p in points if p['score'] is not None]
    return {
        'width': width, 'height': height, 'plot': {'x': pad_l, 'y': pad_t, 'w': w, 'h': h},
        'bands': bands, 'ticks': ticks, 'xlabels': xlabels,
        'lines': [' '.join(s) for s in final_segments if s],
        'engine_lines': [' '.join(s) for s in engine_segments if s] if engine_differs else [],
        'points': points, 'scored': scored, 'last': scored[-1] if scored else None,
        'enough': len(scored) >= 2,
    }


def category_band(cat, thresholds=None):
    """Band key of one breakdown category: the stored band, else derived from its residual."""
    if not cat.get('applicable', True):
        return C.BAND_NOT_APPLICABLE
    residual = cat.get('residual')
    return cat.get('band') or (vocab.band_for(residual, thresholds) if residual is not None
                               else C.BAND_INSUFFICIENT)


def categories(org, breakdown, previous_breakdown=None, thresholds=None):
    """Per scored category: weight, residual and inherent with bands, status
    counts, completeness, confidence and the change since the previous result."""
    prev = {c.get('category'): c for c in (previous_breakdown or {}).get('categories') or ()}
    rows = []
    for cat in breakdown.get('categories') or ():
        key = cat.get('category')
        counts = {k: 0 for k, _l in STATUS_ORDER}
        for node in cat.get('controls') or ():
            st = node.get('status') or 'unknown'
            counts[st] = counts.get(st, 0) + 1
        total = sum(counts.values())
        applicable = cat.get('applicable', True)
        residual = cat.get('residual') if applicable else None
        band_key = category_band(cat, thresholds)
        before = prev.get(key) or {}
        delta = None
        if residual is not None and before.get('residual') is not None:
            delta = round(float(residual) - float(before['residual']), 1)
        rows.append({
            'key': key, 'label': cat.get('label') or vocab.CATEGORY_LABELS.get(key, key),
            'weight': cat.get('weight'), 'applicable': applicable,
            'na_justification': cat.get('not_applicable_justification') or '',
            'residual': residual, 'inherent': cat.get('inherent') if applicable else None,
            'band': band_info(band_key),
            'inherent_band': band_info(vocab.band_for(cat.get('inherent'), thresholds))
            if applicable and cat.get('inherent') is not None else band_info(C.BAND_INSUFFICIENT),
            'completeness': _pct(cat.get('completeness')), 'confidence': _pct(cat.get('confidence')),
            'counts': counts, 'total': total,
            'segments': [{'key': k, 'label': label, 'n': counts.get(k, 0), 'css': STATUS_CSS[k],
                          'pct': round(100.0 * counts.get(k, 0) / total, 2) if total else 0}
                         for k, label in STATUS_ORDER if counts.get(k)],
            'delta': delta, 'direction': direction(delta), 'url': category_url(org, key),
            'band_before': before.get('band'),
        })
    return rows


def significant_changes(cats, result, previous):
    """Changes since the previous stored result: the overall score, band
    changes and category moves of SIGNIFICANT_POINTS or more."""
    out = []
    if previous is None or result is None:
        return out
    if previous.config_revision != result.config_revision or previous.model_version != result.model_version:
        out.append({'kind': 'methodology', 'text': 'Scoring methodology changed (configuration revision '
                    f'{previous.config_revision} to {result.config_revision}, model {previous.model_version} to '
                    f'{result.model_version}). Part of the change comes from the method, not the customer\'s posture.',
                    'direction': None})
    if previous.final_score is not None and result.final_score is not None:
        delta = result.final_score - previous.final_score
        if delta:
            out.append({'kind': 'overall', 'text': f'Overall risk {previous.final_score} to {result.final_score} '
                        f'({change_text(delta).lower()}).', 'direction': direction(delta)})
    elif previous.final_score is None and result.final_score is not None:
        out.append({'kind': 'overall', 'text': f'First score with enough data: {result.final_score}.',
                    'direction': None})
    if previous.band != result.band and previous.band and result.band:
        out.append({'kind': 'band', 'text': f'Risk band {band_info(previous.band)["label"]} to '
                    f'{band_info(result.band)["label"]}.', 'direction': None})
    for c in cats:
        if c['delta'] is not None and abs(c['delta']) >= SIGNIFICANT_POINTS:
            out.append({'kind': 'category', 'text': f'{c["label"]}: {change_text(c["delta"]).lower()} '
                        f'(now {c["residual"]:.0f}).', 'direction': c['direction'], 'url': c['url']})
    old_overrides = {o.get('key') for o in (previous.breakdown or {}).get('overrides') or ()}
    for o in (result.breakdown or {}).get('overrides') or ():
        if o.get('key') not in old_overrides:
            out.append({'kind': 'override', 'text': f'New critical condition: {o.get("reason") or o.get("key")} '
                        f'(minimum score {o.get("floor")}).', 'direction': 'deteriorated'})
    return out


def heat_cells(cats):
    """Heatmap rows: inherent and residual risk per category (risk band
    colours) plus completeness and confidence (neutral intensity)."""
    rows = []
    for c in cats:
        rows.append({'label': c['label'], 'url': c['url'], 'applicable': c['applicable'], 'cells': [
            {'kind': 'risk', 'value': c['inherent'], 'band': c['inherent_band'], 'title': 'Inherent risk'},
            {'kind': 'risk', 'value': c['residual'], 'band': c['band'], 'title': 'Residual risk'},
            {'kind': 'pct', 'value': c['completeness'], 'title': 'Completeness',
             'level': _level(c['completeness'])},
            {'kind': 'pct', 'value': c['confidence'], 'title': 'Evidence confidence',
             'level': _level(c['confidence'])},
        ]})
    return rows


def _level(pct):
    if pct is None:
        return 0
    return min(4, int(pct // 25) + (1 if pct > 0 else 0))


def dashboard(org, *, staff, now=None):
    """Everything the Executive overview section draws (stored rows only)."""
    from .models import ScoreResult, ScoringConfig
    now = now or timezone.now()
    result = latest_result(org)
    history = _history(org, now, result) if result is not None else []
    summary = risk_summary(org, staff=staff, now=now, result=result, _history_rows=history)
    config = ScoringConfig.get()
    thresholds = config.band_thresholds or None
    summary['gauge'] = gauge(summary.get('score'), thresholds, summary.get('uncertainty'))
    summary['inherent_gauge'] = gauge(summary.get('inherent'), thresholds) if summary.get('inherent') is not None \
        else None
    summary['bands'] = [{'key': k, 'label': label, 'lo': lo, 'hi': hi, 'css': BAND_CSS[k]}
                        for k, label, lo, hi in band_ranges(thresholds)]
    if result is None:
        summary.update(trend=trend([], None, staff=staff, now=now, thresholds=thresholds), categories=[],
                       heat=[], changes_since=[], severity=None, all_contributors=[], freshness=None)
        return summary
    previous = None
    prev_pk = next((h[0] for h in reversed(history) if h[1] <= result.computed_at), None)
    if prev_pk is not None:
        previous = (ScoreResult.objects.filter(pk=prev_pk)
                    .only('pk', 'final_score', 'band', 'config_revision', 'model_version', 'breakdown').first())
    breakdown = result.breakdown or {}
    cats = categories(org, breakdown, previous.breakdown if previous else None, thresholds)
    agg = summary['agg']
    severity = None
    if summary['findings_tracked']:
        total = sum(agg[s] for s in SEVERITY_ORDER)
        severity = {'total': total, 'rows': [
            {'key': s, 'label': SEVERITY_LABELS.get(s, s), 'n': agg[s], 'css': SEVERITY_CSS[s],
             'pct': round(100.0 * agg[s] / total, 2) if total else 0} for s in SEVERITY_ORDER]}
    # Remediation progress (118.17): remediated against remediated + still open, from the counts above.
    remediation = None
    if summary['findings_tracked']:
        done, still_open = agg['remediated'], agg['open']
        base = done + still_open
        remediation = {'remediated': done, 'open': still_open, 'overdue': agg['overdue'], 'total': base,
                       'pct': round(100.0 * done / base, 1) if base else None}
    ctl = summary['controls']
    freshness = {
        'fresh': ctl['fresh'], 'stale': ctl['stale'], 'unknown': ctl['unknown'], 'total': ctl['total'],
        'fresh_pct': round(100.0 * ctl['fresh'] / ctl['total'], 1) if ctl['total'] else None,
        'stale_pct': round(100.0 * ctl['stale'] / ctl['total'], 1) if ctl['total'] else None,
        'unknown_pct': round(100.0 * ctl['unknown'] / ctl['total'], 1) if ctl['total'] else None,
    }
    coverage_totals = {k: sum(c['counts'].get(k, 0) for c in cats) for k, _l in STATUS_ORDER}
    summary.update(
        trend=trend(history, result, staff=staff, now=now, thresholds=thresholds), categories=cats,
        heat=heat_cells(cats), changes_since=significant_changes(cats, result, previous), severity=severity,
        remediation=remediation,
        all_contributors=top_contributors(org, breakdown, 10), freshness=freshness,
        coverage_totals=[{'key': k, 'label': label, 'n': coverage_totals[k], 'css': STATUS_CSS[k]}
                         for k, label in STATUS_ORDER],
        previous_result=previous, overrides=breakdown.get('overrides') or [],
        projected_plan=projected_plan(org),  # 118.21
    )
    return summary


def projected_plan(org):
    """118.21: the latest saved (active) remediation plan's projection for
    "Projected risk after remediation", or None (the empty state stays).
    One query; a plan's scores are projected, never the actual score."""
    if not access_feature('remediation_planning_enabled'):
        return None
    from .planner import latest_plan
    plan = latest_plan(org)
    if plan is None:
        return None
    return {'plan': plan, 'current_band': band_info(plan.current_band or C.BAND_INSUFFICIENT),
            'projected_band': band_info(C.BAND_INSUFFICIENT if plan.projected_insufficient
                                        else (plan.projected_band or C.BAND_INSUFFICIENT)),
            'items': len(plan.items or []), 'reduction': round(plan.reduction or 0, 1),
            'url': _url('threat_exposure:plan_detail', org, {'pk': plan.pk})}


def access_feature(switch):
    from . import access
    return access.feature_enabled(switch)


def section_nav(org, active='overview', base_url=''):
    """The grouped secondary navigation of the 22 sections. `base_url` is the
    page the in-place sections (overview, later) open on."""
    groups = []
    for title, items in SECTION_GROUPS:
        rows = []
        for item in items:
            key, label, icon, kind, target = item[:5]
            anchor = item[5] if len(item) > 5 else ''
            row = {'key': key, 'label': label, 'icon': icon, 'kind': kind, 'active': key == active}
            if kind == 'page':
                row['url'] = _url(target[0], org, target[1], anchor)
            else:
                row['url'] = f'{base_url}{"&" if "?" in base_url else "?"}te={key}' if key != 'overview' \
                    else base_url
                if kind == 'later':
                    row['roadmap_id'] = target
            rows.append(row)
        groups.append({'title': title, 'items': rows})
    return groups


def later_section(key):
    for _title, items in SECTION_GROUPS:
        for item in items:
            if item[0] == key and item[3] == 'later':
                return {'key': key, 'label': item[1], 'icon': item[2], 'roadmap_id': item[4],
                        'text': LATER_TEXT.get(key, '')}
    return None
