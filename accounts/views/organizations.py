"""Customer (organization) management: list, create, detail, edit, SLA overrides, delete, service info, support rating.

accounts.views.organizations: moved verbatim from accounts/views.py (roadmap 153.71).
"""
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, Q
from core.models import Organization, SupportRating
from core.decorators import require_owner
from ..models import Membership
from ..forms import OrganizationForm


# Organization Management Views (Admin Only)

@login_required
def organization_list(request):
    """
    List all organizations. Shows all orgs for superusers, only owned orgs for others.
    Supports filtering by organization_type, sorting, search, view-mode toggle
    (grid/list), and pagination.
    """
    # Superusers see every client, others the clients they own. Shared with
    # the navbar client switcher's "View all clients" link.
    from core.client_switcher import organization_list_queryset
    organizations = organization_list_queryset(request.user)

    # Annotate active member and asset counts once on the queryset (avoids N+1
    # when the list view iterates).  These attributes are used by both grid
    # and list templates.
    organizations = organizations.annotate(
        active_member_count=Count(
            'memberships',
            filter=Q(memberships__is_active=True),
            distinct=True,
        ),
        asset_count=Count('assets', distinct=True),
    )

    # Search by name or slug
    search_query = request.GET.get('q', '').strip()
    if search_query:
        organizations = organizations.filter(
            Q(name__icontains=search_query) | Q(slug__icontains=search_query)
        )

    # Filter by organization type
    type_filter = request.GET.get('type', '')
    if type_filter:
        organizations = organizations.filter(organization_type=type_filter)

    # Sort organizations
    sort_by = request.GET.get('sort', 'name')
    valid_sort_fields = ['name', '-name', 'organization_type', '-organization_type', 'created_at', '-created_at']
    if sort_by in valid_sort_fields:
        organizations = organizations.order_by(sort_by)
    else:
        organizations = organizations.order_by('name')

    # View-mode toggle: grid (default) or list
    view_mode = request.GET.get('view', 'grid')
    if view_mode not in ('grid', 'list'):
        view_mode = 'grid'

    # Pagination — 24 cards in grid mode, 50 rows in list mode
    paginate_by = 50 if view_mode == 'list' else 24
    paginator = Paginator(organizations, paginate_by)
    page_number = request.GET.get('page') or 1
    page_obj = paginator.get_page(page_number)

    # Pre-build a querystring fragment that callers can paste into hrefs to
    # preserve search/filter/sort/view across pagination links.
    preserved_params = []
    if search_query:
        preserved_params.append(f'q={search_query}')
    if type_filter:
        preserved_params.append(f'type={type_filter}')
    if sort_by and sort_by != 'name':
        preserved_params.append(f'sort={sort_by}')
    if view_mode != 'grid':
        preserved_params.append(f'view={view_mode}')
    preserved_qs = '&'.join(preserved_params)

    return render(request, 'accounts/organization_list.html', {
        'organizations': page_obj.object_list,
        'page_obj': page_obj,
        'paginator': paginator,
        'is_paginated': page_obj.has_other_pages(),
        'view_mode': view_mode,
        'search_query': search_query,
        'preserved_qs': preserved_qs,
        'org_type_choices': Organization.ORGANIZATION_TYPE_CHOICES[1:],  # Exclude empty choice
    })


@login_required
def organization_create(request):
    """
    Create new organization. User becomes owner automatically.
    Issue #56: Auto-create location option.
    """
    # Customer (portal) users don't create organizations: a new organization
    # with themselves as owner, possibly under another organization's
    # hierarchy, is not theirs to make.
    from ..delegation import is_customer_actor
    if is_customer_actor(request.user):
        messages.error(request, "You don't have permission to create organizations.")
        return redirect('core:dashboard')
    if request.method == 'POST':
        form = OrganizationForm(request.POST)
        if form.is_valid():
            parent = form.cleaned_data.get('parent')
            if parent is not None and not request.user.is_superuser:
                from ..permission_utils import user_has_org_perm
                if not user_has_org_perm(request.user, parent, 'org_manage_settings'):
                    messages.error(request, 'You need settings rights at the parent organization to create '
                                            'an organization under it.')
                    return redirect('accounts:organization_create')
            org = form.save()

            # Make creator the owner
            Membership.objects.create(
                user=request.user,
                organization=org,
                role='owner',
                is_active=True
            )

            # Issue #56: Auto-create location if requested
            auto_create = form.cleaned_data.get('auto_create_location', False)
            if auto_create and org.street_address and org.city:
                from locations.models import Location
                from locations.services.geocoding import GeocodingService
                from locations.lookups import lookups_on

                location_name = form.cleaned_data.get('location_name') or 'Headquarters'

                location = Location.objects.create(
                    organization=org,
                    name=location_name,
                    location_type='office',
                    street_address=org.street_address,
                    street_address_2=org.street_address_2 or '',
                    city=org.city,
                    state=org.state or '',
                    postal_code=org.postal_code or '',
                    country=org.country,
                    status='active',
                    is_primary=True
                )

                # Auto-geocode the location
                try:
                    geocoder = GeocodingService()
                    result = geocoder.geocode_address(location.full_address)
                    if result:
                        location.latitude = result['latitude']
                        location.longitude = result['longitude']
                        location.save()
                        messages.success(request, f"Organization '{org.name}' created with primary location '{location_name}' (geocoded). You are now the owner.")
                    elif not lookups_on():
                        messages.success(request, f"Organization '{org.name}' created with primary location '{location_name}'. You are now the owner.")
                    else:
                        messages.success(request, f"Organization '{org.name}' created with primary location '{location_name}' (no map position found - edit location to retry). You are now the owner.")
                except Exception as e:
                    messages.warning(request, f"Organization '{org.name}' created with primary location '{location_name}', but geocoding failed: {e}")
            else:
                messages.success(request, f"Organization '{org.name}' created successfully. You are now the owner.")

            return redirect('accounts:organization_detail', org_id=org.id)
    else:
        form = OrganizationForm()

    return render(request, 'accounts/organization_form.html', {
        'form': form,
        'action': 'Create',
    })


@login_required
def organization_detail(request, org_id):
    """
    View organization details and members.

    Open to anyone who may open this customer (core.tenancy.
    accessible_org_ids): superusers, MSP staff — whose reach is every
    customer, with or without a global role or technician access
    assignments — and members of the customer or of a parent customer.
    Until the development branch after v3.17.659 only direct members and
    superusers got in; MSP technicians were bounced to the list, which they
    usually can't see either. Management buttons still follow the
    membership role (or superuser) in the template.
    """
    org = get_object_or_404(Organization, id=org_id)

    # Check if user has access
    membership = Membership.objects.filter(
        user=request.user,
        organization=org,
        is_active=True
    ).first()

    from core.tenancy import accessible_org_ids
    allowed = accessible_org_ids(request)
    if not (allowed is None or org.pk in allowed or membership is not None):
        messages.error(request, "You don't have access to this organization.")
        return redirect('accounts:organization_list')

    # Get all members
    members = Membership.objects.filter(
        organization=org,
        is_active=True
    ).select_related('user').order_by('role', 'user__username')

    # Get all locations for this organization
    from locations.models import Location
    locations = Location.objects.filter(
        organization=org
    ).order_by('name')

    # Support ratings — build a dict keyed by category for easy template access
    ratings_qs = SupportRating.objects.filter(organization=org)
    ratings_by_category = {r.category: r for r in ratings_qs}
    # Ensure all categories present (None if not yet rated)
    all_categories = SupportRating.CATEGORY_CHOICES
    ratings = [(key, label, ratings_by_category.get(key)) for key, label in all_categories]

    SERVICES = [
        {'slug': 'voip',       'label': 'VoIP',       'icon': 'fa-phone'},
        {'slug': 'email',      'label': 'Email',       'icon': 'fa-envelope'},
        {'slug': 'o365',       'label': 'O365',        'icon': 'fa-microsoft'},
        {'slug': 'web',        'label': 'Web',         'icon': 'fa-globe'},
        {'slug': 'firewall',   'label': 'Firewall',    'icon': 'fa-shield-alt'},
        {'slug': 'procedures', 'label': 'Procedures',  'icon': 'fa-clipboard-list'},
    ]

    # Client workspace (accounts/client_workspace.py): opening the page makes
    # this the current client the way the client switcher does, when the
    # user may switch to it; the tabs then show the module list pages' own
    # querysets for it. Unknown or not-permitted tabs are a 404.
    from .. import client_workspace as cw
    in_context = cw.follow_client(request, org)
    workspace = cw.Workspace(request, org, in_context=in_context)
    tab = (request.GET.get('tab') or 'overview').strip()
    if not workspace.is_tab(tab):
        from django.http import Http404
        raise Http404('No such tab for this client.')
    if not workspace.visible.get('members'):
        # Names and emails need org_view_members (Workspace.can_view_members).
        members = members.none()

    from core.client_switcher import has_all_client_access
    context = {
        'organization': org,
        'members': members,
        'user_membership': membership,
        'locations': locations,
        'support_ratings': ratings,
        'rating_choices': SupportRating.RATING_CHOICES,
        'services': SERVICES,
        'ws_tab': tab,
        'ws_tabs': workspace.tabs(tab),
        'ws_in_context': in_context,
        'ws_can_global_view': has_all_client_access(request),
        'ws_actions': workspace.quick_actions(),
        'ws_visible': workspace.visible,
        # Search within this customer (customer360.profile_search, 116.27).
        'ws_c360_search': 'search' in workspace.sections,
        # 116.27: Customer 360 sections this user may move into More.
        'ws_c360_tabs': any(sec.show_tab for sec in workspace.sections.values()),
    }
    if tab == 'overview':
        context['ws'] = workspace.overview()
    elif tab in workspace.sections:
        # A Customer 360 section (customer360.sections): only the open
        # section's context is built.
        context['c360_section'] = workspace.sections[tab]
        context['ws'] = workspace.section_data(tab)
        # Section templates may read their keys directly ({{ c360_domains }})
        # as well as through `ws`; never overrides the page's own names.
        if isinstance(context['ws'], dict):
            for key, value in context['ws'].items():
                context.setdefault(key, value)
    else:
        context['ws'] = workspace.tab_data(tab)
    from onboarding.access import can_use as _can_onboard
    context['can_start_change'] = _can_onboard(request.user, org)
    # The evidence pack's own rule (117.44: not the Django admin-site flag).
    from compliance.views import _user_can_access_pack
    context['can_evidence_pack'] = _user_can_access_pack(request.user, org)
    return render(request, 'accounts/organization_detail.html', context)


@login_required
@require_owner
def organization_edit(request, org_id):
    """
    Edit organization details: org_manage_settings at THIS organization
    (the URL's, not the selected one). Moving it under another parent - which
    gives the parent's members sight of this organization - takes a
    superuser or org_manage_settings at the new parent too.
    """
    org = get_object_or_404(Organization, id=org_id)
    from ..permission_utils import user_has_org_perm
    from ..role_audit import record_delegation_denied, record_denied
    if not user_has_org_perm(request.user, org, 'org_manage_settings'):
        record_denied(request, 'org_manage_settings', organization=org)
        messages.error(request, "You don't have permission to change this organization's settings.")
        return redirect('accounts:organization_detail', org_id=org.id)
    old_parent_id = org.parent_id
    old_active = org.is_active

    if request.method == 'POST':
        form = OrganizationForm(request.POST, instance=org)
        if form.is_valid():
            new_parent = form.cleaned_data.get('parent')
            if (getattr(new_parent, 'pk', None) != old_parent_id and not request.user.is_superuser
                    and (new_parent is not None and not user_has_org_perm(request.user, new_parent,
                                                                          'org_manage_settings')
                         or old_parent_id is not None and not user_has_org_perm(request.user, old_parent_id,
                                                                                'org_manage_settings'))):
                record_delegation_denied(request, 'change organization parent',
                                         'no org_manage_settings at the old or new parent', organization=org)
                messages.error(request, 'Changing the parent organization needs settings rights at both the '
                                        'old and the new parent.')
                return redirect('accounts:organization_edit', org_id=org.id)
            org = form.save()
            if org.parent_id != old_parent_id or org.is_active != old_active:
                from ..role_audit import record as audit_record
                audit_record('organization.scope_changed', target_type='organization', target_id=org.pk,
                             target_repr=org.name, organization=org, request=request,
                             before={'parent_id': old_parent_id, 'is_active': old_active},
                             after={'parent_id': org.parent_id, 'is_active': org.is_active})

            # #116: Support auto-creating a location from the edit form too
            auto_create = form.cleaned_data.get('auto_create_location', False)
            if auto_create and org.street_address and org.city:
                from locations.models import Location
                from locations.services.geocoding import GeocodingService

                location_name = form.cleaned_data.get('location_name') or 'Headquarters'

                location = Location.objects.create(
                    organization=org,
                    name=location_name,
                    location_type='office',
                    street_address=org.street_address,
                    street_address_2=org.street_address_2 or '',
                    city=org.city,
                    state=org.state or '',
                    postal_code=org.postal_code or '',
                    country=org.country,
                    status='active',
                    is_primary=True,
                )

                try:
                    geocoder = GeocodingService()
                    result = geocoder.geocode_address(location.full_address)
                    if result:
                        location.latitude = result['latitude']
                        location.longitude = result['longitude']
                        location.save()
                        messages.success(request, f"Organization '{org.name}' updated and location '{location_name}' created (geocoded).")
                    else:
                        messages.success(request, f"Organization '{org.name}' updated and location '{location_name}' created.")
                except Exception as e:
                    messages.warning(request, f"Organization '{org.name}' updated and location '{location_name}' created, but geocoding failed: {e}")
            else:
                messages.success(request, f"Organization '{org.name}' updated successfully.")

            return redirect('accounts:organization_detail', org_id=org.id)
    else:
        form = OrganizationForm(instance=org)

    return render(request, 'accounts/organization_form.html', {
        'form': form,
        'organization': org,
        'action': 'Edit',
    })


@login_required
@require_owner
def organization_sla_overrides(request, org_id):
    """Edit the customer's per-priority SLA overrides (Organization.sla_overrides).

    Same permission as the customer edit form (org_manage_settings at this
    customer). Changes are audited with before/after. Only new due-date
    computations (ticket create, priority change) use them; existing tickets
    keep their stored deadlines."""
    org = get_object_or_404(Organization, id=org_id)
    from ..forms import OrganizationSLAOverridesForm
    from ..permission_utils import user_has_org_perm
    from ..role_audit import record_denied
    if not user_has_org_perm(request.user, org, 'org_manage_settings'):
        record_denied(request, 'org_manage_settings', organization=org)
        messages.error(request, "You don't have permission to change this organization's settings.")
        return redirect('accounts:organization_detail', org_id=org.id)
    # 93.1: the customer's working-hours calendar. Calendars are the MSP's
    # set-up, so only MSP staff choose one; others see which applies.
    from psa.sla_calendar_customer import calendar_context, save_customer_calendar
    cal_ctx = calendar_context(request, org)
    if request.method == 'POST':
        form = OrganizationSLAOverridesForm(request.POST, organization=org)
        if form.is_valid():
            from ..sla_overrides import save as save_sla_overrides
            cal_changed = False
            if cal_ctx['can_choose'] and 'sla_calendar' in request.POST:
                cal_changed = save_customer_calendar(request, org, request.POST.get('sla_calendar'))
            if save_sla_overrides(org, form.overrides(), request=request) or cal_changed:
                messages.success(request, 'SLA settings saved. They apply to new tickets and priority changes; '
                                          'existing tickets keep their current due dates.')
            else:
                messages.info(request, 'No SLA setting changed.')
            return redirect('accounts:organization_detail', org_id=org.id)
    else:
        form = OrganizationSLAOverridesForm(organization=org)
    return render(request, 'accounts/organization_sla_form.html', {
        'form': form,
        'organization': org,
        'sla_cal': cal_ctx,
    })


@login_required
@require_owner
def organization_delete(request, org_id):
    """
    Delete organization: an owner of THIS organization or a superuser.
    WARNING: This will cascade delete ALL data associated with the organization.
    """
    org = get_object_or_404(Organization, id=org_id)
    own = Membership.objects.filter(user=request.user, organization=org, is_active=True).first()
    if not (request.user.is_superuser or (own is not None and own.is_owner())):
        from ..role_audit import record_delegation_denied
        record_delegation_denied(request, 'delete organization', 'not an owner of it', organization=org)
        messages.error(request, 'Only an owner of this organization can delete it.')
        return redirect('accounts:organization_detail', org_id=org.id)

    # Roadmap 117.75: finalized invoices, payments, credits and ledger entries
    # are never deleted with the customer; it is deactivated instead.
    from django.db import transaction
    from django.db.models import ProtectedError, RestrictedError
    from core.customer_deletion import finalized_financial_records, refusal_message
    from core.delete_refusals import explain
    financial_records = finalized_financial_records(org)

    if request.method == 'POST':
        if financial_records:
            messages.error(request, refusal_message(org, financial_records))
            return redirect('accounts:organization_detail', org_id=org.id)
        org_name = org.name

        # Check if this is the user's current organization
        current_org_id = request.session.get('organization_id')

        # Delete the organization (cascade will handle related data)
        try:
            with transaction.atomic():
                org.delete()
        except ProtectedError as exc:      # finalized billing records, or a hold
            messages.error(request, str(exc.args[0]))
            return redirect('accounts:organization_detail', org_id=org.id)
        except RestrictedError as exc:     # another customer's records refer to one of its locations
            messages.error(request, explain(exc, request.user, f"Customer '{org_name}' or one of its locations",
                                            'Deactivate the customer instead (Edit customer, clear Active).'))
            return redirect('accounts:organization_detail', org_id=org.id)

        # Clear session if this was the current org
        if current_org_id == org_id:
            request.session.pop('organization_id', None)

        messages.success(request, f"Organization '{org_name}' and all associated data have been deleted.")
        return redirect('accounts:organization_list')

    # Get counts of data that will be deleted
    from assets.models import Asset
    from docs.models import Document, Diagram
    from vault.models import Password
    from processes.models import Process, ProcessExecution

    data_counts = {
        'members': Membership.objects.filter(organization=org).count(),
        'assets': Asset.objects.filter(organization=org).count(),
        'documents': Document.objects.filter(organization=org).count(),
        'passwords': Password.objects.filter(organization=org).count(),
        'processes': Process.objects.filter(organization=org).count(),
        'process_executions': ProcessExecution.objects.filter(organization=org).count(),
        'diagrams': Diagram.objects.filter(organization=org).count(),
    }

    return render(request, 'accounts/organization_confirm_delete.html', {
        'organization': org,
        'data_counts': data_counts,
        'financial_records': financial_records,
    })


@login_required
def organization_support_rating(request, org_id):
    """
    AJAX endpoint — save a support difficulty rating for one category.
    Accessible to owners, admins, and superusers.
    """
    from django.http import JsonResponse
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'error': 'POST required'}, status=405)

    org = get_object_or_404(Organization, id=org_id)

    membership = Membership.objects.filter(
        user=request.user, organization=org, is_active=True
    ).first()
    if not membership and not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Access denied'}, status=403)
    if membership and membership.role not in ('owner', 'admin') and not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Admins only'}, status=403)

    category = request.POST.get('category', '')
    rating_val = request.POST.get('rating', '')
    notes = request.POST.get('notes', '').strip()

    valid_categories = dict(SupportRating.CATEGORY_CHOICES).keys()
    valid_ratings = {str(r[0]) for r in SupportRating.RATING_CHOICES}

    if category not in valid_categories:
        return JsonResponse({'ok': False, 'error': 'Invalid category'}, status=400)
    if rating_val not in valid_ratings:
        return JsonResponse({'ok': False, 'error': 'Invalid rating'}, status=400)

    obj, _ = SupportRating.objects.update_or_create(
        organization=org,
        category=category,
        defaults={'rating': int(rating_val), 'notes': notes, 'rated_by': request.user},
    )
    return JsonResponse({
        'ok': True,
        'rating': obj.rating,
        'label': obj.get_rating_display(),
        'notes': obj.notes,
    })


@login_required
def organization_service_info(request, org_id, service_slug):
    """
    Service quick-info page — aggregates passwords, documents, and assets
    relevant to a given service category for an organization.
    """
    from django.db.models import Q
    from vault.models import Password
    from docs.models import Document
    from assets.models import Asset

    org = get_object_or_404(Organization, id=org_id)
    membership = Membership.objects.filter(user=request.user, organization=org, is_active=True).first()
    if not membership and not request.user.is_superuser:
        messages.error(request, "You don't have access to this organization.")
        return redirect('accounts:organization_list')

    SERVICE_CONFIG = {
        'voip': {
            'label': 'VoIP / Phone',
            'icon': 'fa-phone',
            'color': 'primary',
            'keywords': ['voip', 'sip', 'phone', 'pbx', '3cx', 'ringcentral', 'teams voice', 'telo'],
            'password_types': ['network_device', 'other'],
        },
        'email': {
            'label': 'Email',
            'icon': 'fa-envelope',
            'color': 'info',
            'keywords': ['email', 'smtp', 'imap', 'pop3', 'mail', 'exchange', 'postfix'],
            'password_types': ['email'],
        },
        'o365': {
            'label': 'O365 / Microsoft',
            'icon': 'fa-microsoft',
            'color': 'warning',
            'keywords': ['o365', 'office365', 'microsoft', 'azure', 'sharepoint', 'teams', 'entra', 'intune'],
            'password_types': ['windows_ad', 'website'],
        },
        'web': {
            'label': 'Web / Hosting',
            'icon': 'fa-globe',
            'color': 'success',
            'keywords': ['web', 'website', 'hosting', 'domain', 'ssl', 'dns', 'wordpress', 'cpanel', 'plesk', 'wix'],
            'password_types': ['website', 'ftp'],
        },
        'firewall': {
            'label': 'Firewall / VPN',
            'icon': 'fa-shield-alt',
            'color': 'danger',
            'keywords': ['firewall', 'vpn', 'router', 'cisco', 'fortinet', 'fortigate', 'sophos', 'palo alto', 'watchguard', 'meraki', 'pfSense'],
            'password_types': ['network_device', 'vpn'],
        },
        'procedures': {
            'label': 'Procedures',
            'icon': 'fa-clipboard-list',
            'color': 'secondary',
            'keywords': ['procedure', 'runbook', 'process', 'sop', 'checklist', 'guide', 'how to', 'howto', 'onboard', 'offboard'],
            'password_types': [],
        },
    }

    if service_slug not in SERVICE_CONFIG:
        messages.error(request, "Unknown service.")
        return redirect('accounts:organization_detail', org_id=org_id)

    cfg = SERVICE_CONFIG[service_slug]
    keywords = cfg['keywords']

    # Build keyword Q for title/name/notes searches
    def kw_q(fields):
        q = Q()
        for kw in keywords:
            for field in fields:
                q |= Q(**{f'{field}__icontains': kw})
        return q

    # Passwords — match by keyword in title/url/notes OR by password_type
    pw_q = kw_q(['title', 'url', 'notes', 'folder__name'])
    if cfg['password_types']:
        pw_q |= Q(password_type__in=cfg['password_types'])
    from vault.permissions import visible_passwords
    passwords = visible_passwords(request.user, Password.objects.filter(organization=org)).filter(pw_q).select_related('folder').order_by('title')

    # Documents — match by keyword in title or tag name
    doc_q = kw_q(['title', 'tags__name', 'category__name'])
    # Published documents the user may read (internal-only articles hidden
    # from customer users, drafts left out), as the documentation list shows.
    from docs.permissions import visible_documents
    documents = visible_documents(Document.objects.published().filter(organization=org, is_global=False),
                                  request.user).filter(doc_q).distinct().order_by('title')

    # Assets — match by keyword in name, notes, asset_type (CharField), tags
    asset_q = kw_q(['name', 'notes', 'asset_type', 'tags__name'])
    assets = Asset.objects.filter(organization=org).filter(asset_q).distinct().order_by('name')

    # Each section only for users whose role grants its view flag here —
    # the same rule the /vault/, /docs/ and /assets/ section gate applies.
    from accounts.permission_utils import has_perm_for_org
    if not has_perm_for_org(request.user, org, 'vault_view'):
        passwords = passwords.none()
    if not has_perm_for_org(request.user, org, 'docs_view'):
        documents = documents.none()
    if not has_perm_for_org(request.user, org, 'assets_view'):
        assets = assets.none()

    SERVICES = [
        {'slug': 'voip',       'label': 'VoIP',       'icon': 'fa-phone'},
        {'slug': 'email',      'label': 'Email',       'icon': 'fa-envelope'},
        {'slug': 'o365',       'label': 'O365',        'icon': 'fa-microsoft'},
        {'slug': 'web',        'label': 'Web',         'icon': 'fa-globe'},
        {'slug': 'firewall',   'label': 'Firewall',    'icon': 'fa-shield-alt'},
        {'slug': 'procedures', 'label': 'Procedures',  'icon': 'fa-clipboard-list'},
    ]

    return render(request, 'accounts/organization_service_info.html', {
        'organization': org,
        'user_membership': membership,
        'service_slug': service_slug,
        'service': cfg,
        'passwords': passwords,
        'documents': documents,
        'assets': assets,
        'services': SERVICES,
    })
