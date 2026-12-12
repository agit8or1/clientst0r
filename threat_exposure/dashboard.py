"""The MSP-wide Threat & Exposure dashboard data (118.19, section 23).

Everything here reads stored rows: the latest ScoreResult of each customer
(written by threat_exposure.recalc), its per-category residuals
(ScoreResult.category_scores), findings, risk exceptions, assessments,
control assessments, observations and the category records. Nothing runs the
engine and nothing calls out, so the page costs a fixed number of queries
whatever the number of customers (core/tests/test_page_budgets.py).

Scope: every function takes `allowed`, the result of
threat_exposure.access.org_ids(user, PERM) - None for every customer, else
the set of customers the viewer holds the dashboard permission at. Every
count, chart, list and export is limited to it, so a technician scoped to
customers A and B sees A and B only.

Direction: risk scores are 0-100 and higher means more risk. Improvement
means the score went down. A customer without enough data has no score
("Insufficient data"), never 0, and is left out of the average.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta

from django.db.models import Count, F, OuterRef, Q, Subquery, Sum
from django.utils import timezone

from . import access, vocab
from .scoring import constants as C

PERM = 'threat_view_global_dashboard'
EXPORT_PERM = 'threat_export'
CHANGE_WINDOW_DAYS = 30
SIGNIFICANT_CHANGE = 10          # points; also any change of band
EXPIRING_DAYS = 30
TOP_N = 10

# The table's category columns (section 23 order).
CATEGORY_COLUMNS = (
    ('external', C.EXTERNAL_EXPOSURE, 'External risk'),
    ('internal', C.INTERNAL_NETWORK, 'Internal risk'),
    ('identity', C.IDENTITY, 'Identity risk'),
    ('endpoint', C.ENDPOINT, 'Endpoint risk'),
    ('remote', C.REMOTE_ACCESS, 'Remote access risk'),
)
BAND_ORDER = ('critical', 'high', 'elevated', 'moderate', 'low', 'minimal', C.BAND_INSUFFICIENT, 'not_scored')
BAND_LABELS = dict(vocab.BAND_LABELS, not_scored='Not scored yet')
BAND_TONE = {'minimal': 'active', 'low': 'active', 'moderate': 'info', 'elevated': 'warn', 'high': 'danger',
             'critical': 'danger', C.BAND_INSUFFICIENT: 'neutral', 'not_scored': 'neutral',
             C.BAND_NOT_APPLICABLE: 'neutral'}
UNVERIFIED_POSITIVE_STATES = (C.ENABLED_UNVERIFIED, C.PARTIALLY_IMPLEMENTED, 'monitoring_only', C.VERIFIED_EFFECTIVE,
                              'compensating_control')
GAP_STATES = (C.MISSING, C.MISCONFIGURED, C.FAILED)
RESULT_FIELDS = ('pk', 'organization_id', 'computed_at', 'final_score', 'engine_score', 'band', 'completeness',
                 'confidence', 'insufficient_data', 'provisional', 'model_version', 'config_revision',
                 'category_scores')


def allowed_orgs(user, perm=PERM):
    return access.org_ids(user, perm)


def _scoped(qs, allowed, field_name='organization'):
    return qs if allowed is None else qs.filter(**{f'{field_name}_id__in': allowed})


def customers_qs(allowed):
    from core.models import Organization
    qs = Organization.objects.filter(is_active=True)
    return qs if allowed is None else qs.filter(pk__in=allowed)


def _latest_results(allowed, **window):
    """The latest (or, with first=True, the earliest) ScoreResult per
    customer, optionally limited to a time window and to sufficient data, in
    one query without a list of ids."""
    from .models import ScoreResult
    first = window.pop('first', False)
    order = ('computed_at', 'pk') if first else ('-computed_at', '-pk')
    inner = ScoreResult.objects.filter(organization=OuterRef('organization'), **window).order_by(*order)
    qs = _scoped(ScoreResult.objects.filter(**window), allowed)
    return {r.organization_id: r for r in qs.filter(pk=Subquery(inner.values('pk')[:1])).only(*RESULT_FIELDS)}


@dataclass
class CustomerRow:
    org_id: int
    name: str
    industry: str = ''
    technician: str = ''
    result: object = None
    critical_findings: int = 0
    last_assessment: object = None
    change: int | None = None
    change_kind: str = ''            # posture / methodology
    previous_score: int | None = None
    previous_band: str = ''
    categories: list = field(default_factory=list)

    @property
    def scored(self):
        return self.result is not None and not self.result.insufficient_data

    @property
    def score(self):
        return self.result.final_score if self.scored else None

    @property
    def band(self):
        if self.result is None:
            return 'not_scored'
        return C.BAND_INSUFFICIENT if self.result.insufficient_data else (self.result.band or C.BAND_INSUFFICIENT)

    @property
    def band_label(self):
        return BAND_LABELS.get(self.band, self.band)

    @property
    def band_tone(self):
        return BAND_TONE.get(self.band, 'neutral')

    @property
    def completeness(self):
        return float(self.result.completeness) if self.result is not None and self.result.completeness is not None \
            else None

    @property
    def confidence(self):
        return float(self.result.confidence) if self.result is not None and self.result.confidence is not None \
            else None

    @property
    def direction(self):
        """improving (score went down) / deteriorating (went up) / steady / ''."""
        if self.change is None:
            return ''
        if self.change < 0:
            return 'improving'
        if self.change > 0:
            return 'deteriorating'
        return 'steady'

    def category_value(self, key):
        for k, _cat, _label, value, _band, _text in self.categories:
            if k == key:
                return value
        return None


def _category_cells(result, min_completeness):
    """[(column key, category, label, value or None, band, text)] - a value
    only when the overall score is sufficient, the category applies and its
    own completeness reaches the insufficient-data threshold."""
    cells = []
    scores = (result.category_scores or {}) if result is not None else {}
    for key, cat, label in CATEGORY_COLUMNS:
        node = scores.get(cat)
        value, band, text = None, C.BAND_INSUFFICIENT, 'Insufficient data'
        if result is None:
            band, text = 'not_scored', 'Not scored'
        elif node is not None and not node.get('applicable', True):
            band, text = C.BAND_NOT_APPLICABLE, 'Not applicable'
        elif (node is not None and not result.insufficient_data and node.get('residual') is not None
              and float(node.get('completeness') or 0) >= min_completeness):
            from .scoring.engine import round_score
            value = round_score(node['residual'])
            band = vocab.band_for(value)
            text = BAND_LABELS.get(band, band)
        cells.append((key, cat, label, value, band, text))
    return cells


def customer_rows(allowed, now=None):
    """One CustomerRow per customer in scope (fixed number of queries)."""
    from .models import Assessment, Finding
    now = now or timezone.now()
    cutoff = now - timedelta(days=CHANGE_WINDOW_DAYS)
    open_statuses = tuple(vocab.OPEN_FINDING_STATUSES)
    crit = (Finding.objects.filter(organization=OuterRef('pk'), severity=C.SEVERITY_CRITICAL,
                                   status__in=open_statuses)
            .order_by().values('organization').annotate(n=Count('pk')).values('n'))
    latest_assessment = Assessment.objects.filter(organization=OuterRef('pk')).order_by('-created_at', '-pk')
    orgs = (customers_qs(allowed)
            .annotate(industry=F('c360_profile__industry'), crit=Subquery(crit),
                      a_completed=Subquery(latest_assessment.values('completed_at')[:1]),
                      a_approved=Subquery(latest_assessment.values('approved_at')[:1]),
                      a_created=Subquery(latest_assessment.values('created_at')[:1]),
                      lead_user=Subquery(latest_assessment.values('lead_technician__username')[:1]),
                      lead_first=Subquery(latest_assessment.values('lead_technician__first_name')[:1]),
                      lead_last=Subquery(latest_assessment.values('lead_technician__last_name')[:1]),
                      am_user=F('c360_profile__account_manager__username'),
                      am_first=F('c360_profile__account_manager__first_name'),
                      am_last=F('c360_profile__account_manager__last_name'))
            .values('pk', 'name', 'industry', 'crit', 'a_completed', 'a_approved', 'a_created', 'lead_user',
                    'lead_first', 'lead_last', 'am_user', 'am_first', 'am_last')
            .order_by('name'))
    latest = _latest_results(allowed)
    before = _latest_results(allowed, computed_at__lte=cutoff, insufficient_data=False)
    in_window = _latest_results(allowed, computed_at__gt=cutoff, insufficient_data=False, first=True)
    min_completeness = float(access.module_settings().insufficient_completeness)
    rows = []
    for o in orgs:
        res = latest.get(o['pk'])
        if o['lead_user']:
            tech = (f"{o['lead_first'] or ''} {o['lead_last'] or ''}".strip() or o['lead_user'])
        elif o['am_user']:
            tech = (f"{o['am_first'] or ''} {o['am_last'] or ''}".strip() or o['am_user'])
        else:
            tech = ''
        row = CustomerRow(org_id=o['pk'], name=o['name'], industry=o['industry'] or '', technician=tech,
                          result=res, critical_findings=o['crit'] or 0,
                          last_assessment=o['a_approved'] or o['a_completed'] or o['a_created'],
                          categories=_category_cells(res, min_completeness))
        base = before.get(o['pk'])
        if base is None:
            cand = in_window.get(o['pk'])
            if cand is not None and res is not None and cand.pk != res.pk:
                base = cand
        if row.scored and base is not None and base.final_score is not None:
            row.change = int(res.final_score) - int(base.final_score)
            row.previous_score = base.final_score
            row.previous_band = base.band
            row.change_kind = ('methodology' if (base.model_version != res.model_version
                                                 or base.config_revision != res.config_revision) else 'posture')
        rows.append(row)
    return rows


# --- table filters and sorting -------------------------------------------------------

SORT_KEYS = {
    'name': lambda r: r.name.lower(),
    'industry': lambda r: (r.industry or '').lower() or None,
    'overall': lambda r: r.score,
    'critical': lambda r: r.critical_findings,
    'completeness': lambda r: r.completeness,
    'confidence': lambda r: r.confidence,
    'change': lambda r: r.change,
    'last': lambda r: r.last_assessment,
    'tech': lambda r: (r.technician or '').lower() or None,
}
for _key, _cat, _label in CATEGORY_COLUMNS:
    SORT_KEYS[_key] = (lambda k: (lambda r: r.category_value(k)))(_key)
DEFAULT_SORT = '-overall'


def sort_rows(rows, sort):
    sort = sort or DEFAULT_SORT
    key = sort.lstrip('-')
    if key not in SORT_KEYS:
        sort, key = DEFAULT_SORT, DEFAULT_SORT.lstrip('-')
    desc = sort.startswith('-')
    fn = SORT_KEYS[key]
    present = [r for r in rows if fn(r) is not None]
    missing = [r for r in rows if fn(r) is None]
    present.sort(key=lambda r: (fn(r), r.name.lower()), reverse=desc)
    missing.sort(key=lambda r: r.name.lower())
    return present + missing, ('-' if desc else '') + key   # empty values always last


def filter_rows(rows, params, matched_ids=None):
    q = (params.get('q') or '').strip().lower()
    band = params.get('band') or ''
    industry = (params.get('industry') or '').strip().lower()
    tech = (params.get('tech') or '').strip().lower()
    assessed = params.get('assessed') or ''
    direction = params.get('change') or ''
    out = []
    for r in rows:
        if matched_ids is not None and r.org_id not in matched_ids:
            continue
        if q and q not in r.name.lower():
            continue
        if band and r.band != band:
            continue
        if industry and r.industry.lower() != industry:
            continue
        if tech and tech not in r.technician.lower():
            continue
        if assessed == 'yes' and not r.scored or assessed == 'no' and r.scored:
            continue
        if direction and r.direction != direction:
            continue
        out.append(r)
    return out


# --- widgets ----------------------------------------------------------------------------

def _assessment_currency(allowed, now):
    """(current customer ids, stale customer ids): the latest approved
    assessment of each customer is current while it has not expired, its
    review date has not passed and it is younger than the reassessment
    interval; one that no longer is, is stale."""
    from .models import Assessment
    interval = access.module_settings().reassessment_interval_days
    today = now.date()
    inner = Assessment.objects.filter(organization=OuterRef('organization'), status='approved').order_by(
        '-approved_at', '-completed_at', '-created_at', '-pk')
    rows = (_scoped(Assessment.objects.filter(status='approved'), allowed)
            .filter(pk=Subquery(inner.values('pk')[:1]))
            .values('organization_id', 'approved_at', 'completed_at', 'created_at', 'expires_on', 'next_review_on'))
    current, stale = set(), set()
    for a in rows:
        when = a['approved_at'] or a['completed_at'] or a['created_at']
        expired = ((a['expires_on'] is not None and a['expires_on'] < today)
                   or (a['next_review_on'] is not None and a['next_review_on'] < today)
                   or (when is not None and (now - when).days > interval))
        (stale if expired else current).add(a['organization_id'])
    return current, stale


def _count_with_customers(qs):
    agg = qs.aggregate(n=Count('pk'), customers=Count('organization', distinct=True))
    return {'count': agg['n'] or 0, 'customers': agg['customers'] or 0}


def integration_failures(allowed, now):
    """Stale or disconnected integration data: rows whose source is
    disconnected and integration observations past their freshness (only
    the newest of each chain). Returns totals and per-source counts."""
    from .models import (ControlAssessment, EndpointProtectionState, Observation, RemoteToolDetection,
                         SecureScoreRecord)
    sources = (
        ('Control answers from a disconnected source', ControlAssessment.objects.filter(source_connected=False)),
        ('Endpoint protection from a disconnected source',
         EndpointProtectionState.objects.filter(source_connected=False)),
        ('Remote tool detections with stale RMM data', RemoteToolDetection.objects.filter(source_connected=False)),
        ('Secure Score from a disconnected tenant', SecureScoreRecord.objects.filter(source_connected=False)),
        ('Integration observations past their freshness',
         Observation.objects.filter(source='integration', superseded_by__isnull=True, fresh_until__lt=now)),
    )
    customers, total, parts = set(), 0, []
    for label, qs in sources:
        per_org = list(_scoped(qs, allowed).order_by().values('organization_id').annotate(n=Count('pk')))
        n = sum(r['n'] for r in per_org)
        customers.update(r['organization_id'] for r in per_org)
        total += n
        parts.append({'label': label, 'count': n, 'customers': len(per_org)})
    return {'count': total, 'customers': len(customers), 'parts': parts}


def dashboard_data(allowed, now=None, rows=None):
    """Every section 23 widget for the viewer's scope."""
    from .models import ControlAssessment, ExternalService, Finding, RiskException
    now = now or timezone.now()
    today = now.date()
    rows = customer_rows(allowed, now) if rows is None else rows
    total = len(rows)
    scored = [r for r in rows if r.scored]
    current, stale = _assessment_currency(allowed, now)
    in_scope = {r.org_id for r in rows}
    current &= in_scope
    stale &= in_scope

    open_statuses = tuple(vocab.OPEN_FINDING_STATUSES)
    findings = _scoped(Finding.objects.filter(status__in=open_statuses), allowed).aggregate(
        critical=Count('pk', filter=Q(severity=C.SEVERITY_CRITICAL)),
        critical_customers=Count('organization', distinct=True, filter=Q(severity=C.SEVERITY_CRITICAL)),
        overdue=Count('pk', filter=Q(target_date__lt=today)),
        overdue_customers=Count('organization', distinct=True, filter=Q(target_date__lt=today)))
    expiring = _count_with_customers(_scoped(RiskException.objects.filter(
        revoked_at__isnull=True, decision__in=('accepted_risk', 'temporary_exception'),
        expires_on__lte=today + timedelta(days=EXPIRING_DAYS)), allowed))
    unverified = _count_with_customers(_scoped(ControlAssessment.objects.filter(
        Q(state=C.ENABLED_UNVERIFIED)
        | Q(provenance__in=tuple(C.UNCONFIRMED_PROVENANCES), state__in=UNVERIFIED_POSITIVE_STATES)), allowed))

    distribution = []
    for band in BAND_ORDER:
        n = sum(1 for r in rows if r.band == band)
        distribution.append({'band': band, 'label': BAND_LABELS.get(band, band), 'tone': BAND_TONE.get(band),
                             'count': n, 'pct': round(100.0 * n / total) if total else 0})

    gaps = list(_scoped(ControlAssessment.objects.filter(state__in=GAP_STATES), allowed).order_by()
                .values('control__key', 'control__title', 'control__category')
                .annotate(customers=Count('organization', distinct=True), rows=Count('pk'))
                .order_by('-customers', '-rows', 'control__title')[:TOP_N])
    for g in gaps:
        g['category_label'] = vocab.CATEGORY_LABELS.get(g['control__category'], g['control__category'])

    apps = list(_scoped(ExternalService.objects.filter(is_archived=False, risk_score__isnull=False), allowed)
                .select_related('organization').order_by('-risk_score', 'name')[:TOP_N])
    app_rows = [{'svc': s, 'band': vocab.band_for(s.risk_score), 'band_label': BAND_LABELS[vocab.band_for(s.risk_score)],
                 'tone': BAND_TONE.get(vocab.band_for(s.risk_score), 'neutral')} for s in apps]

    locations = list(_scoped(ControlAssessment.objects.filter(scope_kind='location', state__in=GAP_STATES,
                                                              location__isnull=False), allowed).order_by()
                     .values('location_id', 'location__name', 'organization_id', 'organization__name')
                     .annotate(weight=Sum('control__weight'), gaps=Count('pk'))
                     .order_by('-weight', '-gaps', 'location__name')[:TOP_N])

    changes = [r for r in rows if r.change is not None
               and (abs(r.change) >= SIGNIFICANT_CHANGE or (r.previous_band and r.previous_band != r.band))]
    changes.sort(key=lambda r: (-abs(r.change), r.name.lower()))

    posture = [r for r in rows if r.change is not None and r.change_kind == 'posture']
    avg = round(sum(r.score for r in scored) / len(scored)) if scored else None
    return {
        'total': total,
        'assessed': len(scored),
        'not_current': total - len(current),
        'current': len(current),
        'stale': len(stale),
        'average': avg,
        'average_band': vocab.band_for(avg) if avg is not None else C.BAND_INSUFFICIENT,
        'average_band_label': BAND_LABELS.get(vocab.band_for(avg), '') if avg is not None else 'Insufficient data',
        'average_n': len(scored),
        'critical_customers': sum(1 for r in scored if r.band == 'critical'),
        'high_customers': sum(1 for r in scored if r.band == 'high'),
        'improving': sum(1 for r in posture if r.change < 0),
        'deteriorating': sum(1 for r in posture if r.change > 0),
        'methodology_changes': sum(1 for r in rows if r.change and r.change_kind == 'methodology'),
        'findings': findings,
        'expiring': expiring,
        'unverified': unverified,
        'integration': integration_failures(allowed, now),
        'distribution': distribution,
        'gaps': gaps,
        'apps': app_rows,
        'locations': locations,
        'changes': changes[:TOP_N],
        'window_days': CHANGE_WINDOW_DAYS,
        'significant': SIGNIFICANT_CHANGE,
        'expiring_days': EXPIRING_DAYS,
    }
