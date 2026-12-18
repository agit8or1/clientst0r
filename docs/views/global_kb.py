"""Global knowledge base views (MSP staff) and their audience / scope helpers.

docs.views.global_kb: moved verbatim from docs/views.py (roadmap 153.71).
"""
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.views.decorators.http import require_http_methods
from ..models import Document, DocumentCategory, SearchQueryLog
from ..forms import DocumentForm
from ..permissions import apply_publish_rules, can_publish
from .common import (
    _RESERVED_DOC_SLUGS, _apply_kb_scope, _count_staff_view, _finish_kb_audience, _finish_kb_scope,
    _kb_scope_orgs, _lifecycle_context, _link_source_template, _staff_docs_in_reach, _unique_slug,
    require_kb_perm, require_staff_user,
)


@login_required
@require_staff_user
def global_kb_list(request):
    """
    List all global KB articles (staff only) with filtering.
    """
    from django.db.models import Q

    # Global KB articles (exclude templates - templates have their own list)
    documents = Document.objects.published().filter(
        is_global=True,
        is_template=False  # Exclude templates
    ).select_related('category__parent', 'last_modified_by').prefetch_related('tags')

    # Filter by category
    category_id = request.GET.get('category')
    if category_id:
        documents = documents.filter(category_id=category_id)

    # Filter by tag
    tag_id = request.GET.get('tag')
    if tag_id:
        documents = documents.filter(tags__id=tag_id)

    # Search query
    query = request.GET.get('q', '').strip()
    if query:
        documents = documents.filter(
            Q(title__icontains=query) | Q(body__icontains=query)
        )

    documents = documents.order_by('-updated_at')
    if query and not category_id and not tag_id and not documents.exists():
        SearchQueryLog.record(query, result_count=0, source='global_kb',
                              user=request.user)
    # Grouped under category headings (order, name; Uncategorized last).
    from ..kb_grouping import group_documents_by_category
    documents, _groups = group_documents_by_category(documents)

    # Get global categories (organization=None) for filters - sorted alphabetically
    categories = DocumentCategory.objects.filter(organization__isnull=True).order_by('order', 'name')
    from core.models import Tag
    # Global KB doesn't use tags, but keep for template compatibility
    tags = Tag.objects.none()

    return render(request, 'docs/global_kb_list.html', {
        'documents': documents,
        'categories': categories,
        'tags': tags,
        'selected_category': category_id,
        'selected_tag': tag_id,
        'query': query,
        'can_set_portal': can_publish(request.user, Document(is_global=True)),
    })


@login_required
@require_http_methods(['POST'])
@require_kb_perm('kb_edit_articles')
def global_kb_portal_bulk(request):
    """Show selected global KB articles in every customer portal, or make
    them staff only. Portal visibility is a publishing decision, so the user
    needs publish rights on the global KB as well."""
    if not can_publish(request.user, Document(is_global=True)):
        raise PermissionDenied("You can't change portal visibility.")
    action = request.POST.get('action')
    if action not in ('show', 'hide'):
        messages.error(request, 'Choose an action.')
        return redirect('docs:global_kb_list')
    ids = [i for i in request.POST.getlist('ids') if i.isdigit()]
    if not ids:
        messages.warning(request, 'Select at least one article.')
        return redirect('docs:global_kb_list')
    visible = action == 'show'
    docs = list(Document.objects.filter(pk__in=ids, is_global=True, is_template=False))
    changed = Document.objects.filter(pk__in=[d.pk for d in docs]).exclude(
        is_client_visible=visible).update(is_client_visible=visible)
    from audit.models import AuditLog
    from core.client_ip import get_client_ip
    AuditLog.log(
        user=request.user, action='update', organization=None,
        object_type='docs.Document', object_id=None,
        object_repr=f'{len(docs)} global KB article(s)',
        description=('Showed global KB articles in all customer portals' if visible
                     else 'Made global KB articles staff only')[:1000],
        ip_address=get_client_ip(request), path=request.path[:500],
        extra_data={'portal_visible': visible, 'article_ids': [d.pk for d in docs],
                    'changed': changed},
    )
    messages.success(request, f"{changed} article(s) now "
                              f"{'shown in every customer portal' if visible else 'staff only'}.")
    return redirect('docs:global_kb_list')


@login_required
@require_staff_user
def global_kb_detail(request, slug):
    """
    View global KB article (staff only).
    """
    document = get_object_or_404(Document, slug=slug, is_global=True)
    _count_staff_view(document)

    return render(request, 'docs/global_kb_detail.html', {
        'document': document,
        'version_total': document.versions.count(),
        **_lifecycle_context(request, document),
    })


@login_required
@require_kb_perm('kb_edit_articles')
def global_kb_create(request):
    """
    Create global KB article (staff only), optionally from a template.
    """
    # Get first organization as placeholder (global docs still need an org reference)
    from core.models import Organization
    org = Organization.objects.first()

    if not org:
        messages.error(request, 'At least one organization must exist.')
        return redirect('docs:global_kb_list')

    # Check if creating from template
    template_id = request.GET.get('template')
    initial_data = {}
    selected_template = None

    if template_id:
        try:
            selected_template = _staff_docs_in_reach(Document.objects.filter(is_template=True),
                                                     request.user).get(id=template_id)
            initial_data = {
                'title': '',  # Leave title empty for new document
                'body': selected_template.body,
                'content_type': selected_template.content_type,
                'category': selected_template.category,
                'tags': selected_template.tags.all(),  # Include tags from template
            }
        except Document.DoesNotExist:
            messages.warning(request, 'Template not found.')

    # Pre-select category if ?category=<slug> was supplied (e.g. from PSA KB browse).
    pre_cat_slug = (request.GET.get('category') or '').strip()
    if pre_cat_slug and 'category' not in initial_data:
        pre_cat = DocumentCategory.objects.filter(
            slug=pre_cat_slug, organization__isnull=True
        ).first()
        if pre_cat:
            initial_data['category'] = pre_cat

    # Global KB articles are shown in every customer portal unless unticked.
    # (Org-scoped documents keep the model default: staff only.)
    initial_data.setdefault('is_client_visible', True)
    may_publish = can_publish(request.user, Document(organization=org, is_global=True))
    form_kwargs = dict(organization=org, include_global_categories=True,
                       can_publish=may_publish, global_article=True, scope_orgs=_kb_scope_orgs())
    if request.method == 'POST':
        form = DocumentForm(request.POST, **form_kwargs)
        if form.is_valid():
            document = form.save(commit=False)
            document.organization = org
            document.is_global = True  # Mark as global KB
            document.is_template = False  # Ensure created KB articles are not templates
            document.created_by = request.user
            document.last_modified_by = request.user
            _link_source_template(request, org, document, any_org=True)
            scoped = _apply_kb_scope(form, document)
            # Free in the organization the article is filed under (a scoped
            # article moves to that customer); a repeated title used to be a 500.
            document.slug = _unique_slug(Document, document.organization, document.title,
                                         _RESERVED_DOC_SLUGS, 'article')
            note = apply_publish_rules(
                document, request.user,
                requested_publish=form.cleaned_data.get('is_published'),
                was_live=False)
            document.save()
            form.save_m2m()
            if note:
                messages.info(request, note)
            if not scoped:
                _finish_kb_audience(form, document)
            if scoped:
                _finish_kb_scope(document, scoped)
                document.shared_with.clear()
                document.shared_with_groups.clear()
                messages.success(request, f"Article '{document.title}' created for {scoped.name} only.")
                return redirect('docs:document_detail', slug=document.slug)
            messages.success(request, f"Global KB article '{document.title}' created successfully.")
            return redirect('docs:global_kb_detail', slug=document.slug)
    else:
        form = DocumentForm(initial=initial_data, **form_kwargs)

    # Get available templates for dropdown (from any org for global KB)
    templates = _staff_docs_in_reach(Document.objects.filter(is_template=True), request.user).order_by('title')

    return render(request, 'docs/global_kb_form.html', {
        'form': form,
        'action': 'Create',
        'templates': templates,
        'selected_template': selected_template,
    })


@login_required
@require_kb_perm('kb_edit_articles')
def global_kb_edit(request, slug):
    """
    Edit global KB article (staff only).
    """
    document = get_object_or_404(Document, slug=slug, is_global=True)
    was_live = document.is_live
    form_kwargs = dict(organization=document.organization, include_global_categories=True,
                       can_publish=can_publish(request.user, document), global_article=True,
                       scope_orgs=_kb_scope_orgs())

    if request.method == 'POST':
        form = DocumentForm(request.POST, instance=document, **form_kwargs)
        if form.is_valid():
            document = form.save(commit=False)
            document.last_modified_by = request.user
            scoped = _apply_kb_scope(form, document)  # stays global unless a customer was picked
            note = apply_publish_rules(
                document, request.user,
                requested_publish=form.cleaned_data.get('is_published'),
                was_live=was_live)
            document.save()
            form.save_m2m()
            if note:
                messages.info(request, note)
            if not scoped:
                _finish_kb_audience(form, document)
            if scoped:
                _finish_kb_scope(document, scoped)
                document.shared_with.clear()
                document.shared_with_groups.clear()
                messages.success(request, f"'{document.title}' is now {scoped.name}'s only; it left the "
                                          'global KB.')
                return redirect('docs:document_detail', slug=document.slug)
            messages.success(request, f"Global KB article '{document.title}' updated successfully.")
            return redirect('docs:global_kb_detail', slug=document.slug)
    else:
        form = DocumentForm(instance=document, **form_kwargs)

    return render(request, 'docs/global_kb_form.html', {
        'form': form,
        'document': document,
        'action': 'Edit',
    })


@login_required
@require_kb_perm('kb_edit_articles')
def global_kb_delete(request, slug):
    """
    Delete global KB article (staff only).
    """
    document = get_object_or_404(Document, slug=slug, is_global=True)

    if request.method == 'POST':
        title = document.title
        document.delete()
        messages.success(request, f"Global KB article '{title}' deleted successfully.")
        return redirect('docs:global_kb_list')

    return render(request, 'docs/global_kb_confirm_delete.html', {
        'document': document,
    })
