"""Approval decisions, time-limited access grants and checkouts (roadmap 151.12,
ARCHITECTURE §9).

* ``VaultApprovalDecision`` — one row per approver and reveal request; a
  request becomes approved when the number of distinct approve decisions by
  users other than the requester reaches ``VaultRevealRequest.approvals_required``
  (two-person approval). Unique per (request, approver): the same person can
  never count twice.
* ``VaultAccessGrant`` — a time-boxed standing approval for one user on one
  credential: inside its window it satisfies the credential's approval
  requirement on the listed channels. It never widens who may reach the
  credential (the customer permission still decides) and it is refused for
  policies that need two-person or single-use authorisation.
* ``VaultCheckout`` — one user holds a credential exclusively until it is
  checked in or due; others cannot disclose it meanwhile; ``rotate_on_checkin``
  queues a rotation task when it comes back.

Rows are never deleted by these features: expiry and revocation set
``revoked_at`` / ``checked_in_at`` and a reason. No secret value is stored.
"""
from __future__ import annotations

from django.conf import settings as django_settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from core.models import Organization

USER_MODEL = django_settings.AUTH_USER_MODEL

DECISION_CHOICES = [('approve', 'Approve'), ('deny', 'Deny')]


class VaultApprovalDecision(models.Model):
    request = models.ForeignKey('vault.VaultRevealRequest', on_delete=models.CASCADE, related_name='decisions')
    approver = models.ForeignKey(USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    approver_username = models.CharField(max_length=150, blank=True)
    decision = models.CharField(max_length=10, choices=DECISION_CHOICES)
    notes = models.TextField(blank=True)
    self_approval = models.BooleanField(
        default=False, help_text='Single-administrator fallback: the requester approved after the delay.')
    decided_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = 'vault_approval_decision'
        ordering = ['decided_at', 'id']
        constraints = [
            models.UniqueConstraint(fields=['request', 'approver'], name='vault_approval_one_per_approver'),
        ]

    def __str__(self):
        return f'{self.approver_username} {self.decision} request {self.request_id}'


REVOKE_REASONS = [
    ('expired', 'Expired'),
    ('revoked', 'Revoked'),
    ('offboarded', 'Offboarding'),
    ('access_review', 'Access review'),
    ('lockdown', 'Lockdown'),
]


class VaultAccessGrant(models.Model):
    password = models.ForeignKey('vault.Password', on_delete=models.CASCADE, related_name='access_grants')
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='+')
    user = models.ForeignKey(USER_MODEL, on_delete=models.CASCADE, related_name='vault_access_grants')
    granted_by = models.ForeignKey(USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    starts = models.DateTimeField(default=timezone.now)
    ends = models.DateTimeField()
    channels = models.JSONField(default=list, help_text='Channels the grant covers (web, mobile, extension, api).')
    reason = models.TextField()
    ticket = models.ForeignKey('psa.Ticket', on_delete=models.SET_NULL, null=True, blank=True,
                               db_constraint=False, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    revoke_reason = models.CharField(max_length=20, choices=REVOKE_REASONS, blank=True)

    class Meta:
        db_table = 'vault_access_grant'
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(fields=['password', 'user', 'revoked_at'], name='vault_grant_lookup'),
            models.Index(fields=['revoked_at', 'ends'], name='vault_grant_sweep'),
        ]

    def __str__(self):
        return f'Grant {self.pk}: user {self.user_id} on {self.password_id} until {self.ends:%Y-%m-%d %H:%M}'

    def is_active(self, now=None) -> bool:
        now = now or timezone.now()
        return self.revoked_at is None and self.starts <= now < self.ends


class VaultCheckout(models.Model):
    password = models.ForeignKey('vault.Password', on_delete=models.CASCADE, related_name='checkouts')
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='+')
    user = models.ForeignKey(USER_MODEL, on_delete=models.CASCADE, related_name='vault_checkouts')
    reason = models.TextField()
    channels = models.JSONField(default=list)
    approval = models.ForeignKey('vault.VaultRevealRequest', on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='+')
    checked_out_at = models.DateTimeField(default=timezone.now)
    due_at = models.DateTimeField()
    rotate_on_checkin = models.BooleanField(default=True)
    checked_in_at = models.DateTimeField(null=True, blank=True)
    checked_in_by = models.ForeignKey(USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                      related_name='+')
    close_reason = models.CharField(max_length=20, choices=[('checked_in', 'Checked in')] + REVOKE_REASONS,
                                    blank=True)

    class Meta:
        db_table = 'vault_checkout'
        ordering = ['-checked_out_at', '-id']
        constraints = [
            # One holder at a time: the database decides between concurrent checkouts.
            models.UniqueConstraint(fields=['password'], condition=Q(checked_in_at__isnull=True),
                                    name='vault_checkout_one_open'),
        ]
        indexes = [models.Index(fields=['checked_in_at', 'due_at'], name='vault_checkout_sweep')]

    def __str__(self):
        return f'Checkout {self.pk}: {self.password_id} by user {self.user_id}'

    def is_active(self, now=None) -> bool:
        now = now or timezone.now()
        return self.checked_in_at is None and now < self.due_at
