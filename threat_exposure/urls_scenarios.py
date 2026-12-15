"""URLs of the threat scenarios (118.20) and the what-if remediation planner
(118.21), included by threat_exposure/urls.py inside its module gate, before
the identity catch-all <int:org_id>/<slug:area>/ (literal prefixes
`scenarios/` and `planner/`)."""
from django.urls import path

from . import views_planner as p
from . import views_scenarios as s

urlpatterns = [
    path('<int:org_id>/scenarios/', s.scenario_list, name='scenarios'),
    path('<int:org_id>/scenarios/<slug:key>/', s.scenario_detail, name='scenario_detail'),
    path('<int:org_id>/planner/', p.planner_home, name='planner'),
    path('<int:org_id>/planner/plans/<int:pk>/', p.plan_detail, name='plan_detail'),
    path('<int:org_id>/planner/plans/<int:pk>/convert/', p.plan_convert, name='plan_convert'),
    path('<int:org_id>/planner/plans/<int:pk>/status/', p.plan_status, name='plan_status'),
    path('<int:org_id>/planner/plans/<int:pk>/dependencies/', p.plan_dependency, name='plan_dependency'),
]
