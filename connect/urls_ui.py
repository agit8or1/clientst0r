from django.urls import path

from . import views_qc as q
from . import views_ui as v
from . import views_directory as d
from . import views_sync as sv

app_name = 'connect'

urlpatterns = [
    path('', v.index, name='index'),
    path('new/<slug:app_type>/', v.connect_app, name='connect_app'),
    path('invite/', v.invite, name='invite'),
    path('requests/<uuid:pk>/', v.request_review, name='request_review'),
    path('kill-switch/', v.kill_switch, name='kill_switch'),
    path('network/', v.network, name='network'),
    path('changes/<int:pk>/', v.change, name='change'),
    # Quick Connect (protocol 1.1). The callback has no trailing slash: it is
    # the signed redirect_uri, which must be a canonical URL (PROTOCOL-1.1.md §4.3).
    path('quick-connect/', q.qc_start, name='qc_start'),
    path('quick-connect/callback', q.qc_callback, name='qc_callback'),
    path('quick-connect/<uuid:pk>/', q.qc_attempt, name='qc_attempt'),
    path('confirm/', q.reauth, name='reauth'),
    path('hub/', d.hub_view, name='hub'),
    path('hub/<int:org_id>/', d.hub_org, name='hub_org'),
    path('<uuid:pk>/customers/', d.home, name='directory'),
    path('<uuid:pk>/customers/check/', d.check, name='directory_check'),
    path('<uuid:pk>/customers/import/', d.import_view, name='directory_import'),
    path('<uuid:pk>/customers/offer/', d.offer, name='directory_offer'),
    path('<uuid:pk>/customers/settings/', d.settings_view, name='directory_settings'),
    path('<uuid:pk>/sync/', sv.sync_report, name='sync_report'),
    path('<uuid:pk>/sync/export.csv', sv.sync_report_csv, name='sync_report_csv'),
    path('<uuid:pk>/sync/conflicts/', sv.sync_conflicts, name='sync_conflicts'),
    path('<uuid:pk>/sync/conflicts/<int:cid>/', sv.sync_conflict, name='sync_conflict'),
    path('<uuid:pk>/sync/subjects/', sv.sync_subjects, name='sync_subjects'),
    path('<uuid:pk>/', v.detail, name='detail'),
    path('<uuid:pk>/diagnostics/', v.diagnostics_page, name='diagnostics'),
    path('<uuid:pk>/diagnostics/<int:run_pk>/export/', v.diagnostics_export, name='diagnostics_export'),
]
