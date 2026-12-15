"""URLs of the import builder (119.20: file connectors with field mapping and
safe transforms), included by threat_exposure.urls (module switch there)
before the area catch-all."""
from django.urls import path

from . import views_connectors as v

urlpatterns = [
    path('intel/imports/', v.import_list, name='ti_imports'),
    path('intel/imports/new/', v.import_new, name='ti_import_new'),
    path('intel/imports/findings/', v.findings_list, name='ti_import_findings'),
    path('intel/imports/templates/', v.template_list, name='ti_import_templates'),
    path('intel/imports/templates/<int:pk>/delete/', v.template_delete, name='ti_import_template_delete'),
    path('intel/imports/sources/<int:pk>/toggle/', v.source_toggle, name='ti_import_source_toggle'),
    path('intel/imports/<int:pk>/', v.import_run, name='ti_import_run'),
    path('intel/imports/<int:pk>/map/', v.import_map, name='ti_import_map'),
    path('intel/imports/<int:pk>/commit/', v.import_commit, name='ti_import_commit'),
    path('intel/imports/<int:pk>/errors.csv', v.import_errors_csv, name='ti_import_errors'),
]
