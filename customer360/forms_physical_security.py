"""116.39 forms.

Every choice list is limited to the customer being edited: its locations,
assets, contacts, vendor accounts (not archived, plus the one already linked),
its own systems, and the vault entries the editing user may see there. A choice
outside those lists fails validation, so a crafted POST cannot link another
customer's records. Vault references the editing user may not see are not
offered and are kept unchanged on save.
"""
from django import forms
from django.db.models import Q

from customer360 import sites
from customer360.forms_sites import _OrgForm
from customer360.models import (AccessControlSystem, AccessDoor, Camera, CustomerVendorAccount,
                                IntrusionAlarmSystem, VideoSurveillanceSystem)
from customer360.validators import validate_web_url
from vault.models import Password


class _PhysForm(_OrgForm):
    """Adds vendor-account, system and vault scoping to _OrgForm."""

    def _scope_fields(self):
        super()._scope_fields()
        self.hidden_vault_fks = {}      # field name -> pk kept unchanged
        self.hidden_vault_m2m = {}      # field name -> [pk] kept unchanged
        visible = sites.credential_choices(self.user, self.organization)
        for name in list(self.fields):
            field = self.fields[name]
            qs = getattr(field, 'queryset', None)
            if qs is None:
                continue
            if qs.model is CustomerVendorAccount:
                current = getattr(self.instance, f'{name}_id', None) if self.instance.pk else None
                field.queryset = (CustomerVendorAccount.objects.filter(organization=self.organization)
                                  .filter(Q(archived=False) | Q(pk=current or 0))
                                  .select_related('vendor').order_by('vendor__name', 'account_number'))
            elif qs.model in (AccessControlSystem, VideoSurveillanceSystem):
                field.queryset = qs.model.objects.filter(organization=self.organization).order_by('name')
            elif qs.model is Password:
                field.queryset = visible
                field.label_from_instance = lambda p: p.title
                if isinstance(field, forms.ModelMultipleChoiceField):
                    current = (set(getattr(self.instance, name).values_list('pk', flat=True))
                               if self.instance.pk else set())
                    shown = set(visible.filter(pk__in=current).values_list('pk', flat=True)) if current else set()
                    self.hidden_vault_m2m[name] = sorted(current - shown)
                else:
                    current = getattr(self.instance, f'{name}_id', None) if self.instance.pk else None
                    if current and not visible.filter(pk=current).exists():
                        self.hidden_vault_fks[name] = current
                        del self.fields[name]

    @property
    def has_hidden_vault(self):
        return bool(self.hidden_vault_fks or any(self.hidden_vault_m2m.values()))

    def _save_m2m(self):
        super()._save_m2m()
        for name, ids in self.hidden_vault_m2m.items():
            if ids:
                getattr(self.instance, name).add(*ids)


class _PortalMixin:
    def clean_admin_portal_url(self):
        return validate_web_url(self.cleaned_data.get('admin_portal_url'))


class AccessControlSystemForm(_PortalMixin, _PhysForm):
    class Meta:
        model = AccessControlSystem
        fields = ['name', 'platform', 'hosting', 'provider_account', 'installer_account', 'monitoring_account',
                  'admin_portal_url', 'admin_credential', 'locations', 'controllers', 'uses_cards', 'uses_fobs',
                  'uses_mobile', 'uses_pin', 'uses_biometric', 'authorized_contacts', 'provisioning_procedure',
                  'deprovisioning_procedure', 'integrations', 'notes']
        labels = {
            'admin_portal_url': 'Admin portal URL', 'admin_credential': 'Admin login (vault entry)',
            'controllers': 'Controllers / panels (assets)', 'provider_account': 'Provider account',
            'installer_account': 'Installer account', 'monitoring_account': 'Monitoring account',
            'authorized_contacts': 'May request badge changes',
        }


class AccessDoorForm(_PhysForm):
    class Meta:
        model = AccessDoor
        fields = ['system', 'name', 'location', 'reader_type', 'controller', 'schedule', 'notes']
        labels = {'system': 'Access control system', 'controller': 'Controller / panel (asset)'}


class VideoSurveillanceSystemForm(_PortalMixin, _PhysForm):
    class Meta:
        model = VideoSurveillanceSystem
        fields = ['name', 'system_type', 'platform', 'provider_account', 'installer_account', 'recorders',
                  'locations', 'retention_days', 'storage', 'remote_viewing', 'viewers', 'exporters',
                  'export_procedure', 'admin_portal_url', 'admin_credential', 'notes']
        labels = {
            'retention_days': 'Retention (days)', 'recorders': 'Recorders / servers (assets)',
            'viewers': 'May view footage', 'exporters': 'May request / export footage',
            'admin_portal_url': 'Admin portal URL', 'admin_credential': 'Admin login (vault entry)',
            'provider_account': 'Provider account', 'installer_account': 'Installer account',
        }


class CameraForm(_PhysForm):
    class Meta:
        model = Camera
        fields = ['system', 'name', 'location', 'placement', 'camera_type', 'asset', 'coverage_notes']
        labels = {'system': 'Video system', 'asset': 'Asset (optional)'}


class IntrusionAlarmSystemForm(_PhysForm):
    class Meta:
        model = IntrusionAlarmSystem
        fields = ['name', 'panel', 'panel_asset', 'panel_location', 'locations', 'monitoring_account',
                  'installer_account', 'account_number', 'zones', 'schedule', 'alarm_codes', 'passcode',
                  'call_list', 'call_order', 'alarm_procedure', 'notes']
        labels = {
            'panel_asset': 'Panel (asset)', 'monitoring_account': 'Monitoring company account',
            'installer_account': 'Installer / service account', 'alarm_codes': 'Alarm codes (vault entries)',
            'passcode': 'Verbal passcode (vault entry)', 'call_list': 'Call list',
        }
