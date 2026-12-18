"""PSA connections: create, edit, test, sync, synced records and organization mapping.

integrations.views.psa: moved verbatim from integrations/views.py (roadmap 153.71).
"""
from core.error_responses import public_error
from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import Http404, JsonResponse
from core.middleware import get_request_organization
from ..models import PSAConnection, PSACompany, PSAContact, PSATicket
from ..forms import PSAConnectionForm
from ..sync import PSASync, SyncAlreadyRunning
from ..providers import get_provider
from vault.encryption import EncryptionError
from django.conf import settings
from core.tenancy import get_org_object_or_404
from ..ownership import get_connection_or_404, integration_access
from core.credential_destination import audit_destination_change
from audit.guard import audited_change
from .common import _encryption_error_message, _owner_choices_for, _provider_picker, logger, psa_staff_only


@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def integration_create(request):
    """The old generic "Add PSA" URL. GET opens the PSA provider picker (or,
    with ?provider=, that provider's screen); a POST naming a provider_type is
    still handled as that provider's screen."""
    from ..provider_catalog import PSA
    from ..provider_screens import redirect_to_picker
    if request.method != 'POST':
        return redirect_to_picker(request, PSA)
    spec = PSA.get(request.POST.get('provider_type') or '')
    if spec is None:
        messages.error(request, 'Unsupported PSA provider.')
        return redirect('integrations:psa_new')
    return _psa_create(request, spec)


@login_required
@integration_access('admin')
def psa_new(request):
    """Add a PSA connection: pick the PSA, then its own screen."""
    from ..provider_catalog import PSA
    return _provider_picker(request, PSA, PSAConnection)


@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def psa_provider_new(request, provider):
    """One PSA provider's own configuration screen (new connection)."""
    from ..provider_catalog import PSA
    spec = PSA.get(provider)
    if spec is None:
        raise Http404('Unknown PSA provider')
    return _psa_create(request, spec)


def _psa_create(request, spec):
    """Create a PSA connection: inside a customer, that customer's own; in
    global view (platform administrators), platform-owned by default or one
    chosen customer's."""
    from ..provider_catalog import PSA
    org = get_request_organization(request)
    choices = _owner_choices_for(request, org)

    if request.method == 'POST':
        form = PSAConnectionForm(request.POST, organization=org, owner_choices=choices, provider_spec=spec)
        if form.is_valid():
            try:
                connection = form.save()
                messages.success(request, f"Connection '{connection.name}' created successfully.")
                return redirect('integrations:integration_detail', pk=connection.pk)
            except EncryptionError as e:
                _encryption_error_message(request, e)
    else:
        form = PSAConnectionForm(organization=org, owner_choices=choices, provider_spec=spec)

    return render(request, 'integrations/integration_form.html', PSA.screen_context(
        spec, form=form, action='Create', item=None))


@login_required
@integration_access('read')
def integration_detail(request, pk):
    """View connection details."""
    connection = get_connection_or_404(request, PSAConnection, pk, 'read')

    companies = PSACompany.objects.filter(connection=connection)[:10]
    tickets = PSATicket.objects.filter(connection=connection).order_by('-external_updated_at')[:10]

    return render(request, 'integrations/integration_detail.html', {
        'connection': connection,
        'companies': companies,
        'tickets': tickets,
    })


@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def integration_edit(request, pk):
    """Edit PSA connection."""
    from ..provider_catalog import PSA
    org = get_request_organization(request)
    connection = get_connection_or_404(request, PSAConnection, pk, 'admin')
    spec = PSA.for_connection(connection)

    if request.method == 'POST':
        form = PSAConnectionForm(request.POST, instance=connection, organization=org, provider_spec=spec)
        if form.is_valid():
            try:
                connection = form.save()
                audit_destination_change(request, connection, getattr(form, 'destination_changes', None),
                                         'integrations.PSAConnection')
                messages.success(request, f"Connection '{connection.name}' updated successfully.")
                return redirect('integrations:integration_detail', pk=connection.pk)
            except EncryptionError as e:
                # Handle APP_MASTER_KEY errors - usually means Gunicorn isn't loading .env
                error_msg = str(e)
                if 'Invalid APP_MASTER_KEY format' in error_msg or 'base64' in error_msg.lower() or 'padding' in error_msg.lower():
                    messages.error(
                        request,
                        "🔐 <strong>Encryption Configuration Error</strong><br><br>"
                        "The Gunicorn service is not loading your .env file with the APP_MASTER_KEY. "
                        "This is a common setup issue that's easy to fix!<br><br>"
                        "<strong>Quick Fix:</strong><br>"
                        f"<code>cd {settings.BASE_DIR}<br>"
                        "./scripts/fix_gunicorn_env.sh</code><br><br>"
                        "<strong>Or run diagnostic to see what's wrong:</strong><br>"
                        "<code>./diagnose_gunicorn_fix.sh</code><br><br>"
                        "This will configure Gunicorn to load environment variables from your .env file. "
                        "See <a href='https://github.com/agit8or1/clientst0r/issues/4' target='_blank'>Issue #4</a> for details.",
                        extra_tags='safe'
                    )
                else:
                    messages.error(request, f"Encryption error: {error_msg}")
    else:
        form = PSAConnectionForm(instance=connection, organization=org, provider_spec=spec)

    return render(request, 'integrations/integration_form.html', PSA.screen_context(
        spec, form=form, connection=connection, item=connection, action='Edit'))


@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def integration_delete(request, pk):
    """Delete PSA connection."""
    connection = get_connection_or_404(request, PSAConnection, pk, 'admin')

    if request.method == 'POST':
        name = connection.name
        connection.delete()
        messages.success(request, f"Connection '{name}' deleted successfully.")
        return redirect('integrations:integration_list')

    return render(request, 'integrations/integration_confirm_delete.html', {
        'connection': connection,
    })


@login_required
@integration_access('admin')
def integration_test(request, pk):
    """Test PSA connection with diagnostic information (AJAX)."""
    connection = get_connection_or_404(request, PSAConnection, pk, 'admin')

    if request.method == 'POST':
        try:
            provider = get_provider(connection)
            success = provider.test_connection()

            if success:
                # Get diagnostic data - try to fetch a small sample
                diagnostic_info = {
                    'connection_ok': True,
                    'provider': connection.get_provider_type_display(),
                    'base_url': connection.base_url,
                }

                # Try to get sample counts
                try:
                    if connection.sync_companies:
                        companies = provider.list_companies(page_size=1)
                        diagnostic_info['companies_available'] = len(companies) > 0
                        diagnostic_info['sample_company'] = companies[0]['name'] if companies else None

                    if connection.sync_contacts:
                        contacts = provider.list_contacts(page_size=1)
                        diagnostic_info['contacts_available'] = len(contacts) > 0

                    if connection.sync_tickets:
                        tickets = provider.list_tickets(page_size=1)
                        diagnostic_info['tickets_available'] = len(tickets) > 0
                except Exception as e:
                    diagnostic_info['fetch_warning'] = public_error(e, 'Could not fetch sample data')

                return JsonResponse({
                    'success': True,
                    'message': 'Connection successful! Data is accessible.',
                    'diagnostic': diagnostic_info
                })
            else:
                return JsonResponse({
                    'success': False,
                    'message': 'Connection test failed. Please check your credentials and Base URL.',
                    'diagnostic': {
                        'connection_ok': False,
                        'base_url': connection.base_url,
                        'suggestion': 'Verify API credentials and Base URL format'
                    }
                }, status=400)

        except Exception as e:
            error_msg = str(e)
            suggestions = []

            # Provide helpful suggestions based on error type
            if 'authentication' in error_msg.lower() or '401' in error_msg:
                suggestions.append('Check your API key or credentials')
            elif '404' in error_msg or 'not found' in error_msg.lower():
                suggestions.append('Verify Base URL is correct (should include your subdomain)')
            elif 'connection' in error_msg.lower() or 'timeout' in error_msg.lower():
                suggestions.append('Check network connectivity and firewall settings')

            return JsonResponse({
                'success': False,
                'message': public_error(e, 'Connection error'),
                'suggestions': suggestions
            }, status=500)

    return JsonResponse({'error': 'Method not allowed'}, status=405)


@login_required
@integration_access('admin')
def integration_sync(request, pk):
    """Trigger manual sync (AJAX)."""
    connection = get_connection_or_404(request, PSAConnection, pk, 'admin')

    if request.method == 'POST':
        try:
            syncer = PSASync(connection)
            stats = syncer.sync_all()

            # Build detailed message
            sync_messages = []
            if stats.get('companies', {}).get('created', 0) > 0:
                sync_messages.append(f"{stats['companies']['created']} companies created")
            if stats.get('companies', {}).get('updated', 0) > 0:
                sync_messages.append(f"{stats['companies']['updated']} companies updated")
            if stats.get('contacts', {}).get('created', 0) + stats.get('contacts', {}).get('updated', 0) > 0:
                total_contacts = stats.get('contacts', {}).get('created', 0) + stats.get('contacts', {}).get('updated', 0)
                sync_messages.append(f"{total_contacts} contacts synced")
            if stats.get('tickets', {}).get('created', 0) + stats.get('tickets', {}).get('updated', 0) > 0:
                total_tickets = stats.get('tickets', {}).get('created', 0) + stats.get('tickets', {}).get('updated', 0)
                sync_messages.append(f"{total_tickets} tickets synced")
            if stats.get('organizations', {}).get('created', 0) > 0:
                sync_messages.append(f"{stats['organizations']['created']} organizations imported")

            message = 'Sync completed: ' + ', '.join(sync_messages) if sync_messages else 'Sync completed (no changes)'

            return JsonResponse({
                'success': True,
                'message': message,
                'stats': stats
            })

        except SyncAlreadyRunning:
            # 153.85: another sync of this connection holds its lock.
            return JsonResponse({'success': False,
                                 'message': 'A sync of this connection is already running. Try again when it ends.'},
                                status=409)
        except Exception as e:
            return JsonResponse({'success': False, 'message': public_error(e, 'Sync failed')}, status=500)

    return JsonResponse({'error': 'Method not allowed'}, status=405)


@login_required
@psa_staff_only
def psa_companies(request):
    """List synced PSA companies."""
    org = get_request_organization(request)
    companies = PSACompany.objects.for_organization(org).select_related('connection')

    return render(request, 'integrations/psa_companies.html', {
        'companies': companies,
    })


@login_required
@psa_staff_only
def psa_tickets(request):
    """List synced PSA tickets."""
    org = get_request_organization(request)
    tickets = PSATicket.objects.for_organization(org).select_related('connection', 'company', 'contact')

    return render(request, 'integrations/psa_tickets.html', {
        'tickets': tickets,
    })


@login_required
@psa_staff_only
def psa_company_detail(request, pk):
    """View PSA company details."""
    org = get_request_organization(request)
    company = get_org_object_or_404(PSACompany, org, pk=pk)

    # Related rows of this customer only: a platform PSA's contacts and
    # tickets carry their own customer, which follows the company's mapping.
    from core.utils import descendant_org_ids
    ids = descendant_org_ids(org)
    contacts = company.contacts.filter(organization_id__in=ids)
    tickets = company.tickets.filter(organization_id__in=ids).order_by('-external_updated_at')[:20]

    return render(request, 'integrations/psa_company_detail.html', {
        'company': company,
        'contacts': contacts,
        'tickets': tickets,
    })


@login_required
@psa_staff_only
def psa_contacts(request):
    """List synced PSA contacts."""
    org = get_request_organization(request)
    contacts = PSAContact.objects.for_organization(org).select_related('connection', 'company')

    return render(request, 'integrations/psa_contacts.html', {
        'contacts': contacts,
    })


@login_required
@psa_staff_only
def psa_contact_detail(request, pk):
    """View PSA contact details."""
    org = get_request_organization(request)
    contact = get_org_object_or_404(PSAContact, org, pk=pk)

    # Get related tickets (this customer's only)
    from core.utils import descendant_org_ids
    tickets = contact.tickets.filter(organization_id__in=descendant_org_ids(org)).order_by('-external_updated_at')[:20]

    return render(request, 'integrations/psa_contact_detail.html', {
        'contact': contact,
        'tickets': tickets,
    })


@login_required
@psa_staff_only
def psa_ticket_detail(request, pk):
    """View PSA ticket details."""
    org = get_request_organization(request)
    ticket = get_org_object_or_404(PSATicket, org, pk=pk)

    return render(request, 'integrations/psa_ticket_detail.html', {
        'ticket': ticket,
    })


@login_required
@integration_access('admin')
def psa_organization_mapping(request, pk):
    """
    Map PSA companies to existing Clientst0r organizations.
    Allows pre-sync mapping to prevent duplicate organizations.
    """
    from core.models import Organization
    from integrations.models import ExternalObjectMap

    from ..psa_assignment import assign_company, mapping_targets
    connection = get_connection_or_404(request, PSAConnection, pk, 'admin')
    # Never another customer's organization for a customer's own connection.
    targets = mapping_targets(connection)

    if request.method == 'POST':
        # Process mappings
        from django.db import transaction
        mappings_created = 0
        mappings_updated = 0

        try:
            with transaction.atomic():
                for key, value in request.POST.items():
                    if key.startswith('mapping_'):
                        # Extract company ID from key (mapping_<company_id>)
                        company_id = key.replace('mapping_', '')
                        action = value

                        if action == 'ignore':
                            continue
                        elif action == 'create_new':
                            # Mark for org creation during next sync
                            continue
                        else:
                            # action is the organization ID to map to —
                            # one this connection may assign to.
                            try:
                                target_org = targets.get(pk=int(action))
                                company = PSACompany.objects.get(pk=company_id, connection=connection)
                                if connection.organization_id is None and company.organization_id != target_org.pk:
                                    # Platform PSA: the company, its contacts
                                    # and tickets go to the mapped customer.
                                    assign_company(company, target_org, request.user)

                                # Create or update ExternalObjectMap
                                from django.contrib.contenttypes.models import ContentType
                                ext_map, created = ExternalObjectMap.objects.update_or_create(
                                    connection_type=ContentType.objects.get_for_model(PSAConnection),
                                    connection_id=connection.pk,
                                    external_type='company',
                                    external_id=company.external_id,
                                    defaults={
                                        'organization': target_org,
                                        'local_type': 'organization',
                                        'local_id': target_org.id,
                                    }
                                )

                                if created:
                                    mappings_created += 1
                                else:
                                    mappings_updated += 1

                                logger.info(
                                    f"{'Created' if created else 'Updated'} mapping: "
                                    f"PSA company '{company.name}' -> Organization '{target_org.name}'"
                                )

                            except (ValueError, Organization.DoesNotExist, PSACompany.DoesNotExist) as e:
                                logger.warning(f"Error mapping company {company_id}: {e}")
                                continue

                if mappings_created > 0 or mappings_updated > 0:
                    messages.success(
                        request,
                        f"Organization mapping saved! Created {mappings_created} new mappings, "
                        f"updated {mappings_updated} existing mappings. Future syncs will respect these mappings."
                    )
                else:
                    messages.info(request, "No mappings were changed.")

                return redirect('integrations:psa_organization_mapping', pk=connection.pk)

        except Exception as e:
            messages.error(request, f"Error saving mappings: {str(e)}")
            logger.exception(f"Error in PSA organization mapping for {connection}")

    # GET request - show mapping form
    # Get all companies from this PSA connection
    companies = PSACompany.objects.filter(connection=connection).order_by('name')

    # Organizations this connection may map to (for dropdown)
    all_organizations = targets

    # Get existing mappings
    existing_mappings = {}
    from ..org_import import _eom_filter
    for mapping in _eom_filter(connection, external_type='company', local_type='organization'):
        existing_mappings[mapping.external_id] = mapping.local_id

    # Build company list with mapping info
    company_mapping_data = []
    for company in companies:
        # Check if already mapped (a platform company's own customer is its mapping)
        mapped_org_id = existing_mappings.get(company.external_id)
        if connection.organization_id is None and company.organization_id:
            mapped_org_id = company.organization_id
        mapped_org = None
        if mapped_org_id:
            mapped_org = targets.filter(pk=mapped_org_id).first()

        # Try to find exact name match as suggestion
        suggested_org = None
        if not mapped_org:
            # Try exact match
            suggested_org = targets.filter(name__iexact=company.name).first()
            if not suggested_org:
                # Try with prefix removed
                if connection.org_name_prefix:
                    name_without_prefix = company.name.replace(connection.org_name_prefix, '', 1).strip()
                    suggested_org = targets.filter(name__iexact=name_without_prefix).first()

        company_mapping_data.append({
            'company': company,
            'mapped_org': mapped_org,
            'suggested_org': suggested_org,
        })

    return render(request, 'integrations/psa_organization_mapping.html', {
        'connection': connection,
        'company_mapping_data': company_mapping_data,
        'all_organizations': all_organizations,
    })
