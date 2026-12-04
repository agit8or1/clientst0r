"""URLs of the domains register (116.8 / 116.9), added to customer360.urls."""
from django.urls import path

from customer360 import domain_views as v

urlpatterns = [
    path('<int:org_id>/domains/', v.domain_list, name='domain_list'),
    path('<int:org_id>/domains/new/', v.domain_create, name='domain_create'),
    path('<int:org_id>/domains/link-monitors/', v.link_monitors, name='domain_link_monitors'),
    path('domains/<int:pk>/', v.domain_detail, name='domain_detail'),
    path('domains/<int:pk>/edit/', v.domain_edit, name='domain_edit'),
    path('domains/<int:pk>/archive/', v.domain_archive, name='domain_archive'),
    path('domains/<int:pk>/check/', v.domain_check_now, name='domain_check_now'),
    path('domains/<int:pk>/accept/', v.domain_accept, name='domain_accept'),
]
