"""Cryptographic Security in the customer portal (158).

Shown only while customer visibility is on, at a customer where the module is
on, to people with "view executive summary". They see totals, reports staff
published and questions staff sent: no assets, no findings, no internal notes.
"""
from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from audit.guard import audited_export

from . import access, audit, reports, switches
from .models import CustomerRequest, Snapshot

VIEW = 'crypto_view_executive'
MONTHS = 12


# --- asking ------------------------------------------------------------------------

def plan_content(plan, with_costs=False):
    """An approved plan as the customer sees it: work, dates and, if wanted, prices. No hours, no rate."""
    frozen = plan.approved_plan
    if not frozen:
        raise ValidationError('Approve the plan first.')
    phases = [{'label': phase['label'], 'work': [
        {'title': work['title'], 'on': work['on'], **({'price': work['price']} if with_costs else {})}
        for work in phase['work']]} for phase in frozen['phases']]
    content = {'phases': phases}
    if with_costs:
        content['costs'] = {key: frozen['totals'][key] for key in ('known', 'monthly', 'unpriced')}
    return content


def _about(kind, exception, plan):
    given = {'exception': exception, 'plan': plan}
    if kind in given and given[kind] is None:
        raise ValidationError('Choose what this is about.')


def ask(user, organization, kind, title, text, *, due_on=None, exception=None, plan=None, with_costs=False):
    _about(kind, exception, plan)
    if any(row is not None and row.organization_id != organization.pk for row in (exception, plan)):
        raise ValidationError('This belongs to another customer.')
    row = CustomerRequest(organization=organization, kind=kind, title=title, text=text, due_on=due_on, exception=exception,
                          plan=plan, created_by=user, content=plan_content(plan, with_costs) if plan else {})
    row.full_clean(exclude=['answered_by'])
    row.save()
    return row


def withdraw(row):
    if not CustomerRequest.objects.filter(pk=row.pk, status=CustomerRequest.OPEN).update(status=CustomerRequest.WITHDRAWN):
        raise ValidationError('This was already answered or withdrawn.')
    row.status = CustomerRequest.WITHDRAWN
    return row


def missing_consent(exception):
    """Why an exception can't be approved yet: the customer was asked and has not agreed."""
    last = exception.requests.exclude(status=CustomerRequest.WITHDRAWN).first()
    if last is None or last.status == CustomerRequest.ACCEPTED:
        return ''
    return 'The customer declined.' if last.status == CustomerRequest.DECLINED else 'The customer has not answered yet.'


# --- answering ---------------------------------------------------------------------

def _result(row, choice, text):
    if not row.yes_no:
        if not text:
            raise ValidationError('Write an answer.')
        return CustomerRequest.ANSWERED
    if choice not in (CustomerRequest.ACCEPTED, CustomerRequest.DECLINED):
        raise ValidationError('Choose an answer.')
    return choice


def answer(user, row, choice, name, text, seen):
    name, text = name.strip(), text.strip()
    if not name:
        raise ValidationError('Type your full name.')
    with transaction.atomic():
        row = CustomerRequest.objects.select_for_update().get(pk=row.pk)
        if row.status != CustomerRequest.OPEN:
            raise ValidationError('This was already answered or withdrawn.')
        if seen != row.sha256:
            raise ValidationError('The text changed since you opened it. Read it again.')
        row.status = _result(row, choice, text)
        row.answer, row.answer_name, row.answered_by, row.answered_at = text, name, user, timezone.now()
        row.answered_text_sha256 = row.sha256
        row.full_clean()
        row.save()
    return row


# --- pages -------------------------------------------------------------------------

def visible(request):
    membership = getattr(request, 'portal_membership', None)
    if membership is None:
        return False
    if not hasattr(request, '_crypto_portal'):
        org = membership.organization
        request._crypto_portal = (switches.feature_enabled('portal_enabled') and switches.scope_enabled(org.pk)
                                  and access.has_perm(request.user, org, VIEW))
    return request._crypto_portal


def _org(request):
    if not visible(request):
        raise Http404('Not available')
    return request.portal_membership.organization


def _page(request, name, context):
    response = render(request, f'crypto_security/portal/{name}.html', {
        'organization': request.portal_membership.organization, 'current': 'crypto', **context})
    response['Cache-Control'] = 'no-store, private'
    return response


def progress(organization):
    """The newest snapshot of each of the last months, newest first."""
    months = {}
    for day, figures in Snapshot.objects.filter(organization=organization).order_by('-taken_at').values_list(
            'taken_at', 'figures')[:400]:
        months.setdefault(timezone.localtime(day).strftime('%Y-%m'), figures)
    return [{'month': month, **figures} for month, figures in list(months.items())[:MONTHS]]


def _reports(organization):
    return reports.published(organization) if switches.feature_enabled('reports_enabled') else reports.CryptoReport.objects.none()


def home(request):
    org = _org(request)
    months = progress(org)
    asked = CustomerRequest.objects.filter(organization=org).exclude(status=CustomerRequest.WITHDRAWN)
    return _page(request, 'home', {
        'now': months[0] if months else None, 'months': months, 'reports': _reports(org).defer('content')[:50],
        'waiting': asked.filter(status=CustomerRequest.OPEN), 'answered': asked.exclude(status=CustomerRequest.OPEN)[:20]})


def report(request, pk):
    row = get_object_or_404(_reports(_org(request)), pk=pk)
    from .views_reports import _brand
    name, logos = _brand(row)
    audit.record(request, 'read', row, f'Report opened in the portal: {row.title}', event='crypto_report_viewed')
    return _page(request, 'report', {'report': row, 'c': row.content, 'msp_name': name, 'logos': logos})


@audited_export('crypto_report_download', object_type='crypto_security.CryptoReport', own_entry=True)
def report_pdf(request, pk):
    from .views_reports import attachment
    return attachment(request, get_object_or_404(_reports(_org(request)), pk=pk), 'pdf')


def _request(request, pk):
    return get_object_or_404(CustomerRequest.objects.exclude(status=CustomerRequest.WITHDRAWN), organization=_org(request), pk=pk)


def question(request, pk):
    row = _request(request, pk)
    return _page(request, 'question', {'q': row, 'may_answer': request.portal_membership.can_admin()})


@require_POST
def question_answer(request, pk):
    row = _request(request, pk)
    if not request.portal_membership.can_admin():
        raise PermissionDenied('Only an administrator of your company can answer this.')
    given = request.POST.get
    try:
        with transaction.atomic():
            row = answer(request.user, row, given('choice'), given('name', ''), given('answer', ''), given('seen', ''))
            audit.record(request, 'update', row, f'Customer answer: {row.get_status_display()}', event='crypto_customer_answered',
                         changes={'text_sha256': {'from': '', 'to': row.answered_text_sha256}})
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    else:
        messages.success(request, 'Thank you. Your answer was recorded.')
    return redirect('portal:crypto_question', pk=pk)
