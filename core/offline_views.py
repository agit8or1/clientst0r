"""Offline access (roadmap 21.1): the administrator's setting, browser
enrolment for managed devices, and the reconnect check the device runs.

The policy itself lives in core/offline_pages.py.

* ``settings_offline`` — Settings → Security → Offline access (superusers):
  the mode (off / technicians' browsers / approved browsers only), the
  retention period, and the enrolled browsers to approve or revoke. Every
  change is audited.
* ``device_request`` — a technician asks for offline access on the browser
  they are using (Field Mode). The browser gets a random enrolment token in
  an HttpOnly cookie; only its SHA-256 is stored. Nothing is enabled until a
  superuser approves the request.
* ``offline_check`` — on reconnect the device posts the paths of its saved
  pages; the answer says whether offline access is still on for this
  browser, the current keys and a fresh binding token, and which of the
  paths the user may still open. The device deletes the rest.
"""
from __future__ import annotations

import json
import secrets

from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from audit.models import AuditLog

from . import offline_pages
from .models import OfflineDevice, SystemSetting
from core.client_ip import get_client_ip


def _is_superuser(user):
    return user.is_authenticated and user.is_superuser


def _ip(request):
    return get_client_ip(request)


def _audit(request, action, description, *, object_type='core.SystemSetting', object_id=None, repr_='', extra=None):
    AuditLog.log(user=request.user, action=action, object_type=object_type, object_id=object_id,
                 object_repr=repr_ or description[:200], description=description,
                 ip_address=_ip(request), path=request.path, extra_data=extra or {})


@login_required
@user_passes_test(_is_superuser)
def settings_offline(request):
    settings = SystemSetting.get_settings()
    if request.method == 'POST':
        action = request.POST.get('action') or 'save'
        if action == 'save':
            mode = request.POST.get('offline_mode') or 'off'
            if mode not in offline_pages.MODES:
                messages.error(request, 'Choose one of the offered modes.')
                return redirect('core:settings_offline')
            try:
                hours = int(request.POST.get('offline_retention_hours') or '')
            except ValueError:
                hours = 0
            if not 1 <= hours <= offline_pages.RETENTION_MAX:
                messages.error(request, f'The retention period must be 1 to {offline_pages.RETENTION_MAX} hours.')
                return redirect('core:settings_offline')
            before = {'offline_mode': settings.offline_mode,
                      'offline_retention_hours': settings.offline_retention_hours}
            after = {'offline_mode': mode, 'offline_retention_hours': hours}
            if before != after:
                SystemSetting.objects.filter(pk=settings.pk).update(**after)
                SystemSetting.forget_request_copy()
                _audit(request, 'update',
                       f'Offline access set to "{mode}", retention {hours} h',
                       object_id=settings.pk, repr_='Offline access settings',
                       extra={'event': 'offline_settings', 'before': before, 'after': after})
            messages.success(request, 'Offline access settings saved.')
            return redirect('core:settings_offline')
        if action in ('approve', 'revoke', 'delete'):
            device = get_object_or_404(OfflineDevice, pk=request.POST.get('device'))
            label = f'{device.label} ({device.user.username})'
            if action == 'delete':
                pk = device.pk
                device.delete()
                _audit(request, 'delete', f'Removed offline browser enrolment {label}',
                       object_type='core.OfflineDevice', object_id=pk, repr_=label,
                       extra={'event': 'offline_device_delete'})
                messages.success(request, f'Removed {label}.')
            else:
                device.status = OfflineDevice.APPROVED if action == 'approve' else OfflineDevice.REVOKED
                device.decided_at, device.decided_by = timezone.now(), request.user
                device.save(update_fields=['status', 'decided_at', 'decided_by'])
                verb = 'Approved' if action == 'approve' else 'Revoked'
                _audit(request, 'update', f'{verb} offline access for browser {label}',
                       object_type='core.OfflineDevice', object_id=device.pk, repr_=label,
                       extra={'event': f'offline_device_{action}', 'user_id': device.user_id})
                messages.success(request, f'{verb} {label}.')
            return redirect('core:settings_offline')
        messages.error(request, 'Unknown action.')
        return redirect('core:settings_offline')

    devices = OfflineDevice.objects.select_related('user', 'decided_by').order_by('status', '-requested_at')
    return render(request, 'core/settings_offline.html', {
        'settings': settings,
        'modes': settings.OFFLINE_MODES,
        'retention_max': offline_pages.RETENTION_MAX,
        'devices': devices,
        'pending_count': sum(1 for d in devices if d.status == OfflineDevice.PENDING),
        'current_tab': 'offline',
    })


@login_required
@require_POST
def device_request(request):
    """A technician asks for offline access on this browser (managed mode)."""
    from psa.visibility import is_msp_staff
    if not is_msp_staff(request.user):
        messages.error(request, 'Offline access is available to MSP technicians only.')
        return redirect('psa:field_home')
    current = offline_pages.device_for(request)
    if current is not None and current.status in (OfflineDevice.PENDING, OfflineDevice.APPROVED):
        messages.info(request, 'This browser already has a request ("%s", %s).'
                      % (current.label, current.get_status_display().lower()))
        return redirect('psa:field_home')
    label = (request.POST.get('label') or '').strip()[:80] or 'Browser'
    token = secrets.token_urlsafe(32)
    device = OfflineDevice.objects.create(
        user=request.user, label=label, token_hash=offline_pages.hash_device_token(token),
        user_agent=(request.META.get('HTTP_USER_AGENT') or '')[:255])
    _audit(request, 'create', f'Requested offline access for browser "{label}"',
           object_type='core.OfflineDevice', object_id=device.pk, repr_=f'{label} ({request.user.username})',
           extra={'event': 'offline_device_request'})
    messages.success(request, 'Request sent. An administrator approves it in Settings → Offline access; '
                              'until then nothing is kept on this browser.')
    response = redirect('psa:field_home')
    response.set_cookie(offline_pages.DEVICE_COOKIE, token, max_age=offline_pages.DEVICE_COOKIE_AGE,
                        httponly=True, secure=request.is_secure(), samesite='Lax', path='/')
    return response


def _path_permitted(request, path):
    if not offline_pages.path_allowed(path):
        return False
    m = offline_pages.TICKET_PATH.match(path)
    if not m:
        return True
    from psa.views import _scoped_ticket_qs
    return _scoped_ticket_qs(request).filter(ticket_number=m.group(1)).exists()


@login_required
@require_POST
def offline_check(request):
    """POST JSON {"paths": [...]} → the current offline state for this
    browser and which saved paths may stay."""
    st = offline_pages.state(request)
    try:
        payload = json.loads(request.body or b'{}')
    except (ValueError, UnicodeDecodeError):
        payload = {}
    paths = payload.get('paths') if isinstance(payload, dict) else None
    if not isinstance(paths, list):
        paths = []
    paths = [p for p in paths if isinstance(p, str)][:offline_pages.MAX_PAGES]
    allowed = []
    if st.enabled:
        allowed = [p for p in paths if _path_permitted(request, p)]
        if st.device is not None:
            OfflineDevice.objects.filter(pk=st.device.pk).update(last_seen_at=timezone.now())
    return JsonResponse({
        'enabled': st.enabled, 'reason': st.reason,
        'page_key': st.page_key if st.enabled else 'anon',
        'user_key': st.user_key, 'session_key': st.session_key if st.enabled else '',
        'retention': st.retention_seconds,
        'binding': offline_pages.issue_binding(request),
        'allowed': allowed,
    })
