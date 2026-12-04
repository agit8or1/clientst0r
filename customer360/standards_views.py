"""Technology standards pages (116.6) and standards conflict endpoints (116.7).

Access, in order:

* MSP staff only. Anyone else (customer users, anonymous) gets a 404.
* A customer's pages: the customer must be inside the request's reach
  (core.tenancy.accessible_org_ids, the scope accounts/client_workspace.py
  uses) and the user must hold ``assets_view`` there; otherwise 404, which
  does not confirm the customer exists.
* Editing a customer's standards: ``assets_edit`` at that customer (403).
* Install defaults: readable by MSP staff; editable by superusers and holders
  of ``org_manage_settings`` (the administration settings permission).
* Accepting a conflict (StandardOverride): ``procurement_approve_pr`` at the
  customer — the purchase-approval permission.

Every change writes an AuditLog entry.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from audit.models import AuditLog

from . import standards as engine
from .models import StandardEntry, StandardOverride, TechnologyCategory, TechnologyStandard
from .standards_forms import (StandardEntryForm, StandardOverrideForm, TechnologyCategoryForm,
                              TechnologyStandardForm)

VIEW_PERM = 'assets_view'
EDIT_PERM = 'assets_edit'
DEFAULTS_PERM = 'org_manage_settings'


# -- access -------------------------------------------------------------------------

def _staff_or_404(request):
    from psa.visibility import is_msp_staff
    if not is_msp_staff(request.user):
        raise Http404


def customer_or_404(request, org_id, perm=VIEW_PERM):
    """The customer, when this MSP staff member may see it; else 404."""
    from accounts.permission_utils import has_perm_for_org
    from core.models import Organization
    from core.tenancy import accessible_org_ids
    _staff_or_404(request)
    allowed = accessible_org_ids(request, perm=perm)
    if allowed is not None and org_id not in allowed:
        raise Http404
    org = get_object_or_404(Organization, pk=org_id)
    if not has_perm_for_org(request.user, org, perm):
        raise Http404
    return org


def can_edit_defaults(user):
    from accounts.permission_utils import user_has_perm
    from psa.visibility import is_msp_staff
    return bool(is_msp_staff(user) and (user.is_superuser or user_has_perm(user, DEFAULTS_PERM)))


def can_edit_customer(user, org):
    from accounts.permission_utils import has_perm_for_org
    return has_perm_for_org(user, org, EDIT_PERM)


def _require_edit(request, org):
    ok = can_edit_defaults(request.user) if org is None else can_edit_customer(request.user, org)
    if not ok:
        raise PermissionDenied('You may not change these technology standards.')


def _audit(request, action, org, obj, description, extra=None):
    from core.client_ip import get_client_ip
    AuditLog.log(user=request.user, action=action, organization=org,
                 object_type=f'customer360.{type(obj).__name__}', object_id=obj.pk,
                 object_repr=str(obj)[:255], description=description,
                 ip_address=get_client_ip(request), path=request.path, extra_data=extra or {})


def _scope_urls(org):
    if org is None:
        return {'list_url': reverse('customer360:standards_defaults')}
    return {'list_url': reverse('customer360:customer_standards', args=[org.pk])}


def _edit_url(org, category):
    if org is None:
        return reverse('customer360:standards_default_edit', args=[category.slug])
    return reverse('customer360:customer_standard_edit', args=[org.pk, category.slug])


# -- lists --------------------------------------------------------------------------

def _rows(org):
    effective = engine.load_effective(org)
    rows = []
    for cat in TechnologyCategory.objects.filter(is_active=True):
        eff = effective.get(cat.pk)
        if org is None and eff is not None and eff.source != 'default':
            eff = None
        rows.append({'category': cat, 'effective': eff, 'edit_url': _edit_url(org, cat)})
    return rows


@login_required
@require_GET
def defaults_list(request):
    _staff_or_404(request)
    return render(request, 'customer360/standards_list.html', {
        'org': None, 'rows': _rows(None), 'can_edit': can_edit_defaults(request.user),
        'category_form': TechnologyCategoryForm() if can_edit_defaults(request.user) else None,
        **_scope_urls(None),
    })


@login_required
@require_GET
def customer_standards(request, org_id):
    org = customer_or_404(request, org_id)
    return render(request, 'customer360/standards_list.html', {
        'org': org, 'rows': _rows(org), 'can_edit': can_edit_customer(request.user, org),
        **_scope_urls(org),
    })


@login_required
@require_POST
def category_add(request):
    _staff_or_404(request)
    if not can_edit_defaults(request.user):
        raise PermissionDenied
    form = TechnologyCategoryForm(request.POST)
    if form.is_valid():
        cat = form.save(commit=False)
        last = TechnologyCategory.objects.order_by('-sort_order').values_list('sort_order', flat=True).first()
        cat.sort_order = (last or 0) + 10
        cat.save()
        _audit(request, 'create', None, cat, f'Added technology category {cat.name}')
        messages.success(request, f'Added category {cat.name}.')
    else:
        messages.error(request, 'Category not added: ' + '; '.join(
            f'{k}: {" ".join(v)}' for k, v in form.errors.items()))
    return redirect('customer360:standards_defaults')


# -- one standard -------------------------------------------------------------------

def _standard_page(request, org, category):
    standard = TechnologyStandard.objects.filter(category=category, organization=org).first()
    default = None
    if org is not None:
        default = TechnologyStandard.objects.filter(category=category, organization__isnull=True).first()
    may_edit = can_edit_defaults(request.user) if org is None else can_edit_customer(request.user, org)

    if request.method == 'POST':
        _require_edit(request, org)
        if org is not None and standard is None:
            raise Http404   # customize first
        form = TechnologyStandardForm(request.POST, instance=standard, organization=org)
        if form.is_valid():
            created = standard is None
            obj = form.save(commit=False)
            obj.category = category
            obj.organization = org
            obj.updated_by = request.user
            if created:
                obj.created_by = request.user
            changed = sorted(form.changed_data)
            obj.save()
            form.save_m2m()
            _audit(request, 'create' if created else 'update', org, obj,
                   f'{"Created" if created else "Updated"} {category.name} technology standard'
                   f' ({"install default" if org is None else org.name})', {'changed': changed})
            messages.success(request, f'Saved the {category.name} standard.')
            return redirect(_edit_url(org, category))
    else:
        form = TechnologyStandardForm(instance=standard, organization=org) if (
            standard is not None or org is None) else None

    entries = list(standard.entries.all().select_related(
        'manufacturer', 'hardware_model', 'hardware_model__manufacturer', 'equipment_model',
        'equipment_model__vendor', 'price_book_item')) if standard else []
    default_entries = list(default.entries.all().select_related(
        'manufacturer', 'equipment_model', 'equipment_model__vendor', 'price_book_item',
        'hardware_model', 'hardware_model__manufacturer')) if default and standard is None else []
    return render(request, 'customer360/standard_edit.html', {
        'org': org, 'category': category, 'standard': standard, 'default': default,
        'default_entries': default_entries, 'form': form if may_edit else None,
        'entries': entries, 'entry_form': StandardEntryForm() if (may_edit and standard) else None,
        'can_edit': may_edit, **_scope_urls(org),
    })


@login_required
@require_http_methods(['GET', 'POST'])
def default_edit(request, slug):
    _staff_or_404(request)
    category = get_object_or_404(TechnologyCategory, slug=slug, is_active=True)
    return _standard_page(request, None, category)


@login_required
@require_http_methods(['GET', 'POST'])
def customer_standard_edit(request, org_id, slug):
    org = customer_or_404(request, org_id)
    category = get_object_or_404(TechnologyCategory, slug=slug, is_active=True)
    return _standard_page(request, org, category)


_COPY_FIELDS = ('minimum_specifications', 'min_cpu_cores', 'min_ram_gb', 'min_storage_gb',
                'standard_configuration_id', 'budget_amount', 'budget_currency', 'budget_unit',
                'warranty_years', 'warranty_type', 'replacement_months', 'approval_requirement', 'notes')
_ENTRY_COPY = ('kind', 'manufacturer_id', 'hardware_model_id', 'equipment_model_id', 'price_book_item_id',
               'manufacturer_name', 'product_name', 'reason', 'expires_on', 'sort_order')


@login_required
@require_POST
def customer_standard_customize(request, org_id, slug):
    """Start a customer override, as a copy of the install default (or blank)."""
    org = customer_or_404(request, org_id)
    _require_edit(request, org)
    category = get_object_or_404(TechnologyCategory, slug=slug, is_active=True)
    with transaction.atomic():
        existing = TechnologyStandard.objects.filter(category=category, organization=org).first()
        if existing is None:
            default = TechnologyStandard.objects.filter(category=category, organization__isnull=True).first()
            std = TechnologyStandard(category=category, organization=org, created_by=request.user,
                                     updated_by=request.user)
            if default is not None:
                for f in _COPY_FIELDS:
                    setattr(std, f, getattr(default, f))
            std.save()
            if default is not None:
                std.approved_distributors.set(default.approved_distributors.all())
                StandardEntry.objects.bulk_create([
                    StandardEntry(standard=std, created_by=request.user,
                                  **{f: getattr(e, f) for f in _ENTRY_COPY})
                    for e in default.entries.all()])
            _audit(request, 'create', org, std,
                   f'Customized the {category.name} technology standard for {org.name}'
                   + (' (copied from the install default)' if default else ''))
            messages.success(request, f'{org.name} now has its own {category.name} standard.')
    return redirect(_edit_url(org, category))


@login_required
@require_POST
def customer_standard_revert(request, org_id, slug):
    """Remove the customer's override; the install default applies again."""
    org = customer_or_404(request, org_id)
    _require_edit(request, org)
    category = get_object_or_404(TechnologyCategory, slug=slug, is_active=True)
    std = get_object_or_404(TechnologyStandard, category=category, organization=org)
    _audit(request, 'delete', org, std,
           f'Removed the {org.name} {category.name} standard; the install default applies',
           {'entries': [e.label for e in std.entries.all()]})
    std.delete()
    messages.success(request, f'{org.name} now follows the install default for {category.name}.')
    return redirect(_edit_url(org, category))


def _standard_for_edit(request, standard_id):
    _staff_or_404(request)
    std = get_object_or_404(TechnologyStandard.objects.select_related('category', 'organization'),
                            pk=standard_id)
    if std.organization_id is not None:
        customer_or_404(request, std.organization_id)
    _require_edit(request, std.organization)
    return std


@login_required
@require_POST
def entry_add(request, standard_id):
    std = _standard_for_edit(request, standard_id)
    form = StandardEntryForm(request.POST)
    if form.is_valid():
        entry = form.save(commit=False)
        entry.standard = std
        entry.created_by = request.user
        entry.save()
        _audit(request, 'create', std.organization, entry,
               f'Added {entry.get_kind_display().lower()} {entry.label} to the {std.category.name} standard')
        messages.success(request, f'Added {entry.label}.')
    else:
        messages.error(request, 'Entry not added: ' + '; '.join(
            ' '.join(v) for v in form.errors.values()))
    return redirect(_edit_url(std.organization, std.category))


@login_required
@require_POST
def entry_delete(request, pk):
    entry = get_object_or_404(StandardEntry.objects.select_related('standard'), pk=pk)
    std = _standard_for_edit(request, entry.standard_id)
    label = entry.label
    _audit(request, 'delete', std.organization, entry,
           f'Removed {entry.get_kind_display().lower()} {label} from the {std.category.name} standard')
    entry.delete()
    messages.success(request, f'Removed {label}.')
    return redirect(_edit_url(std.organization, std.category))


# -- conflict check and overrides (116.7) ---------------------------------------------

@login_required
@require_GET
def check_json(request, org_id):
    """GET ?text=&manufacturer=&price_book_item=&category= -> findings (JSON).
    Read-only; used by the quote and requisition editors as lines are typed."""
    org = customer_or_404(request, org_id)
    from pricing.models import PriceBookItem
    pbi = None
    raw_pbi = (request.GET.get('price_book_item') or '').strip()
    if raw_pbi.isdigit():
        pbi = PriceBookItem.objects.filter(pk=int(raw_pbi)).first()
    text = (request.GET.get('text') or '').strip()[:300]
    manufacturer = (request.GET.get('manufacturer') or '').strip()[:200] or None
    category = (request.GET.get('category') or '').strip()[:60] or None
    if not (text or manufacturer or pbi):
        return JsonResponse({'findings': []})
    findings = engine.check_product(org, category=category, manufacturer=manufacturer,
                                    price_book_item=pbi, text=text or None)
    return JsonResponse({'organization': org.pk, 'findings': [f.to_dict() for f in findings]})


def _subject(subject_type, subject_id):
    from psa.models import PurchaseOrder, PurchaseRequisition, Quote, Ticket
    model = {'quote': Quote, 'requisition': PurchaseRequisition, 'purchase_order': PurchaseOrder,
             'ticket_kit': Ticket}[subject_type]
    return model.objects.filter(pk=subject_id).first()


def subject_url(subject_type, obj):
    if subject_type == 'quote':
        return reverse('psa:quote_detail', args=[obj.pk])
    if subject_type == 'requisition':
        return reverse('psa:requisition_detail', args=[obj.pk])
    if subject_type == 'purchase_order':
        return reverse('psa:po_detail', args=[obj.pk])
    return reverse('psa:ticket_detail', args=[obj.ticket_number])


@login_required
@require_POST
def override_create(request, org_id):
    """Record an authorized acceptance of one standards conflict."""
    org = customer_or_404(request, org_id)
    if not engine.can_override(request.user, org):
        raise PermissionDenied('Accepting a standards conflict needs the purchase approval permission.')
    form = StandardOverrideForm(request.POST)
    if not form.is_valid():
        messages.error(request, 'Override not recorded: a justification of at least 10 characters is required.')
        return _back(request, org)
    data = form.cleaned_data
    obj = _subject(data['subject_type'], data['subject_id'])
    if obj is None or engine.customer_of(obj).pk != org.pk:
        raise Http404
    check = engine.check_subject(data['subject_type'], obj)
    finding = next((f for f in check.findings
                    if f.product_key == data['product_key'] and f.kind == data['finding_kind']
                    and f.category_id == data['category_id']), None)
    target = subject_url(data['subject_type'], obj)
    if finding is None:
        messages.info(request, 'That conflict no longer applies; nothing was recorded.')
        return _back(request, org, target)
    if finding.override is not None:
        messages.info(request, 'That conflict was already accepted.')
        return _back(request, org, target)
    reference = (data.get('customer_approval_reference') or '').strip()
    if finding.needs_customer_approval and not reference:
        messages.error(request, f'The {finding.category_name} standard needs customer approval: say who at '
                                'the customer approved it and how.')
        return _back(request, org, target)
    override = StandardOverride.objects.create(
        organization=org, category_id=finding.category_id, subject_type=data['subject_type'],
        subject_id=obj.pk, product_key=finding.product_key, product_label=finding.product_label[:300],
        finding_kind=finding.kind, justification=data['justification'].strip(),
        customer_approval_reference=reference, approved_by=request.user,
        approved_by_name=request.user.get_username())
    _audit(request, 'create', org, override,
           f'Accepted standards conflict ({finding.label}) for {finding.product_label[:120]} on '
           f'{engine.SUBJECT_LABELS[data["subject_type"]]} {obj.pk}',
           {'subject_type': data['subject_type'], 'subject_id': obj.pk, 'finding': finding.to_dict(),
            'justification': override.justification, 'customer_approval_reference': reference})
    messages.success(request, f'Recorded the approval for {finding.product_label[:80]}.')
    return _back(request, org, target)


def _back(request, org, fallback=None):
    nxt = request.POST.get('next') or ''
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()},
                                               require_https=request.is_secure()):
        return redirect(nxt)
    return redirect(fallback or reverse('customer360:customer_standards', args=[org.pk]))
