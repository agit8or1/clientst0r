"""119.6 additions to the intelligence source pages (119.4's
views_sources.py keeps the list, detail, settings and connection test):

    /threat-exposure/intel/sources/add/          an administrator-defined source: a
                                                 self-hosted mirror read by one of the
                                                 registered fetchers that accept custom
                                                 sources (KEV JSON, NVD-compatible API, EPSS
                                                 file, CVE List layout; news fetchers can opt
                                                 in). Created disabled. Needs
                                                 threat_manage_intel_sources everywhere.
    /threat-exposure/intel/sources/<pk>/run/     "Run now" (POST): queued for the next feed job
                                                 pass; the page makes no outside call. Needs
                                                 threat_run_sync everywhere.

Both 404 while "Threat intelligence" is off, are audited, and never touch
the network.
"""
from __future__ import annotations

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from audit.guard import audited_change
from core import safe_http

from . import access, audit
from . import http as ti_http
from .feeds import registry as feed_registry
from .models import IntelSource
from .sources import builtin, registry
from .views_sources import AUDIT_OP, SOURCES_PERM, _intel_on

RUN_PERM = access.INTEL_RUN_SYNC_PERM


class CustomSourceForm(forms.ModelForm):
    fetcher = forms.ChoiceField(label='Format', help_text='The fetcher that reads this source (the same format as '
                                                         'the public feed it mirrors).')
    credential_value = forms.CharField(required=False, label='API key or token', strip=True,
                                       widget=forms.PasswordInput(render_value=False, attrs={'autocomplete': 'off'}),
                                       help_text='Optional. Stored encrypted and never shown again.')

    class Meta:
        model = IntelSource
        fields = ['key', 'label', 'url', 'auth_mode', 'category', 'trust_level', 'priority', 'poll_interval_minutes',
                  'rate_limit_per_minute', 'terms_url', 'licence', 'attribution', 'note']
        widgets = {'note': forms.Textarea(attrs={'rows': 2})}
        help_texts = {'key': 'Short identifier (letters, digits, hyphens).'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.choices = {k: (label, kind) for k, label, kind in feed_registry.custom_fetchers()}
        self.fields['fetcher'].choices = [(k, v[0]) for k, v in self.choices.items()]
        self.fields['trust_level'].initial = 'medium'
        self.fields['priority'].initial = 150

    def clean_key(self):
        key = self.cleaned_data['key'].strip().lower()
        if key in builtin.BUILTIN_BY_KEY or key in registry.fetchers():
            raise ValidationError('This key is reserved for a built-in source.')
        return key

    def clean_url(self):
        url = self.cleaned_data['url']
        try:
            ti_http.validate(url)
        except safe_http.UnsafeURLError as exc:
            raise ValidationError(f'This address is not allowed: {exc}') from None
        return url

    def clean_priority(self):
        value = self.cleaned_data.get('priority')
        if value is not None and not 0 <= value <= 1000:
            raise ValidationError('Between 0 and 1000 (lower wins when sources disagree).')
        return value

    def clean_rate_limit_per_minute(self):
        value = self.cleaned_data.get('rate_limit_per_minute')
        if value is not None and not 1 <= value <= 600:
            raise ValidationError('Between 1 and 600 requests per minute.')
        return value

    def clean_credential_value(self):
        value = self.cleaned_data.get('credential_value') or ''
        if any(c in value for c in '\r\n'):
            raise ValidationError('A credential cannot contain line breaks.')
        return value


@access.require_install_perm(SOURCES_PERM)
@audited_change(AUDIT_OP)
def source_add(request):
    _intel_on()
    form = CustomSourceForm(request.POST or None)
    if not form.fields['fetcher'].choices:
        messages.info(request, 'No registered fetcher accepts a custom source yet.')
    if request.method == 'POST' and form.is_valid():
        src = form.save(commit=False)
        fetcher = form.cleaned_data['fetcher']
        src.kind = form.choices[fetcher][1]
        src.enabled = False
        src.is_builtin = False
        src.checkpoint = {'fetcher': fetcher}
        src.credential = form.cleaned_data.get('credential_value') or ''
        src.updated_by = request.user
        src.save()
        audit.record(request.user, 'create', src, f'Custom intelligence source {src.label} added (disabled)',
                     event='threat_intel_source_added', request=request,
                     extra={'fetcher': fetcher, 'url': src.url, 'credential': '[set]' if src.credential else ''})
        messages.success(request, f'{src.label} added, disabled. Enable it when you want it fetched.')
        return redirect('threat_exposure:ti_source', src.pk)
    return render(request, 'threat_exposure/sources/add.html', {'form': form})


@require_POST
@access.require_install_perm(RUN_PERM)
@audited_change(AUDIT_OP)
def source_run(request, pk):
    _intel_on()
    src = get_object_or_404(IntelSource, pk=pk)
    if not src.enabled:
        messages.error(request, f'{src.label} is disabled: enable it first (consent to the outbound traffic).')
    elif registry.fetcher_for(src) is None:
        raise Http404('No fetcher is registered for this source.')
    else:
        feed_registry.request_run(src, request.user)
        audit.record(request.user, 'update', src, f'Intelligence source {src.label}: run requested',
                     event='threat_intel_source_run_requested', request=request)
        messages.success(request, f'{src.label} runs on the next pass of the vulnerability feed job (needs '
                                  f'"Vulnerability feeds" on). Nothing is fetched while this page loads.')
    return redirect('threat_exposure:ti_source', src.pk)
