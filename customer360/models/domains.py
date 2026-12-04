"""Domains register (116.8) and public discovery observations (116.9).

Three tables:

* ``CustomerDomain`` — the documented (manually verified) record of one domain
  of one customer. Every field here is what a person entered or explicitly
  accepted; discovery never writes to it (``accept`` in domain_views copies one
  field on request, with an audit record).
* ``DomainObservation`` — what public discovery saw: one row per source and
  check (DNS, RDAP, MTA-STS policy, certificate), with the raw answer, the
  parsed values, when, and whether the check worked (ok / failed /
  unavailable). Stored beside the documented record, never over it.
* ``DomainFinding`` — open and resolved problems found from documented and
  discovered values (expiry, SPF, DMARC, MTA-STS, DNSSEC, nameservers). One row
  per domain and finding code; the notification key makes alerts fire once per
  distinct problem, not once per run.

Existing records are linked, not copied: ``website_monitors`` (monitoring.
WebsiteMonitor, which already reads the live certificate) and the
``domain_expiration`` / ``certificate_expiration`` rows of monitoring.Expiration.
The credential is a foreign key to the vault entry, never a secret.

Registrar and DNS host are text fields for now. The vendors area (116.3,
``CustomerVendorAccount``) is built in parallel; nullable ``registrar_account``
/ ``dns_host_account`` foreign keys are added when the two areas are merged,
and the text fields stay as the fallback for customers without vendor records.
"""
from datetime import timedelta

from django.conf import settings as django_settings
from django.db import models
from django.utils import timezone

from core.models import BaseModel, Organization
from customer360.domain_names import display_name, is_internal_name, validate_web_url


class CustomerDomain(BaseModel):
    OWNERSHIP_CHOICES = [
        ('customer', 'Customer'),
        ('msp', 'MSP (us)'),
        ('third_party', 'Third party'),
        ('unknown', 'Unknown'),
    ]
    DNSSEC_CHOICES = [
        ('unknown', 'Unknown'),
        ('enabled', 'Enabled'),
        ('disabled', 'Not signed'),
    ]
    MTA_STS_CHOICES = [
        ('', 'Not documented'),
        ('none', 'none'),
        ('testing', 'testing'),
        ('enforce', 'enforce'),
        ('absent', 'Not published'),
    ]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='c360_domains')
    name = models.CharField(max_length=253, help_text='Normalised ASCII (punycode) name, lower case')
    internal_name = models.BooleanField(
        default=False, help_text='An internal / reserved name, recorded on purpose. Never discovered publicly.')
    is_archived = models.BooleanField(default=False)
    archived_at = models.DateTimeField(null=True, blank=True)

    # Registration
    ownership = models.CharField(max_length=20, choices=OWNERSHIP_CHOICES, default='unknown')
    registrar = models.CharField(max_length=200, blank=True)
    registrar_account_id = models.CharField(max_length=200, blank=True)
    registrar_portal_url = models.URLField(max_length=500, blank=True, validators=[validate_web_url])
    registered_on = models.DateField(null=True, blank=True)
    expires_on = models.DateField(null=True, blank=True)
    auto_renew = models.BooleanField(null=True, blank=True, help_text='Empty means unknown')

    # DNS
    dns_host = models.CharField(max_length=200, blank=True)
    dns_account_id = models.CharField(max_length=200, blank=True)
    dns_portal_url = models.URLField(max_length=500, blank=True, validators=[validate_web_url])
    nameservers = models.TextField(blank=True, help_text='One per line')
    dnssec = models.CharField(max_length=10, choices=DNSSEC_CHOICES, default='unknown')

    # Website
    website_host = models.CharField(max_length=200, blank=True)
    website_portal_url = models.URLField(max_length=500, blank=True, validators=[validate_web_url])
    website_developer = models.CharField(max_length=200, blank=True)
    website_maintainer = models.CharField(max_length=200, blank=True)
    cms = models.CharField(max_length=100, blank=True)
    cms_version = models.CharField(max_length=50, blank=True)
    cdn_proxy = models.CharField(max_length=200, blank=True)
    tls_provider = models.CharField(max_length=200, blank=True)

    # E-mail
    email_host = models.CharField(max_length=200, blank=True)
    email_portal_url = models.URLField(max_length=500, blank=True, validators=[validate_web_url])
    email_filtering = models.CharField(max_length=200, blank=True)
    spf_record = models.TextField(blank=True)
    dkim_selectors = models.CharField(max_length=500, blank=True,
                                      help_text='Selector names separated by spaces or commas')
    dmarc_record = models.TextField(blank=True)
    mta_sts_mode = models.CharField(max_length=10, choices=MTA_STS_CHOICES, blank=True, default='')

    # Platforms and people
    marketing_platforms = models.TextField(blank=True)
    delivery_platforms = models.TextField(blank=True, help_text='E-mail delivery / sending services')
    account_ids = models.TextField(blank=True, help_text='Other provider account ids, one per line')
    responsible_parties = models.TextField(blank=True)
    notes = models.TextField(blank=True)

    credential = models.ForeignKey(
        'vault.Password', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        help_text='Vault entry for the registrar / DNS account (a reference, never the secret)')

    # Linked existing monitoring records (nothing copied)
    website_monitors = models.ManyToManyField(
        'monitoring.WebsiteMonitor', blank=True, related_name='c360_domains')
    domain_expiration = models.ForeignKey(
        'monitoring.Expiration', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        limit_choices_to={'expiration_type': 'domain'})
    certificate_expiration = models.ForeignKey(
        'monitoring.Expiration', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        limit_choices_to={'expiration_type': 'ssl_cert'})

    # Discovery (116.9): opt-in per domain for the scheduled run.
    discovery_enabled = models.BooleanField(default=False)
    last_discovery_at = models.DateTimeField(null=True, blank=True, help_text='Last attempt')
    last_discovery_ok_at = models.DateTimeField(null=True, blank=True, help_text='Last attempt that got answers')

    # monitoring.expiry_notifications keys ("<expiry>:<phase>").
    expiry_notified_key = models.CharField(max_length=64, blank=True, default='')
    cert_expiry_notified_key = models.CharField(max_length=64, blank=True, default='')

    created_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    updated_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')

    class Meta:
        app_label = 'customer360'
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(fields=['organization', 'name'], name='c360_domain_unique_per_customer'),
        ]
        indexes = [models.Index(fields=['organization', 'is_archived'])]

    def __str__(self):
        return self.display_name

    @property
    def display_name(self):
        return display_name(self.name)

    @property
    def is_internal(self):
        return self.internal_name or is_internal_name(self.name)

    def nameserver_list(self):
        return normalise_nameservers(self.nameservers.splitlines())

    def dkim_selector_list(self):
        import re
        out = []
        for part in re.split(r'[\s,;]+', self.dkim_selectors or ''):
            part = part.strip().lower()
            if part and re.fullmatch(r'[a-z0-9_-]{1,63}(\.[a-z0-9_-]{1,63})*', part) and part not in out:
                out.append(part)
        return out[:10]


def normalise_nameservers(values):
    out = []
    for v in values or []:
        v = (v or '').strip().lower().rstrip('.')
        if v and v not in out:
            out.append(v)
    return sorted(out)


class DomainObservation(models.Model):
    SOURCE_CHOICES = [
        ('dns', 'Public DNS'),
        ('rdap', 'RDAP registration data'),
        ('mta_sts', 'MTA-STS policy'),
        ('tls', 'TLS certificate (handshake)'),
        ('monitor', 'TLS certificate (website monitor)'),
    ]
    STATUS_CHOICES = [
        ('ok', 'OK'),
        ('failed', 'Failed'),
        ('unavailable', 'Unavailable'),
    ]
    # Observations older than this are shown as stale and never drive findings.
    STALE_AFTER = timedelta(hours=48)

    domain = models.ForeignKey(CustomerDomain, on_delete=models.CASCADE, related_name='observations')
    source = models.CharField(max_length=10, choices=SOURCE_CHOICES)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES)
    observed_at = models.DateTimeField(default=timezone.now, db_index=True)
    raw = models.JSONField(default=dict, blank=True)
    parsed = models.JSONField(default=dict, blank=True)
    error = models.CharField(max_length=500, blank=True)
    triggered_by = models.CharField(max_length=20, default='schedule')  # schedule | check_now

    class Meta:
        app_label = 'customer360'
        ordering = ['-observed_at', '-id']
        indexes = [models.Index(fields=['domain', 'source', '-observed_at'])]

    def __str__(self):
        return f'{self.domain_id} {self.source} {self.status} {self.observed_at:%Y-%m-%d %H:%M}'

    @property
    def is_stale(self):
        return self.observed_at < timezone.now() - self.STALE_AFTER


class DomainFinding(models.Model):
    SEVERITY_CHOICES = [('info', 'Info'), ('warning', 'Warning'), ('critical', 'Critical')]
    STATUS_CHOICES = [('open', 'Open'), ('resolved', 'Resolved')]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='+')
    domain = models.ForeignKey(CustomerDomain, on_delete=models.CASCADE, related_name='findings')
    code = models.CharField(max_length=40)
    severity = models.CharField(max_length=10, choices=SEVERITY_CHOICES, default='warning')
    message = models.CharField(max_length=500)
    detail = models.JSONField(default=dict, blank=True)
    key = models.CharField(max_length=200, help_text='Changes when the problem changes; re-arms the alert')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='open')
    first_seen_at = models.DateTimeField(default=timezone.now)
    last_seen_at = models.DateTimeField(default=timezone.now)
    resolved_at = models.DateTimeField(null=True, blank=True)
    notified_key = models.CharField(max_length=200, blank=True, default='')

    class Meta:
        app_label = 'customer360'
        ordering = ['status', 'code']
        constraints = [
            models.UniqueConstraint(fields=['domain', 'code'], name='c360_domain_finding_unique_code'),
        ]
        indexes = [models.Index(fields=['organization', 'status'])]

    def __str__(self):
        return f'{self.domain_id} {self.code} ({self.status})'
