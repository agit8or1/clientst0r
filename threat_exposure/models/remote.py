"""Remote access inventory (118.9, section 9).

* ``RemoteAccessMethod`` - one remote access method of a customer with every
  field section 9 lists. It links the records Clientst0r already holds (an
  external service, a Customer 360 VPN connection, an RMM connection, vendor
  accounts, assets, risk exceptions) instead of copying them.
* ``ApprovedRemoteTool`` - the organization-specific approved (or
  prohibited) remote access software list.
* ``RemoteToolDetection`` - a remote access tool seen in the locally held
  RMM software inventory, classified against the approved list and the
  documented methods (unauthorized, redundant, abandoned, undocumented).
  A detection is an observation with provenance ``integration_observed``; it
  is never acted on automatically and nothing is ever deleted because of it.

The customer-wide remote access controls (MFA, session logging, access
review, "No public Remote Desktop without MFA", ...) are derived from the
methods by ``threat_exposure.remote_access`` and stored as ControlAssessment
rows, so the scoring engine reads them like every other control.
"""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from .base import CustomerScoped, Provenanced

METHOD_TYPES = (
    ('public_rdp', 'Public Remote Desktop'),
    ('rd_gateway', 'RD Gateway'),
    ('remote_app', 'Remote applications'),
    ('vpn', 'VPN'),
    ('ztna', 'Zero Trust Network Access'),
    ('rmm', 'RMM platform'),
    ('remote_support', 'Remote support application'),
    ('unattended', 'Unattended remote access'),
    ('vendor', 'Vendor remote access'),
    ('administrative', 'Administrative remote access'),
    ('personal_device', 'Personal device access'),
    ('cloud_admin', 'Cloud administrative access'),
    ('third_party_support', 'Third-party support access'),
)
METHOD_TYPE_KEYS = tuple(k for k, _l in METHOD_TYPES)

TRI_STATE = (('unknown', 'Unknown'), ('yes', 'Yes'), ('no', 'No'), ('partial', 'Partly'))
PUBLIC_ACCESS = (
    ('unknown', 'Unknown'),
    ('public', 'Reachable from the internet'),
    ('restricted', 'Internet-reachable, restricted to approved sources'),
    ('not_public', 'Not reachable from the internet'),
)
MFA_CHOICES = (
    ('unknown', 'Unknown'),
    ('enforced', 'Enforced'),
    ('enrolled_only', 'Enrolled, not enforced'),
    ('available_only', 'Available only'),
    ('none', 'No MFA'),
)
METHOD_STATUSES = (
    ('active', 'Active'),
    ('review', 'Under review'),
    ('retired', 'Retired'),
)
AUTHORIZATION_STATUSES = (
    ('unknown', 'Not decided'),
    ('authorized', 'Authorized'),
    ('unauthorized', 'Unauthorized'),
)

TOOL_LIST_STATUSES = (('approved', 'Approved'), ('prohibited', 'Prohibited'))

DETECTION_CLASSES = (
    ('unauthorized', 'Unauthorized'),
    ('redundant', 'Redundant'),
    ('abandoned', 'Abandoned'),
    ('undocumented', 'Undocumented'),
    ('approved', 'Approved and documented'),
)
DETECTION_STATUSES = (
    ('open', 'Open'),
    ('acknowledged', 'Acknowledged'),
    ('documented', 'Documented as a method'),
    ('dismissed', 'Dismissed (not a remote access tool)'),
    ('resolved', 'No longer observed'),
)


class RemoteAccessMethod(CustomerScoped, Provenanced):
    name = models.CharField(max_length=200)
    method_type = models.CharField(max_length=24, choices=METHOD_TYPES)
    product = models.CharField(max_length=200, blank=True,
                               help_text='Product or tool, e.g. the RMM or remote support application.')
    status = models.CharField(max_length=10, choices=METHOD_STATUSES, default='active')
    authorization = models.CharField(max_length=14, choices=AUTHORIZATION_STATUSES, default='unknown')
    # -- section 9 "For each method document"
    business_purpose = models.TextField(blank=True)
    authorized_users = models.TextField(blank=True)
    authorized_groups = models.TextField(blank=True)
    authorized_devices = models.TextField(blank=True)
    authorized_vendors = models.TextField(blank=True)
    vendor_accounts = models.ManyToManyField('customer360.CustomerVendorAccount', blank=True, related_name='+')
    systems_accessible = models.TextField(blank=True)
    systems = models.ManyToManyField('assets.Asset', blank=True, related_name='+',
                                     help_text='Systems reachable through this method.')
    access_privileges = models.TextField(blank=True)
    public_accessibility = models.CharField(max_length=12, choices=PUBLIC_ACCESS, default='unknown')
    mfa = models.CharField('MFA enforcement', max_length=16, choices=MFA_CHOICES, default='unknown')
    device_trust = models.CharField(max_length=8, choices=TRI_STATE, default='unknown')
    geo_restrictions = models.CharField('Geographic restrictions', max_length=8, choices=TRI_STATE,
                                        default='unknown')
    geo_detail = models.CharField(max_length=255, blank=True, help_text='Permitted countries or regions.')
    source_restrictions = models.CharField(max_length=8, choices=TRI_STATE, default='unknown')
    source_detail = models.TextField(blank=True, help_text='Permitted source networks (sensitive).')
    time_restrictions = models.CharField(max_length=8, choices=TRI_STATE, default='unknown')
    time_detail = models.CharField(max_length=255, blank=True)
    approval_required = models.CharField('Approval requirements', max_length=8, choices=TRI_STATE,
                                         default='unknown')
    approval_detail = models.CharField(max_length=255, blank=True)
    session_logging = models.CharField(max_length=8, choices=TRI_STATE, default='unknown')
    session_recording = models.CharField(max_length=8, choices=TRI_STATE, default='unknown')
    access_expires_on = models.DateField(null=True, blank=True)
    access_expiration = models.CharField(max_length=8, choices=TRI_STATE, default='unknown',
                                         help_text='Access expires automatically (accounts, sessions, vendor access).')
    last_access_review = models.DateField(null=True, blank=True)
    responsible_owner = models.ForeignKey('assets.Contact', on_delete=models.SET_NULL, null=True, blank=True,
                                          related_name='+')
    responsible_owner_name = models.CharField(max_length=200, blank=True)
    exceptions = models.ManyToManyField('threat_exposure.RiskException', blank=True, related_name='+',
                                        help_text='Associated exceptions.')
    # -- links to existing records
    external_service = models.ForeignKey('threat_exposure.ExternalService', on_delete=models.SET_NULL, null=True,
                                         blank=True, related_name='+')
    vpn_connection = models.ForeignKey('customer360.VPNConnection', on_delete=models.SET_NULL, null=True,
                                       blank=True, related_name='+')
    rmm_connection = models.ForeignKey('integrations.RMMConnection', on_delete=models.SET_NULL, null=True,
                                       blank=True, related_name='+')
    notes = models.TextField(blank=True)

    SENSITIVE_FIELDS = ('source_detail',)

    class Meta:
        ordering = ['organization', 'method_type', 'name']
        indexes = [models.Index(fields=['organization', 'method_type'], name='te_ram_org_type')]

    def __str__(self):
        return self.name

    @property
    def is_active(self):
        return self.status != 'retired'

    @property
    def owner_label(self):
        return str(self.responsible_owner) if self.responsible_owner_id else self.responsible_owner_name

    def public_rdp_state(self):
        """The section 15 critical override condition "unrestricted public
        RDP without MFA" for this method: 'failing' when confirmed,
        'unknown' when it cannot be told, 'ok' when it does not hold."""
        is_rdp = self.method_type == 'public_rdp' or (
            self.external_service_id and self.external_service.app_type == 'rdp')
        if not is_rdp or not self.is_active:
            return 'ok'
        if self.public_accessibility == 'not_public':
            return 'ok'
        if self.public_accessibility == 'unknown':
            return 'unknown'
        if self.mfa == 'enforced':
            return 'ok'
        restricted = self.public_accessibility == 'restricted' or self.source_restrictions == 'yes'
        if restricted:
            return 'ok'
        if self.mfa == 'unknown' or self.source_restrictions in ('unknown', 'partial'):
            return 'unknown'
        return 'failing'

    def clean(self):
        self.clean_provenance()
        self.check_same_customer(responsible_owner=self.responsible_owner, external_service=self.external_service,
                                 vpn_connection=self.vpn_connection)
        if self.rmm_connection_id and self.rmm_connection.organization_id not in (None, self.organization_id):
            raise ValidationError({'rmm_connection': 'This RMM connection belongs to another customer.'})


class ApprovedRemoteTool(CustomerScoped):
    """One entry of the customer's approved (or prohibited) remote access
    software list. `pattern` is matched case-insensitively against RMM
    software names, like assets.SoftwarePolicy."""
    name = models.CharField(max_length=120)
    pattern = models.CharField(max_length=120, help_text='Case-insensitive part of the software name.')
    status = models.CharField(max_length=12, choices=TOOL_LIST_STATUSES, default='approved')
    method_type = models.CharField(max_length=24, choices=METHOD_TYPES, blank=True)
    business_purpose = models.CharField(max_length=255, blank=True)
    approved_by = models.CharField(max_length=200, blank=True)
    approved_on = models.DateField(null=True, blank=True)
    review_on = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['organization', 'status', 'name']
        constraints = [models.UniqueConstraint(fields=['organization', 'pattern'], name='te_rat_unique_pattern')]

    def __str__(self):
        return f'{self.name} ({self.get_status_display()})'

    def matches(self, text):
        return bool(self.pattern and text and self.pattern.strip().lower() in text.lower())

    def save(self, *args, **kwargs):
        self.pattern = (self.pattern or '').strip().lower()
        super().save(*args, **kwargs)

    def clean(self):
        if not (self.pattern or '').strip():
            raise ValidationError({'pattern': 'Give a part of the software name to match.'})
        if len(self.pattern.strip()) < 3:
            raise ValidationError({'pattern': 'Use at least three characters, so the match stays specific.'})


class RemoteToolDetection(CustomerScoped, Provenanced):
    """A remote access tool observed in the RMM software inventory."""
    tool_key = models.CharField(max_length=60)
    tool_name = models.CharField(max_length=200)
    method_type = models.CharField(max_length=24, choices=METHOD_TYPES, blank=True)
    classification = models.CharField(max_length=14, choices=DETECTION_CLASSES)
    flags = models.JSONField(default=list, blank=True, help_text='Every classification that applies.')
    reason = models.TextField(blank=True)
    software_names = models.JSONField(default=list, blank=True)
    device_count = models.PositiveIntegerField(default=0)
    devices = models.JSONField(default=list, blank=True, help_text='[{"id", "name", "last_seen"}] (capped).')
    first_seen_at = models.DateTimeField(null=True, blank=True)
    last_seen_at = models.DateTimeField(null=True, blank=True, help_text='Newest inventory sync that showed it.')
    last_sync_at = models.DateTimeField(null=True, blank=True, help_text='Last successful RMM sync.')
    source_connected = models.BooleanField(null=True, blank=True)
    approved_tool = models.ForeignKey(ApprovedRemoteTool, on_delete=models.SET_NULL, null=True, blank=True,
                                      related_name='detections')
    method = models.ForeignKey(RemoteAccessMethod, on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='detections')
    status = models.CharField(max_length=14, choices=DETECTION_STATUSES, default='open')
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.TextField(blank=True)

    class Meta:
        ordering = ['organization', 'status', 'tool_name']
        constraints = [models.UniqueConstraint(fields=['organization', 'tool_key'], name='te_rtd_unique_tool')]

    def __str__(self):
        return f'{self.tool_name}: {self.get_classification_display()}'

    @property
    def is_stale(self):
        return self.source_connected is False

    def clean(self):
        self.check_same_customer(method=self.method, approved_tool=self.approved_tool)
