"""Staff pages for the consolidated business review (roadmap 89.2) and the
portal pages that show published reviews.

Staff: MSP staff only (customer360.access: the customer must be inside the
user's reach, else 404). Reading needs `reports_view_dashboards`, writing and
publishing `reports_manage_dashboards`, the PDF `reports_export`, each
evaluated at that customer. Every state change and every export is audited.
Customer users get the portal pages only: published reviews of the active
portal customer, nothing else (404 for any other review).
"""
from __future__ import annotations

import logging
from datetime import date

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from customer360 import access

from . import business_review as br
from .models import BusinessReview

logger = logging.getLogger(__name__)

VIEW, MANAGE, EXPORT = 'reports_view_dashboards', 'reports_manage_dashboards', 'reports_export'


def _audit(request, action, review, description):
    from audit.models import AuditLog
    from core.client_ip import get_client_ip
    try:
        AuditLog.log(user=request.user, action=action, organization=review.organization,
                     object_type='reports.BusinessReview', object_id=review.pk, object_repr=str(review)[:255],
                     description=description[:1000], ip_address=get_client_ip(request),
                     user_agent=request.META.get('HTTP_USER_AGENT', '')[:500], path=request.path[:500],
                     extra_data={'channel': 'business_review', 'version': review.version})
    except Exception:  # pragma: no cover - auditing never breaks the page
        logger.exception('business review audit write failed')


def _org(request, org_id, perm=VIEW):
    org = access.get_org_or_404(request, org_id)
    if not access.can_edit(request, org, perm):
        raise PermissionDenied('Your role does not allow this for this customer.')
    return org


def _review(org, pk):
    return get_object_or_404(BusinessReview, pk=pk, organization=org)


def _parse_date(value, default):
    try:
        return date.fromisoformat((value or '').strip())
    except ValueError:
        return default


def _branding(org):
    from core.mailer import brand_name
    from core.models import SystemSetting
    return brand_name(SystemSetting.get_settings())


def review_list(request, org_id):
    org = _org(request, org_id)
    return render(request, 'reports/business_review/list.html', {
        'organization': org, 'reviews': BusinessReview.objects.filter(organization=org).select_related('created_by'),
        'can_manage': access.can_edit(request, org, MANAGE), 'sections': br.SOURCE_SECTIONS,
        'titles': br.SECTION_TITLES, 'default_period': br.default_period()})


@require_POST
def review_create(request, org_id):
    org = _org(request, org_id, MANAGE)
    start, end = br.default_period()
    start = _parse_date(request.POST.get('period_start'), start)
    end = _parse_date(request.POST.get('period_end'), end)
    if end < start:
        messages.error(request, 'The period ends before it starts.')
        return redirect('reports:business_review_list', org_id=org.pk)
    chosen = [s for s in br.SOURCE_SECTIONS if s in request.POST.getlist('sections')] or list(br.SOURCE_SECTIONS)
    title = (request.POST.get('title') or '').strip()[:200] or f'Business review {start} to {end}'
    review = BusinessReview.objects.create(organization=org, title=title, period_start=start, period_end=end,
                                           sections=chosen, created_by=request.user)
    _audit(request, 'create', review, f'Business review draft created: {review.title}')
    return redirect('reports:business_review_detail', org_id=org.pk, pk=review.pk)


def _content_for(review):
    """Frozen content once published; a live preview of a draft."""
    if review.is_frozen:
        return review.content
    return br.build(review.organization, title=review.title, period_start=review.period_start,
                    period_end=review.period_end, sections=review.sections, summary=review.summary,
                    recommendations=review.recommendations)


def review_detail(request, org_id, pk):
    org = _org(request, org_id)
    review = _review(org, pk)
    if request.method == 'POST':
        _org(request, org_id, MANAGE)
        if review.is_frozen:
            raise PermissionDenied('A published review cannot be edited; create a new version.')
        review.title = (request.POST.get('title') or review.title).strip()[:200]
        review.summary = (request.POST.get('summary') or '').strip()[:10000]
        review.recommendations = (request.POST.get('recommendations') or '').strip()[:10000]
        review.save()
        _audit(request, 'update', review, 'Business review narrative saved')
        messages.success(request, 'Saved.')
        return redirect('reports:business_review_detail', org_id=org.pk, pk=review.pk)
    return render(request, 'reports/business_review/detail.html', {
        'organization': org, 'review': review, 'c': _content_for(review), 'staff': True, 'msp_name': _branding(org),
        'logos': [], 'can_manage': access.can_edit(request, org, MANAGE),
        'can_export': access.can_edit(request, org, EXPORT)})


@require_POST
def review_publish(request, org_id, pk):
    org = _org(request, org_id, MANAGE)
    with transaction.atomic():
        review = get_object_or_404(BusinessReview.objects.select_for_update(), pk=pk, organization=org)
        if review.is_frozen:
            raise PermissionDenied('Already published.')
        now = timezone.now()
        review.content = br.build(org, title=review.title, period_start=review.period_start,
                                  period_end=review.period_end, sections=review.sections, summary=review.summary,
                                  recommendations=review.recommendations, now=now)
        review.status, review.published_at, review.published_by = BusinessReview.STATUS_PUBLISHED, now, request.user
        review.save()
        BusinessReview.objects.filter(series=review.series, status=BusinessReview.STATUS_PUBLISHED).exclude(
            pk=review.pk).update(status=BusinessReview.STATUS_SUPERSEDED)
    _audit(request, 'update', review, f'Business review published and shared with the customer: {review.title}')
    messages.success(request, 'Published. Portal users of this customer can now read it.')
    return redirect('reports:business_review_detail', org_id=org.pk, pk=review.pk)


@require_POST
def review_withdraw(request, org_id, pk):
    org = _org(request, org_id, MANAGE)
    review = _review(org, pk)
    if review.status != BusinessReview.STATUS_PUBLISHED:
        raise PermissionDenied('Only a published review can be withdrawn.')
    review.status = BusinessReview.STATUS_WITHDRAWN
    review.save()
    _audit(request, 'update', review, 'Business review withdrawn from the portal')
    messages.success(request, 'Withdrawn from the portal.')
    return redirect('reports:business_review_detail', org_id=org.pk, pk=review.pk)


@require_POST
def review_new_version(request, org_id, pk):
    org = _org(request, org_id, MANAGE)
    old = _review(org, pk)
    if not old.is_frozen:
        raise PermissionDenied('Edit the draft instead.')
    latest = BusinessReview.objects.filter(series=old.series).order_by('-version').first()
    new = BusinessReview.objects.create(
        organization=org, series=old.series, version=latest.version + 1, title=old.title,
        period_start=old.period_start, period_end=old.period_end, sections=old.sections, summary=old.summary,
        recommendations=old.recommendations, created_by=request.user)
    _audit(request, 'create', new, f'New business review version {new.version} started')
    return redirect('reports:business_review_detail', org_id=org.pk, pk=new.pk)


def _pdf(content, org, filename, request, review, who):
    from threat_exposure import report_pdf
    pdf = report_pdf.render(content, msp_name=_branding(org), logos=[])
    _audit(request, 'export', review, f'Business review PDF downloaded ({who})')
    response = HttpResponse(pdf, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    response['Cache-Control'] = 'no-store, private'
    return response


def review_pdf(request, org_id, pk):
    org = _org(request, org_id, EXPORT)
    review = _review(org, pk)
    return _pdf(_content_for(review), org, f'business-review-{review.pk}.pdf', request, review, 'staff')


# --- portal ------------------------------------------------------------------------------------

def _portal_reviews(request):
    org = request.portal_membership.organization
    return org, BusinessReview.objects.filter(organization=org, status=BusinessReview.STATUS_PUBLISHED)


def portal_reviews(request):
    org, qs = _portal_reviews(request)
    response = render(request, 'reports/business_review/portal_list.html', {
        'organization': org, 'reviews': qs.only('pk', 'title', 'period_start', 'period_end', 'published_at')})
    response['Cache-Control'] = 'no-store, private'
    return response


def _portal_review(request, pk):
    org, qs = _portal_reviews(request)
    review = qs.filter(pk=pk).first()
    if review is None:
        raise Http404('No such review.')
    return org, review


def portal_review(request, pk):
    org, review = _portal_review(request, pk)
    response = render(request, 'reports/business_review/portal_detail.html', {
        'organization': org, 'review': review, 'c': review.content, 'staff': False,
        'msp_name': _branding(org), 'logos': []})
    response['Cache-Control'] = 'no-store, private'
    return response


def portal_review_pdf(request, pk):
    org, review = _portal_review(request, pk)
    return _pdf(review.content, org, f'business-review-{review.pk}.pdf', request, review, 'portal')
