"""116.15 / 116.16 URLs (included from customer360.urls)."""
from django.urls import path

from . import views_cloud as v

urlpatterns = [
    path('<int:org_id>/cloud/', v.cloud_list, name='cloud_list'),
    path('<int:org_id>/cloud/new/', v.cloud_create, name='cloud_create'),
    path('<int:org_id>/cloud/<int:pk>/', v.cloud_detail, name='cloud_detail'),
    path('<int:org_id>/cloud/<int:pk>/edit/', v.cloud_edit, name='cloud_edit'),
    path('<int:org_id>/cloud/<int:pk>/archive/', v.cloud_archive, name='cloud_archive'),
    path('<int:org_id>/applications/', v.app_list, name='app_list'),
    path('<int:org_id>/applications/new/', v.app_create, name='app_create'),
    path('<int:org_id>/applications/<int:pk>/', v.app_detail, name='app_detail'),
    path('<int:org_id>/applications/<int:pk>/edit/', v.app_edit, name='app_edit'),
    path('<int:org_id>/applications/<int:pk>/archive/', v.app_archive, name='app_archive'),
    path('<int:org_id>/applications/<int:pk>/impact/', v.app_impact, name='app_impact'),
]
