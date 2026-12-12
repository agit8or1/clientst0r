"""URLs of threat intelligence correlation (118.25), included by
threat_exposure.urls (gated by the module switch there) before the area
catch-all."""
from django.urls import path, re_path

from . import views_intel as v

urlpatterns = [
    path('intel/affected/', v.affected, name='intel_affected'),
    path('intel/advisories/', v.advisory_list, name='intel_advisories'),
    path('intel/advisories/new/', v.advisory_edit, name='intel_advisory_new'),
    path('intel/advisories/<int:pk>/', v.advisory_edit, name='intel_advisory_edit'),
    path('intel/advisories/import/', v.advisory_import, name='intel_advisory_import'),
    path('intel/advisories/import-vulnerabilities/', v.advisory_import_vulnerabilities,
         name='intel_import_vulnerabilities'),
    path('<int:org_id>/intel/', v.customer, name='intel_customer'),
    path('<int:org_id>/intel/correlate/', v.correlate, name='intel_correlate'),
    re_path(r'^(?P<org_id>\d+)/intel/(?P<pk>\d+)/(?P<action>[a-z]+)/$', v.match_action, name='intel_match_action'),
]
