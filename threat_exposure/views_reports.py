"""Customer-facing and technical reports (118.23): staff pages under
/threat-exposure/<customer>/reports/ and the portal pages (routed from
portal/urls.py behind portal_required).

Rules:
* Everything is built from stored rows when a staff member generates a report
  (threat_exposure.report_builder); the content is frozen, so viewing,
  printing and downloading never compute anything.
* Customer-facing reports need the "Customer reports" switch. They show the
  final score only and no sensitive infrastructure detail, start as drafts
  and reach the portal only after a holder of threat_publish_reports reviewed
  and released them. Portal users see released reports only, with
  threat_view_scores while "Customer-facing risk visibility" is on.
* Internal technical reports need the "Technical reports" switch and
  threat_view_details; MSP staff only.
* Generating needs threat_generate_reports. Downloads are exports: staff need
  threat_export; every PDF goes through audit.guard.audited_export (the entry
  is written before the file leaves).
* The OPTIONAL AI narrative is a stored AIDraft (118.26) a staff member chose;
  it is shown, labelled "AI-drafted", only while AI is on. No AI is called here.
"""
from __future__ import annotations

from datetime import date

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import access, audit, report_builder as rb, vocab
from .models.reports import BRANDINGS

try:
    from audit.guard import audited_export
except ImportError:  # pragma: no cover
    audited_export = None

VIEW = 'threat_view_scores'
DETAILS = 'threat_view_details'
GENERATE = 'threat_generate_reports'
PUBLISH = 'threat_publish_reports'
EXPORT = 'threat_export'
SENSITIVE = 'threat_view_sensitive'
CUSTOMER_SWITCH = 'customer_reports_enabled'
TECHNICAL_SWITCH = 'technical_reports_enabled'


def _staff(user):
    return bool(getattr(user, 'is_superuser', False) or access.is_msp_staff(user))


def _require_staff(request):
    if not _staff(request.user):
        raise Http404('Not available.')


def audiences_for(user, org):
    """Audiences this staff member may see at this customer."""
    out = []
    if access.feature_enabled(CUSTOMER_SWITCH):
        out.append(rb.CUSTOMER)
    if access.feature_enabled(TECHNICAL_SWITCH) and access.has_perm(user, org, DETAILS):
        out.append(rb.INTERNAL)
    return out


def _ai_on():
    return access.feature_enabled('ai_assistance_enabled')


def _visible_reports(user, org):
    from .models import ThreatReport
    return ThreatReport.objects.filter(organization=org, audience__in=audiences_for(user, org))


def _get_report(request, org, pk):
    report = _visible_reports(request.user, org).filter(pk=pk).select_related('released_by', 'created_by').first()
    if report is None:
        raise Http404('No such report.')
    return report


def _branding(report_or_branding, org):
    """(msp_name, logo urls, logo paths) for the report's branding."""
    from core.mailer import brand_name
    from core.models import SystemSetting
    branding = getattr(report_or_branding, 'branding', report_or_branding)
    system = SystemSetting.get_settings()
    msp_name = '' if branding == 'white_label' else brand_name(system)
    logos = []  # (url, path, alt)

    def add(field, alt):
        if field:
            try:
                logos.append((field.url, field.path, alt))
            except Exception:  # noqa: BLE001 - storage without local paths: URL only
                try:
                    logos.append((field.url, None, alt))
                except Exception:  # noqa: BLE001
                    pass
    msp_logo = None if branding == 'white_label' else getattr(system, 'custom_logo', None)
    org_logo = getattr(org, 'logo', None)
    if branding == 'customer':
        add(org_logo, org.name)
        add(msp_logo, msp_name)
    else:
        add(msp_logo, msp_name)
        add(org_logo, org.name)
    return msp_name, logos


def _content_for(request, report, org):
    return rb.strip_for_viewer(report.content, can_sensitive=access.has_perm(request.user, org, SENSITIVE),
                               ai_on=_ai_on())


# --- staff pages -------------------------------------------------------------------------------

@access.require_org_perm(VIEW)
def report_list(request, org_id):
    _require_staff(request)
    org = request.threat_org
    audiences = audiences_for(request.user, org)
    reports = list(_visible_reports(request.user, org).select_related('created_by', 'released_by')
                   .defer('content')[:100])
    can_generate = bool(audiences) and access.has_perm(request.user, org, GENERATE)
    drafts = []
    if can_generate and _ai_on():
        from .models import AIDraft
        kinds = {k for t in rb.REPORT_TYPES for k in rb.ai_kinds(t)}
        drafts = list(AIDraft.objects.filter(organization=org, status='ok', kind__in=kinds)
                      .only('pk', 'kind', 'created_at', 'model_label').order_by('-created_at')[:30])
    start, end = rb.default_period()
    ctx = {
        'org': org, 'reports': reports, 'audiences': audiences, 'can_generate': can_generate,
        'types': [(k, v[0], v[1]) for k, v in rb.REPORT_TYPES.items()],
        'sections': [(k, label, k in rb.INTERNAL_ONLY_SECTIONS) for k, label in rb.SECTIONS.items()],
        'categories': [(k, vocab.CATEGORY_LABELS[k]) for k in vocab.CATEGORY_KEYS],
        'brandings': BRANDINGS,
        'ai_drafts': drafts, 'ai_on': _ai_on(), 'period_start': start, 'period_end': end,
        'customer_switch': access.feature_enabled(CUSTOMER_SWITCH),
        'technical_switch': access.feature_enabled(TECHNICAL_SWITCH),
        'can_publish': access.has_perm(request.user, org, PUBLISH),
        'area': 'reports', 'can_detail': access.has_perm(request.user, org, DETAILS),
        'vault_security_url': _vault_security_url(request.user, org),
    }
    return render(request, 'threat_exposure/reports/list.html', ctx)


def _vault_security_url(user, org):
    """151.20: the customer's Vault Security dashboard, for viewers allowed there."""
    from vault.security_summary import dashboard_link
    return dashboard_link(user, org)


def _parse_date(value, default):
    try:
        return date.fromisoformat((value or '').strip()) if value else default
    except ValueError:
        return None


@require_POST
@access.require_org_perm(GENERATE)
def report_generate(request, org_id):
    _require_staff(request)
    org = request.threat_org
    from .models import AIDraft, ThreatReport
    p = request.POST
    report_type = p.get('report_type') or ''
    audience = p.get('audience') or ''
    back = redirect('threat_exposure:reports', org_id=org.pk)
    if report_type not in rb.REPORT_TYPES or audience not in rb.REPORT_TYPES[report_type][1]:
        messages.error(request, 'Choose a report type and an audience it supports.')
        return back
    if audience not in audiences_for(request.user, org):
        raise PermissionDenied('Reports for this audience are turned off, or you lack the permission.')
    # 119.28: the threat intelligence report needs "Threat intelligence"; its customer version also
    # "Customer-facing intelligence reports".
    if report_type == 'intel' and not access.intel_feature_enabled(
            'intel_customer_reports_enabled' if audience == rb.CUSTOMER else access.INTEL_SWITCH):
        messages.error(request, 'Threat intelligence reports for this audience are turned off.')
        return back
    d_start, d_end = rb.default_period()
    start, end = _parse_date(p.get('period_start'), d_start), _parse_date(p.get('period_end'), d_end)
    if start is None or end is None or start > end:
        messages.error(request, 'Enter a valid reporting period.')
        return back
    branding = p.get('branding') or 'msp'
    if branding not in dict(BRANDINGS):
        branding = 'msp'
    sections = p.getlist('sections') or None
    category = p.get('category') or ''
    ai_draft = None
    if p.get('ai_draft') and _ai_on():
        ai_draft = AIDraft.objects.filter(organization=org, pk=p.get('ai_draft'), status='ok').first() \
            if p.get('ai_draft').isdigit() else None
        if ai_draft is None or ai_draft.kind not in rb.ai_kinds(report_type):
            messages.error(request, 'That AI draft cannot be used for this report type.')
            return back
    try:
        content = rb.build(org, report_type=report_type, audience=audience, period_start=start, period_end=end,
                           sections=sections, category=category, user=request.user, ai_draft=ai_draft,
                           branding=branding)
    except ValueError as exc:
        messages.error(request, str(exc))
        return back
    report = ThreatReport.objects.create(
        organization=org, report_type=report_type, audience=audience, category=category,
        title=content['meta']['title'], period_start=start, period_end=end, branding=branding,
        sections=[s['key'] for s in content['sections']], content=content,
        includes_sensitive=content['meta']['includes_sensitive'], result_id=content['meta']['result_id'],
        ai_draft=ai_draft, internal_note=(p.get('internal_note') or '').strip()[:4000],
        created_by=request.user, updated_by=request.user)
    audit.record(request.user, 'create', report, f'Threat & Exposure report generated: {report.title}',
                 event='threat_report_generated', request=request,
                 extra={'report_type': report_type, 'audience': audience, 'sections': report.sections,
                        'ai_draft': ai_draft.pk if ai_draft else None})
    messages.success(request, 'Report generated.' + (' Review it, then release it to the customer.'
                                                     if audience == rb.CUSTOMER else ''))
    return redirect('threat_exposure:report_detail', org_id=org.pk, pk=report.pk)


@access.require_org_perm(VIEW)
def report_detail(request, org_id, pk):
    _require_staff(request)
    org = request.threat_org
    report = _get_report(request, org, pk)
    msp_name, logos = _branding(report, org)
    ctx = {'org': org, 'report': report, 'c': _content_for(request, report, org), 'msp_name': msp_name,
           'logos': logos, 'staff': True, 'can_publish': access.has_perm(request.user, org, PUBLISH)
           and report.is_customer and access.feature_enabled(CUSTOMER_SWITCH),
           'can_export': access.has_perm(request.user, org, EXPORT),
           'pdf_url': f'{request.path}pdf/', 'area': 'reports',
           'can_detail': access.has_perm(request.user, org, DETAILS)}
    return render(request, 'threat_exposure/reports/detail.html', ctx)


def _pdf_response(request, report, org):
    from . import report_pdf
    msp_name, logos = _branding(report, org)
    pdf = report_pdf.render(_content_for(request, report, org), msp_name=msp_name,
                            logos=[path for _u, path, _a in logos if path])
    stamp = timezone.localdate().strftime('%Y%m%d')
    response = HttpResponse(pdf, content_type='application/pdf')
    response['Content-Disposition'] = (f'attachment; filename="security-risk-{report.report_type}-{org.pk}-'
                                       f'{report.pk}-{stamp}.pdf"')
    response['Cache-Control'] = 'no-store, private'
    audit.record(request.user, 'export', report, f'Threat & Exposure report downloaded: {report.title}',
                 event='threat_report_exported', request=request, organization=org,
                 extra={'audience': report.audience, 'report_type': report.report_type, 'format': 'pdf'})
    return response


def _staff_pdf(request, org_id, pk):
    org = request.threat_org
    report = _get_report(request, org, pk)
    return _pdf_response(request, report, org)


_guarded_staff_pdf = (audited_export('threat_exposure_report', object_type='threat_exposure.ThreatReport')(_staff_pdf)
                      if audited_export is not None else _staff_pdf)


@access.require_org_perm(EXPORT)
def report_pdf(request, org_id, pk):
    """PDF download: threat_export at the customer, audited before the file leaves."""
    _require_staff(request)
    return _guarded_staff_pdf(request, org_id=org_id, pk=pk)


@require_POST
@access.require_org_perm(PUBLISH)
def report_release(request, org_id, pk):
    _require_staff(request)
    org = request.threat_org
    report = _get_report(request, org, pk)
    if not report.is_customer or not access.feature_enabled(CUSTOMER_SWITCH):
        raise PermissionDenied('Only customer-facing reports are released, while "Customer reports" is on.')
    if report.status == 'released':
        messages.info(request, 'Already released.')
        return redirect('threat_exposure:report_detail', org_id=org.pk, pk=report.pk)
    if not request.POST.get('reviewed'):
        messages.error(request, 'Confirm that you reviewed the report before releasing it.')
        return redirect('threat_exposure:report_detail', org_id=org.pk, pk=report.pk)
    report.status = 'released'
    report.released_by = request.user
    report.released_at = timezone.now()
    report.updated_by = request.user
    report.save(update_fields=['status', 'released_by', 'released_at', 'updated_by', 'updated_at'])
    audit.record(request.user, 'update', report, f'Threat & Exposure report released to the customer: {report.title}',
                 event='threat_report_released', request=request)
    messages.success(request, 'Released. Customer users who may see risk scores can now open it in the portal.')
    return redirect('threat_exposure:report_detail', org_id=org.pk, pk=report.pk)


@require_POST
@access.require_org_perm(PUBLISH)
def report_withdraw(request, org_id, pk):
    _require_staff(request)
    org = request.threat_org
    report = _get_report(request, org, pk)
    if report.status != 'released':
        messages.info(request, 'Only a released report can be withdrawn.')
        return redirect('threat_exposure:report_detail', org_id=org.pk, pk=report.pk)
    report.status = 'withdrawn'
    report.withdrawn_by = request.user
    report.withdrawn_at = timezone.now()
    report.updated_by = request.user
    report.save(update_fields=['status', 'withdrawn_by', 'withdrawn_at', 'updated_by', 'updated_at'])
    audit.record(request.user, 'update', report, f'Threat & Exposure report withdrawn: {report.title}',
                 event='threat_report_withdrawn', request=request)
    messages.success(request, 'Withdrawn from the portal. The report is kept.')
    return redirect('threat_exposure:report_detail', org_id=org.pk, pk=report.pk)


# --- portal ------------------------------------------------------------------------------------

def portal_reports_visible(request):
    m = getattr(request, 'portal_membership', None)
    if m is None:
        return False
    memo = getattr(request, '_te_portal_reports', None)
    if memo is None:
        memo = bool(access.feature_enabled(CUSTOMER_SWITCH) and access.feature_enabled('customer_visibility_enabled')
                    and access.has_perm(request.user, m.organization, VIEW))
        try:
            request._te_portal_reports = memo
        except AttributeError:
            pass
    return memo


def _portal_reports(request):
    from .models import ThreatReport
    if not portal_reports_visible(request):
        raise Http404('Not available')
    org = request.portal_membership.organization
    qs = ThreatReport.objects.filter(organization=org, audience=rb.CUSTOMER, status='released')
    if not access.intel_feature_enabled('intel_customer_reports_enabled'):
        qs = qs.exclude(report_type='intel')  # 119.28: intelligence reports only while their switch is on
    return org, qs


def portal_reports(request):
    org, qs = _portal_reports(request)
    response = render(request, 'threat_exposure/reports/portal_list.html', {
        'organization': org, 'current': 'te_risk',
        'reports': qs.only('pk', 'title', 'period_start', 'period_end', 'released_at').order_by('-released_at')})
    response['Cache-Control'] = 'no-store, private'
    return response


def _portal_report(request, pk):
    org, qs = _portal_reports(request)
    report = qs.filter(pk=pk).first()
    if report is None:
        raise Http404('No such report.')
    return org, report


def portal_report(request, pk):
    org, report = _portal_report(request, pk)
    msp_name, logos = _branding(report, org)
    response = render(request, 'threat_exposure/reports/portal_detail.html', {
        'organization': org, 'current': 'te_risk', 'report': report, 'staff': False,
        'c': rb.strip_for_viewer(report.content, can_sensitive=False, ai_on=_ai_on()),
        'msp_name': msp_name, 'logos': logos})
    response['Cache-Control'] = 'no-store, private'
    return response


def _portal_pdf(request, pk):
    from . import report_pdf
    org, report = _portal_report(request, pk)
    msp_name, logos = _branding(report, org)
    pdf = report_pdf.render(rb.strip_for_viewer(report.content, can_sensitive=False, ai_on=_ai_on()),
                            msp_name=msp_name, logos=[path for _u, path, _a in logos if path])
    response = HttpResponse(pdf, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="security-risk-report-{report.pk}.pdf"'
    response['Cache-Control'] = 'no-store, private'
    audit.record(request.user, 'export', report, f'Threat & Exposure report downloaded in the portal: {report.title}',
                 event='threat_report_exported', request=request, organization=org,
                 extra={'audience': report.audience, 'portal': True, 'format': 'pdf'})
    return response


portal_report_pdf = (audited_export('threat_exposure_report', object_type='threat_exposure.ThreatReport')(_portal_pdf)
                     if audited_export is not None else _portal_pdf)
