"""URLs of hostnames (FQDNs) and hosting services (116.37), added to customer360.urls."""
from django.urls import path

from customer360 import hosting_views as v

urlpatterns = [
    path('<int:org_id>/hostnames/', v.hostname_list, name='hostname_list'),
    path('<int:org_id>/hostnames/new/', v.hostname_create, name='hostname_create'),
    path('hostnames/<int:pk>/', v.hostname_detail, name='hostname_detail'),
    path('hostnames/<int:pk>/edit/', v.hostname_edit, name='hostname_edit'),
    path('hostnames/<int:pk>/archive/', v.hostname_archive, name='hostname_archive'),
    path('hostnames/<int:pk>/check/', v.hostname_check, name='hostname_check'),
    path('<int:org_id>/hosting/', v.hosting_list, name='hosting_list'),
    path('<int:org_id>/hosting/new/', v.hosting_create, name='hosting_create'),
    path('hosting/<int:pk>/', v.hosting_detail, name='hosting_detail'),
    path('hosting/<int:pk>/edit/', v.hosting_edit, name='hosting_edit'),
    path('hosting/<int:pk>/archive/', v.hosting_archive, name='hosting_archive'),
]
