"""
Suspicious vault access detection settings (roadmap 151.13, WP-09).

  VaultDetectionRule      one row per rule (vault.detection.RULES holds what
                          each rule measures and does); thresholds, windows,
                          severity and monitor / enforce mode are editable on
                          Vault -> Security incidents -> Detection.
  VaultDetectionSettings  one row: business hours for the after-hours rule and
                          the customer that tickets for install-wide incidents
                          are filed under.
  VaultKnownDevice        (user, one-way device id) pairs already seen
                          disclosing, for the unrecognised-device rule.

Nothing here stores a secret or anything derived from one: device ids are the
one-way hashes audit.vault_fields.device_id() already writes to the audit log.
"""
from __future__ import annotations

import datetime

from django.conf import settings as django_settings
from django.db import IntegrityError, models, transaction
from django.utils import timezone

USER_MODEL = django_settings.AUTH_USER_MODEL

MODE_MONITOR = 'monitor'
MODE_ENFORCE = 'enforce'
MODE_CHOICES = [
    (MODE_MONITOR, 'Monitor (record and notify only)'),
    (MODE_ENFORCE, 'Enforce (suspend / throttle)'),
]
SEVERITY_CHOICES = [
    ('low', 'Low'),
    ('medium', 'Medium'),
    ('high', 'High'),
    ('critical', 'Critical'),
]


def _default_days():
    return [0, 1, 2, 3, 4]


class VaultDetectionRule(models.Model):
    """A detection rule's settings. Rows are seeded by migration 0029 in
    monitor mode, so an existing install suspends nobody until an
    administrator switches a rule to enforce."""
    key = models.CharField(max_length=48, unique=True)
    enabled = models.BooleanField(default=True)
    mode = models.CharField(max_length=10, choices=MODE_CHOICES, default=MODE_MONITOR)
    threshold = models.PositiveIntegerField(default=1)
    window_seconds = models.PositiveIntegerField(default=300)
    suspend_seconds = models.PositiveIntegerField(default=900)
    severity = models.CharField(max_length=10, choices=SEVERITY_CHOICES, default='medium')
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')

    class Meta:
        db_table = 'vault_detection_rule'
        ordering = ['key']

    def __str__(self):
        return f'{self.key} ({self.mode})'


class VaultDetectionSettings(models.Model):
    """Install-wide detection settings (one row, pk=1)."""
    HOURS_CALENDAR = 'calendar'
    HOURS_FIXED = 'fixed'
    HOURS_CHOICES = [
        (HOURS_CALENDAR, "The customer's SLA calendar (else the fixed hours below)"),
        (HOURS_FIXED, 'The fixed hours below'),
    ]

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    business_hours_source = models.CharField(max_length=10, choices=HOURS_CHOICES, default=HOURS_CALENDAR)
    business_start = models.TimeField(default=datetime.time(8, 0))
    business_end = models.TimeField(default=datetime.time(18, 0))
    business_days = models.JSONField(default=_default_days, blank=True,
                                     help_text='Working weekdays, 0 = Monday ... 6 = Sunday.')
    ticket_organization = models.ForeignKey(
        'core.Organization', on_delete=models.SET_NULL, null=True, blank=True, db_constraint=False,
        related_name='+',
        help_text='Customer (normally your own company) that tickets for install-wide incidents are '
                  'filed under. None = install-wide incidents open no ticket.')
    last_digest_at = models.DateTimeField(
        null=True, blank=True,
        help_text='When the last digest of repeat occurrences was sent (at most one every 15 minutes).')
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')

    class Meta:
        db_table = 'vault_detection_settings'
        verbose_name = 'Vault detection settings'
        verbose_name_plural = 'Vault detection settings'

    def __str__(self):
        return 'Vault detection settings'

    @classmethod
    def get_solo(cls, using=None):
        manager = cls.objects.db_manager(using)
        row = manager.filter(pk=1).first()
        if row is not None:
            return row
        try:
            with transaction.atomic(using=manager.db):
                return manager.create(pk=1)
        except IntegrityError:
            return manager.get(pk=1)


class VaultKnownDevice(models.Model):
    """A device (one-way id) a user has disclosed vault secrets from."""
    user_id = models.BigIntegerField()
    device_id = models.CharField(max_length=64)
    first_seen = models.DateTimeField(default=timezone.now)
    last_seen = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = 'vault_known_device'
        constraints = [
            models.UniqueConstraint(fields=['user_id', 'device_id'], name='vault_known_device_uniq'),
        ]

    def __str__(self):
        return f'user {self.user_id} device {self.device_id[:8]}'
