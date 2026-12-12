"""URLs of the Customer 360 risk overview (118.16), included by
threat_exposure/urls.py inside its module gate, before the identity
catch-all <int:org_id>/<slug:area>/ (literal prefix `overview/`)."""
from django.urls import path

from . import views_overview as v

urlpatterns = [
    path('<int:org_id>/overview/', v.overview_page, name='overview'),
    path('<int:org_id>/overview/why/', v.why_score, name='overview_why'),
    path('<int:org_id>/overview/recalculate/', v.recalculate, name='overview_recalculate'),
    path('<int:org_id>/overview/ai-adjustment/', v.ai_adjustment, name='overview_ai_adjustment'),
]
