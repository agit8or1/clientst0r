"""
security_alerts/models.py — Phase 9 security event ingestion.

EDR / AV / Firewall vendors all alert independently. This app
aggregates alerts from all configured vendors, surfaces them on the
PSA dashboard, and lets techs triage from one screen.
"""
import logging

from django.conf import settings as django_settings
from django.db import models
from integrations.portal_links import portal_url_field
from vault.secret_fields import EncryptedTextField, hash_token

logger = logging.getLogger(__name__)


class SecurityVendorConnection(models.Model):
    """A configured connection to a security vendor (EDR / AV / firewall)."""

    PROVIDER_CATEGORIES = [
        ('edr', 'Endpoint Detection & Response'),
        ('av', 'Antivirus'),
        ('firewall', 'Firewall'),
    ]
    PROVIDER_CHOICES = [
        # EDR
        ('crowdstrike_falcon', 'CrowdStrike Falcon'),
        ('sentinelone', 'SentinelOne Singularity'),
        ('defender', 'Microsoft Defender for Endpoint'),
        ('sophos_central', 'Sophos Central'),
        ('huntress', 'Huntress'),
        ('threatlocker', 'ThreatLocker'),
        # AV
        ('bitdefender', 'Bitdefender GravityZone'),
        ('webroot', 'Webroot'),
        ('malwarebytes', 'Malwarebytes'),
        ('eset', 'ESET'),
        # Firewall
        ('fortinet', 'Fortinet FortiGate'),
        ('palo_alto', 'Palo Alto'),
        ('sonicwall', 'SonicWall'),
        ('meraki_mx', 'Cisco Meraki MX'),
        ('sophos_xg', 'Sophos XG'),
        ('pfsense', 'pfSense'),
    ]

    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='security_vendor_connections',
        help_text='MSP tenant that owns the connection.',
    )
    client_org = models.ForeignKey(
        'core.Organization', on_delete=models.SET_NULL,
        related_name='security_vendor_connections_for_client',
        null=True, blank=True,
        help_text='Optionally pin the connection to a specific client. '
                  'Leave blank for an MSP-wide connection.',
    )
    name = models.CharField(max_length=120)
    provider = models.CharField(max_length=40, choices=PROVIDER_CHOICES)
    # 152.14: where "Open portal" links go (the web console, not the API).
    management_portal_url = portal_url_field()
    category = models.CharField(max_length=20, choices=PROVIDER_CATEGORIES)

    # Provider credentials. Until v3.17.602 this column held whatever was
    # typed into the form, in plaintext, despite its name; it is now an
    # EncryptedTextField (enc2$ envelope), and the form never echoes it.
    credentials_encrypted = EncryptedTextField(blank=True,
        help_text='Encrypted blob of provider-specific creds '
                  '(API key / token / username+password / etc).')
    base_url = models.URLField(blank=True,
        help_text='Provider tenant URL (e.g. https://api.crowdstrike.com).')
    # The URL token is stored as an HMAC and the shared secret encrypted;
    # both are shown once, when issued (issue_webhook_credentials()).
    webhook_token_hash = models.CharField(max_length=64, blank=True, db_index=True,
        help_text='HMAC-SHA256 of the inbound webhook URL token.')
    webhook_secret = EncryptedTextField(blank=True,
        help_text='HMAC shared secret for verifying inbound webhook payloads (encrypted).')
    # v3.17.715 (roadmap 81.5): new connections require a signature; existing
    # connections keep accepting unsigned posts until an administrator turns this on.
    require_signature = models.BooleanField(
        default=True,
        help_text='Refuse webhook posts without a valid X-Cst0r-Signature. When off, the URL '
                  'token alone is accepted (a signature, if sent, is still checked).')

    # Roadmap 51.88: dated cut-over for connections that still take token-only
    # posts. Empty (the default, and every connection on upgrade) keeps today's
    # behaviour; from this date on unsigned posts are refused.
    signature_required_from = models.DateField(
        null=True, blank=True,
        help_text='Refuse unsigned webhook posts from this date on (install time zone). '
                  'Empty: follows the switch above only.')
    unsigned_refused_count = models.PositiveIntegerField(default=0,
        help_text='Unsigned webhook posts refused because a signature is required.')
    unsigned_refused_at = models.DateTimeField(null=True, blank=True)

    # Polling
    poll_interval_minutes = models.PositiveIntegerField(default=5)
    is_active = models.BooleanField(default=True)
    sync_enabled = models.BooleanField(default=True)
    # 84.5: scheduled polling of the vendor's API (only for a vendor with a
    # working adapter) is off until an administrator switches it on, so every
    # existing connection stays webhook only after the upgrade.
    api_polling_enabled = models.BooleanField(default=False,
        help_text='Poll the vendor API on schedule (needs API credentials). Off by default.')
    # 86.2: isolation requests through this connection are off until an
    # administrator allows them; every request still needs an approval.
    endpoint_actions_enabled = models.BooleanField(default=False,
        help_text='Allow approved isolation / release requests to be sent to the vendor through this '
                  'connection. Each request still needs an approval; the vendor executes it.')
    last_sync_at = models.DateTimeField(null=True, blank=True)
    last_sync_status = models.CharField(max_length=40, blank=True,
        help_text='ok / error / running.')
    last_error = models.TextField(blank=True)

    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'security_vendor_connections'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['organization', 'is_active']),
            models.Index(fields=['provider']),
            models.Index(fields=['client_org']),
        ]

    def __str__(self):
        return f'{self.name} ({self.get_provider_display()})'

    WEBHOOK_TOKEN_PURPOSE = 'security_alerts.vendor.webhook'

    @property
    def signature_enforced(self):
        """Posts must be signed now (switch on, or cut-over date reached)."""
        from .signature_cutover import signature_required
        return signature_required(self.require_signature, self.signature_required_from)

    @property
    def signature_cutover_state(self):
        from .signature_cutover import cutover_state
        return cutover_state(self.require_signature, self.signature_required_from)

    @property
    def polls_api(self):
        """True only when a working API adapter exists for this vendor."""
        from .capabilities import polls_api
        return polls_api(self.provider)

    def get_credentials(self):
        """The API credentials as a dict: the stored JSON object, or
        {'api_key': text} for a plain value. Used by adapters and by
        integrations.health to scrub the values from error text."""
        import json
        raw = (self.credentials_encrypted or '').strip()
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except ValueError:
            return {'api_key': raw}
        return data if isinstance(data, dict) else {'api_key': raw}

    @property
    def supports_isolation(self):
        from .capabilities import api_adapter
        adapter = api_adapter(self.provider)
        return bool(adapter is not None and getattr(adapter, 'supports_isolation', False))

    @classmethod
    def hash_webhook_token(cls, raw):
        return hash_token(raw, cls.WEBHOOK_TOKEN_PURPOSE)

    @classmethod
    def lookup_by_webhook_token(cls, raw, **filters):
        if not raw:
            return None
        return cls.objects.filter(
            webhook_token_hash=cls.hash_webhook_token(raw), **filters).first()

    def issue_webhook_credentials(self):
        """Mint a new URL token and HMAC secret. Returns (token, secret);
        the caller shows them once. Only the hash / ciphertext persist."""
        import secrets
        token = secrets.token_urlsafe(32)
        secret = secrets.token_hex(32)
        self.webhook_token_hash = self.hash_webhook_token(token)
        self.webhook_secret = secret
        self.issued_webhook_token = token
        self.issued_webhook_secret = secret
        return token, secret

    def save(self, *args, **kwargs):
        if not self.webhook_token_hash or not self.webhook_secret:
            self.issue_webhook_credentials()
        super().save(*args, **kwargs)


class SecurityAlert(models.Model):
    """A security alert ingested from a vendor."""
    SEVERITY_CHOICES = [
        ('info', 'Informational'),
        ('low', 'Low'),
        ('medium', 'Medium'),
        ('high', 'High'),
        ('critical', 'Critical'),
    ]
    STATUS_CHOICES = [
        ('new', 'New'),
        ('acknowledged', 'Acknowledged'),
        ('dismissed', 'Dismissed'),
        ('resolved', 'Resolved'),
    ]

    connection = models.ForeignKey(
        SecurityVendorConnection, on_delete=models.CASCADE,
        related_name='alerts',
        null=True, blank=True,
        help_text='Source vendor connection (poller / vendor webhook). '
                  'Null when the alert was ingested via a SIEM endpoint.',
    )
    siem_endpoint = models.ForeignKey(
        'security_alerts.SIEMWebhookEndpoint', on_delete=models.SET_NULL,
        related_name='alerts', null=True, blank=True,
        help_text='Phase 23 v3.17.337: source SIEM webhook endpoint when '
                  'the alert came in via /security/siem/webhook/.',
    )
    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='security_alerts',
    )
    client_org = models.ForeignKey(
        'core.Organization', on_delete=models.SET_NULL,
        related_name='security_alerts_for_client',
        null=True, blank=True,
    )

    external_id = models.CharField(max_length=200,
        help_text='Vendor-side unique ID — used for dedupe.')
    severity = models.CharField(max_length=20, choices=SEVERITY_CHOICES, default='medium')
    title = models.CharField(max_length=300)
    description = models.TextField(blank=True)
    asset_hint = models.CharField(max_length=200, blank=True,
        help_text='Free-form hostname / IP / device name from the alert.')
    raw_payload = models.JSONField(default=dict, blank=True)

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='new')
    seen_at = models.DateTimeField(auto_now_add=True)
    acknowledged_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    auto_ticket = models.ForeignKey(
        'psa.Ticket', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='security_alerts',
        help_text='If a rule auto-created a ticket from this alert, link to it.',
    )
    # Monitoring coverage (roadmap 82.15–82.20). ``seen_at`` is when
    # Clientst0r stored the alert; ``occurred_at`` is the vendor's own event
    # time (validated, else empty). An alert first stored after a monitoring
    # outage — by the first read after recovery or by the backfill — is
    # delivered late: it was not seen in real time.
    occurred_at = models.DateTimeField(null=True, blank=True,
                                       help_text="The vendor's own event time, when it gave a valid one")
    delivered_late = models.BooleanField(default=False,
                                         help_text='Stored only after a monitoring coverage gap')
    delivery_delay_seconds = models.PositiveBigIntegerField(null=True, blank=True,
                                                            help_text='seen_at minus occurred_at')
    coverage_window_id = models.PositiveBigIntegerField(null=True, blank=True,
                                                        help_text='events.CoverageWindow it was recovered from')

    class Meta:
        db_table = 'security_alerts'
        ordering = ['-seen_at']
        unique_together = [
            ['connection', 'external_id'],
            ['siem_endpoint', 'external_id'],
        ]
        indexes = [
            models.Index(fields=['organization', 'status', '-seen_at']),
            models.Index(fields=['client_org', 'severity']),
            models.Index(fields=['severity', 'status']),
            models.Index(fields=['siem_endpoint', '-seen_at']),
        ]

    def __str__(self):
        return f'[{self.severity.upper()}] {self.title[:80]}'

    @property
    def acknowledge_minutes(self):
        if not self.acknowledged_at:
            return None
        return int((self.acknowledged_at - self.seen_at).total_seconds() / 60)


class SecurityAlertRule(models.Model):
    """
    Auto-action rule on incoming alerts. Patterns match on
    (connection / category / severity); action is 'create_ticket' for now.
    Mirrors the workflow_rules engine pattern.
    """
    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='security_alert_rules',
    )
    name = models.CharField(max_length=120)
    is_active = models.BooleanField(default=True)
    priority = models.PositiveIntegerField(default=100)

    # Match clauses — empty = match-all
    match_provider = models.CharField(max_length=40, blank=True)
    match_category = models.CharField(max_length=20, blank=True)
    match_severity_min = models.CharField(
        max_length=20, blank=True,
        choices=SecurityAlert.SEVERITY_CHOICES,
    )
    match_client_org = models.ForeignKey(
        'core.Organization', on_delete=models.SET_NULL,
        related_name='+', null=True, blank=True,
    )

    # Action
    action = models.CharField(max_length=40, default='create_ticket',
        choices=[('create_ticket', 'Create PSA Ticket')])
    ticket_queue_id = models.IntegerField(null=True, blank=True)
    ticket_priority_code = models.CharField(max_length=10, blank=True,
        help_text='P1 / P2 / P3 / P4 / P5 — overrides severity-derived default.')
    ticket_assignee = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        related_name='+', null=True, blank=True,
    )

    # Suppression window — don't auto-ticket between these hours (per Phase 9.4)
    suppress_start_hour = models.IntegerField(null=True, blank=True,
        help_text='0-23 in MSP tenant\'s timezone. Blank = no suppression.')
    suppress_end_hour = models.IntegerField(null=True, blank=True)

    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'security_alert_rules'
        ordering = ['priority', 'pk']

    def __str__(self):
        return f'{self.name} (priority {self.priority})'


class SIEMWebhookEndpoint(models.Model):
    """
    Phase 23 v3.17.337 — generic SIEM/Syslog/CEF webhook endpoint.

    Lets a customer point a SIEM (Splunk HEC, Elastic, Graylog, generic
    syslog forwarder, anything that can POST CEF-ish JSON or raw CEF) at
    `/security/siem/webhook/<token>/`. The token authenticates the source;
    optional HMAC adds cryptographic integrity. Inbound events are mapped
    to `SecurityAlert` rows so the existing triage UI / rules / playbooks
    just work.

    Unlike `SecurityVendorConnection` (which models a polled SaaS API),
    this endpoint is purely inbound — no creds, no polling. Multiple
    endpoints per org are fine (one per SIEM source).
    """

    FORMAT_CHOICES = [
        ('cef', 'CEF (Common Event Format)'),
        ('json', 'Generic JSON'),
        ('syslog', 'Syslog (RFC 5424)'),
    ]

    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='siem_webhook_endpoints',
        help_text='MSP tenant that owns the endpoint.',
    )
    client_org = models.ForeignKey(
        'core.Organization', on_delete=models.SET_NULL,
        related_name='siem_webhook_endpoints_for_client',
        null=True, blank=True,
        help_text='Optionally pin the endpoint to a specific client.',
    )
    name = models.CharField(max_length=120)
    expected_format = models.CharField(
        max_length=20, choices=FORMAT_CHOICES, default='cef',
    )
    # HMAC of the per-endpoint URL token (the token is shown once, when
    # issued). Only the hash is stored.
    token_hash = models.CharField(max_length=64, unique=True,
        help_text='HMAC-SHA256 of the per-endpoint URL token. Auto-generated.')
    hmac_secret = EncryptedTextField(blank=True,
        help_text='If set, inbound POSTs MUST send an X-Cst0r-Signature '
                  'header containing hex-encoded HMAC-SHA256(secret, body). '
                  'Encrypted at rest.')
    require_hmac = models.BooleanField(
        default=True,  # v3.17.715: on for new endpoints; existing endpoints unchanged
        help_text='When True, requests without a valid signature are rejected '
                  'with HTTP 403. When False, signature is verified IF '
                  'sent but optional.',
    )

    # Roadmap 51.88: dated cut-over for connections that still take token-only
    # posts. Empty (the default, and every connection on upgrade) keeps today's
    # behaviour; from this date on unsigned posts are refused.
    signature_required_from = models.DateField(
        null=True, blank=True,
        help_text='Refuse unsigned webhook posts from this date on (install time zone). '
                  'Empty: follows the switch above only.')
    unsigned_refused_count = models.PositiveIntegerField(default=0,
        help_text='Unsigned webhook posts refused because a signature is required.')
    unsigned_refused_at = models.DateTimeField(null=True, blank=True)
    default_severity = models.CharField(
        max_length=20, choices=SecurityAlert.SEVERITY_CHOICES,
        default='medium',
        help_text='Severity used when the inbound payload omits one.',
    )

    is_active = models.BooleanField(default=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    received_count = models.PositiveIntegerField(default=0)

    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'siem_webhook_endpoints'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['organization', 'is_active']),
            models.Index(fields=['token_hash']),
        ]

    def __str__(self):
        return f'{self.name} ({self.get_expected_format_display()})'

    TOKEN_PURPOSE = 'security_alerts.siem.webhook'

    @property
    def signature_enforced(self):
        """Posts must be signed now (switch on, or cut-over date reached)."""
        from .signature_cutover import signature_required
        return signature_required(self.require_hmac, self.signature_required_from)

    @property
    def signature_cutover_state(self):
        from .signature_cutover import cutover_state
        return cutover_state(self.require_hmac, self.signature_required_from)

    @classmethod
    def hash_token(cls, raw):
        return hash_token(raw, cls.TOKEN_PURPOSE)

    @classmethod
    def lookup_by_token(cls, raw, **filters):
        if not raw:
            return None
        return cls.objects.filter(token_hash=cls.hash_token(raw), **filters).first()

    def issue_webhook_credentials(self):
        """Mint a new URL token and HMAC secret; returns (token, secret)
        for one-time display."""
        import secrets
        token = secrets.token_urlsafe(32)
        secret = secrets.token_hex(32)
        self.token_hash = self.hash_token(token)
        self.hmac_secret = secret
        self.issued_token = token
        self.issued_hmac_secret = secret
        return token, secret

    def save(self, *args, **kwargs):
        if not self.token_hash or not self.hmac_secret:
            self.issue_webhook_credentials()
        super().save(*args, **kwargs)


# ---------------------------------------------------------------------------
# Phase 23 v3.17.338 — Security incidents + timelines
# ---------------------------------------------------------------------------

class SecurityIncident(models.Model):
    """Phase 23 v3.17.338 — incidents group related `SecurityAlert` rows.

    An incident is an analyst-facing case file: one row per "thing that
    needs investigating". Incidents are auto-created (or extended) when
    a fresh SecurityAlert lands and matches an open incident on
    (organization, asset_hint, severity) within a configurable
    correlation window. Manual incidents are also fine.

    The dashboard at `/security/incidents/<id>/` shows the timeline
    (`SecurityIncidentEvent` rows) and the linked alerts so a tech can
    see "what happened, in order" without bouncing across tabs.
    """

    SEVERITY_CHOICES = SecurityAlert.SEVERITY_CHOICES
    STATUS_CHOICES = [
        ('open', 'Open'),
        ('investigating', 'Investigating'),
        ('contained', 'Contained'),
        ('resolved', 'Resolved'),
        ('closed', 'Closed'),
    ]

    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='security_incidents',
        help_text='MSP tenant that owns the incident.',
    )
    client_org = models.ForeignKey(
        'core.Organization', on_delete=models.SET_NULL,
        related_name='security_incidents_for_client',
        null=True, blank=True,
    )
    title = models.CharField(max_length=300)
    description = models.TextField(blank=True)
    severity = models.CharField(max_length=20, choices=SEVERITY_CHOICES, default='medium')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='open')

    asset_hint = models.CharField(
        max_length=200, blank=True,
        help_text='Hostname / IP / device anchoring the incident — used for '
                  'auto-correlation of subsequent alerts.',
    )

    alerts = models.ManyToManyField(
        SecurityAlert, related_name='incidents', blank=True,
        help_text='Alerts grouped into this incident.',
    )

    opened_at = models.DateTimeField(auto_now_add=True)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    contained_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    assigned_to = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )

    class Meta:
        db_table = 'security_incidents'
        ordering = ['-opened_at']
        indexes = [
            models.Index(fields=['organization', 'status', '-opened_at']),
            models.Index(fields=['client_org', 'severity']),
            models.Index(fields=['asset_hint']),
        ]

    def __str__(self):
        return f'[{self.severity.upper()}] {self.title[:80]}'

    @property
    def is_open(self):
        return self.status not in {'resolved', 'closed'}

    def add_event(self, kind, message, *, user=None, alert=None):
        """Convenience: append a timeline event."""
        return SecurityIncidentEvent.objects.create(
            incident=self, kind=kind, message=message,
            actor=user, alert=alert,
        )


class SecurityIncidentEvent(models.Model):
    """Phase 23 v3.17.338 — single timeline entry on an incident."""

    KIND_CHOICES = [
        ('opened', 'Opened'),
        ('alert_added', 'Alert added'),
        ('note', 'Analyst note'),
        ('status_change', 'Status change'),
        ('assigned', 'Assigned'),
        ('acknowledged', 'Acknowledged'),
        ('contained', 'Contained'),
        ('resolved', 'Resolved'),
        ('closed', 'Closed'),
        ('playbook_action', 'Playbook action'),
        ('playbook_suggested', 'Playbook suggested'),
        ('sla_breach', 'SLA breach'),
        ('delivered_late', 'Delivered late'),
        ('endpoint_action', 'Endpoint action'),
    ]

    incident = models.ForeignKey(
        SecurityIncident, on_delete=models.CASCADE, related_name='events',
    )
    kind = models.CharField(max_length=30, choices=KIND_CHOICES)
    message = models.TextField(blank=True)
    actor = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    alert = models.ForeignKey(
        SecurityAlert, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    occurred_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'security_incident_events'
        ordering = ['occurred_at', 'pk']
        indexes = [
            models.Index(fields=['incident', 'occurred_at']),
        ]

    def __str__(self):
        return f'{self.get_kind_display()} on incident {self.incident_id}'


class SecurityIncidentSLAPolicy(models.Model):
    """Phase 23 v3.17.340 — SLA targets for security incidents.

    A policy targets a (severity, optional client_org) tuple and sets
    minutes-to-acknowledge / minutes-to-contain / minutes-to-resolve
    deadlines. The breach checker mgmt cmd
    `manage.py check_incident_sla_breaches` walks every open incident,
    computes whether each target has been crossed, and writes a
    `sla_breach` event into the incident timeline (only once per
    target per incident).
    """

    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='security_incident_sla_policies',
        help_text='MSP tenant that owns the policy.',
    )
    client_org = models.ForeignKey(
        'core.Organization', on_delete=models.SET_NULL,
        related_name='+', null=True, blank=True,
        help_text='Optionally pin the policy to one client; '
                  'blank = MSP-wide for the given severity.',
    )
    severity = models.CharField(
        max_length=20, choices=SecurityAlert.SEVERITY_CHOICES,
        help_text='Severity bucket the policy applies to.',
    )

    acknowledge_minutes = models.PositiveIntegerField(
        default=15,
        help_text='Time-to-acknowledge SLA (minutes from open).',
    )
    contain_minutes = models.PositiveIntegerField(
        default=60,
        help_text='Time-to-contain SLA (minutes from open).',
    )
    resolve_minutes = models.PositiveIntegerField(
        default=240,
        help_text='Time-to-resolve SLA (minutes from open).',
    )

    is_active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'security_incident_sla_policies'
        ordering = ['organization', 'severity']
        unique_together = [['organization', 'client_org', 'severity']]

    def __str__(self):
        scope = self.client_org.name if self.client_org else '(MSP-wide)'
        return f'{self.severity} / {scope} — {self.resolve_minutes}m resolve'


def policy_for_incident(incident):
    """Return the most-specific active SLA policy for this incident, or None."""
    qs = SecurityIncidentSLAPolicy.objects.filter(
        organization=incident.organization,
        severity=incident.severity,
        is_active=True,
    )
    # Prefer client-pinned policy
    pinned = qs.filter(client_org=incident.client_org).first() if incident.client_org_id else None
    if pinned:
        return pinned
    return qs.filter(client_org__isnull=True).first()


def evaluate_incident_breaches(incident):
    """Phase 23 v3.17.340 — write `sla_breach` timeline events for any
    SLA target the incident has crossed without being met. Idempotent —
    won't double-record the same breach.

    Returns a list of breach kind strings recorded this call.
    """
    from django.utils import timezone

    policy = policy_for_incident(incident)
    if policy is None:
        return []

    now = timezone.now()
    breaches = []
    existing = set(
        incident.events.filter(kind='sla_breach').values_list('message', flat=True)
    )

    targets = [
        ('acknowledge', policy.acknowledge_minutes, incident.acknowledged_at),
        ('contain', policy.contain_minutes, incident.contained_at),
        ('resolve', policy.resolve_minutes, incident.resolved_at),
    ]
    for label, minutes, met_at in targets:
        deadline = incident.opened_at + _timedelta(minutes=minutes)
        if met_at is not None and met_at <= deadline:
            continue  # met inside SLA, skip
        if met_at is None and now <= deadline:
            continue  # still inside the window
        marker = f'sla_breach:{label}'
        # De-dupe by checking if any prior sla_breach event message starts with marker
        if any(m.startswith(marker) for m in existing):
            continue
        msg = (
            f'{marker} — target {minutes} min exceeded '
            f'(deadline {deadline.isoformat()}, '
            f'{"met " + met_at.isoformat() if met_at else "not met"})'
        )
        incident.add_event(kind='sla_breach', message=msg)
        breaches.append(label)
    return breaches


def _timedelta(*, minutes):
    from datetime import timedelta
    return timedelta(minutes=minutes)


class RemediationPlaybook(models.Model):
    """Phase 23 v3.17.356 — automated remediation playbook.

    A playbook fires when a `SecurityIncident` matches its trigger
    conditions (severity-min + optional client_org). Each playbook
    has an ordered list of `RemediationPlaybookStep` actions
    (create_ticket / send_email / quarantine_asset_flag /
    run_workflow_rule / request_isolation). Playbook execution is recorded in the
    incident timeline as `playbook_action` events.
    """

    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='remediation_playbooks',
    )
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)

    is_active = models.BooleanField(default=True)
    # SR-37 (51.20): a matching playbook runs automatically on incident
    # open only when this is set. Off by default and for every playbook
    # that existed before the field was added; otherwise opening an
    # incident only records a "suggested, awaiting approval" event and a
    # technician runs it from the incident page.
    auto_run = models.BooleanField(
        default=False,
        help_text='Run this playbook automatically when a matching incident '
                  'opens. Off = the playbook is suggested on the incident '
                  'and a technician approves the run.',
    )
    priority = models.PositiveIntegerField(default=100,
        help_text='Lower fires first. Only the first matching playbook '
                  'runs per incident.')

    # Trigger
    match_severity_min = models.CharField(
        max_length=20, blank=True,
        choices=SecurityAlert.SEVERITY_CHOICES,
        help_text='Match incident.severity >= this. Empty = match-all.',
    )
    match_client_org = models.ForeignKey(
        'core.Organization', on_delete=models.SET_NULL,
        related_name='+', null=True, blank=True,
        help_text='If set, only fires for incidents on this client.',
    )

    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        related_name='+', null=True, blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'remediation_playbooks'
        ordering = ['priority', 'pk']

    def __str__(self):
        return f'{self.name} (priority {self.priority})'


class RemediationPlaybookStep(models.Model):
    """Phase 23 v3.17.356 — one action in a playbook."""

    ACTION_CHOICES = [
        ('create_ticket', 'Create PSA ticket'),
        ('send_email', 'Send email'),
        # A label on the asset only: it isolates nothing (see request_isolation).
        ('quarantine_asset_flag', 'Tag asset "security-quarantine" (label only, no isolation)'),
        ('run_workflow_rule', 'Run PSA workflow rule'),
        # 86.2: records an isolation request that waits for its own approval.
        ('request_isolation', 'Request endpoint isolation (needs approval)'),
    ]

    playbook = models.ForeignKey(
        RemediationPlaybook, on_delete=models.CASCADE,
        related_name='steps',
    )
    order = models.PositiveIntegerField(default=10)
    action = models.CharField(max_length=40, choices=ACTION_CHOICES)
    config = models.JSONField(
        default=dict, blank=True,
        help_text='Action-specific config: e.g. {"to": "ops@example.com"} '
                  'for send_email; {"queue_slug": "soc"} for create_ticket.',
    )

    class Meta:
        db_table = 'remediation_playbook_steps'
        ordering = ['order', 'pk']

    def __str__(self):
        return f'{self.playbook.name} #{self.order} {self.action}'


class EndpointIsolationRequest(models.Model):
    """Roadmap 86.2: a request to isolate an endpoint (or release it) through
    a security vendor, with its true state.

    Clientst0r requests and records; the vendor authorizes and executes.
    The lifecycle is requested -> approved -> sent -> acknowledged ->
    confirmed_isolated / released, or failed, rejected or unavailable. Only
    the two confirmed states are a success, and they are set only from the
    vendor's read-back of the device (``state_source`` / ``state_as_of``
    say where and when). A "security-quarantine" asset tag is a label and
    never one of these states.
    """

    ACTION_CHOICES = (('isolate', 'Isolate endpoint'), ('release', 'Release from isolation'))
    STATE_CHOICES = (
        ('requested', 'Requested — awaiting approval'),
        ('approved', 'Approved — not sent yet'),
        ('sent', 'Sent — no vendor answer yet'),
        ('acknowledged', 'Vendor acknowledged — not confirmed'),
        ('confirmed_isolated', 'Confirmed isolated (vendor read-back)'),
        ('released', 'Released (vendor read-back)'),
        ('failed', 'Failed'),
        ('rejected', 'Rejected — not sent'),
        ('unavailable', 'Not available — nothing sent'),
    )
    SUCCESS_STATES = ('confirmed_isolated', 'released')
    TERMINAL_STATES = SUCCESS_STATES + ('failed', 'rejected', 'unavailable')
    IN_FLIGHT_STATES = ('sent', 'acknowledged')

    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE,
                                     related_name='endpoint_isolation_requests')
    client_org = models.ForeignKey('core.Organization', on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='endpoint_isolation_requests_for_client')
    incident = models.ForeignKey(SecurityIncident, on_delete=models.CASCADE, related_name='isolation_requests')
    connection = models.ForeignKey(SecurityVendorConnection, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='isolation_requests')
    action = models.CharField(max_length=10, choices=ACTION_CHOICES, default='isolate')
    device_id = models.CharField(max_length=120, blank=True, help_text="The vendor's device id.")
    device_name = models.CharField(max_length=200, blank=True)
    state = models.CharField(max_length=20, choices=STATE_CHOICES, default='requested', db_index=True)
    reason = models.TextField(blank=True, help_text='Why the request was made.')
    detail = models.TextField(blank=True, help_text='Why the request is in its state (failure, unavailability).')
    requested_via = models.CharField(max_length=20, default='manual', help_text='manual or playbook.')
    requested_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                     blank=True, related_name='+')
    requested_at = models.DateTimeField(auto_now_add=True)
    decided_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name='+', help_text='Who approved or rejected it.')
    decided_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    vendor_action_id = models.CharField(max_length=120, blank=True)
    vendor_status = models.CharField(max_length=60, blank=True, help_text="The vendor's last word on the action.")
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    last_checked_at = models.DateTimeField(null=True, blank=True, help_text='Last read-back attempt.')
    state_source = models.CharField(max_length=120, blank=True, help_text='Where the current state came from.')
    state_as_of = models.DateTimeField(null=True, blank=True, help_text='The source\'s time for the state.')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'security_endpoint_isolation_requests'
        ordering = ['-requested_at', '-pk']  # noqa: RUF012 - Django Meta option
        indexes = [models.Index(fields=['state', 'last_checked_at']),  # noqa: RUF012 - Django Meta option
                   models.Index(fields=['connection', 'device_id', 'action'])]

    def __str__(self):
        return f'{self.get_action_display()} {self.device_name or self.device_id} ({self.state})'

    @property
    def is_success(self):
        return self.state in self.SUCCESS_STATES

    @property
    def is_open(self):
        return self.state not in self.TERMINAL_STATES


_SEVERITY_RANK = {'info': 0, 'low': 1, 'medium': 2, 'high': 3, 'critical': 4}


def playbook_matches(playbook, incident):
    """True when `playbook` is active, owned by the incident's tenant and its
    trigger (client scope + minimum severity) matches the incident."""
    if not playbook.is_active or playbook.organization_id != incident.organization_id:
        return False
    if playbook.match_client_org_id and playbook.match_client_org_id != incident.client_org_id:
        return False
    if playbook.match_severity_min:
        if _SEVERITY_RANK.get(incident.severity, 0) < _SEVERITY_RANK.get(playbook.match_severity_min, 0):
            return False
    return True


def find_matching_playbook(incident):
    """Return the highest-priority active playbook matching this incident, or None."""
    qs = RemediationPlaybook.objects.filter(
        organization=incident.organization, is_active=True,
    ).order_by('priority', 'pk')
    for pb in qs:
        if playbook_matches(pb, incident):
            return pb
    return None


def execute_playbook(playbook, incident, *, dry_run=False, approved_by=None):
    """Phase 23 v3.17.356 — run a playbook against an incident.

    Records each step result as a `playbook_action` timeline event.
    Returns a list of `(step, status, message)` tuples for caller
    inspection. Errors in one step do not halt the rest.

    `approved_by` (SR-37) is the user who approved a manual run; the run is
    recorded in the timeline under their name. Step statuses: ok (the
    action happened), tagged (a quarantine label was put on the asset; the
    endpoint is not isolated), requested (an isolation request was recorded
    and waits for its own approval), unavailable (nothing could be sent),
    skip (nothing done, with the reason), refused (the step was not allowed
    for this incident), error, dry.
    """
    results = []
    if not dry_run:
        who = approved_by.get_username() if approved_by is not None else 'automatic run (auto_run on)'
        incident.add_event(
            kind='playbook_action',
            message=f'playbook={playbook.name} run started; approved by {who}',
            user=approved_by,
        )
    for step in playbook.steps.order_by('order', 'pk'):
        try:
            if dry_run:
                msg = f'[dry] would run {step.action} with {step.config}'
                status = 'dry'
            else:
                status, msg = _run_playbook_step(step, incident, approved_by=approved_by)
        except Exception as exc:
            status = 'error'
            msg = f'{step.action} raised: {exc}'
        incident.add_event(
            kind='playbook_action',
            message=f'playbook={playbook.name} step={step.action} status={status} :: {msg}',
            user=approved_by,
        )
        results.append((step, status, msg))
    return results


def _run_playbook_step(step, incident, approved_by=None):
    """Inner step dispatcher. Returns (status, message)."""
    cfg = step.config or {}
    action = step.action
    if action == 'create_ticket':
        from psa.models import Ticket, Queue, TicketPriority, TicketStatus, TicketType
        queue = (
            Queue.objects.filter(slug=cfg.get('queue_slug')).first()
            if cfg.get('queue_slug')
            else Queue.objects.filter(is_active=True).first()
        )
        priority_code = cfg.get('priority_code') or {
            'critical': 'P1', 'high': 'P2', 'medium': 'P3',
            'low': 'P4', 'info': 'P5',
        }.get(incident.severity, 'P3')
        priority = (TicketPriority.objects.filter(code=priority_code).first()
                    or TicketPriority.objects.first())
        status_obj = TicketStatus.objects.filter(slug='new').first() or TicketStatus.objects.first()
        ttype = TicketType.objects.first()
        ticket = Ticket.objects.create(
            organization=incident.client_org or incident.organization,
            subject=f'[Security Incident] {incident.title[:200]}',
            description=incident.description or 'Auto-created by remediation playbook',
            queue=queue, priority=priority, status=status_obj, ticket_type=ttype,
            source='monitoring',
        )
        return ('ok', f'created ticket {ticket.ticket_number}')
    elif action == 'send_email':
        recipient = (cfg.get('to') or '').strip()
        if not recipient:
            return ('skip', 'no recipient configured')
        from django.core.mail import send_mail
        from django.conf import settings as dj_settings
        subject = cfg.get('subject') or f'[Security] {incident.title[:80]}'
        body = cfg.get('body') or incident.description or 'See incident dashboard.'
        sender = cfg.get('from') or getattr(dj_settings, 'DEFAULT_FROM_EMAIL', 'no-reply@localhost')
        try:
            # SR-37: not fail_silently, so a failed send is reported as an
            # error rather than recorded as delivered.
            sent = send_mail(subject, body, sender, [recipient], fail_silently=False)
        except Exception as exc:
            return ('error', f'send_mail failed: {exc}')
        if not sent:
            return ('error', f'mail to {recipient} was not accepted by the mail backend')
        return ('ok', f'email sent to {recipient}')
    elif action == 'quarantine_asset_flag':
        return _tag_asset_quarantine(incident)
    elif action == 'request_isolation':
        from .isolation import playbook_request
        return playbook_request(incident, step, user=approved_by)
    elif action == 'run_workflow_rule':
        # SR-37: this step never ran anything; it used to report 'ok'. It
        # now checks the rule belongs to the incident's customer (or is a
        # rule for every client) and then reports honestly that playbooks
        # cannot run workflow rules — those fire on ticket events.
        rule_id = cfg.get('rule_id')
        if not rule_id:
            return ('skip', 'no rule_id in config')
        from psa.models import WorkflowRule
        try:
            rule_pk = int(rule_id)
        except (TypeError, ValueError):
            return ('skip', f'invalid rule_id {rule_id!r}')
        rule = WorkflowRule.objects.filter(pk=rule_pk).first()
        if not rule:
            return ('skip', f'workflow rule {rule_pk} not found')
        allowed = {incident.organization_id, incident.client_org_id} - {None}
        if rule.organization_id is not None and rule.organization_id not in allowed:
            return ('refused', f'workflow rule {rule_pk} belongs to another customer')
        return ('skip', f'not supported: playbooks cannot run workflow rule '
                        f'"{rule.name}"; workflow rules fire on ticket events')
    return ('skip', f'unknown action {action}')


def _tag_asset_quarantine(incident):
    """The tag step: put the "security-quarantine" label on the incident's
    asset. A label, not containment (see EndpointIsolationRequest)."""
    # Best-effort: stamp a tag onto the asset matched by asset_hint.
    if not incident.asset_hint:
        return ('skip', 'no asset_hint on incident')
    try:
        from assets.models import Asset
        asset = Asset.objects.filter(
            organization=incident.organization,
            name__iexact=incident.asset_hint,
        ).first() or Asset.objects.filter(
            organization=incident.organization,
            hostname__iexact=incident.asset_hint,
        ).first()
        if not asset:
            return ('skip', f'no asset matched "{incident.asset_hint}"')
        from core.models import Tag
        tag, _ = Tag.objects.get_or_create(
            organization=incident.organization,
            slug='security-quarantine',
            defaults={'name': 'security-quarantine'},
        )
        asset.tags.add(tag)
        # A label, not containment: the status and the text keep it apart
        # from a confirmed endpoint isolation (EndpointIsolationRequest).
        return ('tagged', (f'asset {asset.pk} tagged "security-quarantine" (a label only: the endpoint '
                           f'is not isolated; isolation is a separate request confirmed by the vendor)'))
    except Exception as exc:
        return ('error', f'asset tag failed: {exc}')


def _correlate_alert_to_incident(alert, *, window_minutes=60):
    """Phase 23 v3.17.338 — auto-grouping helper.

    Find an open `SecurityIncident` matching this alert's
    (organization, asset_hint, severity) within `window_minutes`. If
    found, attach the alert and append a timeline event. Otherwise
    open a brand new incident anchored by this alert. Returns the
    SecurityIncident.
    """
    from django.utils import timezone
    from datetime import timedelta
    from events.switches import CORRELATION, enabled
    if not enabled(CORRELATION):
        # Correlation switched off (82.6): the alert stays on its own.
        return None

    cutoff = timezone.now() - timedelta(minutes=window_minutes)
    incident = None
    if alert.asset_hint:
        incident = SecurityIncident.objects.filter(
            organization=alert.organization,
            asset_hint=alert.asset_hint,
            severity=alert.severity,
            status__in=['open', 'investigating'],
            opened_at__gte=cutoff,
        ).order_by('-opened_at').first()

    if incident is None:
        incident = SecurityIncident.objects.create(
            organization=alert.organization,
            client_org=alert.client_org,
            title=alert.title[:300],
            description=alert.description or '',
            severity=alert.severity,
            asset_hint=alert.asset_hint or '',
            status='open',
        )
        incident.alerts.add(alert)
        incident.add_event(
            kind='opened',
            message=f'Incident opened from alert {alert.pk}: {alert.title[:200]}',
            alert=alert,
        )
        # Phase 23 v3.17.356 — matching remediation playbook. SR-37: runs
        # automatically only when the playbook has auto_run set; otherwise
        # it is suggested and waits for a technician to approve the run.
        try:
            pb = find_matching_playbook(incident)
            from events.switches import AUTOMATION, enabled as _switch_on
            if pb is not None:
                # With automation switched off (82.6) an auto-run playbook is
                # only suggested and waits for approval like any other.
                if pb.auto_run and _switch_on(AUTOMATION):
                    execute_playbook(pb, incident)
                else:
                    incident.add_event(
                        kind='playbook_suggested',
                        message=f'Playbook "{pb.name}" matches this incident; '
                                f'awaiting approval to run.',
                    )
        except Exception:
            logger.exception('Playbook handling failed for incident %s', incident.pk)
    else:
        if not incident.alerts.filter(pk=alert.pk).exists():
            incident.alerts.add(alert)
            incident.add_event(
                kind='alert_added',
                message=f'Alert {alert.pk} correlated: {alert.title[:200]}',
                alert=alert,
            )
    return incident


class SecurityDigestSubscription(models.Model):
    """Phase 9.4: one customer contact's opt-in to the weekly digest of
    unresolved security alerts.

    Opt-in only (`is_subscribed` defaults to False). A portal user manages
    their own row from portal preferences; staff can add a customer contact
    and switch them on or off; every digest carries a signed unsubscribe
    link that works without signing in. One row per (customer, address).
    """
    VIA_CHOICES = [
        ('staff', 'Staff'),
        ('portal', 'Customer portal preferences'),
        ('unsubscribe_link', 'Unsubscribe link'),
    ]

    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='security_digest_subscriptions',
        help_text='The customer whose alerts this contact receives.')
    email = models.EmailField()
    user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='security_digest_subscriptions',
        help_text='Portal user this address belongs to, when there is one.')
    contact = models.ForeignKey(
        'assets.Contact', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='security_digest_subscriptions')
    is_subscribed = models.BooleanField(default=False)
    subscribed_at = models.DateTimeField(null=True, blank=True)
    unsubscribed_at = models.DateTimeField(null=True, blank=True)
    changed_via = models.CharField(max_length=20, choices=VIA_CHOICES, blank=True)
    changed_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+')
    last_sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'security_digest_subscriptions'
        ordering = ['organization', 'email']
        constraints = [
            models.UniqueConstraint(fields=['organization', 'email'],
                                    name='uniq_security_digest_org_email'),
        ]

    def __str__(self):
        return f'{self.email} @ {self.organization_id} ({"on" if self.is_subscribed else "off"})'

    def set_subscribed(self, on, *, via, by=None):
        from django.utils import timezone
        now = timezone.now()
        self.is_subscribed = bool(on)
        if on:
            self.subscribed_at = now
        else:
            self.unsubscribed_at = now
        self.changed_via = via
        self.changed_by = by if (by is not None and getattr(by, 'is_authenticated', False)) else None
        self.save()


class SecurityDigestCustomerSetting(models.Model):
    """Per-customer options for the weekly digest.

    `send_all_clear` (off by default): when the customer has no unresolved
    alerts, opted-in contacts get a short "nothing unresolved" note instead
    of no e-mail at all, so silence is never ambiguous. A customer without a
    row behaves exactly as before: no alerts, no e-mail.
    """
    organization = models.OneToOneField(
        'core.Organization', on_delete=models.CASCADE,
        related_name='security_digest_setting')
    send_all_clear = models.BooleanField(
        default=False,
        help_text='Send opted-in contacts a short weekly "no unresolved alerts" '
                  'e-mail when there is nothing to report.')
    updated_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'security_digest_customer_settings'

    def __str__(self):
        return f'digest settings for {self.organization_id} (all clear {"on" if self.send_all_clear else "off"})'

    @classmethod
    def all_clear_enabled(cls, org):
        return cls.objects.filter(organization=org, send_all_clear=True).exists()
