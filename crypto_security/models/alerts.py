"""Alerts and who receives them (158)."""
from django.conf import settings
from django.db import models

from core.models import Organization


class Alert(models.Model):
    """One condition that holds now, or held. The same condition is one row,
    however often it is checked, so nothing is sent twice."""
    URGENT, NOTICE = 'urgent', 'notice'
    SEVERITIES = ((URGENT, 'Urgent'), (NOTICE, 'Notice'))
    OPEN, ACKNOWLEDGED, ENDED = 'open', 'acknowledged', 'ended'
    STATUSES = ((OPEN, 'Open'), (ACKNOWLEDGED, 'Seen'), (ENDED, 'Over'))

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, null=True, blank=True, related_name='+')
    # 0 = the installation; keeps the unique rule working on every database.
    org_key = models.PositiveBigIntegerField(default=0, editable=False)
    code = models.CharField(max_length=30)
    key = models.CharField(max_length=120)
    severity = models.CharField(max_length=10, choices=SEVERITIES)
    text = models.CharField(max_length=400)
    path = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=14, choices=STATUSES, default=OPEN)
    opened_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)
    escalated_at = models.DateTimeField(null=True, blank=True)
    acknowledged_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='+')

    class Meta:
        db_table = 'crypto_security_alert'
        ordering = ['-opened_at', '-pk']
        constraints = [models.UniqueConstraint(fields=['org_key', 'key'], name='crypto_alert_key')]
        indexes = [models.Index(fields=['status', 'opened_at'], name='crypto_alert_state')]

    def __str__(self):
        return self.text

    def save(self, *args, **kwargs):
        self.org_key = self.organization_id or 0
        super().save(*args, **kwargs)


class AlertSubscription(models.Model):
    """A person's own choice. What they receive is limited to what they may see when it is sent."""
    EVERY = (('at_once', 'At once'), ('daily', 'Once a day'), ('weekly', 'Every Monday'))
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+', editable=False)
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, null=True, blank=True, related_name='+')
    org_key = models.PositiveBigIntegerField(default=0, editable=False)
    every = models.CharField('how often', max_length=8, choices=EVERY, default='daily')
    urgent_only = models.BooleanField('only urgent ones', default=False)
    push = models.BooleanField('also as a notification in the browser', default=False)
    # Alerts opened up to here were sent.
    sent_until = models.DateTimeField(editable=False)
    last_sent_on = models.DateField(null=True, blank=True, editable=False)

    class Meta:
        db_table = 'crypto_security_alert_subscription'
        ordering = ['org_key', 'pk']
        constraints = [models.UniqueConstraint(fields=['user', 'org_key'], name='crypto_subscription_unique')]

    def save(self, *args, **kwargs):
        self.org_key = self.organization_id or 0
        super().save(*args, **kwargs)
