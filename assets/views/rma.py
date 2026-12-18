"""RMA tracking, serial search and serial events.

assets.views.rma: moved verbatim from assets/views.py (roadmap 153.71).
"""
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from core.middleware import get_request_organization
from core.decorators import require_write
from core.tenancy import get_org_object_or_404
from ..models import Asset
from monitoring.access import org_flag_required, owner
from core.tenancy import is_cross_tenant_user


# ---------------------------------------------------------------------------
# Phase 13 v4 (v3.17.261) — RMA tracking views
# ---------------------------------------------------------------------------

@login_required
def rma_list(request):
    """List RMA returns scoped to the active organization. Supports an
    optional ?status= filter and a ?q= search across rma_number /
    serial_number / vendor name."""
    from ..models import RMAReturn
    org = get_request_organization(request)
    qs = RMAReturn.objects.for_organization(org).select_related('vendor', 'asset', 'purchase_order')

    status = (request.GET.get('status') or '').strip()
    if status:
        qs = qs.filter(status=status)

    q = (request.GET.get('q') or '').strip()
    if q:
        from django.db.models import Q
        qs = qs.filter(
            Q(rma_number__icontains=q)
            | Q(serial_number__icontains=q)
            | Q(vendor__name__icontains=q)
            | Q(reason__icontains=q)
        )

    open_count = RMAReturn.objects.for_organization(org).exclude(
        status__in=list(RMAReturn.TERMINAL_STATUSES)
    ).count()

    return render(request, 'assets/rma_list.html', {
        'rmas': qs.order_by('-opened_at')[:200],
        'status_choices': RMAReturn.STATUS_CHOICES,
        'current_status': status,
        'q': q,
        'open_count': open_count,
    })


@login_required
@require_write
@org_flag_required('assets_create')
def rma_create(request):
    """Create a new RMA. Vendor + reason are the only required fields."""
    from ..models import RMAReturn, Vendor
    from psa.models import PurchaseOrder
    org = get_request_organization(request)
    if org is None:
        messages.error(request, 'Pick an organization before opening an RMA.')
        return redirect('assets:rma_list')

    if request.method == 'POST':
        vendor_id = request.POST.get('vendor') or ''
        rma_number = (request.POST.get('rma_number') or '').strip()
        serial_number = (request.POST.get('serial_number') or '').strip()
        reason = (request.POST.get('reason') or '').strip()
        notes = (request.POST.get('notes') or '').strip()
        asset_id = request.POST.get('asset') or ''
        po_id = request.POST.get('purchase_order') or ''

        if not reason:
            messages.error(request, 'Reason is required.')
            return redirect('assets:rma_create')

        rma = RMAReturn(organization=org, reason=reason, notes=notes,
                        rma_number=rma_number, serial_number=serial_number)
        if vendor_id:
            try:
                rma.vendor = Vendor.objects.get(pk=vendor_id)
            except Vendor.DoesNotExist:
                pass
        if asset_id:
            rma.asset = Asset.objects.filter(organization=org, pk=asset_id).first()
        if po_id:
            # Only this customer's purchase orders (the form offers no others).
            rma.purchase_order = PurchaseOrder.objects.filter(organization=org, pk=po_id).first()
        rma._serial_actor = request.user  # serial history (assets.serial_lifecycle)
        rma.save()
        messages.success(request, f'Opened RMA {rma.rma_number or rma.pk}.')
        return redirect('assets:rma_detail', pk=rma.pk)

    return render(request, 'assets/rma_form.html', {
        'vendors': Vendor.objects.filter(is_active=True).order_by('name'),
        'assets': Asset.objects.filter(organization=org).order_by('name')[:500],
        'purchase_orders': PurchaseOrder.objects.filter(organization=org).order_by('-issue_date')[:200],
    })


@login_required
def rma_detail(request, pk):
    from ..models import RMAReturn
    org = get_request_organization(request)
    rma = get_object_or_404(RMAReturn.objects.for_organization(org)
                            .select_related('vendor', 'asset', 'purchase_order'),
                            pk=pk)
    return render(request, 'assets/rma_detail.html', {'rma': rma})


@login_required
@require_write
@org_flag_required('assets_edit', owner('assets.RMAReturn'))
def rma_transition(request, pk):
    """POST-only — transition RMA status. The form passes ?status=NEW
    plus optional fields specific to terminal states (replacement_serial,
    refund_amount)."""
    from ..models import RMAReturn
    if request.method != 'POST':
        return redirect('assets:rma_detail', pk=pk)
    org = get_request_organization(request)
    rma = get_object_or_404(RMAReturn.objects.for_organization(org), pk=pk)
    new_status = (request.POST.get('status') or '').strip()
    try:
        rma.transition(new_status)
    except ValueError as e:
        messages.error(request, str(e))
        return redirect('assets:rma_detail', pk=pk)
    if new_status == 'replaced':
        rma.replacement_serial = (request.POST.get('replacement_serial') or '').strip()
    elif new_status == 'refunded':
        try:
            rma.refund_amount = request.POST.get('refund_amount') or None
        except (TypeError, ValueError):
            rma.refund_amount = None
    rma._serial_actor = request.user  # serial history (assets.serial_lifecycle)
    rma.save()
    messages.success(request, f'RMA marked {rma.get_status_display()}.')
    return redirect('assets:rma_detail', pk=pk)


# ---------------------------------------------------------------------------
# Phase 13 — serial lifecycle: search by serial, record a lifecycle event
# ---------------------------------------------------------------------------

@login_required
def serial_search(request):
    """Serial history search. Scoped to the active customer (and its
    sites); staff in global view search every customer."""
    from ..models import SerialEvent, RMAReturn
    from .. import serial_lifecycle
    org = get_request_organization(request)
    in_global_view = not org and is_cross_tenant_user(request)
    if in_global_view:
        events, assets, rmas = SerialEvent.objects.all(), Asset.objects.all(), RMAReturn.objects.all()
    else:
        events = SerialEvent.objects.for_organization(org)
        assets = Asset.objects.for_organization(org)
        rmas = RMAReturn.objects.for_organization(org)

    q = (request.GET.get('q') or '').strip()
    key = serial_lifecycle.normalize(q)
    groups = []
    if key:
        found = (serial_lifecycle.search(events, q)
                 .select_related('organization', 'asset', 'rma', 'purchase_order', 'actor')
                 .order_by('serial_key', 'organization__name', 'occurred_at', 'id')[:500])
        by_serial = {}
        for ev in found:
            by_serial.setdefault((ev.serial_key, ev.organization_id), {'events': [], 'assets': [], 'rmas': [],
                                                                        'organization': ev.organization,
                                                                        'serial': ev.serial_number})
            by_serial[(ev.serial_key, ev.organization_id)]['events'].append(ev)
        # Assets and RMAs whose serial matches, including units recorded
        # before serial tracking existed (they have no events yet).
        for a in assets.filter(serial_number__icontains=key).select_related('organization')[:500]:
            k = serial_lifecycle.normalize(a.serial_number)
            if key in k:
                g = by_serial.setdefault((k, a.organization_id), {
                    'events': [], 'assets': [], 'rmas': [], 'organization': a.organization,
                    'serial': a.serial_number})
                g['assets'].append(a)
        for r in rmas.filter(serial_number__icontains=key).select_related('vendor')[:500]:
            k = serial_lifecycle.normalize(r.serial_number)
            if (k, r.organization_id) in by_serial:
                by_serial[(k, r.organization_id)]['rmas'].append(r)
        groups = sorted(by_serial.values(), key=lambda g: (g['serial'].upper(), str(g['organization'])))
        for g in groups:
            g['last'] = g['events'][-1] if g['events'] else None
    return render(request, 'assets/serial_search.html', {
        'q': q, 'groups': groups[:200], 'in_global_view': in_global_view,
    })


@login_required
@require_write
@org_flag_required('assets_edit', owner(Asset))
def asset_serial_event_add(request, pk):
    """POST: record a manual lifecycle event (returned / retired / disposed /
    note) for the asset's current serial."""
    import datetime as _dt
    from django.utils import timezone as _tz
    from django.utils.dateparse import parse_date
    from ..models import SerialEvent
    from .. import serial_lifecycle
    if request.method != 'POST':
        return redirect('assets:asset_detail', pk=pk)
    org = get_request_organization(request)
    if org is None and (request.user.is_superuser or getattr(request, 'is_staff_user', False)):
        asset = get_object_or_404(Asset, pk=pk)
    else:
        asset = get_org_object_or_404(Asset, org, pk=pk)
    back = reverse('assets:asset_detail', args=[asset.pk]) + '#serial-history'
    event_type = (request.POST.get('event_type') or '').strip()
    if event_type not in SerialEvent.MANUAL_EVENTS:
        messages.error(request, 'Pick returned, retired, disposed or note.')
        return redirect(back)
    if not serial_lifecycle.normalize(asset.serial_number):
        messages.error(request, 'This asset has no serial number to record history for.')
        return redirect(back)
    notes = (request.POST.get('notes') or '').strip()[:2000]
    if event_type == 'note' and not notes:
        messages.error(request, 'A note needs some text.')
        return redirect(back)
    when = None
    raw_day = (request.POST.get('occurred_on') or '').strip()
    if raw_day:
        try:
            day = parse_date(raw_day)
        except ValueError:
            day = None
        if day is None:
            messages.error(request, 'The date is not valid.')
            return redirect(back)
        if day > _tz.localdate():
            messages.error(request, 'The date cannot be in the future.')
            return redirect(back)
        when = _tz.make_aware(_dt.datetime.combine(day, _dt.time(12, 0)))
    ev = serial_lifecycle.record(asset.organization, asset.serial_number, event_type, asset=asset,
                                 actor=request.user, notes=notes, when=when)
    try:
        from audit.models import AuditLog
        AuditLog.log(user=request.user, action='update', organization=asset.organization,
                     object_type='asset', object_id=asset.pk, object_repr=asset.name,
                     description=f'Serial {asset.serial_number}: {ev.get_event_type_display()}',
                     path=request.path)
    except Exception:  # noqa: BLE001 - the audit row must not block the record
        pass
    messages.success(request, f'Recorded "{ev.get_event_type_display()}" for serial {asset.serial_number}.')
    return redirect(back)
