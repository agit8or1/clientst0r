"""
Views for locations app - Multi-location management with AI floor plan generation
"""
from core.error_responses import public_error
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_http_methods
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import ProtectedError, RestrictedError
from django.utils import timezone

from . import dashboard_map
from .models import Location, LocationFloorPlan
from .forms import LocationForm, SendNavigationLinkForm
from .lookups import google_maps_key, lookup_error
from .services import (
    get_geocoding_service,
    get_property_service,
    get_imagery_service,
    AIFloorPlanGenerator
)
from docs.models import Diagram, DiagramVersion
from core.middleware import get_request_organization
from core.decorators import require_write
from core.delete_refusals import explain
import logging
from core.tenancy import is_cross_tenant_user

logger = logging.getLogger('locations')


def _in_reach(request, qs):
    """Locations owned by a client this request may touch
    (core.tenancy.accessible_org_ids): every client for superusers and
    unscoped MSP staff, the client scope for a scoped technician. Used by
    the Global View branches, which looked locations up across every
    client."""
    from core.tenancy import accessible_org_ids
    reach = accessible_org_ids(request)
    return qs if reach is None else qs.filter(organization_id__in=reach)


def _org_locations(org):
    """Locations of the selected customer: owned by it or shared with it.

    With no customer selected (and no Global View) this is empty: filtering
    on organization=None would match shared locations and every location
    with no associated customers."""
    from django.db.models import Q
    if org is None:
        return Location.objects.none()
    return Location.objects.filter(Q(organization=org) | Q(associated_organizations=org))


def _require_location_perm(request, organization, *flags):
    """Role flags are checked in the customer that owns the location (not
    the selected one): an associated customer on a shared location, a
    Read-Only member, or a technician whose role lacks the flag gets 403.
    There are no locations_* flags; locations follow the assets_* flags."""
    from django.core.exceptions import PermissionDenied
    from accounts.permission_utils import has_perm_for_org
    for flag in flags:
        if not has_perm_for_org(request.user, organization, flag):
            raise PermissionDenied(f'Your role does not allow this here ({flag}).')


def _global_site_org_ids(request, location):
    """The site's owner and associated customers within the user's reach (Global View)."""
    from core.tenancy import accessible_org_ids
    org_ids = [location.organization_id]
    org_ids += [i for i in location.associated_organizations.values_list('id', flat=True)
                if i != location.organization_id]
    reach = accessible_org_ids(request)
    if reach is not None:
        org_ids = [i for i in org_ids if i in reach]
    return org_ids


def _site_org_ids(request, location, org, in_global_view, allowed):
    """Customers whose records at `location` the page may list: the selected
    customer, or in Global View the owner and associated customers within
    reach; only those in `allowed` (orgs_with_perm of the list's permission,
    None = every customer)."""
    if in_global_view:
        org_ids = _global_site_org_ids(request, location)
    else:
        org_ids = [org.pk] if org else []
    if allowed is not None:
        org_ids = [i for i in org_ids if i in allowed]
    return [i for i in org_ids if i]


# Website monitors listed on a site's page at most.
SITE_MONITOR_LIMIT = 50


def _location_monitors(request, location, org, in_global_view):
    """152.31: (website monitors linked to the site, truncated), only of the
    customers whose role grants monitoring_view (the /monitoring/ rule)."""
    from accounts.permission_utils import orgs_with_perm
    from monitoring.models import WebsiteMonitor
    org_ids = _site_org_ids(request, location, org, in_global_view,
                            orgs_with_perm(request.user, 'monitoring_view'))
    if not org_ids:
        return [], False
    rows = list(WebsiteMonitor.objects.filter(site=location, organization_id__in=org_ids)
                .select_related('organization').order_by('name')[:SITE_MONITOR_LIMIT + 1])
    return rows[:SITE_MONITOR_LIMIT], len(rows) > SITE_MONITOR_LIMIT


def _location_assets(request, location, org, in_global_view):
    """(assets, truncated) for the location page (116.32), each asset with
    `.site_reason`. Reuses customer360.sites.site_assets so the location page
    and the Customer 360 site sheet agree on which assets are at a site."""
    from accounts.permission_utils import orgs_with_perm
    from customer360.sites import ASSET_LIMIT, site_assets

    org_ids = _site_org_ids(request, location, org, in_global_view,
                            orgs_with_perm(request.user, 'assets_view'))
    if not org_ids:
        return [], False
    from core.models import Organization
    orgs = {o.pk: o for o in Organization.objects.filter(pk__in=org_ids)} if in_global_view else {org.pk: org}
    assets, truncated = [], False
    for oid in org_ids:
        if oid not in orgs:
            continue
        rows, more = site_assets(orgs[oid], location)
        assets.extend(rows)
        truncated = truncated or more
    if len(assets) > ASSET_LIMIT:
        assets, truncated = assets[:ASSET_LIMIT], True
    return assets, truncated


@login_required
def location_list(request):
    """List all locations for current organization."""
    organization = request.current_organization

    # Build query - allow superusers/staff to see all locations in global view
    if organization:
        locations = Location.objects.filter(organization=organization).select_related('organization')
    elif request.user.is_superuser or request.is_staff_user:
        locations = _in_reach(request, Location.objects.all()).select_related('organization')
    else:
        # Regular users must have an organization context
        locations = Location.objects.filter(organization=organization).select_related('organization')

    # Filtering
    status_filter = request.GET.get('status')
    if status_filter:
        locations = locations.filter(status=status_filter)

    location_type = request.GET.get('type')
    if location_type:
        locations = locations.filter(location_type=location_type)

    # 152.6: the dashboard map links here for sites it cannot draw.
    coords_filter = request.GET.get('coords') == 'missing'
    if coords_filter:
        from django.db.models import Q
        locations = locations.filter(Q(latitude__isnull=True) | Q(longitude__isnull=True))

    # Search
    search_query = request.GET.get('q')
    if search_query:
        locations = locations.filter(name__icontains=search_query)

    # Pagination
    paginator = Paginator(locations, 25)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    context = {
        'page_obj': page_obj,
        'total_count': paginator.count,
        'status_filter': status_filter,
        'location_type': location_type,
        'search_query': search_query,
        'coords_filter': coords_filter,
    }

    return render(request, 'locations/location_list.html', context)


@login_required
def location_detail(request, location_id):
    """Display location details with map, satellite imagery, and floor plans."""

    org = get_request_organization(request)

    in_global_view = not org and is_cross_tenant_user(request)

    if in_global_view:
        # Global view: can access any location
        location = get_object_or_404(_in_reach(request, Location.objects.all()), id=location_id)
    else:
        # Regular view: only locations from current org or shared locations
        location = get_object_or_404(
            _org_locations(org),
            id=location_id
        )

    # Get floor plans for this location
    floor_plans = location.floor_plans.all()
    # A shared location carries every customer's circuits; show the
    # selected customer's own.
    wan_connections = location.wan_connections.all()
    if not in_global_view:
        wan_connections = wan_connections.filter(organization=org)

    # 116.32: assets have no location column; read them the way the
    # Customer 360 site sheet does (hardware placed at the site, devices
    # mounted in its racks, asset <-> location relationships), one customer
    # at a time. A shared location lists only the selected customer's
    # assets; global view lists the owner's and the associated customers'
    # within reach. Only customers whose role grants assets_view (the
    # /assets/ rule) are read.
    assets, assets_truncated = _location_assets(request, location, org, in_global_view)
    monitors, monitors_truncated = _location_monitors(request, location, org, in_global_view)

    # Get property appraiser info for this location
    property_appraiser = location.get_property_appraiser_info()

    maps_key = google_maps_key()
    context = {
        'location': location,
        'floor_plans': floor_plans,
        'wan_connections': wan_connections,
        'assets': assets,
        'assets_truncated': assets_truncated,
        'website_monitors': monitors,
        'website_monitors_truncated': monitors_truncated,
        'google_maps_api_key': maps_key,
        'property_appraiser': property_appraiser,
        'current_organization': org,
        'in_global_view': in_global_view,
    }

    response = render(request, 'locations/location_detail.html', context)
    if maps_key:
        response.csp_frame_src_extra = ['https://www.google.com']  # the Google Maps embed (59.25)
    return response


@login_required
def location_create(request):
    """Create new location with optional AI-assisted setup."""
    organization = request.current_organization

    # #116: Allow creating a location for a specific org via query param
    # (e.g. "Add Location" button on org detail page)
    org_id_param = request.GET.get('organization_id')
    if org_id_param and org_id_param.isdigit():
        from core.models import Organization as OrgModel
        try:
            candidate = OrgModel.objects.get(id=org_id_param, is_active=True)
            # Verify access: superuser, staff, or has membership
            from accounts.models import Membership
            has_access = (
                request.user.is_superuser
                or request.is_staff_user
                or Membership.objects.filter(user=request.user, organization=candidate, is_active=True).exists()
            )
            if has_access:
                organization = candidate
        except OrgModel.DoesNotExist:
            pass

    # Require organization context for creating locations
    if not organization:
        messages.error(request, 'Organization context required to create locations.')
        return redirect('accounts:organization_list')

    _require_location_perm(request, organization, 'assets_create')

    if request.method == 'POST':
        form = LocationForm(request.POST, request.FILES, organization=organization, user=request.user)

        if form.is_valid():
            location = form.save(commit=False)
            location.organization = organization

            # Auto-geocode if requested
            if form.cleaned_data.get('auto_geocode'):
                geocoding = get_geocoding_service()
                geo_data = geocoding.geocode_address(location.full_address)

                if geo_data:
                    location.latitude = geo_data['latitude']
                    location.longitude = geo_data['longitude']
                    location.google_place_id = geo_data.get('place_id', '')

                    messages.success(request, f"Address geocoded successfully")
                else:
                    messages.warning(request, "Could not geocode address automatically")

            # Fetch property data if requested
            if form.cleaned_data.get('fetch_property_data'):
                property_service = get_property_service()
                property_data = property_service.get_property_data(location.full_address)

                if property_data:
                    location.property_id = property_data.get('parcel_id', '')
                    location.building_sqft = property_data.get('building_area')
                    location.year_built = property_data.get('year_built')
                    location.property_type = property_data.get('property_type', '')
                    location.external_data = property_data

                    messages.success(request, "Property data fetched successfully")
                else:
                    messages.warning(request, "Could not fetch property data")

            location.save()

            # Fetch satellite imagery if requested
            if form.cleaned_data.get('fetch_satellite_image') and location.has_coordinates:
                try:
                    imagery_service = get_imagery_service()
                    image_data, content_type = imagery_service.fetch_satellite_image(
                        float(location.latitude),
                        float(location.longitude),
                        zoom=18,
                        width=1200,
                        height=900
                    )

                    if image_data:
                        from django.core.files.base import ContentFile
                        location.satellite_image.save(
                            f'satellite_{location.id}.png',
                            ContentFile(image_data),
                            save=True
                        )
                        messages.success(request, "Satellite image fetched successfully")

                except Exception as e:
                    logger.error(f"Satellite image fetch failed: {e}")
                    messages.warning(request, "Could not fetch satellite imagery")

            messages.success(request, f"Location '{location.name}' created successfully")
            return redirect('locations:location_detail', location_id=location.id)
    else:
        form = LocationForm(organization=organization, user=request.user)

    context = {
        'form': form,
        'is_create': True,
    }

    return render(request, 'locations/location_form.html', context)


@login_required
def location_edit(request, location_id):
    """Edit existing location."""

    org = get_request_organization(request)

    in_global_view = not org and is_cross_tenant_user(request)

    if in_global_view:
        # Global view: can edit any location
        location = get_object_or_404(_in_reach(request, Location.objects.all()), id=location_id)
        effective_org = location.organization
    else:
        # Regular view: only locations from current org or shared locations
        location = get_object_or_404(
            _org_locations(org),
            id=location_id
        )
        effective_org = org

    _require_location_perm(request, location.organization, 'assets_edit')

    if request.method == 'POST':
        form = LocationForm(
            request.POST,
            request.FILES,
            instance=location,
            organization=effective_org,
            user=request.user,
        )

        if form.is_valid():
            location = form.save()
            messages.success(request, f"Location '{location.name}' updated successfully")
            return redirect('locations:location_detail', location_id=location.id)
    else:
        form = LocationForm(instance=location, organization=effective_org, user=request.user)

    context = {
        'form': form,
        'location': location,
        'is_create': False,
        'current_organization': org,
        'in_global_view': in_global_view,
    }

    return render(request, 'locations/location_form.html', context)


@login_required
def location_delete(request, location_id):
    """Delete location."""

    org = get_request_organization(request)

    in_global_view = not org and is_cross_tenant_user(request)

    if in_global_view:
        # Global view: can delete any location
        location = get_object_or_404(_in_reach(request, Location.objects.all()), id=location_id)
    else:
        # Regular view: only locations from current org (not shared locations)
        location = get_object_or_404(
            Location,
            id=location_id,
            organization=org
        )

    _require_location_perm(request, location.organization, 'assets_delete')

    if request.method == 'POST':
        location_name = location.name
        try:
            with transaction.atomic():
                location.delete()
        except (ProtectedError, RestrictedError) as exc:
            messages.error(request, explain(exc, request.user, f"Location '{location_name}'",
                                            'Edit the location and set its status to Closed instead.'))
            return redirect('locations:location_detail', location_id=location.id)
        messages.success(request, f"Location '{location_name}' deleted successfully")
        return redirect('locations:location_list')

    context = {
        'location': location,
        'current_organization': org,
        'in_global_view': in_global_view,
    }
    return render(request, 'locations/location_confirm_delete.html', context)


def _floor_plan_diagram_org(request, location, selected_org):
    """The customer an AI-generated floor plan diagram is filed under.

    The location's owner, the same customer whose role flags
    _require_location_perm checks. A shared location has no owner; there the
    customer selected in the session is used (the location is shared with it,
    _org_locations guarantees that) once the user holds the same flags there.
    In Global View a shared location has no customer to file under: None."""
    if location.organization_id:
        return location.organization
    if selected_org is None:
        return None
    _require_location_perm(request, selected_org, 'assets_edit', 'docs_edit')
    return selected_org


def _save_floor_plan_diagram(request, location, organization, floor_plan, floor_name, xml_content):
    """Create or refresh the docs diagram for a generated floor plan, filed
    under `organization`.

    The floor plan's own diagram is reused when it belongs to the same
    customer; the replaced drawing is kept as a DiagramVersion first (the
    editor's convention: version N holds the content of version N before it
    was replaced). Otherwise a new diagram is created with a slug that is free
    in that customer, so an unrelated diagram with the same name is never
    overwritten."""
    from django.utils.text import slugify

    title = f"{location.name} - {floor_name}"
    note = f"AI-generated floor plan for {location.name}"
    diagram = floor_plan.diagram
    if diagram is not None and diagram.organization_id == organization.pk:
        if diagram.diagram_xml and not diagram.versions.filter(version_number=diagram.version_number).exists():
            DiagramVersion.objects.create(
                diagram=diagram,
                version_number=diagram.version_number,
                diagram_xml=diagram.diagram_xml,
                change_notes=f"Replaced by an AI-generated floor plan for {location.name}",
                created_by=request.user,
            )
            diagram.version_number += 1
        diagram.title = title
        diagram.diagram_xml = xml_content
        diagram.last_modified_by = request.user
        diagram.save()
        return diagram

    base = slugify(f"{location.name}-{floor_name}")[:240] or f"floor-plan-{location.pk}"
    slug, n = base, 2
    while Diagram.objects.filter(organization=organization, slug=slug).exists():
        slug, n = f"{base}-{n}", n + 1
    return Diagram.objects.create(
        organization=organization,
        slug=slug,
        title=title,
        description=note,
        diagram_type='floorplan',
        diagram_xml=xml_content,
        created_by=request.user,
        last_modified_by=request.user,
    )


@login_required
def generate_floor_plan(request, location_id):
    """
    Generate AI floor plan for a location.

    Shows form to configure generation parameters, then creates floor plan.
    """

    org = get_request_organization(request)

    in_global_view = not org and is_cross_tenant_user(request)

    if in_global_view:
        # Global view: can access any location
        location = get_object_or_404(_in_reach(request, Location.objects.all()), id=location_id)
    else:
        # Regular view: only locations from current org or shared locations
        location = get_object_or_404(
            _org_locations(org),
            id=location_id
        )

    if request.method == 'POST':
        # A generated plan writes the location and a docs diagram.
        _require_location_perm(request, location.organization, 'assets_edit', 'docs_edit')
        diagram_org = _floor_plan_diagram_org(request, location, org)
        if diagram_org is None:
            messages.error(request, 'This location is shared and has no owning customer. Select the customer '
                                    'the floor plan diagram is for, then generate it from that customer.')
            return redirect('locations:location_detail', location_id=location.id)
        # The master switch first — generation used to start on the API key
        # alone, so turning AI off in Settings did not turn this off.
        from core.ai_gate import AI_DISABLED_MESSAGE, ai_features_enabled
        if not ai_features_enabled():
            messages.error(request, AI_DISABLED_MESSAGE)
            return redirect('locations:location_detail', location_id=location.id)

        # Any configured provider will do, not Anthropic specifically — this
        # checked `ANTHROPIC_API_KEY` directly, so an install running Ollama
        # was told to add an Anthropic key for a feature that no longer needs
        # one.
        from docs.services.llm_providers import is_llm_configured

        has_llm, provider_label = is_llm_configured()
        if not has_llm:
            messages.error(
                request,
                f"No LLM provider is configured. Set up {provider_label} in "
                f"Settings → AI to use floor plan generation."
            )
            return redirect('locations:location_detail', location_id=location.id)

        # The customer's AI policy (excluded, local models only) applies here too.
        from core import ai_config
        from docs.services.ai_guard import AIRequestRefused, policy_refusal
        refusal = policy_refusal(diagram_org, (ai_config.get('LLM_PROVIDER') or '').lower())
        if refusal:
            messages.error(request, refusal)
            return redirect('locations:location_detail', location_id=location.id)

        # Get generation parameters
        try:
            floor_number_raw = request.POST.get('floor_number', 1)
            floor_number = int(floor_number_raw[0] if isinstance(floor_number_raw, list) else floor_number_raw)
        except (ValueError, TypeError):
            floor_number = 1

        floor_name = request.POST.get('floor_name', 'Ground Floor')
        if isinstance(floor_name, list):
            floor_name = floor_name[0]

        try:
            num_employees_raw = request.POST.get('num_employees', 20)
            num_employees = int(num_employees_raw[0] if isinstance(num_employees_raw, list) else num_employees_raw)
        except (ValueError, TypeError):
            num_employees = 20

        departments = request.POST.getlist('departments')
        include_network = request.POST.get('include_network') == 'on'
        include_security = request.POST.get('include_security') == 'on'

        # Get dimensions
        try:
            width_feet_raw = request.POST.get('width_feet', 100)
            width_feet = float(width_feet_raw[0] if isinstance(width_feet_raw, list) else width_feet_raw)
        except (ValueError, TypeError):
            width_feet = 100.0

        try:
            length_feet_raw = request.POST.get('length_feet', 80)
            length_feet = float(length_feet_raw[0] if isinstance(length_feet_raw, list) else length_feet_raw)
        except (ValueError, TypeError):
            length_feet = 80.0

        try:
            logger.info(f"Starting floor plan generation for location {location.id} ({location.name})")
            logger.info(f"Parameters: {width_feet}x{length_feet} ft, {num_employees} employees, departments: {departments}")

            # Outside the transaction: the audit entry and the counted tokens of the
            # request stay when saving the plan fails.
            # Generate floor plan using AI
            logger.debug("Initializing AIFloorPlanGenerator")
            generator = AIFloorPlanGenerator(organization=diagram_org, user=request.user)

            logger.debug("Calling generator.generate_floor_plan()")
            builder, metadata = generator.generate_floor_plan(
                building_name=location.name,
                width_feet=width_feet,
                length_feet=length_feet,
                num_employees=num_employees,
                departments=departments,
                include_network=include_network,
                include_security=include_security,
                additional_requirements=request.POST.get('additional_requirements', '')
            )
            logger.debug("Floor plan generated successfully by AI")

            with transaction.atomic():
                xml_content = builder.to_xml_string()

                # Ensure dimensions are numeric (final safety check)
                try:
                    width_feet = float(width_feet)
                    length_feet = float(length_feet)
                    total_sqft = int(width_feet * length_feet)
                except (ValueError, TypeError) as e:
                    logger.error(f"Type conversion error: width={width_feet}, length={length_feet}, error={e}")
                    raise Exception(f"Invalid dimensions: width={width_feet}, length={length_feet}")

                # Create or update floor plan record. A floor plan belongs to
                # its location (and so to the location's customer); it has no
                # organization field of its own.
                floor_plan, created = LocationFloorPlan.objects.update_or_create(
                    location=location,
                    floor_number=floor_number,
                    defaults={
                        'floor_name': floor_name,
                        'width_feet': width_feet,
                        'length_feet': length_feet,
                        'total_sqft': total_sqft,
                        'diagram_xml': xml_content,
                        'source': 'ai_estimate',
                        'ai_analysis': metadata,
                        'include_network': include_network,
                        'template_used': 'office',
                    }
                )

                diagram = _save_floor_plan_diagram(
                    request, location, diagram_org, floor_plan, floor_name, xml_content)

                # Link diagram to floor plan
                floor_plan.diagram = diagram
                floor_plan.save()

                # Update location generation status
                location.floorplan_generated = True
                location.floorplan_generated_at = timezone.now()
                location.floorplan_generation_status = 'completed'
                location.save()

                messages.success(
                    request,
                    f"Floor plan generated successfully for {floor_name}! "
                    f"Created {len(metadata.get('ai_design', {}).get('rooms', []))} rooms."
                )

                # The diagram page resolves the slug in the selected customer
                # (or across all in Global View); from an associated customer
                # of a shared location the diagram lives under the owner.
                if in_global_view or (org is not None and diagram.organization_id == org.pk):
                    return redirect('docs:diagram_detail', slug=diagram.slug)
                return redirect('locations:location_detail', location_id=location.id)

        except AIRequestRefused as e:
            messages.error(request, str(e))
            return redirect('locations:location_detail', location_id=location.id)

        except Exception as e:
            logger.error(f"Floor plan generation failed: {e}", exc_info=True)
            location.floorplan_generation_status = 'failed'
            location.floorplan_error = str(e)
            location.save()

            # Check if it's an API key issue
            if 'api key' in str(e).lower() or 'anthropic' in str(e).lower():
                messages.error(
                    request,
                    f"Floor plan generation failed: {e}. "
                    f"Please check your Anthropic API key in Settings → AI & LLM."
                )
            else:
                messages.error(request, f"Floor plan generation failed: {e}")

            return redirect('locations:location_detail', location_id=location.id)

    else:
        # Show generation form
        # Try to get dimensions from property data
        width_feet = 100
        length_feet = 80
        num_employees = 20

        if location.building_sqft:
            # Estimate dimensions
            property_service = get_property_service()
            dimensions = property_service.get_building_dimensions({
                'building_area': location.building_sqft,
                'property_type': location.property_type,
                'floors': location.floors_count or 1
            })
            if dimensions:
                width_feet = dimensions['width_feet']
                length_feet = dimensions['length_feet']

            # Estimate employees
            num_employees = property_service.estimate_employee_capacity(
                building_area=location.building_sqft / (location.floors_count or 1),
                property_type=location.location_type
            )

        context = {
            'location': location,
            'suggested_width': width_feet,
            'suggested_length': length_feet,
            'suggested_employees': num_employees,
        }

        return render(request, 'locations/generate_floor_plan.html', context)


@login_required
@require_http_methods(["POST"])
def refresh_geocoding(request, location_id):
    """Re-geocode location address (AJAX)."""

    org = get_request_organization(request)

    in_global_view = not org and is_cross_tenant_user(request)

    if in_global_view:
        location = get_object_or_404(_in_reach(request, Location.objects.all()), id=location_id)
    else:
        location = get_object_or_404(
            _org_locations(org),
            id=location_id
        )

    _require_location_perm(request, location.organization, 'assets_edit')

    try:
        geocoding = get_geocoding_service()
        geo_data = geocoding.geocode_address(location.full_address)

        if geo_data:
            location.latitude = geo_data['latitude']
            location.longitude = geo_data['longitude']
            location.google_place_id = geo_data.get('place_id', '')
            location.save()

            return JsonResponse({
                'success': True,
                'latitude': float(location.latitude),
                'longitude': float(location.longitude),
                'formatted_address': geo_data['formatted_address']
            })
        else:
            return JsonResponse({
                'success': False,
                'error': lookup_error('Could not geocode address')
            }, status=400)

    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': public_error(e, 'Geocoding refresh failed', log=logger)
        }, status=500)


@login_required
@require_http_methods(["POST"])
def refresh_property_data(request, location_id):
    """Re-fetch property data (AJAX)."""

    org = get_request_organization(request)
    in_global_view = not org and is_cross_tenant_user(request)

    if in_global_view:
        location = get_object_or_404(_in_reach(request, Location.objects.all()), id=location_id)
    else:
        location = get_object_or_404(
            _org_locations(org),
            id=location_id
        )

    _require_location_perm(request, location.organization, 'assets_edit')

    try:
        property_service = get_property_service()
        property_data = property_service.get_property_data(location.full_address)

        if property_data:
            location.property_id = property_data.get('parcel_id', '')
            location.building_sqft = property_data.get('building_area')
            location.year_built = property_data.get('year_built')
            location.property_type = property_data.get('property_type', '')
            location.external_data = property_data
            location.save()

            return JsonResponse({
                'success': True,
                'property_data': property_data
            })
        else:
            return JsonResponse({
                'success': False,
                'error': lookup_error('Could not fetch property data')
            }, status=400)

    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': public_error(e, 'Property data refresh failed', log=logger)
        }, status=500)


def _optional_int(value):
    """int() for AI-extracted numbers like 5000, "5,000" or "5000 sqft"; None if unusable."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return int(value)
        except (ValueError, OverflowError):  # NaN / Infinity, which json.loads accepts
            return None
    digits = ''.join(c for c in str(value).split('.')[0] if c.isdigit())
    return int(digits) if digits else None


def _posted_url(request):
    """(url, '') from a JSON body, or ('', what is wrong with it)."""
    import json
    try:
        body = json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        return '', 'Invalid request body'
    url = body.get('url', '') if isinstance(body, dict) else ''
    if not isinstance(url, str) or not url.strip():
        return '', 'URL is required'
    return url, ''


@login_required
@require_write
@require_http_methods(["POST"])
def import_property_from_url(request, location_id):
    """Import property data from URL using AI (AJAX).

    The URL is user-supplied and fetched server-side, so it goes through
    core.safe_http (public addresses on 80/443 only, redirects re-checked,
    size and time capped). Errors returned to the browser are generic;
    detail goes to the log.
    """
    from core.safe_http import FetchError, UnsafeURLError, validate_public_url
    from locations.services.property_url_importer import PropertyImportError, get_property_url_importer

    # OPTIONAL AI: the master switch (117.21; this endpoint never consulted it).
    from core.ai_gate import AI_DISABLED_MESSAGE, ai_features_enabled
    if not ai_features_enabled():
        return JsonResponse({'success': False, 'error': AI_DISABLED_MESSAGE}, status=400)

    org = get_request_organization(request)
    in_global_view = not org and is_cross_tenant_user(request)

    if in_global_view:
        location = get_object_or_404(_in_reach(request, Location.objects.all()), id=location_id)
    else:
        location = get_object_or_404(
            _org_locations(org).distinct(),
            id=location_id
        )

    _require_location_perm(request, location.organization, 'assets_edit')

    # The importer always uses Anthropic, a cloud provider.
    from docs.services.ai_guard import AIRequestRefused, policy_refusal
    refusal = policy_refusal(location.organization, 'anthropic')
    if refusal:
        return JsonResponse({'success': False, 'error': refusal}, status=403)

    url, problem = _posted_url(request)
    if problem:
        return JsonResponse({'success': False, 'error': problem}, status=400)

    try:
        url = validate_public_url(url)
        importer = get_property_url_importer(location.organization, request.user)
        property_data = importer.import_from_url(url)
    except UnsafeURLError as e:
        logger.warning("Property URL import refused for location %s: %s", location.id, e)
        return JsonResponse({
            'success': False,
            'error': 'That URL is not allowed. Use a public http:// or https:// address.'
        }, status=400)
    except FetchError as e:
        logger.warning("Property URL import fetch failed for location %s: %s", location.id, e)
        return JsonResponse({
            'success': False,
            'error': 'Could not retrieve that page. Check the URL and try again.'
        }, status=502)
    except AIRequestRefused as e:
        return JsonResponse({'success': False, 'error': str(e)}, status=429)
    except PropertyImportError as e:
        logger.error("Property URL import extraction failed for location %s: %s", location.id, e)
        return JsonResponse({
            'success': False,
            'error': 'Could not extract property data from that page.'
        }, status=502)
    except Exception:
        logger.exception("Property URL import failed for location %s", location.id)
        return JsonResponse({
            'success': False,
            'error': 'Import failed. Please try again later.'
        }, status=500)

    # Update location with extracted data
    updates_made = []

    building_sqft = _optional_int(property_data.get('building_sqft'))
    if building_sqft:
        location.building_sqft = building_sqft
        updates_made.append(f"Building: {building_sqft} sqft")

    year_built = _optional_int(property_data.get('year_built'))
    if year_built:
        location.year_built = year_built
        updates_made.append(f"Year Built: {year_built}")

    if property_data.get('property_type'):
        location.property_type = str(property_data['property_type'])
        updates_made.append(f"Type: {property_data['property_type']}")

    if property_data.get('property_id'):
        location.property_id = str(property_data['property_id'])
        updates_made.append(f"Parcel ID: {property_data['property_id']}")

    floors_count = _optional_int(property_data.get('floors_count'))
    if floors_count:
        location.floors_count = floors_count
        updates_made.append(f"Floors: {floors_count}")

    # Store full data in external_data
    if not location.external_data:
        location.external_data = {}
    location.external_data['url_import'] = property_data

    try:
        location.save()
    except Exception:
        logger.exception("Saving imported property data failed for location %s", location.id)
        return JsonResponse({
            'success': False,
            'error': 'Import failed. Please try again later.'
        }, status=500)

    logger.info(f"Successfully imported property data from URL for location {location.id}: {', '.join(updates_made)}")

    return JsonResponse({
        'success': True,
        'updates': updates_made,
        'property_data': property_data
    })


@login_required
@require_http_methods(["POST"])
def refresh_satellite_image(request, location_id):
    """Re-fetch satellite image (AJAX)."""

    org = get_request_organization(request)
    in_global_view = not org and is_cross_tenant_user(request)

    if in_global_view:
        location = get_object_or_404(_in_reach(request, Location.objects.all()), id=location_id)
    else:
        location = get_object_or_404(
            _org_locations(org),
            id=location_id
        )

    _require_location_perm(request, location.organization, 'assets_edit')

    if not location.has_coordinates:
        return JsonResponse({
            'success': False,
            'error': 'Location has no coordinates. Geocode first.'
        }, status=400)

    try:
        imagery_service = get_imagery_service()
        result = imagery_service.fetch_satellite_image(
            float(location.latitude),
            float(location.longitude),
            zoom=18,
            width=1200,
            height=900
        )

        if result:
            image_data, content_type = result
            from django.core.files.base import ContentFile
            location.satellite_image.save(
                f'satellite_{location.id}.png',
                ContentFile(image_data),
                save=True
            )

            return JsonResponse({
                'success': True,
                'image_url': location.satellite_image.url
            })
        else:
            return JsonResponse({
                'success': False,
                'error': lookup_error('Could not fetch satellite image. '
                                      'Please check your Google Maps API key in Settings → AI.')
            }, status=400)

    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': public_error(e, 'Satellite image refresh failed', log=logger)
        }, status=500)


@login_required
def floor_plan_import(request):
    """Import floor plans from MagicPlan JSON export."""
    from imports.forms import ImportJobForm

    organization = request.current_organization
    if not organization:
        messages.error(request, 'Organization context required.')
        return redirect('accounts:organization_list')
    _require_location_perm(request, organization, 'assets_create')

    if request.method == 'POST':
        # Create import job form with MagicPlan pre-selected
        form = ImportJobForm(request.POST, request.FILES, user=request.user, organization=organization)

        if form.is_valid():
            job = form.save(commit=False)
            job.source_type = 'magicplan'  # Force MagicPlan type
            job.target_organization = organization  # always the selected customer
            if job.target_location_id and job.target_location.organization_id != organization.pk:
                job.target_location = None
            job.started_by = request.user
            job.import_floor_plans = True
            # Disable other import types for floor plans
            job.import_assets = False
            job.import_passwords = False
            job.import_documents = False
            job.import_contacts = False
            job.import_locations = False
            job.import_networks = False
            job.save()

            messages.success(request, 'Floor plan import job created. Review and start the import.')
            return redirect('imports:import_detail', pk=job.pk)
    else:
        # Initialize form for MagicPlan import
        initial_data = {
            'source_type': 'magicplan',
            'target_organization': organization,
            'import_floor_plans': True,
            'import_assets': False,
            'import_passwords': False,
            'import_documents': False,
            'import_contacts': False,
            'import_locations': False,
            'import_networks': False,
            'dry_run': True,  # Default to dry run
        }
        form = ImportJobForm(initial=initial_data, user=request.user, organization=organization)

    # Get locations for the organization
    locations = Location.objects.filter(organization=organization)

    return render(request, 'locations/floor_plan_import.html', {
        'form': form,
        'locations': locations,
    })


@login_required
@require_GET
def location_map_data(request):
    """GeoJSON of the selected customer's sites (152.30: the dashboard map's
    scope, locations.dashboard_map.location_geojson)."""
    return dashboard_map.location_geojson(request, 'org')


@login_required
@require_GET
def global_location_map_data(request):
    """GeoJSON of the sites of every customer in reach, MSP staff and
    superusers only, with the global map switched on (152.30: the dashboard
    map's scope, locations.dashboard_map.location_geojson)."""
    return dashboard_map.location_geojson(request, 'global')


@login_required
@require_http_methods(["GET", "POST"])
def send_navigation_link(request, location_id):
    """Send navigation link for location via email or SMS."""
    location = get_object_or_404(Location, id=location_id)
    organization = request.current_organization

    # Check access - allow superusers/staff to access any location in global view
    if organization:
        if not location.can_organization_access(organization):
            messages.error(request, "You don't have access to this location.")
            return redirect('locations:location_list')
    elif not (request.user.is_superuser or request.is_staff_user):
        messages.error(request, "Organization context required.")
        return redirect('accounts:organization_list')
    elif not _in_reach(request, Location.objects.filter(pk=location.pk)).exists():
        messages.error(request, "You don't have access to this location.")
        return redirect('locations:location_list')

    if request.method == 'POST':
        # Sends mail/SMS under the MSP's sender identity: not for Read-Only.
        _require_location_perm(request, location.organization, 'assets_edit')
        form = SendNavigationLinkForm(request.POST)
        if form.is_valid():
            method = form.cleaned_data['method']
            map_service = form.cleaned_data['map_service']
            recipient_email = form.cleaned_data.get('recipient_email')
            recipient_phone = form.cleaned_data.get('recipient_phone')
            custom_message = form.cleaned_data.get('message', '')

            # Get navigation URLs
            nav_urls = location.get_all_navigation_urls()

            # Determine which URL(s) to send
            if map_service == 'all':
                urls_to_send = nav_urls
            else:
                urls_to_send = {map_service: nav_urls.get(map_service)}

            # Build message
            if custom_message:
                message_body = f"{custom_message}\n\n"
            else:
                message_body = f"Navigation to {location.name}\n{location.full_address}\n\n"

            for service_name, url in urls_to_send.items():
                if url:
                    service_label = service_name.replace('_', ' ').title()
                    message_body += f"{service_label}: {url}\n"

            success = False
            error_messages = []

            # Send via email
            if method in ['email', 'both']:
                try:
                    from django.core.mail import send_mail
                    from core.models import SystemSetting

                    settings = SystemSetting.get_settings()

                    send_mail(
                        subject=f"Navigation to {location.name}",
                        message=message_body,
                        from_email=settings.smtp_from_email or 'noreply@example.com',
                        recipient_list=[recipient_email],
                        fail_silently=False
                    )
                    messages.success(request, f"Navigation link sent to {recipient_email}")
                    success = True
                except Exception as e:
                    error_msg = f"Failed to send email: {str(e)}"
                    error_messages.append(error_msg)
                    logger.error(error_msg)

            # Send via SMS
            if method in ['sms', 'both']:
                try:
                    from core.sms import send_sms

                    result = send_sms(recipient_phone, message_body)

                    if result['success']:
                        messages.success(request, f"Navigation link sent to {recipient_phone}")
                        success = True
                    else:
                        error_msg = f"Failed to send SMS: {result.get('error', 'Unknown error')}"
                        error_messages.append(error_msg)
                        logger.error(error_msg)
                except Exception as e:
                    error_msg = f"Failed to send SMS: {str(e)}"
                    error_messages.append(error_msg)
                    logger.error(error_msg)

            if error_messages:
                for error in error_messages:
                    messages.error(request, error)

            if success:
                return redirect('locations:location_detail', location_id=location.id)
        else:
            messages.error(request, "Please correct the errors below.")
    else:
        form = SendNavigationLinkForm()

    # Check if SMS is enabled
    from core.models import SystemSetting
    system_settings = SystemSetting.get_settings()
    sms_enabled = system_settings.sms_enabled

    context = {
        'location': location,
        'form': form,
        'sms_enabled': sms_enabled,
        'nav_urls': location.get_all_navigation_urls(),
    }

    return render(request, 'locations/send_navigation_link.html', context)
