"""116.37 Hostnames (FQDNs) and hosting services, part of Domains & DNS.

* ``HostingService`` — one hosting arrangement of a customer: shared web
  hosting, managed WordPress, a VPS, a dedicated server, colocation, an app
  platform, e-mail hosting. The provider is the customer's vendor account
  (116.5); the admin login is a vault reference, never a secret. Backups link
  the 116.18 backup plans when the customer has them.
* ``CustomerHostname`` — one host name (FQDN) of a customer: what it is for,
  whether it is public or internal, what it points to and what serves it (an
  asset, a hosting service, a cloud service or a line-of-business
  application). It is linked to the registered domain it sits under
  automatically (``customer360.hostnames.matching_domain``). Website monitors
  that already check a URL on the host are found by host name and shown, not
  copied.
* ``HostnameObservation`` — what an explicit "Check" saw in public DNS
  (A / AAAA / CNAME), dated, stored beside the documented ``points_to`` and
  never over it.
"""
from datetime import timedelta

from django.conf import settings as django_settings
from django.db import models
from django.utils import timezone

from core.models import BaseModel, Organization
from customer360.domain_names import display_name
from customer360.validators import web_url_validator


class HostingService(BaseModel):
    TYPE_CHOICES = [
        ('shared', 'Shared web hosting'),
        ('managed_wordpress', 'Managed WordPress'),
        ('vps', 'VPS'),
        ('dedicated', 'Dedicated server'),
        ('colocation', 'Colocation'),
        ('paas', 'App platform / PaaS'),
        ('email', 'E-mail hosting'),
        ('other', 'Other'),
    ]
    BACKUP_CHOICES = [
        ('unknown', 'Not recorded'),
        ('provider', 'The hosting provider'),
        ('msp', 'MSP (us)'),
        ('customer', 'The customer'),
        ('third_party', 'A third party'),
        ('none', 'No backups'),
    ]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='c360_hosting_services')
    name = models.CharField(max_length=200, help_text='e.g. "Website hosting" or "Shop VPS"')
    service_type = models.CharField(max_length=20, choices=TYPE_CHOICES, default='shared')
    vendor_account = models.ForeignKey(
        'customer360.CustomerVendorAccount', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='hosting_services', help_text="The provider, from the customer's vendor accounts")
    plan = models.CharField(max_length=200, blank=True, help_text='Plan or product name')
    account_id = models.CharField(max_length=200, blank=True, help_text='Account or customer number (not a secret)')
    control_panel_url = models.URLField(max_length=500, blank=True, validators=[web_url_validator])
    credential = models.ForeignKey(
        'vault.Password', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        help_text='Vault entry with the admin login (a reference; nothing secret is stored here)')
    server = models.CharField(max_length=255, blank=True, help_text='Server name or IP address')
    region = models.CharField(max_length=120, blank=True, help_text='Data center or region')
    renewal_date = models.DateField(null=True, blank=True)
    auto_renew = models.BooleanField(null=True, blank=True, help_text='Empty means unknown')
    renewal_notice_days = models.PositiveSmallIntegerField(default=30, help_text='Days before renewal to warn')
    # One monitoring.Expiration row per service with a renewal date
    # (customer360.hostnames.sync_renewal): the Expirations page, dashboard
    # panel and expiry e-mails read it.
    expiration = models.OneToOneField(
        'monitoring.Expiration', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='hosting_service', editable=False)
    backup_responsibility = models.CharField(max_length=12, choices=BACKUP_CHOICES, default='unknown')
    backup_details = models.TextField(blank=True, help_text='How it is backed up: schedule, retention, where to')
    backup_plans = models.ManyToManyField('customer360.BackupPlan', blank=True, related_name='hosting_services')
    domains = models.ManyToManyField('customer360.CustomerDomain', blank=True, related_name='hosting_services')
    contacts = models.ManyToManyField('assets.Contact', blank=True, related_name='c360_hosting_services',
                                      help_text="Customer's contacts for this service")
    provider_support = models.TextField(blank=True, help_text="Provider's support line, e-mail or account manager")
    notes = models.TextField(blank=True)

    is_archived = models.BooleanField(default=False, editable=False)
    archived_at = models.DateTimeField(null=True, blank=True, editable=False)
    created_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+', editable=False)
    updated_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+', editable=False)

    class Meta:
        app_label = 'customer360'
        db_table = 'customer360_hosting_services'
        ordering = ['name']
        indexes = [models.Index(fields=['organization', 'is_archived'], name='c360_hosting_org_arch')]

    def __str__(self):
        return self.name


class CustomerHostname(BaseModel):
    PURPOSE_CHOICES = [
        ('website', 'Website'),
        ('mail', 'Mail'),
        ('remote_access', 'Remote access / VPN'),
        ('portal', 'Portal'),
        ('api', 'API'),
        ('autodiscover', 'Autodiscover'),
        ('sso', 'Single sign-on'),
        ('application', 'Application'),
        ('other', 'Other'),
    ]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='c360_hostnames')
    fqdn = models.CharField(max_length=253, help_text='Normalised ASCII (punycode) host name, lower case')
    domain = models.ForeignKey(
        'customer360.CustomerDomain', on_delete=models.SET_NULL, null=True, blank=True, related_name='hostnames',
        editable=False, help_text='The registered domain the name sits under (set automatically)')
    is_internal = models.BooleanField(
        default=False, help_text='Resolves on the internal network only. Never looked up publicly.')
    purpose = models.CharField(max_length=20, choices=PURPOSE_CHOICES, default='website')
    points_to = models.CharField(max_length=500, blank=True, help_text='IP addresses or CNAME target, as documented')
    asset = models.ForeignKey('assets.Asset', on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='c360_hostnames', help_text='Server or appliance that serves it')
    hosting_service = models.ForeignKey(HostingService, on_delete=models.SET_NULL, null=True, blank=True,
                                        related_name='hostnames')
    cloud_service = models.ForeignKey('customer360.CloudService', on_delete=models.SET_NULL, null=True, blank=True,
                                      related_name='hostnames')
    application = models.ForeignKey('customer360.BusinessApplication', on_delete=models.SET_NULL, null=True,
                                    blank=True, related_name='hostnames')
    tls_provider = models.CharField(max_length=200, blank=True, help_text='Certificate issuer or service')
    tls_expires_on = models.DateField(null=True, blank=True, help_text='Certificate expiry, as documented')
    owner_contact = models.ForeignKey('assets.Contact', on_delete=models.SET_NULL, null=True, blank=True,
                                      related_name='+', help_text="Customer's owner of this name")
    responsible = models.CharField(max_length=255, blank=True, help_text='Who maintains it (team, vendor, person)')
    notes = models.TextField(blank=True)

    last_check_at = models.DateTimeField(null=True, blank=True, editable=False)
    is_archived = models.BooleanField(default=False, editable=False)
    archived_at = models.DateTimeField(null=True, blank=True, editable=False)
    created_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+', editable=False)
    updated_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+', editable=False)

    class Meta:
        app_label = 'customer360'
        db_table = 'customer360_hostnames'
        ordering = ['fqdn']
        constraints = [
            models.UniqueConstraint(fields=['organization', 'fqdn'], name='c360_hostname_unique_per_customer'),
        ]
        indexes = [models.Index(fields=['organization', 'is_archived'], name='c360_hostname_org_arch')]

    def __str__(self):
        return self.display_name

    @property
    def display_name(self):
        return display_name(self.fqdn)


class HostnameObservation(models.Model):
    STATUS_CHOICES = [
        ('ok', 'OK'),
        ('failed', 'Failed'),
        ('unavailable', 'Unavailable'),
    ]
    STALE_AFTER = timedelta(hours=48)

    hostname = models.ForeignKey(CustomerHostname, on_delete=models.CASCADE, related_name='observations')
    status = models.CharField(max_length=12, choices=STATUS_CHOICES)
    observed_at = models.DateTimeField(default=timezone.now, db_index=True)
    parsed = models.JSONField(default=dict, blank=True)
    error = models.CharField(max_length=500, blank=True)
    triggered_by = models.CharField(max_length=20, default='check_now')

    class Meta:
        app_label = 'customer360'
        db_table = 'customer360_hostname_observations'
        ordering = ['-observed_at', '-id']
        indexes = [models.Index(fields=['hostname', '-observed_at'], name='c360_hostobs_host_time')]

    def __str__(self):
        return f'{self.hostname_id} {self.status} {self.observed_at:%Y-%m-%d %H:%M}'

    @property
    def is_stale(self):
        return self.observed_at < timezone.now() - self.STALE_AFTER
