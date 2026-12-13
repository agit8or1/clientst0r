"""URLs of the intelligence source administration and the capability
registry (119.4), included by threat_exposure.urls (module switch there)
before the area catch-all."""
from django.urls import path

from . import views_sources as v

urlpatterns = [
    path('intel/sources/', v.source_list, name='ti_sources'),
    path('intel/sources/add-builtin/', v.add_builtin, name='ti_sources_add_builtin'),
    path('intel/sources/setup/<slug:key>/', v.source_setup, name='ti_source_setup'),
    path('intel/sources/hosts/', v.host_add, name='ti_host_add'),
    path('intel/sources/hosts/<int:pk>/remove/', v.host_remove, name='ti_host_remove'),
    path('intel/sources/<int:pk>/', v.source_detail, name='ti_source'),
    path('intel/sources/<int:pk>/toggle/', v.source_toggle, name='ti_source_toggle'),
    path('intel/sources/<int:pk>/test/', v.source_test, name='ti_source_test'),
    path('settings/capabilities/', v.capability_list, name='ti_capabilities'),
    path('settings/capabilities/sync/', v.capability_sync, name='ti_capabilities_sync'),
    path('settings/capabilities/<int:pk>/live/', v.capability_live, name='ti_capability_live'),
    path('settings/capabilities/adapters/<str:key>/', v.adapter_toggle, name='ti_adapter_toggle'),
]
