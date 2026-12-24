"""Network topology data API, mounted at /api/topology/v1/ (namespace `topology_api`)."""
from django.urls import path

from . import api_topology as v

app_name = 'topology_api'

urlpatterns = [
    path('', v.RootView.as_view(), name='root'),
    path('organizations/<int:org_id>/locations/<int:location_id>/<str:endpoint>/',
         v.RowsView.as_view(), name='rows'),
]
