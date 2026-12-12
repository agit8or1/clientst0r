"""Engine adapter: the scoring engine's AssessmentInputs from stored records
(118.4 / 118.5; docs/threat_exposure/ARCHITECTURE.md section 3).

`build_inputs(org, as_of)` reads only local records; it never calls an outside
service. It is generic over categories: any ControlAssessment row of any
category is passed on, so the other category pages (118.6-118.14) only add
rows.

What goes in:

* profile    BusinessProfile + industry template, data classifications
             (most sensitive class present) and revenue dependency;
* scopes     external services (exposure and public-access purpose drive the
             context-aware scoring), locations, zones, assets and populations
             used by control rows or rated in CriticalityRating;
* controls   every ControlAssessment through `to_control_result`, plus an
             Unknown result for each applicable catalog control that has no
             row (unknown is neither secure nor a confirmed failure);
* evidence   integration adapter observations (118.24,
             threat_exposure.adapters.evidence) adjust a row's own result: an
             expired or disconnected source makes it stale, an open conflict
             caps an unverified answer's confidence. They never add results;
* findings   threat_exposure.Finding rows. Endpoint finding candidates
             (Observation rows, 118.8) are never inputs: they become Findings
             through 118.17 first, so nothing is scored twice. Findings that
             mirror a control gap, a critical override or a detection
             (Finding.origin in MIRROR_ORIGINS) are left out for the same
             reason;
* incidents  the registered `INCIDENT_SOURCES`: 118.13 incident records and
             unlinked open security incidents (resilience.engine_incidents);
* intel      the registered `INTEL_SOURCES`: 118.25 advisory matches
             (threat_exposure.intel.engine_matches, behind its switch);
* applicability  approved category not-applicable decisions only
             (threat_exposure.applicability, model CategoryApplicabilityDecision);
* governance (resilience.governance_factors, 118.14) fills applicability facts
             the profile leaves unknown, makes required controls applicable,
             raises the data sensitivity to its floor, and sets the review
             schedule (recalc.apply_review_schedule);
* expected_controls  applicable catalog controls per category.

Every category's controls come from the same ControlAssessment rows (one row
per control and scope, whatever page wrote it), so no category is counted
twice. `coverage.engine_map` and `network.engine_controls` are per-area views
over these inputs, not separate adapters.

Counts derived from records (`record_counts`) and the applicability facts
(`profile_facts`) are also used by the profile page.
"""
from __future__ import annotations

from dataclasses import replace

from django.db.models import Q
from django.utils import timezone

from . import vocab
from .scoring import AssessmentInputs, ControlResult, CustomerProfile, Finding, Scope
from .scoring import constants as C

# Control keys the engine knows by a generic kind (context-aware exposure:
# ScoringModel.context_not_applicable).
CONTROL_KINDS = {
    'external-exposure-geographic-restrictions': 'geo_restriction',
    'external-exposure-geographic-allowlisting': 'geo_allowlist',
    'external-exposure-source-ip-restrictions': 'source_ip_restriction',
}
# Service-scoped controls that apply only to some application types.
SERVICE_TYPE_ONLY = {
    'external-exposure-public-remote-desktop-restricted': frozenset({'rdp', 'rd_gateway', 'remote_app'}),
}
REMOTE_ACCESS_TYPES = frozenset({'vpn', 'ztna', 'rdp', 'rd_gateway', 'remote_app', 'rmm_remote_support'})

SERVER_TYPES = ('server',)
ENDPOINT_TYPES = ('desktop', 'laptop', 'workstation', 'thin_client')
COUNT_KEYS = (
    ('employees', 'Employees'),
    ('locations', 'Locations'),
    ('endpoints', 'Endpoints'),
    ('servers', 'Servers'),
    ('vendors', 'Vendors'),
)
COUNT_LABELS = dict(COUNT_KEYS)

# Data classification -> engine sensitivity level (1..5).
CLASS_SENSITIVITY = {
    'public': 1, 'internal': 2, 'confidential': 3, 'intellectual_property': 4, 'employee_records': 4,
    'legal_privileged': 4, 'pii': 4, 'financial': 4, 'phi': 5, 'payment_card': 5, 'government': 5,
    'customer_credentials': 5, 'other_regulated': 4,
}
# BusinessProfile.revenue_dependency -> engine business impact (1..5); unknown is the neutral middle.
REVENUE_IMPACT = {'unknown': 3, 'low': 2, 'moderate': 3, 'high': 4, 'total': 5}
# Template key -> engine industry likelihood key (ScoringModel.industry_likelihood).
INDUSTRY_FOR_TEMPLATE = {'financial_services': 'finance'}
SCOPE_EXPOSURE = {'location': C.EXPOSURE_INTERNAL, 'zone': C.EXPOSURE_INTERNAL, 'asset': C.EXPOSURE_INTERNAL,
                  'population': C.EXPOSURE_INTERNAL, 'remote_workers': C.EXPOSURE_REMOTE_ACCESS}



def _resilience_incidents(org, as_of):
    """118.13: incident records and unlinked open security incidents."""
    from .resilience import engine_incidents
    return engine_incidents(org)


def _threat_intel(org, as_of):
    """118.25: current advisory matches (nothing while "Threat intelligence" is off)."""
    from .intel import engine_matches
    return engine_matches(org, as_of)


# Callables (org, as_of) -> iterable of engine Incident / ThreatIntelMatch.
# 118.13 registers its incidents here; 118.25 its threat intelligence matches.
# No source, no signal.
INCIDENT_SOURCES = [_resilience_incidents]
INTEL_SOURCES = [_threat_intel]


# --- records ---------------------------------------------------------------------------------

def customer_locations(org):
    from locations.models import Location
    return Location.objects.filter(Q(organization=org) | Q(associated_organizations=org)).distinct()


def business_profile(org):
    from .models import BusinessProfile
    return BusinessProfile.objects.filter(organization=org).select_related('industry_template').first()


def record_counts(org):
    """{key: int | None} counted from records (None = nothing recorded)."""
    from assets.models import Asset
    from customer360.models import CustomerProfile, CustomerVendorAccount
    cp = CustomerProfile.objects.filter(organization=org).first()
    assets = Asset.objects.filter(organization=org)
    return {
        'employees': cp.employee_count if cp is not None else None,
        'locations': customer_locations(org).count(),
        'endpoints': assets.filter(asset_type__in=ENDPOINT_TYPES).count(),
        'servers': assets.filter(asset_type__in=SERVER_TYPES).count(),
        'vendors': CustomerVendorAccount.objects.filter(organization=org, is_active=True, archived=False).count(),
    }


def effective_counts(org, profile=None, counts=None):
    """[{key, label, records, override, value, source}] - an override wins and
    is labelled; otherwise the record count is shown as "from records"."""
    counts = counts if counts is not None else record_counts(org)
    overrides = dict((profile.count_overrides or {}) if profile is not None else {})
    rows = []
    for key, label in COUNT_KEYS:
        rec = counts.get(key)
        ov = overrides.get(key)
        if isinstance(ov, int) and not isinstance(ov, bool):
            rows.append({'key': key, 'label': label, 'records': rec, 'override': ov, 'value': ov,
                         'source': 'override'})
        else:
            rows.append({'key': key, 'label': label, 'records': rec, 'override': None, 'value': rec,
                         'source': 'records' if rec is not None else 'unknown'})
    return rows


def _count(rows, key):
    for r in rows:
        if r['key'] == key:
            return r
    return {'value': None, 'source': 'unknown'}


def _positive(row):
    """True when > 0; False only when an override says 0; None otherwise (a
    zero count of records may just mean nothing is documented)."""
    v = row['value']
    if v is None:
        return None
    if v > 0:
        return True
    return False if row['source'] == 'override' else None


def profile_facts(org, profile=None, counts=None):
    """Applicability facts (vocab.APPLICABILITY_FACTS): True / False / None
    (unknown). An unknown fact never hides a control."""
    from customer360.models import CloudService, CustomerDomain
    from integrations.models import M365Connection

    from .models import DataClassificationRecord, ExternalService
    profile = profile if profile is not None else business_profile(org)
    rows = effective_counts(org, profile, counts)
    services = ExternalService.objects.filter(organization=org, is_archived=False)
    clouds = CloudService.objects.filter(organization=org, is_active=True)
    facts = dict.fromkeys(vocab.APPLICABILITY_FACT_KEYS)
    facts['has_external_services'] = True if services.exists() else None
    if M365Connection.objects.filter(organization=org).exists() or clouds.filter(platform='m365').exists():
        facts['uses_m365'] = True
    if clouds.filter(platform='google_workspace').exists():
        facts['uses_google_workspace'] = True
    if clouds.exists():
        facts['uses_cloud'] = True
    if services.filter(app_type__in=REMOTE_ACCESS_TYPES).exists():
        facts['has_remote_access'] = True
    if profile is not None and profile.remote_employee_count is not None:
        facts['has_remote_workers'] = profile.remote_employee_count > 0
    facts['has_servers'] = _positive(_count(rows, 'servers'))
    facts['has_locations'] = _positive(_count(rows, 'locations'))
    facts['has_vendors'] = _positive(_count(rows, 'vendors'))
    from assets.models import Asset
    if Asset.objects.filter(organization=org, asset_type__in=('wireless_ap', 'wireless_controller')).exists():
        facts['has_wireless'] = True
    if facts['uses_m365'] or facts['uses_google_workspace'] or CustomerDomain.objects.filter(
            organization=org, is_archived=False).exclude(email_host='').exists():
        facts['has_email'] = True
    present = {r.classification: r.present for r in DataClassificationRecord.objects.filter(organization=org)}
    if any(present.get(k) is True for k in vocab.REGULATED_CLASSES):
        facts['handles_regulated_data'] = True
    elif all(present.get(k) is False for k in vocab.REGULATED_CLASSES):
        facts['handles_regulated_data'] = False
    if present.get('payment_card') is not None:
        facts['handles_payment_cards'] = present['payment_card']
    return facts


def data_sensitivity_level(classes):
    levels = [CLASS_SENSITIVITY[c] for c in classes or () if c in CLASS_SENSITIVITY]
    return max(levels) if levels else None


def criticality_maps(org):
    """{('asset'|'service'|'location'|'vendor_account'|'process', pk): criticality key}."""
    from .models import CriticalityRating
    out = {}
    for r in CriticalityRating.objects.filter(organization=org):
        for name in CriticalityRating.TARGETS:
            pk = getattr(r, f'{name}_id')
            if pk:
                out[(name, pk)] = r.criticality
    return out


def service_criticality(svc, crit=None):
    """An external service's criticality key: its own value, else a rating
    or the criticality of the linked assets.Service; '' when unknown."""
    if svc.criticality:
        return svc.criticality
    if svc.service_id:
        crit = crit if crit is not None else {}
        if ('service', svc.service_id) in crit:
            return crit[('service', svc.service_id)]
        if svc.service is not None:
            return vocab.SERVICE_CRITICALITY_MAP.get(svc.service.criticality, '')
    return ''


def service_scope(svc, crit=None, dependency_count=0):
    key = service_criticality(svc, crit)
    return Scope(
        scope_id=f'service:{svc.pk}', name=svc.name, kind='service',
        criticality=vocab.CRITICALITY_LEVEL.get(key, 3), exposure=svc.exposure or C.EXPOSURE_INTERNET_FACING,
        public_access_purpose=svc.public_access_purpose or None,
        data_sensitivity=data_sensitivity_level(svc.data_classifications), dependency_count=dependency_count)


def engine_profile(org, profile, classifications, sensitivity_floor=None):
    """`sensitivity_floor` (governance, 118.14) is the minimum data sensitivity."""
    impact = REVENUE_IMPACT.get(profile.revenue_dependency if profile else 'unknown', 3)
    present = [c for c, p in classifications.items() if p is True]
    template = profile.industry_template if profile is not None else None
    key = template.key if template is not None else ''
    prov = profile.provenance if profile is not None else C.PROVENANCE_MANUAL
    return CustomerProfile(
        industry=INDUSTRY_FOR_TEMPLATE.get(key, key), template=key, business_impact=impact,
        data_sensitivity=max(data_sensitivity_level(present) or 3, sensitivity_floor or 0), criticality=impact,
        provenance=prov if prov in C.PROVENANCES else C.PROVENANCE_MANUAL)


def template_overrides(profile):
    t = profile.industry_template if profile is not None else None
    return dict((t.control_overrides or {}) if t is not None else {})


def control_applies(control, facts, overrides, required=()):
    """Template emphasis `not_applicable` removes a control; a control
    governance makes required (118.14) applies whatever the facts say."""
    spec = overrides.get(control.key) or {}
    if spec.get('applicability') == 'not_applicable':
        return False
    if control.key in required or spec.get('applicability') == 'required':
        return True
    return control.applies_to(facts)


def merge_governance_facts(facts, gov):
    """Governance facts fill only what the profile leaves unknown."""
    merged = dict(facts)
    for key, value in (gov.facts or {}).items():
        if merged.get(key) is None and value is not None:
            merged[key] = value
    return merged


def _importance(control, overrides):
    spec = overrides.get(control.key) or {}
    w = spec.get('weight')
    return float(w) if isinstance(w, (int, float)) and not isinstance(w, bool) and w > 0 else None


def _finding(f):
    return Finding(
        finding_id=f'finding:{f.pk}', category=f.category if f.category in C.CATEGORIES else C.EXTERNAL_EXPOSURE,
        severity=f.severity, scope_id=f'service:{f.external_service_id}' if f.external_service_id else None,
        title=f.title, dedup_key=f.dedup_key, status=vocab.FINDING_ENGINE_STATUS.get(f.status, C.FINDING_OPEN),
        accepted_risk=f.status == 'accepted_risk',
        override_key=f.override_rule.key if f.override_rule_id else None, source=f.detection_source,
        evidence=f.evidence[:500], remediation=f.recommended_remediation[:500])


def build_inputs(org, as_of=None, *, context=None):
    """AssessmentInputs for one customer. `context`, when a dict, receives the
    records used (services, facts, counts, profile) for the caller."""
    from .models import ControlAssessment, ControlDefinition, DataClassificationRecord, ExternalService
    from .models import Finding as FindingModel
    from .resilience import governance_factors
    from . import applicability as na_service
    as_of = as_of or timezone.now()
    profile = business_profile(org)
    counts = record_counts(org)
    gov = governance_factors(org, today=timezone.localdate(as_of))
    facts = merge_governance_facts(profile_facts(org, profile, counts), gov)
    required = frozenset(gov.required_controls)
    overrides = template_overrides(profile)
    crit = criticality_maps(org)
    classifications = {r.classification: r.present for r in DataClassificationRecord.objects.filter(organization=org)}

    services = list(ExternalService.objects.filter(organization=org, is_archived=False)
                    .select_related('service').prefetch_related('assets').order_by('pk'))
    service_ids = {s.pk for s in services}
    service_type = {s.pk: s.app_type for s in services}

    # dependency counts: business processes using the service's application or assets
    from .models import BusinessProcess
    deps = {}
    svc_assets = {s.pk: {a.pk for a in s.assets.all()} for s in services}
    for proc in BusinessProcess.objects.filter(organization=org).prefetch_related('services', 'assets'):
        svc_ids = {x.pk for x in proc.services.all()}
        asset_ids = {x.pk for x in proc.assets.all()}
        for s in services:
            if (s.service_id and s.service_id in svc_ids) or (svc_assets[s.pk] & asset_ids):
                deps[s.pk] = deps.get(s.pk, 0) + 1

    scopes = {f'service:{s.pk}': service_scope(s, crit, deps.get(s.pk, 0)) for s in services}

    catalog = list(ControlDefinition.objects.filter(is_active=True).exclude(category__in=('governance',)))
    applicable = {c.pk: c for c in catalog
                  if c.category in C.CATEGORIES and control_applies(c, facts, overrides, required)}

    rows = list(ControlAssessment.objects.filter(organization=org, control__is_active=True)
                .select_related('control', 'location', 'zone', 'asset'))
    controls = []
    seen = set()
    # 118.24: adapter observations adjust the row's own result (stale source,
    # open conflict); they never add a second result for the same control and scope.
    from .adapters import evidence as adapter_evidence
    obs_ctx = adapter_evidence.context(org, as_of)
    for row in rows:
        ctl = row.control
        if ctl.pk not in applicable:
            continue
        if row.scope_kind == 'service' and row.external_service_id not in service_ids:
            continue  # archived service
        seen.add((ctl.pk, row.scope_key))
        cr = row.to_control_result(as_of=as_of, importance=_importance(ctl, overrides))
        # Age is derived by the engine from observed_at and as_of, which keeps
        # the input fingerprint stable between runs.
        cr = replace(cr, kind=CONTROL_KINDS.get(ctl.key, ctl.key), evidence_age_days=None)
        cr = adapter_evidence.adjust(cr, row, obs_ctx)
        controls.append(cr)
        sid = cr.scope_id
        if sid and sid not in scopes:
            scopes[sid] = _row_scope(row, crit)

    by_control = {}
    for pk, key in seen:
        by_control.setdefault(pk, set()).add(key)
    for ctl in sorted(applicable.values(), key=lambda c: (c.category, c.sort_order, c.key)):
        have = by_control.get(ctl.pk, set())
        base = dict(control_id=ctl.key, category=ctl.category, state=C.UNKNOWN, name=ctl.title,
                    kind=CONTROL_KINDS.get(ctl.key, ctl.key),
                    importance=_importance(ctl, overrides) or float(ctl.weight),
                    override_key=ctl.critical_override or None, remediation=ctl.guidance)
        if ctl.default_scope == 'service':
            only = SERVICE_TYPE_ONLY.get(ctl.key)
            for s in services:
                key = f'service:{s.pk}'
                if key in have or (only is not None and service_type[s.pk] not in only):
                    continue
                controls.append(ControlResult(scope_id=key, **base))
        elif not have:
            controls.append(ControlResult(scope_id=None, **base))

    expected = {}
    for ctl in applicable.values():
        if ctl.key in SERVICE_TYPE_ONLY and not any(service_type[s] in SERVICE_TYPE_ONLY[ctl.key]
                                                    for s in service_type):
            continue
        expected[ctl.category] = expected.get(ctl.category, 0) + 1

    # Findings that mirror a control gap, an override or a detection are
    # tracking records (118.17): the engine already scores their condition.
    from .models.findings import MIRROR_ORIGINS
    findings = tuple(_finding(f) for f in FindingModel.objects.filter(organization=org)
                     .exclude(origin__in=MIRROR_ORIGINS).select_related('override_rule').order_by('pk'))
    incidents = tuple(x for src in INCIDENT_SOURCES for x in (src(org, as_of) or ()))
    intel = tuple(x for src in INTEL_SOURCES for x in (src(org, as_of) or ()))
    applicability = na_service.engine_applicability(org)

    inputs = AssessmentInputs(
        profile=engine_profile(org, profile, classifications, gov.data_sensitivity_floor),
        scopes=tuple(scopes[k] for k in sorted(scopes)),
        controls=tuple(controls), findings=findings, incidents=incidents, intel=intel,
        applicability=applicability, expected_controls=expected, as_of=as_of)
    if isinstance(context, dict):
        context.update(services=services, facts=facts, counts=counts, profile=profile, governance=gov)
    return inputs


def _row_scope(row, crit):
    kind = row.scope_kind
    level = 3
    name = row.scope_key
    if kind == 'location' and row.location_id:
        level = vocab.CRITICALITY_LEVEL.get(crit.get(('location', row.location_id)), 3)
        name = str(row.location)
    elif kind == 'asset' and row.asset_id:
        # A rating wins; otherwise a server matters more than a workstation (118.8).
        default = 4 if getattr(row.asset, 'asset_type', '') in SERVER_TYPES else 3
        level = vocab.CRITICALITY_LEVEL.get(crit.get(('asset', row.asset_id)), default)
        name = str(row.asset)
    elif kind == 'zone' and row.zone_id:
        name = str(row.zone)
    elif kind == 'population':
        name = row.population
        # Administrator populations (118.7) carry more impact than ordinary users.
        level = 4 if 'admin' in (row.population or '').lower() else 3
    elif kind == 'remote_workers':
        name = 'Remote workers'
    return Scope(scope_id=row.scope_key, name=name, kind=kind, criticality=level,
                 exposure=SCOPE_EXPOSURE.get(kind, C.EXPOSURE_INTERNAL))
