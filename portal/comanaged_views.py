"""
Co-managed IT portal pages (roadmap 77.10): the customer's assets and
documentation for its own IT staff. Rules and isolation: portal/comanaged.py.

Every lookup is filtered on the active portal membership's organization, so
another customer's asset or document id is a 404, never a refusal that says
it exists. Writes need the matching switch on the customer's co-managed
settings (403 otherwise) and are audited with the changed field names.
"""
from __future__ import annotations

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from assets.models import Asset

from . import comanaged as cm

PAGE_SIZE = 50


class CoManagedAssetForm(forms.ModelForm):
    class Meta:
        model = Asset
        fields = list(cm.ASSET_EDIT_FIELDS)
        widgets = {
            'purchase_date': forms.DateInput(attrs={'type': 'date'}),
            'warranty_expiry': forms.DateInput(attrs={'type': 'date'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # A custom asset type (assets.custom_types) is kept as it is: the
        # portal form offers the built-in types only.
        from assets.custom_types import is_custom_asset_type
        if self.instance.pk and is_custom_asset_type(self.instance.asset_type):
            self.fields.pop('asset_type')
        for f in self.fields.values():
            css = 'form-select' if isinstance(f.widget, forms.Select) else 'form-control'
            f.widget.attrs.setdefault('class', css)


class CoManagedDocumentForm(forms.Form):
    title = forms.CharField(max_length=255, widget=forms.TextInput(attrs={'class': 'form-control'}))
    body = forms.CharField(required=False, widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 16}),
                           help_text='Markdown.')


def _org(request):
    return request.portal_membership.organization


def _require_unrestricted(request, what):
    """77.3: a member limited to some locations cannot add records (a new
    asset or document has no location, so they would never see it again)."""
    from .locations import is_restricted
    if is_restricted(request.portal_membership):
        cm.audit(request, 'update', description=f'Co-managed IT {what} refused: access is limited to locations',
                 success=False)
        raise PermissionDenied('Your access is limited to some locations; ask your provider to add this for you.')


def _require_asset_edit(request):
    if not request.comanaged.allow_asset_edit:
        cm.audit(request, 'update', description='Co-managed IT asset change refused: asset editing is off',
                 success=False)
        raise PermissionDenied('Asset editing is not enabled for your organization.')


def _require_doc_edit(request):
    if not request.comanaged.allow_doc_edit:
        cm.audit(request, 'update', description='Co-managed IT document change refused: editing is off',
                 success=False)
        raise PermissionDenied('Documentation editing is not enabled for your organization.')


def _page(request, qs):
    return Paginator(qs, PAGE_SIZE).get_page(request.GET.get('page'))


# --- assets ------------------------------------------------------------------------

@cm.comanaged_required
def asset_list(request):
    qs = cm.assets_for(_org(request), request.portal_membership).order_by('name', 'pk')
    query = (request.GET.get('q') or '').strip()[:100]
    if query:
        qs = qs.filter(Q(name__icontains=query) | Q(hostname__icontains=query)
                       | Q(serial_number__icontains=query) | Q(asset_tag__icontains=query))
    cm.audit(request, 'read', description='Co-managed IT viewed the asset list', extra={'query': query})
    return render(request, 'portal/comanaged/asset_list.html', {
        'page': _page(request, qs), 'query': query, 'can_edit': request.comanaged.allow_asset_edit,
    })


def _asset_rows(asset):
    rows = []
    for name in cm.ASSET_VIEW_FIELDS:
        field = asset._meta.get_field(name)
        value = asset.get_asset_type_display() if name == 'asset_type' else getattr(asset, name)
        rows.append((field.verbose_name, value))
    return rows


@cm.comanaged_required
def asset_detail(request, pk):
    asset = get_object_or_404(cm.assets_for(_org(request), request.portal_membership), pk=pk)
    cm.audit(request, 'read', asset, description=f'Co-managed IT viewed asset {asset.name}')
    return render(request, 'portal/comanaged/asset_detail.html', {
        'asset': asset, 'rows': _asset_rows(asset), 'can_edit': request.comanaged.allow_asset_edit,
    })


def _save_asset(request, form, created):
    asset = form.save(commit=False)
    if created:
        asset.organization = _org(request)
        asset.created_by = request.user
    asset.save()
    verb = 'added' if created else 'edited'
    cm.audit(request, 'create' if created else 'update', asset,
             description=f'Co-managed IT {verb} asset {asset.name}',
             extra={'fields': sorted(form.changed_data)})
    messages.success(request, f'Asset {verb}.')
    return redirect('portal:comanaged_asset_detail', pk=asset.pk)


@cm.comanaged_required
@require_http_methods(['GET', 'POST'])
def asset_create(request):
    _require_asset_edit(request)
    _require_unrestricted(request, 'asset creation')
    form = CoManagedAssetForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        return _save_asset(request, form, created=True)
    return render(request, 'portal/comanaged/asset_form.html', {'form': form, 'asset': None})


@cm.comanaged_required
@require_http_methods(['GET', 'POST'])
def asset_edit(request, pk):
    asset = get_object_or_404(cm.assets_for(_org(request), request.portal_membership), pk=pk)
    _require_asset_edit(request)
    form = CoManagedAssetForm(request.POST or None, instance=asset)
    if request.method == 'POST' and form.is_valid():
        return _save_asset(request, form, created=False)
    return render(request, 'portal/comanaged/asset_form.html', {'form': form, 'asset': asset})


# --- documentation -------------------------------------------------------------------

@cm.comanaged_required
def doc_list(request):
    qs = cm.documents_for(_org(request), request.portal_membership).order_by('title', 'pk')
    query = (request.GET.get('q') or '').strip()[:100]
    if query:
        qs = qs.filter(title__icontains=query)
    cm.audit(request, 'read', description='Co-managed IT viewed the documentation list', extra={'query': query})
    return render(request, 'portal/comanaged/doc_list.html', {
        'page': _page(request, qs), 'query': query, 'can_edit': request.comanaged.allow_doc_edit,
    })


@cm.comanaged_required
def doc_detail(request, pk):
    from docs.permissions import body_html_for
    doc = get_object_or_404(cm.documents_for(_org(request), request.portal_membership), pk=pk)
    cm.audit(request, 'read', doc, description=f'Co-managed IT viewed document {doc.title}')
    return render(request, 'portal/comanaged/doc_detail.html', {
        'doc': doc, 'doc_html': body_html_for(request.user, doc),
        'can_edit': cm.can_edit_document(request.comanaged, doc),
        'can_create': request.comanaged.allow_doc_edit,
    })


@cm.comanaged_required
@require_http_methods(['GET', 'POST'])
def doc_create(request):
    from docs.models import Document
    from docs.views.common import _unique_slug
    _require_doc_edit(request)
    _require_unrestricted(request, 'document creation')
    form = CoManagedDocumentForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        org = _org(request)
        title = form.cleaned_data['title']
        doc = Document.objects.create(
            organization=org, title=title, slug=_unique_slug(Document, org, title, fallback='document'),
            body=form.cleaned_data['body'], content_type='markdown', is_published=True, is_draft=False,
            created_by=request.user, last_modified_by=request.user)
        cm.audit(request, 'create', doc, description=f'Co-managed IT wrote document {doc.title}')
        messages.success(request, 'Document saved.')
        return redirect('portal:comanaged_doc_detail', pk=doc.pk)
    return render(request, 'portal/comanaged/doc_form.html', {'form': form, 'doc': None})


@cm.comanaged_required
@require_http_methods(['GET', 'POST'])
def doc_edit(request, pk):
    doc = get_object_or_404(cm.documents_for(_org(request), request.portal_membership), pk=pk)
    _require_doc_edit(request)
    if not cm.can_edit_document(request.comanaged, doc):
        cm.audit(request, 'update', doc, description=f'Co-managed IT edit of {doc.title} refused: written by '
                                                     'the MSP', success=False)
        raise PermissionDenied('Only documents written by your organization can be edited here.')
    form = CoManagedDocumentForm(request.POST or None, initial={'title': doc.title, 'body': doc.body})
    if request.method == 'POST' and form.is_valid():
        doc.title = form.cleaned_data['title']
        doc.body = form.cleaned_data['body']
        doc.last_modified_by = request.user
        doc.save()
        cm.audit(request, 'update', doc, description=f'Co-managed IT edited document {doc.title}',
                 extra={'fields': sorted(form.changed_data)})
        messages.success(request, 'Document saved.')
        return redirect('portal:comanaged_doc_detail', pk=doc.pk)
    return render(request, 'portal/comanaged/doc_form.html', {'form': form, 'doc': doc})
