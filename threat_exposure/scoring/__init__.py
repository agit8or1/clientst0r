"""Threat & Exposure Assessment scoring engine (Phase 118.3).

Pure, deterministic and versioned. No Django models, no database, no clock: callers pass plain dataclasses and
the time (`AssessmentInputs.as_of`). Higher score = higher risk. See docs/threat_exposure/SCORING.md.

    from threat_exposure.scoring import compute, project, compare, explain, AssessmentInputs, ControlResult
"""

from . import constants
from .analysis import apply_changes, compare, explain, project
from .config import DEFAULT_MODEL, OverrideRule, ScoringModel
from .engine import apply_adjustment, band_for, compute, direction, inputs_fingerprint, round_score
from .inputs import (
    AssessmentInputs, CategoryApplicability, ControlResult, CustomerProfile, Finding, Incident, Scope,
    ScoreAdjustment, ThreatIntelMatch,
)
from .results import (
    AssessmentResult, CategoryScore, CellScore, ChangeDirection, Comparison, ControlExplanation,
    FindingExplanation, IntelContribution, OverrideTrigger, Projection, ProposedChange, Recommendation, ScopeScore,
)

__all__ = [
    'constants', 'compute', 'project', 'compare', 'explain', 'apply_changes', 'direction', 'band_for',
    'round_score', 'inputs_fingerprint', 'apply_adjustment', 'ScoreAdjustment', 'ScoringModel', 'OverrideRule', 'DEFAULT_MODEL', 'AssessmentInputs', 'CustomerProfile', 'Scope',
    'CategoryApplicability', 'ControlResult', 'Finding', 'Incident', 'ThreatIntelMatch', 'AssessmentResult',
    'CategoryScore', 'CellScore', 'ScopeScore', 'ControlExplanation', 'FindingExplanation', 'OverrideTrigger',
    'IntelContribution', 'Recommendation', 'ChangeDirection', 'Comparison', 'ProposedChange', 'Projection',
]
