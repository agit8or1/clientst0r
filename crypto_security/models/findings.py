"""Findings, their history, the business facts behind them and exceptions (158).

A finding is one reason for work at one customer: a policy rule (or a gap in
the evidence) for one algorithm and purpose. The records it affects stay
separate rows, so one shared cause gives one piece of work and every asset
keeps its own history.
"""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from core.models import Organization
from core.utils import OrganizationManager

from .. import vocab
from ..engine import risk
from .inventory import CryptoRecord


class ScoringConfig(models.Model):
    """The business weights. Rows are never changed: a new version replaces the old one."""
    version = models.PositiveIntegerField(unique=True)
    weights = models.JSONField(default=dict)
    note = models.CharField(max_length=300, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'crypto_security_scoring'
        ordering = ['-version']

    @classmethod
    def current(cls):
        """(version, weights); version 0 is the built-in set."""
        row = cls.objects.first()
        return (row.version, row.weights) if row else (0, dict(risk.DEFAULT_WEIGHTS))


class BusinessContext(models.Model):
    """What a technician or the customer states about an asset, or about
    everything else at the customer (no asset). Missing facts stay unknown."""
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='+')
    asset = models.ForeignKey('assets.Asset', on_delete=models.CASCADE, null=True, blank=True, related_name='+')
    asset_key = models.PositiveBigIntegerField(default=0, editable=False)      # 0 = the customer's default
    exposure = models.CharField(max_length=12, choices=risk.EXPOSURES, default='unknown')
    criticality = models.CharField(max_length=12, choices=risk.CRITICALITIES, default='unknown')
    data_class = models.CharField(max_length=20, choices=vocab.DATA_CLASSES, blank=True)
    lifetime = models.CharField(max_length=12, choices=risk.LIFETIMES, default='unknown')
    trust = models.BooleanField(default=False)
    no_fix = models.BooleanField(default=False)
    business_owner = models.CharField(max_length=200, blank=True)
    storage_location = models.CharField(max_length=200, blank=True)
    backup_retention = models.CharField(max_length=100, blank=True)
    note = models.TextField(blank=True, max_length=2000)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+',
                                   editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'crypto_security_context'
        constraints = [models.UniqueConstraint(fields=['organization', 'asset_key'], name='crypto_context_unique')]

    def clean(self):
        if self.asset_id and self.asset.organization_id != self.organization_id:
            raise ValidationError({'asset': 'This asset belongs to another customer.'})

    def save(self, *args, **kwargs):
        self.asset_key = self.asset_id or 0
        super().save(*args, **kwargs)


class Finding(models.Model):
    STATUSES = (
        ('new', 'New'), ('under_review', 'Under review'), ('confirmed', 'Confirmed'),
        ('needs_information', 'Needs more information'), ('awaiting_vendor', 'Awaiting vendor'),
        ('awaiting_customer', 'Awaiting customer'), ('awaiting_quote', 'Awaiting quotation'),
        ('approved', 'Approved'), ('scheduled', 'Scheduled'), ('in_progress', 'In progress'),
        ('mitigated', 'Mitigated'), ('pending_verification', 'Pending verification'), ('resolved', 'Resolved'),
        ('reopened', 'Reopened'), ('false_positive', 'False positive'), ('accepted_risk', 'Accepted risk'),
        ('deferred', 'Deferred'), ('not_applicable', 'Not applicable'),
    )
    CLOSED = frozenset({'resolved', 'false_positive', 'not_applicable'})
    # Set only by evidence (resolved, reopened) or by an approved exception (accepted_risk).
    NOT_BY_HAND = frozenset({'new', 'resolved', 'reopened', 'accepted_risk'})

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='+')
    number = models.PositiveIntegerField(editable=False)
    group_key = models.CharField(max_length=64, editable=False)
    profile_key = models.CharField(max_length=60)
    profile_version = models.CharField(max_length=40)
    rule_id = models.CharField(max_length=80, blank=True)
    reason = models.CharField(max_length=40, blank=True)
    algorithm_key = models.CharField(max_length=40, blank=True)
    algorithm_name = models.CharField(max_length=200)
    purpose = models.CharField(max_length=20, choices=vocab.PURPOSES)
    title = models.CharField(max_length=300)
    level = models.CharField(max_length=15, choices=risk.CLASSES, default='unknown')
    points = models.PositiveSmallIntegerField(default=0)
    scoring_version = models.PositiveIntegerField(default=0)
    explanation = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=24, choices=STATUSES, default='new')
    deadline = models.DateField(null=True, blank=True)
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='+')
    first_seen_at = models.DateTimeField()
    last_seen_at = models.DateTimeField()
    resolved_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'crypto_security_finding'
        ordering = ['-points', 'number']
        constraints = [models.UniqueConstraint(fields=['organization', 'group_key'], name='crypto_finding_group'),
                       models.UniqueConstraint(fields=['organization', 'number'], name='crypto_finding_number')]
        indexes = [models.Index(fields=['organization', 'status', 'level'], name='crypto_finding_state')]

    def __str__(self):
        return f'CS-{self.number}: {self.title}'

    @property
    def is_open(self):
        return self.status not in self.CLOSED


class FindingImpact(models.Model):
    """One record affected by a finding. `cleared_at` is set by evidence only."""
    finding = models.ForeignKey(Finding, on_delete=models.CASCADE, related_name='impacts')
    record = models.ForeignKey(CryptoRecord, on_delete=models.CASCADE, related_name='+')
    outcome = models.CharField(max_length=15)
    level = models.CharField(max_length=15, choices=risk.CLASSES)
    points = models.PositiveSmallIntegerField(default=0)
    first_seen_at = models.DateTimeField()
    cleared_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'crypto_security_finding_impact'
        ordering = ['-points', 'pk']
        constraints = [models.UniqueConstraint(fields=['finding', 'record'], name='crypto_impact_unique')]


class FindingEvent(models.Model):
    """What happened to a finding. Rows are only added."""
    finding = models.ForeignKey(Finding, on_delete=models.CASCADE, related_name='events')
    kind = models.CharField(max_length=20)
    before = models.CharField(max_length=60, blank=True)
    after = models.CharField(max_length=60, blank=True)
    note = models.CharField(max_length=1000, blank=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='+')
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'crypto_security_finding_event'
        ordering = ['-at', '-pk']


class CryptoException(models.Model):
    """An approved delay with an end date. The finding stays, its class stays
    visible, and it goes back to review when the exception ends."""
    PENDING, APPROVED, REJECTED, REVOKED, EXPIRED = 'pending', 'approved', 'rejected', 'revoked', 'expired'
    STATUSES = ((PENDING, 'Waiting for approval'), (APPROVED, 'Approved'), (REJECTED, 'Rejected'),
                (REVOKED, 'Revoked'), (EXPIRED, 'Expired'))

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='+')
    finding = models.ForeignKey(Finding, on_delete=models.CASCADE, related_name='exceptions')
    status = models.CharField(max_length=12, choices=STATUSES, default=PENDING)
    justification = models.TextField(max_length=4000)
    risk_description = models.TextField(max_length=4000)
    compensating_controls = models.TextField(blank=True, max_length=4000)
    business_impact = models.TextField(blank=True, max_length=4000)
    responsible_owner = models.CharField(max_length=200)
    document_ref = models.CharField(max_length=200, blank=True)
    effective_from = models.DateField()
    expires_on = models.DateField()
    review_on = models.DateField(null=True, blank=True)
    target_date = models.DateField(null=True, blank=True)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    reminded_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'crypto_security_exception'
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['status', 'expires_on'], name='crypto_exception_end')]

    def __str__(self):
        return f'CS-{self.finding.number} exception until {self.expires_on}'

    def clean(self):
        from .config import CryptoSecuritySettings
        if not self.effective_from or not self.expires_on:
            return
        days = (self.expires_on - self.effective_from).days
        limit = CryptoSecuritySettings.get().max_exception_days
        if days <= 0:
            raise ValidationError({'expires_on': 'The end must be after the start.'})
        if days > limit:
            raise ValidationError({'expires_on': f'An exception may last at most {limit} days.'})
