"""URLs of the reports (118.23), included by threat_exposure/urls.py inside
its module gate, before the identity catch-all (literal prefix `reports/`)."""
from django.urls import path

from . import views_reports as v

urlpatterns = [
    path('<int:org_id>/reports/', v.report_list, name='reports'),
    path('<int:org_id>/reports/generate/', v.report_generate, name='report_generate'),
    path('<int:org_id>/reports/<int:pk>/', v.report_detail, name='report_detail'),
    path('<int:org_id>/reports/<int:pk>/pdf/', v.report_pdf, name='report_pdf'),
    path('<int:org_id>/reports/<int:pk>/release/', v.report_release, name='report_release'),
    path('<int:org_id>/reports/<int:pk>/withdraw/', v.report_withdraw, name='report_withdraw'),
]
