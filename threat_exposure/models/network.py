"""Internal network security detail (118.6, section 6).

The control states themselves are ControlAssessment rows (category
``internal_network``) scoped to a location, a network / VLAN / security zone
(``monitoring.VLAN``), the remote workforce or the whole customer. This module
adds only what the control rows cannot hold:

* ``NetworkScopeDetail`` - the descriptive network infrastructure facts of
  one scope (firewall manufacturer, model, firmware and support lifecycle,
  security subscription, default policies, review dates, filtering policy
  ownership). It links the firewall asset (``assets.Asset``) instead of
  copying it; values pre-filled from an asset or an integration keep their
  provenance and source.
* ``WebCategoryPolicy`` - the documented website category policy of one
  scope: the specification's categories plus administrator-defined ones,
  with the policy options Allow / Block / Warn / Monitor / Restricted by
  group / Restricted by schedule / Not applicable / Unknown. A business
  justified Allow is not a security failure (``threat_exposure.network.
  evaluate_category_policy``).
"""
from django.db import models

from .base import CustomerScoped, Provenanced
from .controls import scope_key_for

# Scopes of section 6: location, network / VLAN / zone, remote workforce, or customer-wide.
NETWORK_SCOPE_KINDS = (
    ('customer', 'Whole customer'),
    ('location', 'Location'),
    ('zone', 'Network / VLAN / security zone'),
    ('remote_workers', 'Remote workers'),
)

YES_NO_UNKNOWN = (('unknown', 'Unknown'), ('yes', 'Yes'), ('no', 'No'), ('partial', 'Partly'))

FIRMWARE_STATUSES = (
    ('unknown', 'Unknown'), ('current', 'Current'), ('update_available', 'Update available'),
    ('outdated', 'Outdated (security updates missing)'),
)
SUPPORT_STATUSES = (
    ('unknown', 'Unknown'), ('supported', 'Supported'), ('ending_soon', 'Support ends within a year'),
    ('unsupported', 'End of support passed'),
)
SUBSCRIPTION_STATUSES = (
    ('unknown', 'Unknown'), ('active', 'Active'), ('expired', 'Expired'), ('none', 'Not licensed'),
    ('not_applicable', 'Not applicable (no subscription model)'),
)
IDS_IPS_STATES = (
    ('unknown', 'Unknown'), ('prevent', 'Prevention, healthy'), ('detect', 'Detection only'),
    ('unhealthy', 'Configured, not healthy'), ('off', 'Off'), ('not_available', 'Not available on the device'),
)
DEFAULT_INBOUND = (('unknown', 'Unknown'), ('deny', 'Deny by default'), ('allow', 'Allow by default'))
DEFAULT_OUTBOUND = (
    ('unknown', 'Unknown'), ('restricted', 'Restricted (deny by default or filtered)'),
    ('allow', 'Allow all outbound'),
)

# Website categories of section 6 (key, label, kind). Threat categories are
# security protections: allowing them is a gap. Acceptable-use categories are
# business decisions: allowing them with a business reason is not a failure.
CATEGORY_THREAT = 'threat'
CATEGORY_ACCEPTABLE_USE = 'acceptable_use'
CATEGORY_SECURITY_SENSITIVE = 'security_sensitive'
WEB_CATEGORIES = (
    ('malware', 'Malware', CATEGORY_THREAT),
    ('phishing', 'Phishing', CATEGORY_THREAT),
    ('newly_registered_domains', 'Newly registered domains', CATEGORY_THREAT),
    ('gambling', 'Gambling', CATEGORY_ACCEPTABLE_USE),
    ('adult_content', 'Adult content', CATEGORY_ACCEPTABLE_USE),
    ('piracy', 'Piracy', CATEGORY_SECURITY_SENSITIVE),
    ('unauthorized_file_sharing', 'Unauthorized file sharing', CATEGORY_SECURITY_SENSITIVE),
    ('unauthorized_cloud_storage', 'Unauthorized cloud storage', CATEGORY_SECURITY_SENSITIVE),
    ('social_media', 'Social media', CATEGORY_ACCEPTABLE_USE),
    ('streaming', 'Streaming', CATEGORY_ACCEPTABLE_USE),
    ('generative_ai', 'Generative AI', CATEGORY_SECURITY_SENSITIVE),
    ('remote_access_software', 'Remote access software', CATEGORY_SECURITY_SENSITIVE),
    ('personal_email', 'Personal email', CATEGORY_SECURITY_SENSITIVE),
    ('cryptocurrency', 'Cryptocurrency', CATEGORY_ACCEPTABLE_USE),
)
WEB_CATEGORY_KEYS = tuple(k for k, _l, _k in WEB_CATEGORIES)
WEB_CATEGORY_LABELS = {k: label for k, label, _k in WEB_CATEGORIES}
WEB_CATEGORY_KIND = {k: kind for k, _l, kind in WEB_CATEGORIES}
CUSTOM_CATEGORY = 'custom'
WEB_CATEGORY_CHOICES = tuple((k, label) for k, label, _k in WEB_CATEGORIES) + (
    (CUSTOM_CATEGORY, 'Other (administrator-defined)'),)
CATEGORY_KIND_CHOICES = (
    (CATEGORY_THREAT, 'Threat protection'),
    (CATEGORY_SECURITY_SENSITIVE, 'Security sensitive'),
    (CATEGORY_ACCEPTABLE_USE, 'Acceptable use'),
)

POLICY_OPTIONS = (
    ('unknown', 'Unknown'),
    ('allow', 'Allow'),
    ('block', 'Block'),
    ('warn', 'Warn'),
    ('monitor', 'Monitor'),
    ('restricted_group', 'Restricted by group'),
    ('restricted_schedule', 'Restricted by schedule'),
    ('not_applicable', 'Not applicable'),
)
POLICY_OPTION_KEYS = tuple(k for k, _l in POLICY_OPTIONS)


class _NetworkScoped(CustomerScoped):
    """A record about one section 6 scope (same scope keys as ControlAssessment)."""
    scope_kind = models.CharField(max_length=16, choices=NETWORK_SCOPE_KINDS, default='location')
    location = models.ForeignKey('locations.Location', on_delete=models.CASCADE, null=True, blank=True,
                                 related_name='+')
    zone = models.ForeignKey('monitoring.VLAN', on_delete=models.CASCADE, null=True, blank=True, related_name='+',
                             help_text='Network / VLAN / security zone.')
    scope_key = models.CharField(max_length=100, editable=False)

    class Meta:
        abstract = True

    def compute_scope_key(self):
        return scope_key_for(self.scope_kind, location_id=self.location_id, zone_id=self.zone_id)

    def save(self, *args, **kwargs):
        if self.scope_kind != 'location':
            self.location = None
        if self.scope_kind != 'zone':
            self.zone = None
        self.scope_key = self.compute_scope_key()
        super().save(*args, **kwargs)

    def clean_scope(self):
        from django.core.exceptions import ValidationError
        if self.scope_kind == 'location' and not self.location_id:
            raise ValidationError({'location': 'Pick the location.'})
        if self.scope_kind == 'zone' and not self.zone_id:
            raise ValidationError({'zone': 'Pick the network / VLAN.'})
        self.check_same_customer(zone=self.zone)
        if self.location_id:
            from customer360.sites import customer_locations
            if not customer_locations(self.organization).filter(pk=self.location_id).exists():
                raise ValidationError({'location': 'This location belongs to another customer.'})


class NetworkScopeDetail(_NetworkScoped, Provenanced):
    """Descriptive network infrastructure facts of one scope (section 6,
    "Network infrastructure"). Control states (firmware current, default
    inbound deny, IDS / IPS healthy, ...) stay ControlAssessment rows."""
    firewall_asset = models.ForeignKey('assets.Asset', on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name='+', help_text='The firewall of this scope (asset record).')
    firewall_manufacturer = models.CharField(max_length=120, blank=True)
    firewall_model = models.CharField(max_length=120, blank=True)
    firmware_version = models.CharField(max_length=100, blank=True)
    firmware_status = models.CharField(max_length=20, choices=FIRMWARE_STATUSES, default='unknown')
    firmware_support_ends = models.DateField(null=True, blank=True, help_text='Vendor end of support.')
    support_status = models.CharField(max_length=16, choices=SUPPORT_STATUSES, default='unknown')
    subscription_status = models.CharField(max_length=16, choices=SUBSCRIPTION_STATUSES, default='unknown',
                                           help_text='Security subscription (threat feeds, IPS, filtering).')
    subscription_expires = models.DateField(null=True, blank=True)
    threat_feeds = models.TextField(blank=True, help_text='Threat intelligence feeds in use.')
    threat_feeds_updated_at = models.DateTimeField(null=True, blank=True,
                                                   help_text='Last known feed update (freshness).')
    ids_ips = models.CharField('IDS / IPS', max_length=16, choices=IDS_IPS_STATES, default='unknown')
    default_inbound = models.CharField(max_length=10, choices=DEFAULT_INBOUND, default='unknown')
    default_outbound = models.CharField(max_length=12, choices=DEFAULT_OUTBOUND, default='unknown')
    rules_reviewed_on = models.DateField(null=True, blank=True)
    logging = models.CharField(max_length=8, choices=YES_NO_UNKNOWN, default='unknown')
    centralized_management = models.CharField(max_length=200, blank=True,
                                              help_text='Management platform, empty when unknown.')
    config_backups = models.CharField(max_length=8, choices=YES_NO_UNKNOWN, default='unknown')
    change_monitoring = models.CharField(max_length=8, choices=YES_NO_UNKNOWN, default='unknown')
    high_availability = models.CharField(max_length=8, choices=YES_NO_UNKNOWN, default='unknown')
    internet_redundancy = models.CharField(max_length=8, choices=YES_NO_UNKNOWN, default='unknown')
    # -- filtering (section 6, "Internet and content filtering")
    filtering_provider = models.CharField(max_length=200, blank=True,
                                          help_text='DNS / web filtering service or firewall feature.')
    filtering_policy_owner = models.CharField(max_length=200, blank=True)
    filtering_reviewed_on = models.DateField(null=True, blank=True)
    filtering_exceptions = models.TextField(blank=True)
    # -- sensitive (threat_view_sensitive): addresses and rules
    management_address = models.CharField(max_length=255, blank=True,
                                          help_text='Management address of the firewall (sensitive).')
    rule_notes = models.TextField(blank=True, help_text='Firewall and NAT rule notes (sensitive).')
    notes = models.TextField(blank=True)
    source_observed_at = models.DateTimeField(null=True, blank=True,
                                              help_text='Sync time of the record the values were read from.')

    SENSITIVE_FIELDS = ('management_address', 'rule_notes')

    class Meta:
        ordering = ['organization', 'scope_key']
        constraints = [models.UniqueConstraint(fields=['organization', 'scope_key'], name='te_netdetail_unique')]

    def __str__(self):
        return f'Network detail @ {self.scope_key}'

    def clean(self):
        self.clean_provenance()
        self.clean_scope()
        self.check_same_customer(firewall_asset=self.firewall_asset)


class WebCategoryPolicy(_NetworkScoped, Provenanced):
    """The documented policy of one website category at one scope."""
    category = models.CharField(max_length=32, choices=WEB_CATEGORY_CHOICES)
    custom_name = models.CharField(max_length=120, blank=True, help_text='Administrator-defined category.')
    custom_kind = models.CharField(max_length=20, choices=CATEGORY_KIND_CHOICES, default=CATEGORY_ACCEPTABLE_USE,
                                   help_text='How an administrator-defined category is evaluated.')
    policy = models.CharField(max_length=20, choices=POLICY_OPTIONS, default='unknown')
    business_justification = models.TextField(
        blank=True, help_text='Why the category is allowed (legitimate business use) or not applicable.')
    restricted_groups = models.CharField(max_length=255, blank=True)
    schedule = models.CharField(max_length=255, blank=True)
    exceptions = models.TextField(blank=True)
    notes = models.TextField(blank=True)
    category_key = models.CharField(max_length=160, editable=False)

    class Meta:
        ordering = ['organization', 'scope_key', 'category', 'custom_name']
        constraints = [models.UniqueConstraint(fields=['organization', 'scope_key', 'category_key'],
                                               name='te_webcat_unique')]

    def __str__(self):
        return f'{self.label}: {self.get_policy_display()} @ {self.scope_key}'

    @property
    def label(self):
        if self.category == CUSTOM_CATEGORY:
            return self.custom_name or 'Other'
        return WEB_CATEGORY_LABELS.get(self.category, self.category)

    @property
    def kind(self):
        if self.category == CUSTOM_CATEGORY:
            return self.custom_kind
        return WEB_CATEGORY_KIND.get(self.category, CATEGORY_ACCEPTABLE_USE)

    def save(self, *args, **kwargs):
        name = (self.custom_name or '').strip().lower()[:120] if self.category == CUSTOM_CATEGORY else ''
        self.category_key = f'{self.category}:{name}' if name else self.category
        super().save(*args, **kwargs)

    def clean(self):
        from django.core.exceptions import ValidationError
        self.clean_provenance()
        self.clean_scope()
        errors = {}
        if self.category == CUSTOM_CATEGORY and not (self.custom_name or '').strip():
            errors['custom_name'] = 'Name the administrator-defined category.'
        if self.policy == 'not_applicable' and not (self.business_justification or '').strip():
            errors['business_justification'] = 'Not applicable needs a documented justification.'
        if self.policy == 'restricted_group' and not (self.restricted_groups or '').strip():
            errors['restricted_groups'] = 'Name the groups the category is restricted to.'
        if self.policy == 'restricted_schedule' and not (self.schedule or '').strip():
            errors['schedule'] = 'Describe the schedule.'
        if errors:
            raise ValidationError(errors)

