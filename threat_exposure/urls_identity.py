"""Routes of the identity, endpoint, email and cloud areas (118.7, 118.8,
118.10, 118.11), included from threat_exposure/urls.py inside its module
gate. <area> is one of identity, endpoint, email, cloud."""
from django.urls import path

from . import views_identity as v

AREA = '<int:org_id>/<slug:area>/'

urlpatterns = [
    path('endpoint-freshness/', v.endpoint_freshness, name='endpoint_freshness'),
    path('<int:org_id>/endpoint/protection/new/', v.protection_edit, name='protection_new'),
    path('<int:org_id>/endpoint/protection/<int:pk>/', v.protection_edit, name='protection_edit'),
    path('<int:org_id>/email/profile/', v.email_profile, name='email_profile'),
    path(AREA, v.area_page, name='area'),
    path(AREA + 'refresh/', v.refresh_area, name='area_refresh'),
    path(AREA + 'coverage/', v.coverage_add, name='coverage_add'),
    path(AREA + 'not-applicable/', v.category_na, name='category_na'),
    path(AREA + 'control/<slug:control_key>/', v.control_edit, name='control_edit'),
]
