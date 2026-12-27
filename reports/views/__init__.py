"""Views for Reports and Analytics

The views live in submodules by area (roadmap 153.71); every name importable from reports.views before the
split is re-exported here, so `from reports import views` and `reports.views.<name>` keep working. Patch a name in
the submodule that looks it up (for example reports.views.wallboards.<name>), not on this package.
"""
# Every name below was importable from reports.views before the split and stays importable.
# ruff: noqa: F401
from core import csv_safe
from django.shortcuts import render, redirect, get_object_or_404
from audit.guard import audited_export
from core.safe_redirect import redirect_to_current_path
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse, FileResponse, JsonResponse
from django.views.decorators.http import require_http_methods
from django.db.models import Count, Q
from django.utils import timezone
from datetime import date, timedelta
from accounts.permission_utils import user_has_perm, require_perm
from ..access import (require_msp_wide_perm, has_msp_wide_perm, report_scope_ids, scope_report_qs,
                     viewer_client_scope)
from ..models import (
    Dashboard, DashboardWidget, ReportTemplate, GeneratedReport,
    ScheduledReport, AnalyticsEvent, Wallboard, WallboardWidget,
)
from ..generators import REPORT_GENERATORS
import json
from core.json_embed import jsonable

from .common import (
    get_user_organizations, get_user_primary_organization, _global_templates_ok, _working_org, _parse_date,
    _fmt_money, _fmt_pct, PROFITABILITY_LABEL, _financial_definitions, _csv_response,
)
from .generation import (
    _generatable_types, _template_from_post, _schedule_from_post, _schedule_context, reports_home,
    template_list, template_detail, template_create, template_edit, template_delete, generate_report,
    _require_generated_report_access, generated_list, generated_detail, generated_download, generated_delete,
    scheduled_list, scheduled_retry, scheduled_create, scheduled_edit, scheduled_delete, scheduled_toggle,
    analytics_overview, analytics_events,
)
from .dashboards import (
    dashboard_list, dashboard_detail, dashboard_create, dashboard_edit, dashboard_delete,
    _may_change_dashboard, dashboard_widget_add, dashboard_widget_edit, dashboard_widget_delete,
)
from .psa_reports import (
    psa_reports_list, psa_report_run, _psa_report_csv, _sentiment_enabled,
)
from .profitability import (
    _margin_csv, _partial_status, _profitability_context, _profitability_window, _totals_margin,
    psa_profitability_by_client, psa_profitability_by_tech, psa_profitability_by_contract,
    psa_profitability_by_project, _median, psa_effective_hourly_rate, psa_revenue_leakage, psa_sla_trends,
    psa_margin_analytics,
)
from .executive import (
    exec_scorecard, psa_client_health, crm_sales_funnel, security_alert_mtta_report,
)
from .wallboards import (
    wallboard, _local_day_bounds, _on_local_day, wallboard_data, _global_wallboards_ok,
    _user_can_see_wallboards, wallboard_list, wallboard_view, wallboard_rotate, wallboard_form,
    wallboard_widget_add, wallboard_widget_delete, wallboard_widget_reorder, wallboard_widget_data,
)
from .agreements import (
    agreement_reconciliation, _month_param, _agreement_pnl_window, _pnl_summary, _pnl_csv_row,
    _PNL_CSV_HEADER, agreement_profitability, agreement_profitability_detail,
    agreement_reconciliation_detail,
)
from .saved_queries import (
    saved_query_list, saved_query_form, saved_query_run, saved_query_delete,
)
from .financial_reports import (
    _ids_with_perm,
    accounting_reconciliation, ar_aging_report, bank_reconciliation_report, bank_reconciliation_mark,
    multi_location_report, billing_reconciliation_report, mrr_forecast_report,
)
from .procurement_reports import (
    procurement_summary, vendor_cost_history, asset_lifecycle_report, procurement_forecasting,
    hardware_margin_report,
)
from .operations_reports import (
    software_compliance_report, ticket_aging_report, sla_forecast_report, quote_conversion_report,
    kpi_dashboard, operational_metrics_report, workflow_performance_report, trends_report,
)
