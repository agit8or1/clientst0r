"""92.2-92.4: Billing -> Usage counts, and the usage meters of an agreement.

GET  billing/usage/                       meters checked against inventory, their
                                          latest independent count, adjustment
                                          requests waiting for review and recent
                                          decisions (billing_view_invoices).
GET  billing/usage/snapshot/<id>/         one count: every source, its freshness,
                                          the devices or seats counted, merges,
                                          exclusions and conflicts.
POST billing/usage/count/<meter>/         count one meter now (billing_manage_charges).
POST billing/usage/requests/<id>/decide/  approve or reject a request (billing_manage_charges).
GET/POST contracts/<pk>/meters/new/, contracts/<pk>/meters/<id>/edit/
                                          add or change a usage meter (the
                                          agreement's writers, MSP staff).

Every customer-specific read and write is limited to the customers the user
holds the permission for. Approving is the only action that changes billing,
and it re-checks the comparison (psa.billing.usage.approve).
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from .feature_flags import require_psa_enabled

RECENT_LIMIT = 50
METER_LIMIT = 500
DEVICE_TYPE_CHOICES = [('workstation', 'Workstations'), ('laptop', 'Laptops'), ('server', 'Servers'),
                       ('virtual', 'Virtual machines'), ('network', 'Network devices'), ('mobile', 'Mobile devices')]


def _allowed(user, perm):
    from .billing import queue as bq
    if not bq._is_staff(user):
        raise Http404
    allowed = bq.allowed_customers(user, perm)
    if allowed is not None and not allowed:
        raise Http404
    return allowed


def _scoped(qs, allowed, field):
    return qs if allowed is None else qs.filter(**{f'{field}__in': allowed})


@login_required
@require_psa_enabled
def billing_usage(request):
    from .billing import queue as bq
    from .billing import usage
    from .models import UsageAdjustmentRequest, UsageSnapshot
    allowed = _allowed(request.user, bq.VIEW)
    meters = list(_scoped(usage.counted_meters(), allowed, 'contract__client_org_id')
                  .select_related('contract__client_org').order_by('contract__client_org__name', 'name')[:METER_LIMIT])
    latest = {}
    for snap in (UsageSnapshot.objects.filter(meter__in=meters).order_by('meter_id', '-taken_at', '-pk')
                 .only('pk', 'meter_id', 'period_start', 'taken_at', 'observed_quantity', 'status', 'status_note')):
        latest.setdefault(snap.meter_id, snap)
    for m in meters:
        m.latest_snapshot = latest.get(m.pk)
    requests = _scoped(UsageAdjustmentRequest.objects.select_related('meter', 'meter__contract', 'client_org',
                                                                       'invoice', 'decided_by', 'charge'),
                       allowed, 'client_org_id')
    manage = bq.allowed_customers(request.user, bq.MANAGE)
    return render(request, 'psa/billing_usage.html', {
        'meters': meters,
        'open_requests': list(requests.filter(state=UsageAdjustmentRequest.STATE_OPEN)
                              .order_by('client_org__name', 'period_start')[:METER_LIMIT]),
        'recent': list(requests.exclude(state=UsageAdjustmentRequest.STATE_OPEN)[:RECENT_LIMIT]),
        'manage_all': manage is None, 'manage_ids': manage or set(),
    })


@login_required
@require_psa_enabled
def billing_usage_snapshot(request, pk):
    from .billing import queue as bq
    from .models import UsageSnapshot
    allowed = _allowed(request.user, bq.VIEW)
    snap = get_object_or_404(_scoped(UsageSnapshot.objects.select_related('meter', 'meter__contract', 'client_org'),
                                     allowed, 'client_org_id'), pk=pk)
    return render(request, 'psa/billing_usage_snapshot.html', {
        'snap': snap, 'identities': snap.identities[:1000], 'more': max(len(snap.identities) - 1000, 0),
        'requests': snap.adjustment_requests.all().order_by('-created_at'),
    })


@login_required
@require_psa_enabled
@require_POST
def billing_usage_count(request, meter_id):
    from .billing import queue as bq
    from .billing import usage
    allowed = _allowed(request.user, bq.MANAGE)
    meter = get_object_or_404(_scoped(usage.counted_meters(), allowed, 'contract__client_org_id'), pk=meter_id)
    try:
        snap, req = usage.count_meter(meter, user=request.user)
    except usage.UsageError as exc:
        messages.error(request, str(exc))
        return redirect('psa:billing_usage')
    if not snap.reliable:
        messages.warning(request, f'{meter.name}: counted, but the count is not reliable '
                                  f'({snap.get_status_display().lower()}). No adjustment is proposed.')
    elif req is None:
        messages.success(request, f'{meter.name}: counted {snap.observed_quantity:g}; billing agrees.')
    else:
        messages.info(request, f'{meter.name}: counted {snap.observed_quantity:g}. '
                               f'{req.get_direction_display()} by {abs(req.delta_quantity):g}; waiting for review.')
    return redirect(reverse('psa:billing_usage') + '#requests')


@login_required
@require_psa_enabled
@require_POST
def billing_usage_decide(request, pk):
    from .billing import queue as bq
    from .billing import usage
    from .models import UsageAdjustmentRequest
    allowed = _allowed(request.user, bq.MANAGE)
    req = get_object_or_404(_scoped(UsageAdjustmentRequest.objects.all(), allowed, 'client_org_id'), pk=pk)
    decision = request.POST.get('decision') or ''
    note = (request.POST.get('note') or '').strip()[:500]
    try:
        if decision == 'approve':
            req = usage.approve(req.pk, request.user, note)
            what = ('the count was corrected' if req.mode == req.MODE_UPCOMING
                    else 'a charge or credit is waiting in Ready for Billing')
            messages.success(request, f'Approved: {what}.')
        elif decision == 'reject':
            usage.reject(req.pk, request.user, note)
            messages.success(request, 'Rejected. Billing is unchanged.')
        else:
            messages.error(request, 'Choose approve or reject.')
    except usage.UsageError as exc:
        messages.error(request, str(exc))
    return redirect(reverse('psa:billing_usage') + '#requests')


# --- the agreement's meters ----------------------------------------------------------------------

def _contract_for_writer(request, pk):
    from core.middleware import get_request_organization
    from core.tenancy import is_cross_tenant_user

    from .models import Contract
    from .views._common import _is_msp_staff
    from .views.contracts import _require_contract_writer
    if not _is_msp_staff(request):
        raise Http404
    org = get_request_organization(request)
    qs = Contract.objects.select_related('client_org')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):
        qs = qs.none()
    contract = get_object_or_404(qs, pk=pk)
    _require_contract_writer(request, contract.organization_id, contract.client_org_id)
    return contract


def _dec(raw, default='0'):
    try:
        value = Decimal(str(raw).strip() or default)
    except (InvalidOperation, ValueError):
        raise ValueError(f'"{raw}" is not a number.')
    if value < 0 or value > Decimal(9999999999):
        raise ValueError('Numbers must be between 0 and 9999999999.')
    return value


def _inactive_days(raw):
    raw = (raw or '').strip()
    if not raw:
        return None
    days = int(_dec(raw))
    if not 1 <= days <= 3650:
        raise ValueError('"Not seen for" must be 1 to 3650 days.')
    return days


def _meter_filter(post, products):
    known = {str(p.pk) for p in products}
    lines = (ln.strip().lower()[:300] for ln in (post.get('exclude') or '').splitlines())
    flt = {
        'product_ids': [int(v) for v in post.getlist('product_ids') if v in known],
        'device_types': [v for v in post.getlist('device_types') if v in dict(DEVICE_TYPE_CHOICES)],
        'exclude': list(filter(None, lines))[:500],
        'inactive_days': _inactive_days(post.get('inactive_days')),
    }
    return {k: v for k, v in flt.items() if v}


def _products_for(contract):
    from licensing.models import SoftwareProduct
    return list(SoftwareProduct.objects.filter(subscriptions__organization_id=contract.client_org_id)
                .distinct().order_by('vendor', 'name')[:300])


def _choice(value, choices, message):
    if value not in dict(choices):
        raise ValueError(message)
    return value


def _terms(meter):
    return {'unit_price': str(meter.unit_price), 'count_basis': meter.count_basis,
            'included': str(meter.included_quantity), 'minimum': str(meter.minimum_quantity)}


def _save_meter(request, contract, meter, products):
    from .models import ContractMeter
    post = request.POST
    name = (post.get('name') or '').strip()[:200]
    if not name:
        raise ValueError('Name is required.')
    basis = _choice(post.get('count_basis') or 'manual', ContractMeter.COUNT_BASIS_CHOICES,
                    'Choose where the count is checked from.')
    unit = _choice(post.get('unit') or 'seat', ContractMeter.UNIT_CHOICES, 'Choose a unit.')
    before = None if meter.pk is None else _terms(meter)
    meter.contract, meter.name, meter.unit, meter.count_basis = contract, name, unit, basis
    meter.unit_price = _dec(post.get('unit_price'))
    meter.included_quantity = _dec(post.get('included_quantity'))
    meter.minimum_quantity = _dec(post.get('minimum_quantity'))
    meter.count_filter = _meter_filter(post, products)
    meter.is_active = post.get('is_active') == 'on'
    meter.notes = (post.get('notes') or '')[:2000]
    meter.save()
    if basis == 'manual' and (post.get('manual_count') or '').strip():
        meter.record_count(_dec(post.get('manual_count')), source='manual')
    return before


def _audit_meter(request, contract, meter, before):
    from audit.models import AuditLog
    AuditLog.objects.create(
        user=request.user, username=request.user.username, action='create' if before is None else 'update',
        object_type='psa.ContractMeter', object_id=meter.pk, object_repr=str(meter)[:200],
        description=f'{"Added" if before is None else "Changed"} usage meter "{meter.name}" on {contract.name}',
        organization_id=contract.client_org_id,
        extra_data={'before': before, 'after': _terms(meter)})


@login_required
@require_psa_enabled
def contract_meter_form(request, pk, meter_id=None):
    from .models import ContractMeter
    contract = _contract_for_writer(request, pk)
    meter = (get_object_or_404(ContractMeter, pk=meter_id, contract=contract) if meter_id
             else ContractMeter(contract=contract, unit_price=Decimal(0)))
    products = _products_for(contract)
    error = ''
    if request.method == 'POST':
        try:
            before = _save_meter(request, contract, meter, products)
        except ValueError as exc:
            error = str(exc)
        else:
            _audit_meter(request, contract, meter, before)
            messages.success(request, f'Saved usage meter "{meter.name}".')
            return redirect(reverse('psa:contract_detail', args=[contract.pk]) + '#usage-meters')
    flt = meter.count_filter or {}
    return render(request, 'psa/contract_meter_form.html', {
        'contract': contract, 'meter': meter, 'error': error, 'products': products,
        'basis_choices': ContractMeter.COUNT_BASIS_CHOICES, 'unit_choices': ContractMeter.UNIT_CHOICES,
        'device_type_choices': DEVICE_TYPE_CHOICES, 'selected_products': set(flt.get('product_ids') or ()),
        'selected_types': set(flt.get('device_types') or ()), 'exclude_text': '\n'.join(flt.get('exclude') or ()),
        'inactive_days': flt.get('inactive_days') or '',
    })
