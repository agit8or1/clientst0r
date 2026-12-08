"""116.25 sync provenance and reconciliation; 116.30 customer intelligence.

* FieldProvenance — one row per (record, field, source): which integration
  reported a value for a field of a documented record, what it reported, what
  it last wrote, and when it last reported it. A row in status ``conflict``
  is an entry of the customer's reconciliation queue: the source reports a
  value that differs from the documented one and nothing was applied. A
  person accepts it (the discovered value is written) or keeps the
  documented value (once, or always). Both decisions mark the field as
  verified, so later changes from the source are proposed, never applied.
  ``field_name`` ``__record__`` ties a whole record to the external object it
  was created from or matched to (a UniFi network, an M365 tenant).
* IntelligenceSetting — the install-wide switch of 116.30 (OPTIONAL AI), off
  by default and effective only while ``psa_ai_enabled`` is on.
* IntelligenceRun — one OPTIONAL AI answer, kept as a suggestion for review.
"""
from django.conf import settings
from django.db import models

RECORD_FIELD = '__record__'
LOCATION_FIELD = '__location__'


class FieldProvenance(models.Model):
    STATUS_SYNCED = 'synced'
    STATUS_CONFLICT = 'conflict'
    STATUS_REJECTED = 'rejected'
    STATUS_OVERRIDE = 'override'
    STATUS_CHOICES = [
        (STATUS_SYNCED, 'In sync'),
        (STATUS_CONFLICT, 'Needs review'),
        (STATUS_REJECTED, 'Documented value kept'),
        (STATUS_OVERRIDE, 'Documented value kept always'),
    ]

    SOURCE_RMM = 'rmm'
    SOURCE_M365 = 'm365'
    SOURCE_UNIFI = 'unifi'
    SOURCE_CHOICES = [
        (SOURCE_RMM, 'RMM'),
        (SOURCE_M365, 'Microsoft 365'),
        (SOURCE_UNIFI, 'UniFi network controller'),
    ]

    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE,
                                     related_name='c360_field_provenance')
    target_key = models.CharField(max_length=100, help_text='"app_label.model_name" of the record')
    target_id = models.PositiveBigIntegerField()
    target_label = models.CharField(max_length=255, blank=True)
    field_name = models.CharField(max_length=64)
    field_label = models.CharField(max_length=120, blank=True)
    source_kind = models.CharField(max_length=20, choices=SOURCE_CHOICES)
    source_ref = models.CharField(max_length=255, help_text='Stable key of the external object')
    source_label = models.CharField(max_length=255, blank=True)
    discovered_value = models.TextField(blank=True, help_text='What the source reported at its last sync')
    discovered_display = models.CharField(max_length=500, blank=True)
    applied_value = models.TextField(blank=True, help_text='What this source last wrote (or found equal)')
    documented_value = models.TextField(blank=True, help_text='The documented value when the conflict was raised')
    documented_display = models.CharField(max_length=500, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_SYNCED)
    first_seen_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(help_text='Last sync that reported this field')
    changed_at = models.DateTimeField(null=True, blank=True, help_text='When the source last changed the record')
    verified_at = models.DateTimeField(null=True, blank=True)
    verified_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    decision_note = models.CharField(max_length=500, blank=True)

    class Meta:
        db_table = 'c360_field_provenance'
        ordering = ['target_key', 'target_id', 'field_name']
        constraints = [
            models.UniqueConstraint(fields=['target_key', 'target_id', 'field_name', 'source_ref'],
                                    name='c360_provenance_unique'),
        ]
        indexes = [
            models.Index(fields=['organization', 'status']),
            models.Index(fields=['target_key', 'target_id']),
            models.Index(fields=['source_ref', 'field_name']),
        ]

    def __str__(self):
        return f'{self.target_label or self.target_key}#{self.target_id}.{self.field_name} ← {self.source_label}'

    @property
    def is_conflict(self):
        return self.status == self.STATUS_CONFLICT

    @property
    def tone(self):
        return {self.STATUS_SYNCED: 'done', self.STATUS_CONFLICT: 'warn',
                self.STATUS_OVERRIDE: 'neutral', self.STATUS_REJECTED: 'neutral'}.get(self.status, 'neutral')


class IntelligenceSetting(models.Model):
    """Singleton (pk=1): the Customer intelligence switch."""
    enabled = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')

    class Meta:
        db_table = 'c360_intelligence_setting'

    @classmethod
    def get(cls):
        obj = cls.objects.filter(pk=1).first()
        return obj if obj is not None else cls(pk=1, enabled=False)


class IntelligenceRun(models.Model):
    KIND_CHOICES = [
        ('summary', 'Environment summary'),
        ('onsite', 'Onsite preparation'),
        ('gaps', 'Missing or conflicting documentation'),
        ('lifecycle', 'Lifecycle and product suggestions'),
        ('qbr', 'QBR preparation'),
        ('tickets', 'Documentation updates from resolved tickets'),
        ('question', 'Question'),
    ]
    STATUS_OK = 'ok'
    STATUS_BLOCKED = 'blocked'
    STATUS_CHOICES = [
        (STATUS_OK, 'Suggestion'),
        (STATUS_BLOCKED, 'Blocked by the output filter'),
    ]
    REVIEW_PENDING = 'pending'
    REVIEW_USEFUL = 'useful'
    REVIEW_DISMISSED = 'dismissed'
    REVIEW_CHOICES = [
        (REVIEW_PENDING, 'Awaiting review'),
        (REVIEW_USEFUL, 'Marked useful'),
        (REVIEW_DISMISSED, 'Dismissed'),
    ]

    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE,
                                     related_name='c360_intelligence_runs')
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    location = models.ForeignKey('locations.Location', on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='+')
    question = models.CharField(max_length=500, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_OK)
    text = models.TextField(blank=True)
    blocked_reason = models.CharField(max_length=255, blank=True)
    model_label = models.CharField(max_length=100, blank=True)
    payload_hash = models.CharField(max_length=64, blank=True)
    sections = models.JSONField(default=list, blank=True, help_text='Data sections that were sent')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    review_status = models.CharField(max_length=20, choices=REVIEW_CHOICES, default=REVIEW_PENDING)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'c360_intelligence_runs'
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['organization', '-created_at'])]

    def __str__(self):
        return f'{self.get_kind_display()} for {self.organization_id} ({self.created_at:%Y-%m-%d})'
