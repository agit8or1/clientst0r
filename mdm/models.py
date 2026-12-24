"""
Device management (MDM) integrations — roadmap Phase 106.

Clientst0r does not run an MDM server. It reads inventory and compliance from
the customer's MDM provider (Microsoft Intune with Entra ID, Jamf Pro, Kandji,
Apple Business Manager, Android Enterprise) and records it; it never sends a
device command except an approved device action (106.4, mdm/device_actions.py):
lock or retire on Intune, approved by a second person, with step-up, through a
separate administrative app registration, confirmed by reading the device back.

Tenancy: one install serves one MSP and `Organization` is a customer. A
connection belongs to one customer (`organization` set) or is MSP-wide
(`organization` empty, for multi-tenant providers such as one Android
Management project with an enterprise per customer); devices of an MSP-wide
connection get their customer through `MdmCustomerMapping` (by the device's
`scope_key`) and stay unmapped (organization NULL) until mapped. Unmapped rows
are visible only to users whose role reaches every customer.

The asset is the one device record: an MdmDevice links to an existing
assets.Asset (and to the RMM device of the same hardware) by stable
identifiers. Nothing here creates assets; an unmatched device stays unmatched.
"""
from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from integrations.portal_links import portal_url_field
from vault.secret_fields import SealedTextField

PROVIDER_INTUNE = 'intune'
PROVIDER_JAMF = 'jamf'
PROVIDER_KANDJI = 'kandji'
PROVIDER_ABM = 'abm'
PROVIDER_ANDROID = 'android'
PROVIDER_MOSYLE = 'mosyle'
PROVIDER_CHOICES = [
    (PROVIDER_INTUNE, 'Microsoft Intune (with Entra ID devices)'),
    (PROVIDER_JAMF, 'Jamf Pro'),
    (PROVIDER_KANDJI, 'Kandji'),
    (PROVIDER_ABM, 'Apple Business Manager'),
    (PROVIDER_ANDROID, 'Android Enterprise (Android Management API)'),
    (PROVIDER_MOSYLE, 'Mosyle (unavailable: no official API documentation)'),
]

PLATFORM_CHOICES = [
    ('windows', 'Windows'), ('macos', 'macOS'), ('ios', 'iPhone (iOS)'), ('ipados', 'iPad (iPadOS)'),
    ('android', 'Android'), ('linux', 'Linux'), ('other', 'Other'),
]
COMPLIANCE_COMPLIANT = 'compliant'
COMPLIANCE_NONCOMPLIANT = 'noncompliant'
COMPLIANCE_GRACE = 'grace'
COMPLIANCE_ERROR = 'error'
COMPLIANCE_UNKNOWN = 'unknown'
COMPLIANCE_NOT_REPORTED = 'not_reported'
COMPLIANCE_CHOICES = [
    (COMPLIANCE_COMPLIANT, 'Compliant'), (COMPLIANCE_NONCOMPLIANT, 'Not compliant'),
    (COMPLIANCE_GRACE, 'In grace period'), (COMPLIANCE_ERROR, 'Error / conflict'),
    (COMPLIANCE_UNKNOWN, 'Unknown'), (COMPLIANCE_NOT_REPORTED, 'Not reported by this provider'),
]
OWNERSHIP_CHOICES = [('corporate', 'Corporate'), ('personal', 'Personal'), ('unknown', 'Unknown')]


class MdmConnection(models.Model):
    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE, null=True, blank=True, related_name='mdm_connections',
        help_text='The customer this connection belongs to. Empty = MSP-wide (devices mapped to customers '
                  'by their enterprise / scope).')
    provider = models.CharField(max_length=20, choices=PROVIDER_CHOICES)
    name = models.CharField(max_length=120)
    # Provider account reference (never a secret): Intune tenant ID, Kandji
    # subdomain, Android enterprise ID (customer connection) or Google Cloud
    # project ID (MSP-wide). Empty for Jamf (base_url) and ABM.
    account_ref = models.CharField(max_length=200, blank=True,
                                   help_text='Tenant ID (Intune), subdomain (Kandji), enterprise ID or '
                                             'project ID (Android). Not a secret.')
    region = models.CharField(max_length=4, blank=True, default='us',
                              choices=[('us', 'US'), ('eu', 'EU')], help_text='Kandji only.')
    base_url = models.URLField(blank=True, help_text='Jamf Pro only, e.g. https://example.jamfcloud.com')
    # 152.14: where "Open portal" links go (the web console, not the API).
    management_portal_url = portal_url_field()
    allow_private_address = models.BooleanField(
        default=False, verbose_name='Server is on a private network',
        help_text='Jamf Pro on the MSP or customer LAN. Only MSP staff who manage every customer can change '
                  'this; changes are audited.')
    # Sealed JSON: {"client_id", "client_secret"} / {"api_token"} /
    # {"client_id", "key_id", "private_key"} / {"service_account_json"}.
    # Never echoed back; replaced (rotated) as a whole.
    credentials = SealedTextField(blank=True)
    credentials_updated_at = models.DateTimeField(null=True, blank=True)
    credentials_expire_on = models.DateField(
        null=True, blank=True, help_text='When the provider secret or key expires (e.g. an Entra client '
                                         'secret). Clientst0r warns 30 days before.')

    # Connection test (106.1): what the provider actually granted.
    last_test_at = models.DateTimeField(null=True, blank=True)
    last_test_ok = models.BooleanField(null=True, blank=True)
    last_test_message = models.CharField(max_length=500, blank=True)
    provider_version = models.CharField(max_length=100, blank=True)
    granted_permissions = models.JSONField(default=list, blank=True,
                                           help_text='Permissions / roles the provider reported for this '
                                                     'credential.')
    capabilities = models.JSONField(default=dict, blank=True,
                                    help_text='What this connection can read, as tested.')
    excess_permissions = models.JSONField(default=list, blank=True,
                                          help_text='Granted permissions beyond read-only inventory.')

    # 106.4 approved device actions: a SEPARATE app registration with the
    # privileged-operations permission, sealed; never used by the read sync.
    actions_enabled = models.BooleanField(default=False, help_text='Allow approved lock / retire requests to be '
                                                                   'sent through this connection (Intune only).')
    action_credentials = SealedTextField(blank=True)
    action_credentials_updated_at = models.DateTimeField(null=True, blank=True)

    sync_interval_minutes = models.PositiveIntegerField(default=240)
    last_sync_at = models.DateTimeField(null=True, blank=True, help_text='Last complete, successful sync.')
    last_sync_attempt_at = models.DateTimeField(null=True, blank=True)
    last_sync_status = models.CharField(max_length=10, blank=True, help_text='ok / error')
    last_sync_error = models.TextField(blank=True)
    last_sync_count = models.PositiveIntegerField(null=True, blank=True)
    active = models.BooleanField(default=True)

    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return f'{self.name} ({self.get_provider_display()})'

    @property
    def is_msp_wide(self):
        return self.organization_id is None

    def get_credentials(self):
        try:
            return self._meta.get_field('credentials').unseal_json(self.credentials) or {}
        except Exception:
            return {}

    def set_credentials(self, data):
        self.credentials = self._meta.get_field('credentials').seal_json(data or {})
        self.credentials_updated_at = timezone.now()

    def get_action_credentials(self):
        if not self.action_credentials:
            return {}
        try:
            return self._meta.get_field('action_credentials').unseal_json(self.action_credentials) or {}
        except Exception:  # noqa: BLE001 - an unreadable sealed value reads as not configured
            return {}

    def set_action_credentials(self, data):
        self.action_credentials = self._meta.get_field('action_credentials').seal_json(data or {})
        self.action_credentials_updated_at = timezone.now()

    def is_due(self, now=None):
        now = now or timezone.now()
        if not self.active:
            return False
        last = self.last_sync_attempt_at
        return last is None or (now - last).total_seconds() >= max(self.sync_interval_minutes, 15) * 60

    def consent_url(self):
        """Microsoft admin-consent link for the customer's administrator (no
        secret in it: tenant and application IDs only)."""
        if self.provider != PROVIDER_INTUNE or not self.account_ref:
            return ''
        client_id = self.get_credentials().get('client_id', '')
        if not client_id:
            return ''
        from urllib.parse import quote
        return (f'https://login.microsoftonline.com/{quote(self.account_ref, safe="")}/adminconsent'
                f'?client_id={quote(client_id, safe="")}')


class MdmCustomerMapping(models.Model):
    """MSP-wide connections: which customer a provider scope (an Android
    enterprise, for example) belongs to."""
    connection = models.ForeignKey(MdmConnection, on_delete=models.CASCADE, related_name='mappings')
    scope_key = models.CharField(max_length=255, help_text='e.g. enterprises/LC01234567')
    scope_label = models.CharField(max_length=255, blank=True)
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='mdm_mappings', help_text='Empty = not mapped yet.')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['scope_label', 'scope_key']
        constraints = [models.UniqueConstraint(fields=['connection', 'scope_key'], name='uniq_mdm_mapping')]

    def __str__(self):
        return self.scope_label or self.scope_key


class MdmPolicy(models.Model):
    """Per-customer rules. The row with organization NULL is the default."""
    organization = models.OneToOneField('core.Organization', on_delete=models.CASCADE, null=True, blank=True,
                                        related_name='mdm_policy')
    include_personal_devices = models.BooleanField(
        default=False, help_text='Record personal (BYOD) devices. Their app lists are never recorded.')
    collect_apps = models.BooleanField(default=True,
                                       help_text='Record installed apps of corporate devices where the provider '
                                                 'returns them.')
    stale_days = models.PositiveIntegerField(default=14, help_text='A device with no check-in for this long is '
                                                                   'stale.')
    alert_noncompliant = models.BooleanField(default=True)
    alert_unencrypted = models.BooleanField(default=True)
    alert_stale = models.BooleanField(default=True)
    auto_ticket = models.BooleanField(default=False, help_text='Open a ticket for each new alert (one per alert).')
    updated_at = models.DateTimeField(auto_now=True)

    DEFAULTS = dict(include_personal_devices=False, collect_apps=True, stale_days=14, alert_noncompliant=True,
                    alert_unencrypted=True, alert_stale=True, auto_ticket=False)

    class Meta:
        verbose_name_plural = 'MDM policies'

    def __str__(self):
        return f'MDM policy ({self.organization or "default"})'

    @classmethod
    def for_org(cls, organization):
        row = None
        if organization is not None:
            org_id = getattr(organization, 'pk', organization)
            row = cls.objects.filter(organization_id=org_id).first()
        return row or cls.objects.filter(organization__isnull=True).first() or cls(**cls.DEFAULTS)


class MdmDevice(models.Model):
    LINK_AUTO, LINK_CONFIRMED, LINK_REVIEW, LINK_UNLINKED = 'auto', 'confirmed', 'review', 'unlinked'
    LINK_CHOICES = [
        ('', 'Unmatched'), (LINK_AUTO, 'Matched automatically'), (LINK_CONFIRMED, 'Matched by a technician'),
        (LINK_REVIEW, 'Needs review'), (LINK_UNLINKED, 'Left unmatched by a technician'),
    ]

    connection = models.ForeignKey(MdmConnection, on_delete=models.CASCADE, related_name='devices')
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='mdm_devices', help_text='Empty = not mapped to a customer.')
    provider_id = models.CharField(max_length=255, help_text="The provider's stable device ID.")
    scope_key = models.CharField(max_length=255, blank=True)
    name = models.CharField(max_length=255, blank=True)
    platform = models.CharField(max_length=10, choices=PLATFORM_CHOICES, default='other')
    manufacturer = models.CharField(max_length=255, blank=True)
    model = models.CharField(max_length=255, blank=True)
    serial_number = models.CharField(max_length=255, blank=True, db_index=True)
    os_name = models.CharField(max_length=100, blank=True)
    os_version = models.CharField(max_length=100, blank=True)
    enrollment = models.CharField(max_length=120, blank=True, help_text='Enrollment type / state as reported.')
    enrolled_at = models.DateTimeField(null=True, blank=True)
    last_checkin_at = models.DateTimeField(null=True, blank=True)
    compliance = models.CharField(max_length=15, choices=COMPLIANCE_CHOICES, default=COMPLIANCE_UNKNOWN)
    compliance_detail = models.CharField(max_length=500, blank=True)
    encrypted = models.BooleanField(null=True, blank=True, help_text='Empty = not reported.')
    policy_state = models.CharField(max_length=255, blank=True)
    ownership = models.CharField(max_length=10, choices=OWNERSHIP_CHOICES, default='unknown')
    assigned_user_name = models.CharField(max_length=255, blank=True)
    assigned_user_email = models.CharField(max_length=255, blank=True, db_index=True)
    apps = models.JSONField(default=list, blank=True, help_text='[{name, version}] — corporate devices only, '
                                                               'where the provider returns them.')
    apps_supported = models.BooleanField(default=False)
    extra = models.JSONField(default=dict, blank=True, help_text='Other reported facts (no secrets).')

    observed_at = models.DateTimeField(default=timezone.now, help_text='When a sync last returned this device.')
    first_seen_at = models.DateTimeField(default=timezone.now)
    removed_at = models.DateTimeField(null=True, blank=True,
                                      help_text='Set when a complete sync no longer returned the device.')

    asset = models.ForeignKey('assets.Asset', on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='mdm_devices')
    rmm_device = models.ForeignKey('integrations.RMMDevice', on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='mdm_devices')
    link_status = models.CharField(max_length=10, choices=LINK_CHOICES, blank=True, default='')
    link_note = models.CharField(max_length=500, blank=True)
    link_candidates = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ['name']
        constraints = [models.UniqueConstraint(fields=['connection', 'provider_id'], name='uniq_mdm_device')]
        indexes = [models.Index(fields=['organization', 'compliance']),
                   models.Index(fields=['organization', 'removed_at'])]

    def __str__(self):
        return self.name or self.serial_number or self.provider_id

    @property
    def is_current(self):
        return self.removed_at is None


ALERT_KINDS = [
    ('noncompliant', 'Not compliant'),
    ('unencrypted', 'Not encrypted'),
    ('stale', 'No recent check-in'),
    ('sync_stale', 'No recent data from connection'),
    ('credentials_expiring', 'Credentials expiring'),
]
ALERT_OPEN, ALERT_ACK, ALERT_RESOLVED = 'open', 'acknowledged', 'resolved'
ALERT_STATUS_CHOICES = [(ALERT_OPEN, 'Open'), (ALERT_ACK, 'Acknowledged'), (ALERT_RESOLVED, 'Resolved')]
SEVERITY_CHOICES = [('warning', 'Warning'), ('critical', 'Critical')]


class MdmAlert(models.Model):
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='mdm_alerts')
    connection = models.ForeignKey(MdmConnection, on_delete=models.CASCADE, related_name='alerts')
    device = models.ForeignKey(MdmDevice, on_delete=models.CASCADE, null=True, blank=True, related_name='alerts')
    kind = models.CharField(max_length=25, choices=ALERT_KINDS)
    severity = models.CharField(max_length=10, choices=SEVERITY_CHOICES, default='warning')
    status = models.CharField(max_length=15, choices=ALERT_STATUS_CHOICES, default=ALERT_OPEN)
    title = models.CharField(max_length=300)
    detail = models.TextField(blank=True)
    dedup_key = models.CharField(max_length=300)
    first_seen_at = models.DateTimeField(default=timezone.now)
    last_seen_at = models.DateTimeField(default=timezone.now)
    occurrences = models.PositiveIntegerField(default=1)
    acknowledged_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                        blank=True, related_name='+')
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    ticket = models.ForeignKey('psa.Ticket', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')

    class Meta:
        ordering = ['-last_seen_at']
        constraints = [
            models.UniqueConstraint(fields=['connection', 'dedup_key'],
                                    condition=Q(status__in=['open', 'acknowledged']),
                                    name='uniq_mdm_live_alert'),
        ]
        indexes = [models.Index(fields=['organization', 'status'])]

    def __str__(self):
        return self.title

    @property
    def is_live(self):
        return self.status != ALERT_RESOLVED


class MdmLifecycleRun(models.Model):
    """106.5: the MDM steps added to a joiner or leaver ticket's checklist
    (psa.TicketChecklistItem rows, each needing approval). One run per ticket
    and kind; re-running adds steps only for devices not yet covered."""
    KIND_LEAVER, KIND_JOINER = 'leaver', 'joiner'
    KIND_CHOICES = [(KIND_LEAVER, 'Leaver (offboarding)'), (KIND_JOINER, 'Joiner (onboarding)')]

    ticket = models.ForeignKey('psa.Ticket', on_delete=models.CASCADE, related_name='mdm_lifecycle_runs')
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+')
    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    person_email = models.CharField(max_length=255)
    person_name = models.CharField(max_length=255, blank=True)
    device_ids = models.JSONField(default=list, blank=True, help_text='MdmDevice ids covered by steps.')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(fields=['ticket', 'kind'], name='uniq_mdm_lifecycle_run')]

    def __str__(self):
        return f'{self.get_kind_display()} {self.person_email} ({self.ticket_id})'


# ---------------------------------------------------------------------------
# 63.23 Policy assignment requests (mdm/policy_assignment.py has the rules)
# ---------------------------------------------------------------------------

class PolicyAssignmentRequest(models.Model):
    """A request to assign (or remove) one provider policy or profile to a
    set of one customer's endpoints. Clientst0r records the request, its
    preview, approval and each device's result; the MDM or RMM authorizes and
    executes. A provider whose assignment call has not been verified against a
    sandbox is never called: the request is handed off to be carried out in
    the provider's console and the results are recorded here."""
    SOURCE_MDM, SOURCE_RMM = 'mdm', 'rmm'
    SOURCE_CHOICES = [(SOURCE_MDM, 'Device management (MDM)'), (SOURCE_RMM, 'RMM')]
    OP_ASSIGN, OP_REMOVE = 'assign', 'remove'
    OPERATION_CHOICES = [(OP_ASSIGN, 'Assign'), (OP_REMOVE, 'Remove')]
    PENDING_APPROVAL, APPROVED, HANDED_OFF, SENT = 'pending_approval', 'approved', 'handed_off', 'sent'
    COMPLETED, PARTIAL, FAILED, REJECTED, CANCELLED = 'completed', 'partial', 'failed', 'rejected', 'cancelled'
    STATUS_CHOICES = [
        (PENDING_APPROVAL, 'Waiting for approval'),
        (APPROVED, 'Approved — ready to send'),
        (HANDED_OFF, 'Handed off — carry out in the provider console'),
        (SENT, 'Sent to the provider'),
        (COMPLETED, 'Completed'),
        (PARTIAL, 'Partly completed'),
        (FAILED, 'Failed'),
        (REJECTED, 'Approval rejected'),
        (CANCELLED, 'Cancelled'),
    ]
    OPEN = {PENDING_APPROVAL, APPROVED, HANDED_OFF, SENT}

    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+')
    source = models.CharField(max_length=5, choices=SOURCE_CHOICES)
    mdm_connection = models.ForeignKey(MdmConnection, on_delete=models.PROTECT, null=True, blank=True,
                                       related_name='policy_requests')
    rmm_connection = models.ForeignKey('integrations.RMMConnection', on_delete=models.PROTECT, null=True,
                                       blank=True, related_name='+')
    provider = models.CharField(max_length=40, help_text='Provider key at request time')
    operation = models.CharField(max_length=8, choices=OPERATION_CHOICES, default=OP_ASSIGN)
    policy_ref = models.CharField(max_length=200, help_text="The provider's ID for the policy or profile")
    policy_name = models.CharField(max_length=200)
    reason = models.CharField(max_length=500)
    digest = models.CharField(max_length=64, help_text='SHA-256 of the exact operation (customer, source, policy, '
                                                       'operation, devices); binds the approval')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=PENDING_APPROVAL)
    delivery = models.CharField(max_length=10, default='manual',
                                help_text="'provider' once the provider's assignment call is verified; "
                                          "'manual' (hand-off) until then")
    approval = models.ForeignKey('rmm_permissions.RMMApproval', on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='+')
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    sent_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='+')
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['organization', 'status'])]

    def __str__(self):
        return f'{self.get_operation_display()} "{self.policy_name}" — {self.organization} (#{self.pk})'

    @property
    def is_open(self):
        return self.status in self.OPEN


class PolicyAssignmentTarget(models.Model):
    """One endpoint of a request and the provider's result for it."""
    PENDING, NOT_SENT, SUCCEEDED, FAILED, REFUSED = 'pending', 'not_sent', 'succeeded', 'failed', 'refused'
    RESULT_CHOICES = [
        (PENDING, 'Waiting'),
        (NOT_SENT, 'Not sent — carry out in the provider console'),
        (SUCCEEDED, 'Succeeded'),
        (FAILED, 'Failed'),
        (REFUSED, 'Refused by the provider'),
    ]
    FINAL = {SUCCEEDED, FAILED, REFUSED}

    request = models.ForeignKey(PolicyAssignmentRequest, on_delete=models.CASCADE, related_name='targets')
    mdm_device = models.ForeignKey(MdmDevice, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    rmm_device = models.ForeignKey('integrations.RMMDevice', on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    device_name = models.CharField(max_length=255)
    device_ref = models.CharField(max_length=255, help_text="The provider's device ID as recorded")
    platform = models.CharField(max_length=20, blank=True)
    result = models.CharField(max_length=10, choices=RESULT_CHOICES, default=PENDING)
    result_message = models.CharField(max_length=500, blank=True)
    result_source = models.CharField(max_length=12, blank=True,
                                     help_text="'provider' (reported by the provider) or 'technician' (recorded "
                                               "from the provider console)")
    result_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name='+')
    result_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['device_name', 'pk']

    def __str__(self):
        return f'{self.device_name}: {self.get_result_display()}'


class MdmDeviceAction(models.Model):
    """106.4 An approved device action (lock or retire) for one managed device.
    Requested, approved by a second person bound to the digest, sent once by
    the requester after step-up, and confirmed only by reading the device back
    from the provider."""
    ACTION_LOCK, ACTION_RETIRE = 'lock', 'retire'
    ACTION_CHOICES = [(ACTION_LOCK, 'Remote lock'), (ACTION_RETIRE, 'Retire (remove company data)')]
    PENDING_APPROVAL, APPROVED, SENT, CONFIRMED = 'pending_approval', 'approved', 'sent', 'confirmed'
    FAILED, REJECTED, CANCELLED = 'failed', 'rejected', 'cancelled'
    STATUS_CHOICES = [
        (PENDING_APPROVAL, 'Waiting for approval'), (APPROVED, 'Approved — ready to send'),
        (SENT, 'Sent — waiting for the provider to confirm'), (CONFIRMED, 'Confirmed by the provider'),
        (FAILED, 'Failed'), (REJECTED, 'Approval rejected'), (CANCELLED, 'Cancelled'),
    ]

    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+')
    connection = models.ForeignKey(MdmConnection, on_delete=models.PROTECT, related_name='device_actions')
    device = models.ForeignKey(MdmDevice, on_delete=models.PROTECT, related_name='actions')
    action = models.CharField(max_length=10, choices=ACTION_CHOICES)
    reason = models.CharField(max_length=500)
    digest = models.CharField(max_length=64)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=PENDING_APPROVAL)
    approval = models.ForeignKey('rmm_permissions.RMMApproval', on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='+')
    ticket = models.ForeignKey('psa.Ticket', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    m365_proposal = models.ForeignKey('integrations.M365AdminProposal', on_delete=models.SET_NULL, null=True,
                                      blank=True, related_name='device_actions')
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    sent_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='+')
    sent_at = models.DateTimeField(null=True, blank=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    result_message = models.CharField(max_length=500, blank=True)
    provider_confirmation = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['organization', 'status'], name='mdm_action_org_status')]

    def __str__(self):
        return f'{self.get_action_display()} {self.device} (#{self.pk})'
