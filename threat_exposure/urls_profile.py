"""URLs of the business risk profile (118.4), the external exposure
inventory (118.5) and the engine adapter actions. Included by
threat_exposure.urls, so every route is gated by the module switch."""
from django.urls import path

from . import views_exposure as ex
from . import views_profile as pr

urlpatterns = [
    path('<int:org_id>/profile/', pr.profile_overview, name='profile'),
    path('<int:org_id>/profile/edit/', pr.profile_edit, name='profile_edit'),
    path('<int:org_id>/profile/data/<slug:key>/', pr.classification_edit, name='profile_classification'),
    path('<int:org_id>/profile/criticality/', pr.criticality, name='profile_criticality'),
    path('<int:org_id>/profile/dependencies/', pr.dependencies, name='profile_dependencies'),
    path('<int:org_id>/profile/processes/new/', pr.process_edit, name='profile_process_new'),
    path('<int:org_id>/profile/processes/<int:pk>/', pr.process_edit, name='profile_process_edit'),
    path('<int:org_id>/profile/processes/<int:pk>/delete/', pr.process_delete, name='profile_process_delete'),
    path('<int:org_id>/profile/applicability/', pr.applicability, name='profile_applicability'),
    path('<int:org_id>/prefill/', pr.prefill_all, name='prefill'),
    path('<int:org_id>/recalculate/', pr.recalculate_now, name='recalculate'),
    path('<int:org_id>/exposure/', ex.exposure_list, name='exposure_list'),
    path('<int:org_id>/exposure/export.csv', ex.exposure_export, name='exposure_export'),
    path('<int:org_id>/exposure/new/', ex.service_create, name='service_create'),
    path('<int:org_id>/exposure/<int:pk>/', ex.service_detail, name='service_detail'),
    path('<int:org_id>/exposure/<int:pk>/edit/', ex.service_edit, name='service_edit'),
    path('<int:org_id>/exposure/<int:pk>/safeguards/', ex.service_safeguards, name='service_safeguards'),
    path('<int:org_id>/exposure/<int:pk>/archive/', ex.service_archive, name='service_archive'),
    path('templates/<int:pk>/controls/', pr.template_controls, name='template_controls'),
    path('templates/<int:pk>/duplicate/', pr.template_duplicate, name='template_duplicate'),
]
