"""URLs of the 119.6 source additions (custom source, run now), included
by threat_exposure.urls before the 119.4 source routes."""
from django.urls import path

from . import views_feeds as v

urlpatterns = [
    path('intel/sources/add/', v.source_add, name='ti_source_add'),
    path('intel/sources/<int:pk>/run/', v.source_run, name='ti_source_run'),
]
