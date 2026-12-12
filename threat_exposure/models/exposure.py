"""External exposure inventory (section 5; 118.2 core record, 118.5 adds
the full form, table and per-service scoring).

An external service links the records Clientst0r already holds instead of
copying them: Customer 360 domains, hostnames, hosting services, cloud
services and business applications, assets (servers, appliances, the
firewall), locations, VLANs, and the
customer's vendor accounts, and website monitors (certificates). External safeguards (WAF, geo restrictions, IP
reputation, MFA, ...) are ControlAssessments scoped to the service
(scope_kind='service'), so one control catalog serves every category.
"""
from django.conf import settings
from django.core.validators import MaxValueValidator
from django.db import models

from .. import vocab
from .base import CustomerScoped, Provenanced


class ExternalService(CustomerScoped, Provenanced):
    # -- general
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    business_purpose = models.TextField(blank=True)
    app_type = models.CharField(max_length=24, choices=vocab.EXTERNAL_APP_TYPES, default='other')
    app_type_other = models.CharField(max_length=120, blank=True)
    business_owner = models.ForeignKey('assets.Contact', on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name='+')
    technical_owner = models.ForeignKey('assets.Contact', on_delete=models.SET_NULL, null=True, blank=True,
                                        related_name='+')
    responsible_vendor = models.ForeignKey('customer360.CustomerVendorAccount', on_delete=models.SET_NULL,
                                           null=True, blank=True, related_name='+')
    responsible_technician = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                               blank=True, related_name='+')
    criticality = models.CharField(max_length=20, choices=vocab.CRITICALITY_CHOICES, blank=True)
    data_classifications = models.JSONField(default=list, blank=True,
                                            help_text='Keys from vocab.DATA_CLASSIFICATIONS.')
    user_count = models.PositiveIntegerField(null=True, blank=True)
    # The engine's Scope.exposure and Scope.public_access_purpose, unchanged.
    # Empty purpose = not documented yet (scored without the context relief).
    exposure = models.CharField(max_length=16, choices=vocab.EXPOSURE_CHOICES, default='internet_facing')
    public_access_purpose = models.CharField(max_length=20, choices=vocab.PUBLIC_ACCESS_PURPOSES, blank=True,
                                             help_text='Intended audience: worldwide public, customers, '
                                                       'employees, partners or vendors.')
    public_access_required = models.BooleanField(null=True, blank=True)
    public_access_reason = models.TextField(blank=True)
    private_alternative_available = models.BooleanField(null=True, blank=True)
    exposure_approved_by = models.CharField(max_length=200, blank=True)
    exposure_approved_on = models.DateField(null=True, blank=True)
    last_justification_review = models.DateField(null=True, blank=True)

    # -- hosting
    hosting_type = models.CharField(max_length=24, choices=vocab.HOSTING_TYPES, default='unknown')
    location = models.ForeignKey('locations.Location', on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='+')
    hosting_service = models.ForeignKey('customer360.HostingService', on_delete=models.SET_NULL, null=True,
                                        blank=True, related_name='+')
    cloud_service = models.ForeignKey('customer360.CloudService', on_delete=models.SET_NULL, null=True,
                                      blank=True, related_name='+')
    business_application = models.ForeignKey('customer360.BusinessApplication', on_delete=models.SET_NULL,
                                             null=True, blank=True, related_name='+')
    service = models.ForeignKey('assets.Service', on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='+')
    assets = models.ManyToManyField('assets.Asset', blank=True, related_name='+',
                                    help_text='Associated servers or appliances.')
    hosting_provider = models.CharField(max_length=200, blank=True)
    hosting_region = models.CharField(max_length=120, blank=True)
    virtualization_platform = models.CharField(max_length=120, blank=True)
    os_name = models.CharField(max_length=120, blank=True)
    os_version = models.CharField(max_length=120, blank=True)
    app_version = models.CharField(max_length=120, blank=True)
    support_status = models.CharField(max_length=12, default='unknown',
                                      choices=[('unknown', 'Unknown'), ('supported', 'Supported'),
                                               ('extended', 'Extended support'), ('unsupported', 'Unsupported')])
    end_of_life = models.DateField(null=True, blank=True)
    patch_responsibility = models.CharField(max_length=10, choices=vocab.RESPONSIBILITY_CHOICES, default='unknown')
    backup_responsibility = models.CharField(max_length=10, choices=vocab.RESPONSIBILITY_CHOICES,
                                             default='unknown')
    security_responsibility = models.CharField(max_length=10, choices=vocab.RESPONSIBILITY_CHOICES,
                                               default='unknown')

    # -- network and access
    domains = models.ManyToManyField('customer360.CustomerDomain', blank=True, related_name='+')
    hostnames = models.ManyToManyField('customer360.CustomerHostname', blank=True, related_name='+',
                                       help_text='DNS names (A / CNAME records) of the service.')
    website_monitors = models.ManyToManyField(
        'monitoring.WebsiteMonitor', blank=True, related_name='+',
        help_text='Uptime / certificate monitors of the service (certificate validity is read from them and '
                  'from the hostnames\' TLS expiry).')
    public_ips = models.JSONField(default=list, blank=True)
    internal_destination = models.TextField(blank=True)
    ports = models.JSONField(default=list, blank=True, help_text='[{"protocol": "tcp", "port": 443}]')
    firewall_asset = models.ForeignKey('assets.Asset', on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name='+')
    firewall_rules = models.TextField(blank=True)
    nat_rules = models.TextField(blank=True)
    network_segment = models.ForeignKey('monitoring.VLAN', on_delete=models.SET_NULL, null=True, blank=True,
                                        related_name='+')
    reverse_proxy = models.CharField(max_length=200, blank=True)
    load_balancer = models.CharField(max_length=200, blank=True)
    waf = models.CharField(max_length=200, blank=True)
    required_countries = models.JSONField(default=list, blank=True, help_text='ISO 3166 alpha-2; ["*"] = worldwide.')
    permitted_countries = models.JSONField(default=list, blank=True)
    approved_source_networks = models.JSONField(default=list, blank=True)
    approved_user_groups = models.TextField(blank=True)
    approved_devices = models.TextField(blank=True)
    access_schedule = models.CharField(max_length=255, blank=True)
    vendor_access_requirements = models.TextField(blank=True)
    last_rule_review = models.DateField(null=True, blank=True)

    # -- verification and the cached per-service score (computed by 118.5
    # through the engine; empty = not scored, never 0)
    last_verified_at = models.DateTimeField(null=True, blank=True)
    verified_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    risk_score = models.PositiveSmallIntegerField(null=True, blank=True, validators=[MaxValueValidator(100)])
    risk_scored_at = models.DateTimeField(null=True, blank=True)
    risk_model_version = models.CharField(max_length=20, blank=True)
    detail = models.JSONField(default=dict, blank=True)
    is_archived = models.BooleanField(default=False)

    class Meta:
        ordering = ['organization', 'name']
        indexes = [models.Index(fields=['organization', 'is_archived'], name='te_ext_org_arch'),
                   models.Index(fields=['organization', 'app_type'], name='te_ext_org_type')]

    def __str__(self):
        return self.name

    def clean(self):
        self.clean_provenance()
        self.check_same_customer(
            business_owner=self.business_owner, technical_owner=self.technical_owner,
            responsible_vendor=self.responsible_vendor, location=self.location,
            hosting_service=self.hosting_service, cloud_service=self.cloud_service, service=self.service,
            firewall_asset=self.firewall_asset, network_segment=self.network_segment)
