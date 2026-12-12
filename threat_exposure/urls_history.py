"""URLs of the history pages (118.18), included by threat_exposure.urls
(gated by the module switch there) before the area catch-all."""
from django.urls import path

from . import views_history as v

urlpatterns = [
    path('<int:org_id>/history/', v.history_home, name='history_home'),
    path('<int:org_id>/history/snapshots/new/', v.snapshot_new, name='snapshot_new'),
    path('<int:org_id>/history/snapshots/<int:pk>/', v.snapshot_detail, name='snapshot_detail'),
]
