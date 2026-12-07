"""116.13 / 116.14 URLs (included by customer360.urls)."""
from django.urls import path

from customer360 import views_sites as V

urlpatterns = [
    path('<int:org_id>/sites/<int:location_id>/', V.site_sheet, name='site_sheet'),
    path('<int:org_id>/sites/<int:location_id>/photos/', V.site_photo_upload, name='site_photo_upload'),
    path('<int:org_id>/sites/<int:location_id>/photos/<int:pk>/delete/', V.site_photo_delete,
         name='site_photo_delete'),
    path('<int:org_id>/sites/<int:location_id>/facility/', V.facility_edit, name='facility_edit'),
    path('<int:org_id>/sites/<int:location_id>/infrastructure/', V.site_infrastructure,
         name='site_infrastructure'),
    path('<int:org_id>/infrastructure/', V.infrastructure, name='infrastructure'),
    path('<int:org_id>/infrastructure/link-subnets/', V.subnet_link, name='subnet_link'),
    path('<int:org_id>/infrastructure/<slug:kind>/new/', V.record_edit, name='infra_record_create'),
    path('<int:org_id>/infrastructure/<slug:kind>/<int:pk>/edit/', V.record_edit, name='infra_record_edit'),
    path('<int:org_id>/infrastructure/<slug:kind>/<int:pk>/delete/', V.record_delete,
         name='infra_record_delete'),
]
