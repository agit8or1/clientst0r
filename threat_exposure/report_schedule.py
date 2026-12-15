"""Scheduled delivery of Threat & Exposure reports (118.23) through the
existing reports scheduler (reports.ScheduledReport and
`manage.py run_scheduled_reports`); no new scheduler task.

Two types are registered with reports.generators.register_report_type:

* `threat_exposure_technical` - a fresh internal technical report from the
  stored rows (never sensitive infrastructure detail: a schedule e-mails
  whoever is on its recipient list). Needs the "Technical reports" switch; the
  schedule's creator must hold threat_view_details at the customer (checked
  by the scheduler on every run).
* `threat_exposure_customer` - the newest customer-facing report a staff
  member reviewed and released. A schedule never sends an unreviewed report.
  Needs the "Customer reports" switch; the creator must hold
  threat_publish_reports.

The scheduler's generators must always return a dict; when the module, the
switch or a released report is missing the dict says so and holds no data.
"""
from __future__ import annotations

from . import access, report_builder as rb

TECHNICAL = 'threat_exposure_technical'
CUSTOMER = 'threat_exposure_customer'


def _unavailable(reason):
    return {'available': False, 'reason': reason}


class _Base:
    def __init__(self, organization, parameters=None):
        self.organization = organization
        self.parameters = parameters or {}


class _PdfMixin:
    def render_pdf(self, data):
        """The report layout (threat_exposure.report_pdf) for scheduled PDFs;
        None (the reports app's plain PDF) when the report is unavailable."""
        if not data.get('available'):
            return None
        from .report_pdf import render
        content = {k: v for k, v in data.items() if k not in ('available', 'released_at')}
        return render(content)


class TechnicalReport(_PdfMixin, _Base):
    def generate(self):
        if not access.feature_enabled('technical_reports_enabled'):
            return _unavailable('Threat & Exposure technical reports are turned off.')
        if self.organization is None:
            return _unavailable('No customer.')
        content = rb.build(self.organization, report_type='technical', audience=rb.INTERNAL, user=None)
        return {'available': True, **rb.strip_for_viewer(content, can_sensitive=False, ai_on=False)}


class CustomerReport(_PdfMixin, _Base):
    def generate(self):
        if not access.feature_enabled('customer_reports_enabled'):
            return _unavailable('Threat & Exposure customer reports are turned off.')
        if self.organization is None:
            return _unavailable('No customer.')
        from .models import ThreatReport
        qs = ThreatReport.objects.filter(organization=self.organization, audience=rb.CUSTOMER, status='released')
        if not access.intel_feature_enabled('intel_customer_reports_enabled'):
            qs = qs.exclude(report_type='intel')  # 119.28
        report = qs.order_by('-released_at', '-pk').first()
        if report is None:
            return _unavailable('No customer-facing report has been reviewed and released yet.')
        return {'available': True, 'released_at': report.released_at.isoformat() if report.released_at else None,
                **rb.strip_for_viewer(report.content, can_sensitive=False,
                                      ai_on=access.feature_enabled('ai_assistance_enabled'))}


class IntelTechnicalReport(_PdfMixin, _Base):
    """119.28: a fresh internal threat intelligence report (no sensitive detail)."""
    def generate(self):
        if not (access.feature_enabled('technical_reports_enabled') and access.intel_feature_enabled()):
            return _unavailable('Threat intelligence reports are turned off.')
        if self.organization is None:
            return _unavailable('No customer.')
        content = rb.build(self.organization, report_type='intel', audience=rb.INTERNAL, user=None)
        return {'available': True, **rb.strip_for_viewer(content, can_sensitive=False, ai_on=False)}


INTEL_TECHNICAL = 'threat_intel_technical'


def register():
    from django.apps import apps
    if not apps.is_installed('reports'):
        return
    from reports.generators import register_report_type
    register_report_type(TECHNICAL, 'Threat & Exposure technical assessment', TechnicalReport,
                         perm='threat_view_details',
                         visible=lambda: access.feature_enabled('technical_reports_enabled'))
    register_report_type(CUSTOMER, 'Threat & Exposure security & risk report (latest released)', CustomerReport,
                         perm='threat_publish_reports',
                         visible=lambda: access.feature_enabled('customer_reports_enabled'))
    register_report_type(INTEL_TECHNICAL, 'Threat intelligence (technical)', IntelTechnicalReport,  # 119.28
                         perm='threat_view_details',
                         visible=lambda: access.feature_enabled('technical_reports_enabled')
                         and access.intel_feature_enabled())
