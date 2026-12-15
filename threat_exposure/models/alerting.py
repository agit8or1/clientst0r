"""Intelligence alert rules and events (Phase 119; tables by 119.2,
behaviour by 119.17, spec section 17).

Delivery reuses the existing layers (events.OperationalEvent, the bell,
accounts.digests, core.webhook_sender, incoming-webhook channels through the
safe client); maintenance windows are psa routing's AlertMaintenanceWindow.
A rule with no customer applies to every customer; recipients only ever learn
about customers they may see (aggregate rule, PROGRAM section 6).
"""
from django.conf import settings
from django.db import models

from vault.secret_fields import EncryptedTextField

ALERT_EVENT_STATES = (('pending', 'Pending'), ('held', 'Held (quiet hours / digest)'), ('sent', 'Sent'),
                      ('suppressed', 'Suppressed (cooldown / maintenance)'), ('failed', 'Failed'),
                      ('acknowledged', 'Acknowledged'))
ALERT_SEVERITIES = (('emergency', 'Emergency'), ('critical', 'Critical'), ('high', 'High'),
                    ('medium', 'Medium'), ('low', 'Low'))


class IntelAlertRule(models.Model):
    name = models.CharField(max_length=160)
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='+', help_text='Empty = every customer.')
    condition_key = models.CharField(max_length=60, help_text='A condition from the fixed list (119.17).')
    parameters = models.JSONField(default=dict, blank=True)
    min_severity = models.CharField(max_length=10, choices=ALERT_SEVERITIES, default='high')
    channels = models.JSONField(default=list, blank=True, help_text='Channel keys (bell, email, webhook, ...).')
    recipients = models.JSONField(default=list, blank=True, help_text='User ids, team ids or "on_call".')
    cooldown_minutes = models.PositiveIntegerField(default=240)
    quiet_hours_start = models.TimeField(null=True, blank=True)
    quiet_hours_end = models.TimeField(null=True, blank=True)
    maintenance_window = models.ForeignKey('ticket_routing.AlertMaintenanceWindow', on_delete=models.SET_NULL,
                                           null=True, blank=True, related_name='+')
    emergency_override = models.BooleanField(
        default=False, help_text='Emergencies bypass quiet hours (needs Emergency notifications).')
    enabled = models.BooleanField(default=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    # 119.17: escalation and alert-storm guard.
    escalate_after_minutes = models.PositiveIntegerField(
        null=True, blank=True, help_text='Escalate an unacknowledged alert after this many minutes (empty = never).')
    escalate_to = models.JSONField(default=list, blank=True,
                                   help_text='Escalation recipients: user ids or "on_call".')
    max_alerts_per_run = models.PositiveIntegerField(
        default=25, help_text='At most this many new alerts per run; the rest are summarized in one alert.')

    class Meta:
        ordering = ['name']
        indexes = [models.Index(fields=['enabled', 'condition_key'], name='te_iarule_enabled')]

    def __str__(self):
        return self.name


class IntelAlertEvent(models.Model):
    rule = models.ForeignKey(IntelAlertRule, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name='events')
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='+', help_text='Empty = a public threat with no customer.')
    threat = models.ForeignKey('threat_exposure.Threat', on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='+')
    match = models.ForeignKey('threat_exposure.AdvisoryMatch', on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='+')
    dedup_key = models.CharField(max_length=200)
    severity = models.CharField(max_length=10, choices=ALERT_SEVERITIES, default='high')
    is_emergency = models.BooleanField(default=False)
    state = models.CharField(max_length=12, choices=ALERT_EVENT_STATES, default='pending')
    channels_attempted = models.JSONField(default=list, blank=True)
    delivery_log = models.JSONField(default=list, blank=True)
    operational_event = models.ForeignKey('events.OperationalEvent', on_delete=models.SET_NULL, null=True,
                                          blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    acknowledged_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                        blank=True, related_name='+')
    # 119.17: what the alert says, repeat count, escalation.
    title = models.CharField(max_length=300, blank=True)
    detail = models.TextField(blank=True, help_text='Only this customer\'s facts (or counts for an MSP-wide alert).')
    occurrences = models.PositiveIntegerField(default=1)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    escalation_level = models.PositiveSmallIntegerField(default=0)
    escalated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['dedup_key', '-created_at'], name='te_iaevent_dedup'),
                   models.Index(fields=['state', '-created_at'], name='te_iaevent_state'),
                   models.Index(fields=['organization', '-created_at'], name='te_iaevent_org')]

    def __str__(self):
        return self.dedup_key


CHANNEL_KINDS = (('teams', 'Microsoft Teams (incoming webhook)'), ('slack', 'Slack (incoming webhook)'),
                 ('webhook', 'Signed JSON webhook'))


class IntelAlertChannel(models.Model):
    """119.17: an outbound chat or webhook destination for intelligence
    alerts (MSP-internal; never a customer address). The URL is a secret
    (incoming-webhook URLs carry their token) and is stored encrypted, never
    shown again and never logged; delivery goes through the guarded client
    (core.safe_http) with a timeout, off the page-render path."""
    name = models.CharField(max_length=120, unique=True)
    kind = models.CharField(max_length=10, choices=CHANNEL_KINDS)
    url = EncryptedTextField(help_text='Incoming-webhook URL (stored encrypted).')
    signing_secret = EncryptedTextField(blank=True, default='',
                                        help_text='Signed JSON webhook only: HMAC-SHA256 key (stored encrypted).')
    enabled = models.BooleanField(default=True)
    last_success_at = models.DateTimeField(null=True, blank=True)
    last_failure_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=300, blank=True, help_text='Redacted; never the URL.')
    consecutive_failures = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name

    @property
    def key(self):
        return f'channel:{self.pk}'


class IntelAlertSuppression(models.Model):
    """119.17: a suppression rule. While active (not expired, not ended by
    hand) a new alert that matches every set criterion (rule, condition,
    customer, threat; an empty criterion matches anything) is recorded as
    suppressed instead of being delivered. A reason and an end date are
    required, so nothing is silenced forever; creating and ending one is
    audited."""
    name = models.CharField(max_length=160)
    rule = models.ForeignKey(IntelAlertRule, on_delete=models.CASCADE, null=True, blank=True, related_name='+',
                             help_text='Empty = every rule.')
    condition_key = models.CharField(max_length=60, blank=True, help_text='Empty = every condition.')
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='+', help_text='Empty = every customer.')
    threat = models.ForeignKey('threat_exposure.Threat', on_delete=models.CASCADE, null=True, blank=True,
                               related_name='+', help_text='Empty = every threat.')
    reason = models.TextField()
    expires_at = models.DateTimeField(help_text='The suppression ends at this time.')
    ended_at = models.DateTimeField(null=True, blank=True)
    ended_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='+')
    suppressed_count = models.PositiveIntegerField(default=0)
    last_suppressed_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['ended_at', 'expires_at'], name='te_iasupp_active')]

    def __str__(self):
        return self.name

    def is_active(self, now):
        return self.ended_at is None and self.expires_at > now

    def matches(self, rule, cand):
        return ((self.rule_id is None or self.rule_id == rule.pk)
                and (not self.condition_key or self.condition_key == rule.condition_key)
                and (self.organization_id is None or self.organization_id == cand.get('org_id'))
                and (self.threat_id is None or self.threat_id == cand.get('threat_id')))
