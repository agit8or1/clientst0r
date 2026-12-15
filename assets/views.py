"""
Assets views
"""
from core.error_responses import public_error
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.views.decorators.http import require_POST
from django.http import Http404, JsonResponse
from accounts.permission_utils import can_view_row, filter_by_org_perm
from core.middleware import get_request_organization
from core.decorators import require_write, require_organization_context
from core.org_handoff import org_handoff
from core.tenancy import get_org_object_or_404
from .models import Asset, Contact, Relationship, ContactRating, ContactNote
from .forms import AssetForm, ContactForm
from .views_custom import can_manage_asset_catalog, require_catalog_manager
from monitoring.access import org_flag_required, owner
from core.tenancy import is_cross_tenant_user


def _field_filters(assets, asset_type, manufacturer, status, location, needs_reorder):
    """The asset list's column filters (status and location (site) live in
    custom_fields)."""
    if asset_type:
        assets = assets.filter(asset_type=asset_type)
    if manufacturer:
        assets = assets.filter(manufacturer__icontains=manufacturer)
    if status:
        assets = assets.filter(custom_fields__status=status)
    if location:
        assets = assets.filter(custom_fields__location__icontains=location)
    if needs_reorder:
        assets = assets.filter(needs_reorder=True)
    return assets


def _custom_field_choices(assets):
    """The distinct statuses and locations kept in the assets' custom_fields,
    for the filter dropdowns (one query, custom_fields only)."""
    statuses, locations = set(), set()
    for cf in assets.values_list('custom_fields', flat=True):
        if not cf:
            continue
        if cf.get('status'):
            statuses.add(cf['status'])
        if cf.get('location'):
            locations.add(cf['location'])
    return statuses, locations


@login_required
def asset_list(request):
    """
    List assets in the current organization (and its sites) with filters,
    a stable sort and server-side paging. In Global View, MSP staff see every
    customer's assets. Filters, sort and page size are query parameters
    (assets/list_filters.py), so saved views and bookmarks keep working.
    """
    from django.core.paginator import Paginator
    from psa.visibility import is_msp_staff
    from . import list_filters as lf

    org = get_request_organization(request)

    in_global_view = not org and is_cross_tenant_user(request)
    staff_filters = bool(is_msp_staff(request.user))

    if in_global_view:
        # Global view: show all assets across all organizations
        all_assets = Asset.objects.all()
    else:
        # Organization view: show only assets for current org
        all_assets = Asset.objects.for_organization(org)
    # The rows the user's grants reach, with their record scope (117.4).
    all_assets = filter_by_org_perm(all_assets, request.user, 'assets_view')
    assets = all_assets.select_related(
        'organization', 'primary_contact', 'equipment_model__vendor', 'artwork_model', 'hardware',
    ).prefetch_related('tags')

    # Apply filters
    get = request.GET
    filter_type = get.get('type', '')
    filter_manufacturer = get.get('manufacturer', '')
    filter_status = get.get('status', '')
    filter_location = get.get('location', '')
    filter_needs_reorder = get.get('needs_reorder', '')
    filter_q = (get.get('q') or get.get('search') or '').strip()[:100]
    filter_client = get.get('client', '')
    filter_rmm = get.get('rmm', '') if staff_filters else ''
    filter_alerts = get.get('alerts', '') if staff_filters else ''

    # Customers present in the scoped list; any other id is ignored.
    customer_ids = set(all_assets.values_list('organization_id', flat=True).distinct())
    customers = []
    if len(customer_ids) > 1:
        from core.models import Organization
        customers = list(Organization.objects.filter(pk__in=customer_ids).order_by('name')
                         .values('pk', 'name'))
    if filter_client.isdigit() and int(filter_client) in customer_ids:
        assets = assets.filter(organization_id=int(filter_client))
    else:
        filter_client = ''

    assets = _field_filters(assets, filter_type, filter_manufacturer, filter_status, filter_location,
                            filter_needs_reorder)
    assets = lf.text_filter(assets, filter_q)

    has_rmm = False
    if staff_filters:
        from integrations.models import RMMConnection
        has_rmm = RMMConnection.objects.exists()
        if filter_rmm in dict(lf.RMM_STATES):
            assets = lf.rmm_filter(assets, filter_rmm, request.user)
        else:
            filter_rmm = ''
        if filter_alerts == 'active':
            assets = lf.alerts_filter(assets, request.user)
        else:
            filter_alerts = ''

    sort = get.get('sort', '')
    if sort not in lf.SORTS:
        sort = lf.DEFAULT_SORT
    assets = assets.order_by(*lf.SORTS[sort][1])
    per_page = lf.page_size(get.get('per_page'))
    page = Paginator(assets, per_page).get_page(get.get('page'))
    rows = list(page.object_list)

    # Get unique values for filter dropdowns
    manufacturers = all_assets.exclude(manufacturer='').values_list('manufacturer', flat=True).distinct().order_by('manufacturer')
    from assets.custom_types import asset_type_choices
    asset_types = asset_type_choices()

    statuses, locations = _custom_field_choices(all_assets)

    # Asset health feature flags
    from core.models import SystemSetting
    from assets.health import AssetAgeService
    sys_settings = SystemSetting.get_settings_for_request()  # read once per request
    health_enabled = (
        sys_settings.asset_age_warnings_enabled or
        sys_settings.firmware_checks_enabled or
        sys_settings.warranty_checks_enabled
    )
    asset_age_statuses = {}
    if sys_settings.asset_age_warnings_enabled:
        svc = AssetAgeService(sys_settings)
        statuses_by_pk = ((a.pk, svc.get_age_status(a)) for a in rows)  # only the rows on this page
        asset_age_statuses = {pk: status for pk, status in statuses_by_pk if status}

    keep = request.GET.copy()
    keep.pop('page', None)
    filters_active = any([filter_type, filter_manufacturer, filter_status, filter_location,
                          filter_needs_reorder, filter_q, filter_client, filter_rmm, filter_alerts])

    return render(request, 'assets/asset_list.html', {
        'assets': rows,
        'page_obj': page,
        'page_query': keep.urlencode(),
        'total_count': page.paginator.count,
        'any_assets': bool(customer_ids),
        'filters_active': filters_active,
        'manufacturers': manufacturers,
        'asset_types': asset_types,
        'statuses': sorted(statuses),
        'locations': sorted(locations),
        'customers': customers,
        'filter_type': filter_type,
        'filter_manufacturer': filter_manufacturer,
        'filter_status': filter_status,
        'filter_location': filter_location,
        'filter_needs_reorder': filter_needs_reorder,
        'filter_q': filter_q,
        'filter_client': filter_client,
        'filter_rmm': filter_rmm,
        'filter_alerts': filter_alerts,
        'sort': sort,
        'sorts': [(k, v[0]) for k, v in lf.SORTS.items()],
        'per_page': per_page,
        'page_sizes': lf.PAGE_SIZES,
        'rmm_states': lf.RMM_STATES,
        'staff_filters': staff_filters,
        'has_rmm': has_rmm,
        'rmm_rows': lf.rmm_rows(rows, request.user) if staff_filters and has_rmm else {},
        'in_global_view': in_global_view,
        'health_enabled': health_enabled,
        'asset_age_enabled': sys_settings.asset_age_warnings_enabled,
        'firmware_enabled': sys_settings.firmware_checks_enabled,
        'warranty_enabled': sys_settings.warranty_checks_enabled,
        'asset_age_statuses': asset_age_statuses,
    })


@login_required
def asset_detail(request, pk):
    """
    View asset details with relationships.
    Supports global view mode for superusers/staff users.
    """
    org = get_request_organization(request)

    in_global_view = not org and is_cross_tenant_user(request)

    if in_global_view:
        # Global view: access asset from any organization
        asset = get_object_or_404(Asset, pk=pk)
        asset_org = asset.organization
    else:
        # Organization view: filter by current org
        asset = get_org_object_or_404(Asset, org, pk=pk)
        asset_org = org
    if not can_view_row(request.user, asset, 'assets_view'):   # same rule as the list (117.4)
        raise Http404

    # Get relationships for this asset's organization
    relationships = list(Relationship.objects.filter(
        organization=asset_org,
        source_type='asset',
        source_id=asset.id
    ))
    # Name and link each related record; one the viewer may not open (or that
    # no longer exists) keeps its type and number.
    from .relationship_views import get_node_data
    for rel in relationships:
        rel.target_node = get_node_data(asset_org, rel.target_type, rel.target_id, user=request.user)

    # Get asset images
    from files.models import Attachment
    asset_images = Attachment.objects.filter(
        organization=asset_org,
        entity_type='asset',
        entity_id=asset.id,
        content_type__startswith='image/'
    ).order_by('-created_at')[:50]
    from accounts.permission_utils import can_act_on_record
    from files.access import record_files_perm

    def _files_cap(perm):
        # 117.41: the files capability on this asset (org-wide, or own / assigned records).
        return record_files_perm(request.user, asset_org.pk, 'asset', asset.pk, perm)
    if not _files_cap('files_view'):
        # Attachments follow files_view (their downloads already do).
        asset_images = Attachment.objects.none()

    from docs.services.llm_providers import is_llm_configured
    has_ai, _ = is_llm_configured()

    # RMM device data for the RMM tab: only devices of this asset's own
    # customer whose ownership is settled, so a stale cross-customer link
    # never shows another customer's machine here.
    # Technicians only, like the ticket page: RMM status, software, alerts
    # and the console links are MSP working data, never shown to customers.
    # The integrations_view flag (or RMM device access) for this customer
    # decides it, as it does for the same devices under /integrations/.
    from integrations.rmm_association import exposed_devices, summaries_for_asset
    from integrations.rmm_visibility import can_see_rmm_data
    from psa.visibility import is_msp_staff
    if can_see_rmm_data(request.user, asset_org):
        from integrations.rmm_visibility import scope_devices
        rmm_devices = scope_devices(exposed_devices(asset), request.user).prefetch_related('software', 'alerts')
        rmm_summaries = summaries_for_asset(asset)
    else:
        rmm_devices, rmm_summaries = exposed_devices(asset).none(), []

    # Asset health context
    from core.models import SystemSetting
    from assets.health import AssetAgeService
    sys_settings = SystemSetting.get_settings_for_request()  # read once per request
    asset_age_status = None
    if sys_settings.asset_age_warnings_enabled:
        asset_age_status = AssetAgeService(sys_settings).get_age_status(asset)

    # Generated illustration: the documented device (with its fitted modules)
    # when the asset is in the hardware inventory, else the matching catalog model.
    art, device_url = None, None
    try:
        from hardware.matching import artwork_context
        from hardware.rack_art import resolve
        hw, hm = resolve(asset)
        if hw is not None:
            from hardware.device_art import device_faces, device_face_svg
            layout, faces = device_faces(hw)
            art = {'hm': hw.hardware_model, 'generic': hw.hardware_model.is_generic, 'layout': layout,
                   'faces': [{'name': f, 'svg': device_face_svg(hw, f), 'accuracy': layout.face_accuracy(f)}
                             for f in faces]}
            device_url = reverse('hardware:device_detail', args=[hw.pk])
        else:
            # A model picked for the asset's picture also illustrates it
            # when nothing in the catalog matches the recorded model.
            hm = hm or asset.artwork_model
            art = artwork_context(hm) if hm else None
    except Exception:  # noqa: BLE001 — the illustration must never break the asset page
        import logging
        logging.getLogger(__name__).exception('Asset illustration failed for asset %s', asset.pk)

    from assets.custom_types import display_rows
    from assets.models import SerialEvent
    from assets.serial_lifecycle import history_for_asset
    return render(request, 'assets/asset_detail.html', {
        'serial_history': list(history_for_asset(asset)),
        'serial_manual_events': [c for c in SerialEvent.EVENT_CHOICES if c[0] in SerialEvent.MANUAL_EVENTS],
        'art': art,
        'device_url': device_url,
        'search_q': f'{asset.manufacturer} {asset.model}'.strip(),
        'asset': asset,
        'replaces': list(asset.replaces.filter(organization=asset.organization).order_by('-replaced_on', 'name')[:20]),
        'custom_field_rows': display_rows(asset),
        'relationships': relationships,
        'asset_images': asset_images,
        'can_upload_files': _files_cap('files_upload'),
        'can_delete_files': _files_cap('files_delete'),
        'in_global_view': in_global_view,
        'has_ai': has_ai,
        'rmm_devices': rmm_devices,
        'rmm_summaries': rmm_summaries,
        'can_workspace': is_msp_staff(request.user),
        'asset_age_enabled': sys_settings.asset_age_warnings_enabled,
        'firmware_enabled': sys_settings.firmware_checks_enabled,
        'warranty_enabled': sys_settings.warranty_checks_enabled,
        # 73.5: the one warranty lookup path, started from the asset.
        'can_check_warranty': can_act_on_record(request.user, asset, 'assets_edit'),
        'asset_age_status': asset_age_status,
    })


@login_required
@require_write
@require_organization_context
@org_flag_required('assets_create')
def asset_create(request):
    """
    Create new asset.
    """
    org = get_request_organization(request)

    # Check for redirect parameter (e.g., from rack page)
    redirect_to = request.GET.get('redirect') or request.POST.get('redirect')

    if request.method == 'POST':
        form = AssetForm(request.POST, request.FILES, organization=org)
        if form.is_valid():
            asset = form.save(commit=False)
            asset.organization = org
            asset.created_by = request.user

            # Initialize ports if port_count is specified
            port_count = form.cleaned_data.get('port_count')
            if port_count and asset.has_ports():
                # Determine port type based on asset type
                port_type = 'patch_panel' if asset.asset_type in ['patch_panel', 'fiber_panel'] else 'switch'
                asset.initialize_ports(port_count, port_type)

            asset.save()
            form.save_m2m()

            # asset.created / asset.updated webhooks fire from the model
            # signal (core.webhook_signals), so API/mobile/sync paths fire too.

            if port_count and asset.has_ports():
                messages.success(request, f"Asset '{asset.name}' created successfully with {port_count} ports.")
            else:
                messages.success(request, f"Asset '{asset.name}' created successfully.")

            # Handle redirect
            if redirect_to and redirect_to.startswith('rack_'):
                # Extract rack ID from "rack_123" format
                try:
                    rack_id = redirect_to.split('_')[1]
                    return redirect('monitoring:rack_device_create', rack_id=rack_id)
                except (IndexError, ValueError):
                    pass

            return redirect('assets:asset_detail', pk=asset.pk)
    else:
        form = AssetForm(organization=org)

    return render(request, 'assets/asset_form.html', {
        'form': form,
        'action': 'Create',
        'redirect_to': redirect_to,  # Pass to template for hidden field
    })


@login_required
@org_handoff
@require_write
@org_flag_required('assets_edit', owner(Asset))
def asset_edit(request, pk):
    """
    Edit asset.
    """
    org = get_request_organization(request)

    # In global view mode, get asset without org filter and use asset's org
    if org is None:
        asset = get_object_or_404(Asset, pk=pk)
        org = asset.organization
    else:
        asset = get_org_object_or_404(Asset, org, pk=pk)
    if not can_view_row(request.user, asset, 'assets_view'):   # same rule as the list (117.4)
        raise Http404

    if request.method == 'POST':
        form = AssetForm(request.POST, request.FILES, instance=asset, organization=org)
        if form.is_valid():
            # Track if port count changed
            old_port_count = asset.get_port_count()
            new_port_count = form.cleaned_data.get('port_count')

            asset = form.save(commit=False)
            asset._serial_actor = request.user  # serial history (assets.serial_lifecycle)

            # Re-initialize ports if count changed
            if new_port_count and asset.has_ports() and new_port_count != old_port_count:
                port_type = 'patch_panel' if asset.asset_type in ['patch_panel', 'fiber_panel'] else 'switch'
                asset.initialize_ports(new_port_count, port_type)
                messages.info(request, f"Port configuration updated to {new_port_count} ports.")

            asset.save()
            form.save_m2m()

            # asset.created / asset.updated webhooks fire from the model
            # signal (core.webhook_signals), so API/mobile/sync paths fire too.

            messages.success(request, f"Asset '{asset.name}' updated successfully.")
            return redirect('assets:asset_detail', pk=asset.pk)
    else:
        form = AssetForm(instance=asset, organization=org)

    return render(request, 'assets/asset_form.html', {
        'form': form,
        'asset': asset,
        'action': 'Edit',
    })


@login_required
def contact_list(request):
    """
    List all contacts in current organization or all contacts in global view.
    """
    org = get_request_organization(request)

    in_global_view = not org and is_cross_tenant_user(request)

    from accounts.permission_utils import filter_by_org_perm
    if in_global_view:
        # Global view: the contacts of the customers where the user holds
        # assets_view (117.4: per grant, not every customer for any staff member).
        contacts = Contact.objects.all().select_related('organization')
    else:
        # Organization view: show only contacts for current org
        contacts = Contact.objects.for_organization(org)
    # 117.4: the grant's record scope applies, as on the asset list (Contact has no
    # owner / assignee field, so a grant limited to own / assigned records reaches none).
    contacts = filter_by_org_perm(contacts, request.user, 'assets_view')

    return render(request, 'assets/contact_list.html', {
        'contacts': contacts,
        'in_global_view': in_global_view,
    })


@login_required
def contact_detail(request, pk):
    """
    View contact details.
    """
    org = get_request_organization(request)
    contact = get_org_object_or_404(Contact, org, pk=pk)
    from accounts.permission_utils import can_view_row
    if not can_view_row(request.user, contact, 'assets_view'):
        raise Http404  # same answer as the list (117.4)

    # Get assets associated with this contact
    # FIX: Add select_related for query optimization
    assets = Asset.objects.filter(
        organization=org,
        primary_contact=contact
    ).select_related('organization', 'equipment_model')

    from django.db.models import Avg, Count
    ratings_qs = ContactRating.objects.filter(contact=contact).select_related('rated_by')
    avg_data = ratings_qs.aggregate(avg=Avg('rating'), count=Count('id'))
    notes_qs = ContactNote.objects.filter(contact=contact).select_related('author')
    if not request.user.is_superuser:
        notes_qs = notes_qs.filter(is_private=False) | notes_qs.filter(author=request.user)

    # Staff: the contact's default ticket site (Phase 60.6), set on the PSA
    # requester sites page.
    from psa.feature_flags import is_psa_enabled
    from psa.visibility import is_msp_staff
    show_ticket_site = is_psa_enabled() and is_msp_staff(request.user)
    default_ticket_site = None
    if show_ticket_site:
        from psa.models import RequesterDefaultSite
        row = RequesterDefaultSite.objects.filter(
            organization=org, contact=contact).select_related('location').first()
        default_ticket_site = row.location if row else None

    return render(request, 'assets/contact_detail.html', {
        'show_ticket_site': show_ticket_site,
        'default_ticket_site': default_ticket_site,
        'contact': contact,
        'assets': assets,
        'ratings': ratings_qs,
        'avg_rating': round(avg_data['avg'], 1) if avg_data['avg'] else None,
        'rating_count': avg_data['count'],
        'notes': notes_qs,
    })


@login_required
@org_flag_required('assets_edit', owner(Contact))
def contact_add_rating(request, pk):
    """Submit a rating + feedback for a contact."""
    org = get_request_organization(request)
    contact = get_org_object_or_404(Contact, org, pk=pk)

    if request.method != 'POST':
        return JsonResponse({'ok': False, 'error': 'POST required'}, status=405)

    try:
        rating_val = int(request.POST.get('rating', 0))
    except (ValueError, TypeError):
        rating_val = 0

    if rating_val not in range(1, 6):
        return JsonResponse({'ok': False, 'error': 'Invalid rating (1-5)'}, status=400)

    feedback = request.POST.get('feedback', '').strip()
    obj = ContactRating.objects.create(
        contact=contact,
        rated_by=request.user,
        rating=rating_val,
        feedback=feedback,
    )

    from django.db.models import Avg, Count
    agg = ContactRating.objects.filter(contact=contact).aggregate(avg=Avg('rating'), count=Count('id'))

    return JsonResponse({
        'ok': True,
        'rating_id': obj.id,
        'avg': round(agg['avg'], 1) if agg['avg'] else rating_val,
        'count': agg['count'],
        'by': request.user.get_full_name() or request.user.username,
        'feedback': feedback,
        'created': obj.created_at.strftime('%b %d, %Y'),
    })


@login_required
@org_flag_required('assets_edit', owner(Contact))
def contact_add_note(request, pk):
    """Add or edit a note on a contact."""
    org = get_request_organization(request)
    contact = get_org_object_or_404(Contact, org, pk=pk)

    if request.method != 'POST':
        return JsonResponse({'ok': False, 'error': 'POST required'}, status=405)

    note_id = request.POST.get('note_id', '').strip()
    body = request.POST.get('body', '').strip()
    is_private = request.POST.get('is_private') == '1'

    if not body:
        return JsonResponse({'ok': False, 'error': 'Note body required'}, status=400)

    if note_id:
        note = get_object_or_404(ContactNote, id=note_id, contact=contact)
        if note.author != request.user and not request.user.is_superuser:
            return JsonResponse({'ok': False, 'error': 'Not your note'}, status=403)
        note.body = body
        note.is_private = is_private
        note.save()
    else:
        note = ContactNote.objects.create(
            contact=contact, author=request.user, body=body, is_private=is_private
        )

    return JsonResponse({
        'ok': True,
        'note_id': note.id,
        'body': note.body,
        'is_private': note.is_private,
        'by': request.user.get_full_name() or request.user.username,
        'created': note.created_at.strftime('%b %d, %Y'),
    })


@login_required
@org_flag_required('assets_edit', owner(Contact))
def contact_delete_note(request, pk, note_id):
    """Delete a note (author or superuser only)."""
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'error': 'POST required'}, status=405)
    org = get_request_organization(request)
    contact = get_org_object_or_404(Contact, org, pk=pk)
    note = get_object_or_404(ContactNote, id=note_id, contact=contact)

    if note.author != request.user and not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Not your note'}, status=403)

    note.delete()
    return JsonResponse({'ok': True})


@login_required
@org_handoff
@require_write
@require_organization_context
@org_flag_required('assets_create')
def contact_create(request):
    """
    Create new contact. `?title=` (readiness "Add the contact") fills in the
    title / role; nothing is saved until the form is submitted.
    """
    org = get_request_organization(request)

    if request.method == 'POST':
        form = ContactForm(request.POST, organization=org)
        if form.is_valid():
            contact = form.save(commit=False)
            contact.organization = org
            contact.save()
            messages.success(request, f"Contact '{contact.full_name}' created successfully.")
            return redirect('assets:contact_detail', pk=contact.pk)
    else:
        from core.prefill import text_param
        title = text_param(request, 'title', Contact._meta.get_field('title').max_length)
        form = ContactForm(organization=org, initial={'title': title} if title else None)

    return render(request, 'assets/contact_form.html', {
        'form': form,
        'action': 'Create',
    })


@login_required
@require_write
@org_flag_required('assets_edit', owner(Contact))
def contact_edit(request, pk):
    """
    Edit contact.
    """
    org = get_request_organization(request)
    contact = get_org_object_or_404(Contact, org, pk=pk)

    if request.method == 'POST':
        form = ContactForm(request.POST, instance=contact, organization=org)
        if form.is_valid():
            contact = form.save()
            messages.success(request, f"Contact '{contact.full_name}' updated successfully.")
            return redirect('assets:contact_detail', pk=contact.pk)
    else:
        form = ContactForm(instance=contact, organization=org)

    return render(request, 'assets/contact_form.html', {
        'form': form,
        'contact': contact,
        'action': 'Edit',
    })


@login_required
@require_POST
@require_write
@org_flag_required(('assets_view', 'docs_create', 'docs_edit'), owner(Asset))
def asset_generate_profile(request, pk):
    """
    Generate (or regenerate) a profile document for an asset and link it.
    Builds a rich HTML document from the asset's fields + any linked RMM device data.
    Redirects to the newly created/updated document.
    """
    from django.utils.text import slugify
    from django.utils import timezone
    from docs.models import Document

    org = get_request_organization(request)
    if org:
        asset = get_org_object_or_404(Asset, org, pk=pk)
    else:
        asset = get_object_or_404(Asset, pk=pk)

    # Gather RMM device data if linked
    rmm = None
    rmm_software = []
    try:
        from integrations.rmm_association import exposed_devices
        from integrations.rmm_visibility import can_see_rmm_data, scope_devices
        # RMM data goes into the document only for a technician who may see
        # it (integrations.rmm_visibility): the profile is a Document that
        # customer users with docs access can read.
        if not can_see_rmm_data(request.user, asset.organization):
            raise LookupError
        rmm = scope_devices(exposed_devices(asset), request.user).prefetch_related('software').first()
        if rmm:
            rmm_software = list(rmm.software.order_by('name')[:150])
    except Exception:
        pass

    # Build HTML content
    now = timezone.now().strftime('%Y-%m-%d %H:%M')
    asset_type_label = asset.get_asset_type_display()

    def row(label, value):
        if not value:
            return ''
        return f'<tr><th style="width:35%">{label}</th><td>{value}</td></tr>'

    # Identity section
    identity_rows = (
        row('Asset Type', asset_type_label) +
        row('Serial Number', asset.serial_number) +
        row('Asset Tag', asset.asset_tag) +
        row('Manufacturer', asset.manufacturer) +
        row('Model', asset.model)
    )

    # Network section — prefer asset fields, fall back to RMM device values
    net_hostname = asset.hostname or (rmm.hostname if rmm else '')
    net_ip = str(asset.ip_address) if asset.ip_address else (str(rmm.ip_address) if rmm and rmm.ip_address else '')
    net_mac = asset.mac_address or (rmm.mac_address if rmm else '')
    network_rows = (
        row('Hostname', net_hostname) +
        row('IP Address', net_ip) +
        row('MAC Address', net_mac)
    )

    # OS / Hardware section
    hw_rows = (
        row('Operating System', asset.os_name) +
        row('OS Version', asset.os_version) +
        row('CPU', asset.cpu) +
        row('RAM', f'{asset.ram_gb} GB' if asset.ram_gb else '') +
        row('Storage', asset.storage)
    )

    # RMM section
    rmm_section = ''
    if rmm:
        rmm_rows = (
            row('RMM Provider', rmm.connection.get_provider_type_display() if rmm.connection else '') +
            row('External ID', rmm.external_id) +
            row('Device Type', rmm.device_type) +
            row('Online', '<span class="badge bg-success">Yes</span>' if rmm.is_online else '<span class="badge bg-secondary">No</span>') +
            row('Last Seen', rmm.last_seen.strftime('%Y-%m-%d %H:%M') if rmm.last_seen else '') +
            row('Site/Client', rmm.site_name) +
            row('OS (RMM)', f'{rmm.os_type} {rmm.os_version}'.strip())
        )
        if rmm_rows:
            rmm_section = f'''
<div class="card mb-3">
  <div class="card-header bg-info text-white"><i class="fas fa-plug me-2"></i>RMM Agent</div>
  <div class="card-body p-0">
    <table class="table table-sm table-striped mb-0">{rmm_rows}</table>
  </div>
</div>'''

    # Alerts section
    alerts_section = ''
    if rmm:
        active_alerts = list(rmm.alerts.filter(status='active').order_by('-triggered_at')[:10])
        if active_alerts:
            alert_rows = ''.join(
                f'<tr>'
                f'<td><span class="badge bg-{"danger" if a.severity == "critical" else "warning" if a.severity == "warning" else "info"}">{a.severity}</span></td>'
                f'<td>{a.alert_type}</td>'
                f'<td>{a.message[:120]}</td>'
                f'<td>{a.triggered_at.strftime("%Y-%m-%d %H:%M") if a.triggered_at else ""}</td>'
                f'</tr>'
                for a in active_alerts
            )
            alerts_section = f'''
<div class="card mb-3">
  <div class="card-header bg-warning"><i class="fas fa-exclamation-triangle me-2"></i>Active Alerts</div>
  <div class="card-body p-0">
    <table class="table table-sm mb-0">
      <thead><tr><th>Severity</th><th>Type</th><th>Message</th><th>Triggered</th></tr></thead>
      <tbody>{alert_rows}</tbody>
    </table>
  </div>
</div>'''

    import html as html_lib
    software_section = ''
    if rmm_software:
        total_sw = rmm.software.count()
        sw_rows = ''.join(
            f'<tr><td>{html_lib.escape(sw.name)}</td><td class="text-muted">{html_lib.escape(sw.version or "")}</td></tr>'
            for sw in rmm_software
        )
        more_note = f'<p class="text-muted small px-3 mb-2">Showing {len(rmm_software)} of {total_sw} installed applications.</p>' if total_sw > len(rmm_software) else ''
        software_section = f'''
<div class="card mb-3">
  <div class="card-header"><i class="fas fa-cubes me-2"></i>Installed Software ({total_sw})</div>
  <div class="card-body p-0">
    <table class="table table-sm table-striped mb-0">
      <thead><tr><th>Application</th><th>Version</th></tr></thead>
      <tbody>{sw_rows}</tbody>
    </table>
    {more_note}
  </div>
</div>'''

    notes_section = ''
    if asset.notes:
        notes_section = f'''
<div class="card mb-3">
  <div class="card-header"><i class="fas fa-sticky-note me-2"></i>Notes</div>
  <div class="card-body"><p class="mb-0" style="white-space:pre-wrap">{html_lib.escape(asset.notes)}</p></div>
</div>'''

    online_badge = ''
    if rmm:
        online_badge = (' <span class="badge bg-success ms-2">Online</span>' if rmm.is_online
                        else ' <span class="badge bg-secondary ms-2">Offline</span>')

    content = f'''<div class="container-fluid p-0">

<div class="alert alert-secondary d-flex justify-content-between align-items-center mb-3">
  <span><i class="fas fa-info-circle me-2"></i>Auto-generated profile — last updated {now}</span>
  <span class="badge bg-primary">{asset_type_label}</span>
</div>

<h4 class="mb-3"><i class="fas fa-server me-2"></i>{asset.name}{online_badge}</h4>

<div class="row">
  <div class="col-md-6">
    <div class="card mb-3">
      <div class="card-header"><i class="fas fa-id-card me-2"></i>Identity</div>
      <div class="card-body p-0">
        <table class="table table-sm table-striped mb-0">{identity_rows or "<tr><td class='text-muted'>No identity data recorded.</td></tr>"}</table>
      </div>
    </div>
  </div>
  <div class="col-md-6">
    <div class="card mb-3">
      <div class="card-header"><i class="fas fa-network-wired me-2"></i>Network</div>
      <div class="card-body p-0">
        <table class="table table-sm table-striped mb-0">{network_rows or "<tr><td class='text-muted'>No network data recorded.</td></tr>"}</table>
      </div>
    </div>
  </div>
</div>

<div class="card mb-3">
  <div class="card-header"><i class="fas fa-microchip me-2"></i>Hardware &amp; OS</div>
  <div class="card-body p-0">
    <table class="table table-sm table-striped mb-0">{hw_rows or "<tr><td class='text-muted'>No hardware data recorded.</td></tr>"}</table>
  </div>
</div>

{rmm_section}
{alerts_section}
{software_section}
{notes_section}

</div>'''

    # Create or update document
    doc = asset.profile_document
    if doc:
        doc.title = f'{asset.name} — Device Profile'
        doc.body = content
        doc.content_type = 'html'
        doc.save()
        messages.success(request, f'Profile document updated for {asset.name}.')
    else:
        base_slug = slugify(f'{asset.name}-profile')
        slug = base_slug
        counter = 1
        while Document.objects.filter(organization=asset.organization, slug=slug).exists():
            slug = f'{base_slug}-{counter}'
            counter += 1
        doc = Document.objects.create(
            organization=asset.organization,
            title=f'{asset.name} — Device Profile',
            body=content,
            content_type='html',
            slug=slug,
        )
        asset.profile_document = doc
        asset.save(update_fields=['profile_document'])
        messages.success(request, f'Profile document created for {asset.name}.')

    return redirect('docs:document_detail', slug=doc.slug)


@login_required
@require_write
@org_flag_required(('assets_view', 'docs_create', 'docs_edit'), owner(Asset))
def asset_ai_doc(request, pk):
    """
    Generate AI-powered documentation for an asset using a selected template.
    AJAX POST — returns JSON {success, url, title} or {success:false, error}.

    v3.17.468: top-level try/except so an unexpected exception never
    returns an HTML 500 page (issue #130 — Ollama caller was getting
    "Unexpected token '<', '<html>'... is not valid JSON" because the
    Django debug HTML was reaching the frontend's JSON.parse).
    """
    from django.http import JsonResponse
    from django.utils.text import slugify
    from django.utils import timezone
    from docs.models import Document
    from docs.services.ai_documentation_generator import AIDocumentationGenerator
    from docs.services.llm_providers import is_llm_configured
    import json
    import logging as _logging
    _ai_log = _logging.getLogger('assets')

    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'POST required'}, status=405)

    # The master switch, which this endpoint did not consult before v3.17.569
    # — it asked only whether a provider was configured.
    from core.ai_gate import AI_DISABLED_MESSAGE, ai_features_enabled
    if not ai_features_enabled():
        return JsonResponse({'success': False, 'error': AI_DISABLED_MESSAGE}, status=400)

    try:
        return _asset_ai_doc_inner(request, pk)
    except Exception as exc:  # noqa: BLE001 — last-resort JSON catcher
        return JsonResponse(
            {'success': False, 'error': public_error(exc, 'AI generation failed', log=_ai_log)},
            status=500,
        )


def _asset_ai_doc_inner(request, pk):
    """Body of `asset_ai_doc` — split out so the outer wrapper can
    always return JSON even when this raises."""
    from django.http import JsonResponse
    from django.utils.text import slugify
    from docs.models import Document
    from docs.services.ai_documentation_generator import AIDocumentationGenerator
    from docs.services.llm_providers import is_llm_configured
    import json

    has_ai, provider_name = is_llm_configured()
    if not has_ai:
        return JsonResponse({
            'success': False,
            'error': f'LLM provider not configured. Go to Settings → AI to configure {provider_name}.',
        }, status=400)

    from django.shortcuts import get_object_or_404
    org = get_request_organization(request)
    if org:
        asset = get_org_object_or_404(Asset, org, pk=pk)
    else:
        asset = get_object_or_404(Asset, pk=pk)

    try:
        body = json.loads(request.body)
    except (ValueError, TypeError):
        body = {}

    template_type = body.get('template_type', 'general')
    user_notes = body.get('user_notes', '').strip()

    # Build asset data dict for the AI
    asset_data = {
        'name': asset.name,
        'type': asset.get_asset_type_display(),
        'asset_tag': asset.asset_tag,
        'serial_number': asset.serial_number,
        'manufacturer': asset.manufacturer,
        'model': asset.model,
        'hostname': asset.hostname,
        'ip_address': str(asset.ip_address) if asset.ip_address else '',
        'mac_address': asset.mac_address,
        'os_name': asset.os_name,
        'os_version': asset.os_version,
        'cpu': asset.cpu,
        'ram_gb': f'{asset.ram_gb} GB' if asset.ram_gb else '',
        'storage': asset.storage,
        'notes': asset.notes,
        'location': str(asset.organization.name) if asset.organization else '',
    }

    # Append RMM data if available
    import logging as _logging
    _rmm_log = _logging.getLogger('assets')
    try:
        from integrations.rmm_association import exposed_devices
        rmm = exposed_devices(asset).first()
        if rmm:
            asset_data['rmm_provider'] = rmm.connection.get_provider_type_display() if rmm.connection else ''
            asset_data['rmm_status'] = 'Online' if rmm.is_online else 'Offline'
            asset_data['rmm_last_seen'] = rmm.last_seen.strftime('%Y-%m-%d %H:%M') if rmm.last_seen else ''
            asset_data['rmm_site'] = rmm.site_name
            asset_data['rmm_os'] = f'{rmm.os_type} {rmm.os_version}'.strip()
    except Exception as e:
        _rmm_log.warning(f'asset_ai_doc: RMM data fetch failed for asset {pk}: {e}')

    try:
        from integrations.rmm_association import exposed_devices
        rmm_obj = exposed_devices(asset).first()
        if rmm_obj:
            sw_qs = rmm_obj.software.order_by('name')
            total_sw = sw_qs.count()
            if total_sw > 0:
                sw_lines = [
                    sw.name + (f' {sw.version}' if sw.version else '')
                    for sw in sw_qs[:80]
                ]
                suffix = f' (+ {total_sw - len(sw_lines)} more)' if total_sw > len(sw_lines) else ''
                asset_data['installed_software'] = '; '.join(sw_lines) + suffix
    except Exception as e:
        _rmm_log.warning(f'asset_ai_doc: software fetch failed for asset {pk}: {e}')

    generator = AIDocumentationGenerator(organization=asset.organization)
    result = generator.generate_asset_documentation(asset_data, template_type, user_notes)

    if not result.get('success'):
        return JsonResponse({'success': False, 'error': result.get('error', 'Generation failed')}, status=500)

    doc_title = result['title']
    doc_content = result['content']

    # Update existing AI doc or create a new one
    doc = asset.ai_document
    if doc:
        doc.title = doc_title
        doc.body = doc_content
        doc.content_type = 'html'
        doc.save()
    else:
        base_slug = slugify(f'{asset.name}-ai-doc')
        slug = base_slug
        counter = 1
        while Document.objects.filter(organization=asset.organization, slug=slug).exists():
            slug = f'{base_slug}-{counter}'
            counter += 1
        doc = Document.objects.create(
            organization=asset.organization,
            title=doc_title,
            body=doc_content,
            content_type='html',
            slug=slug,
        )
        asset.ai_document = doc
        asset.save(update_fields=['ai_document'])

    from django.urls import reverse
    return JsonResponse({
        'success': True,
        'title': doc_title,
        'url': reverse('docs:document_detail', kwargs={'slug': doc.slug}),
    })


@login_required
@require_write
@org_flag_required('assets_delete', owner(Asset))
def asset_delete(request, pk):
    """
    Delete asset.
    """
    org = get_request_organization(request)
    asset = get_org_object_or_404(Asset, org, pk=pk)

    if request.method == 'POST':
        name = asset.name
        asset.delete()
        messages.success(request, f"Asset '{name}' deleted successfully.")
        return redirect('assets:asset_list')

    return render(request, 'assets/asset_confirm_delete.html', {
        'asset': asset,
    })


@login_required
@require_write
@org_flag_required('assets_delete', owner(Contact))
def contact_delete(request, pk):
    """
    Delete contact.
    """
    org = get_request_organization(request)
    contact = get_org_object_or_404(Contact, org, pk=pk)

    if request.method == 'POST':
        name = contact.full_name
        contact.delete()
        messages.success(request, f"Contact '{name}' deleted successfully.")
        return redirect('assets:contact_list')

    return render(request, 'assets/contact_confirm_delete.html', {
        'contact': contact,
    })


# SR-13: no CSRF exemption; the rack and closet pages send X-CSRFToken.
@login_required
@org_flag_required({'GET': 'assets_view', 'PATCH': 'assets_edit'}, owner(Asset), json=True)
def asset_api_detail(request, pk):  # Write permission for PATCH is enforced by org_flag_required above.
    """
    GET  /assets/api/assets/<pk>/  — return asset info as JSON
    PATCH /assets/api/assets/<pk>/ — update editable fields
    """
    import json

    org = get_request_organization(request)
    if org:
        asset = get_org_object_or_404(Asset, org, pk=pk)
    else:
        # SR-15: no customer selected - only assets of customers the user
        # holds the permission at, within their reach (besides the decorator).
        from accounts.permission_utils import filter_by_org_perm
        from core.tenancy import accessible_org_ids
        flag = 'assets_edit' if request.method == 'PATCH' else 'assets_view'
        qs = filter_by_org_perm(Asset.objects.all(), request.user, flag)
        reach = accessible_org_ids(request)
        if reach is not None:
            qs = qs.filter(organization_id__in=reach)
        asset = get_object_or_404(qs, pk=pk)

    if request.method == 'GET':
        return JsonResponse({
            'id': asset.id,
            'name': asset.name,
            'asset_type': asset.asset_type,
            'asset_type_display': asset.get_asset_type_display(),
            'hostname': asset.hostname,
            'ip_address': str(asset.ip_address) if asset.ip_address else '',
            'mac_address': asset.mac_address,
            'os_name': asset.os_name,
            'os_version': asset.os_version,
            'cpu': asset.cpu,
            'ram_gb': asset.ram_gb,
            'storage': asset.storage,
            'manufacturer': asset.manufacturer,
            'model': asset.model,
            'serial_number': asset.serial_number,
            'port_count': asset.port_count,
        })

    if request.method == 'PATCH':
        # Require write permission: require_write's rule (117.44: no Django
        # admin-site flag shortcut).
        from core.decorators import passes_require_write
        if not passes_require_write(request):
            return JsonResponse({'success': False, 'error': 'Write permission required'}, status=403)

        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({'success': False, 'error': 'Invalid JSON'}, status=400)

        allowed = ['hostname', 'ip_address', 'mac_address', 'os_name', 'os_version',
                   'cpu', 'ram_gb', 'storage']
        for field in allowed:
            if field in data:
                val = data[field]
                if field == 'ip_address' and val == '':
                    val = None
                if field == 'ram_gb':
                    try:
                        val = int(val) if val else None
                    except (ValueError, TypeError):
                        return JsonResponse({'success': False, 'error': 'ram_gb must be a number'}, status=400)
                setattr(asset, field, val)
        try:
            asset.save()
        except Exception:
            import logging
            logging.getLogger('assets').exception('asset_api_detail save failed pk=%s', pk)
            return JsonResponse({'success': False, 'error': 'Save failed'}, status=500)

        return JsonResponse({'success': True})

    return JsonResponse({'error': 'Method not allowed'}, status=405)


@login_required
def equipment_model_api(request, pk):
    """
    API endpoint to return equipment model data as JSON.
    Used for auto-populating asset forms.
    """
    from django.http import JsonResponse
    from .models import EquipmentModel

    try:
        equipment = EquipmentModel.objects.select_related('vendor').get(pk=pk)

        data = {
            'vendor_name': equipment.vendor.name,
            'model_name': equipment.model_name,
            'is_rackmount': equipment.is_rackmount,
            'rack_units': equipment.rack_units,
            'equipment_type': equipment.equipment_type,
        }

        return JsonResponse(data)
    except EquipmentModel.DoesNotExist:
        return JsonResponse({'error': 'Equipment model not found'}, status=404)


@login_required
def equipment_models_by_vendor_api(request, vendor_id):
    """
    API endpoint to return equipment models for a specific vendor.
    Used for cascading dropdown functionality.
    """
    from django.http import JsonResponse
    from .models import EquipmentModel

    models = EquipmentModel.objects.filter(
        vendor_id=vendor_id,
        is_active=True
    ).values('id', 'model_name', 'equipment_type').order_by('model_name')

    return JsonResponse(list(models), safe=False)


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
    from .models import Vendor
    vendors = Vendor.objects.filter(is_active=True).order_by('name')

    return render(request, 'assets/vendor_list.html', {
        'can_manage_catalog': can_manage_asset_catalog(request.user),
        'vendors': vendors,
    })


@login_required
@_catalog_staff_only
def vendor_detail(request, pk):
    """View vendor details with equipment models."""
    from .models import Vendor, EquipmentModel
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
    from .forms import VendorForm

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
    from .forms import VendorForm
    from .models import Vendor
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
    from .models import EquipmentModel, Vendor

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
    from .models import EquipmentModel, Asset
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
    from .forms import EquipmentModelForm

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
    from .forms import EquipmentModelForm
    from .models import EquipmentModel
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

# ============================================================================
# Network Scan Import
# ============================================================================

@login_required
@require_organization_context
def network_scan_import(request):
    """
    Upload and preview network scan results.
    """
    org = get_request_organization(request)

    return render(request, 'assets/network_scan_import.html', {
        'org': org,
    })


@login_required
def network_scanner_download(request):
    """The nmap scanner script (scripts/network_scanner.py) whose JSON output
    Network Scan Import reads."""
    from pathlib import Path
    from django.conf import settings
    from django.http import FileResponse
    path = Path(settings.BASE_DIR) / 'scripts' / 'network_scanner.py'
    return FileResponse(path.open('rb'), as_attachment=True, filename='network_scanner.py',
                        content_type='text/x-python')


def _scan_org_in_scope(request, org):
    """The selected customer is one this user may reach (customer scope)."""
    from core.tenancy import accessible_org_ids
    if org is None:
        return False
    for perm in ('assets_create', 'assets_edit'):
        reach = accessible_org_ids(request, perm)
        if reach is None or org.pk in reach:
            return True
    return False


def _pending_scan_for(request, org):
    """The pending scan import, only when it was uploaded for `org`."""
    scan_import = request.session.get('pending_scan_import')
    if scan_import and scan_import.get('organization_id') != org.pk:
        return None
    return scan_import


@login_required
@require_organization_context
@org_flag_required(('assets_create', 'assets_edit'), json=True)
def network_scan_upload(request):
    """
    Handle network scan file upload and show preview.

    Needs the same asset permissions as applying the import, in the selected
    customer, and that customer must be within the user's reach: the
    upload is matched against the customer's existing assets.
    """
    import json
    from django.http import JsonResponse

    org = get_request_organization(request)

    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed'}, status=405)

    if not _scan_org_in_scope(request, org):
        return JsonResponse({'error': 'Not found.'}, status=404)

    if 'scan_file' not in request.FILES:
        return JsonResponse({'error': 'No file uploaded'}, status=400)

    scan_file = request.FILES['scan_file']
    max_bytes, max_devices = 5 * 1024 * 1024, 5000
    if scan_file.size > max_bytes:
        return JsonResponse({'error': 'The scan file is larger than 5 MB.'}, status=400)

    try:
        # Parse JSON
        scan_data = json.load(scan_file)

        if not isinstance(scan_data, dict) or not isinstance(scan_data.get('devices'), list):
            return JsonResponse({'error': 'Invalid scan file format'}, status=400)

        devices = [d for d in scan_data['devices'] if isinstance(d, dict)]
        if len(devices) > max_devices:
            return JsonResponse({'error': f'The scan file lists more than {max_devices} devices.'}, status=400)

        # Batch-fetch all org assets once before the matching loop
        org_assets_cache = list(Asset.objects.for_organization(org))

        # Match devices against existing assets
        matched_devices = []
        for device in devices:
            match_info = match_device_to_asset(device, org, assets_cache=org_assets_cache)
            matched_devices.append({
                'device': device,
                'match': match_info,
            })

        # Store in session for confirmation
        request.session['pending_scan_import'] = {
            'organization_id': org.pk,
            'scan_date': scan_data.get('scan_date'),
            'device_count': len(devices),
            'devices': matched_devices,
        }

        return JsonResponse({
            'success': True,
            'redirect': '/assets/network-scan/preview/'
        })

    except json.JSONDecodeError:
        return JsonResponse({'error': 'Invalid JSON file'}, status=400)
    except Exception:
        import logging
        logging.getLogger(__name__).exception('Network scan upload failed')
        return JsonResponse({'error': 'An error occurred processing the file'}, status=500)


@login_required
@require_organization_context
@org_flag_required(('assets_create', 'assets_edit'))
def network_scan_preview(request):
    """
    Preview network scan import before applying.
    """
    org = get_request_organization(request)

    scan_import = _pending_scan_for(request, org)
    if not scan_import:
        messages.error(request, "No pending scan import found.")
        return redirect('assets:network_scan_import')

    # Categorize devices
    new_devices = []
    update_devices = []
    duplicate_devices = []

    for item in scan_import['devices']:
        match = item['match']
        if match['status'] == 'new':
            new_devices.append(item)
        elif match['status'] == 'update':
            update_devices.append(item)
        elif match['status'] == 'duplicate':
            duplicate_devices.append(item)

    return render(request, 'assets/network_scan_preview.html', {
        'org': org,
        'scan_import': scan_import,
        'new_devices': new_devices,
        'update_devices': update_devices,
        'duplicate_devices': duplicate_devices,
    })


@login_required
@require_organization_context
@require_write
@org_flag_required(('assets_create', 'assets_edit'))
def network_scan_apply(request):
    """
    Apply network scan import after user confirmation.
    """
    from django.db import transaction

    org = get_request_organization(request)

    if request.method != 'POST':
        return redirect('assets:network_scan_preview')

    scan_import = _pending_scan_for(request, org)
    if not scan_import:
        messages.error(request, "No pending scan import found.")
        return redirect('assets:network_scan_import')

    # Get user selections
    selected_new = request.POST.getlist('create_new')
    selected_updates = request.POST.getlist('update_existing')

    created_count = 0
    updated_count = 0
    skipped_count = 0

    try:
        with transaction.atomic():
            for item in scan_import['devices']:
                device = item['device']
                match = item['match']

                # Create new asset
                if match['status'] == 'new' and device['mac_address'] in selected_new:
                    create_asset_from_scan(device, org)
                    created_count += 1

                # Update existing asset
                elif match['status'] == 'update' and device['mac_address'] in selected_updates:
                    update_asset_from_scan(device, match['asset'], org)
                    updated_count += 1

                else:
                    skipped_count += 1

        # Clear session
        del request.session['pending_scan_import']

        messages.success(
            request,
            f"Network scan import complete! Created: {created_count}, Updated: {updated_count}, Skipped: {skipped_count}"
        )

        return redirect('assets:asset_list')

    except Exception as e:
        messages.error(request, f"Import failed: {str(e)}")
        return redirect('assets:network_scan_preview')


def match_device_to_asset(device, org, assets_cache=None):
    """
    Match scanned device to existing asset.

    Returns:
        dict with keys: status, asset, match_reason
        status: 'new', 'update', 'duplicate'

    When assets_cache is provided (a pre-fetched list of Asset objects),
    matching is done in Python to avoid per-device DB queries.
    """
    mac = device.get('mac_address', '').upper()
    ip = device.get('ip')

    if assets_cache is not None:
        # Filter in Python using pre-fetched cache
        # Try matching by MAC address (most reliable)
        existing = None
        if mac:
            for a in assets_cache:
                if a.mac_address and a.mac_address.upper() == mac:
                    existing = a
                    break

        if existing:
            return {
                'status': 'update',
                'asset': {
                    'id': existing.id,
                    'name': existing.name,
                    'asset_type': existing.asset_type,
                    'mac_address': existing.mac_address,
                    'ip_address': str(existing.ip_address) if existing.ip_address else None,
                },
                'match_reason': 'MAC address match',
            }

        # Try matching by IP address (less reliable)
        if ip:
            for a in assets_cache:
                if str(a.ip_address) == str(ip):
                    existing = a
                    break

        if existing:
            if mac and existing.mac_address and existing.mac_address.upper() != mac:
                return {
                    'status': 'duplicate',
                    'asset': {
                        'id': existing.id,
                        'name': existing.name,
                        'asset_type': existing.asset_type,
                        'mac_address': existing.mac_address,
                        'ip_address': str(existing.ip_address) if existing.ip_address else None,
                    },
                    'match_reason': 'IP address match but different MAC (possible reassignment)',
                }

            return {
                'status': 'update',
                'asset': {
                    'id': existing.id,
                    'name': existing.name,
                    'asset_type': existing.asset_type,
                    'mac_address': existing.mac_address,
                    'ip_address': str(existing.ip_address) if existing.ip_address else None,
                },
                'match_reason': 'IP address match',
            }

    else:
        # Fallback: use DB queries when no cache provided
        # Try matching by MAC address (most reliable)
        if mac:
            existing = Asset.objects.filter(
                organization=org,
                mac_address__iexact=mac
            ).first()

            if existing:
                return {
                    'status': 'update',
                    'asset': {
                        'id': existing.id,
                        'name': existing.name,
                        'asset_type': existing.asset_type,
                        'mac_address': existing.mac_address,
                        'ip_address': str(existing.ip_address) if existing.ip_address else None,
                    },
                    'match_reason': 'MAC address match',
                }

        # Try matching by IP address (less reliable)
        if ip:
            existing = Asset.objects.filter(
                organization=org,
                ip_address=ip
            ).first()

            if existing:
                if mac and existing.mac_address and existing.mac_address.upper() != mac:
                    return {
                        'status': 'duplicate',
                        'asset': {
                            'id': existing.id,
                            'name': existing.name,
                            'asset_type': existing.asset_type,
                            'mac_address': existing.mac_address,
                            'ip_address': str(existing.ip_address) if existing.ip_address else None,
                        },
                        'match_reason': 'IP address match but different MAC (possible reassignment)',
                    }

                return {
                    'status': 'update',
                    'asset': {
                        'id': existing.id,
                        'name': existing.name,
                        'asset_type': existing.asset_type,
                        'mac_address': existing.mac_address,
                        'ip_address': str(existing.ip_address) if existing.ip_address else None,
                    },
                    'match_reason': 'IP address match',
                }

    # No match - new device
    return {
        'status': 'new',
        'asset': None,
        'match_reason': 'No existing asset found',
    }


def create_asset_from_scan(device, org):
    """Create new asset from scanned device data."""
    # Generate name
    hostname = device.get('hostname') or device['ip'].replace('.', '-')
    name = hostname if hostname else f"Device-{device['ip']}"

    # Create asset
    asset = Asset.objects.create(
        organization=org,
        name=name,
        asset_type=device.get('device_type', 'other'),
        manufacturer=device.get('vendor', ''),
        hostname=device.get('hostname', ''),
        ip_address=device.get('ip'),
        mac_address=device.get('mac_address', '').upper(),
        port_count=len(device.get('ports', [])),
        custom_fields={
            'discovered_os': device.get('os', ''),
            'discovery_date': device.get('last_seen'),
            'open_ports': [f"{p['port']}/{p['protocol']}" for p in device.get('ports', [])],
            'discovery_method': 'network_scan',
        },
        notes=f"Auto-discovered via network scan on {device.get('last_seen', 'unknown date')}\n\n"
              f"OS: {device.get('os', 'Unknown')}\n"
              f"Open ports: {', '.join([str(p['port']) for p in device.get('ports', [])])}"
    )

    return asset


def update_asset_from_scan(device, existing_asset_data, org):
    """Update existing asset with scanned device data."""
    asset = Asset.objects.get(id=existing_asset_data['id'], organization=org)

    # Update fields
    if device.get('ip'):
        asset.ip_address = device['ip']

    if device.get('mac_address'):
        asset.mac_address = device['mac_address'].upper()

    if device.get('hostname') and not asset.hostname:
        asset.hostname = device['hostname']

    if device.get('vendor') and not asset.manufacturer:
        asset.manufacturer = device['vendor']

    # Update port count
    if device.get('ports'):
        asset.port_count = len(device['ports'])

    # Update custom fields
    if not asset.custom_fields:
        asset.custom_fields = {}

    asset.custom_fields['last_scanned'] = device.get('last_seen')
    asset.custom_fields['discovered_os'] = device.get('os', '')
    asset.custom_fields['open_ports'] = [f"{p['port']}/{p['protocol']}" for p in device.get('ports', [])]

    # Append to notes
    asset.notes += f"\n\nUpdated from network scan on {device.get('last_seen', 'unknown date')}\n"
    asset.notes += f"OS: {device.get('os', 'Unknown')}\n"
    asset.notes += f"Open ports: {', '.join([str(p['port']) for p in device.get('ports', [])])}\n"

    asset.save()

    return asset


# ---------------------------------------------------------------------------
# Phase 13 v4 (v3.17.261) — RMA tracking views
# ---------------------------------------------------------------------------

@login_required
def rma_list(request):
    """List RMA returns scoped to the active organization. Supports an
    optional ?status= filter and a ?q= search across rma_number /
    serial_number / vendor name."""
    from .models import RMAReturn
    org = get_request_organization(request)
    qs = RMAReturn.objects.for_organization(org).select_related('vendor', 'asset', 'purchase_order')

    status = (request.GET.get('status') or '').strip()
    if status:
        qs = qs.filter(status=status)

    q = (request.GET.get('q') or '').strip()
    if q:
        from django.db.models import Q
        qs = qs.filter(
            Q(rma_number__icontains=q)
            | Q(serial_number__icontains=q)
            | Q(vendor__name__icontains=q)
            | Q(reason__icontains=q)
        )

    open_count = RMAReturn.objects.for_organization(org).exclude(
        status__in=list(RMAReturn.TERMINAL_STATUSES)
    ).count()

    return render(request, 'assets/rma_list.html', {
        'rmas': qs.order_by('-opened_at')[:200],
        'status_choices': RMAReturn.STATUS_CHOICES,
        'current_status': status,
        'q': q,
        'open_count': open_count,
    })


@login_required
@require_write
@org_flag_required('assets_create')
def rma_create(request):
    """Create a new RMA. Vendor + reason are the only required fields."""
    from .models import RMAReturn, Vendor
    from psa.models import PurchaseOrder
    org = get_request_organization(request)
    if org is None:
        messages.error(request, 'Pick an organization before opening an RMA.')
        return redirect('assets:rma_list')

    if request.method == 'POST':
        vendor_id = request.POST.get('vendor') or ''
        rma_number = (request.POST.get('rma_number') or '').strip()
        serial_number = (request.POST.get('serial_number') or '').strip()
        reason = (request.POST.get('reason') or '').strip()
        notes = (request.POST.get('notes') or '').strip()
        asset_id = request.POST.get('asset') or ''
        po_id = request.POST.get('purchase_order') or ''

        if not reason:
            messages.error(request, 'Reason is required.')
            return redirect('assets:rma_create')

        rma = RMAReturn(organization=org, reason=reason, notes=notes,
                        rma_number=rma_number, serial_number=serial_number)
        if vendor_id:
            try:
                rma.vendor = Vendor.objects.get(pk=vendor_id)
            except Vendor.DoesNotExist:
                pass
        if asset_id:
            rma.asset = Asset.objects.filter(organization=org, pk=asset_id).first()
        if po_id:
            # Only this customer's purchase orders (the form offers no others).
            rma.purchase_order = PurchaseOrder.objects.filter(organization=org, pk=po_id).first()
        rma._serial_actor = request.user  # serial history (assets.serial_lifecycle)
        rma.save()
        messages.success(request, f'Opened RMA {rma.rma_number or rma.pk}.')
        return redirect('assets:rma_detail', pk=rma.pk)

    return render(request, 'assets/rma_form.html', {
        'vendors': Vendor.objects.filter(is_active=True).order_by('name'),
        'assets': Asset.objects.filter(organization=org).order_by('name')[:500],
        'purchase_orders': PurchaseOrder.objects.filter(organization=org).order_by('-issue_date')[:200],
    })


@login_required
def rma_detail(request, pk):
    from .models import RMAReturn
    org = get_request_organization(request)
    rma = get_object_or_404(RMAReturn.objects.for_organization(org)
                            .select_related('vendor', 'asset', 'purchase_order'),
                            pk=pk)
    return render(request, 'assets/rma_detail.html', {'rma': rma})


@login_required
@require_write
@org_flag_required('assets_edit', owner('assets.RMAReturn'))
def rma_transition(request, pk):
    """POST-only — transition RMA status. The form passes ?status=NEW
    plus optional fields specific to terminal states (replacement_serial,
    refund_amount)."""
    from .models import RMAReturn
    if request.method != 'POST':
        return redirect('assets:rma_detail', pk=pk)
    org = get_request_organization(request)
    rma = get_object_or_404(RMAReturn.objects.for_organization(org), pk=pk)
    new_status = (request.POST.get('status') or '').strip()
    try:
        rma.transition(new_status)
    except ValueError as e:
        messages.error(request, str(e))
        return redirect('assets:rma_detail', pk=pk)
    if new_status == 'replaced':
        rma.replacement_serial = (request.POST.get('replacement_serial') or '').strip()
    elif new_status == 'refunded':
        try:
            rma.refund_amount = request.POST.get('refund_amount') or None
        except (TypeError, ValueError):
            rma.refund_amount = None
    rma._serial_actor = request.user  # serial history (assets.serial_lifecycle)
    rma.save()
    messages.success(request, f'RMA marked {rma.get_status_display()}.')
    return redirect('assets:rma_detail', pk=pk)


# ---------------------------------------------------------------------------
# Phase 13 — serial lifecycle: search by serial, record a lifecycle event
# ---------------------------------------------------------------------------

@login_required
def serial_search(request):
    """Serial history search. Scoped to the active customer (and its
    sites); staff in global view search every customer."""
    from .models import SerialEvent, RMAReturn
    from . import serial_lifecycle
    org = get_request_organization(request)
    in_global_view = not org and is_cross_tenant_user(request)
    if in_global_view:
        events, assets, rmas = SerialEvent.objects.all(), Asset.objects.all(), RMAReturn.objects.all()
    else:
        events = SerialEvent.objects.for_organization(org)
        assets = Asset.objects.for_organization(org)
        rmas = RMAReturn.objects.for_organization(org)

    q = (request.GET.get('q') or '').strip()
    key = serial_lifecycle.normalize(q)
    groups = []
    if key:
        found = (serial_lifecycle.search(events, q)
                 .select_related('organization', 'asset', 'rma', 'purchase_order', 'actor')
                 .order_by('serial_key', 'organization__name', 'occurred_at', 'id')[:500])
        by_serial = {}
        for ev in found:
            by_serial.setdefault((ev.serial_key, ev.organization_id), {'events': [], 'assets': [], 'rmas': [],
                                                                        'organization': ev.organization,
                                                                        'serial': ev.serial_number})
            by_serial[(ev.serial_key, ev.organization_id)]['events'].append(ev)
        # Assets and RMAs whose serial matches, including units recorded
        # before serial tracking existed (they have no events yet).
        for a in assets.filter(serial_number__icontains=key).select_related('organization')[:500]:
            k = serial_lifecycle.normalize(a.serial_number)
            if key in k:
                g = by_serial.setdefault((k, a.organization_id), {
                    'events': [], 'assets': [], 'rmas': [], 'organization': a.organization,
                    'serial': a.serial_number})
                g['assets'].append(a)
        for r in rmas.filter(serial_number__icontains=key).select_related('vendor')[:500]:
            k = serial_lifecycle.normalize(r.serial_number)
            if (k, r.organization_id) in by_serial:
                by_serial[(k, r.organization_id)]['rmas'].append(r)
        groups = sorted(by_serial.values(), key=lambda g: (g['serial'].upper(), str(g['organization'])))
        for g in groups:
            g['last'] = g['events'][-1] if g['events'] else None
    return render(request, 'assets/serial_search.html', {
        'q': q, 'groups': groups[:200], 'in_global_view': in_global_view,
    })


@login_required
@require_write
@org_flag_required('assets_edit', owner(Asset))
def asset_serial_event_add(request, pk):
    """POST: record a manual lifecycle event (returned / retired / disposed /
    note) for the asset's current serial."""
    import datetime as _dt
    from django.utils import timezone as _tz
    from django.utils.dateparse import parse_date
    from .models import SerialEvent
    from . import serial_lifecycle
    if request.method != 'POST':
        return redirect('assets:asset_detail', pk=pk)
    org = get_request_organization(request)
    if org is None and (request.user.is_superuser or getattr(request, 'is_staff_user', False)):
        asset = get_object_or_404(Asset, pk=pk)
    else:
        asset = get_org_object_or_404(Asset, org, pk=pk)
    back = reverse('assets:asset_detail', args=[asset.pk]) + '#serial-history'
    event_type = (request.POST.get('event_type') or '').strip()
    if event_type not in SerialEvent.MANUAL_EVENTS:
        messages.error(request, 'Pick returned, retired, disposed or note.')
        return redirect(back)
    if not serial_lifecycle.normalize(asset.serial_number):
        messages.error(request, 'This asset has no serial number to record history for.')
        return redirect(back)
    notes = (request.POST.get('notes') or '').strip()[:2000]
    if event_type == 'note' and not notes:
        messages.error(request, 'A note needs some text.')
        return redirect(back)
    when = None
    raw_day = (request.POST.get('occurred_on') or '').strip()
    if raw_day:
        try:
            day = parse_date(raw_day)
        except ValueError:
            day = None
        if day is None:
            messages.error(request, 'The date is not valid.')
            return redirect(back)
        if day > _tz.localdate():
            messages.error(request, 'The date cannot be in the future.')
            return redirect(back)
        when = _tz.make_aware(_dt.datetime.combine(day, _dt.time(12, 0)))
    ev = serial_lifecycle.record(asset.organization, asset.serial_number, event_type, asset=asset,
                                 actor=request.user, notes=notes, when=when)
    try:
        from audit.models import AuditLog
        AuditLog.log(user=request.user, action='update', organization=asset.organization,
                     object_type='asset', object_id=asset.pk, object_repr=asset.name,
                     description=f'Serial {asset.serial_number}: {ev.get_event_type_display()}',
                     path=request.path)
    except Exception:  # noqa: BLE001 - the audit row must not block the record
        pass
    messages.success(request, f'Recorded "{ev.get_event_type_display()}" for serial {asset.serial_number}.')
    return redirect(back)
