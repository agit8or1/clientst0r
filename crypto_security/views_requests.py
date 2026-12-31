"""Staff side of the questions to a customer (158)."""
from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import access, audit, portal, switches
from .forms import RequestForm
from .models import CustomerRequest

VIEW, SEND = 'crypto_view_findings', 'crypto_publish_reports'


def _on():
    if not switches.feature_enabled('portal_enabled'):
        raise Http404('Customer portal visibility is switched off.')


@access.require_org_perm(VIEW)
def request_list(request, org_id):
    _on()
    org = request.crypto_org
    rows = CustomerRequest.objects.filter(organization=org).select_related('created_by')
    return render(request, 'crypto_security/request_list.html', {
        'org': org, 'page': Paginator(rows, 25).get_page(request.GET.get('page')),
        'can_send': access.has_perm(request.user, org, SEND)})


@access.require_org_perm(SEND)
def request_new(request, org_id):
    _on()
    org = request.crypto_org
    costs = switches.feature_enabled('costs_enabled') and access.has_perm(request.user, org, 'crypto_view_costs')
    form = RequestForm(request.POST or None, organization=org, costs=costs, initial=request.GET.dict())
    if request.method == 'POST' and form.is_valid():
        try:
            with transaction.atomic():
                row = portal.ask(request.user, org, **form.cleaned_data)
                audit.record(request, 'create', row, f'Question sent to the customer: {row.title}', event='crypto_customer_asked')
        except ValidationError as exc:
            form.add_error(None, exc.messages)
        else:
            messages.success(request, 'The customer sees it in the portal now.')
            return redirect('crypto_security:request_list', org_id=org_id)
    return render(request, 'crypto_security/request_form.html', {'org': org, 'form': form})


@access.require_org_perm(SEND)
@require_POST
def request_withdraw(request, org_id, pk):
    row = get_object_or_404(CustomerRequest, organization=request.crypto_org, pk=pk)
    try:
        with transaction.atomic():
            portal.withdraw(row)
            audit.record(request, 'update', row, 'Question withdrawn', event='crypto_customer_request_withdrawn')
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    return redirect('crypto_security:request_list', org_id=org_id)
