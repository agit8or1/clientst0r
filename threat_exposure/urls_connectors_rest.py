"""URLs of the generic REST pull and webhook connectors (119.21), included by
threat_exposure.urls (module switch there) before the area catch-all."""
from django.urls import path

from . import views_connectors_rest as v

urlpatterns = [
    path('intel/connectors/rest/', v.connector_list, name='ti_connectors_rest'),
    path('intel/connectors/rest/new/', v.connector_new, name='ti_connector_rest_new'),
    path('intel/connectors/rest/<int:pk>/', v.connector_detail, name='ti_connector_rest'),
    path('intel/connectors/rest/<int:pk>/toggle/', v.connector_toggle, name='ti_connector_rest_toggle'),
    path('intel/connectors/rest/<int:pk>/test/', v.connector_test, name='ti_connector_rest_test'),
    path('intel/connectors/rest/<int:pk>/run/', v.connector_run, name='ti_connector_rest_run'),
    path('intel/connectors/rest/<int:pk>/rotate/', v.connector_rotate, name='ti_connector_rest_rotate'),
    path('intel/connectors/hooks/<str:token>/', v.connector_hook, name='ti_connector_hook'),
]
