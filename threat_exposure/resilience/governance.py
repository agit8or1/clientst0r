"""118.14 Physical, third-party and human risk, and governance: pre-fill and
the governance factors the scoring adapter reads.

Pre-fill reuses existing records only: Customer 360 physical security systems
(door access control, video surveillance) and location facility notes,
customer vendor accounts with their verification state (116.41), the
business risk profile (cyber insurance), Customer 360 security assessments
and exceptions, the disaster recovery plan's business continuity document,
the support policy's change approval rules and compliance framework
enrolment. There are no training or policy acknowledgement records in
Clientst0r yet, so those controls stay unknown until a technician answers
them; the awareness training, cyber insurance and regulatory areas of the
Customer 360 security profile are read by the adapter (118.24) through
``ControlDefinition.customer360_area`` and are not pre-filled here, so nothing
is counted twice.

`governance_factors(org)` is the contract with the adapter
(threat_exposure/inputs.py, see ARCHITECTURE.md section 3): applicability
facts this area can establish, regulated / insured status, the review
interval with its reasons, controls that become required, and a data
sensitivity floor. Governance itself is not a weighted category; it changes
which controls apply, how much they matter and how often the customer is
reassessed (section 15).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

from django.utils import timezone

from .. import vocab
from .capture import Suggestion

REGULATED_REVIEW_DAYS = 180
INSURANCE_RENEWAL_LEAD_DAYS = 60
HIGHEST_SENSITIVITY_CLASSES = frozenset({'phi', 'payment_card', 'government'})
REVIEW_SCHEDULE_CONTROL = 'governance-security-review-schedule'
RISK_ASSESSMENT_MAX_AGE_DAYS = 365


@dataclass(frozen=True)
class GovernanceFactors:
    """What governance and the profile change about a customer's assessment.

    facts                     applicability facts (vocab.APPLICABILITY_FACTS) this area can establish:
                              True / False / None (unknown keeps a control applicable)
    regulated                 True when a regulation, a regulated data class or a compliance framework
                              enrolment is on record; None when nothing is known
    regulations               the names on record
    cyber_insurance           BusinessProfile.has_cyber_insurance (None = unknown)
    insurance_renewal         the renewal date, if recorded
    review_interval_days      how often the customer must be reassessed (the shortest that applies)
    review_reasons            why, one entry per rule that applied
    next_review_due           the date the next review is due (None = never assessed): the stored
                              Assessment.next_review_on when set, else computed_review_due
    computed_review_due       last completed assessment + review_interval_days, moved to 60 days before a
                              recorded cyber insurance renewal when that is sooner (None = never assessed);
                              recalc.apply_review_schedule writes it to Assessment.next_review_on
    required_controls         control keys that become required (they count as expected for completeness)
    data_sensitivity_floor    1..5 minimum for CustomerProfile.data_sensitivity (None = no floor)
    sources                   the records read ({type, id, label})
    """
    facts: dict = field(default_factory=dict)
    regulated: Optional[bool] = None
    regulations: tuple = ()
    cyber_insurance: Optional[bool] = None
    insurance_renewal: Optional[date] = None
    review_interval_days: int = 365
    review_reasons: tuple = ()
    next_review_due: Optional[date] = None
    computed_review_due: Optional[date] = None
    required_controls: tuple = ()
    data_sensitivity_floor: Optional[int] = None
    sources: tuple = ()


def _profile(org):
    from ..models import BusinessProfile
    return BusinessProfile.objects.filter(organization=org).select_related('industry_template').first()


def _vendor_accounts(org):
    from customer360.models import CustomerVendorAccount
    return list(CustomerVendorAccount.objects.filter(organization=org, is_active=True, archived=False)
                .select_related('vendor'))


def _facts(org):
    from customer360.models import LocationFacility
    from locations.models import Location
    facts = {}
    if Location.objects.filter(organization=org).exists():
        facts['has_locations'] = True
    if any((f.server_room or '').strip() or (f.network_closets or '').strip()
           for f in LocationFacility.objects.filter(organization=org).only('server_room', 'network_closets')):
        facts['has_server_room'] = True
    if _vendor_accounts(org):
        facts['has_vendors'] = True
    return facts


def _review_schedule_days(org):
    from ..models import ControlAssessment
    ca = ControlAssessment.objects.filter(organization=org, control__key=REVIEW_SCHEDULE_CONTROL,
                                          scope_kind='customer').first()
    if ca is None:
        return None
    try:
        days = int((ca.detail or {}).get('interval_days') or 0)
    except (TypeError, ValueError):
        return None
    return days if days > 0 else None


def governance_factors(org, today=None):
    """The governance factors of one customer (pure read, no writes)."""
    from compliance.models import OrganizationCompliance
    from ..models import Assessment, DataClassificationRecord, ThreatExposureSettings
    today = today or timezone.localdate()
    settings = ThreatExposureSettings.get()
    profile = _profile(org)
    sources = []

    regulations = list(profile.regulatory_requirements or []) if profile else []
    if profile and regulations:
        sources.append({'type': 'threat_exposure.BusinessProfile', 'id': profile.pk, 'label': 'Business profile'})
    enrolments = list(OrganizationCompliance.objects.filter(organization=org).select_related('framework'))
    for e in enrolments:
        regulations.append(e.framework.name)
        sources.append({'type': 'compliance.OrganizationCompliance', 'id': e.pk, 'label': e.framework.name[:120]})
    present = set(DataClassificationRecord.objects.filter(organization=org, present=True)
                  .values_list('classification', flat=True))
    regulated_classes = present & vocab.REGULATED_CLASSES
    regulated = True if (regulations or regulated_classes) else None
    floor = None
    if present & HIGHEST_SENSITIVITY_CLASSES:
        floor = 5
    elif regulated_classes:
        floor = 4

    insured = profile.has_cyber_insurance if profile else None
    renewal = profile.cyber_insurance_renewal if profile else None

    template = profile.industry_template if profile and profile.industry_template_id else None
    latest = Assessment.objects.filter(organization=org).select_related('template').order_by('-created_at').first()
    if template is None and latest is not None:
        template = latest.template
    candidates = [(int(settings.reassessment_interval_days or 365), 'Install reassessment interval')]
    if template is not None and template.review_interval_days:
        candidates.append((int(template.review_interval_days), f'Industry template "{template.name}"'))
    if regulated:
        candidates.append((REGULATED_REVIEW_DAYS, 'Regulated data or requirements on record'))
    schedule = _review_schedule_days(org)
    if schedule:
        candidates.append((schedule, 'Customer security review schedule'))
    interval = min(d for d, _r in candidates)
    reasons = tuple(r for d, r in candidates if d == interval)

    last = None
    if latest is not None:
        done = latest.approved_at or latest.completed_at
        last = done.date() if done else None
    computed = last + timedelta(days=interval) if last is not None else None
    renewal_due = (renewal - timedelta(days=INSURANCE_RENEWAL_LEAD_DAYS)
                   if insured and renewal and renewal >= today else None)
    if computed and renewal_due and renewal_due < computed:
        computed = renewal_due
    next_due = latest.next_review_on if latest is not None and latest.next_review_on else computed
    if next_due and renewal_due and renewal_due < next_due:
        next_due = renewal_due
    if renewal_due and next_due == renewal_due:
        reasons = reasons + ('Due before the cyber insurance renewal',)

    required = set()
    if template is not None:
        for key, opts in (template.control_overrides or {}).items():
            if isinstance(opts, dict) and opts.get('applicability') == 'required':
                required.add(key)
    try:
        from customer360.models import SecurityControl
        from ..models import ControlDefinition
        areas = set(SecurityControl.objects.filter(organization=org, requirement='required')
                    .values_list('area', flat=True))
        if areas:
            required |= set(ControlDefinition.objects.filter(customer360_area__in=areas, is_active=True)
                            .values_list('key', flat=True))
    except Exception:  # pragma: no cover - Customer 360 security profile is optional
        pass
    if regulated:
        required.add('governance-regulatory-requirements-identified')
    if insured:
        required.update({'governance-cyber-insurance', 'monitoring-cyber-insurance-notification-procedures'})

    return GovernanceFactors(
        facts=_facts(org), regulated=regulated, regulations=tuple(dict.fromkeys(regulations)),
        cyber_insurance=insured, insurance_renewal=renewal, review_interval_days=interval, review_reasons=reasons,
        next_review_due=next_due, computed_review_due=computed, required_controls=tuple(sorted(required)), data_sensitivity_floor=floor,
        sources=tuple(sources))


def suggestions(org, now=None):
    from customer360.models import AccessControlSystem, VideoSurveillanceSystem
    now = now or timezone.now()
    out = []

    # Physical security per location: documented systems covering the location.
    for model, key, label in ((AccessControlSystem, 'physical-door-access-control', 'Door access control system'),
                              (VideoSurveillanceSystem, 'physical-surveillance', 'Video surveillance system')):
        per_loc = {}
        for system in model.objects.filter(organization=org).prefetch_related('locations'):
            for loc in system.locations.all():
                if loc.organization_id == org.pk:
                    per_loc.setdefault(loc.pk, []).append(system)
        for loc_id, systems in per_loc.items():
            out.append(Suggestion(key, 'enabled_unverified',
                                  f'{label} documented: ' + ', '.join(s.name for s in systems[:3]) + '.', 'manual',
                                  [{'type': f'customer360.{model.__name__}', 'id': s.pk, 'label': s.name[:120]}
                                   for s in systems], scope_kind='location', location_id=loc_id))

    # Third-party: vendor inventory with its verification state (116.41).
    accounts = _vendor_accounts(org)
    if accounts:
        from customer360.verification import verifications_for
        infos = verifications_for(accounts)
        verified = [a for a in accounts if infos.get(a.pk) is not None and infos[a.pk].is_verified
                    and not infos[a.pk].stale]
        stale = [a for a in accounts if infos.get(a.pk) is not None and infos[a.pk].stale]
        if len(verified) == len(accounts):
            state = 'verified_effective'
        elif verified:
            state = 'partially_implemented'
        else:
            state = 'enabled_unverified'
        summary = (f'{len(accounts)} vendor accounts documented; {len(verified)} verified and current'
                   + (f', {len(stale)} with an expired verification' if stale else '') + '.')
        out.append(Suggestion('third-party-vendor-inventory', state, summary, 'manual',
                              [{'type': 'customer360.CustomerVendorAccount', 'id': a.pk, 'label': str(a)[:120]}
                               for a in accounts][:20], coverage_numerator=len(verified),
                              coverage_denominator=len(accounts)))
        with_end = [a for a in accounts if a.contract_end]
        if with_end:
            out.append(Suggestion('third-party-contractual-responsibilities',
                                  'enabled_unverified' if len(with_end) == len(accounts) else 'partially_implemented',
                                  f'Contract terms are documented for {len(with_end)} of {len(accounts)} vendor '
                                  'accounts.', 'manual',
                                  [{'type': 'customer360.CustomerVendorAccount', 'id': a.pk, 'label': str(a)[:120]}
                                   for a in with_end][:20]))

    # Governance.
    profile = _profile(org)
    if profile is not None and profile.has_cyber_insurance is not None:
        out.append(Suggestion('governance-cyber-insurance',
                              'enabled_unverified' if profile.has_cyber_insurance else 'missing',
                              ('Cyber insurance on record' + (f' with {profile.cyber_insurance_carrier}'
                                                              if profile.cyber_insurance_carrier else '') + '.')
                              if profile.has_cyber_insurance else 'The business profile records no cyber insurance.',
                              profile.provenance if profile.provenance in ('manual', 'customer_self_reported',
                                                                           'technician_verified') else 'manual',
                              [{'type': 'threat_exposure.BusinessProfile', 'id': profile.pk,
                                'label': 'Business profile'}]))
    from compliance.models import OrganizationCompliance
    enrolments = list(OrganizationCompliance.objects.filter(organization=org).select_related('framework'))
    if enrolments or (profile is not None and profile.regulatory_requirements):
        names = [e.framework.name for e in enrolments] + list(profile.regulatory_requirements if profile else [])
        out.append(Suggestion('governance-regulatory-requirements-identified', 'enabled_unverified',
                              'Regulatory requirements on record: ' + ', '.join(names[:6]) + '.', 'manual',
                              [{'type': 'compliance.OrganizationCompliance', 'id': e.pk,
                                'label': e.framework.name[:120]} for e in enrolments]))
    from customer360.models import SecurityAssessment, SecurityException
    latest = SecurityAssessment.objects.filter(organization=org).order_by('-assessed_on').first()
    if latest is not None:
        age = (now.date() - latest.assessed_on).days
        out.append(Suggestion('governance-risk-assessments',
                              'enabled_unverified' if age <= RISK_ASSESSMENT_MAX_AGE_DAYS else 'missing',
                              f'Last security assessment on {latest.assessed_on:%Y-%m-%d} by {latest.assessor}'
                              + ('' if age <= RISK_ASSESSMENT_MAX_AGE_DAYS else ' (more than a year ago)') + '.',
                              'manual', [{'type': 'customer360.SecurityAssessment', 'id': latest.pk,
                                          'label': str(latest.assessed_on)}]))
    exceptions = list(SecurityException.objects.filter(organization=org, revoked_at__isnull=True)[:20])
    if exceptions:
        out.append(Suggestion('governance-customer-approved-exceptions-documented', 'enabled_unverified',
                              f'{len(exceptions)} approved security exceptions are documented with approver and '
                              'expiry.', 'manual',
                              [{'type': 'customer360.SecurityException', 'id': e.pk, 'label': e.title[:120]}
                               for e in exceptions]))
    from customer360.models import DisasterRecoveryPlan
    bcp = DisasterRecoveryPlan.objects.filter(organization=org, is_active=True, bcp_document__isnull=False).first()
    if bcp is not None:
        out.append(Suggestion('governance-business-continuity-planning', 'enabled_unverified',
                              f'Business continuity document linked to "{bcp.name}".', 'manual',
                              [{'type': 'customer360.DisasterRecoveryPlan', 'id': bcp.pk, 'label': bcp.name[:120]}]))
    from customer360.models import SupportPolicy
    policy = SupportPolicy.objects.filter(organization=org, is_current=True).first()
    if policy is not None and (policy.change_approval or '').strip():
        out.append(Suggestion('governance-change-management', 'enabled_unverified',
                              'Change approval rules are documented in the support policy.', 'manual',
                              [{'type': 'customer360.SupportPolicy', 'id': policy.pk,
                                'label': f'Support policy v{policy.version}'}]))
    return out
