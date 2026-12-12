"""URLs of the findings pages (118.17), included by threat_exposure.urls
(gated by the module switch there) before the area catch-all."""
from django.urls import path, re_path

from . import views_findings as v

urlpatterns = [
    path('findings/', v.finding_list_all, name='finding_list_all'),
    path('<int:org_id>/findings/', v.findings_home, name='findings_home'),
    path('<int:org_id>/findings/new/', v.finding_edit, name='finding_new'),
    path('<int:org_id>/findings/generate/', v.findings_generate_now, name='findings_generate'),
    path('<int:org_id>/findings/<int:pk>/', v.finding_detail, name='finding_detail'),
    path('<int:org_id>/findings/<int:pk>/edit/', v.finding_edit, name='finding_edit'),
    re_path(r'^(?P<org_id>\d+)/findings/(?P<pk>\d+)/(?P<action>[a-z]+)/$', v.finding_action,
            name='finding_action'),
]
