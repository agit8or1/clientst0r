"""Pages of the vendor directory (158)."""
from __future__ import annotations

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render

from . import access, audit, vendors
from .forms import VendorForm
from .models import VendorProduct

VIEW, EDIT = 'crypto_view', 'crypto_manage_policies'
SHOWN = 100


@access.require_staff_perm(VIEW)
def vendor_list(request):
    rows, query, status = VendorProduct.objects.all(), request.GET.get('q', '').strip()[:100], request.GET.get('status', '')
    if query:
        rows = rows.filter(Q(vendor__icontains=query) | Q(product__icontains=query))
    if status in dict(VendorProduct.STATUSES):
        rows = rows.filter(status=status)
    page = Paginator(rows, 50).get_page(request.GET.get('page'))
    for row in page:
        row.due = vendors.due(row)
    return render(request, 'crypto_security/vendor_list.html', {
        'page': page, 'query': query, 'status': status, 'statuses': VendorProduct.STATUSES,
        'can_edit': access.can_manage_install(request.user, EDIT)})


@access.require_staff_perm(VIEW)
def vendor_detail(request, pk):
    row = get_object_or_404(VendorProduct.objects.select_related('owner', 'updated_by'), pk=pk)
    ids = access.org_ids(request.user, 'crypto_view_inventory')
    records, assets = vendors.records(row, ids), vendors.assets(row, ids)
    return render(request, 'crypto_security/vendor_detail.html', {
        'row': row, 'due': vendors.due(row), 'letter': vendors.letter(row), 'shown': SHOWN,
        'records': records.select_related('organization')[:SHOWN], 'record_count': records.count(),
        'assets': assets.select_related('organization')[:SHOWN], 'asset_count': assets.count(),
        'can_edit': access.can_manage_install(request.user, EDIT)})


@access.require_install_perm(EDIT)
def vendor_edit(request, pk=None):
    row = get_object_or_404(VendorProduct, pk=pk) if pk else VendorProduct()
    form = VendorForm(request.POST or None, instance=row)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            form.instance.updated_by = request.user
            saved = form.save()
            audit.record(request, 'update' if pk else 'create', saved, 'Vendor statement saved',
                         event='crypto_vendor_saved', changes={name: True for name in form.changed_data})
        messages.success(request, 'Saved.')
        return redirect('crypto_security:vendor_detail', pk=saved.pk)
    return render(request, 'crypto_security/vendor_form.html', {'form': form, 'row': row if pk else None})
