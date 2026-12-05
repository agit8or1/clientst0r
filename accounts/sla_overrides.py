"""Writing a customer's per-priority SLA overrides (Organization.sla_overrides).

Shared by the customer's SLA overrides page (accounts:organization_sla_overrides)
and the onboarding wizard's SLA step, so both edit the map the same way:

* the submitted fields cover the priorities that exist; an entry for a priority
  code no priority has any more is kept as it is;
* a blank field means no override for that target (the ticket gets the parent
  customer's value, else the contract, else the priority default —
  psa.sla.compute_due_dates); a priority with both fields blank has no entry;
* a change is saved and audited (``organization.sla_overrides_changed`` with
  before/after); an unchanged submit writes nothing.
"""
from __future__ import annotations

AUDIT_EVENT = 'organization.sla_overrides_changed'


def current(org):
    """The customer's override map as a plain dict (a copy)."""
    return dict(org.sla_overrides) if isinstance(org.sla_overrides, dict) else {}


def merged(org, priorities, values):
    """The new override map: `values` maps ``response_<code>`` /
    ``resolution_<code>`` to positive minutes (or None/blank) for each of
    `priorities`; entries for other codes are kept."""
    known = set()
    for p in priorities:
        known.update({p.code, (p.code or '').lower()})
    out = {k: v for k, v in current(org).items() if k not in known}
    for p in priorities:
        entry = {}
        for key in ('response', 'resolution'):
            value = values.get(f'{key}_{p.code}')
            if value:
                entry[f'{key}_minutes'] = value
        if entry:
            out[p.code] = entry
    return out


def save(org, after, *, request=None, actor=None):
    """Store `after` and audit the change with before/after. Returns False (and
    writes nothing) when it equals the current map."""
    before = current(org)
    if after == before:
        return False
    from .role_audit import record
    org.sla_overrides = after
    org.save(update_fields=['sla_overrides', 'updated_at'])
    record(AUDIT_EVENT, target_type='organization', target_id=org.pk, target_repr=org.name, organization=org,
           request=request, actor=actor, before={'sla_overrides': before}, after={'sla_overrides': after},
           description=f'SLA overrides of {org.name} changed')
    return True
