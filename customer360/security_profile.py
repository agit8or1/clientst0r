"""116.17 Security and compliance profile: the per-area view and the section.

`profile_rows(org)` returns one row per control area with the five states
kept apart — required policy, documented / configured state, observed state,
verified compliance — and an overall reading derived from them. "Verified
compliant" is the only reading that says compliant, and only while the
verification has not expired; unknown, configured-only, observed-only and
expired verifications never read as compliant.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from django.urls import reverse
from django.utils import timezone

from . import secbak_access, security_observed as so
from .models import SecurityAssessment, SecurityControl, SecurityException
from .models.security import AREA_HELP, SECURITY_AREAS

SC = SecurityControl

# posture key -> (label, tone)
POSTURES = {
    'unknown': ('Unknown', 'neutral'),
    'observed_only': ('Observed — not documented or verified', 'open'),
    'required_unknown': ('Required — configuration unknown', 'warn'),
    'not_configured': ('Not configured', 'danger'),
    'not_applicable': ('Not applicable', 'neutral'),
    'configured_not_observed': ('Configured — not observed', 'open'),
    'configured_observed': ('Configured and observed — not verified', 'open'),
    'configured_observed_gap': ('Configured — observed gap', 'danger'),
    'configured_stale': ('Configured — observed data stale', 'warn'),
    'verification_expired': ('Verification expired — not verified', 'warn'),
    'non_compliant': ('Verified not compliant', 'danger'),
    'verified_partial': ('Verified partly compliant', 'warn'),
    'attention': ('Verified earlier — newer observation shows a gap', 'warn'),
    'verified_compliant': ('Verified compliant', 'done'),
}
COMPLIANT_POSTURES = frozenset({'verified_compliant'})


@dataclass
class ControlRow:
    area: str
    label: str
    help: str
    control: object = None                      # SecurityControl or None (nothing recorded: unknown)
    observations: list = field(default_factory=list)
    exceptions: list = field(default_factory=list)  # active ones
    related: list = field(default_factory=list)
    posture: str = 'unknown'
    verification_expired: bool = False
    verification: object = None                 # record verification (116.1), when the row exists

    @property
    def posture_label(self):
        return POSTURES[self.posture][0]

    @property
    def posture_tone(self):
        return POSTURES[self.posture][1]

    @property
    def is_compliant(self):
        return self.posture in COMPLIANT_POSTURES

    @property
    def has_observation(self):
        return bool(self.observations)


def posture_for(control, observations, now=None) -> tuple[str, bool]:
    """(posture key, verification expired?) from one control and its observations."""
    now = now or timezone.now()
    obs_statuses = {o.status for o in observations}
    if control is None:
        return ('observed_only' if observations else 'unknown'), False
    expired = control.verification_expired(now)
    result = control.verification_result
    if result != SC.VER_UNVERIFIED and control.verified_at is not None:
        if expired:
            return 'verification_expired', True
        if result == SC.VER_COMPLIANT:
            newer_gap = any(o.status == so.GAP and o.observed_at and o.observed_at > control.verified_at
                            for o in observations)
            return ('attention' if newer_gap else 'verified_compliant'), False
        if result == SC.VER_PARTIAL:
            return 'verified_partial', False
        return 'non_compliant', False
    cfg = control.configured_state
    if cfg in (SC.CFG_CONFIGURED, SC.CFG_PARTIAL):
        if not observations:
            return 'configured_not_observed', False
        if so.GAP in obs_statuses:
            return 'configured_observed_gap', False
        if so.OBSERVED in obs_statuses:
            return 'configured_observed', False
        return 'configured_stale', False
    if cfg == SC.CFG_NOT_CONFIGURED:
        return 'not_configured', False
    if cfg == SC.CFG_NOT_APPLICABLE:
        return 'not_applicable', False
    if control.requirement in (SC.REQ_REQUIRED, SC.REQ_RECOMMENDED):
        return 'required_unknown', False
    return ('observed_only' if observations else 'unknown'), False


def profile_rows(org, now=None, *, with_observations=True):
    now = now or timezone.now()
    today = timezone.localdate()
    controls = {c.area: c for c in SecurityControl.objects.filter(organization=org)
                .select_related('verified_by', 'configured_by', 'evidence_document')}
    observations = so.observations_for(org, now) if with_observations else {}
    related = so.related_for(org)
    active = {}
    for exc in (SecurityException.objects.filter(organization=org, revoked_at__isnull=True, expires_on__gte=today)
                .select_related('approver_contact')):
        active.setdefault(exc.area, []).append(exc)
    from .verification import verifications_for
    infos = verifications_for(list(controls.values()), now) if controls else {}
    rows = []
    for key, label, _d in SECURITY_AREAS:
        ctl = controls.get(key)
        obs = observations.get(key, [])
        posture, expired = posture_for(ctl, obs, now)
        rows.append(ControlRow(area=key, label=label, help=AREA_HELP[key], control=ctl, observations=obs,
                               exceptions=active.get(key, []), related=related.get(key, []), posture=posture,
                               verification_expired=expired,
                               verification=infos.get(ctl.pk) if ctl is not None else None))
    return rows


def summary(rows):
    counts = {'verified_compliant': 0, 'unknown': 0, 'gaps': 0, 'not_verified': 0}
    for r in rows:
        if r.posture == 'verified_compliant':
            counts['verified_compliant'] += 1
        elif r.posture == 'unknown':
            counts['unknown'] += 1
        if r.posture in ('not_configured', 'configured_observed_gap', 'non_compliant', 'attention'):
            counts['gaps'] += 1
        if not r.is_compliant and r.posture not in ('unknown', 'not_applicable'):
            counts['not_verified'] += 1
    return counts


# -- section (customer page, ?tab=security) ------------------------------------------------

def visible(request, org):
    """Cheap: memoized permission checks plus at most one exists()."""
    if not secbak_access.can_view_security(request, org):
        return False
    if secbak_access.can_edit_security(request, org):
        return True
    return SecurityControl.objects.filter(organization=org).exists() or bool(
        (vault_incidents(request, org) or {}).get('count'))


def vault_incidents(request, org):
    """Open vault security incidents of this customer (151.13), for users
    holding vault_security_view here; None otherwise. Memoized per request."""
    memo = getattr(request, '_c360_vault_incidents', None)
    if memo is None:
        memo = {}
        try:
            request._c360_vault_incidents = memo
        except Exception:  # noqa: BLE001
            pass
    key = getattr(org, 'pk', None)
    if key not in memo:
        try:
            from vault.detection import customer_open_incidents
            memo[key] = customer_open_incidents(request.user, org)
        except Exception:  # noqa: BLE001 - the count never breaks the customer page
            memo[key] = None
    return memo[key]


def section_context(request, org):
    if not secbak_access.can_view_security(request, org):
        return {}
    now = timezone.now()
    rows = profile_rows(org, now)
    today = timezone.localdate()
    exceptions = list(SecurityException.objects.filter(organization=org)
                      .select_related('approver_contact').order_by('revoked_at', '-expires_on')[:50])
    from .security_baseline import checklist
    return {
        'organization': org,
        'rows': rows,
        'counts': summary(rows),
        'checklist': checklist(rows),  # 116.42
        'exceptions': [{'exc': e, 'status': e.status(today)} for e in exceptions],
        'assessments': list(SecurityAssessment.objects.filter(organization=org)
                            .select_related('document')[:20]),
        'can_edit': secbak_access.can_edit_security(request, org),
        'return_to': reverse('accounts:organization_detail', args=[org.pk]) + '?tab=security',
        'now': now,
        'vault_incidents': vault_incidents(request, org),
    }
