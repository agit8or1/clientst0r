"""Customer-facing and technical reports (118.23, spec section 22).

`build()` turns STORED rows into the frozen content of a ThreatReport: the
latest ScoreResult and its "Why this score?" breakdown (through
threat_exposure.overview, the same numbers the Executive overview shows),
earlier results, findings, the foundation fields of RiskException, snapshot
comparisons (118.18) and the business profile. It never runs the scoring
engine for the score itself and never calls an AI: an AI narrative is an
AIDraft (118.26) a staff member chose, copied in and labelled "AI-drafted".

Direction rule: 0-100, higher means more risk. A falling score is shown as an
improvement. An empty or insufficient result is "Insufficient data", never 0.

Audiences:
* customer - the final score only: no engine score, no AI adjustment line, no
  addresses, ports, host names, scopes, evidence, internal notes or
  technician detail. Findings are written in business language (what we
  found, why it matters, what protects you, what we recommend, what it costs,
  how it affects your risk).
* internal - the technical report: adds the engine score and adjustment,
  control-level detail, evidence and integration sources, verification
  history and technician responsibilities. Sensitive infrastructure detail
  (public addresses, ports, host names, rule notes) only when the generating
  user holds threat_view_sensitive.

Optional section providers (scenarios 118.20, remediation roadmap and
projected risk 118.21): those items register a callable with
`register_provider(key, fn)`; `fn(org, *, audience)` returns None (no stored
data) or {'intro': str, 'paragraphs': [str], 'header': [str], 'rows': [[cell]]}.
Without one the section shows "Not available", so they fill in later without
changes here. Nothing from those modules is imported.

Content shape (JSON): {'meta': {...}, 'sections': [section, ...], 'ai': {...} | None}
section: {'key', 'title', 'intro', 'paragraphs', 'kv': [[label, cell]], 'bars': [bar],
          'tables': [{'heading', 'header', 'rows'}], 'empty', 'not_available', 'sensitive'}
cell: str | {'t': text, 'band': css} | {'t': text, 'dir': improved|deteriorated|unchanged}
"""
from __future__ import annotations

from datetime import date, timedelta

from django.utils import timezone

from . import access, overview, vocab
from .scoring import constants as C

CUSTOMER = 'customer'
INTERNAL = 'internal'

# --- sections ----------------------------------------------------------------------------------

SECTIONS = {
    'cover': 'Summary',
    'profile': 'Business and technology exposure summary',
    'external': 'External application exposure',
    'internal': 'Internal protection coverage',
    'identity': 'Identity and MFA coverage',
    'endpoint': 'Endpoint and server protection',
    'email_cloud': 'Email and cloud protection',
    'data_backup': 'Data protection and backup readiness',
    'other_categories': 'Monitoring, physical, third-party and human risk',
    'scenarios': 'Threat likelihood and impact matrix',
    'trend': 'Risk trend and change during the period',
    'improvements': 'Improvements completed during the reporting period',
    'outstanding': 'Outstanding recommendations',
    'roadmap': 'Proposed remediation roadmap',
    'costs': 'Estimated implementation costs',
    'projected': 'Projected risk reduction',
    'decisions': 'Customer decisions and accepted risks',
    'next_review': 'Next assessment and review date',
    'category_detail': 'Category detail',
    # internal (technical) sections
    'score_detail': 'Score detail and methodology',
    'overrides': 'Critical conditions',
    'controls': 'Control status',
    'findings_detail': 'Findings with evidence',
    'external_detail': 'External services: technical detail',
    'evidence_sources': 'Evidence and integration sources',
    'verification': 'Verification history',
    'responsibilities': 'Technician responsibilities',
    # 119.28 threat intelligence sections (providers in workflows/reports.py)
    'intel_summary': 'Threat intelligence summary',
    'intel_kev': 'Known exploited vulnerabilities',
    'intel_exposure': 'Internet-facing exposure to current threats',
    'intel_patches': 'Outstanding critical updates',
    'intel_campaigns': 'Remediation campaigns',
    'intel_aging': 'Vulnerability ageing and SLA performance',
    'intel_history': 'Historical exposure and risk improvement',
    'intel_vendor': 'Vendor risk',
    'intel_coverage': 'Inventory completeness, integration coverage and documentation gaps',
    'it_roadmap': 'IT roadmap and budget',  # 116.43 (provider in reports/it_roadmap_section.py)
}
INTEL_SECTIONS = ('intel_summary', 'intel_kev', 'intel_exposure', 'intel_patches', 'intel_campaigns', 'intel_aging',
                  'intel_history', 'intel_vendor', 'intel_coverage')  # 119.28
INTERNAL_ONLY_SECTIONS = frozenset({'score_detail', 'overrides', 'controls', 'findings_detail', 'external_detail',
                                    'evidence_sources', 'verification', 'responsibilities'})
SECTION_CATEGORIES = {
    'internal': ('internal_network', 'remote_access'),
    'identity': ('identity',),
    'endpoint': ('endpoint',),
    'email_cloud': ('email', 'cloud_saas'),
    'data_backup': ('data_protection', 'backup'),
    'other_categories': ('monitoring', 'physical', 'third_party', 'human'),
}

EXECUTIVE_SECTIONS = ('cover', 'profile', 'external', 'internal', 'identity', 'endpoint', 'email_cloud',
                      'data_backup', 'scenarios', 'improvements', 'outstanding', 'roadmap', 'costs', 'projected',
                      'decisions', 'next_review')

# key: (label, audiences, default sections, optional sections, AI draft kinds)
REPORT_TYPES = {
    'executive': ('Security & Risk Assessment (executive summary)', (CUSTOMER, INTERNAL), EXECUTIVE_SECTIONS,
                  ('other_categories', 'trend', 'score_detail', 'overrides'), ('executive_summary', 'explanation')),
    'technical': ('Technical assessment', (INTERNAL,),
                  ('cover', 'score_detail', 'overrides', 'controls', 'findings_detail', 'external_detail',
                   'evidence_sources', 'verification', 'responsibilities', 'decisions', 'next_review'),
                  ('profile', 'trend', 'improvements', 'outstanding', 'costs'),
                  ('technician_recommendations', 'evidence_summary', 'documentation_gaps')),
    'findings': ('Findings and remediation', (CUSTOMER, INTERNAL),
                 ('cover', 'outstanding', 'improvements', 'roadmap', 'costs', 'projected'),
                 ('decisions', 'findings_detail'),
                 ('remediation_plan', 'customer_recommendations', 'finding_priorities')),
    'external': ('External exposure', (CUSTOMER, INTERNAL), ('cover', 'external'), ('external_detail',),
                 ('explanation',)),
    'acceptance': ('Risk acceptance register', (CUSTOMER, INTERNAL), ('cover', 'decisions'), (), ()),
    'qbr': ('Quarterly business review: security and risk', (CUSTOMER, INTERNAL),
            ('cover', 'trend', 'improvements', 'outstanding', 'roadmap', 'projected', 'decisions', 'next_review'),
            ('profile', 'costs', 'score_detail'), ('qbr_narrative', 'score_change')),
    'category': ('Category detail', (CUSTOMER, INTERNAL), ('cover', 'category_detail'), ('controls',),
                 ('explanation',)),
    # 119.28: threat intelligence report (customer-facing needs "Customer-facing intelligence reports").
    'intel': ('Threat intelligence', (CUSTOMER, INTERNAL), ('cover',) + INTEL_SECTIONS, ('outstanding',), ()),
}
# 119.28: the QBR can include the intelligence sections.
REPORT_TYPES['qbr'] = REPORT_TYPES['qbr'][:3] + (
    REPORT_TYPES['qbr'][3] + ('intel_summary', 'intel_campaigns', 'intel_history',
                              'it_roadmap'),) + REPORT_TYPES['qbr'][4:]  # 116.43 IT roadmap and budget
TYPE_CHOICES = tuple((k, v[0]) for k, v in REPORT_TYPES.items())

PROVIDERS = {}
OPTIONAL_SECTIONS = {
    'scenarios': ('118.20', 'Threat scenarios with likelihood and impact are not available yet.'),
    'roadmap': ('118.21', 'A proposed remediation roadmap is not available yet. The outstanding recommendations '
                          'list what to do next.'),
    'projected': ('118.21', 'A projected risk reduction is not available yet.'),
    **{k: ('119.28', 'Threat intelligence data is not available (the module area is off or nothing is recorded).')
       for k in INTEL_SECTIONS},
    'it_roadmap': ('116.43', 'No initiative is on the customer\'s IT roadmap yet.'),
}

LIST_LIMIT = 25
DEFAULT_PERIOD_DAYS = 90

# Light-theme fills of the color.risk.<band> tokens (docs/ux/design-tokens.json; a test keeps them in step)
# for print and PDF, where the page has no theme.
BAND_PRINT_COLORS = {
    'minimal': ('#15803D', '#FFFFFF'), 'low': ('#609C0C', '#0B1220'), 'moderate': ('#C08A04', '#0B1220'),
    'elevated': ('#EA580C', '#0B1220'), 'high': ('#DC2626', '#FFFFFF'), 'critical': ('#7F1D1D', '#FFFFFF'),
    'unknown': ('#64748B', '#FFFFFF'), 'na': ('#CBD5E1', '#172033'),
}


def register_provider(key, fn):
    """118.20 / 118.21 hook: `fn(org, *, audience)` -> dict or None."""
    if key not in OPTIONAL_SECTIONS:
        raise ValueError(f'unknown optional report section {key!r}')
    PROVIDERS[key] = fn


def type_label(key):
    return REPORT_TYPES.get(key, (key,))[0]


def allowed_sections(report_type, audience):
    """Every section a report of this type and audience may include, in order."""
    _l, _a, default, optional, _k = REPORT_TYPES[report_type]
    out = [s for s in default + tuple(optional) if audience == INTERNAL or s not in INTERNAL_ONLY_SECTIONS]
    return list(dict.fromkeys(out))


def default_sections(report_type, audience):
    _l, _a, default, _o, _k = REPORT_TYPES[report_type]
    return [s for s in default if audience == INTERNAL or s not in INTERNAL_ONLY_SECTIONS]


def ai_kinds(report_type):
    return REPORT_TYPES[report_type][4]


def default_period(today=None, days=DEFAULT_PERIOD_DAYS):
    today = today or timezone.localdate()
    return today - timedelta(days=days), today


# --- cells -------------------------------------------------------------------------------------

def _band_cell(key, score=None):
    b = overview.band_info(key)
    text = b['label'] if score is None else f'{score} · {b["label"]}'
    return {'t': text, 'band': b['css']}


def _dir_cell(delta):
    return {'t': overview.change_text(delta), 'dir': overview.direction(delta) or 'unchanged'} \
        if delta is not None else '—'


def _d(value):
    if value is None or value == '':
        return '—'
    if hasattr(value, 'date') and callable(value.date):
        value = timezone.localtime(value).date() if timezone.is_aware(value) else value.date()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _pct(value):
    return '—' if value is None else f'{float(value):.0f}%'


def _money(value):
    return '—' if value is None else f'{float(value):,.2f}'


def _yes_no(value):
    return 'Unknown' if value is None else ('Yes' if value else 'No')


def _section(key, title=None, **kw):
    out = {'key': key, 'title': title or SECTIONS.get(key, key), 'intro': '', 'paragraphs': [], 'kv': [],
           'bars': [], 'tables': [], 'empty': '', 'not_available': False, 'sensitive': False}
    out.update(kw)
    return out


# --- the context -------------------------------------------------------------------------------

class _Ctx:
    """Everything the section builders share, read once."""

    def __init__(self, org, audience, period_start, period_end, user, now):
        from .models import ScoreResult
        self.org = org
        self.audience = audience
        self.staff = audience == INTERNAL
        self.period_start = period_start
        self.period_end = period_end
        self.now = now
        self.user = user
        self.d = overview.dashboard(org, staff=self.staff, now=now)
        self.result = self.d.get('result')
        self.breakdown = (self.result.breakdown or {}) if self.result else {}
        self.scored = self.d.get('state') in ('scored', 'provisional')
        tz = timezone.get_current_timezone()
        from datetime import datetime, time
        self.start_at = timezone.make_aware(datetime.combine(period_start, time.min), tz)
        self.end_at = timezone.make_aware(datetime.combine(period_end, time.max), tz)
        self.baseline = (ScoreResult.objects.filter(organization=org, computed_at__lte=self.start_at,
                                                    insufficient_data=False, final_score__isnull=False)
                         .order_by('-computed_at', '-pk')
                         .only('pk', 'computed_at', 'final_score', 'engine_score', 'band', 'config_revision',
                               'model_version').first())
        self.sensitive = bool(self.staff and user is not None
                              and access.has_perm(user, org, 'threat_view_sensitive'))
        cost_switch = access.feature_enabled('cost_recommendations_enabled')
        self.costs = bool(cost_switch and user is not None and access.has_perm(user, org, 'threat_view_costs'))
        self._findings = None

    @property
    def score(self):
        return self.d.get('score') if self.scored else None

    def findings(self):
        if self._findings is None:
            from .models import Finding
            self._findings = list(Finding.objects.filter(organization=self.org)
                                  .select_related('responsible_technician', 'ticket', 'project', 'quote')
                                  .order_by('pk'))
        return self._findings

    def open_findings(self):
        order = {s: i for i, s in enumerate(overview.SEVERITY_ORDER)}
        rows = [f for f in self.findings() if f.status in vocab.OPEN_FINDING_STATUSES]
        return sorted(rows, key=lambda f: (order.get(f.severity, 9), -(float(f.risk_contribution or 0)), f.pk))

    def period_change(self):
        if self.baseline is None or self.score is None:
            return None
        return self.score - self.baseline.final_score

    def category(self, key):
        return next((c for c in self.d.get('categories') or () if c['key'] == key), None)

    def raw_category(self, key):
        return next((c for c in self.breakdown.get('categories') or () if c.get('category') == key), None)


# --- section builders --------------------------------------------------------------------------

def _score_kv(ctx):
    d = ctx.d
    kv = []
    if d.get('state') == 'none':
        kv.append(['Overall risk score', {'t': 'Not assessed yet', 'band': 'unknown'}])
    elif not ctx.scored:
        kv.append(['Overall risk score', {'t': 'Insufficient data', 'band': 'unknown'}])
    else:
        kv.append(['Overall risk score', _band_cell(ctx.result.band, ctx.score)])
        kv.append(['Risk classification', d['band']['label'] + (' (provisional)' if d.get('state') == 'provisional'
                                                                 else '')])
    if ctx.staff and ctx.scored:
        kv.append(['Engine score', str(d.get('engine_score')) if d.get('engine_score') is not None else '—'])
        adj = d.get('adjustment')
        kv.append(['AI score adjustment (OPTIONAL AI)',
                   f'{adj["points"]:+.0f} points' if adj else 'None applied'])
    if ctx.baseline is not None:
        kv.append([f'Previous risk score ({_d(ctx.baseline.computed_at)})',
                   _band_cell(ctx.baseline.band, ctx.baseline.final_score)])
        kv.append(['Change during the period', _dir_cell(ctx.period_change())])
        if ctx.result is not None and (ctx.baseline.config_revision != ctx.result.config_revision
                                       or ctx.baseline.model_version != ctx.result.model_version):
            kv.append(['Note', 'The scoring method changed during the period; part of the change comes from the '
                               'method, not from security posture.'])
    else:
        kv.append(['Previous risk score', 'No earlier score'])
    kv.append(['Assessment completeness', _pct(d.get('completeness'))])
    kv.append(['Evidence confidence', _pct(d.get('confidence'))])
    return kv


def _last_verified(org):
    from django.db.models import Max

    from .models import ControlAssessment
    return ControlAssessment.objects.filter(organization=org).aggregate(m=Max('last_verified_at'))['m']


def _category_bars(ctx, keys=None):
    bars = []
    for c in ctx.d.get('categories') or ():
        if keys is not None and c['key'] not in keys:
            continue
        value = c['residual'] if (c['applicable'] and c['residual'] is not None) else None
        bars.append({'label': c['label'], 'value': None if value is None else round(float(value)),
                     'band': c['band']['css'], 'band_label': c['band']['label']})
    return bars


def _top_risks(ctx, n=5):
    rows = []
    for f in ctx.open_findings()[:n]:
        rows.append([{'t': dict(vocab.SEVERITIES).get(f.severity, f.severity), 'band': overview.SEVERITY_CSS.get(
            f.severity, 'unknown')}, f.title, f.business_impact or '—'])
    if len(rows) < n:
        cats = sorted([c for c in ctx.d.get('categories') or () if c['applicable'] and c['residual'] is not None],
                      key=lambda c: -c['residual'])
        for c in cats[:n - len(rows)]:
            rows.append([_band_cell(c['band']['key'], round(c['residual'])), c['label'],
                         'Highest-risk area of the assessment.'])
    return rows


def sec_cover(ctx, report_type, category=None):
    s = _section('cover')
    s['kv'] = _score_kv(ctx)
    if report_type in ('executive', 'qbr', 'technical'):
        prof = _profile_summary(ctx)
        if prof:
            s['kv'].append(['Business profile', prof])
    s['kv'].append(['Last verification', _d(_last_verified(ctx.org))])
    if ctx.d.get('state') == 'none':
        s['empty'] = 'No assessment has been scored for this customer yet. The report shows what is recorded.'
        return s
    if not ctx.scored:
        s['paragraphs'].append('There is not enough information yet for a reliable score. Unknown answers are '
                               'neither counted as secure nor as failures.')
    if report_type in ('executive', 'qbr', 'technical', 'category'):
        keys = (category,) if (report_type == 'category' and category) else None
        s['bars'] = _category_bars(ctx, keys)
    if report_type in ('executive', 'qbr', 'technical'):
        t = _trend_rows(ctx)
        if t:
            s['tables'].append({'heading': 'Historical risk trend (monthly)', 'header': ['Month', 'Risk score'],
                                'rows': t})
        crit = [f for f in ctx.open_findings() if f.severity == 'critical']
        s['tables'].append({'heading': 'Critical findings', 'header': ['Finding', 'Why it matters'],
                            'rows': [[f.title, f.business_impact or '—'] for f in crit[:LIST_LIMIT]],
                            'empty': 'No open critical findings.'})
        s['tables'].append({'heading': 'Top five business risks', 'header': ['Level', 'Risk', 'Why it matters'],
                            'rows': _top_risks(ctx)})
        s['tables'].append({'heading': 'Top five recommended improvements',
                            'header': ['Improvement', 'Area', 'Estimated risk reduction'],
                            'rows': [[r['title'], r['category_label'], f'about {r["reduction"]:.0f} points']
                                     for r in overview.top_contributors(ctx.org, ctx.breakdown, 5)]})
    return s


def _profile_summary(ctx):
    from customer360.models import CustomerProfile

    from .models import BusinessProfile
    parts = []
    cp = CustomerProfile.objects.filter(organization=ctx.org).only('industry', 'business_type',
                                                                   'employee_count').first()
    if cp is not None:
        if cp.industry:
            parts.append(cp.industry)
        if cp.business_type:
            parts.append(cp.get_business_type_display())
        if cp.employee_count:
            parts.append(f'{cp.employee_count} employees')
    bp = BusinessProfile.objects.filter(organization=ctx.org).first()
    if bp is not None and bp.revenue_dependency and bp.revenue_dependency != 'unknown':
        parts.append(f'technology dependency: {bp.get_revenue_dependency_display().lower()}')
    return ', '.join(parts)


def _trend_rows(ctx):
    t = ctx.d.get('trend') or {}
    months = {}
    for p in t.get('points') or ():
        months[p['day'].strftime('%Y-%m')] = p
    rows = []
    for key in sorted(months)[-12:]:
        p = months[key]
        if p.get('score') is None:
            rows.append([key, {'t': 'Insufficient data', 'band': 'unknown'}])
        else:
            rows.append([key, _band_cell(p['band']['key'], p['score'])])
    return rows


def sec_profile(ctx):
    from customer360.models import CustomerProfile

    from .models import BusinessProfile, DataClassificationRecord, ExternalService
    s = _section('profile')
    cp = CustomerProfile.objects.filter(organization=ctx.org).first()
    bp = BusinessProfile.objects.filter(organization=ctx.org).first()
    kv = [['Industry', (cp.industry if cp and cp.industry else '—')],
          ['Employees', str(cp.employee_count) if cp and cp.employee_count else '—']]
    if bp is not None:
        kv += [['Remote employees', _d(bp.remote_employee_count)],
               ['Dependency on technology for revenue', bp.get_revenue_dependency_display()],
               ['Maximum tolerable downtime', f'{bp.max_tolerable_downtime_hours} hours'
                if bp.max_tolerable_downtime_hours is not None else '—'],
               ['Cyber insurance', _yes_no(bp.has_cyber_insurance)],
               ['Regulatory requirements', ', '.join(str(r) for r in (bp.regulatory_requirements or [])) or '—']]
        if ctx.staff:
            kv.append(['Operating hours', bp.operating_hours or '—'])
    classes = list(DataClassificationRecord.objects.filter(organization=ctx.org, present=True)
                   .values_list('classification', flat=True))
    labels = dict(vocab.DATA_CLASSIFICATIONS)
    kv.append(['Sensitive data held', ', '.join(labels.get(c, c) for c in classes) or 'None recorded'])
    services = ExternalService.objects.filter(organization=ctx.org, is_archived=False)
    kv.append(['Internet-facing applications', str(services.filter(exposure=C.EXPOSURE_INTERNET_FACING).count())])
    s['kv'] = kv
    if cp is None and bp is None and not classes:
        s['empty'] = 'No business profile is recorded yet.'
    return s


def _purpose_label(svc):
    return dict(vocab.PUBLIC_ACCESS_PURPOSES).get(svc.public_access_purpose, 'Purpose not documented')


def sec_external(ctx):
    from .models import ExternalService
    s = _section('external')
    rows = list(ExternalService.objects.filter(organization=ctx.org, is_archived=False)
                .order_by('-risk_score', 'name')[:200])
    if not rows:
        s['empty'] = 'No external applications are recorded.'
        return s
    facing = [r for r in rows if r.exposure == C.EXPOSURE_INTERNET_FACING]
    unrestricted = [r for r in facing if not r.permitted_countries and r.public_access_purpose
                    and r.public_access_purpose != C.PURPOSE_WORLDWIDE_PUBLIC]
    s['paragraphs'].append(f'{len(facing)} business application{"s" if len(facing) != 1 else ""} '
                           f'{"are" if len(facing) != 1 else "is"} reachable from the internet.')
    if unrestricted:
        s['paragraphs'].append(f'{len(unrestricted)} of them {"are" if len(unrestricted) != 1 else "is"} meant for a '
                               'limited audience but has no documented geographic restriction. Restricting access to '
                               'approved regions would reduce unnecessary exposure.')
    table = []
    for r in rows[:LIST_LIMIT * 2]:
        score = {'t': 'Not scored', 'band': 'unknown'} if r.risk_score is None else \
            _band_cell(vocab.band_for(r.risk_score), r.risk_score)
        table.append([r.name, r.get_app_type_display(), r.get_exposure_display(), _purpose_label(r), score])
    s['tables'].append({'heading': 'Applications', 'header': ['Application', 'Type', 'Reachable from',
                                                                'Intended audience', 'Risk'], 'rows': table})
    return s


def _category_block(ctx, key, s):
    c = ctx.category(key)
    raw = ctx.raw_category(key) or {}
    label = vocab.CATEGORY_LABELS.get(key, key)
    if c is None:
        s['tables'].append({'heading': label, 'header': [], 'rows': [], 'empty': 'Not assessed yet.'})
        return
    if not c['applicable']:
        s['paragraphs'].append(f'{label}: not applicable ({c["na_justification"] or "justified"}).')
        return
    kv = [[label, _band_cell(c['band']['key'], None if c['residual'] is None else round(c['residual']))],
          ['Completeness', _pct(c['completeness'])]]
    if c['delta'] is not None:
        kv.append(['Change since the previous result', _dir_cell(c['delta'])])
    rows = []
    effective = raw.get('effective_safeguards') or []
    missing = raw.get('missing_safeguards') or []
    unknown = raw.get('unknown_controls') or []
    if effective:
        rows.append(['What is currently protecting you', ', '.join(effective[:12])])
    if missing:
        rows.append(['Missing or failed safeguards', ', '.join(missing[:12])])
    if unknown:
        rows.append(['Not yet known', f'{len(unknown)} item{"s" if len(unknown) != 1 else ""} still to be confirmed'])
    s['kv'] += kv
    s['tables'].append({'heading': label, 'header': [], 'rows': rows,
                        'empty': 'No safeguards are recorded for this area yet.'})


def sec_categories(ctx, key):
    s = _section(key)
    for cat in SECTION_CATEGORIES[key]:
        _category_block(ctx, cat, s)
    if ctx.d.get('state') == 'none':
        s['empty'] = 'Not assessed yet.'
    return s


def sec_category_detail(ctx, category):
    label = vocab.CATEGORY_LABELS.get(category, category or '')
    s = _section('category_detail', f'Category detail: {label}')
    if not category:
        s['empty'] = 'No category was chosen.'
        return s
    _category_block(ctx, category, s)
    recs = [r for r in overview.top_contributors(ctx.org, ctx.breakdown, 50) if r['category'] == category]
    if recs:
        s['tables'].append({'heading': 'Recommended improvements', 'header': ['Improvement', 'Risk reduction'],
                            'rows': [[r['title'], f'about {r["reduction"]:.0f} points'] for r in recs[:10]]})
    return s


def _optional(ctx, key):
    s = _section(key)
    fn = PROVIDERS.get(key)
    data = None
    if fn is not None:
        try:
            data = fn(ctx.org, audience=ctx.audience)
        except Exception:  # noqa: BLE001 - a later item's provider never breaks a report
            import logging
            logging.getLogger(__name__).exception('report section provider %s failed', key)
            data = None
    if not data:
        s['not_available'] = True
        s['empty'] = 'Not available. ' + OPTIONAL_SECTIONS[key][1]
        return s
    s['intro'] = str(data.get('intro') or '')
    s['paragraphs'] = [str(p) for p in data.get('paragraphs') or ()]
    if data.get('rows'):
        s['tables'].append({'heading': '', 'header': [str(h) for h in data.get('header') or ()],
                            'rows': data['rows']})
    # 119.28: providers may add key figures and further tables.
    s['kv'] = [[str(k), v] for k, v in data.get('kv') or ()]
    for tbl in data.get('tables') or ():
        if tbl.get('rows'):
            s['tables'].append({'heading': str(tbl.get('heading') or ''),
                                'header': [str(h) for h in tbl.get('header') or ()], 'rows': tbl['rows']})
    # 119.28: providers may add bar charts (counts only), drawn as chart images in the PDF.
    charts = [c for c in (clean_chart(c) for c in data.get('charts') or ()) if c]
    if charts:
        s['charts'] = charts
    if not (s['kv'] or s['tables'] or s['paragraphs']) and data.get('empty'):
        s['empty'] = str(data['empty'])
    return s


MAX_CHART_BARS = 12


def clean_chart(chart):
    """119.28: a provider chart as {'title', 'labels', 'values', 'unit'} (text labels, non-negative numbers,
    at most MAX_CHART_BARS bars); None when it has nothing to draw."""
    if not isinstance(chart, dict):
        return None
    labels, values = list(chart.get('labels') or ())[:MAX_CHART_BARS], list(chart.get('values') or ())
    out_l, out_v = [], []
    for label, value in zip(labels, values):
        try:
            v = float(value)
        except (TypeError, ValueError):
            continue
        out_l.append(str(label)[:40])
        out_v.append(max(v, 0.0))
    if not out_l:
        return None
    return {'title': str(chart.get('title') or '')[:120], 'labels': out_l, 'values': out_v,
            'unit': str(chart.get('unit') or '')[:30]}


def sec_trend(ctx):
    from . import snapshots
    s = _section('trend')
    s['kv'] = [['Score at the start of the period',
                _band_cell(ctx.baseline.band, ctx.baseline.final_score) if ctx.baseline else 'No earlier score'],
               ['Score now', _band_cell(ctx.result.band, ctx.score) if ctx.scored else
                {'t': 'Insufficient data', 'band': 'unknown'}],
               ['Change', _dir_cell(ctx.period_change())]]
    try:
        cmp = snapshots.comparison(ctx.org, start=ctx.period_start, end=ctx.period_end, now=ctx.now)
    except Exception:  # noqa: BLE001
        cmp = None
    if cmp and cmp.get('comparison'):
        c = cmp['comparison']

        def delta(part):
            return (c.get(part) or {}).get('delta')
        s['kv'].append(['Change from security posture', _dir_cell(delta('posture'))])
        s['kv'].append(['Change from the scoring method', _dir_cell(delta('methodology'))])
        if ctx.staff and c.get('adjustment'):
            s['kv'].append(['Change from the AI score adjustment (OPTIONAL AI)', _dir_cell(delta('adjustment'))])
    if cmp:
        s['kv'].append(['Findings opened / remediated and verified',
                        f'{cmp["findings_opened"]} / {cmp["findings_resolved"]}'])
    rows = _trend_rows(ctx)
    if rows:
        s['tables'].append({'heading': 'Monthly risk score', 'header': ['Month', 'Risk score'], 'rows': rows})
    else:
        s['empty'] = 'No stored scores yet.'
    return s


def sec_improvements(ctx):
    s = _section('improvements')
    done = [f for f in ctx.findings() if f.status == 'remediated' and f.verified_at
            and ctx.start_at <= f.verified_at <= ctx.end_at]
    rows = [[f.title, vocab.CATEGORY_LABELS.get(f.category, f.category), _d(f.verified_at)] for f in done]
    s['tables'].append({'heading': '', 'header': ['Improvement', 'Area', 'Verified on'], 'rows': rows[:LIST_LIMIT * 2]})
    if not rows:
        s['empty'] = 'No remediation was verified during the reporting period.'
    return s


def sec_outstanding(ctx):
    s = _section('outstanding')
    rows = []
    sev = dict(vocab.SEVERITIES)
    for f in ctx.open_findings()[:LIST_LIMIT * 2]:
        effect = (f'about {float(f.risk_contribution):.0f} points of the score' if f.risk_contribution is not None
                  else '—')
        row = [{'t': sev.get(f.severity, f.severity), 'band': overview.SEVERITY_CSS.get(f.severity, 'unknown')},
               f.title, f.business_impact or '—', f.recommended_remediation or '—']
        if ctx.costs:
            row.append(_cost_text(f))
        row.append(effect)
        rows.append(row)
    header = ['Priority', 'What we found', 'Why it matters', 'What we recommend']
    if ctx.costs:
        header.append('What it will cost')
    header.append('How it affects your risk')
    s['tables'].append({'heading': '', 'header': header, 'rows': rows})
    if not rows:
        s['empty'] = 'No outstanding findings are recorded.'
    recs = overview.top_contributors(ctx.org, ctx.breakdown, 10)
    if recs:
        s['tables'].append({'heading': 'Further recommended improvements',
                            'header': ['Improvement', 'Area', 'Estimated risk reduction'],
                            'rows': [[r['title'], r['category_label'], f'about {r["reduction"]:.0f} points']
                                     for r in recs]})
    return s


def _cost_text(f):
    parts = []
    if f.estimated_one_time_cost is not None:
        parts.append(f'{_money(f.estimated_one_time_cost)} one-time')
    if f.estimated_monthly_cost is not None:
        parts.append(f'{_money(f.estimated_monthly_cost)} monthly')
    if f.estimated_labor_hours is not None:
        parts.append(f'{float(f.estimated_labor_hours):g} hours')
    return ', '.join(parts) or 'Not estimated'


def sec_costs(ctx):
    s = _section('costs')
    if not ctx.costs:
        s['empty'] = ('Cost estimates are not included: they need the "Cost recommendations" setting and the '
                      'permission to view costs.')
        return s
    rows, one, monthly = [], 0.0, 0.0
    for f in ctx.open_findings():
        if f.estimated_one_time_cost is None and f.estimated_monthly_cost is None and f.estimated_labor_hours is None:
            continue
        one += float(f.estimated_one_time_cost or 0)
        monthly += float(f.estimated_monthly_cost or 0)
        rows.append([f.title, _cost_text(f)])
    s['tables'].append({'heading': '', 'header': ['Recommendation', 'Estimate'], 'rows': rows[:LIST_LIMIT * 2]})
    if rows:
        s['kv'] = [['Total one-time', _money(one)], ['Total monthly', _money(monthly)]]
    else:
        s['empty'] = 'No cost estimates are recorded on the outstanding findings.'
    return s


def sec_decisions(ctx):
    """Accepted risks and customer decisions from the foundation RiskException
    fields (118.22 builds the decision workflow on the same rows)."""
    from .models import RiskException
    s = _section('decisions')
    decisions = dict(vocab.DECISION_STATUSES)
    rows = []
    for e in RiskException.objects.filter(organization=ctx.org).order_by('-created_at', '-pk')[:LIST_LIMIT * 2]:
        status = decisions.get(e.decision, e.decision)
        if e.revoked_at:
            status = 'Revoked'
        row = [e.identified_risk, status, _d(e.accepted_on or e.approved_on), _d(e.expires_on), _d(e.next_review_on),
               e.compensating_controls or '—']
        if ctx.staff:
            row.append(e.customer_representative_name or '—')
        rows.append(row)
    header = ['Risk', 'Decision', 'Decided on', 'Expires', 'Next review', 'Compensating controls']
    if ctx.staff:
        header.append('Customer representative')
    s['tables'].append({'heading': '', 'header': header, 'rows': rows})
    if not rows:
        s['empty'] = 'No risk acceptances or customer decisions are recorded.'
    s['paragraphs'].append('Accepting a risk is a business decision. It does not lower the technical risk score.')
    return s


def sec_next_review(ctx):
    s = _section('next_review')
    a = ctx.d.get('assessment')
    s['kv'] = [['Last assessment', _d(ctx.d.get('last_assessment'))],
               ['Next assessment and review', _d(getattr(a, 'next_review_on', None))]]
    if a is None:
        s['empty'] = 'No assessment is recorded yet.'
    return s


# -- internal (technical) sections

def sec_score_detail(ctx):
    s = _section('score_detail')
    r = ctx.result
    if r is None:
        s['empty'] = 'No stored score result.'
        return s
    kv = [['Engine score', _d(r.engine_score)], ['Final score', _d(r.final_score)],
          ['Inherent risk', _d(r.inherent_score)],
          ['Uncertainty range', f'{r.uncertainty_low}–{r.uncertainty_high}'
           if r.uncertainty_low is not None and r.uncertainty_high is not None else '—'],
          ['Conservative estimate', _d(r.residual_estimate)],
          ['Critical-override floor', _d(r.override_floor)],
          ['Model version', r.model_version], ['Configuration revision', str(r.config_revision)],
          ['Computed', _d(r.computed_at)], ['Provisional', 'Yes' if r.provisional else 'No']]
    adj = r.adjustment
    if adj is not None:
        kv.append(['AI score adjustment (OPTIONAL AI)',
                   f'{adj.points:+g} points, {adj.get_status_display()} — {adj.reason[:300]}'])
    s['kv'] = kv
    if r.provisional_reasons:
        s['paragraphs'] += [f'Provisional: {p}' for p in r.provisional_reasons]
    return s


def sec_overrides(ctx):
    s = _section('overrides')
    rows = [[o.get('key') or '', o.get('reason') or '', _d(o.get('floor'))]
            for o in ctx.breakdown.get('overrides') or ()]
    s['tables'].append({'heading': '', 'header': ['Condition', 'Reason', 'Minimum score'], 'rows': rows})
    if not rows:
        s['empty'] = 'No critical condition is triggered.'
    return s


def sec_controls(ctx, only_category=None):
    s = _section('controls')
    for cat in ctx.breakdown.get('categories') or ():
        if only_category and cat.get('category') != only_category:
            continue
        rows = []
        for n in cat.get('controls') or ():
            rows.append([n.get('name') or n.get('control_id') or '', n.get('scope_id') or 'Customer-wide',
                         n.get('state_label') or n.get('state') or '',
                         dict(vocab.PROVENANCE_CHOICES).get(n.get('provenance'), n.get('provenance') or ''),
                         '—' if n.get('confidence') is None else f'{float(n["confidence"]) * 100:.0f}%'])
        if rows:
            s['tables'].append({'heading': cat.get('label') or cat.get('category'),
                                'header': ['Control', 'Scope', 'State', 'Provenance', 'Confidence'],
                                'rows': rows[:200]})
    if not s['tables']:
        s['empty'] = 'No control results are stored.'
    return s


def sec_findings_detail(ctx):
    s = _section('findings_detail')
    rows = []
    statuses = dict(vocab.FINDING_STATUSES)
    for f in ctx.open_findings()[:100]:
        links = ', '.join(x for x in (f'ticket #{f.ticket_id}' if f.ticket_id else '',
                                      f'project #{f.project_id}' if f.project_id else '',
                                      f'quote #{f.quote_id}' if f.quote_id else '') if x) or '—'
        tech = f.responsible_technician.get_full_name() or f.responsible_technician.username \
            if f.responsible_technician else '—'
        rows.append([f.title, f.get_severity_display(), statuses.get(f.status, f.status), f.evidence or '—',
                     f.get_detection_source_display(), tech, _d(f.target_date), links])
    s['tables'].append({'heading': '', 'header': ['Finding', 'Severity', 'Status', 'Evidence', 'Source',
                                                  'Technician', 'Target date', 'Linked work'], 'rows': rows})
    if not rows:
        s['empty'] = 'No open findings.'
    return s


def sec_external_detail(ctx):
    from .models import ExternalService
    s = _section('external_detail')
    rows = []
    qs = ExternalService.objects.filter(organization=ctx.org, is_archived=False).order_by('name')
    if ctx.sensitive:
        qs = qs.prefetch_related('hostnames')
    for r in qs[:100]:
        row = [r.name, r.get_hosting_type_display(), r.get_support_status_display() if hasattr(
            r, 'get_support_status_display') else r.support_status, _d(r.end_of_life), _d(r.last_verified_at),
            _d(r.risk_score)]
        if ctx.sensitive:
            ports = ', '.join(f'{p.get("protocol", "")}/{p.get("port", "")}' for p in (r.ports or [])
                              if isinstance(p, dict))
            hosts = ', '.join(h.fqdn for h in r.hostnames.all()) if hasattr(r, 'hostnames') else ''
            row += [', '.join(str(i) for i in (r.public_ips or [])) or '—', ports or '—', hosts or '—']
        rows.append(row)
    header = ['Service', 'Hosting', 'Support', 'End of life', 'Last verified', 'Risk']
    if ctx.sensitive:
        header += ['Public addresses', 'Ports', 'Host names']
        s['sensitive'] = True
    else:
        s['paragraphs'].append('Addresses, ports and host names are left out: they need the sensitive-detail '
                               'permission.')
    s['tables'].append({'heading': '', 'header': header, 'rows': rows})
    if not rows:
        s['empty'] = 'No external services are recorded.'
    return s


def sec_evidence_sources(ctx):
    from django.db.models import Count, Max, Q

    from .models import Observation
    s = _section('evidence_sources')
    now = ctx.now
    agg = (Observation.objects.filter(organization=ctx.org, superseded_by__isnull=True)
           .values('source', 'adapter_key')
           .annotate(n=Count('pk'), last=Max('observed_at'), last_sync=Max('last_sync_at'),
                     stale=Count('pk', filter=Q(fresh_until__lt=now)))
           .order_by('source', 'adapter_key'))
    sources = dict(vocab.OBSERVATION_SOURCES)
    rows = [[sources.get(a['source'], a['source']), a['adapter_key'] or '—', str(a['n']), _d(a['last']),
             _d(a['last_sync']), str(a['stale'])] for a in agg]
    s['tables'].append({'heading': '', 'header': ['Source', 'Adapter', 'Current observations', 'Latest',
                                                  'Last successful sync', 'Past freshness'], 'rows': rows})
    from .models import ControlAssessment
    disconnected = ControlAssessment.objects.filter(organization=ctx.org, source_connected=False).count()
    s['kv'] = [['Answers from a disconnected source (read as stale)', str(disconnected)]]
    if not rows:
        s['empty'] = 'No evidence is recorded yet.'
    return s


def sec_verification(ctx):
    from .models import ControlAssessment, ValueConfirmation
    s = _section('verification')
    rows = []
    for ca in (ControlAssessment.objects.filter(organization=ctx.org, last_verified_at__isnull=False)
               .select_related('control', 'verified_by').order_by('-last_verified_at')[:50]):
        who = (ca.verified_by.get_full_name() or ca.verified_by.username) if ca.verified_by else '—'
        rows.append([ca.control.title, ca.scope_key or 'customer', ca.get_state_display(), _d(ca.last_verified_at),
                     who])
    s['tables'].append({'heading': 'Recently verified controls', 'header': ['Control', 'Scope', 'State', 'Verified',
                                                                            'By'], 'rows': rows})
    confirmed = ValueConfirmation.objects.filter(organization=ctx.org).count() \
        if hasattr(ValueConfirmation, 'organization') else None
    if confirmed is not None:
        s['kv'] = [['Values confirmed by a technician (all time)', str(confirmed)]]
    if not rows:
        s['empty'] = 'No control has been verified yet.'
    return s


def sec_responsibilities(ctx):
    s = _section('responsibilities')
    per = {}
    for f in ctx.open_findings():
        name = (f.responsible_technician.get_full_name() or f.responsible_technician.username) \
            if f.responsible_technician else 'Unassigned'
        row = per.setdefault(name, {'open': 0, 'critical': 0, 'overdue': 0})
        row['open'] += 1
        row['critical'] += 1 if f.severity == 'critical' else 0
        row['overdue'] += 1 if (f.target_date and f.target_date < ctx.period_end and f.status != 'accepted_risk') \
            else 0
    rows = [[k, str(v['open']), str(v['critical']), str(v['overdue'])] for k, v in sorted(per.items())]
    s['tables'].append({'heading': '', 'header': ['Technician', 'Open findings', 'Critical', 'Overdue'],
                        'rows': rows})
    if not rows:
        s['empty'] = 'No open findings are assigned.'
    return s


# --- build -------------------------------------------------------------------------------------

def _ai_block(ai_draft, org, report_type):
    if ai_draft is None:
        return None
    if ai_draft.organization_id != org.pk or ai_draft.status != 'ok' or ai_draft.kind not in ai_kinds(report_type):
        raise ValueError('That AI draft cannot be used for this report.')
    return {'id': ai_draft.pk, 'kind': ai_draft.kind, 'kind_label': ai_draft.get_kind_display(),
            'text': ai_draft.text, 'label': 'AI-drafted', 'model': ai_draft.model_label,
            'created': _d(ai_draft.created_at)}


def build(org, *, report_type, audience, period_start=None, period_end=None, sections=None, category='',
          user=None, ai_draft=None, branding='msp', now=None):
    """The frozen content of a report (a JSON-serialisable dict)."""
    if report_type not in REPORT_TYPES:
        raise ValueError(f'unknown report type {report_type!r}')
    if audience not in REPORT_TYPES[report_type][1]:
        raise ValueError(f'a {type_label(report_type)} report is not available for this audience')
    now = now or timezone.now()
    if period_start is None or period_end is None:
        period_start, period_end = default_period(timezone.localdate(now))
    allowed = allowed_sections(report_type, audience)
    chosen = [s for s in (sections or default_sections(report_type, audience)) if s in allowed]
    if 'cover' not in chosen:
        chosen.insert(0, 'cover')
    if report_type == 'category' and category not in vocab.CATEGORY_LABELS:
        raise ValueError('Choose a category.')
    ctx = _Ctx(org, audience, period_start, period_end, user, now)
    out = []
    for key in chosen:
        if key == 'cover':
            out.append(sec_cover(ctx, report_type, category))
        elif key in SECTION_CATEGORIES:
            out.append(sec_categories(ctx, key))
        elif key in OPTIONAL_SECTIONS:
            out.append(_optional(ctx, key))
        elif key == 'category_detail':
            out.append(sec_category_detail(ctx, category))
        elif key == 'controls':
            out.append(sec_controls(ctx, category if report_type == 'category' else None))
        else:
            out.append(BUILDERS[key](ctx))
    title = type_label(report_type)
    if report_type == 'category':
        title = f'{title}: {vocab.CATEGORY_LABELS.get(category, category)}'
    meta = {
        'title': title, 'report_type': report_type, 'audience': audience, 'category': category or '',
        'customer': org.name, 'period_start': period_start.isoformat(), 'period_end': period_end.isoformat(),
        'generated_at': timezone.localtime(now).strftime('%Y-%m-%d %H:%M'), 'branding': branding,
        'state': ctx.d.get('state'), 'score': ctx.score,
        'band': ctx.d['band']['label'] if ctx.d.get('band') else '', 'band_css': ctx.d['band']['css']
        if ctx.d.get('band') else 'unknown',
        'result_id': ctx.result.pk if ctx.result else None,
        'includes_sensitive': any(s.get('sensitive') for s in out),
        'direction_note': 'Risk score 0-100: higher means more risk. A falling score is an improvement.',
    }
    return {'meta': meta, 'sections': out, 'ai': _ai_block(ai_draft, org, report_type)}


BUILDERS = {
    'profile': sec_profile, 'external': sec_external, 'trend': sec_trend, 'improvements': sec_improvements,
    'outstanding': sec_outstanding, 'costs': sec_costs, 'decisions': sec_decisions, 'next_review': sec_next_review,
    'score_detail': sec_score_detail, 'overrides': sec_overrides, 'findings_detail': sec_findings_detail,
    'external_detail': sec_external_detail, 'evidence_sources': sec_evidence_sources,
    'verification': sec_verification, 'responsibilities': sec_responsibilities,
}


def strip_for_viewer(content, *, can_sensitive, ai_on):
    """A copy of stored content for one viewer: sensitive sections removed
    for viewers without threat_view_sensitive, the AI narrative removed while
    AI is off."""
    out = dict(content or {})
    secs = []
    for s in out.get('sections') or ():
        if s.get('sensitive') and not can_sensitive:
            s = dict(s, tables=[], kv=[], sensitive=False,
                     empty='Left out: this section holds sensitive infrastructure detail.')
        secs.append(s)
    out['sections'] = secs
    if not ai_on:
        out['ai'] = None
    return out


def cell_text(cell):
    if isinstance(cell, dict):
        return str(cell.get('t', ''))
    return '' if cell is None else str(cell)
