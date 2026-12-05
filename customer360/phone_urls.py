"""116.38 phone systems URLs (included from customer360.urls)."""
from django.urls import path

from . import views_phone as v

urlpatterns = [
    path('<int:org_id>/phone/', v.phone_overview, name='phone_overview'),
    path('<int:org_id>/phone/systems/new/', v.system_edit, name='phone_system_create'),
    path('<int:org_id>/phone/systems/<int:pk>/', v.system_detail, name='phone_system_detail'),
    path('<int:org_id>/phone/systems/<int:pk>/edit/', v.system_edit, name='phone_system_edit'),
    path('<int:org_id>/phone/systems/<int:pk>/archive/', v.system_archive, name='phone_system_archive'),
    path('<int:org_id>/phone/<slug:kind>/new/', v.record_edit, name='phone_record_create'),
    path('<int:org_id>/phone/<slug:kind>/<int:pk>/edit/', v.record_edit, name='phone_record_edit'),
    path('<int:org_id>/phone/<slug:kind>/<int:pk>/archive/', v.record_archive, name='phone_record_archive'),
]
