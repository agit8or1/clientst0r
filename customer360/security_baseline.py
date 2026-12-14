"""116.42 Suggested security checklist.

* ``effective_baseline()`` — the MSP-wide suggestion for every control area:
  a stored SecurityBaselineSuggestion row where staff changed it, otherwise the
  shipped DEFAULT_BASELINE (areas missing from it are not suggested).
* ``checklist(rows, baseline)`` — the suggested items of one customer with the
  state read from the existing control data (security_profile.profile_rows):
  verified, approved exception, configured, gap, not started / unknown, or
  set aside by the customer (not required, not applicable). Nothing is stored.
* ``apply_suggestions(org, user)`` — records each suggestion as an MSP-standard
  requirement where the customer's requirement is still unknown. It never
  overwrites a requirement somebody set and never touches the configured or
  verified state.

Who may do what: the baseline is readable by MSP staff and changeable by
superusers and holders of ``org_manage_settings`` (the administration settings
permission, as for the technology standard defaults). The checklist follows the
Security tab's own rule (customer360.secbak_access).
"""
from __future__ import annotations

from dataclasses import dataclass

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction

from .models import SecurityBaselineSuggestion, SecurityControl
from .models.security import AREA_HELP, DEFAULT_BASELINE, LEVEL_RECOMMENDED, SECURITY_AREAS

SC = SecurityControl
SETTINGS_PERM = 'org_manage_settings'


# -- access ---------------------------------------------------------------------------

def is_staff(user) -> bool:
    from psa.visibility import is_msp_staff
    return bool(user.is_authenticated and is_msp_staff(user))


def can_edit_baseline(user) -> bool:
    if not is_staff(user):
        return False
    if user.is_superuser:
        return True
    from accounts.permission_utils import user_has_perm
    return bool(user_has_perm(user, SETTINGS_PERM))


# -- baseline -------------------------------------------------------------------------

@dataclass
class Suggestion:
    area: str
    label: str
    help: str
    suggested: bool
    level: str
    guidance: str
    customized: bool            # a stored row (changed on the baseline page)
    default: tuple              # (suggested, level, guidance) shipped with the product
    row: object = None

    @property
    def level_label(self):
        return 'Required' if self.level == SC.REQ_REQUIRED else 'Recommended'

    @property
    def differs_from_default(self):
        return self.customized and (self.suggested, self.level, self.guidance) != self.default


def default_for(area):
    return DEFAULT_BASELINE.get(area, (False, LEVEL_RECOMMENDED, ''))


def effective_baseline() -> list:
    stored = {s.area: s for s in SecurityBaselineSuggestion.objects.all()}
    out = []
    for key, label, _d in SECURITY_AREAS:
        default = default_for(key)
        row = stored.get(key)
        suggested, level, guidance = (row.suggested, row.level, row.guidance) if row else default
        out.append(Suggestion(area=key, label=label, help=AREA_HELP[key], suggested=suggested, level=level,
                              guidance=guidance, customized=row is not None, default=default, row=row))
    return out


# -- per-customer checklist -------------------------------------------------------------

# state -> (label, tone)
STATES = {
    'verified': ('Verified', 'done'),
    'exception': ('Approved exception', 'warn'),
    'configured': ('Configured, not verified', 'open'),
    'gap': ('Gap', 'danger'),
    'not_started': ('Not started / unknown', 'neutral'),
    'not_required': ('Not required for this customer', 'neutral'),
    'not_applicable': ('Not applicable', 'neutral'),
}
DONE_STATES = frozenset({'verified', 'exception'})
SET_ASIDE_STATES = frozenset({'not_required', 'not_applicable'})
GAP_POSTURES = frozenset({'not_configured', 'non_compliant', 'configured_observed_gap', 'attention'})
IN_PROGRESS_POSTURES = frozenset({'verified_partial', 'verification_expired', 'configured_not_observed',
                                  'configured_observed', 'configured_stale'})


def item_state(row) -> str:
    """The checklist state of one security_profile.ControlRow."""
    ctl = row.control
    if row.posture == 'verified_compliant':
        return 'verified'
    if row.exceptions:
        return 'exception'
    if ctl is not None and ctl.requirement == SC.REQ_NOT_REQUIRED:
        return 'not_required'
    if ctl is not None and ctl.configured_state == SC.CFG_NOT_APPLICABLE:
        return 'not_applicable'
    if row.posture in GAP_POSTURES:
        return 'gap'
    if row.posture in IN_PROGRESS_POSTURES or (
            ctl is not None and ctl.configured_state in (SC.CFG_CONFIGURED, SC.CFG_PARTIAL)):
        return 'configured'
    return 'not_started'


@dataclass
class ChecklistItem:
    suggestion: Suggestion
    row: object                 # security_profile.ControlRow
    state: str

    @property
    def state_label(self):
        return STATES[self.state][0]

    @property
    def state_tone(self):
        return STATES[self.state][1]

    @property
    def control(self):
        return self.row.control

    @property
    def requirement_known(self):
        return self.row.control is not None and self.row.control.requirement != SC.REQ_UNKNOWN

    @property
    def from_msp_standard(self):
        return self.requirement_known and self.row.control.requirement_source == 'msp_standard'

    @property
    def differs(self):
        """The customer's recorded requirement is not the suggested level."""
        return self.requirement_known and self.row.control.requirement != self.suggestion.level

    @property
    def can_apply(self):
        return not self.requirement_known


def checklist(rows, baseline=None) -> dict:
    baseline = baseline if baseline is not None else effective_baseline()
    by_area = {r.area: r for r in rows}
    items = [ChecklistItem(suggestion=s, row=by_area[s.area], state=item_state(by_area[s.area]))
             for s in baseline if s.suggested and s.area in by_area]
    counts = {k: 0 for k in STATES}
    for it in items:
        counts[it.state] += 1
    applicable = len(items) - sum(counts[k] for k in SET_ASIDE_STATES)
    done = sum(counts[k] for k in DONE_STATES)
    return {
        'items': items,
        'counts': counts,
        'total': len(items),
        'applicable': applicable,
        'done': done,
        'set_aside': sum(counts[k] for k in SET_ASIDE_STATES),
        'percent': round(100 * done / applicable) if applicable else 0,
        'to_apply': sum(1 for it in items if it.can_apply),
    }


# -- apply ----------------------------------------------------------------------------

def apply_suggestions(org, user) -> dict:
    """Record every suggested area as an MSP-standard requirement where the
    customer's requirement is unknown. Returns {'created': [...], 'updated':
    [...], 'kept': [...], 'refused': [...]} (area keys)."""
    result = {'created': [], 'updated': [], 'kept': [], 'refused': []}
    for s in effective_baseline():
        if not s.suggested:
            continue
        try:
            with transaction.atomic():
                ctl = (SecurityControl.objects.select_for_update()
                       .filter(organization=org, area=s.area).first())
                if ctl is not None and ctl.requirement != SC.REQ_UNKNOWN:
                    result['kept'].append(s.area)
                    continue
                is_new = ctl is None
                if is_new:
                    ctl = SecurityControl(organization=org, area=s.area, created_by=user)
                ctl.requirement = s.level
                ctl.requirement_source = 'msp_standard'
                if not ctl.required_level and s.guidance:
                    ctl.required_level = s.guidance[:255]
                ctl.updated_by = user
                ctl.save()
        except (PermissionDenied, IntegrityError):
            # Customer change rules (116.29) protect the security fields, or a concurrent save won.
            result['refused'].append(s.area)
            continue
        result['created' if is_new else 'updated'].append(s.area)
    return result
