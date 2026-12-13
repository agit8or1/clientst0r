"""Capability registry and per-adapter switches (Phase 119; tables by 119.2,
behaviour by 119.4, spec sections 3, 4 and 23).

`CapabilityDeclaration` states what a provider (or one connection of it)
really supplies, honestly: "fully implemented" only with working code, "live
tested" only with a recorded manual verification (date, by, note). It replaces
the 118.24 SECTION_18 display tuple as data (119.4 seeds it).

`AdapterSetting` is the per-adapter switch of spec 23 for the 118.24 adapters
and the Phase 119 writers; a missing row means the adapter follows the module
switches only.
"""
from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.db.models import Q

# Spec section 3 capability vocabulary.
CAPABILITIES = (
    ('customer_inventory', 'Customer inventory'), ('device_inventory', 'Device inventory'),
    ('hardware_inventory', 'Hardware inventory'), ('os_inventory', 'Operating system inventory'),
    ('installed_software', 'Installed software'), ('software_versions', 'Software versions'),
    ('firmware_versions', 'Firmware versions'), ('patch_status', 'Patch status'),
    ('missing_updates', 'Missing security updates'), ('installed_updates', 'Installed security updates'),
    ('vulnerability_findings', 'Vulnerability findings'), ('external_services', 'External service inventory'),
    ('firewall_inventory', 'Firewall inventory'), ('firewall_config', 'Firewall configuration observations'),
    ('network_controls', 'Network security controls'), ('vpn_config', 'VPN configuration observations'),
    ('endpoint_protection', 'Endpoint protection status'), ('identity_protection', 'Identity protection'),
    ('mfa_coverage', 'MFA coverage'), ('backup_protection', 'Backup protection'),
    ('security_alerts', 'Security alerts'), ('active_incidents', 'Active incidents'),
    ('dns_filtering', 'DNS filtering'), ('web_filtering', 'Web filtering'),
    ('email_protection', 'Email protection'), ('cloud_applications', 'Cloud applications'),
    ('device_compliance', 'Device compliance'), ('certificate_inventory', 'Certificate inventory'),
    ('end_of_life', 'End-of-life information'),
)
CAPABILITY_STATUSES = (
    ('fully_implemented', 'Fully implemented'), ('partial', 'Partially implemented'),
    ('import', 'Import supported'), ('generic', 'Generic connector supported'), ('planned', 'Planned'),
    ('unsupported', 'Unsupported by the provider'), ('requires_licensing', 'Requires vendor licensing'),
)


class CapabilityDeclaration(models.Model):
    provider_key = models.CharField(max_length=60, help_text='Integration or adapter key, e.g. ninjaone.')
    capability = models.CharField(max_length=30, choices=CAPABILITIES)
    status = models.CharField(max_length=20, choices=CAPABILITY_STATUSES, default='planned')
    # Optional: a declaration for one connection (e.g. a licence-dependent capability).
    connection_content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE, null=True, blank=True,
                                                related_name='+')
    connection_object_id = models.PositiveBigIntegerField(null=True, blank=True)
    connection = GenericForeignKey('connection_content_type', 'connection_object_id')
    fixture_tested = models.BooleanField(default=False, help_text='Covered by recorded-fixture tests.')
    live_tested_on = models.DateField(null=True, blank=True)
    live_tested_by = models.CharField(max_length=120, blank=True)
    live_test_note = models.CharField(max_length=500, blank=True)
    docs_url = models.CharField(max_length=300, blank=True)
    note = models.CharField(max_length=500, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['provider_key', 'capability']
        constraints = [
            models.UniqueConstraint(fields=['provider_key', 'capability'],
                                    condition=Q(connection_object_id__isnull=True), name='te_capdecl_unique'),
            models.UniqueConstraint(fields=['provider_key', 'capability', 'connection_content_type',
                                            'connection_object_id'],
                                    condition=Q(connection_object_id__isnull=False),
                                    name='te_capdecl_connection_unique'),
            # "Live tested" needs the recorded verification (PROGRAM 1.3).
            models.CheckConstraint(condition=Q(live_tested_on__isnull=True)
                                   | (~Q(live_tested_by='') & ~Q(live_test_note='')),
                                   name='te_capdecl_live_needs_record'),
        ]

    def __str__(self):
        return f'{self.provider_key}: {self.capability} ({self.status})'

    @property
    def live_tested(self):
        return self.live_tested_on is not None


class AdapterSetting(models.Model):
    adapter_key = models.CharField(max_length=60, unique=True)
    enabled = models.BooleanField(default=True)
    schedule_override_minutes = models.PositiveIntegerField(null=True, blank=True)
    note = models.CharField(max_length=300, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')

    class Meta:
        ordering = ['adapter_key']

    def __str__(self):
        return f'{self.adapter_key} ({"on" if self.enabled else "off"})'

    @classmethod
    def is_enabled(cls, adapter_key):
        """A missing row = enabled (the adapter follows the module switches)."""
        row = cls.objects.filter(adapter_key=adapter_key).only('enabled').first()
        return True if row is None else row.enabled


class IntelHostAllowance(models.Model):
    """119.4: a host an administrator explicitly allows the safe outbound
    client to reach on a private network (RFC1918, CGNAT or IPv6 ULA), e.g.
    a self-hosted feed mirror. Without a row every intelligence source and
    connector reaches public addresses only. Loopback, link-local and cloud
    metadata addresses stay refused for every host (core.safe_http)."""
    host = models.CharField(max_length=253, unique=True, help_text='Hostname or IP address, lower case.')
    reason = models.CharField(max_length=300)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')

    class Meta:
        ordering = ['host']

    def __str__(self):
        return self.host

    def save(self, *args, **kwargs):
        self.host = (self.host or '').strip().lower().rstrip('.')
        super().save(*args, **kwargs)
