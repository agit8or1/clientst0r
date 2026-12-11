"""116.28 (part) — read-only REST endpoints for the Customer 360 records.

Mounted under ``/api/customer360/`` by api/urls.py with the existing REST API
authentication (API key as a Bearer token, or the web session), pagination,
throttles and organization scoping (api.scoping: ``?organization=<id|slug|all>``,
403 for a customer outside the key's scope).

Access, per request and per row:

* Customer 360 is for MSP staff only (customer360.access). Any other caller,
  including a customer user's API key, gets 403 on every endpoint.
* The key's Permission Level must allow reading customer documentation
  (``assets_view``, which every level holds). The levels exist to cap writes
  and reveals; these endpoints neither write nor reveal.
* Rows are limited to the customers the request may address (api.scoping),
  then to the customers where the user holds the section's own read flags
  (accounts.permission_utils, which also applies a technician's client scope):
  ``assets_view`` for most records, ``monitoring_view`` for domains, host
  names and hosting, ``assets_view`` + ``security_alerts_view`` for security
  controls, ``view_backup_status`` for backup and DR plans — the flags the
  Customer 360 pages use. A row outside that answers 404 on its detail URL.

Secrets are never serialized. Every serializer lists its fields explicitly.
A vault reference (admin login, porting PIN, alarm code, alarm passcode)
appears as ``{"id", "title", "restricted": false}`` only when the caller may
see that vault entry (vault.permissions.visible_passwords), as
``{"restricted": true}`` otherwise, and never with a username or secret.

Writes (create, update, soft delete, archive) for the record types in
customer360.record_types are added by customer360.api_write, which api/urls.py
registers in place of these viewsets; the per-customer export
(customer360.export) reuses these viewsets.
"""
from __future__ import annotations

from datetime import datetime, time

from django.db.models import Prefetch
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from rest_framework import filters, permissions, serializers, viewsets
from rest_framework.exceptions import PermissionDenied, ValidationError

from accounts.permission_utils import filter_by_org_perm
from api.permissions import key_level_label, key_role_allows
from api.scoping import resolve_scope_org_ids

from . import access
from .models import (
    AccessControlSystem, AccessDoor, BackupPlan, BusinessApplication, Camera, CloudService, ContactRole,
    CustomerDomain, CustomerHostname, CustomerProfile, CustomerVendorAccount, DisasterRecoveryPlan,
    HostingService, IntrusionAlarmSystem, PhoneNumber, PhoneSystem, PhoneTrunk, RecoveryObjective,
    SecurityControl, TechnologyRoadmapItem, VideoSurveillanceSystem,
)

# The Permission Level flag every Customer 360 read needs (all levels hold it).
KEY_READ_PERM = 'assets_view'
TRUE_VALUES = ('1', 'true', 'yes', 'on')


class IsCustomer360Reader(permissions.BasePermission):
    """Signed in, MSP staff, and a key level that may read records."""

    def has_permission(self, request, view):
        user = request.user
        if not (user and user.is_authenticated):
            return False
        if not access.is_staff(user):
            raise PermissionDenied('Customer 360 is available to MSP staff only.')
        if not key_role_allows(request, KEY_READ_PERM):
            raise PermissionDenied(
                f"This API key's permission level ({key_level_label(request)}) "
                "does not allow reading Customer 360 records.")
        return True


# -- vault references ---------------------------------------------------------------

def _vault_password_qs():
    from vault.models import Password
    # Non-secret columns only: the encrypted value never leaves the database.
    return Password.objects.only('id', 'organization_id')


def _visible_vault_titles(request, ids):
    """{pk: (organization_id, title)} of the shared vault entries in `ids`
    the caller may see; empty when the key level may not see vault entries."""
    ids = {i for i in ids if i}
    if not ids or not key_role_allows(request, 'vault_view'):
        return {}
    from vault.models import Password
    from vault.permissions import visible_passwords
    qs = visible_passwords(request.user, Password.objects.filter(pk__in=ids, is_personal=False))
    return {pk: (org_id, title) for pk, org_id, title in qs.values_list('pk', 'organization_id', 'title')}


def _vault_ref(pk, org_id, titles):
    if not pk:
        return None
    seen = titles.get(pk)
    if seen is None or seen[0] != org_id:
        return {'restricted': True}
    return {'id': pk, 'title': seen[1], 'restricted': False}


# -- serializers --------------------------------------------------------------------

class C360Serializer(serializers.ModelSerializer):
    """Explicit fields only. `vault_fk` / `vault_m2m` name the vault reference
    fields, rendered through `_vault_ref` and never as raw ids."""
    organization_name = serializers.CharField(source='organization.name', read_only=True)
    vault_fk: tuple = ()
    vault_m2m: tuple = ()

    def row_org_id(self, obj):
        return obj.organization_id

    def to_representation(self, obj):
        data = super().to_representation(obj)
        titles = self.context.get('vault_titles') or {}
        org_id = self.row_org_id(obj)
        for name in self.vault_fk:
            data[name] = _vault_ref(getattr(obj, f'{name}_id'), org_id, titles)
        for name in self.vault_m2m:
            data[name] = [_vault_ref(p.pk, org_id, titles) for p in getattr(obj, name).all()]
        return data


COMMON = ('id', 'organization', 'organization_name', 'created_at', 'updated_at')


class ProfileSerializer(C360Serializer):
    account_manager_name = serializers.SerializerMethodField()

    class Meta:
        model = CustomerProfile
        fields = COMMON + ('dba', 'industry', 'business_type', 'account_manager', 'account_manager_name',
                           'employee_count', 'special_instructions')

    def get_account_manager_name(self, obj):
        user = obj.account_manager
        return (user.get_full_name() or user.username) if user else None


class ContactRoleSerializer(C360Serializer):
    contact_name = serializers.SerializerMethodField()

    class Meta:
        model = ContactRole
        fields = COMMON + ('contact', 'contact_name', 'role')

    def get_contact_name(self, obj):
        return f'{obj.contact.first_name} {obj.contact.last_name}'.strip()


class DomainSerializer(C360Serializer):
    vault_fk = ('credential',)

    class Meta:
        model = CustomerDomain
        # Not listed: the vault entry (rendered as a reference) and the alert
        # bookkeeping keys (expiry_notified_key, cert_expiry_notified_key).
        fields = COMMON + (
            'name', 'internal_name', 'is_archived', 'archived_at', 'ownership', 'registrar',
            'registrar_account_id', 'registrar_portal_url', 'registered_on', 'expires_on', 'auto_renew',
            'dns_host', 'dns_account_id', 'dns_portal_url', 'nameservers', 'dnssec', 'website_host',
            'website_portal_url', 'website_developer', 'website_maintainer', 'cms', 'cms_version', 'cdn_proxy',
            'tls_provider', 'email_host', 'email_portal_url', 'email_filtering', 'spf_record', 'dkim_selectors',
            'dmarc_record', 'mta_sts_mode', 'marketing_platforms', 'delivery_platforms', 'account_ids',
            'responsible_parties', 'notes', 'website_monitors', 'domain_expiration', 'certificate_expiration',
            'discovery_enabled', 'last_discovery_at', 'last_discovery_ok_at')


class HostnameSerializer(C360Serializer):
    class Meta:
        model = CustomerHostname
        fields = COMMON + (
            'fqdn', 'domain', 'is_internal', 'purpose', 'points_to', 'asset', 'hosting_service', 'cloud_service',
            'application', 'tls_provider', 'tls_expires_on', 'owner_contact', 'responsible', 'notes',
            'last_check_at', 'is_archived', 'archived_at')


class HostingServiceSerializer(C360Serializer):
    vault_fk = ('credential',)

    class Meta:
        model = HostingService
        fields = COMMON + (
            'name', 'service_type', 'vendor_account', 'plan', 'account_id', 'control_panel_url', 'server',
            'region', 'renewal_date', 'auto_renew', 'renewal_notice_days', 'backup_responsibility', 'backup_details',
            'backup_plans',
            'domains', 'contacts', 'provider_support', 'notes', 'is_archived', 'archived_at')


class VendorAccountSerializer(C360Serializer):
    vault_fk = ('credential',)
    vendor_name = serializers.CharField(source='vendor.name', read_only=True)

    class Meta:
        model = CustomerVendorAccount
        fields = COMMON + (
            'vendor', 'vendor_name', 'services_provided', 'account_number', 'primary_contact', 'technical_contact',
            'authorized_contacts', 'vendor_primary_contact', 'vendor_technical_contact', 'support_phone',
            'support_email', 'portal_url', 'sla', 'escalation_procedure', 'billing_responsibility',
            'billing_party', 'contract_start', 'contract_end', 'renewal_terms', 'auto_renew',
            'renewal_notice_days', 'locations', 'assets', 'services', 'notes', 'is_active', 'archived',
            'archived_at')


class CloudServiceSerializer(C360Serializer):
    vault_fk = ('credential',)

    class Meta:
        model = CloudService
        fields = COMMON + (
            'platform', 'name', 'tenant_identifier', 'admin_portal_url', 'vendor_account', 'reseller',
            'm365_connection', 'admin_contacts', 'auth_method', 'depends_on', 'backup_coverage',
            'backup_provider', 'data_residency', 'renewal_date', 'billing_cycle', 'auto_renew',
            'renewal_notice_days', 'license_subscriptions', 'notes', 'is_active', 'archived', 'archived_at')


class BusinessApplicationSerializer(C360Serializer):
    """The application's customer and name live on its assets.Service row."""
    vault_m2m = ('credentials',)
    organization = serializers.IntegerField(source='service.organization_id', read_only=True)
    organization_name = serializers.CharField(source='service.organization.name', read_only=True)
    name = serializers.CharField(source='service.name', read_only=True)
    criticality = serializers.CharField(source='service.criticality', read_only=True)

    class Meta:
        model = BusinessApplication
        fields = COMMON + (
            'service', 'name', 'criticality', 'version', 'vendor_account', 'department', 'business_owner',
            'hosting', 'cloud_service', 'server_assets', 'database_assets', 'depends_on', 'locations',
            'license_subscription', 'support_contacts', 'recovery_procedure', 'update_requirements',
            'compatibility_restrictions', 'backup_requirements', 'known_issues', 'notes', 'archived',
            'archived_at')

    def row_org_id(self, obj):
        return obj.service.organization_id


class PhoneSystemSerializer(C360Serializer):
    vault_fk = ('credential',)

    class Meta:
        model = PhoneSystem
        fields = COMMON + (
            'name', 'platform', 'product', 'version', 'vendor_account', 'admin_portal_url', 'locations',
            'default_emergency_location', 'hardware_assets', 'endpoint_assets', 'endpoint_count',
            'business_hours_routing', 'after_hours_routing', 'holiday_routing', 'auto_attendant', 'ring_groups', 'voicemail', 'notes',
            'is_active', 'archived', 'archived_at')


class PhoneNumberSerializer(C360Serializer):
    # The porting PIN is a vault reference; the PIN itself stays in the vault.
    vault_fk = ('porting_pin',)

    class Meta:
        model = PhoneNumber
        fields = COMMON + (
            'phone_system', 'number', 'digits', 'number_type', 'assigned_to', 'carrier', 'porting_status',
            'porting_date', 'emergency_location', 'notes', 'archived', 'archived_at')


class PhoneTrunkSerializer(C360Serializer):
    class Meta:
        model = PhoneTrunk
        fields = COMMON + (
            'phone_system', 'name', 'trunk_type', 'carrier', 'channels', 'location', 'circuit_id',
            'wan_connection', 'notes', 'archived', 'archived_at')


class AccessControlSystemSerializer(C360Serializer):
    vault_fk = ('admin_credential',)

    class Meta:
        model = AccessControlSystem
        # uses_pin says PINs are a credential type; no PIN is stored anywhere.
        fields = COMMON + (
            'name', 'platform', 'hosting', 'provider_account', 'installer_account', 'monitoring_account',
            'admin_portal_url', 'locations', 'controllers', 'uses_cards', 'uses_fobs', 'uses_mobile',
            'uses_pin', 'uses_biometric', 'authorized_contacts', 'provisioning_procedure',
            'deprovisioning_procedure', 'integrations', 'notes')


class AccessDoorSerializer(C360Serializer):
    class Meta:
        model = AccessDoor
        fields = COMMON + ('system', 'name', 'location', 'reader_type', 'schedule', 'controller', 'notes')


class VideoSystemSerializer(C360Serializer):
    vault_fk = ('admin_credential',)

    class Meta:
        model = VideoSurveillanceSystem
        fields = COMMON + (
            'name', 'system_type', 'platform', 'provider_account', 'installer_account', 'recorders', 'locations',
            'retention_days', 'storage', 'remote_viewing', 'viewers', 'exporters', 'export_procedure',
            'admin_portal_url', 'notes')


class CameraSerializer(C360Serializer):
    class Meta:
        model = Camera
        fields = COMMON + ('system', 'name', 'location', 'placement', 'camera_type', 'asset', 'coverage_notes')


class AlarmSystemSerializer(C360Serializer):
    # Arm / disarm codes and the verbal passcode: vault references only.
    vault_fk = ('passcode',)
    vault_m2m = ('alarm_codes',)

    class Meta:
        model = IntrusionAlarmSystem
        fields = COMMON + (
            'name', 'panel', 'panel_asset', 'panel_location', 'monitoring_account', 'installer_account',
            'locations', 'account_number', 'zones', 'schedule', 'call_list', 'call_order', 'alarm_procedure',
            'notes')


class BackupPlanSerializer(C360Serializer):
    class Meta:
        model = BackupPlan
        fields = COMMON + (
            'name', 'vendor_account', 'backup_connection', 'provider_name', 'protected_assets', 'schedule',
            'expected_frequency_hours', 'retention', 'offsite', 'offsite_location', 'immutable', 'encrypted',
            'replication', 'replication_target', 'notes', 'is_active')


class RecoveryObjectiveSerializer(serializers.ModelSerializer):
    class Meta:
        model = RecoveryObjective
        fields = ('id', 'asset', 'rto_minutes', 'rpo_minutes', 'recovery_order', 'procedure_document', 'notes')


class DRPlanSerializer(C360Serializer):
    objectives = RecoveryObjectiveSerializer(many=True, read_only=True)

    class Meta:
        model = DisasterRecoveryPlan
        fields = COMMON + (
            'name', 'dr_location', 'dr_site', 'activation_criteria', 'procedure_document', 'bcp_document',
            'emergency_contacts', 'objectives', 'notes', 'is_active')


class SecurityControlSerializer(C360Serializer):
    class Meta:
        model = SecurityControl
        fields = COMMON + (
            'area', 'requirement', 'required_level', 'policy_text', 'requirement_source', 'configured_state',
            'configured_detail', 'configured_source', 'configured_at', 'configured_by', 'verification_result',
            'verified_at', 'verified_by', 'verification_evidence', 'evidence_document',
            'verification_valid_days', 'notes')


class RoadmapItemSerializer(C360Serializer):
    class Meta:
        model = TechnologyRoadmapItem
        fields = COMMON + (
            'title', 'description', 'category', 'priority', 'status', 'target_year', 'target_quarter',
            'target_date', 'estimated_cost', 'currency', 'assets', 'source_finding', 'source_asset', 'quote',
            'converted_to_quote_at', 'ticket', 'converted_to_ticket_at', 'project', 'converted_to_project_at',
            'opportunity', 'converted_to_opportunity_at', 'requisition', 'converted_to_requisition_at',
            'approval', 'converted_to_approval_at', 'archived', 'archived_at')


# -- viewsets -----------------------------------------------------------------------

class Customer360ReadOnlyViewSet(viewsets.ReadOnlyModelViewSet):
    """List + detail, scoped like the rest of the REST API.

    Query parameters: ``organization`` (api.scoping), ``updated_since``
    (ISO date or date-time; rows changed at or after it), ``include_archived``
    (archived rows are left out unless true) and ``ordering``.
    """
    api_resource = 'customer_records'  # API key resource scope (51.85)
    permission_classes = [IsCustomer360Reader]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ['id', 'created_at', 'updated_at']
    ordering = ['id']

    model = None
    org_field = 'organization'
    view_perms: tuple = ('assets_view',)
    archived_field = None
    select = ()
    prefetch = ()

    def get_queryset(self):
        return self.queryset_for(resolve_scope_org_ids(self.request))

    def queryset_for(self, org_ids):
        """The rows of customers `org_ids` this request may read (also used
        by the per-customer export, customer360.export)."""
        qs = self.model.objects.select_related(*self.org_related(), *self.select)
        qs = qs.prefetch_related(*self.prefetch_list())
        qs = qs.filter(**{f'{self.org_field}_id__in': list(org_ids)})
        for perm in self.view_perms:
            qs = filter_by_org_perm(qs, self.request.user, perm, field=self.org_field)
        params = self.request.query_params
        if self.archived_field and params.get('include_archived', '').lower() not in TRUE_VALUES:
            qs = qs.filter(**{self.archived_field: False})
        since = params.get('updated_since')
        if since:
            qs = qs.filter(updated_at__gte=self._parse_since(since))
        return qs

    def org_related(self):
        return (self.org_field,)

    def prefetch_list(self):
        serializer = self.get_serializer_class()
        out = list(self.prefetch)
        for name in serializer.vault_m2m:
            out.append(Prefetch(name, queryset=_vault_password_qs()))
        return out

    @staticmethod
    def _parse_since(value):
        dt = parse_datetime(value)
        if dt is None:
            day = parse_date(value)
            if day is None:
                raise ValidationError({'updated_since': ['Use an ISO 8601 date or date-time.']})
            dt = datetime.combine(day, time.min)
        if timezone.is_naive(dt):
            dt = timezone.make_aware(dt)
        return dt

    def get_serializer(self, *args, **kwargs):
        serializer_class = self.get_serializer_class()
        context = self.get_serializer_context()
        instance = args[0] if args else kwargs.get('instance')
        if instance is not None and (serializer_class.vault_fk or serializer_class.vault_m2m):
            rows = instance if kwargs.get('many') else [instance]
            ids = []
            for obj in rows:
                ids += [getattr(obj, f'{name}_id') for name in serializer_class.vault_fk]
                for name in serializer_class.vault_m2m:
                    ids += [p.pk for p in getattr(obj, name).all()]
            context['vault_titles'] = _visible_vault_titles(self.request, ids)
        kwargs['context'] = context
        return serializer_class(*args, **kwargs)


class ProfileViewSet(Customer360ReadOnlyViewSet):
    model = CustomerProfile
    serializer_class = ProfileSerializer
    select = ('account_manager',)


class ContactRoleViewSet(Customer360ReadOnlyViewSet):
    model = ContactRole
    serializer_class = ContactRoleSerializer
    select = ('contact',)


class DomainViewSet(Customer360ReadOnlyViewSet):
    model = CustomerDomain
    serializer_class = DomainSerializer
    view_perms = ('monitoring_view',)
    archived_field = 'is_archived'
    prefetch = ('website_monitors',)


class HostnameViewSet(Customer360ReadOnlyViewSet):
    model = CustomerHostname
    serializer_class = HostnameSerializer
    view_perms = ('monitoring_view',)
    archived_field = 'is_archived'


class HostingServiceViewSet(Customer360ReadOnlyViewSet):
    model = HostingService
    serializer_class = HostingServiceSerializer
    view_perms = ('monitoring_view',)
    archived_field = 'is_archived'
    prefetch = ('backup_plans', 'domains', 'contacts')


class VendorAccountViewSet(Customer360ReadOnlyViewSet):
    model = CustomerVendorAccount
    serializer_class = VendorAccountSerializer
    archived_field = 'archived'
    select = ('vendor',)
    prefetch = ('authorized_contacts', 'locations', 'assets', 'services')


class CloudServiceViewSet(Customer360ReadOnlyViewSet):
    model = CloudService
    serializer_class = CloudServiceSerializer
    archived_field = 'archived'
    prefetch = ('admin_contacts', 'depends_on', 'license_subscriptions')


class BusinessApplicationViewSet(Customer360ReadOnlyViewSet):
    model = BusinessApplication
    serializer_class = BusinessApplicationSerializer
    org_field = 'service__organization'
    archived_field = 'archived'
    prefetch = ('server_assets', 'database_assets', 'depends_on', 'locations', 'support_contacts')

    def org_related(self):
        return ('service__organization',)


class PhoneSystemViewSet(Customer360ReadOnlyViewSet):
    model = PhoneSystem
    serializer_class = PhoneSystemSerializer
    archived_field = 'archived'
    prefetch = ('locations', 'hardware_assets', 'endpoint_assets')


class PhoneNumberViewSet(Customer360ReadOnlyViewSet):
    model = PhoneNumber
    serializer_class = PhoneNumberSerializer
    archived_field = 'archived'


class PhoneTrunkViewSet(Customer360ReadOnlyViewSet):
    model = PhoneTrunk
    serializer_class = PhoneTrunkSerializer
    archived_field = 'archived'


class AccessControlSystemViewSet(Customer360ReadOnlyViewSet):
    model = AccessControlSystem
    serializer_class = AccessControlSystemSerializer
    prefetch = ('locations', 'controllers', 'authorized_contacts')


class AccessDoorViewSet(Customer360ReadOnlyViewSet):
    model = AccessDoor
    serializer_class = AccessDoorSerializer


class VideoSystemViewSet(Customer360ReadOnlyViewSet):
    model = VideoSurveillanceSystem
    serializer_class = VideoSystemSerializer
    prefetch = ('recorders', 'locations', 'viewers', 'exporters')


class CameraViewSet(Customer360ReadOnlyViewSet):
    model = Camera
    serializer_class = CameraSerializer


class AlarmSystemViewSet(Customer360ReadOnlyViewSet):
    model = IntrusionAlarmSystem
    serializer_class = AlarmSystemSerializer
    prefetch = ('locations', 'call_list')


class BackupPlanViewSet(Customer360ReadOnlyViewSet):
    model = BackupPlan
    serializer_class = BackupPlanSerializer
    view_perms = ('view_backup_status',)
    prefetch = ('protected_assets',)


class DRPlanViewSet(Customer360ReadOnlyViewSet):
    model = DisasterRecoveryPlan
    serializer_class = DRPlanSerializer
    view_perms = ('view_backup_status',)
    prefetch = ('emergency_contacts', 'objectives')


class SecurityControlViewSet(Customer360ReadOnlyViewSet):
    model = SecurityControl
    serializer_class = SecurityControlSerializer
    view_perms = ('assets_view', 'security_alerts_view')


class RoadmapItemViewSet(Customer360ReadOnlyViewSet):
    model = TechnologyRoadmapItem
    serializer_class = RoadmapItemSerializer
    archived_field = 'archived'
    prefetch = ('assets',)


# (url segment, viewset, basename) — registered under /api/customer360/ by api/urls.py.
ROUTES = (
    ('profiles', ProfileViewSet, 'c360-profile'),
    ('contact-roles', ContactRoleViewSet, 'c360-contact-role'),
    ('domains', DomainViewSet, 'c360-domain'),
    ('hostnames', HostnameViewSet, 'c360-hostname'),
    ('hosting-services', HostingServiceViewSet, 'c360-hosting-service'),
    ('vendor-accounts', VendorAccountViewSet, 'c360-vendor-account'),
    ('cloud-services', CloudServiceViewSet, 'c360-cloud-service'),
    ('business-applications', BusinessApplicationViewSet, 'c360-business-application'),
    ('phone-systems', PhoneSystemViewSet, 'c360-phone-system'),
    ('phone-numbers', PhoneNumberViewSet, 'c360-phone-number'),
    ('phone-trunks', PhoneTrunkViewSet, 'c360-phone-trunk'),
    ('access-control-systems', AccessControlSystemViewSet, 'c360-access-control-system'),
    ('access-doors', AccessDoorViewSet, 'c360-access-door'),
    ('video-systems', VideoSystemViewSet, 'c360-video-system'),
    ('cameras', CameraViewSet, 'c360-camera'),
    ('alarm-systems', AlarmSystemViewSet, 'c360-alarm-system'),
    ('backup-plans', BackupPlanViewSet, 'c360-backup-plan'),
    ('dr-plans', DRPlanViewSet, 'c360-dr-plan'),
    ('security-controls', SecurityControlViewSet, 'c360-security-control'),
    ('roadmap-items', RoadmapItemViewSet, 'c360-roadmap-item'),
)
