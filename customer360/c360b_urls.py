"""116.25 reconciliation, 116.14 fill from integrations, 116.30 customer intelligence
(included by customer360.urls)."""
from django.urls import path

from customer360 import views_provenance as V

urlpatterns = [
    path('<int:org_id>/reconciliation/', V.reconciliation, name='reconciliation'),
    path('<int:org_id>/reconciliation/<int:pk>/decide/', V.reconciliation_decide, name='reconciliation_decide'),
    path('<int:org_id>/infrastructure/fill/', V.fill_from_integrations, name='infra_fill'),
    path('<int:org_id>/intelligence/', V.intelligence_page, name='intelligence'),
    path('<int:org_id>/intelligence/run/', V.intelligence_run, name='intelligence_run'),
    path('<int:org_id>/intelligence/<int:pk>/review/', V.intelligence_review, name='intelligence_review'),
    path('<int:org_id>/intelligence/switch/', V.intelligence_toggle, name='intelligence_toggle'),
]
