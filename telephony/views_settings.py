"""Administration → Integrations → Phone system (roadmap 99.1).

Managed by superusers and holders of a global ``integrations_configure``
grant. Every change is audited without credential values.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from audit.models import AuditLog
from core.client_ip import get_client_ip

from .access import can_manage
from .adapters import ADAPTERS
from .forms import ConnectionForm, ExtensionForm, SettingsForm, staff_users
from .matching import rebuild_all
from .models import (
    PROVIDER_SIGNED,
    TelephonyConnection,
    TelephonyExtension,
    TelephonySettings,
)


def _require_manager(request):
    if not can_manage(request.user):
        raise PermissionDenied('Managing the phone system integration needs integrations_configure.')


def _audit(request, description, object_type='telephony.TelephonySettings', object_id=None, **extra):
    AuditLog.log(user=request.user, action='update', object_type=object_type, object_id=object_id,
                 object_repr=description[:200], description=description, ip_address=get_client_ip(request),
                 path=request.path, extra_data=extra)


def _webhook_url(request, connection):
    return request.build_absolute_uri(reverse('telephony:webhook', args=[connection.pk]))


def _save_settings(request, row, form):
    was_enabled = row.enabled
    row.enabled = form.cleaned_data['enabled']
    row.recording_links_enabled = form.cleaned_data['recording_links_enabled']
    row.click_to_call_per_minute = form.cleaned_data['click_to_call_per_minute']
    if form.cleaned_data.get('recording_notice_acknowledged') and not row.recording_notice_acknowledged_at:
        row.recording_notice_acknowledged_at, row.recording_notice_acknowledged_by = timezone.now(), request.user
    row.updated_by = request.user
    row.save()
    if row.enabled and not was_enabled:
        count = rebuild_all()
        messages.info(request, f'Phone index built: {count} number(s).')
    _audit(request, 'Phone system settings changed', enabled=row.enabled,
           recording_links=row.recording_links_enabled, click_to_call_per_minute=row.click_to_call_per_minute)


@login_required
@require_http_methods(['GET', 'POST'])
def settings_page(request):
    _require_manager(request)
    row = TelephonySettings.load()
    acknowledged = row.recording_notice_acknowledged_at is not None
    form = SettingsForm(request.POST or None, already_acknowledged=acknowledged, initial={
        'enabled': row.enabled, 'recording_links_enabled': row.recording_links_enabled,
        'click_to_call_per_minute': row.click_to_call_per_minute})
    if request.method == 'POST' and form.is_valid():
        _save_settings(request, row, form)
        messages.success(request, 'Phone system settings saved.')
        return redirect('telephony:settings')
    connections = list(TelephonyConnection.objects.prefetch_related('extensions__user'))
    for c in connections:
        c.webhook_url = _webhook_url(request, c)
        c.adapter = ADAPTERS.get(c.provider)
    return render(request, 'telephony/settings.html', {
        'form': form, 'row': row, 'connections': connections, 'acknowledged': acknowledged,
        'staff': staff_users()})


def _issue_secret(request, connection):
    """Rendered once in the POST response; never stored outside the sealed credentials."""
    secret = connection.issue_signing_secret()
    connection.save(update_fields=['encrypted_credentials', 'updated_at'])
    response = render(request, 'telephony/secret_issued.html', {
        'connection': connection, 'secret': secret, 'webhook_url': _webhook_url(request, connection)})
    response['Cache-Control'] = 'no-store'
    return response


@login_required
@require_http_methods(['GET', 'POST'])
def connection_edit(request, pk=None):
    _require_manager(request)
    instance = get_object_or_404(TelephonyConnection, pk=pk) if pk else TelephonyConnection()
    form = ConnectionForm(request.POST or None, instance=instance)
    if request.method == 'POST' and form.is_valid():
        connection = form.save(commit=False)
        connection.set_credentials(form.credentials())
        if not pk:
            connection.created_by = request.user
        connection.save()
        _audit(request, f'Phone system connection {"changed" if pk else "added"}: {connection.name}',
               object_type='telephony.TelephonyConnection', object_id=connection.pk,
               active=connection.is_active, click_to_call=connection.click_to_call_enabled)
        if not pk and connection.provider == PROVIDER_SIGNED:
            return _issue_secret(request, connection)
        messages.success(request, 'Connection saved. Credentials are stored encrypted and not shown again.')
        return redirect('telephony:settings')
    return render(request, 'telephony/connection_form.html', {'form': form, 'connection': instance})


@login_required
@require_POST
def connection_rotate_secret(request, pk):
    _require_manager(request)
    connection = get_object_or_404(TelephonyConnection, pk=pk, provider=PROVIDER_SIGNED)
    _audit(request, f'Signing secret rotated: {connection.name}', object_type='telephony.TelephonyConnection',
           object_id=connection.pk)
    return _issue_secret(request, connection)


@login_required
@require_POST
def extension_add(request, pk):
    _require_manager(request)
    connection = get_object_or_404(TelephonyConnection, pk=pk)
    form = ExtensionForm(request.POST, connection=connection)
    if form.is_valid():
        ext = form.save(commit=False)
        ext.connection = connection
        ext.save()
        _audit(request, f'Extension {ext.address} mapped to {ext.user}', object_type='telephony.TelephonyExtension',
               object_id=ext.pk)
        messages.success(request, 'Extension mapped.')
    else:
        messages.error(request, ' '.join(e for errs in form.errors.values() for e in errs))
    return redirect('telephony:settings')


@login_required
@require_POST
def extension_delete(request, pk, ext_pk):
    _require_manager(request)
    ext = get_object_or_404(TelephonyExtension, pk=ext_pk, connection_id=pk)
    _audit(request, f'Extension {ext.address} unmapped from {ext.user}', object_type='telephony.TelephonyExtension',
           object_id=ext.pk)
    ext.delete()
    messages.success(request, 'Extension removed. Its calls are kept.')
    return redirect('telephony:settings')
