"""116.5 pages: a customer's vendor accounts, and the shared catalog's usage.

Access rules live in customer360.vendor_accounts (staff only, client scope,
assets_view / assets_edit at the customer; anything else is a 404).
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from customer360 import vendor_accounts as va
from customer360.forms_vendors import CustomerVendorAccountForm
from customer360.models import CustomerVendorAccount
from customer360.verification import verification_for, verifications_for

AUDITED_FIELDS = ('vendor_id', 'account_number', 'is_active', 'billing_responsibility', 'contract_start',
                  'contract_end', 'auto_renew', 'renewal_notice_days', 'credential_id', 'portal_url')


def _account_or_404(org, pk):
    return get_object_or_404(
        CustomerVendorAccount.objects.select_related('vendor', 'organization'), pk=pk, organization=org)


def _snapshot(account):
    return {f: str(getattr(account, f)) if getattr(account, f) is not None else None for f in AUDITED_FIELDS}


def _can_manage_catalog(user):
    try:
        from assets.views_custom import can_manage_asset_catalog
        return bool(can_manage_asset_catalog(user))
    except Exception:
        return False


@login_required
def vendor_account_list(request, org_id):
    org = va.customer_or_404(request, org_id)
    show_archived = request.GET.get('archived') == '1'
    category = (request.GET.get('category') or '').strip()
    qs = (CustomerVendorAccount.objects.filter(organization=org, archived=show_archived)
          .select_related('vendor').order_by('vendor__name', 'account_number'))
    if category:
        qs = qs.filter(vendor__category=category)
    accounts = list(qs)
    verifs = verifications_for(accounts)   # 116.41, one query
    for a in accounts:
        a.verification = verifs.get(a.pk)
    from assets.models import Vendor
    return render(request, 'customer360/vendor_account_list.html', {
        'organization': org,
        'accounts': accounts,
        'show_archived': show_archived,
        'category': category,
        'categories': Vendor.CATEGORY_CHOICES,
        'can_edit': va.can_edit(request, org),
        'today': timezone.localdate(),
    })


@login_required
def vendor_account_detail(request, org_id, pk):
    org = va.customer_or_404(request, org_id)
    account = _account_or_404(org, pk)
    return render(request, 'customer360/vendor_account_detail.html', {
        'organization': org,
        'account': account,
        'credential': va.credential_reference(request.user, account),
        'authorized_contacts': account.authorized_contacts.all(),
        'linked_locations': account.locations.all(),
        'linked_assets': account.assets.all(),
        'linked_services': account.services.all(),
        'wan_links': account.wan_links.select_related('location').filter(organization=org),
        'verification': verification_for(account), 'next': request.get_full_path(),
        'can_edit': va.can_edit(request, org),
        'today': timezone.localdate(),
    })


def _edit_guard(request, org):
    if not va.can_edit(request, org):
        raise PermissionDenied('Your role does not allow editing this customer\'s vendor accounts.')


@login_required
def vendor_account_create(request, org_id):
    org = va.customer_or_404(request, org_id)
    _edit_guard(request, org)
    if request.method == 'POST':
        form = CustomerVendorAccountForm(request.POST, organization=org, user=request.user)
        if form.is_valid():
            with transaction.atomic():
                account = form.save(commit=False)
                account.organization = org
                account.created_by = request.user
                account.updated_by = request.user
                account.save()
                form.save_m2m()
                va.sync_renewal(account)
                va.audit(request, 'create', account, f'Vendor account added: {account}',
                         extra={'after': _snapshot(account)})
            messages.success(request, f'Vendor account "{account}" added.')
            return redirect('customer360:vendor_account_detail', org_id=org.pk, pk=account.pk)
    else:
        initial = {}
        vendor_id = request.GET.get('vendor')
        if vendor_id and vendor_id.isdigit():
            initial['vendor'] = int(vendor_id)
        form = CustomerVendorAccountForm(organization=org, user=request.user, initial=initial)
    return render(request, 'customer360/vendor_account_form.html', {
        'organization': org, 'form': form, 'action': 'Add',
        'can_manage_catalog': _can_manage_catalog(request.user),
    })


@login_required
def vendor_account_edit(request, org_id, pk):
    org = va.customer_or_404(request, org_id)
    account = _account_or_404(org, pk)
    _edit_guard(request, org)
    if account.archived:
        messages.info(request, 'Restore the vendor account before editing it.')
        return redirect('customer360:vendor_account_detail', org_id=org.pk, pk=account.pk)
    before = _snapshot(account)
    if request.method == 'POST':
        form = CustomerVendorAccountForm(request.POST, instance=account, organization=org, user=request.user)
        if form.is_valid():
            with transaction.atomic():
                account = form.save(commit=False)
                account.updated_by = request.user
                account.save()
                form.save_m2m()
                va.sync_renewal(account)
                after = _snapshot(account)
                changed = sorted(k for k in after if after[k] != before.get(k))
                va.audit(request, 'update', account, f'Vendor account updated: {account}',
                         extra={'changed': changed, 'before': {k: before[k] for k in changed},
                                'after': {k: after[k] for k in changed}})
            messages.success(request, f'Vendor account "{account}" updated.')
            return redirect('customer360:vendor_account_detail', org_id=org.pk, pk=account.pk)
    else:
        form = CustomerVendorAccountForm(instance=account, organization=org, user=request.user)
    return render(request, 'customer360/vendor_account_form.html', {
        'organization': org, 'form': form, 'account': account, 'action': 'Edit',
        'can_manage_catalog': _can_manage_catalog(request.user),
    })


@login_required
@require_POST
def vendor_account_archive(request, org_id, pk):
    """Soft delete (archive) or restore. Nothing is removed from the database;
    the renewal alert is withdrawn while archived and comes back on restore."""
    org = va.customer_or_404(request, org_id)
    account = _account_or_404(org, pk)
    _edit_guard(request, org)
    restore = request.POST.get('restore') == '1'
    with transaction.atomic():
        if restore:
            account.archived = False
            account.archived_at = None
            account.archived_by = None
        else:
            account.archived = True
            account.archived_at = timezone.now()
            account.archived_by = request.user
        account.updated_by = request.user
        account.save(update_fields=['archived', 'archived_at', 'archived_by', 'updated_by', 'updated_at'])
        va.sync_renewal(account)
        va.audit(request, 'update' if restore else 'delete', account,
                 f'Vendor account {"restored" if restore else "archived"}: {account}',
                 extra={'archived': account.archived})
    messages.success(request, f'Vendor account "{account}" {"restored" if restore else "archived"}.')
    if restore:
        return redirect('customer360:vendor_account_detail', org_id=org.pk, pk=account.pk)
    return redirect('customer360:vendor_account_list', org_id=org.pk)


CATALOG_LIMIT = 500


@login_required
def vendor_catalog(request):
    """Which customers use each catalog vendor — only customers this user may
    read vendor accounts for."""
    from assets.models import Vendor
    from psa.visibility import is_msp_staff
    if not is_msp_staff(request.user):
        raise Http404
    allowed = va.visible_org_ids(request)
    accounts = (CustomerVendorAccount.objects.filter(archived=False, organization__is_active=True)
                .select_related('vendor', 'organization').order_by('vendor__name', 'organization__name'))
    if allowed is not None:
        accounts = accounts.filter(organization_id__in=allowed)
    category = (request.GET.get('category') or '').strip()
    vendor_id = request.GET.get('vendor') or ''
    q = (request.GET.get('q') or '').strip()
    if category:
        accounts = accounts.filter(vendor__category=category)
    if vendor_id.isdigit():
        accounts = accounts.filter(vendor_id=int(vendor_id))
    if q:
        accounts = accounts.filter(Q(vendor__name__icontains=q) | Q(organization__name__icontains=q))

    rows = list(accounts[:CATALOG_LIMIT + 1])
    truncated = len(rows) > CATALOG_LIMIT
    rows = rows[:CATALOG_LIMIT]
    groups = []
    for acct in rows:
        if not groups or groups[-1]['vendor'].pk != acct.vendor_id:
            groups.append({'vendor': acct.vendor, 'accounts': []})
        groups[-1]['accounts'].append(acct)
    return render(request, 'customer360/vendor_catalog.html', {
        'groups': groups,
        'truncated': truncated,
        'category': category,
        'vendor_filter': int(vendor_id) if vendor_id.isdigit() else None,
        'q': q,
        'categories': Vendor.CATEGORY_CHOICES,
        'can_manage_catalog': _can_manage_catalog(request.user),
    })
