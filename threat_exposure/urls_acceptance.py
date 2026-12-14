"""URLs of risk acceptance and customer decisions (118.22), included by
threat_exposure.urls (gated by the module switch there) before the area
catch-all."""
from django.urls import path, re_path

from . import views_acceptance as v

urlpatterns = [
    path('<int:org_id>/acceptance/', v.register, name='acceptance_register'),
    path('<int:org_id>/acceptance/new/', v.request_new, name='acceptance_new'),
    path('<int:org_id>/acceptance/<int:pk>/', v.detail, name='acceptance_detail'),
    re_path(r'^(?P<org_id>\d+)/acceptance/(?P<pk>\d+)/(?P<action>[a-z]+)/$', v.action, name='acceptance_action'),
]
