"""The identity, endpoint, email and cloud slice of the engine inputs (118.7,
118.8, 118.10, 118.11).

There is one adapter: ``threat_exposure.inputs.build_inputs``. It already maps
every ControlAssessment row of these areas through ``to_control_result()``
(coverage numerator / denominator, protection ladder, enforcement, evidence),
gives asset rows of servers and administrator populations criticality 4, and
passes approved category not-applicable decisions. This module only narrows
that result to the categories of some areas, so an area page or test can show
the effect of its own rows. Incidents and threat intelligence are customer-wide
and are left out of the slice. Endpoint finding candidates are never engine
inputs (118.17 turns them into findings).
"""
from __future__ import annotations

from dataclasses import replace

from .capture import AREAS


def categories_for(area_slugs=None):
    slugs = area_slugs or list(AREAS)
    return tuple(c for s in slugs for c in AREAS[s].categories)


def build_inputs(org, area_slugs=None, as_of=None):
    from ..inputs import build_inputs as full_inputs
    cats = set(categories_for(area_slugs))
    inputs = full_inputs(org, as_of)
    controls = tuple(c for c in inputs.controls if c.category in cats)
    used = {c.scope_id for c in controls if c.scope_id}
    return replace(
        inputs,
        controls=controls,
        scopes=tuple(s for s in inputs.scopes if s.scope_id in used),
        findings=tuple(f for f in inputs.findings if f.category in cats),
        incidents=(), intel=(),
        applicability=tuple(a for a in inputs.applicability if a.category in cats),
        expected_controls={k: v for k, v in inputs.expected_controls.items() if k in cats})
