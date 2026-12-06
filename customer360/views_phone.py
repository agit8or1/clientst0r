"""116.38 pages: a customer's phone systems, numbers and trunks.

Every view answers 404 to customer users, for customers outside the user's
reach and for users without ``assets_view`` there (customer360.phone), and
for a record of another customer reached through this customer's URL.
Changes need ``assets_edit`` (403 otherwise) and write an AuditLog entry.
Nothing is hard-deleted: archive / restore.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import phone
from .forms_phone import PhoneNumberForm, PhoneSystemForm, PhoneTrunkForm
from .models import PhoneNumber, PhoneSystem, PhoneTrunk
from .verification import verification_for, verifications_for

# kind (URL) -> (model, form, label, audit object_type)
RECORD_KINDS = {
    'number': (PhoneNumber, PhoneNumberForm, 'Phone number', 'c360_phone_number'),
    'trunk': (PhoneTrunk, PhoneTrunkForm, 'Trunk / circuit', 'c360_phone_trunk'),
}


def _kind_or_404(kind):
    if kind not in RECORD_KINDS:
        raise Http404('Unknown record type.')
    return RECORD_KINDS[kind]


def _changed(form):
    return sorted(form.changed_data)


def _set_archived(obj, user, restore):
    obj.archived = not restore
    obj.archived_at = None if restore else timezone.now()
    obj.archived_by = None if restore else user
    obj.updated_by = user
    obj.save(update_fields=['archived', 'archived_at', 'archived_by', 'updated_by', 'updated_at'])


def _numbers_qs(org, archived=False):
    return (PhoneNumber.objects.filter(organization=org, archived=archived)
            .select_related('phone_system__default_emergency_location', 'carrier__vendor', 'emergency_location')
            .order_by('number'))


def _trunks_qs(org, archived=False):
    return (PhoneTrunk.objects.filter(organization=org, archived=archived)
            .select_related('phone_system', 'carrier__vendor', 'location', 'wan_connection__location')
            .order_by('name'))


def _with_v(rows):
    infos = verifications_for(rows) if rows else {}
    return [{'obj': r, 'v': infos.get(r.pk)} for r in rows]


def _number_rows(request, org, rows):
    refs = phone.vault_references(request.user, org, [n.porting_pin_id for n in rows])
    out = _with_v(rows)
    for item in out:
        item['pin'] = refs.get(item['obj'].porting_pin_id)
    return out


# -- overview ------------------------------------------------------------------------------

@login_required
def phone_overview(request, org_id):
    org = phone.org_or_404(request, org_id)
    show_archived = request.GET.get('archived') == '1'
    systems = list(PhoneSystem.objects.filter(organization=org, archived=show_archived)
                   .select_related('vendor_account__vendor')
                   .annotate(location_count=Count('locations', distinct=True),
                             number_count=Count('numbers', filter=Q(numbers__archived=False), distinct=True))
                   .order_by('name'))
    numbers = list(_numbers_qs(org, show_archived))
    trunks = list(_trunks_qs(org, show_archived))
    return render(request, 'customer360/phone/overview.html', {
        'organization': org, 'show_archived': show_archived,
        'systems': _with_v(systems), 'numbers': _number_rows(request, org, numbers), 'trunks': _with_v(trunks),
        'missing_emergency': sum(1 for n in numbers if n.needs_emergency_address),
        'can_edit': phone.can_edit(request, org), 'next': request.get_full_path(),
    })


# -- phone systems ----------------------------------------------------------------------------

def _system_or_404(org, pk):
    return get_object_or_404(PhoneSystem.objects.select_related('vendor_account__vendor', 'default_emergency_location'),
                             pk=pk, organization=org)


@login_required
def system_detail(request, org_id, pk):
    org = phone.org_or_404(request, org_id)
    system = _system_or_404(org, pk)
    numbers = list(_numbers_qs(org).filter(phone_system=system))
    return render(request, 'customer360/phone/system_detail.html', {
        'organization': org, 'system': system,
        'credential': phone.vault_reference(request.user, org, system.credential_id),
        'locations': list(system.locations.order_by('name')),
        'hardware': list(system.hardware_assets.filter(organization=org).order_by('name')),
        'endpoints': list(system.endpoint_assets.filter(organization=org).order_by('name')),
        'numbers': _number_rows(request, org, numbers),
        'missing_emergency': sum(1 for n in numbers if n.needs_emergency_address),
        'trunks': _with_v(list(_trunks_qs(org).filter(phone_system=system))),
        'account': system.vendor_account if system.vendor_account_id else None,
        'can_edit': phone.can_edit(request, org),
        'verification': verification_for(system), 'next': request.get_full_path(),
    })


@login_required
def system_edit(request, org_id, pk=None):
    org = phone.org_or_404(request, org_id)
    system = _system_or_404(org, pk) if pk else PhoneSystem(organization=org)
    phone.require_edit(request, org)
    creating = pk is None
    if system.archived:
        messages.info(request, 'Restore the phone system before editing it.')
        return redirect('customer360:phone_system_detail', org_id=org.pk, pk=system.pk)
    if request.method == 'POST':
        form = PhoneSystemForm(request.POST, instance=system, organization=org, user=request.user)
        if form.is_valid():
            with transaction.atomic():
                system = form.save(commit=False)
                if creating:
                    system.created_by = request.user
                system.updated_by = request.user
                system.save()
                form.save_m2m()
                phone.audit(request, 'create' if creating else 'update', org, 'c360_phone_system', system,
                            f'Phone system {"added" if creating else "updated"}: {system}',
                            extra={'changed': _changed(form)})
            messages.success(request, f'Phone system "{system}" saved.')
            return redirect('customer360:phone_system_detail', org_id=org.pk, pk=system.pk)
    else:
        form = PhoneSystemForm(instance=system, organization=org, user=request.user)
    return render(request, 'customer360/phone/system_form.html', {
        'organization': org, 'form': form, 'system': None if creating else system,
        'action': 'Add' if creating else 'Edit'})


@login_required
@require_POST
def system_archive(request, org_id, pk):
    org = phone.org_or_404(request, org_id)
    system = _system_or_404(org, pk)
    phone.require_edit(request, org)
    restore = request.POST.get('restore') == '1'
    with transaction.atomic():
        _set_archived(system, request.user, restore)
        phone.audit(request, 'update' if restore else 'delete', org, 'c360_phone_system', system,
                    f'Phone system {"restored" if restore else "archived"}: {system}',
                    extra={'archived': system.archived})
    messages.success(request, f'Phone system "{system}" {"restored" if restore else "archived"}.')
    if restore:
        return redirect('customer360:phone_system_detail', org_id=org.pk, pk=system.pk)
    return redirect('customer360:phone_overview', org_id=org.pk)


# -- numbers and trunks ---------------------------------------------------------------------------

def _back(request, org):
    """Back to the phone system the record came from, or the overview."""
    sid = request.POST.get('return_system') or request.GET.get('system') or ''
    if sid.isdigit() and PhoneSystem.objects.filter(organization=org, pk=int(sid)).exists():
        return redirect('customer360:phone_system_detail', org_id=org.pk, pk=int(sid))
    return redirect('customer360:phone_overview', org_id=org.pk)


@login_required
def record_edit(request, org_id, kind, pk=None):
    org = phone.org_or_404(request, org_id)
    model, form_class, label, object_type = _kind_or_404(kind)
    instance = get_object_or_404(model, pk=pk, organization=org) if pk else model(organization=org)
    phone.require_edit(request, org)
    creating = pk is None
    if instance.archived:
        messages.info(request, f'Restore the {label.lower()} before editing it.')
        return redirect('customer360:phone_overview', org_id=org.pk)
    if request.method == 'POST':
        form = form_class(request.POST, instance=instance, organization=org, user=request.user)
        if form.is_valid():
            with transaction.atomic():
                obj = form.save(commit=False)
                if creating:
                    obj.created_by = request.user
                obj.updated_by = request.user
                obj.save()
                form.save_m2m()
                phone.audit(request, 'create' if creating else 'update', org, object_type, obj,
                            f'{label} {"added" if creating else "updated"}: {obj}', extra={'changed': _changed(form)})
            messages.success(request, f'{label} "{obj}" saved.')
            if kind == 'number' and obj.needs_emergency_address:
                messages.warning(request, f'{obj} has no E911 / emergency address.')
            return _back(request, org)
    else:
        initial = {}
        sid = request.GET.get('system') or ''
        if creating and sid.isdigit():
            initial['phone_system'] = int(sid)
        form = form_class(instance=instance, organization=org, user=request.user, initial=initial)
    return render(request, 'customer360/phone/record_form.html', {
        'organization': org, 'form': form, 'kind': kind, 'label': label, 'record': None if creating else instance,
        'return_system': request.GET.get('system') or request.POST.get('return_system') or '',
    })


@login_required
@require_POST
def record_archive(request, org_id, kind, pk):
    org = phone.org_or_404(request, org_id)
    model, _form, label, object_type = _kind_or_404(kind)
    obj = get_object_or_404(model, pk=pk, organization=org)
    phone.require_edit(request, org)
    restore = request.POST.get('restore') == '1'
    if restore and kind == 'number':
        from .models.phone import number_digits
        if PhoneNumber.objects.filter(organization=org, archived=False,
                                      digits=number_digits(obj.number)).exclude(pk=obj.pk).exists():
            messages.error(request, f'{obj} is already recorded again; it cannot be restored twice.')
            return redirect('customer360:phone_overview', org_id=org.pk)
    with transaction.atomic():
        _set_archived(obj, request.user, restore)
        phone.audit(request, 'update' if restore else 'delete', org, object_type, obj,
                    f'{label} {"restored" if restore else "archived"}: {obj}', extra={'archived': obj.archived})
    messages.success(request, f'{label} "{obj}" {"restored" if restore else "archived"}.')
    return _back(request, org)
