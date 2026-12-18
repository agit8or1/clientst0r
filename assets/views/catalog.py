"""Equipment catalog: vendors and equipment models (MSP staff).

assets.views.catalog: moved verbatim from assets/views.py (roadmap 153.71).
"""
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from core.middleware import get_request_organization
from ..views_custom import can_manage_asset_catalog, require_catalog_manager


# ========================================
# Equipment Catalog Management Views
# ========================================

def _catalog_staff_only(view_fn):
    """The equipment catalog's vendor and model lists are for MSP staff, the
    same people the sidebar shows them to (psa.visibility.is_msp_staff);
    customer users get 403. Goes under @login_required so anonymous requests
    still reach the sign-in redirect."""
    from functools import wraps
    from django.core.exceptions import PermissionDenied
    from psa.visibility import is_msp_staff

    @wraps(view_fn)
    def wrapped(request, *args, **kwargs):
        if not is_msp_staff(request.user):
            raise PermissionDenied('The equipment catalog is available to MSP staff only.')
        return view_fn(request, *args, **kwargs)
    return wrapped


@login_required
@_catalog_staff_only
def vendor_list(request):
    """List all hardware vendors."""
    from ..models import Vendor
    vendors = Vendor.objects.filter(is_active=True).order_by('name')

    return render(request, 'assets/vendor_list.html', {
        'can_manage_catalog': can_manage_asset_catalog(request.user),
        'vendors': vendors,
    })


@login_required
@_catalog_staff_only
def vendor_detail(request, pk):
    """View vendor details with equipment models."""
    from ..models import Vendor, EquipmentModel
    vendor = get_object_or_404(Vendor, pk=pk)

    equipment_models = EquipmentModel.objects.filter(
        vendor=vendor,
        is_active=True
    ).order_by('equipment_type', 'model_name')

    # Group by equipment type
    models_by_type = {}
    for model in equipment_models:
        if model.equipment_type not in models_by_type:
            models_by_type[model.equipment_type] = []
        models_by_type[model.equipment_type].append(model)

    return render(request, 'assets/vendor_detail.html', {
        'can_manage_catalog': can_manage_asset_catalog(request.user),
        'vendor': vendor,
        'equipment_models': equipment_models,
        'models_by_type': models_by_type,
    })


@login_required
@require_catalog_manager
def vendor_create(request):
    """Create new hardware vendor."""
    from ..forms import VendorForm

    if request.method == 'POST':
        form = VendorForm(request.POST)
        if form.is_valid():
            vendor = form.save()
            messages.success(request, f"Vendor '{vendor.name}' created successfully.")
            return redirect('assets:vendor_detail', pk=vendor.pk)
    else:
        form = VendorForm()

    return render(request, 'assets/vendor_form.html', {
        'form': form,
        'action': 'Create',
    })


@login_required
@require_catalog_manager
def vendor_edit(request, pk):
    """Edit existing vendor."""
    from ..forms import VendorForm
    from ..models import Vendor
    vendor = get_object_or_404(Vendor, pk=pk)

    if request.method == 'POST':
        form = VendorForm(request.POST, instance=vendor)
        if form.is_valid():
            vendor = form.save()
            messages.success(request, f"Vendor '{vendor.name}' updated successfully.")
            return redirect('assets:vendor_detail', pk=vendor.pk)
    else:
        form = VendorForm(instance=vendor)

    return render(request, 'assets/vendor_form.html', {
        'form': form,
        'vendor': vendor,
        'action': 'Edit',
    })


@login_required
@_catalog_staff_only
def equipment_model_list(request):
    """List all equipment models with filtering."""
    from ..models import EquipmentModel, Vendor

    # Get filter parameters
    vendor_id = request.GET.get('vendor')
    equipment_type = request.GET.get('type')
    search = request.GET.get('search')

    models = EquipmentModel.objects.filter(is_active=True).select_related('vendor')

    if vendor_id:
        models = models.filter(vendor_id=vendor_id)
    if equipment_type:
        models = models.filter(equipment_type=equipment_type)
    if search:
        models = models.filter(model_name__icontains=search)

    models = models.order_by('vendor__name', 'equipment_type', 'model_name')

    # Get filter options
    vendors = Vendor.objects.filter(is_active=True).order_by('name')
    equipment_types = EquipmentModel.EQUIPMENT_TYPES

    return render(request, 'assets/equipment_model_list.html', {
        'can_manage_catalog': can_manage_asset_catalog(request.user),
        'models': models,
        'vendors': vendors,
        'equipment_types': equipment_types,
        'selected_vendor': vendor_id,
        'selected_type': equipment_type,
        'search_query': search,
    })


@login_required
def equipment_model_detail(request, pk):
    """View equipment model details."""
    from ..models import EquipmentModel, Asset
    model = get_object_or_404(EquipmentModel.objects.select_related('vendor'), pk=pk)

    # Get assets using this model
    org = get_request_organization(request)
    assets = Asset.objects.filter(
        organization=org,
        equipment_model=model
    ).select_related('primary_contact')

    # Generated illustration from the hardware catalog: the exact model when it
    # matches, otherwise a clearly labelled generic one for its type.
    from hardware.matching import artwork_context, generic_for_type, match_equipment_model
    hm = match_equipment_model(model)
    art = artwork_context(hm) if hm else None
    if art is None:
        generic = generic_for_type(model.equipment_type)
        art = artwork_context(generic, generic=True) if generic else None

    return render(request, 'assets/equipment_model_detail.html', {
        'can_manage_catalog': can_manage_asset_catalog(request.user),
        'model': model,
        'assets': assets,
        'art': art,
        'search_q': f'{model.vendor.name} {model.model_number or model.model_name}',
        'request_mfr': model.vendor.name,
        'request_model': model.model_name,
    })


@login_required
@require_catalog_manager
def equipment_model_create(request):
    """Create new equipment model."""
    from ..forms import EquipmentModelForm

    if request.method == 'POST':
        form = EquipmentModelForm(request.POST)
        if form.is_valid():
            model = form.save()
            messages.success(request, f"Equipment model '{model.model_name}' created successfully.")
            return redirect('assets:equipment_model_detail', pk=model.pk)
    else:
        form = EquipmentModelForm()

    return render(request, 'assets/equipment_model_form.html', {
        'form': form,
        'action': 'Create',
    })


@login_required
@require_catalog_manager
def equipment_model_edit(request, pk):
    """Edit existing equipment model."""
    from ..forms import EquipmentModelForm
    from ..models import EquipmentModel
    model = get_object_or_404(EquipmentModel, pk=pk)

    if request.method == 'POST':
        form = EquipmentModelForm(request.POST, instance=model)
        if form.is_valid():
            model = form.save()
            messages.success(request, f"Equipment model '{model.model_name}' updated successfully.")
            return redirect('assets:equipment_model_detail', pk=model.pk)
    else:
        form = EquipmentModelForm(instance=model)

    return render(request, 'assets/equipment_model_form.html', {
        'form': form,
        'model': model,
        'action': 'Edit',
    })
