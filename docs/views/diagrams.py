"""Diagrams and diagram templates.

docs.views.diagrams: moved verbatim from docs/views.py (roadmap 153.71).
"""
from core.error_responses import public_error
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404
from accounts.permission_utils import can_view_row
from core.middleware import get_request_organization
from core.decorators import require_write
from ..permissions import can_act_on_diagram, diagrams_in_reach
from core.tenancy import is_cross_tenant_user
from .common import _RESERVED_DIAGRAM_SLUGS, _docs_flag, _unique_slug


# ===== Diagram Views =====

@login_required
def diagram_list(request):
    """
    List all diagrams in current organization with filtering.
    In global view mode, shows all diagrams across all organizations.
    """
    from django.db.models import Q
    from ..models import Diagram

    org = get_request_organization(request)

    in_global_view = not org and is_cross_tenant_user(request)

    if in_global_view:
        # Global view: show ALL diagrams across all organizations
        diagrams = Diagram.objects.filter(
            is_published=True,
            is_template=False
        ).select_related('organization').prefetch_related('tags')
    else:
        # Get org-specific and global diagrams (exclude templates); the
        # customer's diagrams within the docs_view grant's record scope (117.4).
        diagrams = Diagram.objects.filter(
            Q(pk__in=diagrams_in_reach(Diagram.objects.all(), request.user, org).values('pk'))
            | Q(is_global=True),
            is_published=True,
            is_template=False  # Exclude templates
        ).prefetch_related('tags')

    # Filter by diagram type
    diagram_type = request.GET.get('type')
    if diagram_type:
        diagrams = diagrams.filter(diagram_type=diagram_type)

    # Filter by tag
    tag_id = request.GET.get('tag')
    if tag_id:
        diagrams = diagrams.filter(tags__id=tag_id)

    # Search query
    query = request.GET.get('q', '').strip()
    if query:
        diagrams = diagrams.filter(
            Q(title__icontains=query) | Q(description__icontains=query)
        )

    diagrams = diagrams.order_by('-last_edited_at')

    # Get tags for filters
    from core.models import Tag
    if in_global_view:
        # In global view, show all tags
        tags = Tag.objects.all().order_by('name')
    else:
        tags = Tag.objects.filter(organization=org).order_by('name')

    # Get diagram type choices
    from ..models import Diagram as DiagramModel
    diagram_types = DiagramModel.DIAGRAM_TYPES

    return render(request, 'docs/diagram_list.html', {
        'diagrams': diagrams,
        'current_organization': org,
        'tags': tags,
        'diagram_types': diagram_types,
        'selected_type': diagram_type,
        'selected_tag': tag_id,
        'query': query,
        'in_global_view': in_global_view,
    })


@login_required
def diagram_detail(request, slug):
    """
    View diagram details with PNG/SVG export.
    Supports global view mode for superusers/staff users.
    """
    from django.db.models import Q
    from ..models import Diagram

    org = get_request_organization(request)

    in_global_view = not org and is_cross_tenant_user(request)

    if in_global_view:
        # Global view: can access any diagram
        diagram = get_object_or_404(Diagram, slug=slug)
    else:
        diagram = get_object_or_404(
            Diagram.objects.filter(Q(organization=org) | Q(is_global=True)),
            slug=slug
        )
        # Unpublished diagrams are hidden from the list; by slug they stay
        # with MSP staff and people who may edit them (the stored PNG/SVG
        # already followed that rule in core.media_views).
        # 117.4: the list's answer (the docs_view grant's record scope).
        if not diagram.is_global and not can_view_row(request.user, diagram, 'docs_view'):
            raise Http404('No Diagram matches the given query.')
        if not diagram.is_published:
            from psa.visibility import is_msp_staff
            if not (is_msp_staff(request.user)
                    or can_act_on_diagram(request.user, diagram, 'edit')):
                raise Http404('No Diagram matches the given query.')

    # Get versions
    versions = diagram.versions.all()[:10]  # Last 10 versions

    # Edit and Delete work only on the selected customer's own diagram, for a
    # role holding docs_edit / docs_delete there; show the buttons only then.
    own = org is not None and diagram.organization_id == org.pk
    return render(request, 'docs/diagram_detail.html', {
        'diagram': diagram,
        'versions': versions,
        'current_organization': org,
        'in_global_view': in_global_view,
        'can_edit_diagram': own and can_act_on_diagram(request.user, diagram, 'edit'),
        'can_delete_diagram': own and can_act_on_diagram(request.user, diagram, 'delete'),
    })


@login_required
@require_write
@_docs_flag('create')
def diagram_create(request):
    """
    Create new diagram, optionally from a template - redirects to editor.
    """
    from django.db.models import Q
    from ..models import Diagram

    org = get_request_organization(request)

    # Check if creating from template
    template_id = request.GET.get('template')
    initial_data = {}
    selected_template = None
    template_xml = ''

    if template_id:
        try:
            # Allow both org-specific templates and global templates
            selected_template = Diagram.objects.get(
                Q(organization=org) | Q(organization=None, is_global=True),
                id=template_id,
                is_template=True
            )
            template_xml = selected_template.diagram_xml
            initial_data = {
                'diagram_type': selected_template.diagram_type,
                'description': selected_template.description,
            }
        except Diagram.DoesNotExist:
            messages.warning(request, 'Template not found.')

    if request.method == 'POST':
        from ..forms import DiagramForm
        form = DiagramForm(request.POST, organization=org)
        if form.is_valid():
            diagram = form.save(commit=False)
            diagram.organization = org
            diagram.slug = _unique_slug(Diagram, org, diagram.title, _RESERVED_DIAGRAM_SLUGS, 'diagram')
            diagram.created_by = request.user
            diagram.last_modified_by = request.user
            # If from template, use template's XML; otherwise empty
            diagram.diagram_xml = template_xml if template_xml else ''
            diagram.is_template = False  # Ensure created diagrams are not templates
            diagram.save()
            form.save_m2m()
            messages.success(request, f"Diagram '{diagram.title}' created. You can now edit it.")
            return redirect('docs:diagram_edit', slug=diagram.slug)
    else:
        from ..forms import DiagramForm
        form = DiagramForm(organization=org, initial=initial_data)

    return render(request, 'docs/diagram_form.html', {
        'form': form,
        'action': 'Create',
        'current_organization': org,
        'selected_template': selected_template,
    })


@login_required
@require_write
@_docs_flag('edit', record=True)
def diagram_edit(request, slug):
    """
    Edit diagram with draw.io editor.
    """
    from ..models import Diagram
    
    org = get_request_organization(request)
    diagram = get_object_or_404(Diagram, slug=slug, organization=org)
    if not can_act_on_diagram(request.user, diagram, 'edit'):
        raise PermissionDenied("Your role does not include 'docs_edit' for this diagram.")

    return render(request, 'docs/diagram_editor.html', {
        'diagram': diagram,
        'current_organization': org,
    })


@login_required
@require_write
@_docs_flag('edit', record=True)
def diagram_save(request, pk):
    """
    AJAX endpoint to save diagram XML, PNG export, and metadata.
    """
    from django.http import JsonResponse
    from ..models import Diagram, DiagramVersion
    from django.core.files.base import ContentFile
    import json
    import base64
    import logging

    logger = logging.getLogger('docs')

    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=400)

    org = get_request_organization(request)
    diagram = get_object_or_404(Diagram, pk=pk, organization=org)
    if not can_act_on_diagram(request.user, diagram, 'edit'):
        return JsonResponse({'error': 'Not allowed'}, status=403)

    try:
        data = json.loads(request.body)
        diagram_xml = data.get('diagram_xml', '')
        png_export_b64 = data.get('png_export', '')

        if not diagram_xml:
            return JsonResponse({'error': 'No diagram data provided'}, status=400)

        # Create version snapshot before saving
        DiagramVersion.objects.create(
            diagram=diagram,
            version_number=diagram.version_number,
            diagram_xml=diagram.diagram_xml if diagram.diagram_xml else '',
            created_by=request.user,
            change_notes=data.get('change_notes', 'Auto-saved')
        )

        from ..diagram_files import names, remove_replaced
        before = names(diagram)
        # Update diagram XML
        diagram.diagram_xml = diagram_xml
        diagram.last_modified_by = request.user
        diagram.version_number += 1

        # Process PNG export if provided
        if png_export_b64:
            try:
                logger.info(f'Processing PNG export for diagram {diagram.id}')
                # PNG data comes as base64 data URL: data:image/png;base64,iVBORw0KG...
                if png_export_b64.startswith('data:image/png;base64,'):
                    png_export_b64 = png_export_b64.split(',')[1]

                # Decode base64 to bytes
                png_bytes = base64.b64decode(png_export_b64)

                # Save PNG export
                filename = f"{diagram.slug}_v{diagram.version_number}.png"
                diagram.png_export.save(filename, ContentFile(png_bytes), save=False)
                logger.info(f'Saved PNG export: {filename} ({len(png_bytes)} bytes)')
            except Exception as e:
                logger.error(f'Error saving PNG export for diagram {diagram.id}: {e}')
                # Don't fail the whole save if PNG export fails

        diagram.save()
        remove_replaced(diagram, before)

        return JsonResponse({
            'success': True,
            'version': diagram.version_number,
            'has_preview': bool(diagram.png_export)
        })

    except Exception as e:
        return JsonResponse({'error': public_error(e, f'Error saving diagram {pk}', log=logger)}, status=500)


@login_required
@require_write
@_docs_flag('delete', record=True)
def diagram_delete(request, slug):
    """
    Delete diagram.
    """
    from ..models import Diagram
    
    org = get_request_organization(request)
    diagram = get_object_or_404(Diagram, slug=slug, organization=org)
    if not can_act_on_diagram(request.user, diagram, 'delete'):
        raise PermissionDenied("Your role does not include 'docs_delete' for this diagram.")

    if request.method == 'POST':
        title = diagram.title
        diagram.delete()
        messages.success(request, f"Diagram '{title}' deleted successfully.")
        return redirect('docs:diagram_list')

    # Get usage count (how many processes link to this diagram)
    from processes.models import Process
    linked_processes = Process.objects.filter(linked_diagram=diagram).count()

    return render(request, 'docs/diagram_confirm_delete.html', {
        'diagram': diagram,
        'linked_processes': linked_processes,
        'current_organization': org,
    })


# Diagram Template Views

@login_required
def diagram_template_list(request):
    """
    List all diagram templates (organization-specific + global templates).
    """
    from django.db.models import Q
    from ..models import Diagram

    org = get_request_organization(request)

    # Show org-specific templates AND global templates
    templates = Diagram.objects.filter(
        Q(organization=org) | Q(organization=None, is_global=True),
        is_template=True
    ).order_by('title')

    return render(request, 'docs/diagram_template_list.html', {
        'templates': templates,
    })


@login_required
@require_write
@_docs_flag('create')
def diagram_template_create(request):
    """
    Create new diagram template.
    """
    from ..models import Diagram
    from ..forms import DiagramForm

    org = get_request_organization(request)

    if request.method == 'POST':
        form = DiagramForm(request.POST, organization=org)
        if form.is_valid():
            template = form.save(commit=False)
            template.organization = org
            template.slug = _unique_slug(Diagram, org, template.title, _RESERVED_DIAGRAM_SLUGS, 'diagram')
            template.created_by = request.user
            template.last_modified_by = request.user
            template.is_template = True  # Force as template
            template.is_published = True
            template.version = 1
            template.diagram_xml = ''  # Start with empty diagram
            template.save()
            form.save_m2m()
            messages.success(request, f"Template '{template.title}' created successfully.")
            # Redirect to editor to create the template diagram
            return redirect('docs:diagram_edit', slug=template.slug)
    else:
        initial_data = {'is_template': True}
        form = DiagramForm(organization=org, initial=initial_data)

    return render(request, 'docs/diagram_template_form.html', {
        'form': form,
        'action': 'Create',
    })


@login_required
@require_write
@_docs_flag('edit')
def diagram_template_edit(request, pk):
    """
    Edit diagram template metadata (not the diagram itself).
    """
    from ..models import Diagram
    from ..forms import DiagramForm

    org = get_request_organization(request)
    template = get_object_or_404(Diagram, pk=pk, organization=org, is_template=True)

    if request.method == 'POST':
        form = DiagramForm(request.POST, instance=template, organization=org)
        if form.is_valid():
            template = form.save(commit=False)
            template.is_template = True  # Ensure it stays a template
            template.last_modified_by = request.user
            template.save()
            form.save_m2m()
            messages.success(request, f"Template '{template.title}' updated successfully.")
            return redirect('docs:diagram_template_list')
    else:
        form = DiagramForm(instance=template, organization=org)

    return render(request, 'docs/diagram_template_form.html', {
        'form': form,
        'template': template,
        'action': 'Edit',
    })


@login_required
@require_write
@_docs_flag('delete')
def diagram_template_delete(request, pk):
    """
    Delete diagram template.
    """
    from ..models import Diagram

    org = get_request_organization(request)
    template = get_object_or_404(Diagram, pk=pk, organization=org, is_template=True)

    if request.method == 'POST':
        title = template.title
        template.delete()
        messages.success(request, f"Template '{title}' deleted successfully.")
        return redirect('docs:diagram_template_list')

    return render(request, 'docs/diagram_template_confirm_delete.html', {
        'template': template,
    })
