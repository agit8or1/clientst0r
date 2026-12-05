"""116.39 physical security URLs (included by customer360.urls)."""
from django.urls import path

from customer360 import views_physical_security as V

urlpatterns = [
    path('<int:org_id>/physical-security/<slug:kind>/new/', V.record_edit, name='physsec_create'),
    path('<int:org_id>/physical-security/<slug:kind>/<int:pk>/edit/', V.record_edit, name='physsec_edit'),
    path('<int:org_id>/physical-security/<slug:kind>/<int:pk>/delete/', V.record_delete, name='physsec_delete'),
]
