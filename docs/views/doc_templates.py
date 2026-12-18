"""Document templates and template lineage.

docs.views.doc_templates: moved verbatim from docs/views.py (roadmap 153.71).
"""
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.views.decorators.http import require_http_methods
from core.middleware import get_request_organization
from core.decorators import require_write
from ..models import Document
from ..forms import DocumentForm
from ..permissions import can_edit
from .common import _RESERVED_DOC_SLUGS, _audit_document, _docs_flag, _is_staff_request, _unique_slug
from .review import _diff_lines


# ============================================================================
# Template Management Views
# ============================================================================

@login_required
@require_write
def template_list(request):
    """
    List all document templates (organization-specific + global templates).
    """
    from django.db.models import Q

    org = get_request_organization(request)

    # Show org-specific templates AND global templates
    templates = Document.objects.filter(
        Q(organization=org) | Q(organization=None, is_global=True),
        is_template=True
    ).order_by('title')

    return render(request, 'docs/template_list.html', {
        'templates': templates,
    })


@login_required
@require_write
@_docs_flag('create')
def template_create(request):
    """
    Create new document template.
    """
    org = get_request_organization(request)

    if request.method == 'POST':
        form = DocumentForm(request.POST, organization=org)
        if form.is_valid():
            template = form.save(commit=False)
            template.organization = org
            template.slug = _unique_slug(Document, org, template.title, _RESERVED_DOC_SLUGS, 'template')
            template.created_by = request.user
            template.last_modified_by = request.user
            template.is_template = True  # Force as template
            template.is_published = True
            template.save()
            form.save_m2m()
            messages.success(request, f"Template '{template.title}' created successfully.")
            return redirect('docs:template_list')
    else:
        initial_data = {'is_template': True}
        form = DocumentForm(organization=org, initial=initial_data)

    return render(request, 'docs/template_form.html', {
        'form': form,
        'action': 'Create',
    })


def _editable_templates(request):
    """Templates this user may edit or delete. Shared (global) templates
    belong to the MSP, so only MSP staff may change them; customer users
    manage their own customer's templates."""
    from django.db.models import Q
    org = get_request_organization(request)
    qs = Document.objects.filter(is_template=True)
    # MSP staff: superusers and User Type Staff, not the Django admin-site
    # flag (117.40).
    from psa.visibility import is_msp_staff
    if (request.user.is_superuser or getattr(request, 'is_staff_user', False)
            or is_msp_staff(request.user)):
        return qs.filter(Q(organization=org) | Q(organization=None, is_global=True))
    if org is None:
        return qs.none()
    return qs.filter(organization=org)


@login_required
@require_write
@_docs_flag('edit')
def template_edit(request, pk):
    """
    Edit document template.
    """
    org = get_request_organization(request)
    template = get_object_or_404(_editable_templates(request), pk=pk)

    if request.method == 'POST':
        form = DocumentForm(request.POST, instance=template, organization=org)
        if form.is_valid():
            template = form.save(commit=False)
            template.is_template = True  # Ensure it stays a template
            template.last_modified_by = request.user
            template.save()
            form.save_m2m()
            messages.success(request, f"Template '{template.title}' updated successfully.")
            return redirect('docs:template_list')
    else:
        form = DocumentForm(instance=template, organization=org)

    return render(request, 'docs/template_form.html', {
        'form': form,
        'template': template,
        'action': 'Edit',
    })


@login_required
@require_write
@_docs_flag('delete')
def template_delete(request, pk):
    """
    Delete document template.
    """
    template = get_object_or_404(_editable_templates(request), pk=pk)

    if request.method == 'POST':
        title = template.title
        template.delete()
        messages.success(request, f"Template '{title}' deleted successfully.")
        return redirect('docs:template_list')

    return render(request, 'docs/template_confirm_delete.html', {
        'template': template,
    })


# ---------------------------------------------------------------------------
# Template lineage: which documents came from a template, which are behind.
# ---------------------------------------------------------------------------

def _viewable_templates(request):
    from django.db.models import Q
    org = get_request_organization(request)
    qs = Document.objects.filter(is_template=True)
    if _is_staff_request(request) or request.user.is_superuser:
        if org is None:
            return qs
        return qs.filter(Q(organization=org) | Q(is_global=True) | Q(organization=None))
    if org is None:
        return qs.none()
    return qs.filter(Q(organization=org) | Q(is_global=True) | Q(organization=None))


def _derived_documents(request, template):
    """Documents created from `template` that this user may see."""
    from django.db.models import Q
    org = get_request_organization(request)
    qs = template.derived_documents.filter(is_template=False).select_related(
        'organization', 'owner')
    if _is_staff_request(request) or request.user.is_superuser:
        if org is None:
            return qs
        return qs.filter(Q(pk__in=Document.objects.for_organization(org).values('pk'))
                         | Q(is_global=True))
    if org is None:
        return qs.none()
    return qs.filter(pk__in=Document.objects.for_organization(org).filter(
        is_global=False).values('pk'))


@login_required
def template_documents(request, pk):
    """Documents created from this template, flagging the ones whose content
    predates the template's current version. Informational only: nothing
    here changes a client document."""
    template = get_object_or_404(_viewable_templates(request), pk=pk)
    current = template.template_version or 1
    rows = []
    for d in _derived_documents(request, template).order_by('organization__name', 'title'):
        baseline = d.template_baseline_version
        rows.append({
            'doc': d,
            'baseline': baseline,
            'behind': (baseline or 0) < current,
            'can_edit': can_edit(request.user, d),
        })
    return render(request, 'docs/template_documents.html', {
        'template': template,
        'current_version': current,
        'rows': rows,
        'behind_count': sum(1 for r in rows if r['behind']),
    })


@login_required
def template_document_diff(request, pk, doc_pk):
    """What changed in the template since the version this document is based
    on. Shows the template's changes, not the document's."""
    template = get_object_or_404(_viewable_templates(request), pk=pk)
    document = get_object_or_404(_derived_documents(request, template), pk=doc_pk)
    current = template.template_version or 1
    baseline = document.template_baseline_version
    base_content = template.template_body_at(baseline) if baseline else None
    rows = []
    if base_content is not None:
        rows = _diff_lines(base_content[1], template.body,
                           f'template v{baseline}', f'template v{current}')
    return render(request, 'docs/template_document_diff.html', {
        'template': template,
        'document': document,
        'current_version': current,
        'baseline': baseline,
        'base_missing': base_content is None,
        'title_changed': base_content is not None and base_content[0] != template.title,
        'old_title': base_content[0] if base_content else '',
        'rows': rows,
        'can_edit': can_edit(request.user, document),
    })


@login_required
@require_http_methods(['POST'])
def template_document_mark_reviewed(request, pk, doc_pk):
    """Record that this document was checked against the template's current
    version. Does not touch the document's content."""
    template = get_object_or_404(_viewable_templates(request), pk=pk)
    document = get_object_or_404(_derived_documents(request, template), pk=doc_pk)
    if not can_edit(request.user, document):
        raise PermissionDenied("Your role does not include the 'docs_edit' permission for this customer.")
    current = template.template_version or 1
    # .update(): marking reviewed must not create a version snapshot.
    Document.objects.filter(pk=document.pk).update(template_reviewed_version=current)
    _audit_document(request, document,
                    f'Marked "{document.title}" reviewed against template '
                    f'"{template.title}" v{current}')
    messages.success(request, f'"{document.title}" marked as reviewed against v{current}.')
    return redirect('docs:template_documents', pk=template.pk)
