"""Microsoft 365 connection views and sync.

integrations.views.m365: moved verbatim from integrations/views.py (roadmap 153.71).
"""
from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.contrib import messages
from core.middleware import get_request_organization
from ..models import M365Connection
from ..forms import M365ConnectionForm
from ..ownership import get_connection_or_404, integration_access
from core.credential_destination import audit_destination_change
from audit.guard import audited_change
from .common import _owner_choices_for


# ============================================================================
# M365 Integration Views
# ============================================================================

@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def m365_create(request):
    """Create new M365 connection."""
    org = get_request_organization(request)
    choices = _owner_choices_for(request, org)

    if request.method == 'POST':
        form = M365ConnectionForm(request.POST, organization=org, owner_choices=choices)
        if form.is_valid():
            connection = form.save()
            messages.success(request, f"M365 connection '{connection.name}' created.")
            return redirect('integrations:m365_detail', pk=connection.pk)
    else:
        form = M365ConnectionForm(organization=org, owner_choices=choices)

    return render(request, 'integrations/m365_form.html', {'form': form, 'action': 'Create'})


@login_required
@integration_access('read')
def m365_detail(request, pk):
    """View M365 connection details and cached data."""
    connection = get_connection_or_404(request, M365Connection, pk, 'read')
    data = connection.cached_data or {}
    raw_mailbox = data.get('mailbox_usage', [])
    first_mb = raw_mailbox[0] if raw_mailbox else {}
    mailbox_permission_error = bool(first_mb.get('permission_error') or first_mb.get('_permission_error'))
    mailbox_rows = [] if mailbox_permission_error else [
        r for r in raw_mailbox
        if not r.get('permission_error') and not r.get('_permission_error')
    ]
    onedrive_usage = data.get('onedrive_usage', [])
    return render(request, 'integrations/m365_detail.html', {
        'connection': connection,
        'users': data.get('users', []),
        'licenses': data.get('licenses', []),
        'teams': data.get('teams', []),
        'sharepoint_sites': data.get('sharepoint_sites', []),
        'roles': data.get('roles', []),
        'mailbox_rows': mailbox_rows,
        'mailbox_permission_error': mailbox_permission_error,
        'shared_mailboxes': data.get('shared_mailboxes', []),
        'onedrive_usage': onedrive_usage,
    })


@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def m365_edit(request, pk):
    """Edit M365 connection."""
    org = get_request_organization(request)
    connection = get_connection_or_404(request, M365Connection, pk, 'admin')

    if request.method == 'POST':
        form = M365ConnectionForm(request.POST, instance=connection, organization=org)
        if form.is_valid():
            form.save()
            audit_destination_change(request, connection, getattr(form, 'destination_changes', None),
                                     'integrations.M365Connection')
            messages.success(request, f"M365 connection '{connection.name}' updated.")
            return redirect('integrations:m365_detail', pk=connection.pk)
    else:
        form = M365ConnectionForm(instance=connection, organization=org)

    return render(request, 'integrations/m365_form.html', {'form': form, 'connection': connection, 'action': 'Edit'})


@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def m365_delete(request, pk):
    """Delete M365 connection."""
    connection = get_connection_or_404(request, M365Connection, pk, 'admin')

    if request.method == 'POST':
        name = connection.name
        connection.delete()
        messages.success(request, f"M365 connection '{name}' deleted.")
        return redirect('integrations:integration_list')

    return render(request, 'integrations/m365_confirm_delete.html', {'connection': connection})


@login_required
@integration_access('write')
@require_POST
def m365_test(request, pk):
    """Test M365 connection."""
    from integrations.providers.m365 import M365Provider
    connection = get_connection_or_404(request, M365Connection, pk, 'write')
    creds = connection.get_credentials()
    provider = M365Provider(connection.tenant_id, creds.get('client_id', ''), creds.get('client_secret', ''))
    result = provider.test_connection()
    if result['success']:
        messages.success(request, f"\u2713 {result['message']}")
    else:
        from ..health import redact_for
        messages.error(request, f"\u2717 {redact_for(connection, result['error'])}")
    return redirect('integrations:m365_detail', pk=pk)


@login_required
@integration_access('write')
@require_POST
def m365_sync(request, pk):
    """Sync M365 data and regenerate documentation."""
    from integrations.providers.m365 import M365Provider
    from django.utils import timezone
    from django.utils.text import slugify
    from docs.models import Document
    connection = get_connection_or_404(request, M365Connection, pk, 'write')
    creds = connection.get_credentials()

    provider = M365Provider(connection.tenant_id, creds.get('client_id', ''), creds.get('client_secret', ''))
    try:
        data = provider.sync()
        connection.cached_data = data
        connection.last_sync_at = timezone.now()
        connection.last_sync_status = 'ok'
        connection.last_error = ''

        now_utc = timezone.now().strftime('%Y-%m-%dT%H:%M:%SZ')
        now_display = timezone.localtime(timezone.now()).strftime('%Y-%m-%d %H:%M')
        users = data.get('users', [])
        licenses = data.get('licenses', [])
        teams = data.get('teams', [])
        ca_policies = data.get('conditional_access_policies', [])
        secure_score = data.get('secure_score', {})

        from integrations.m365_document import build_document
        synced_by = request.user.get_full_name() or request.user.username if request.user.is_authenticated else ''
        content = build_document(connection, data, synced_by, now_utc, now_display)

        doc_title = f'{connection.name} \u2014 M365 Tenant Documentation'
        if connection.organization_id is None:
            # Platform-owned: the data stays on this page for platform staff.
            # Customer documentation is written only by a customer's own
            # connection, so a shared controller or the MSP's own tenant
            # never lands in one customer's documents.
            pass
        elif connection.doc:
            connection.doc.title = doc_title
            connection.doc.body = content
            connection.doc.content_type = 'html'
            connection.doc.save()
        else:
            base_slug = slugify(f'{connection.name}-m365-tenant')
            slug = base_slug
            counter = 1
            while Document.objects.filter(organization=connection.organization, slug=slug).exists():
                slug = f'{base_slug}-{counter}'
                counter += 1
            doc = Document.objects.create(
                organization=connection.organization,
                title=doc_title,
                body=content,
                content_type='html',
                slug=slug,
            )
            connection.doc = doc

        connection.save()
        from customer360.infra_sync import after_m365_sync  # 116.14 Entra tenant, never raises
        after_m365_sync(connection)
        extras = []
        if ca_policies:
            extras.append(f"{len(ca_policies)} CA policies")
        if secure_score:
            extras.append(f"secure score {secure_score.get('currentScore', 0):.0f}/{secure_score.get('maxScore', 0):.0f}")
        extra_str = (', ' + ', '.join(extras)) if extras else ''
        from .. import health as _health
        _health.record_sync(connection, 'm365', status=_health.STATUS_SUCCESS,
                            updated=len(users) + len(licenses) + len(teams))
        messages.success(request, f"\u2713 M365 sync complete. {len(users)} users, {len(licenses)} licenses, {len(teams)} teams{extra_str}.")
    except Exception as e:
        from .. import health as _health
        err = _health.redact_for(connection, e)
        _health.record_sync(connection, 'm365', status=_health.STATUS_ERROR, error=err)
        messages.error(request, f"Sync failed: {err}")

    return redirect('integrations:m365_detail', pk=pk)
