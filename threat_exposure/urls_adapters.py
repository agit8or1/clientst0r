"""URLs of the integration adapters (118.24), included by threat_exposure.urls
(gated by the module switch there) before the area catch-all."""
from django.urls import path

from . import views_adapters as v

urlpatterns = [
    path('settings/adapters/', v.registry, name='adapters_registry'),
    path('<int:org_id>/integrations/', v.status, name='adapters_status'),
    path('<int:org_id>/integrations/refresh/', v.refresh, name='adapters_refresh'),
    path('<int:org_id>/integrations/conflicts/', v.conflict_list, name='adapters_conflicts'),
    path('<int:org_id>/integrations/conflicts/<int:pk>/', v.conflict_detail, name='adapters_conflict'),
    path('<int:org_id>/integrations/controls/<int:pk>/', v.control_evidence, name='adapters_control'),
]
