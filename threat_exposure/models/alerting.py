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

    class Meta:
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['dedup_key', '-created_at'], name='te_iaevent_dedup'),
                   models.Index(fields=['state', '-created_at'], name='te_iaevent_state'),
                   models.Index(fields=['organization', '-created_at'], name='te_iaevent_org')]

    def __str__(self):
        return self.dedup_key
