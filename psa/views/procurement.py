"""Procurement: requisitions, purchase orders, distributors, receiving and vendors."""
# Moved verbatim from psa/views.py (roadmap 153.70); every name stays importable from psa.views.
from django.contrib.auth.decorators import login_required
from ..feature_flags import require_psa_enabled
from accounts.permission_utils import require_perm, user_has_perm
from core.middleware import get_request_organization
from django.shortcuts import render, get_object_or_404, redirect
from core.tenancy import is_cross_tenant_user
from django.views.decorators.http import require_http_methods
from audit.models import AuditLog
from django.contrib import messages
from django.utils import timezone
from django.core.exceptions import PermissionDenied
from ._common import _client_ip, _customer_orgs, _for_customer, _quote_scope, _require_perm_at, _staff_or_403


# ---------------------------------------------------------------------------
# Procurement (Phase 4.1) — Purchase Requisitions + Purchase Orders
# ---------------------------------------------------------------------------



def _msp_staff_only(view_fn):
    """Procurement is the MSP's purchasing: requisitions, purchase orders,
    vendors and receiving carry vendor costs (the MSP's cost of what it sells
    on). Customer users never reach it, whatever their role's procurement_*
    flags say; customer roles granted procurement_view and
    procurement_create_pr by default, so until this a customer user could
    read their purchase orders' unit costs."""
    from functools import wraps

    @wraps(view_fn)
    def _wrapped(request, *args, **kwargs):
        _staff_or_403(request)
        return view_fn(request, *args, **kwargs)
    return _wrapped



def _procurement_save_lines(item, line_model, request):
    """Replace line_items on a PR/PO from POSTed lists.

    No line fields posted → lines untouched. Columns of different lengths or
    a malformed quantity/price → lines untouched and the problem returned, so
    the caller can warn; rows carry no ids, so a bad row can't be matched to
    the saved line it would replace. Every row blank → lines cleared.
    Returns a list of problem descriptions (empty when saved).
    """
    from decimal import Decimal, InvalidOperation
    descs = request.POST.getlist('li_description')
    if not descs:
        return []
    skus = request.POST.getlist('li_sku')
    providers = request.POST.getlist('li_provider')
    qtys = request.POST.getlist('li_quantity')
    prices = request.POST.getlist('li_unit_price')
    if any(len(col) != len(descs) for col in (qtys, prices)) or \
            any(col and len(col) != len(descs) for col in (skus, providers)):
        return ['the line columns did not line up']
    rows = []
    for i, d in enumerate(descs):
        if not (d or '').strip():
            continue
        try:
            qf = Decimal(qtys[i].strip() or '1')
            pf = Decimal(prices[i].strip() or '0')
        except (InvalidOperation, ValueError):
            return [f'line {i + 1} has a quantity or price that is not a number']
        if not (qf.is_finite() and pf.is_finite()) or qf < 0 or pf < 0:
            return [f'line {i + 1} has a quantity or price that is not a number']
        kwargs = dict(
            sort_order=i,
            description=d.strip()[:300],
            sku=(skus[i] if i < len(skus) else '')[:80],
            distributor_provider=(providers[i] if i < len(providers) else '')[:40],
            quantity=qf, unit_price=pf,
        )
        if line_model.__name__ == 'PurchaseOrderLineItem':
            kwargs['po'] = item
        else:
            kwargs['requisition'] = item
        rows.append(kwargs)
    item.line_items.all().delete()
    for kwargs in rows:
        line_model.objects.create(**kwargs)
    return []


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
def requisition_list(request):
    from ..models import PurchaseRequisition
    org = get_request_organization(request)
    qs = PurchaseRequisition.objects.select_related('client_org', 'requested_by', 'approver')
    if org is not None:
        qs = _quote_scope(request, qs)
    elif not is_cross_tenant_user(request):  # Global View: every-customer reach only
        qs = qs.none()
    status = request.GET.get('status')
    if status in {c[0] for c in PurchaseRequisition.STATUS_CHOICES}:
        qs = qs.filter(status=status)

    # Mine vs. everyone — non-approvers see only their own PRs by default.
    can_approve = user_has_perm(request.user, 'procurement_approve_pr')
    mine_param = request.GET.get('mine')
    if can_approve:
        # Approvers see all by default; ?mine=1 narrows to their own.
        view_mine = mine_param == '1'
    else:
        # Techs without approve perm see only their PRs (always).
        view_mine = True
    if view_mine:
        qs = qs.filter(requested_by=request.user)

    return render(request, 'psa/requisition_list.html', {
        'requisitions': qs.order_by('-requested_at')[:200],
        'status_filter': status or '',
        'view_mine': view_mine,
        'can_approve': can_approve,
    })


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
def requisition_detail(request, pk):
    from ..models import PurchaseRequisition
    from accounts.permission_utils import user_has_perm
    qs = PurchaseRequisition.objects.select_related(
        'client_org', 'organization', 'requested_by', 'approver',
        'source_ticket', 'source_project',
    )
    qs = _quote_scope(request, qs)
    item = get_object_or_404(qs, pk=pk)
    from customer360.standards import document_context as _standards_context
    line_items = list(item.line_items.all())
    return render(request, 'psa/requisition_detail.html', {
        # 116.7: technology standards warnings for the requisition's customer.
        **_standards_context(request, 'requisition', item, line_items),
        'item': item,
        'line_items': line_items,
        'can_approve': user_has_perm(request.user, 'procurement_approve_pr'),
        'can_create_po': user_has_perm(request.user, 'procurement_create_po'),
    })


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_create_pr')
@require_http_methods(['GET', 'POST'])
def requisition_form(request, pk=None):
    from decimal import Decimal
    from ..models import PurchaseRequisition, PurchaseRequisitionLineItem
    from core.models import Organization
    if pk:
        item = get_object_or_404(_for_customer(request, PurchaseRequisition.objects.all()), pk=pk)
        _require_perm_at(request, 'procurement_create_pr', item.organization_id)
        org = item.organization
    else:
        item = None
        org = get_request_organization(request)

    client_orgs = _customer_orgs(request).filter(is_active=True).order_by('name')

    def _render():
        from customer360.standards import document_context as _standards_context
        return render(request, 'psa/requisition_form.html', {
            **(_standards_context(request, 'requisition', item) if item and item.pk else {}),
            'item': item,
            'client_orgs': client_orgs,
            'status_choices': PurchaseRequisition.STATUS_CHOICES,
            'line_items': item.line_items.all() if item else [],
            'selected_org_id': item.organization_id if item else (org.pk if org else None),
        })

    if request.method == 'POST':
        posted_org_id = (request.POST.get('organization_id') or '').strip()
        if posted_org_id:
            try:
                item_org = _customer_orgs(request).get(pk=int(posted_org_id), is_active=True)
            except (Organization.DoesNotExist, ValueError, TypeError):
                messages.error(request, 'Invalid organization.')
                return _render()
        else:
            item_org = org

        if item_org is None:
            messages.error(request, 'Please choose an MSP organization for this requisition.')
            return _render()

        title = (request.POST.get('title') or '').strip()
        if not title:
            messages.error(request, 'Title is required.')
            return _render()

        from ..form_fields import PostedFields
        f = PostedFields(request.POST)
        # Absent keeps the saved client; blank clears it; unknown keeps it.
        client_org = item.client_org if item else None
        if f.has('client_org'):
            client_org_id = (request.POST.get('client_org') or '').strip()
            client_org = None
            if client_org_id:
                try:
                    client_org = _customer_orgs(request).get(pk=int(client_org_id))
                except (Organization.DoesNotExist, ValueError, TypeError):
                    f.malformed.append('client_org')
                    client_org = item.client_org if item else None
        _require_perm_at(request, 'procurement_create_pr', item_org, client_org)

        if item is None:
            item = PurchaseRequisition(
                organization=item_org,
                title=title,
                requested_by=request.user,
            )
        item.organization = item_org
        item.client_org = client_org
        item.title = title
        item.description = f.text('description', item.description)
        item.notes = f.text('notes', item.notes)
        # status only changeable if approve/reject — drafts stay draft from form
        if not pk:
            item.status = 'draft'
        # A percentage (8.75 = 8.75%).
        item.tax_rate = f.decimal('tax_rate', item.tax_rate, minimum=Decimal('0'), maximum=Decimal('100'))
        item.currency = (f.text('currency', item.currency or 'USD') or 'USD')[:8]
        item.save()
        f.warn(request, 'Requisition saved')

        line_problems = _procurement_save_lines(item, PurchaseRequisitionLineItem, request)
        if line_problems:
            messages.warning(request, 'Line items were not changed: ' + '; '.join(line_problems) + '.')
        item.recompute_totals()
        item.save(update_fields=['subtotal', 'tax_amount', 'total', 'updated_at'])

        AuditLog.log(
            user=request.user, action='update' if pk else 'create',
            organization=item_org,
            object_type='psa.PurchaseRequisition', object_id=item.pk,
            object_repr=item.pr_number,
            description=f'{"Updated" if pk else "Created"} requisition {item.pr_number}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Saved {item.pr_number}.')
        return redirect('psa:requisition_detail', pk=item.pk)

    return _render()


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_create_pr')
@require_http_methods(['POST'])
def requisition_submit(request, pk):
    from ..models import PurchaseRequisition
    qs = PurchaseRequisition.objects.all()
    qs = _quote_scope(request, qs)
    item = get_object_or_404(qs, pk=pk)
    if item.status != 'draft':
        messages.error(request, f'Cannot submit — already {item.get_status_display()}.')
        return redirect('psa:requisition_detail', pk=item.pk)
    # 116.7: conflicts in a category whose standard needs approval are
    # accepted (recorded) before the requisition goes for approval.
    from customer360.standards import blocking_findings, blocking_message
    _blocking = blocking_findings('requisition', item)
    if _blocking:
        messages.error(request, blocking_message(_blocking))
        return redirect('psa:requisition_detail', pk=item.pk)
    item.status = 'submitted'
    item.save(update_fields=['status', 'updated_at'])
    AuditLog.log(
        user=request.user, action='update',
        organization=item.organization,
        object_type='psa.PurchaseRequisition', object_id=item.pk,
        object_repr=item.pr_number,
        description=f'Submitted requisition {item.pr_number} for approval',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Requisition {item.pr_number} submitted for approval.')
    return redirect('psa:requisition_detail', pk=item.pk)


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_approve_pr')
@require_http_methods(['POST'])
def requisition_decide(request, pk):
    from ..models import PurchaseRequisition
    qs = PurchaseRequisition.objects.all()
    qs = _quote_scope(request, qs)
    item = get_object_or_404(qs, pk=pk)
    if item.status != 'submitted':
        messages.error(request, f'Cannot decide — requisition is {item.get_status_display()}.')
        return redirect('psa:requisition_detail', pk=item.pk)

    decision = (request.POST.get('decision') or '').strip()
    note = (request.POST.get('decision_note') or '').strip()
    if decision == 'approve':
        item.status = 'approved'
    elif decision == 'reject':
        item.status = 'rejected'
    else:
        messages.error(request, 'Decision must be approve or reject.')
        return redirect('psa:requisition_detail', pk=item.pk)

    item.approver = request.user
    item.decided_at = timezone.now()
    item.decision_note = note
    item.save(update_fields=['status', 'approver', 'decided_at',
                             'decision_note', 'updated_at'])
    AuditLog.log(
        user=request.user, action='update',
        organization=item.organization,
        object_type='psa.PurchaseRequisition', object_id=item.pk,
        object_repr=item.pr_number,
        description=f'{decision.capitalize()}d requisition {item.pr_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Requisition {item.pr_number} {item.get_status_display().lower()}.')
    return redirect('psa:requisition_detail', pk=item.pk)


@login_required
@require_psa_enabled
@_msp_staff_only
@require_http_methods(['POST'])
def requisition_to_po(request, pk):
    """Convert an approved PR into a draft PO with the same line items.

    Either approve-PR or create-PO permission is sufficient — managers who
    approve the PR are usually the same people kicking off the PO step.
    """
    if not (
        user_has_perm(request.user, 'procurement_approve_pr')
        or user_has_perm(request.user, 'procurement_create_po')
    ):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied(
            "You don't have the 'procurement_approve_pr' or 'procurement_create_po' permission."
        )
    from ..models import (
        PurchaseRequisition, PurchaseOrder, PurchaseOrderLineItem,
    )
    qs = PurchaseRequisition.objects.all()
    qs = _quote_scope(request, qs)
    pr = get_object_or_404(qs, pk=pk)
    if pr.status != 'approved':
        messages.error(request, f'Cannot convert — requisition is {pr.get_status_display()}.')
        return redirect('psa:requisition_detail', pk=pr.pk)

    vendor_name = (request.POST.get('vendor_name') or '').strip() or 'Vendor TBD'
    vendor_email = (request.POST.get('vendor_email') or '').strip()

    po = PurchaseOrder.objects.create(
        organization=pr.organization,
        client_org=pr.client_org,
        requisition=pr,
        vendor_name=vendor_name[:200],
        vendor_email=vendor_email[:254],
        title=pr.title[:200],
        notes=pr.notes,
        tax_rate=pr.tax_rate,
        currency=pr.currency,
        created_by=request.user,
    )
    for li in pr.line_items.all():
        PurchaseOrderLineItem.objects.create(
            po=po,
            description=li.description,
            sku=li.sku,
            distributor_provider=li.distributor_provider,
            quantity=li.quantity,
            unit_price=li.unit_price,
            sort_order=li.sort_order,
        )
    po.recompute_totals()
    po.save(update_fields=['subtotal', 'tax_amount', 'total', 'updated_at'])

    pr.status = 'converted'
    pr.save(update_fields=['status', 'updated_at'])

    AuditLog.log(
        user=request.user, action='create',
        organization=po.organization,
        object_type='psa.PurchaseOrder', object_id=po.pk,
        object_repr=po.po_number,
        description=f'Converted {pr.pr_number} to PO {po.po_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Created {po.po_number} from {pr.pr_number}.')
    return redirect('psa:po_detail', pk=po.pk)


# --- Purchase Orders ---


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
def po_list(request):
    from ..models import PurchaseOrder
    org = get_request_organization(request)
    qs = PurchaseOrder.objects.select_related('client_org', 'created_by')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # Global View: every-customer reach only
        qs = qs.none()
    status = request.GET.get('status')
    if status in {c[0] for c in PurchaseOrder.STATUS_CHOICES}:
        qs = qs.filter(status=status)
    return render(request, 'psa/po_list.html', {
        'pos': qs.order_by('-created_at')[:200],
        'status_filter': status or '',
    })


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
def po_detail(request, pk):
    from ..distributor_orders import available_connections as _distributor_connections
    from ..models import PurchaseOrder
    from accounts.permission_utils import user_has_perm
    org = get_request_organization(request)
    qs = PurchaseOrder.objects.select_related(
        'client_org', 'organization', 'requisition', 'created_by',
    )
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    item = get_object_or_404(qs, pk=pk)
    from customer360.standards import document_context as _standards_context
    line_items = list(item.line_items.all())
    return render(request, 'psa/po_detail.html', {
        # 116.7: technology standards warnings for the order's customer.
        **_standards_context(request, 'purchase_order', item, line_items),
        'item': item,
        'line_items': line_items,
        'receipts': item.receipts.all().select_related('received_by').prefetch_related('lines__po_line'),
        'open_back_orders': item.back_orders.filter(status='open').select_related('po_line'),
        'can_edit_po': user_has_perm(request.user, 'procurement_create_po'),
        'can_send_po': user_has_perm(request.user, 'procurement_send_po'),
        'can_receive': user_has_perm(request.user, 'procurement_view'),
        # 73.2: distributor submissions and the connections an order can go to.
        'distributor_orders': list(item.distributor_orders.all()),
        # 73.7: vendor bills and returns of this order.
        'vendor_bills': list(item.vendor_bills.order_by('-bill_date', '-pk')),
        'vendor_rmas': list(item.vendor_rmas.order_by('-created_at')),
        'distributor_connections': (list(_distributor_connections(item))
                                    if user_has_perm(request.user, 'procurement_send_po') else []),
    })


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_create_po')
@require_http_methods(['GET', 'POST'])
def po_form(request, pk=None):
    from decimal import Decimal
    from ..models import PurchaseOrder, PurchaseOrderLineItem
    from core.models import Organization
    if pk:
        item = get_object_or_404(_for_customer(request, PurchaseOrder.objects.all()), pk=pk)
        _require_perm_at(request, 'procurement_create_po', item.organization_id)
        org = item.organization
    else:
        item = None
        org = get_request_organization(request)

    client_orgs = _customer_orgs(request).filter(is_active=True).order_by('name')

    # Phase 4.3: list of selectable vendors for the FK dropdown
    from assets.models import Vendor as ProcurementVendor
    vendor_choices = ProcurementVendor.objects.filter(is_active=True).order_by('name')

    def _render():
        from customer360.standards import document_context as _standards_context
        return render(request, 'psa/po_form.html', {
            **(_standards_context(request, 'purchase_order', item) if item and item.pk else {}),
            'item': item,
            'client_orgs': client_orgs,
            'status_choices': PurchaseOrder.STATUS_CHOICES,
            'line_items': item.line_items.all() if item else [],
            'selected_org_id': item.organization_id if item else (org.pk if org else None),
            'vendor_choices': vendor_choices,
        })

    if request.method == 'POST':
        posted_org_id = (request.POST.get('organization_id') or '').strip()
        if posted_org_id:
            try:
                item_org = _customer_orgs(request).get(pk=int(posted_org_id), is_active=True)
            except (Organization.DoesNotExist, ValueError, TypeError):
                messages.error(request, 'Invalid organization.')
                return _render()
        else:
            item_org = org
        if item_org is None:
            messages.error(request, 'Please choose an MSP organization for this PO.')
            return _render()

        # Phase 4.3 — vendor FK lookup (optional). If set, snapshot fields
        # auto-fill from the vendor row when the corresponding form field
        # is blank.
        vendor_obj = None
        vendor_id = (request.POST.get('vendor') or '').strip()
        if vendor_id:
            try:
                vendor_obj = ProcurementVendor.objects.get(pk=int(vendor_id))
            except (ProcurementVendor.DoesNotExist, ValueError, TypeError):
                vendor_obj = None

        title = (request.POST.get('title') or '').strip()
        vendor_name = (request.POST.get('vendor_name') or '').strip()
        # If user picked a vendor and didn't type a name, fall back to vendor.name
        if not vendor_name and vendor_obj:
            vendor_name = vendor_obj.name
        if not title or not vendor_name:
            messages.error(request, 'Title and vendor name are required.')
            return _render()

        from ..form_fields import PostedFields
        f = PostedFields(request.POST)
        client_org = item.client_org if item else None
        if f.has('client_org'):
            client_org_id = (request.POST.get('client_org') or '').strip()
            client_org = None
            if client_org_id:
                try:
                    client_org = _customer_orgs(request).get(pk=int(client_org_id))
                except (Organization.DoesNotExist, ValueError, TypeError):
                    f.malformed.append('client_org')
                    client_org = item.client_org if item else None
        _require_perm_at(request, 'procurement_create_po', item_org, client_org)

        if item is None:
            item = PurchaseOrder(
                organization=item_org,
                created_by=request.user,
            )
        item.organization = item_org
        item.client_org = client_org
        item.vendor = vendor_obj
        item.title = title[:200]
        item.vendor_name = vendor_name[:200]
        # Auto-fill snapshot fields from the vendor when the form field is blank
        posted_vendor_email = f.text('vendor_email', item.vendor_email or '')
        posted_vendor_phone = f.text('vendor_phone', item.vendor_phone or '')
        posted_vendor_address = f.text('vendor_address', item.vendor_address or '')
        if vendor_obj:
            posted_vendor_email = posted_vendor_email or (vendor_obj.contact_email or '')
            posted_vendor_phone = posted_vendor_phone or (vendor_obj.contact_phone or '')
            posted_vendor_address = posted_vendor_address or (vendor_obj.billing_address or '')
        item.vendor_email = posted_vendor_email[:254]
        item.vendor_phone = posted_vendor_phone[:40]
        item.vendor_address = posted_vendor_address
        item.notes = f.text('notes', item.notes)
        item.status = f.choice('status', item.status or 'draft',
                               {c[0] for c in PurchaseOrder.STATUS_CHOICES})
        item.issue_date = f.date('issue_date', item.issue_date)
        # Auto-fill expected delivery from issue_date + vendor lead time when
        # blank and a vendor is set.
        expected = f.date('expected_delivery_date', item.expected_delivery_date)
        if not expected and vendor_obj and item.issue_date:
            from datetime import timedelta as _td
            try:
                expected = (item.issue_date + _td(days=vendor_obj.default_lead_time_days)).isoformat() \
                    if hasattr(item.issue_date, 'isoformat') else None
            except Exception:
                expected = None
        elif not expected and vendor_obj:
            from datetime import timedelta as _td
            expected = (timezone.localdate() + _td(days=vendor_obj.default_lead_time_days)).isoformat()
        item.expected_delivery_date = expected or None
        # `po_flags` marks that the drop-ship checkbox was rendered.
        item.is_drop_ship = f.flag('is_drop_ship', item.is_drop_ship, 'po_flags')
        item.ship_to_name = f.text('ship_to_name', item.ship_to_name or '')[:200]
        item.ship_to_address = f.text('ship_to_address', item.ship_to_address or '')
        item.tax_rate = f.decimal('tax_rate', item.tax_rate, minimum=Decimal('0'), maximum=Decimal('100'))
        item.shipping_cost = f.decimal('shipping_cost', item.shipping_cost, minimum=Decimal('0'))
        item.currency = (f.text('currency', item.currency or 'USD') or 'USD')[:8]
        item.save()
        f.warn(request, 'Purchase order saved')

        line_problems = _procurement_save_lines(item, PurchaseOrderLineItem, request)
        if line_problems:
            messages.warning(request, 'Line items were not changed: ' + '; '.join(line_problems) + '.')
        item.recompute_totals()
        item.save(update_fields=['subtotal', 'tax_amount', 'total', 'updated_at'])

        AuditLog.log(
            user=request.user, action='update' if pk else 'create',
            organization=item_org,
            object_type='psa.PurchaseOrder', object_id=item.pk,
            object_repr=item.po_number,
            description=f'{"Updated" if pk else "Created"} purchase order {item.po_number}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Saved {item.po_number}.')
        return redirect('psa:po_detail', pk=item.pk)

    return _render()


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
def po_pdf(request, pk):
    from django.http import HttpResponse
    from ..po_pdf import render_po_pdf
    from ..models import PurchaseOrder
    org = get_request_organization(request)
    qs = PurchaseOrder.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    po = get_object_or_404(
        qs.select_related('client_org', 'organization'), pk=pk,
    )
    pdf_bytes = render_po_pdf(po)
    resp = HttpResponse(pdf_bytes, content_type='application/pdf')
    disposition = 'attachment' if request.GET.get('download') else 'inline'
    resp['Content-Disposition'] = f'{disposition}; filename="{po.po_number}.pdf"'
    return resp


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_send_po')
@require_http_methods(['POST'])
def po_send(request, pk):
    from ..po_pdf import email_po
    from ..models import PurchaseOrder
    org = get_request_organization(request)
    qs = PurchaseOrder.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    po = get_object_or_404(qs.select_related('client_org', 'organization'), pk=pk)
    recipient = (request.POST.get('recipient') or po.vendor_email or '').strip()
    subject = (request.POST.get('subject') or '').strip()
    body = (request.POST.get('body') or '').strip()
    if not recipient or '@' not in recipient:
        messages.error(request, 'Provide a valid vendor recipient email.')
        return redirect('psa:po_detail', pk=po.pk)
    try:
        ok = email_po(po, recipient=recipient, subject=subject, body=body)
    except Exception as exc:
        messages.error(request, f'Email failed: {exc}')
        return redirect('psa:po_detail', pk=po.pk)
    if ok:
        if po.status == 'draft':
            po.status = 'sent'
            po.sent_at = timezone.now()
            po.save(update_fields=['status', 'sent_at', 'updated_at'])
        AuditLog.log(
            user=request.user, action='update',
            organization=po.organization,
            object_type='psa.PurchaseOrder', object_id=po.pk,
            object_repr=po.po_number,
            description=f'Emailed PO {po.po_number} to {recipient}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Sent PO {po.po_number} to {recipient}.')
    else:
        messages.error(request, 'Email send returned 0 recipients.')
    return redirect('psa:po_detail', pk=po.pk)


# ---------------------------------------------------------------------------
# 73.2 — Distributor ordering (submit a PO through a distributor's API)
# ---------------------------------------------------------------------------

def _po_for_request(request, pk):
    from ..models import PurchaseOrder
    org = get_request_organization(request)
    qs = PurchaseOrder.objects.select_related('client_org', 'organization')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    return get_object_or_404(qs, pk=pk)


def _audit_distributor_order(request, po, description, order):
    AuditLog.log(
        user=request.user, action='update', organization=po.organization,
        object_type='psa.PurchaseOrder', object_id=po.pk, object_repr=po.po_number,
        description=description, ip_address=_client_ip(request), path=request.path,
        extra_data={'event': 'distributor_order', 'distributor_order': order.pk if order else None,
                    'connection': order.connection_name if order else ''},
    )


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_send_po')
@require_http_methods(['POST'])
def po_distributor_submit(request, pk):
    from ..distributor_orders import OrderError, available_connections, submit_po
    po = _po_for_request(request, pk)
    conn_id = (request.POST.get('connection') or '').strip()
    conn = available_connections(po).filter(pk=conn_id).first() if conn_id.isdigit() else None
    if conn is None:
        messages.error(request, 'Choose an active distributor connection.')
        return redirect('psa:po_detail', pk=po.pk)
    if request.POST.get('confirm') != 'yes':
        messages.error(request, 'Confirm that the order should be placed with the distributor.')
        return redirect('psa:po_detail', pk=po.pk)
    try:
        order = submit_po(po, conn, request.user)
    except OrderError as exc:
        messages.error(request, str(exc))
        return redirect('psa:po_detail', pk=po.pk)
    if order.state == 'failed':
        _audit_distributor_order(request, po, f'Distributor order for {po.po_number} to {conn.name} failed', order)
        messages.error(request, f'{conn.name} did not accept the order: {order.error}')
    else:
        _audit_distributor_order(
            request, po, f'Submitted {po.po_number} to {conn.name} (order {order.external_order_id})', order)
        messages.success(request, f'Submitted to {conn.name}: order {order.external_order_id}'
                                  + (f' ({order.distributor_status})' if order.distributor_status else '') + '.')
    return redirect('psa:po_detail', pk=po.pk)


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_send_po')
@require_http_methods(['POST'])
def po_distributor_refresh(request, pk, order_id):
    from ..distributor_orders import refresh_order
    po = _po_for_request(request, pk)
    order = get_object_or_404(po.distributor_orders.select_related('connection'), pk=order_id)
    ok, msg = refresh_order(order)
    (messages.success if ok else messages.error)(request, f'{order.connection_name}: {msg}')
    return redirect('psa:po_detail', pk=po.pk)


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_send_po')
@require_http_methods(['POST'])
def po_distributor_cancel(request, pk, order_id):
    """Stop tracking a submission here (e.g. cancelled by phone). It does not
    cancel anything at the distributor, and says so."""
    po = _po_for_request(request, pk)
    order = get_object_or_404(po.distributor_orders, pk=order_id, state='submitted')
    order.state = 'cancelled'
    order.save(update_fields=['state'])
    _audit_distributor_order(request, po, f'Marked distributor order {order.external_order_id or order.pk} for '
                                          f'{po.po_number} as cancelled in Clientst0r', order)
    messages.info(request, 'Marked as cancelled here. This does not cancel the order at the distributor.')
    return redirect('psa:po_detail', pk=po.pk)


# ---------------------------------------------------------------------------
# Procurement (Phase 4.2) — Receiving + back-orders + serial-number capture
# ---------------------------------------------------------------------------

def _recompute_po_status(po):
    """Set PO status to draft / partial / received based on line aggregates."""
    if po.status in ('cancelled', 'void', 'draft'):
        return
    total_qty = sum((l.quantity or 0) for l in po.line_items.all())
    received_qty = sum((l.received_quantity or 0) for l in po.line_items.all())
    if total_qty == 0:
        return
    if received_qty == 0:
        # Don't downgrade from sent/acknowledged
        return
    if received_qty < total_qty:
        po.status = 'partial'
    else:
        po.status = 'received'
        # Close any open back-orders
        po.back_orders.filter(status='open').update(
            status='filled', closed_at=timezone.now(),
        )
    po.save(update_fields=['status'])


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
@require_http_methods(['GET', 'POST'])
def po_receive(request, pk):
    """
    GET: render receiving form for an open PO (one row per line item with
    a 'qty received' input, optional serial-numbers comma-separated
    textarea, carrier + tracking inputs).
    POST: create POReceipt + POReceiptLine rows, roll up
    PurchaseOrderLineItem.received_quantity, recompute PO status,
    create POBackOrder rows for shorted lines, optionally create
    assets.Asset rows from captured serial numbers, audit-log.
    """
    from ..models import (
        PurchaseOrder,
    )
    org = get_request_organization(request)
    qs = PurchaseOrder.objects.select_related('client_org', 'organization')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    po = get_object_or_404(qs, pk=pk)

    # Recording a delivery changes the order (quantities, status, back-orders)
    # and creates assets, so it needs the right to edit purchase orders.
    if request.method == 'POST':
        from accounts.permission_utils import user_has_perm
        if not user_has_perm(request.user, 'procurement_create_po'):
            raise PermissionDenied

    # Nothing arrives against an order that was never sent or has been closed
    # out; the PO page only offers Receive Items for sent / acknowledged /
    # partial orders, and the URL now holds to the same rule.
    if po.status in ('draft', 'cancelled', 'void'):
        messages.error(request, f'{po.po_number} is {po.get_status_display().lower()}; items cannot be received against it.')
        return redirect('psa:po_detail', pk=po.pk)

    if request.method == 'POST':
        from ..receiving import ReceivingError, parse_receipt, record_receipt

        plan = parse_receipt(po, request.POST)
        if plan.errors:
            for err in plan.errors:
                messages.error(request, err)
            return redirect('psa:po_receive', pk=po.pk)
        try:
            receipt, summary = record_receipt(
                po, plan, request.user,
                carrier=(request.POST.get('carrier') or '').strip()[:80],
                tracking=(request.POST.get('tracking_number') or '').strip()[:120],
                notes=(request.POST.get('notes') or '').strip(),
                drop_ship_confirmed=(request.POST.get('is_drop_ship_confirmed') == 'on'),
            )
        except ReceivingError as exc:
            messages.error(request, f'Nothing was recorded: {exc}')
            return redirect('psa:po_receive', pk=po.pk)
        _recompute_po_status(po)
        AuditLog.log(
            user=request.user, action='update',
            organization=po.organization,
            object_type='psa.PurchaseOrder', object_id=po.pk, object_repr=po.po_number,
            description=(f'Received against {po.po_number} (receipt #{receipt.pk}): {summary["lines"]} line(s), '
                         f'{summary["stock_units"]} unit(s) into stock, {summary["assets"]} asset(s)'),
            ip_address=_client_ip(request), path=request.path,
        )
        for note in plan.notices:
            messages.warning(request, note)
        messages.success(request, f'Receipt #{receipt.pk} recorded: {summary["stock_units"]} unit(s) into stock, '
                                  f'{summary["assets"]} asset(s).')
        return redirect('psa:po_detail', pk=po.pk)

    return render(request, 'psa/po_receive_form.html', {
        'po': po,
        'line_items': po.line_items.all(),
        'prior_receipts': po.receipts.all().select_related('received_by').prefetch_related('lines__po_line'),
    })


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
def back_order_list(request):
    from ..models import POBackOrder
    org = get_request_organization(request)
    status = (request.GET.get('status') or 'open').strip()
    qs = POBackOrder.objects.select_related('po', 'po_line', 'po__client_org', 'po__organization')
    if org is not None:
        qs = qs.filter(po__organization=org)
    elif not is_cross_tenant_user(request):  # Global View: every-customer reach only
        qs = qs.none()
    if status != 'all':
        qs = qs.filter(status=status)
    from accounts.permission_utils import user_has_perm
    return render(request, 'psa/back_order_list.html', {
        'back_orders': qs.order_by('-created_at')[:300],
        'status_filter': status,
        'can_cancel': user_has_perm(request.user, 'procurement_create_po'),
    })


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_create_po')
@require_http_methods(['POST'])
def back_order_cancel(request, pk):
    from ..models import POBackOrder
    org = get_request_organization(request)
    qs = POBackOrder.objects.select_related('po')
    if org is not None:
        qs = qs.filter(po__organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    bo = get_object_or_404(qs, pk=pk)
    if bo.status == 'open':
        bo.status = 'cancelled'
        bo.closed_at = timezone.now()
        bo.save(update_fields=['status', 'closed_at'])
        try:
            AuditLog.log(
                user=request.user, action='update',
                organization=bo.po.organization,
                object_type='psa.POBackOrder', object_id=bo.pk,
                object_repr=str(bo),
                description=f'Cancelled back-order on {bo.po.po_number}',
                ip_address=_client_ip(request), path=request.path,
            )
        except Exception:
            pass
        messages.success(request, 'Back-order cancelled.')
    else:
        messages.info(request, 'Back-order is not open; nothing changed.')
    return redirect('psa:back_order_list')


# ---------------------------------------------------------------------------
# Phase 4.3 — Vendor CRUD (procurement metadata on assets.Vendor)
# ---------------------------------------------------------------------------

@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
def vendor_list(request):
    """List all procurement vendors with key metadata + open POs counts."""
    from assets.models import Vendor
    from datetime import timedelta as _td
    from django.db.models import Count, Sum, Q
    from accounts.permission_utils import orgs_with_perm, user_has_perm

    cutoff = timezone.now() - _td(days=30)
    open_statuses = ['draft', 'sent', 'acknowledged', 'partial']
    # Vendors are MSP-wide; the figures count only the purchase orders of
    # customers this technician holds procurement_view for.
    allowed = orgs_with_perm(request.user, 'procurement_view')
    in_reach = Q() if allowed is None else Q(purchase_orders__organization_id__in=allowed)
    vendors = Vendor.objects.annotate(
        open_pos_count=Count(
            'purchase_orders',
            filter=in_reach & Q(purchase_orders__status__in=open_statuses),
        ),
        spend_30d=Sum(
            'purchase_orders__total',
            filter=in_reach & Q(purchase_orders__created_at__gte=cutoff),
        ),
    ).order_by('name')

    show_inactive = (request.GET.get('show_inactive') or '0') == '1'
    if not show_inactive:
        vendors = vendors.filter(is_active=True)

    return render(request, 'psa/vendor_list.html', {
        'vendors': vendors,
        'show_inactive': show_inactive,
        'can_edit': user_has_perm(request.user, 'procurement_create_po'),
    })


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
def vendor_detail(request, pk):
    """Vendor detail: metadata header, open POs, recent POs, 90d spend."""
    from assets.models import Vendor
    from ..models import PurchaseOrder
    from datetime import timedelta as _td
    from decimal import Decimal as _Dec
    from django.db.models import Sum
    from accounts.permission_utils import orgs_with_perm, user_has_perm

    vendor = get_object_or_404(Vendor, pk=pk)

    # Only orders of customers this technician holds procurement_view for.
    pos = PurchaseOrder.objects.filter(vendor=vendor)
    allowed = orgs_with_perm(request.user, 'procurement_view')
    if allowed is not None:
        pos = pos.filter(organization_id__in=allowed)
    open_statuses = ['draft', 'sent', 'acknowledged', 'partial']
    closed_statuses = ['received', 'cancelled', 'void']

    open_pos = pos.filter(status__in=open_statuses).select_related(
        'client_org', 'organization').order_by('-created_at')
    recent_pos = pos.filter(status__in=closed_statuses).select_related(
        'client_org', 'organization').order_by('-created_at')[:10]

    cutoff = timezone.now() - _td(days=90)
    spend_90d = pos.filter(created_at__gte=cutoff).aggregate(
        total=Sum('total'))['total'] or _Dec('0')

    return render(request, 'psa/vendor_detail.html', {
        'vendor': vendor,
        'open_pos': open_pos,
        'recent_pos': recent_pos,
        'spend_90d': spend_90d,
        'can_edit': user_has_perm(request.user, 'procurement_create_po'),
    })


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_create_po')
@require_http_methods(['GET', 'POST'])
def vendor_form(request, pk=None):
    """Create or edit a procurement vendor."""
    from assets.models import Vendor
    from django.utils.text import slugify

    vendor = get_object_or_404(Vendor, pk=pk) if pk else None

    if request.method == 'POST':
        name = (request.POST.get('name') or '').strip()
        if not name:
            messages.error(request, 'Vendor name is required.')
            return render(request, 'psa/vendor_form.html', {
                'vendor': vendor,
                'payment_terms_choices': Vendor.PAYMENT_TERMS_CHOICES,
                'contact_method_choices': Vendor.CONTACT_METHOD_CHOICES,
            })

        if vendor is None:
            base = slugify(name) or 'vendor'
            slug = base
            i = 2
            while Vendor.objects.filter(slug=slug).exists():
                slug = f'{base}-{i}'
                i += 1
            vendor = Vendor(name=name, slug=slug)
        else:
            vendor.name = name[:200]

        # Basic fields
        vendor.website = (request.POST.get('website') or '').strip()[:200]
        vendor.support_url = (request.POST.get('support_url') or '').strip()[:200]
        vendor.support_phone = (request.POST.get('support_phone') or '').strip()[:50]
        vendor.description = (request.POST.get('description') or '').strip()
        vendor.is_active = (request.POST.get('is_active') == 'on')

        # Procurement metadata
        try:
            lt = int(request.POST.get('default_lead_time_days') or 7)
            vendor.default_lead_time_days = max(0, min(lt, 365))
        except (TypeError, ValueError):
            vendor.default_lead_time_days = 7
        valid_terms = {c[0] for c in Vendor.PAYMENT_TERMS_CHOICES}
        terms = (request.POST.get('payment_terms') or '').strip()
        vendor.payment_terms = terms if terms in valid_terms else ''
        valid_methods = {c[0] for c in Vendor.CONTACT_METHOD_CHOICES}
        method = (request.POST.get('preferred_contact_method') or '').strip()
        vendor.preferred_contact_method = method if method in valid_methods else ''
        vendor.contact_email = (request.POST.get('contact_email') or '').strip()[:254]
        vendor.contact_phone = (request.POST.get('contact_phone') or '').strip()[:40]
        vendor.billing_address = (request.POST.get('billing_address') or '').strip()
        vendor.account_number = (request.POST.get('account_number') or '').strip()[:80]
        vendor.notes = (request.POST.get('notes') or '').strip()
        vendor.distributor_provider = (request.POST.get('distributor_provider') or '').strip()[:40]

        vendor.save()

        AuditLog.log(
            user=request.user, action='update' if pk else 'create',
            organization=None,
            object_type='assets.Vendor', object_id=vendor.pk,
            object_repr=vendor.name,
            description=f'{"Updated" if pk else "Created"} vendor {vendor.name}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Saved vendor "{vendor.name}".')
        return redirect('psa:vendor_detail', pk=vendor.pk)

    return render(request, 'psa/vendor_form.html', {
        'vendor': vendor,
        'payment_terms_choices': Vendor.PAYMENT_TERMS_CHOICES,
        'contact_method_choices': Vendor.CONTACT_METHOD_CHOICES,
    })


# ---------------------------------------------------------------------------
# Phase 4.4 — One-click PO from accepted quote
# ---------------------------------------------------------------------------


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_create_po')
def quote_to_po(request, pk):
    """
    POST: create a draft PurchaseOrder from an accepted Quote.
    Copies line items, sets status='draft', links via po.source_quote
    (and an audit-crumb in po.notes back to the source quote).

    Optional vendor preselection via POST/GET ``vendor_id`` / ``vendor``.
    """
    from ..models import Quote, PurchaseOrder, PurchaseOrderLineItem

    qs = Quote.objects.select_related('client_org', 'organization')
    qs = _quote_scope(request, qs)
    quote = get_object_or_404(qs, pk=pk)

    if quote.status != 'accepted':
        messages.error(request, 'Only accepted quotes can be converted to a PO.')
        return redirect('psa:quote_detail', pk=quote.pk)

    if request.method != 'POST':
        # Optional GET-style preview / confirm; redirect for safety.
        return redirect('psa:quote_detail', pk=quote.pk)

    # Optional vendor pre-fill
    vendor = None
    vendor_id = request.POST.get('vendor_id') or request.GET.get('vendor') or ''
    if vendor_id:
        try:
            from assets.models import Vendor
            vendor = Vendor.objects.filter(pk=int(vendor_id)).first()
        except (ValueError, TypeError):
            vendor = None

    po = PurchaseOrder(
        organization=quote.organization,
        client_org=quote.client_org,
        source_quote=quote,
        title=f'PO from quote {quote.quote_number}'[:200],
        status='draft',
        vendor=vendor,
        vendor_name=(vendor.name if vendor else '')[:200] or 'Vendor TBD',
        vendor_email=(getattr(vendor, 'contact_email', '') or '')[:254],
        vendor_phone=(getattr(vendor, 'contact_phone', '') or '')[:40],
        vendor_address=getattr(vendor, 'billing_address', '') or '',
        currency=getattr(quote, 'currency', 'USD') or 'USD',
        tax_rate=getattr(quote, 'tax_rate', 0) or 0,
        notes=f'Auto-created from accepted quote {quote.quote_number}.',
        created_by=request.user,
    )
    if vendor and getattr(vendor, 'default_lead_time_days', 0):
        from datetime import timedelta
        po.expected_delivery_date = timezone.localdate() + timedelta(days=vendor.default_lead_time_days)
    po.save()  # PO number auto-assigned via save() override

    # Copy line items — QuoteLineItem has description / quantity /
    # unit_price / sort_order (no sku / distributor on quote lines).
    # 103.4: only the lines the customer chose are ordered.
    for i, ql in enumerate(quote.line_items.filter(is_selected=True).order_by('sort_order', 'pk')):
        PurchaseOrderLineItem.objects.create(
            po=po,
            description=ql.description or '',
            sku=getattr(ql, 'sku', '') or '',
            distributor_provider=getattr(ql, 'distributor_provider', '') or '',
            quantity=ql.quantity or 0,
            unit_price=ql.unit_price or 0,
            sort_order=i,
        )

    po.recompute_totals()
    po.save(update_fields=['subtotal', 'tax_amount', 'total', 'updated_at'])

    # Audit-log the conversion
    try:
        AuditLog.log(
            user=request.user, action='create',
            organization=po.organization,
            object_type='psa.PurchaseOrder',
            object_id=po.pk,
            object_repr=po.po_number,
            description=f'Created PO {po.po_number} from quote {quote.quote_number}',
            ip_address=_client_ip(request), path=request.path,
        )
    except Exception:
        pass

    messages.success(
        request,
        f'PO {po.po_number} drafted from quote {quote.quote_number}. '
        f'Pick a vendor and review before sending.',
    )
    return redirect('psa:po_edit', pk=po.pk)
