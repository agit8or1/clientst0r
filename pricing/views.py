"""Staff screens for the price book and service plans (roadmap 68.1, 68.2),
the editors' item lookup (68.3), the quote-time distributor price (68.4) and
applying a plan to a billing contract (68.2).

Access (75.5): MSP staff only; customer users get 403 on every view. Reading
the catalog needs a pricing permission or the quote / invoice permission the
editors use (`crm_manage_pipeline`, `billing_send_invoices`); changing books
and items needs `pricing_manage_price_books`, plans
`pricing_manage_service_plans`. Internal cost and margin are rendered and
returned only with `pricing_view_internal_cost_rates`; without it the cost of
an item cannot be read or changed here.
Every change is audit-logged; price changes also go to PriceChangeHistory.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from accounts.permission_utils import has_perm_for_org, user_has_perm
from audit.models import AuditLog
from psa.visibility import is_msp_staff

from . import catalog
from . import permissions as perms
from .models import PriceBook, PriceBookItem, PriceChangeHistory, ServicePlan, ServicePlanItem

READ_PERMS = (perms.MANAGE_PRICE_BOOKS, perms.MANAGE_SERVICE_PLANS, perms.VIEW_INTERNAL_COST_RATES,
              'crm_manage_pipeline', 'billing_send_invoices')


def _staff(request):
    if not is_msp_staff(request.user):
        raise PermissionDenied('The price book is for MSP staff.')


def _may_read(user):
    return user.is_superuser or any(user_has_perm(user, p) for p in READ_PERMS)


def _require_read(request):
    _staff(request)
    if not _may_read(request.user):
        raise PermissionDenied('Your role does not include access to the price book.')


def _require(request, perm):
    _staff(request)
    if not perms.has(request.user, perm):
        raise PermissionDenied(f"Your role does not include '{perm}'.")


def _audit(request, action, obj, description, **extra):
    AuditLog.log(user=request.user, action=action, organization=getattr(obj, 'organization', None),
                 object_type=f'pricing.{type(obj).__name__}', object_id=obj.pk, object_repr=str(obj)[:200],
                 description=description[:500], path=request.path, extra_data=extra or None)


# ---------------------------------------------------------------------------
# Forms
# ---------------------------------------------------------------------------

class PriceBookForm(forms.ModelForm):
    class Meta:
        model = PriceBook
        fields = ['name', 'organization', 'description', 'currency', 'is_active', 'is_default']


class PriceBookItemForm(forms.ModelForm):
    class Meta:
        model = PriceBookItem
        fields = ['sku', 'name', 'description', 'category', 'item_type', 'unit_of_measure', 'pricing_model',
                  'default_price', 'minimum_price', 'cost', 'target_margin_pct', 'is_recurring',
                  'billing_frequency', 'min_quantity', 'max_quantity', 'tax_category', 'revenue_account_code',
                  'distributor', 'vendor_sku', 'currency', 'effective_from', 'effective_to', 'is_active',
                  'customer_visible', 'internal_notes']
        widgets = {'effective_from': forms.DateInput(attrs={'type': 'date'}),
                   'effective_to': forms.DateInput(attrs={'type': 'date'}),
                   'description': forms.Textarea(attrs={'rows': 2}),
                   'internal_notes': forms.Textarea(attrs={'rows': 2})}

    def __init__(self, *args, show_costs=False, **kwargs):
        super().__init__(*args, **kwargs)
        if not show_costs:
            for f in PriceBookItem.COST_FIELDS:
                self.fields.pop(f, None)


class ServicePlanForm(forms.ModelForm):
    class Meta:
        model = ServicePlan
        fields = ['name', 'code', 'organization', 'description', 'is_addon', 'is_active', 'currency',
                  'monthly_price', 'annual_price', 'per_user_price', 'per_device_price', 'per_server_price',
                  'minimum_monthly_charge', 'minimum_users', 'minimum_devices', 'minimum_servers',
                  'included_support_hours', 'contract_term_months', 'auto_renew', 'renewal_terms',
                  'onboarding_fee', 'offboarding_fee']
        widgets = {'description': forms.Textarea(attrs={'rows': 2}),
                   'renewal_terms': forms.Textarea(attrs={'rows': 2})}


def _style(form):
    for f in form.fields.values():
        w = f.widget
        if isinstance(w, forms.CheckboxInput):
            w.attrs.setdefault('class', 'form-check-input')
        elif isinstance(w, forms.Select):
            w.attrs.setdefault('class', 'form-select form-select-sm')
        else:
            w.attrs.setdefault('class', 'form-control form-control-sm')
    return form


# ---------------------------------------------------------------------------
# Price books and items (68.1)
# ---------------------------------------------------------------------------

@login_required
def catalog_home(request):
    _require_read(request)
    books = list(PriceBook.objects.select_related('organization').order_by('organization_id', 'name'))
    for b in books:
        b.item_count = b.items.count()
    plans = ServicePlan.objects.select_related('organization').order_by('organization_id', 'is_addon', 'name')
    return render(request, 'pricing/catalog_home.html', {
        'books': books, 'plans': plans,
        'can_manage_books': perms.has(request.user, perms.MANAGE_PRICE_BOOKS),
        'can_manage_plans': perms.has(request.user, perms.MANAGE_SERVICE_PLANS),
    })


@login_required
def book_detail(request, pk):
    _require_read(request)
    book = get_object_or_404(PriceBook.objects.select_related('organization'), pk=pk)
    q = (request.GET.get('q') or '').strip()
    items = book.items.all().order_by('category', 'name')
    if q:
        from django.db.models import Q
        items = items.filter(Q(sku__icontains=q) | Q(name__icontains=q) | Q(category__icontains=q))
    return render(request, 'pricing/book_detail.html', {
        'book': book, 'items': items[:500], 'q': q,
        'show_costs': perms.can_view_costs(request.user),
        'can_manage': perms.has(request.user, perms.MANAGE_PRICE_BOOKS),
    })


@login_required
@require_http_methods(['GET', 'POST'])
def book_form(request, pk=None):
    _require(request, perms.MANAGE_PRICE_BOOKS)
    book = get_object_or_404(PriceBook, pk=pk) if pk else None
    form = _style(PriceBookForm(request.POST or None, instance=book))
    if request.method == 'POST' and form.is_valid():
        try:
            with transaction.atomic():
                obj = form.save(commit=False)
                if obj.pk is None:
                    obj.created_by = request.user
                obj.save()
        except IntegrityError:
            form.add_error(None, 'A price book with that name (or another default book) already exists.')
        else:
            _audit(request, 'update' if pk else 'create', obj,
                   f'{"Updated" if pk else "Created"} price book "{obj.name}"')
            messages.success(request, f'Saved price book "{obj.name}".')
            return redirect('pricing:book_detail', pk=obj.pk)
    return render(request, 'pricing/form.html', {
        'form': form, 'title': f'Edit price book "{book.name}"' if book else 'New price book',
        'back_url': 'pricing:book_detail' if book else 'pricing:home', 'back_pk': book.pk if book else None})


@login_required
@require_http_methods(['GET', 'POST'])
def item_form(request, book_pk, pk=None):
    _require(request, perms.MANAGE_PRICE_BOOKS)
    book = get_object_or_404(PriceBook, pk=book_pk)
    item = get_object_or_404(PriceBookItem, pk=pk, price_book=book) if pk else None
    show_costs = perms.can_view_costs(request.user)
    form = _style(PriceBookItemForm(request.POST or None, instance=item or PriceBookItem(price_book=book),
                                    show_costs=show_costs))
    if request.method == 'POST' and form.is_valid():
        obj = form.save(commit=False)
        obj.price_book = book
        try:
            with transaction.atomic():
                obj.save(_changed_by=request.user, _history_source='edit')
        except IntegrityError:
            form.add_error('sku', 'That SKU is already in this price book.')
        else:
            _audit(request, 'update' if pk else 'create', obj,
                   f'{"Updated" if pk else "Created"} price book item {obj.sku} in "{book.name}" '
                   f'(price {obj.default_price if obj.default_price is not None else "not set"})')
            messages.success(request, f'Saved {obj.sku}.')
            return redirect('pricing:book_detail', pk=book.pk)
    history = []
    if item is not None:
        history = PriceChangeHistory.objects.filter(price_book_item=item).order_by('-changed_at')[:25]
        if not show_costs:
            history = [h for h in history if h.field in ('default_price', 'minimum_price')]
    return render(request, 'pricing/form.html', {
        'form': form, 'title': f'Edit {item.sku}' if item else f'New item in "{book.name}"',
        'back_url': 'pricing:book_detail', 'back_pk': book.pk, 'history': history, 'item': item,
        'show_costs': show_costs})


@login_required
@require_POST
def item_distributor_price(request, pk):
    """68.4: copy the distributor's current price into the item's cost, from
    the book or from the quote editor's picker (JSON when asked for). Needs
    `pricing_manage_price_books`. Runs only on this request, never while a
    page renders; the provider call is bounded by its own timeouts."""
    _require(request, perms.MANAGE_PRICE_BOOKS)
    item = get_object_or_404(PriceBookItem.objects.select_related('price_book'), pk=pk)
    from .distributor_prices import refresh_cost
    result = refresh_cost(item, request.user)
    if result['status'] == 'updated':
        _audit(request, 'update', item, f'Cost of {item.sku} refreshed from the distributor: {result["message"]}',
               source='distributor')
    wants_json = request.headers.get('Accept', '').startswith('application/json')
    if wants_json:
        client = None
        client_id = request.POST.get('client') or ''
        if client_id:
            client = _client_for(request, client_id)
        item.refresh_from_db()
        row = catalog.item_row(item, client, request.user)
        out = {'status': result['status'], 'message': result['message'], 'item': row}
        if not perms.can_view_costs(request.user):
            # The message names the old and new cost.
            out['message'] = {'updated': 'Cost updated from the distributor.',
                              'unchanged': 'The cost is current.'}.get(result['status'], result['message'])
        return JsonResponse(out)
    level = messages.success if result['status'] == 'updated' else (
        messages.error if result['status'] == 'error' else messages.info)
    level(request, f'{item.sku}: {result["message"]}' if perms.can_view_costs(request.user)
          else f'{item.sku}: distributor price {result["status"]}.')
    return redirect('pricing:book_detail', pk=item.price_book_id)


def _client_for(request, client_id):
    from core.models import Organization
    try:
        return Organization.objects.get(pk=int(client_id), is_active=True)
    except (Organization.DoesNotExist, TypeError, ValueError):
        return None


@login_required
def item_lookup(request):
    """68.3: JSON for the quote, invoice and contract editors' item picker.
    ?client=<customer id>&q=<text>&qty=<quantity>. Prices are the customer's
    resolved prices; cost and margin only with the cost permission."""
    _staff(request)
    client = _client_for(request, request.GET.get('client')) if request.GET.get('client') else None
    user = request.user
    allowed = user.is_superuser or perms.has(user, perms.MANAGE_PRICE_BOOKS) or (
        client is not None and (has_perm_for_org(user, client, 'crm_manage_pipeline')
                                or has_perm_for_org(user, client, 'billing_send_invoices')))
    if not allowed and client is None:
        allowed = _may_read(user)
    if not allowed:
        return JsonResponse({'error': 'Your role does not include quoting or invoicing for this customer.'},
                            status=403)
    try:
        qty = Decimal(request.GET.get('qty') or '1')
        if not qty.is_finite() or qty <= 0:
            qty = Decimal('1')
    except InvalidOperation:
        qty = Decimal('1')
    rows = catalog.lookup_items(user, client, request.GET.get('q', ''), qty=qty)
    return JsonResponse({'items': rows, 'client': client.pk if client else None,
                         'show_costs': perms.can_view_costs(user),
                         'can_refresh_distributor': perms.has(user, perms.MANAGE_PRICE_BOOKS)})


# ---------------------------------------------------------------------------
# Service plans (68.2)
# ---------------------------------------------------------------------------

@login_required
@require_http_methods(['GET', 'POST'])
def plan_form(request, pk=None):
    _require(request, perms.MANAGE_SERVICE_PLANS)
    plan = get_object_or_404(ServicePlan, pk=pk) if pk else None
    form = _style(ServicePlanForm(request.POST or None, instance=plan))
    if request.method == 'POST' and form.is_valid():
        try:
            with transaction.atomic():
                obj = form.save(commit=False)
                obj.save(_changed_by=request.user)
        except IntegrityError:
            form.add_error('name', 'A plan with that name already exists.')
        else:
            _audit(request, 'update' if pk else 'create', obj, f'{"Updated" if pk else "Created"} service plan '
                                                               f'"{obj.name}"')
            messages.success(request, f'Saved plan "{obj.name}".')
            return redirect('pricing:plan_detail', pk=obj.pk)
    return render(request, 'pricing/form.html', {
        'form': form, 'title': f'Edit plan "{plan.name}"' if plan else 'New service plan',
        'back_url': 'pricing:plan_detail' if plan else 'pricing:home', 'back_pk': plan.pk if plan else None})


@login_required
def plan_detail(request, pk):
    _require_read(request)
    plan = get_object_or_404(ServicePlan.objects.select_related('organization'), pk=pk)
    return render(request, 'pricing/plan_detail.html', {
        'plan': plan,
        'plan_items': plan.plan_items.select_related('item', 'item__price_book'),
        'entitlements': plan.entitlements.all(),
        'contracts': plan.contracts.select_related('client_org').order_by('client_org__name')[:100],
        'subscriptions': plan.subscriptions.select_related('client_org').order_by('client_org__name')[:100],
        'can_manage': perms.has(request.user, perms.MANAGE_SERVICE_PLANS),
        'items': (catalog.items_for_client(plan.organization).order_by('category', 'name')
                  if perms.has(request.user, perms.MANAGE_SERVICE_PLANS) else []),
    })


@login_required
@require_POST
def plan_item_add(request, pk):
    _require(request, perms.MANAGE_SERVICE_PLANS)
    plan = get_object_or_404(ServicePlan, pk=pk)
    item = catalog.item_for_client(request.POST.get('item'), plan.organization)
    if item is None:
        messages.error(request, 'Choose an item from a price book that applies to this plan.')
        return redirect('pricing:plan_detail', pk=plan.pk)
    try:
        qty = Decimal(request.POST.get('quantity') or '1')
        if not qty.is_finite() or qty <= 0:
            raise InvalidOperation
    except InvalidOperation:
        messages.error(request, 'Enter a quantity above zero.')
        return redirect('pricing:plan_detail', pk=plan.pk)
    pi, created = ServicePlanItem.objects.get_or_create(
        plan=plan, item=item, defaults={'quantity': qty, 'is_included': request.POST.get('is_included') == 'on',
                                        'sort_order': plan.plan_items.count()})
    if created:
        _audit(request, 'update', plan, f'Added {item.sku} × {qty} to plan "{plan.name}"')
        messages.success(request, f'Added {item.sku}.')
    else:
        messages.info(request, f'{item.sku} is already in the plan.')
    return redirect('pricing:plan_detail', pk=plan.pk)


@login_required
@require_POST
def plan_item_remove(request, pk, item_pk):
    _require(request, perms.MANAGE_SERVICE_PLANS)
    plan = get_object_or_404(ServicePlan, pk=pk)
    pi = get_object_or_404(ServicePlanItem, pk=item_pk, plan=plan)
    sku = pi.item.sku
    pi.delete()
    _audit(request, 'update', plan, f'Removed {sku} from plan "{plan.name}"')
    messages.success(request, f'Removed {sku}.')
    return redirect('pricing:plan_detail', pk=plan.pk)


@login_required
@require_POST
def contract_apply_plan(request, contract_pk):
    """68.2: make a billing contract reference a plan and copy its terms.
    MSP staff with `pricing_manage_service_plans`, or `billing_send_invoices`
    for the contract's customer."""
    from psa.models import Contract
    _staff(request)
    contract = get_object_or_404(Contract.objects.select_related('client_org'), pk=contract_pk)
    if not (perms.has(request.user, perms.MANAGE_SERVICE_PLANS)
            or has_perm_for_org(request.user, contract.client_org, 'billing_send_invoices')):
        raise PermissionDenied('Your role does not include billing this customer.')
    plan = catalog.plans_for_client(contract.client_org).filter(pk=request.POST.get('plan') or 0).first()
    if plan is None:
        messages.error(request, 'Choose an active plan that applies to this customer.')
        return redirect('psa:contract_detail', pk=contract.pk)
    try:
        changes = catalog.apply_plan(contract, plan, request.user,
                                     add_fees=request.POST.get('add_fees', 'on') == 'on')
    except catalog.PlanError as exc:
        messages.error(request, str(exc))
        return redirect('psa:contract_detail', pk=contract.pk)
    messages.success(request, f'Plan "{plan.name}" applied' + (f': {", ".join(changes)}.' if changes else '.'))
    if not contract.bill_bundle_items and contract.bundle_items.exists():
        messages.info(request, 'Bundled services are billed only when "Bill bundled services" is on for this '
                               'contract. Check the recurring amount first so nothing is billed twice.')
    return redirect('psa:contract_detail', pk=contract.pk)
