"""Capture, pre-fill and engine inputs of the backup, monitoring and
governance areas (118.12-118.14).

Contract with the scoring adapter (threat_exposure/inputs.py; documented in
docs/threat_exposure/ARCHITECTURE.md section 3, "Inputs from 118.12-118.14").
Each function is a pure read for one customer and never calls out:

    engine_incidents(org)      -> tuple[scoring.Incident]
    engine_applicability(org)  -> tuple[scoring.CategoryApplicability]   approved category N/A only
                                                                  (threat_exposure.applicability)
    governance_factors(org)    -> governance.GovernanceFactors

The backup and monitoring control answers themselves are ordinary
ControlAssessment rows (ControlAssessment.to_control_result()); nothing extra
is needed to score them.
"""


def engine_incidents(org):
    from .monitoring import engine_incidents as _f
    return _f(org)


def engine_applicability(org):
    from ..applicability import engine_applicability as _f
    return _f(org)


def governance_factors(org, today=None):
    from .governance import governance_factors as _f
    return _f(org, today=today)
