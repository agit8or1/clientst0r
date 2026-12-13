"""119.3 Technology catalog administration (install-wide reference data).

* /threat-exposure/intel/catalog/                       products: search, filters, resolve tester
* /threat-exposure/intel/catalog/products/new/          add a product
* /threat-exposure/intel/catalog/products/<pk>/         detail: aliases, identifiers, editions,
                                                        supersedence, version tester
* /threat-exposure/intel/catalog/products/<pk>/edit/    edit the product
* /threat-exposure/intel/catalog/manufacturers/[<pk>/]  manufacturers and their aliases
* /threat-exposure/intel/catalog/review/[<pk>/]         unmatched products: map to a product or ignore

Every page needs ``threat_manage_catalog`` for every customer (the catalog
changes matching for all of them; superusers too) and is 404 while the module
or "Threat intelligence" is off. Pages hold no customer data: the review
queue shows reported text, counts and source keys only. Every change is
audited (catalog.edits / catalog.review). No outbound call is made.
"""
from __future__ import annotations

import re

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import access
from .catalog import edits, lifecycle, resolver, review, versions
from .catalog.forms import (AliasForm, EditionForm, IdentifierForm, ManufacturerAliasForm, ManufacturerForm,
                            ProductForm, ResolveTestForm, SupersedenceForm, VersionTestForm)
from .models import (Manufacturer, ManufacturerAlias, PatchSupersedence, Product, ProductAlias, ProductEdition,
                     ProductIdentifier, UnmatchedProduct)
from .models.catalog import PRODUCT_KINDS, UNMATCHED_STATUSES

PAGE_SIZE = 50
catalog_perm = access.require_install_perm(access.INTEL_MANAGE_CATALOG_PERM)


def _require_on():
    if not access.intel_feature_enabled():
        raise Http404('Threat intelligence is turned off.')


def _errors(request, exc):
    if hasattr(exc, 'message_dict'):
        for field, errs in exc.message_dict.items():
            for e in errs:
                messages.error(request, e if field == '__all__' else f'{field}: {e}')
    else:
        for e in exc.messages:
            messages.error(request, e)


def _form_errors(request, form):
    for field, errs in form.errors.items():
        for e in errs:
            messages.error(request, e if field == '__all__' else f'{form.fields[field].label or field}: {e}')


def _query(request):
    params = request.GET.copy()
    params.pop('page', None)
    return params.urlencode()


# --- products ---------------------------------------------------------------------------------------------------

@catalog_perm
def catalog_list(request):
    _require_on()
    qs = Product.objects.select_related('manufacturer', 'parent').annotate(
        alias_count=Count('aliases', distinct=True), identifier_count=Count('identifiers', distinct=True))
    text = (request.GET.get('q') or '').strip()[:100]
    if text:
        qs = qs.filter(Q(name__icontains=text) | Q(manufacturer__name__icontains=text)
                       | Q(aliases__normalized_pattern__icontains=text) | Q(family__icontains=text)).distinct()
    kind = request.GET.get('kind') or ''
    if kind in dict(PRODUCT_KINDS):
        qs = qs.filter(kind=kind)
    mfr = request.GET.get('manufacturer') or ''
    if mfr.isdigit():
        qs = qs.filter(manufacturer_id=int(mfr))
    if request.GET.get('inactive') != '1':
        qs = qs.filter(is_active=True)
    page = Paginator(qs.order_by('manufacturer__name', 'name'), PAGE_SIZE).get_page(request.GET.get('page'))
    rows = list(page.object_list)
    for p in rows:
        p.lifecycle = lifecycle.lifecycle_state(p)
        p.lifecycle_label = lifecycle.LIFECYCLE_LABELS[p.lifecycle]
    test = ResolveTestForm(request.GET if 'product' in request.GET else None)
    match = None
    if test.is_bound and test.is_valid() and test.cleaned_data['product']:
        match = resolver.resolve(test.cleaned_data['vendor'], test.cleaned_data['product'],
                                 test.cleaned_data['version'])
    return render(request, 'threat_exposure/catalog/list.html', {
        'page': page, 'rows': rows, 'q': text, 'kind': kind, 'kinds': PRODUCT_KINDS, 'manufacturer': mfr,
        'manufacturers': Manufacturer.objects.order_by('name').only('pk', 'name'),
        'inactive': request.GET.get('inactive') == '1', 'test': test, 'match': match,
        'queue': review.open_counts(), 'query': _query(request), 'tab': 'products',
    })


@catalog_perm
def product_edit(request, pk=None):
    _require_on()
    obj = get_object_or_404(Product, pk=pk) if pk else None
    form = ProductForm(request.POST or None, instance=obj)
    if request.method == 'POST' and form.is_valid():
        before = edits.snapshot(obj)
        try:
            p = edits.save_product(form.save(commit=False), request.user, request, before)
        except ValidationError as exc:
            _errors(request, exc)
        else:
            messages.success(request, f'Product {p} saved.')
            return redirect('threat_exposure:catalog_product', pk=p.pk)
    return render(request, 'threat_exposure/catalog/product_form.html', {
        'form': form, 'obj': obj, 'tab': 'products', 'page_title': f'Edit {obj.name}' if obj else 'Add a product'})


@catalog_perm
def product_detail(request, pk):
    _require_on()
    p = get_object_or_404(Product.objects.select_related('manufacturer', 'parent'), pk=pk)
    vt = VersionTestForm(request.GET if 'version' in request.GET else None)
    verdict = None
    if vt.is_bound and vt.is_valid():
        d = vt.cleaned_data
        verdict = versions.evaluate(d['version'], d['ranges'], fixed=d['fixed'],
                                    fixed_builds=[b for b in re.split(r'[\s,]+', d['fixed_builds']) if b],
                                    scheme=p.version_scheme, vendor_scheme=p.vendor_scheme,
                                    backports=p.backports_fixes)
    state = lifecycle.lifecycle_state(p)
    return render(request, 'threat_exposure/catalog/product_detail.html', {
        'p': p, 'tab': 'products',
        'aliases': list(p.aliases.select_related('manufacturer_hint').order_by('-priority', 'normalized_pattern')),
        'identifiers': list(p.identifiers.order_by('kind', 'value')),
        'editions': list(p.editions.order_by('name')),
        'supersedence': list(p.supersedence.order_by('-released_on', 'update_id')[:200]),
        'children': list(p.children.order_by('name').only('pk', 'name', 'parent_id')),
        'lifecycle': lifecycle.LIFECYCLE_LABELS[state], 'lifecycle_state': state,
        'alias_form': AliasForm(), 'identifier_form': IdentifierForm(), 'edition_form': EditionForm(),
        'supersedence_form': SupersedenceForm(), 'version_form': vt, 'verdict': verdict,
    })


_ROW_MODELS = {'alias': ProductAlias, 'identifier': ProductIdentifier, 'edition': ProductEdition,
               'supersedence': PatchSupersedence}


@catalog_perm
@require_POST
def product_action(request, pk, action):
    _require_on()
    p = get_object_or_404(Product.objects.select_related('manufacturer'), pk=pk)
    try:
        if action == 'alias':
            form = AliasForm(request.POST)
            if not form.is_valid():
                return _bad(request, form, p)
            d = form.cleaned_data
            edits.add_alias(p, d['pattern'], d['pattern_kind'], request.user, priority=d['priority'] or 0,
                            manufacturer_hint=p.manufacturer if d['limit_to_manufacturer'] else None,
                            request=request)
            messages.success(request, 'Alias added.')
        elif action == 'identifier':
            form = IdentifierForm(request.POST)
            if not form.is_valid():
                return _bad(request, form, p)
            edits.add_identifier(p, form.cleaned_data['kind'], form.cleaned_data['value'], request.user,
                                 request=request)
            messages.success(request, 'Identifier added.')
        elif action == 'edition':
            form = EditionForm(request.POST)
            if not form.is_valid():
                return _bad(request, form, p)
            edits.add_edition(p, form.cleaned_data['name'], request.user, request=request)
            messages.success(request, 'Edition added.')
        elif action == 'supersedence':
            form = SupersedenceForm(request.POST)
            if not form.is_valid():
                return _bad(request, form, p)
            d = form.cleaned_data
            edits.add_supersedence(p, d['update_id'], d['supersedes_id'], request.user,
                                   released_on=d['released_on'], note=d['note'], request=request)
            messages.success(request, 'Supersedence added.')
        elif action == 'remove':
            model = _ROW_MODELS.get(request.POST.get('row'))
            row_id = request.POST.get('id') or ''
            if model is None or not row_id.isdigit():
                raise Http404()
            row = get_object_or_404(model, pk=int(row_id), product=p)
            edits.delete_row(row, request.user, request=request)
            messages.success(request, 'Removed.')
        else:
            raise Http404()
    except ValidationError as exc:
        _errors(request, exc)
    return redirect('threat_exposure:catalog_product', pk=p.pk)


def _bad(request, form, p):
    _form_errors(request, form)
    return redirect('threat_exposure:catalog_product', pk=p.pk)


# --- manufacturers ----------------------------------------------------------------------------------------------

@catalog_perm
def manufacturer_list(request):
    _require_on()
    form = ManufacturerForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        try:
            m = edits.save_manufacturer(form.save(commit=False), request.user, request)
        except ValidationError as exc:
            _errors(request, exc)
        else:
            messages.success(request, f'Manufacturer {m} added.')
            return redirect('threat_exposure:catalog_manufacturer', pk=m.pk)
    qs = Manufacturer.objects.annotate(product_count=Count('products', distinct=True),
                                       alias_count=Count('aliases', distinct=True))
    text = (request.GET.get('q') or '').strip()[:100]
    if text:
        qs = qs.filter(Q(name__icontains=text) | Q(aliases__normalized_alias__icontains=text)).distinct()
    page = Paginator(qs.order_by('name'), PAGE_SIZE).get_page(request.GET.get('page'))
    return render(request, 'threat_exposure/catalog/manufacturers.html', {
        'page': page, 'rows': page.object_list, 'q': text, 'form': form, 'query': _query(request),
        'tab': 'manufacturers'})


@catalog_perm
def manufacturer_detail(request, pk):
    _require_on()
    m = get_object_or_404(Manufacturer, pk=pk)
    form = ManufacturerForm(request.POST or None, instance=m)
    if request.method == 'POST' and form.is_valid():
        before = edits.snapshot(m)
        try:
            edits.save_manufacturer(form.save(commit=False), request.user, request, before)
        except ValidationError as exc:
            _errors(request, exc)
        else:
            messages.success(request, 'Manufacturer saved.')
            return redirect('threat_exposure:catalog_manufacturer', pk=m.pk)
    return render(request, 'threat_exposure/catalog/manufacturer_detail.html', {
        'm': m, 'form': form, 'alias_form': ManufacturerAliasForm(), 'tab': 'manufacturers',
        'aliases': list(m.aliases.order_by('normalized_alias')),
        'products': list(m.products.order_by('name').only('pk', 'name', 'kind', 'is_active', 'manufacturer_id')[:500]),
    })


@catalog_perm
@require_POST
def manufacturer_action(request, pk, action):
    _require_on()
    m = get_object_or_404(Manufacturer, pk=pk)
    try:
        if action == 'alias':
            form = ManufacturerAliasForm(request.POST)
            if not form.is_valid():
                _form_errors(request, form)
            else:
                edits.add_manufacturer_alias(m, form.cleaned_data['alias'], request.user, request=request)
                messages.success(request, 'Alias added.')
        elif action == 'remove':
            row_id = request.POST.get('id') or ''
            if not row_id.isdigit():
                raise Http404()
            edits.delete_row(get_object_or_404(ManufacturerAlias, pk=int(row_id), manufacturer=m), request.user,
                             request=request)
            messages.success(request, 'Removed.')
        else:
            raise Http404()
    except ValidationError as exc:
        _errors(request, exc)
    return redirect('threat_exposure:catalog_manufacturer', pk=m.pk)


# --- review queue -----------------------------------------------------------------------------------------------

@catalog_perm
def review_queue(request):
    _require_on()
    status = request.GET.get('status') or 'open'
    if status not in dict(UNMATCHED_STATUSES):
        status = 'open'
    qs = UnmatchedProduct.objects.filter(status=status).select_related('suggested_product', 'mapped_product',
                                                                       'decided_by')
    text = (request.GET.get('q') or '').strip()[:100]
    if text:
        qs = qs.filter(Q(product_text__icontains=text) | Q(vendor_text__icontains=text))
    page = Paginator(qs.order_by('-occurrences', 'product_text'), PAGE_SIZE).get_page(request.GET.get('page'))
    counts = review.open_counts()
    return render(request, 'threat_exposure/catalog/review.html', {
        'page': page, 'rows': page.object_list, 'status': status, 'q': text, 'query': _query(request),
        'statuses': [(k, label, counts.get(k, 0)) for k, label in UNMATCHED_STATUSES], 'tab': 'review',
        'queue': counts,
    })


@catalog_perm
def review_item(request, pk):
    _require_on()
    item = get_object_or_404(UnmatchedProduct.objects.select_related('suggested_product__manufacturer',
                                                                     'mapped_product', 'decided_by'), pk=pk)
    if request.method == 'POST':
        action = request.POST.get('action')
        try:
            if action == 'map':
                pid = request.POST.get('product') or ''
                if not pid.isdigit():
                    raise ValidationError('Choose a product.')
                product = get_object_or_404(Product.objects.select_related('manufacturer'), pk=int(pid))
                review.map_unmatched(item, product, request.user, request=request)
                messages.success(request, f'"{item}" now maps to {product}.')
            elif action == 'ignore':
                review.ignore_unmatched(item, request.user, request=request)
                messages.success(request, f'"{item}" is ignored.')
            elif action == 'reopen':
                review.reopen_unmatched(item, request.user, request=request)
                messages.success(request, f'"{item}" is open again.')
            else:
                raise Http404()
        except ValidationError as exc:
            _errors(request, exc)
            return redirect('threat_exposure:catalog_review_item', pk=item.pk)
        return redirect('threat_exposure:catalog_review')
    text = (request.GET.get('q') or '').strip()[:100]
    results = []
    if text:
        results = list(Product.objects.filter(is_active=True).filter(
            Q(name__icontains=text) | Q(manufacturer__name__icontains=text)
            | Q(aliases__normalized_pattern__icontains=text)).select_related('manufacturer').distinct()
            .order_by('manufacturer__name', 'name')[:25])
    return render(request, 'threat_exposure/catalog/review_item.html', {
        'item': item, 'q': text, 'results': results, 'tab': 'review'})
