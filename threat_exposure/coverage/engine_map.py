"""The scoring-engine inputs the identity, endpoint, email and cloud rows
produce (118.3 engine, threat_exposure.scoring). The full adapter for every
category is 118.24; this maps the rows of these areas so their effect on the
score can be shown and tested: each ControlAssessment through
``to_control_result()``, approved category-level not-applicable decisions as
``CategoryApplicability``, and asset and population rows as ``Scope`` records (servers and
administrator populations at criticality 4)."""
from __future__ import annotations

from django.utils import timezone

from ..scoring import AssessmentInputs, CategoryApplicability, Scope
from ..scoring import constants as C
from .capture import AREAS, active_category_na


def categories_for(area_slugs=None):
    slugs = area_slugs or list(AREAS)
    return tuple(c for s in slugs for c in AREAS[s].categories)


def control_results(org, categories, as_of=None):
    from ..models import ControlAssessment
    as_of = as_of or timezone.now()
    rows = (ControlAssessment.objects.filter(organization=org, control__category__in=categories,
                                             control__is_active=True).select_related('control'))
    return [r.to_control_result(as_of=as_of) for r in rows]


def build_inputs(org, area_slugs=None, as_of=None):
    from ..models import ControlAssessment, ControlDefinition
    as_of = as_of or timezone.now()
    cats = categories_for(area_slugs)
    controls = tuple(control_results(org, cats, as_of))
    scopes = {}
    for r in (ControlAssessment.objects.filter(organization=org, control__category__in=cats)
              .exclude(scope_kind='customer').select_related('asset')):
        if r.scope_key in scopes:
            continue
        if r.scope_kind == 'asset' and r.asset is not None:
            scopes[r.scope_key] = Scope(scope_id=r.scope_key, name=r.asset.name, kind='asset',
                                        criticality=4 if r.asset.asset_type == 'server' else 3,
                                        exposure=C.EXPOSURE_INTERNAL)
        elif r.scope_kind == 'population':
            admin = 'admin' in r.population.lower()
            scopes[r.scope_key] = Scope(scope_id=r.scope_key, name=r.population, kind='population',
                                        criticality=4 if admin else 3, exposure=C.EXPOSURE_INTERNAL)
    scopes = list(scopes.values())
    na = active_category_na(org, cats)
    applicability = tuple(CategoryApplicability(c, applicable=False, justification=row.justification,
                                                approved_by=str(row.approved_by or ''))
                          for c, row in na.items())
    expected = {c: ControlDefinition.objects.filter(category=c, is_active=True).count() for c in cats}
    return AssessmentInputs(scopes=tuple(scopes), controls=controls, applicability=applicability,
                            expected_controls=expected, as_of=as_of)
