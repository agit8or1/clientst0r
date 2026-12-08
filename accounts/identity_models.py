"""Identity lifecycle records (roadmap Phase 111).

* BreakGlassUse - one row per use of a break-glass account (111.4);
* OffboardingRecord - what one-action offboarding did (111.3);
* CredentialRotationTask - a shared vault entry queued for rotation (111.3);
* AccessReviewSchedule / AccessReview / AccessReviewItem - periodic access
  reviews with attestation per customer (111.2).

Nothing here is ever deleted by these features: offboarding deactivates and
revokes, reviews record decisions, and break-glass uses stay as evidence.
"""
from django.contrib.auth.models import User
from django.db import models
from django.db.models import Q


class BreakGlassUse(models.Model):
    CHANNEL_CHOICES = [
        ('web', 'Web sign-in'),
        ('mobile', 'Mobile app sign-in'),
        ('extension', 'Browser extension token'),
        ('api', 'API key'),
    ]
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='break_glass_uses')
    username = models.CharField(max_length=150)
    channel = models.CharField(max_length=20, choices=CHANNEL_CHOICES, default='web')
    occurred_at = models.DateTimeField(auto_now_add=True, db_index=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=255, blank=True)
    emailed_at = models.DateTimeField(null=True, blank=True)
    email_attempts = models.PositiveSmallIntegerField(default=0)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    acknowledged_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    acknowledgement_note = models.CharField(max_length=500, blank=True)

    class Meta:
        ordering = ['-occurred_at', '-id']

    def __str__(self):
        return f'{self.username} {self.channel} {self.occurred_at:%Y-%m-%d %H:%M}'


class OffboardingRecord(models.Model):
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='offboarding_records')
    username = models.CharField(max_length=150)
    performed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    performed_at = models.DateTimeField(auto_now_add=True)
    reason = models.CharField(max_length=500, blank=True)
    reassigned_to = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    summary = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ['-performed_at', '-id']

    def __str__(self):
        return f'Offboarding of {self.username} ({self.performed_at:%Y-%m-%d})'


class CredentialRotationTask(models.Model):
    STATUS_OPEN, STATUS_ROTATED, STATUS_DISMISSED = 'open', 'rotated', 'dismissed'
    STATUS_CHOICES = [(STATUS_OPEN, 'Open'), (STATUS_ROTATED, 'Rotated'), (STATUS_DISMISSED, 'Dismissed')]

    password = models.ForeignKey('vault.Password', on_delete=models.CASCADE, related_name='rotation_tasks')
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+')
    reason = models.CharField(max_length=255)
    former_user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    offboarding = models.ForeignKey(OffboardingRecord, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='rotation_tasks')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_OPEN, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    note = models.CharField(max_length=500, blank=True)

    class Meta:
        ordering = ['status', '-created_at']
        constraints = [
            models.UniqueConstraint(fields=['password'], condition=Q(status='open'),
                                    name='accounts_rotation_one_open_per_password'),
        ]

    def __str__(self):
        return f'Rotate {self.password_id} ({self.status})'


class AccessReviewSchedule(models.Model):
    organization = models.OneToOneField('core.Organization', on_delete=models.CASCADE,
                                        related_name='access_review_schedule')
    enabled = models.BooleanField(default=True)
    interval_days = models.PositiveIntegerField(default=90)
    due_days = models.PositiveIntegerField(default=14)
    reviewer = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                 help_text='Receives the review reminders (else every superuser).')
    next_review_at = models.DateTimeField(null=True, blank=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'Access reviews for {self.organization_id} every {self.interval_days} days'


class AccessReview(models.Model):
    STATUS_OPEN, STATUS_COMPLETED, STATUS_CANCELLED = 'open', 'completed', 'cancelled'
    STATUS_CHOICES = [(STATUS_OPEN, 'Open'), (STATUS_COMPLETED, 'Completed'), (STATUS_CANCELLED, 'Cancelled')]

    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='access_reviews')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_OPEN, db_index=True)
    opened_at = models.DateTimeField(auto_now_add=True)
    opened_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    due_at = models.DateTimeField()
    reminder_sent_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    completed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    attestation = models.TextField(blank=True)
    kept_count = models.PositiveIntegerField(default=0)
    revoked_count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['-opened_at', '-id']
        constraints = [
            models.UniqueConstraint(fields=['organization'], condition=Q(status='open'),
                                    name='accounts_access_review_one_open_per_org'),
        ]

    def __str__(self):
        return f'Access review {self.pk} ({self.organization_id}, {self.status})'


class AccessReviewItem(models.Model):
    KIND_CHOICES = [
        ('membership', 'Membership'),
        ('group', 'Access group'),
        ('scope', 'Selected-customer scope'),
        ('assignment', 'Technician access assignment'),
        ('global', 'Global role (every customer)'),
        ('superuser', 'Superuser'),
    ]
    DECISION_CHOICES = [('pending', 'Pending'), ('keep', 'Keep'), ('revoke', 'Revoke')]

    review = models.ForeignKey(AccessReview, on_delete=models.CASCADE, related_name='items')
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    username = models.CharField(max_length=150)
    is_customer_user = models.BooleanField(default=False)
    access_label = models.CharField(max_length=255)
    membership = models.ForeignKey('accounts.Membership', on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    group = models.ForeignKey('tech_access.TechnicianGroup', on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='+')
    assignment = models.ForeignKey('tech_access.AccessAssignment', on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name='+')
    revoke_blocker = models.CharField(max_length=255, blank=True,
                                      help_text='Why this entry can not be revoked from the review.')
    decision = models.CharField(max_length=10, choices=DECISION_CHOICES, default='pending')
    decided_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    note = models.CharField(max_length=500, blank=True)
    revoke_applied = models.BooleanField(default=False)
    revoke_detail = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ['is_customer_user', 'username', 'kind', 'id']

    def __str__(self):
        return f'{self.username}: {self.access_label} ({self.decision})'
