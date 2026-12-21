"""
AI model profiles and customer AI policies for Ticket AI Assist.

Security administrators only. API keys are write-only: a key typed here is
sealed to the AI gateway's public key at once and can't be shown again, by
this page or anything else in the web app. An Ollama profile's address
reaches the gateway only after a protected change approves it.
"""
from __future__ import annotations

from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required, user_passes_test
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from core.safe_redirect import redirect_to_current_path

from audit.models import AuditLog
from core.credential_destination import DestinationBoundSecretsMixin, audit_destination_change
from core.models import Organization

from .models import AIBusinessPolicy, AIInstallationSettings, AIModelProfile
from .services import budget, gateway_keys


def _admin(user):
    return user.is_authenticated and user.is_active and user.is_superuser


class ProfileForm(DestinationBoundSecretsMixin, forms.ModelForm):
    api_key = forms.CharField(required=False, widget=forms.PasswordInput(render_value=False),
                              help_text='Write-only. Leave blank to keep the stored key '
                                        '(re-enter it if you change the provider or address).')
    clear_key = forms.BooleanField(required=False, label='Remove the stored key')
    # 51.149: the stored key is only used with the provider and address it
    # was saved for.
    DESTINATION_FIELDS = ('provider', 'base_url')
    DESTINATION_SECRETS = {'api_key': 'api_key'}

    def stored_secret_flags(self, fields):
        return {'api_key': bool(self.instance.sealed_api_key)} if 'api_key' in fields else {}

    def _destination_after(self, cleaned_data):
        # A cloud provider's address is fixed (gateway.CLOUD_ORIGINS); only
        # an Ollama profile is sent to its base URL.
        after = super()._destination_after(cleaned_data)
        if cleaned_data.get('provider') != 'ollama':
            after.pop('base_url', None)
        return after

    class Meta:
        model = AIModelProfile
        fields = ['name', 'provider', 'model', 'enabled', 'economical', 'base_url', 'credential_owner',
                  'owner_organization', 'owner_user', 'assigned_organizations', 'input_price_per_1k',
                  'output_price_per_1k', 'max_output_tokens']

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        from tech_access.resolver import is_technician
        self.fields['owner_user'].queryset = get_user_model().objects.filter(
            pk__in=[u.pk for u in get_user_model().objects.filter(is_active=True) if is_technician(u)])
        for f in self.fields.values():
            f.widget.attrs.setdefault('class', 'form-check-input' if isinstance(f.widget, forms.CheckboxInput)
                                      else 'form-select' if isinstance(f.widget, (forms.Select, forms.SelectMultiple))
                                      else 'form-control')

    def clean(self):
        c = super().clean()
        owner = c.get('credential_owner')
        if owner == AIModelProfile.OWNER_COMPANY and not c.get('owner_organization'):
            self.add_error('owner_organization', 'A company key belongs to one customer.')
        if owner == AIModelProfile.OWNER_TECHNICIAN and not c.get('owner_user'):
            self.add_error('owner_user', "A technician key names the technician.")
        if c.get('provider') == 'ollama' and not c.get('base_url'):
            self.add_error('base_url', 'Ollama needs its address.')
        if c.get('clear_key'):
            self._compute_destination_changes(c)   # the stored key is removed, not reused
        else:
            self._refuse_stored_secrets_at_new_destination(c)
        return c


class PolicyForm(forms.ModelForm):
    class Meta:
        model = AIBusinessPolicy
        fields = ['ai_excluded', 'analysis_enabled', 'compare_enabled', 'allowed_profiles', 'default_profile',
                  'allow_technician_credentials', 'local_only', 'daily_budget_cents', 'monthly_budget_cents',
                  'history_retention_days',
                  # AI Troubleshoot
                  'troubleshoot_enabled', 'primary_profile', 'secondary_profile', 'multi_model_enabled',
                  'model_routing', 'troubleshoot_daily_runs', 'troubleshoot_technician_daily_runs',
                  # Information-sharing rules
                  'share_ticket_text', 'share_device_data', 'share_network_identifiers', 'share_contact_data',
                  'share_kb_titles',
                  # Customer sentiment (56.10)
                  'sentiment_excluded']

    KEEP_WHEN_OMITTED = ('model_routing', 'troubleshoot_daily_runs', 'troubleshoot_technician_daily_runs')

    def clean(self):
        c = super().clean()
        for name in self.KEEP_WHEN_OMITTED:  # an older form post leaves these as they were
            if c.get(name) in (None, ''):
                c[name] = getattr(self.instance, name)
        allowed = set(c.get('allowed_profiles') or [])
        for name in ('primary_profile', 'secondary_profile'):
            p = c.get(name)
            if p is not None and p not in allowed and p.credential_owner != AIModelProfile.OWNER_TECHNICIAN:
                self.add_error(name, 'Choose one of the allowed profiles.')
        if c.get('primary_profile') and c.get('primary_profile') == c.get('secondary_profile'):
            self.add_error('secondary_profile', 'The secondary model must differ from the primary.')
        if c.get('multi_model_enabled') and not (c.get('primary_profile') and c.get('secondary_profile')):
            self.add_error('multi_model_enabled', 'Multi-model analysis needs a primary and a secondary model.')
        return c

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        for name in self.KEEP_WHEN_OMITTED:
            self.fields[name].required = False
        for f in self.fields.values():
            f.widget.attrs.setdefault('class', 'form-check-input' if isinstance(f.widget, forms.CheckboxInput)
                                      else 'form-select' if isinstance(f.widget, (forms.Select, forms.SelectMultiple))
                                      else 'form-control')


class InstallationForm(forms.ModelForm):
    """Installation-wide AI settings: the monthly cap across all customers
    and AI Troubleshoot's read-only command allowlist."""
    class Meta:
        model = AIInstallationSettings
        fields = ['monthly_budget_cents', 'docs_ai_daily_requests', 'high_impact_second_approver',
                  'sentiment_enabled', 'sentiment_notify', 'command_allowlist']
        labels = {'monthly_budget_cents': 'Installation-wide monthly AI budget (cents)',
                  'docs_ai_daily_requests': 'Documentation AI requests per customer per day',
                  'high_impact_second_approver': 'Second approver for high-impact AI actions',
                  'sentiment_enabled': 'Customer sentiment (OPTIONAL AI)',
                  'sentiment_notify': 'Customer sentiment: notify the assigned technician',
                  'command_allowlist': 'Read-only command allowlist (AI Troubleshoot)'}
        widgets = {'command_allowlist': forms.Textarea(attrs={'rows': 6, 'class': 'form-control font-monospace',
                                                              'placeholder': 'Get-Service *\nipconfig /all\n'
                                                                             'df -h*'})}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        for name in ('monthly_budget_cents', 'docs_ai_daily_requests'):
            self.fields[name].widget.attrs.setdefault('class', 'form-control')
        for name in ('high_impact_second_approver', 'sentiment_enabled', 'sentiment_notify'):
            self.fields[name].widget.attrs.setdefault('class', 'form-check-input')

    def clean_command_allowlist(self):
        from .services.troubleshoot_result import allowlist_errors
        text = self.cleaned_data.get('command_allowlist') or ''
        errors = allowlist_errors(text)
        if errors:
            raise forms.ValidationError(errors)
        return text


def _installation_usage():
    used, cap = budget.installation_usage()
    return {'used_cents': round(used / 100, 2), 'cap_cents': None if cap is None else cap // 100,
            'remaining_cents': None if cap is None else round(max(0, cap - used) / 100, 2),
            'exhausted': bool(budget.installation_refusal())}


def _status():
    configured = gateway_keys.configured()
    mode = gateway_keys.mode()
    if not configured:
        text = 'No gateway key pair yet: run manage.py ai_gateway_keygen. API keys cannot be stored until then.'
    elif mode == 'worker':
        text = ('Isolated: provider keys are opened only by the AI gateway worker, which runs without the '
                'vault master key.')
    else:
        text = ('Not isolated: the web app opens provider keys itself (AI_GATEWAY_MODE=in_process). Set '
                'AI_GATEWAY_MODE=worker and run the ai_gateway_worker service to isolate them.')
    return {'configured': configured, 'mode': mode, 'text': text}


@login_required
@user_passes_test(_admin)
def profiles(request):
    edit_id = request.GET.get('edit', '')
    edit = AIModelProfile.objects.filter(pk=edit_id).first() if edit_id.isdigit() else None
    if request.method == 'POST' and request.POST.get('action') == 'profile':
        pk = request.POST.get('pk', '')
        edit = AIModelProfile.objects.filter(pk=pk).first() if pk.isdigit() else None
        form = ProfileForm(request.POST, instance=edit)
        if form.is_valid():
            before = edit.base_url if edit else None
            profile = form.save(commit=False)
            try:
                if form.cleaned_data.get('clear_key'):
                    profile.sealed_api_key = ''
                elif form.cleaned_data.get('api_key'):
                    profile.set_api_key(form.cleaned_data['api_key'])
            except gateway_keys.GatewayKeyError as e:
                messages.error(request, str(e))
                return redirect_to_current_path(request)
            if before is not None and before != profile.base_url:
                # A new address is unapproved until a protected change says otherwise.
                profile.approved_destination, profile.local_approved = '', False
            profile.save()
            form.save_m2m()
            audit_destination_change(request, profile, getattr(form, 'destination_changes', None),
                                     'ai_model_profile', organization=None)
            AuditLog.log(user=request.user, action='update' if edit else 'create', object_type='ai_model_profile',
                         object_id=profile.pk, object_repr=profile.name, description=f'AI profile {profile.name} saved',
                         extra_data={'provider': profile.provider, 'model': profile.model,
                                     'key_changed': bool(form.cleaned_data.get('api_key') or form.cleaned_data.get('clear_key'))})
            messages.success(request, f'{profile.name} saved.')
            return redirect_to_current_path(request)
    else:
        form = ProfileForm(instance=edit)
    settings_row = AIInstallationSettings.load()
    if request.method == 'POST' and request.POST.get('action') == 'installation':
        # Read before binding: validating the form writes the new values to the row.
        before = settings_row.monthly_budget_cents
        before_docs = settings_row.docs_ai_daily_requests
        before_second = settings_row.high_impact_second_approver
        before_sentiment = settings_row.sentiment_enabled
        before_sentiment_notify = settings_row.sentiment_notify
        install_form = InstallationForm(request.POST, instance=settings_row)
        if install_form.is_valid():
            row = install_form.save(commit=False)
            row.updated_by = request.user
            if row.sentiment_enabled and not before_sentiment:
                # Only messages written from now on are analysed (56.10).
                from django.utils import timezone
                row.sentiment_enabled_at = timezone.now()
            row.save()
            from .services.troubleshoot_result import parse_allowlist
            AuditLog.log(user=request.user, action='update', object_type='psa_ai.AIInstallationSettings',
                         object_id=row.pk, object_repr='AI installation settings',
                         description='Installation-wide AI settings saved',
                         extra_data={'monthly_budget_cents': row.monthly_budget_cents, 'before': before,
                                     'allowlist_patterns': len(parse_allowlist(row.command_allowlist)),
                                     'docs_ai_daily_requests': row.docs_ai_daily_requests,
                                     'docs_ai_daily_requests_before': before_docs,
                                     'high_impact_second_approver': row.high_impact_second_approver,
                                     'high_impact_second_approver_before': before_second,
                                     'sentiment_enabled': row.sentiment_enabled,
                                     'sentiment_enabled_before': before_sentiment,
                                     'sentiment_notify': row.sentiment_notify,
                                     'sentiment_notify_before': before_sentiment_notify})
            if row.sentiment_enabled != before_sentiment:
                AuditLog.log(user=request.user, action='update', object_type='psa_ai.AIInstallationSettings',
                             object_id=row.pk, object_repr='Customer sentiment (OPTIONAL AI)',
                             description=('Customer sentiment turned on' if row.sentiment_enabled
                                          else 'Customer sentiment turned off'),
                             path=request.path,
                             extra_data={'sentiment_enabled': row.sentiment_enabled,
                                         'sentiment_notify': row.sentiment_notify})
            messages.success(request, 'Installation-wide AI settings saved.')
            return redirect_to_current_path(request)
    else:
        install_form = InstallationForm(instance=settings_row)
    if request.method == 'POST' and request.POST.get('action') == 'approve_destination':
        from tech_access.services import propose_destination
        profile = get_object_or_404(AIModelProfile, pk=request.POST.get('pk'), provider='ollama')
        try:
            change = propose_destination(profile, request.user, request)
            messages.warning(request, f'Protected change #{change.pk} created. Confirm it under Settings → '
                                      'Security → Technician Access; a second administrator approves it.')
        except ValueError as e:
            messages.error(request, str(e))
        return redirect_to_current_path(request)
    return render(request, 'psa_ai/profiles.html', {
        'profiles': AIModelProfile.objects.prefetch_related('assigned_organizations'),
        'form': form, 'edit': edit, 'gateway': _status(),
        'install_form': install_form, 'install_usage': _installation_usage(),
        'organizations': Organization.objects.filter(is_active=True).order_by('name'),
        'policies': {p.organization_id: p for p in AIBusinessPolicy.objects.prefetch_related('allowed_profiles')},
    })


@login_required
@user_passes_test(_admin)
def policy(request, org_id):
    org = get_object_or_404(Organization, pk=org_id)
    instance = AIBusinessPolicy.objects.filter(organization=org).first() or AIBusinessPolicy(organization=org)
    form = PolicyForm(request.POST or None, instance=instance)
    if request.method == 'POST' and form.is_valid():
        p = form.save()
        AuditLog.log(user=request.user, action='update', organization=org, object_type='ai_business_policy',
                     object_id=p.pk, object_repr=f'AI policy for {org.name}', description=f'AI policy for {org.name} saved',
                     extra_data={'analysis': p.analysis_enabled, 'compare': p.compare_enabled,
                                 'excluded': p.ai_excluded, 'troubleshoot': p.troubleshoot_enabled,
                                 'multi_model': p.multi_model_enabled, 'routing': p.model_routing,
                                 'primary': p.primary_profile_id, 'secondary': p.secondary_profile_id,
                                 'monthly_budget_cents': p.monthly_budget_cents,
                                 'sharing': {'ticket_text': p.share_ticket_text, 'device_data': p.share_device_data,
                                             'network_identifiers': p.share_network_identifiers,
                                             'contact_data': p.share_contact_data, 'kb_titles': p.share_kb_titles},
                                 'local_only': p.local_only, 'budget_cents': p.daily_budget_cents,
                                 'history_retention_days': p.history_retention_days,
                                 'sentiment_excluded': p.sentiment_excluded,
                                 'profiles': list(p.allowed_profiles.values_list('pk', flat=True))})
        messages.success(request, f'AI policy for {org.name} saved.')
        return redirect('psa_ai:profiles')
    return render(request, 'psa_ai/policy.html', {'form': form, 'organization': org,
                                                  'install_usage': _installation_usage()})


# --- technicians' own keys ----------------------------------------------------
# A technician may add a cloud model profile on their own provider account.
# It is usable only by them, only on customers whose AI policy allows
# technicians' own keys (and never under a local-only policy). The key is
# sealed exactly like an administrator's and can't be shown again.

class OwnKeyForm(forms.ModelForm):
    api_key = forms.CharField(required=False, widget=forms.PasswordInput(render_value=False),
                              help_text='Write-only. Leave blank to keep the stored key.')

    class Meta:
        model = AIModelProfile
        fields = ['provider', 'model', 'enabled', 'input_price_per_1k', 'output_price_per_1k', 'max_output_tokens']
        labels = {'input_price_per_1k': 'Input price (1/100 ¢ per 1k tokens)',
                  'output_price_per_1k': 'Output price (1/100 ¢ per 1k tokens)'}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields['provider'].choices = [c for c in AIModelProfile.PROVIDER_CHOICES if c[0] != 'ollama']
        for f in self.fields.values():
            f.widget.attrs.setdefault('class', 'form-check-input' if isinstance(f.widget, forms.CheckboxInput)
                                      else 'form-select' if isinstance(f.widget, forms.Select)
                                      else 'form-control')

    def clean_model(self):
        import re
        model = (self.cleaned_data.get('model') or '').strip()
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,99}', model):
            raise forms.ValidationError('Use the provider\'s model ID, for example claude-haiku-5-5.')
        return model

    def clean(self):
        c = super().clean()
        if not self.instance.pk and not c.get('api_key'):
            self.add_error('api_key', 'A new profile needs its API key.')
        return c


def _own_name(user, model, exclude_pk=None):
    base = f'{user.get_username()} · {model}'[:90]
    name, n = base, 2
    while AIModelProfile.objects.filter(name=name).exclude(pk=exclude_pk).exists():
        name, n = f'{base} ({n})', n + 1
    return name


def _assigned_org_ids(user):
    from django.db.models import Q
    from tech_access.models import AccessAssignment
    return set(AccessAssignment.objects.live().filter(Q(user=user) | Q(group__members=user))
               .values_list('organization_id', flat=True))


@login_required
def own_keys(request):
    from core.ai_gate import ai_features_enabled
    from tech_access.resolver import is_technician
    # Technicians, plus superusers (a key they add is still usable only on
    # tickets where technician access lets them run analysis).
    if not (is_technician(request.user) or request.user.is_superuser):
        raise Http404
    mine = AIModelProfile.objects.filter(credential_owner=AIModelProfile.OWNER_TECHNICIAN, owner_user=request.user)
    edit = mine.filter(pk=request.GET.get('edit') or request.POST.get('pk') or 0).first()
    form = OwnKeyForm(instance=edit)
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'delete' and edit:
            AuditLog.log(user=request.user, action='delete', object_type='ai_model_profile', object_id=edit.pk,
                         object_repr=edit.name, description=f'Own AI key {edit.name} deleted')
            edit.delete()
            messages.success(request, 'Profile and key deleted.')
            return redirect_to_current_path(request)
        if action == 'save':
            form = OwnKeyForm(request.POST, instance=edit)
            if form.is_valid():
                profile = form.save(commit=False)
                profile.credential_owner, profile.owner_user = AIModelProfile.OWNER_TECHNICIAN, request.user
                profile.owner_organization, profile.base_url = None, ''
                profile.approved_destination, profile.local_approved, profile.economical = '', False, False
                profile.name = _own_name(request.user, profile.model, exclude_pk=profile.pk)
                try:
                    if form.cleaned_data.get('api_key'):
                        profile.set_api_key(form.cleaned_data['api_key'])
                except gateway_keys.GatewayKeyError as e:
                    messages.error(request, str(e))
                    return redirect_to_current_path(request)
                created = profile.pk is None
                profile.save()
                AuditLog.log(user=request.user, action='create' if created else 'update',
                             object_type='ai_model_profile', object_id=profile.pk, object_repr=profile.name,
                             description=f'Own AI key {profile.name} saved',
                             extra_data={'provider': profile.provider, 'model': profile.model,
                                         'key_changed': bool(form.cleaned_data.get('api_key'))})
                messages.success(request, f'{profile.name} saved.')
                return redirect_to_current_path(request)
    return render(request, 'psa_ai/own_keys.html', {
        'profiles': mine.order_by('name'), 'form': form, 'edit': edit, 'gateway': _status(),
        'ai_enabled': ai_features_enabled(),
        'allowing': Organization.objects.filter(
            pk__in=_assigned_org_ids(request.user), ai_policy__allow_technician_credentials=True,
            ai_policy__local_only=False).order_by('name'),
    })
