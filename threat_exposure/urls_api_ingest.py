"""URLs of the versioned threat intelligence ingestion API (119.22), mounted at
/api/threat-intel/v1/ by config.urls (namespace `ti_ingest_api`)."""
from django.urls import path

from . import api_ingest as v

app_name = 'ti_ingest_api'

urlpatterns = [
    path('', v.IngestRootView.as_view(), name='root'),
    path('sources/<slug:key>/<str:endpoint>/', v.IngestRecordsView.as_view(), name='records'),
]
