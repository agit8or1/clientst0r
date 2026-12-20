"""URLs of the intelligence health page (119.29) and the OPTIONAL AI threat
intelligence assists (119.27), included by threat_exposure.urls."""
from django.urls import path

from . import views_ti_ops as v

urlpatterns = [
    path('intel/health/', v.health, name='ti_health'),
    path('<int:org_id>/intel/threats/<int:pk>/ai/', v.ai_assists, name='ti_ai'),
    path('<int:org_id>/intel/threats/<int:pk>/ai/<slug:kind>/', v.ai_generate, name='ti_ai_generate'),
    path('<int:org_id>/intel/ai/', v.org_ai, name='ti_org_ai'),
    path('<int:org_id>/intel/ai/<slug:kind>/', v.org_ai_generate, name='ti_org_ai_generate'),
]
