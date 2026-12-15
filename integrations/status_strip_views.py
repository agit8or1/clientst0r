"""152.13 / 152.14 endpoints: the dashboard integration strip refresh, its
per-user preferences, and the per-connection management portal link editor.

None of these calls a provider: the strip reads stored health only
(integrations.status_strip); the editor validates and stores an address.
"""
import json

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from audit.guard import audited_change

from . import health_overview as ho, portal_links, status_strip


def _payload(request):
    ctx = status_strip.build_strip(request)
    strip = ctx['strip']
    html = render_to_string('integrations/_status_strip_body.html', ctx, request=request)
    return {
        'html': html,
        'count': len(strip.get('items', [])),
        'problems': strip.get('counts', {}).get('problems', 0),
        'refresh_seconds': status_strip.REFRESH_SECONDS,
    }


@login_required
@never_cache
@require_GET
def strip_json(request):
    """The strip body for the 60-second refresh (stored health only)."""
    if not status_strip.gate_strip(request):
        return JsonResponse({'error': 'Integration status is shown to MSP staff with integration access.'},
                            status=403)
    return JsonResponse(_payload(request))


@login_required
@never_cache
@require_POST
def strip_prefs(request):
    """Save the user's strip preferences (JSON body or form fields)."""
    if not status_strip.gate_strip(request):
        return JsonResponse({'error': 'Not allowed.'}, status=403)
    if (request.content_type or '').startswith('application/json'):
        try:
            data = json.loads(request.body or b'{}')
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({'error': 'Invalid JSON.'}, status=400)
        if not isinstance(data, dict):
            return JsonResponse({'error': 'Expected an object.'}, status=400)
    else:
        data = {}
        for flag in ('visible', 'icons_only', 'problems_only'):
            if flag in request.POST:
                data[flag] = request.POST.get(flag)
        for lst in ('pinned', 'order', 'hidden'):
            if lst in request.POST:
                data[lst] = request.POST.getlist(lst)
    prefs = status_strip.save_prefs(request.user, data)
    out = _payload(request)
    out['prefs'] = prefs
    return JsonResponse(out)


# ---------------------------------------------------------------------------
# 152.14 portal link editor
# ---------------------------------------------------------------------------

class PortalLinkForm(forms.Form):
    management_portal_url = forms.CharField(
        label='Management portal URL', required=False, max_length=portal_links.MAX_URL,
        widget=forms.URLInput(attrs={'class': 'form-control', 'placeholder': 'https://console.example.com/'}),
        help_text=portal_links.PORTAL_URL_HELP)
    allow_http = forms.BooleanField(
        label='Allow plain http (an appliance on your own network)', required=False,
        help_text='Only for a private address or a local host name. Anything on the internet needs https.')

    def __init__(self, *args, secrets=(), **kwargs):
        self._secrets = secrets
        super().__init__(*args, **kwargs)

    def clean(self):
        data = super().clean()
        if 'management_portal_url' in data:
            try:
                data['management_portal_url'] = portal_links.validate_portal_url(
                    data['management_portal_url'], allow_http=bool(data.get('allow_http')),
                    secrets=self._secrets)
            except ValidationError as exc:
                self.add_error('management_portal_url', exc)
        return data


def _editable(request, source_key, pk):
    if portal_links.FIELD_BY_SOURCE.get(source_key) != 'management_portal_url':
        raise Http404
    if not status_strip._is_staff(request.user):
        raise PermissionDenied('Integration settings are shown to MSP staff only.')
    try:
        source, conn = ho.find(request, source_key, pk)
    except LookupError:
        raise Http404
    if not status_strip.can_manage(request, source_key, conn):
        raise PermissionDenied('You may not change this connection\'s settings.')
    return source, conn


@login_required
@require_http_methods(['GET', 'POST'])
@audited_change('integration_settings_change')
def portal_link_edit(request, source, pk):
    """Set or clear one connection's management portal address. Changing it
    is an audited integration settings change (settings_audit records the
    field name)."""
    src, conn = _editable(request, source, pk)
    secrets = portal_links._secrets_of(conn)
    current = conn.management_portal_url or ''
    if request.method == 'POST':
        form = PortalLinkForm(request.POST, secrets=secrets)
        if form.is_valid():
            conn.management_portal_url = form.cleaned_data['management_portal_url']
            conn.save(update_fields=['management_portal_url'])
            status_strip.invalidate(request)
            messages.success(request, 'Management portal link saved.' if conn.management_portal_url
                             else 'Management portal link cleared; the provider default is used.')
            return redirect('integrations:portal_link_edit', source, pk)
    else:
        form = PortalLinkForm(initial={'management_portal_url': current,
                                       'allow_http': current.lower().startswith('http://')})
    effective = portal_links.resolve(source, conn)
    return render(request, 'integrations/portal_link_form.html', {
        'form': form, 'source': src, 'conn': conn, 'name': ho._name(src, conn),
        'provider': src.provider(conn) or src.group, 'effective': effective,
        'detail_url': src.detail_url(conn),
    })
