"""116.28 import / bulk edit, 116.29 history, deleted records, change rules and
change requests (customer360.views_governance)."""
from django.urls import path

from . import views_governance as v

urlpatterns = [
    path('<int:org_id>/history/', v.history_list, name='history'),
    path('<int:org_id>/deleted/', v.deleted_list, name='deleted_records'),
    path('<int:org_id>/deleted/<int:pk>/restore/', v.restore_record, name='restore_record'),
    path('<int:org_id>/change-rules/', v.change_rules, name='change_rules'),
    path('<int:org_id>/changes/', v.change_request_list, name='change_requests'),
    path('<int:org_id>/changes/new/<str:key>/<int:pk>/', v.change_request_new, name='change_request_new'),
    path('<int:org_id>/changes/<int:pk>/decide/', v.change_request_decide, name='change_request_decide'),
    path('<int:org_id>/changes/<int:pk>/withdraw/', v.change_request_withdraw, name='change_request_withdraw'),
    path('<int:org_id>/import/', v.import_start, name='import_start'),
    path('<int:org_id>/import/template/<slug:segment>/', v.import_template, name='import_template'),
    path('<int:org_id>/import/<int:pk>/', v.import_preview, name='import_preview'),
    path('<int:org_id>/import/<int:pk>/commit/', v.import_commit, name='import_commit'),
    path('<int:org_id>/import/<int:pk>/rollback/', v.import_rollback, name='import_rollback'),
    path('<int:org_id>/bulk/<slug:segment>/', v.bulk_edit, name='bulk_edit'),
]

from . import portal_exposure  # noqa: E402
urlpatterns += [
    # 116.26: which profile sections the customer's portal shows.
    path('<int:org_id>/portal-profile/', portal_exposure.exposure_settings, name='portal_exposure'),
]
