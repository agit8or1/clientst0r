"""116.15 cloud services and 116.16 line-of-business applications.

Reference, never copy:

* Seats and usage come from ``licensing.LicenseSubscription`` rows linked to a
  cloud service or application (purchased, assigned, available are that
  model's own computed counts). Nothing here stores a seat count.
* A Microsoft 365 tenant that is already connected is linked
  (``integrations.M365Connection``); its tenant id and last sync are read
  from the connection.
* Credentials are foreign keys to ``vault.Password`` rows of the same
  customer, shown only to users who may see the entry. No secret is stored.
* Documents and KB articles are ``docs.Document`` rows.
* Renewal alerts use the existing expiry path: one ``monitoring.Expiration``
  row per cloud service with a renewal date (customer360.cloud.sync_renewal).

A line-of-business application is an ``assets.Service`` (the existing named
operational service: name, description, status, criticality, technical
owner, and its ``assets.Relationship`` dependencies shown on the relationship
map) plus the application profile below, one-to-one. The service keeps those
fields; the profile adds only what a service does not have.
"""
from django.conf import settings
from django.db import models

from core.models import BaseModel, Organization
from core.utils import OrganizationManager
from licensing.models import LicenseSubscription

from customer360.validators import web_url_validator


class _Audited(BaseModel):
    archived = models.BooleanField(default=False, editable=False)
    archived_at = models.DateTimeField(null=True, blank=True, editable=False)
    archived_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+', editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+', editable=False)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+', editable=False)

    class Meta:
        abstract = True


class CloudService(_Audited):
    PLATFORM_CHOICES = [
        ('m365', 'Microsoft 365'),
        ('google_workspace', 'Google Workspace'),
        ('azure', 'Microsoft Azure'),
        ('aws', 'Amazon Web Services'),
        ('idp', 'Identity provider'),
        ('file_sharing', 'File sharing'),
        ('crm_erp', 'CRM / ERP'),
        ('accounting', 'Accounting'),
        ('collaboration', 'Collaboration'),
        ('password_manager', 'Password manager'),
        ('security', 'Security'),
        ('industry_saas', 'Industry SaaS'),
        ('other', 'Other'),
    ]
    AUTH_CHOICES = [
        ('unknown', 'Not recorded'),
        ('sso', 'Single sign-on (identity provider)'),
        ('mfa', 'Local accounts with MFA'),
        ('local', 'Local accounts without MFA'),
    ]
    BACKUP_CHOICES = [
        ('unknown', 'Not recorded'),
        ('none', 'None'),
        ('partial', 'Partial'),
        ('full', 'Full'),
    ]
    # The billing cycles licensing already uses.
    BILLING_CHOICES = [('', 'Not recorded')] + list(LicenseSubscription.BILLING_CHOICES)

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='cloud_services')
    platform = models.CharField(max_length=20, choices=PLATFORM_CHOICES)
    name = models.CharField(max_length=200, help_text='e.g. "Acme Microsoft 365 tenant" or "QuickBooks Online"')
    tenant_identifier = models.CharField(
        max_length=255, blank=True,
        help_text='Tenant, organization, account or subscription id (not a secret)')
    admin_portal_url = models.URLField(max_length=500, blank=True, validators=[web_url_validator])
    vendor_account = models.ForeignKey(
        'customer360.CustomerVendorAccount', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='cloud_services', help_text="The customer's account with the provider")
    reseller = models.ForeignKey(
        'customer360.CustomerVendorAccount', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='resold_cloud_services', help_text='Vendor account the subscription is bought through')
    m365_connection = models.ForeignKey(
        'integrations.M365Connection', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='cloud_services', help_text='Connected Microsoft 365 tenant (Integrations)')

    admin_contacts = models.ManyToManyField(
        'assets.Contact', blank=True, related_name='administered_cloud_services',
        help_text="Customer's responsible administrators")
    admin_users = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True, related_name='administered_cloud_services',
        help_text='MSP staff responsible for this service')

    auth_method = models.CharField(max_length=10, choices=AUTH_CHOICES, default='unknown')
    depends_on = models.ManyToManyField(
        'self', symmetrical=False, blank=True, related_name='dependents',
        help_text='Other cloud services this one needs (identity provider, integrations)')
    backup_coverage = models.CharField(max_length=10, choices=BACKUP_CHOICES, default='unknown')
    backup_provider = models.CharField(max_length=255, blank=True, help_text='Who backs it up, and what is covered')
    data_residency = models.CharField(max_length=120, blank=True, help_text='Region or country the data is held in')

    renewal_date = models.DateField(
        null=True, blank=True,
        help_text='Platform contract renewal. Leave empty when the renewal is tracked on a linked license '
                  'subscription (Licensing alerts on those).')
    billing_cycle = models.CharField(max_length=12, choices=BILLING_CHOICES, blank=True, default='')
    auto_renew = models.BooleanField(default=False)
    renewal_notice_days = models.PositiveSmallIntegerField(default=30, help_text='Days before renewal to warn')

    license_subscriptions = models.ManyToManyField(
        'licensing.LicenseSubscription', blank=True, related_name='cloud_services',
        help_text='License subscriptions of this customer that belong to this service')
    documents = models.ManyToManyField('docs.Document', blank=True, related_name='cloud_services')
    credential = models.ForeignKey(
        'vault.Password', on_delete=models.SET_NULL, null=True, blank=True, related_name='cloud_services',
        help_text='Vault entry with the admin login (a reference; nothing secret is stored here)')

    expiration = models.OneToOneField(
        'monitoring.Expiration', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='cloud_service', editable=False)

    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True, help_text='The customer currently uses this service')

    objects = OrganizationManager()

    class Meta:
        db_table = 'customer360_cloud_services'
        ordering = ['name']
        indexes = [
            models.Index(fields=['organization', 'archived'], name='c360_cloud_org_arch'),
            models.Index(fields=['renewal_date'], name='c360_cloud_renewal'),
        ]

    def __str__(self):
        return self.name


class BusinessApplication(_Audited):
    """Profile of a line-of-business application, one-to-one with the
    ``assets.Service`` that carries its name, purpose (description), status,
    criticality and technical owner."""
    HOSTING_CHOICES = [
        ('unknown', 'Not recorded'),
        ('on_prem', 'On premises (servers below)'),
        ('cloud', 'Cloud platform (cloud service below)'),
        ('saas', 'Vendor-hosted SaaS'),
        ('hybrid', 'Hybrid'),
    ]

    service = models.OneToOneField('assets.Service', on_delete=models.CASCADE, related_name='business_application')
    version = models.CharField(max_length=100, blank=True)
    vendor_account = models.ForeignKey(
        'customer360.CustomerVendorAccount', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='business_applications')
    department = models.CharField(max_length=120, blank=True)
    business_owner = models.ForeignKey(
        'assets.Contact', on_delete=models.SET_NULL, null=True, blank=True, related_name='owned_applications',
        help_text="Customer's business owner")
    hosting = models.CharField(max_length=10, choices=HOSTING_CHOICES, default='unknown')
    cloud_service = models.ForeignKey(
        CloudService, on_delete=models.SET_NULL, null=True, blank=True, related_name='applications',
        help_text='Cloud platform or SaaS service it runs on')
    server_assets = models.ManyToManyField('assets.Asset', blank=True, related_name='hosted_applications')
    database_assets = models.ManyToManyField('assets.Asset', blank=True, related_name='application_databases')
    depends_on = models.ManyToManyField(
        'self', symmetrical=False, blank=True, related_name='dependents',
        help_text='Other applications this one needs')
    locations = models.ManyToManyField('locations.Location', blank=True, related_name='business_applications',
                                       help_text='Sites that use it')
    license_subscription = models.ForeignKey(
        'licensing.LicenseSubscription', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='business_applications')
    support_contacts = models.ManyToManyField('assets.Contact', blank=True, related_name='supported_applications',
                                              help_text='Customer contacts for support questions')
    documents = models.ManyToManyField('docs.Document', blank=True, related_name='business_applications',
                                       help_text='Install and configuration documentation')
    kb_articles = models.ManyToManyField('docs.Document', blank=True, related_name='kb_business_applications')
    recovery_procedure = models.ForeignKey(
        'docs.Document', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    credentials = models.ManyToManyField('vault.Password', blank=True, related_name='business_applications')

    update_requirements = models.TextField(blank=True)
    compatibility_restrictions = models.TextField(blank=True)
    backup_requirements = models.TextField(blank=True)
    known_issues = models.TextField(blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        db_table = 'customer360_business_applications'
        indexes = [models.Index(fields=['archived'], name='c360_bapp_arch')]

    def __str__(self):
        return self.service.name if self.service_id else 'Application'

    @property
    def organization(self):
        return self.service.organization

    @property
    def organization_id(self):
        return self.service.organization_id
