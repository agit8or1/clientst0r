"""73.7 Vendor bills, vendor returns (RMA) and billing received goods to the customer.

Rules live in psa.vendor_bills, psa.vendor_rma and psa.po_customer_billing;
these views parse, scope and redirect. Every view is MSP staff only and
scoped like the purchase order pages: the selected organization's records,
or every organization in Global View for users with every-customer reach.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from accounts.permission_utils import require_perm, user_has_perm
from core.middleware import get_request_organization
from core.tenancy import is_cross_tenant_user

from ..feature_flags import require_psa_enabled
from .procurement import _msp_staff_only, _po_for_request


def _scoped(request, model, **filters):
    org = get_request_organization(request)
    qs = model.objects.filter(**filters)
    if org is not None:
        return qs.filter(organization=org)
    return qs if is_cross_tenant_user(request) else qs.none()


def _bill(request, pk):
    from ..models import VendorBill
    return get_object_or_404(_scoped(request, VendorBill).select_related('po', 'organization', 'approved_by'),
                             pk=pk)


def _rma(request, pk):
    from ..models import VendorRMA
    return get_object_or_404(_scoped(request, VendorRMA).select_related('po', 'organization'), pk=pk)


def _fail(request, exc):
    messages.error(request, str(exc))


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
def vendor_bill_list(request):
    from ..models import VendorBill
    qs = _scoped(request, VendorBill).select_related('po')
    status = request.GET.get('status') or ''
    if status in dict(VendorBill.STATUS_CHOICES):
        qs = qs.filter(status=status)
    match = request.GET.get('match') or ''
    if match in dict(VendorBill.MATCH_CHOICES):
        qs = qs.filter(match_status=match)
    return render(request, 'psa/vendor_bill_list.html', {
        'bills': qs.order_by('-bill_date', '-pk')[:300], 'status_filter': status, 'match_filter': match,
        'statuses': VendorBill.STATUS_CHOICES, 'matches': VendorBill.MATCH_CHOICES,
    })


def _form_context(po, bill=None, posted=None):
    from ..models import POReceiptLine
    return {
        'po': po, 'bill': bill, 'posted': posted,
        'po_lines': list(po.line_items.all()),
        'receipt_lines': list(POReceiptLine.objects.filter(receipt__po=po).select_related('po_line', 'receipt')),
        'lines': list(bill.lines.all()) if bill is not None else [],
        'distributor_orders': list(po.distributor_orders.exclude(state='failed')),
    }


def _save(request, po, bill=None):
    from ..vendor_bills import BillError, parse_bill, save_bill
    try:
        bill = save_bill(po, parse_bill(po, request.POST), request.user, bill=bill)
    except BillError as exc:
        _fail(request, exc)
        return render(request, 'psa/vendor_bill_form.html', _form_context(po, bill, request.POST), status=400)
    if bill.match_status == 'mismatch':
        messages.warning(request, 'Saved. The bill does not match the purchase order and receipts; see below.')
    else:
        messages.success(request, 'Saved. The bill matches the purchase order and receipts.')
    return redirect('psa:vendor_bill_detail', pk=bill.pk)


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_create_po')
@require_http_methods(['GET', 'POST'])
def vendor_bill_new(request, po_pk):
    po = _po_for_request(request, po_pk)
    if request.method == 'POST':
        return _save(request, po)
    return render(request, 'psa/vendor_bill_form.html', _form_context(po))


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_create_po')
@require_http_methods(['GET', 'POST'])
def vendor_bill_edit(request, pk):
    bill = _bill(request, pk)
    if bill.status != 'draft':
        messages.error(request, 'Only a draft bill can be changed.')
        return redirect('psa:vendor_bill_detail', pk=bill.pk)
    if request.method == 'POST':
        return _save(request, bill.po, bill)
    return render(request, 'psa/vendor_bill_form.html', _form_context(bill.po, bill))


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_create_po')
@require_http_methods(['POST'])
def vendor_bill_import(request, po_pk):
    from ..vendor_bills import BillError, import_from_distributor
    po = _po_for_request(request, po_pk)
    order = get_object_or_404(po.distributor_orders.select_related('connection'),
                              pk=request.POST.get('distributor_order') or 0)
    try:
        bill = import_from_distributor(po, order, request.POST.get('invoice_number'), request.user)
    except BillError as exc:
        _fail(request, exc)
        return redirect('psa:vendor_bill_new', po_pk=po.pk)
    messages.success(request, f'Imported {bill.vendor_invoice_number} from {order.connection_name}; check it '
                              'before approving.')
    return redirect('psa:vendor_bill_detail', pk=bill.pk)


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
def vendor_bill_detail(request, pk):
    from ..vendor_bills import OVERRIDE_PERM, can, push_job
    from ..vendor_rma import available_credit
    bill = _bill(request, pk)
    return render(request, 'psa/vendor_bill_detail.html', {
        'bill': bill,
        'lines': list(bill.lines.select_related('po_line', 'receipt_line')),
        'credits': list(bill.credit_applications.select_related('rma')),
        'available_credit': available_credit(bill) if bill.status == 'draft' else [],
        'push_job': push_job(bill),
        'can_edit': user_has_perm(request.user, 'procurement_create_po'),
        'can_approve': user_has_perm(request.user, 'procurement_approve_pr'),
        'can_override': can(request.user, bill.organization, OVERRIDE_PERM),
    })


def _bill_action(request, pk, action):
    from ..vendor_bills import BillError
    bill = _bill(request, pk)
    try:
        note = action(bill)
    except BillError as exc:
        _fail(request, exc)
    else:
        messages.success(request, note)
    return redirect('psa:vendor_bill_detail', pk=bill.pk)


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_approve_pr')
@require_http_methods(['POST'])
def vendor_bill_approve(request, pk):
    from ..vendor_bills import approve_bill

    def act(bill):
        bill = approve_bill(bill, request.user, reason=request.POST.get('reason') or '')
        return 'Approved' + (' with an override.' if bill.override_reason else '.')
    return _bill_action(request, pk, act)


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_create_po')
@require_http_methods(['POST'])
def vendor_bill_void(request, pk):
    from ..vendor_bills import void_bill

    def act(bill):
        void_bill(bill, request.user, reason=request.POST.get('reason') or '')
        return 'Voided. Any vendor credit applied to it is available again.'
    return _bill_action(request, pk, act)


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_approve_pr')
@require_http_methods(['POST'])
def vendor_bill_push(request, pk):
    from ..vendor_bills import queue_push

    def act(bill):
        job, created = queue_push(bill, request.user)
        if created:
            return f'Queued for {job.connection.name}; the accounting queue sends it within minutes.'
        return f'Already queued once ({job.get_state_display().lower()}); a bill is pushed only once.'
    return _bill_action(request, pk, act)


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_create_po')
@require_http_methods(['POST'])
def vendor_bill_apply_credit(request, pk):
    from ..vendor_rma import apply_credit

    def act(bill):
        rma = _rma(request, request.POST.get('rma') or 0)
        app = apply_credit(rma, bill, request.user, request.POST.get('amount'))
        return f'Applied {app.amount} of {rma.rma_number} credit.'
    return _bill_action(request, pk, act)


# --- returns (RMA) -------------------------------------------------------------------

@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_create_po')
@require_http_methods(['GET', 'POST'])
def vendor_rma_new(request, po_pk):
    from ..models import POReceiptLine
    from ..vendor_bills import BillError
    from ..vendor_rma import create_rma, returnable_quantity
    po = _po_for_request(request, po_pk)
    if request.method == 'POST':
        try:
            rma = create_rma(po, request.user, request.POST)
        except BillError as exc:
            _fail(request, exc)
        else:
            messages.success(request, f'Return {rma.rma_number} recorded.')
            return redirect('psa:vendor_rma_detail', pk=rma.pk)
    rows = [(rl, returnable_quantity(rl)) for rl in
            POReceiptLine.objects.filter(receipt__po=po).select_related('po_line', 'receipt')]
    return render(request, 'psa/vendor_rma_form.html', {'po': po, 'rows': rows, 'posted': request.POST})


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
def vendor_rma_detail(request, pk):
    from ..vendor_rma import NEXT_STATES
    rma = _rma(request, pk)
    labels = dict(rma.STATUS_CHOICES)
    return render(request, 'psa/vendor_rma_detail.html', {
        'rma': rma, 'lines': list(rma.lines.select_related('receipt_line__po_line')),
        'applications': list(rma.credit_applications.select_related('bill')),
        'next_states': [(s, labels[s]) for s in NEXT_STATES.get(rma.status, ())],
        'can_edit': user_has_perm(request.user, 'procurement_create_po'),
    })


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_create_po')
@require_http_methods(['POST'])
def vendor_rma_status(request, pk):
    from ..vendor_bills import BillError
    from ..vendor_rma import set_status
    rma = _rma(request, pk)
    try:
        set_status(rma, request.user, request.POST.get('status') or '',
                   credit_received=request.POST.get('credit_received'),
                   vendor_reference=request.POST.get('vendor_reference') or '')
    except BillError as exc:
        _fail(request, exc)
    else:
        messages.success(request, 'Return updated.')
    return redirect('psa:vendor_rma_detail', pk=rma.pk)


# --- received goods to the customer --------------------------------------------------

@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
@require_http_methods(['GET', 'POST'])
def po_bill_customer(request, po_pk):
    from ..po_customer_billing import bill_received, billable_lines, refusal
    from ..vendor_bills import BillError
    po = _po_for_request(request, po_pk)
    if request.method == 'POST':
        prices = {k[len('price_'):]: v for k, v in request.POST.items()
                  if k.startswith('price_') and request.POST.get('bill_' + k[len('price_'):]) == 'on'}
        try:
            charges = bill_received(po, request.user, prices)
        except BillError as exc:
            _fail(request, exc)
        except PermissionDenied:
            raise
        else:
            if charges:
                messages.success(request, f'{len(charges)} account charge(s) created; they are on Ready for '
                                          'Billing for the customer.')
            else:
                messages.info(request, 'Nothing was billed (no line chosen, or already billed).')
            return redirect('psa:po_detail', pk=po.pk)
    return render(request, 'psa/po_bill_customer.html', {
        'po': po, 'refusal': refusal(po), 'rows': billable_lines(po) if not refusal(po) else [],
    })
