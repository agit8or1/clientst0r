"""URLs of Threat & Exposure Assessment (/threat-exposure/). Every route is
gated by the module switch (404 while it is off); the views check
permissions through threat_exposure.access."""
from django.urls import path

from core.feature_gates import gate_patterns

from . import views

app_name = 'threat_exposure'

urlpatterns = gate_patterns([
    path('settings/', views.settings_view, name='settings'),
    path('templates/', views.template_list, name='template_list'),
    path('templates/<int:pk>/', views.template_edit, name='template_edit'),
], 'threat_exposure_enabled')
