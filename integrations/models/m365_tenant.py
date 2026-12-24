"""Microsoft 365 tenant inventory with history (109.1) and administrative
provisioning proposals (109.3).

Inventory rows are read from Microsoft Graph by integrations.m365_tenant.sync
for a customer-owned M365Connection only; every row carries the customer
(organization) it belongs to. A collection whose read failed keeps the rows of
the last good read; the snapshot records which reads were available.

Licences are not duplicated here: subscriptions and per-user assignments stay
in licensing (LicenseSubscription source=m365, LicenseAssignment external_id =
Graph user id). A tenant user carries the SKU ids Graph reported, which link to
those subscriptions by vendor_subscription_id.

Proposals record a ticket-driven onboarding or offboarding plan, its
digest-bound second-person approval (rmm_permissions approvals, action
``identity.administer``) and each step's result with the provider's read-back
confirmation. Nothing is written to a tenant except by an approved proposal's
execution step.
"""
from django.conf import settings
from django.db import models
from django.utils import timezone

from core.models import Organization

from .microsoft365 import M365Connection


class M365TenantSnapshot(models.Model):
    """One inventory read of one tenant: what was available, the counts and the
    security posture used for drift (CA policies, security defaults, Secure
    Score) and service health at that time."""
    STATUS_CHOICES = [('ok', 'Complete'), ('partial', 'Partly available'), ('failed', 'Failed')]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='m365_snapshots')
    connection = models.ForeignKey(M365Connection, on_delete=models.CASCADE, related_name='tenant_snapshots')
    taken_at = models.DateTimeField(default=timezone.now, db_index=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='ok')
    # {section: {'state': 'ok' | 'unavailable' | 'error', 'detail': str, 'read_at': iso}}
    availability = models.JSONField(default=dict, blank=True)
    counts = models.JSONField(default=dict, blank=True)
    # {'ca_policies': [{id, name, state, modified}], 'security_defaults': bool|None,
    #  'secure_score': {current, max, at}}
    security = models.JSONField(default=dict, blank=True)
    # {'issues': [...], 'overviews': [...]} (bounded)
    service_health = models.JSONField(default=dict, blank=True)
    triggered_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='+')

    class Meta:
        db_table = 'm365_tenant_snapshots'
        ordering = ['-taken_at', '-pk']
        indexes = [models.Index(fields=['connection', 'taken_at'], name='m365_snap_conn_at')]

    def __str__(self):
        return f'{self.connection_id} @ {self.taken_at:%Y-%m-%d %H:%M}'

    def section(self, key):
        return (self.availability or {}).get(key) or {}


class M365TenantUser(models.Model):
    """A user or guest of a customer's tenant (Graph /users)."""
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='m365_tenant_users')
    connection = models.ForeignKey(M365Connection, on_delete=models.CASCADE, related_name='tenant_users')
    object_id = models.CharField(max_length=64, help_text='Graph user id (immutable)')
    user_principal_name = models.CharField(max_length=320, db_index=True)
    display_name = models.CharField(max_length=255, blank=True)
    mail = models.CharField(max_length=320, blank=True)
    user_type = models.CharField(max_length=20, blank=True, help_text='Member or Guest, as Graph reports')
    account_enabled = models.BooleanField(null=True, blank=True)
    job_title = models.CharField(max_length=255, blank=True)
    department = models.CharField(max_length=255, blank=True)
    created_in_tenant_at = models.DateTimeField(null=True, blank=True)
    last_sign_in_at = models.DateTimeField(null=True, blank=True)
    sign_in_known = models.BooleanField(
        default=False, help_text='Graph returned signInActivity for this read (needs AuditLog.Read.All and an '
                                 'Entra ID P1 licence); empty last_sign_in_at then means never signed in.')
    assigned_sku_ids = models.JSONField(default=list, blank=True)
    mfa_registered = models.BooleanField(null=True, blank=True, help_text='Empty = not available')
    mfa_methods = models.JSONField(default=list, blank=True)
    is_admin = models.BooleanField(null=True, blank=True)
    first_seen_at = models.DateTimeField(default=timezone.now)
    last_seen_at = models.DateTimeField(default=timezone.now)
    removed_at = models.DateTimeField(null=True, blank=True, help_text='No longer returned by a complete read')

    class Meta:
        db_table = 'm365_tenant_users'
        ordering = ['display_name', 'user_principal_name']
        constraints = [models.UniqueConstraint(fields=['connection', 'object_id'], name='m365_tenant_user_uniq')]
        indexes = [models.Index(fields=['organization', 'removed_at'], name='m365_user_org_removed')]

    def __str__(self):
        return self.user_principal_name or self.object_id

    @property
    def is_guest(self):
        return (self.user_type or '').lower() == 'guest'


class M365TenantGroup(models.Model):
    """A group of a customer's tenant (Graph /groups)."""
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='m365_tenant_groups')
    connection = models.ForeignKey(M365Connection, on_delete=models.CASCADE, related_name='tenant_groups')
    object_id = models.CharField(max_length=64)
    display_name = models.CharField(max_length=255, blank=True)
    mail = models.CharField(max_length=320, blank=True)
    group_types = models.JSONField(default=list, blank=True)
    security_enabled = models.BooleanField(null=True, blank=True)
    mail_enabled = models.BooleanField(null=True, blank=True)
    is_team = models.BooleanField(default=False)
    dynamic = models.BooleanField(default=False, help_text='Dynamic membership: members cannot be added directly')
    member_count = models.PositiveIntegerField(null=True, blank=True)
    members_read_at = models.DateTimeField(null=True, blank=True)
    members_error = models.CharField(max_length=300, blank=True)
    first_seen_at = models.DateTimeField(default=timezone.now)
    last_seen_at = models.DateTimeField(default=timezone.now)
    removed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'm365_tenant_groups'
        ordering = ['display_name']
        constraints = [models.UniqueConstraint(fields=['connection', 'object_id'], name='m365_tenant_group_uniq')]

    def __str__(self):
        return self.display_name or self.object_id

    @property
    def kind_label(self):
        if 'Unified' in (self.group_types or []):
            return 'Microsoft 365' + (' (Team)' if self.is_team else '')
        if self.security_enabled and self.mail_enabled:
            return 'Mail-enabled security'
        if self.security_enabled:
            return 'Security'
        return 'Distribution'


class M365GroupMembership(models.Model):
    """A direct member of a tenant group."""
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='+')
    group = models.ForeignKey(M365TenantGroup, on_delete=models.CASCADE, related_name='memberships')
    member_object_id = models.CharField(max_length=64)
    member_type = models.CharField(max_length=40, blank=True, help_text='user, group, device, ...')
    member_name = models.CharField(max_length=320, blank=True)
    user = models.ForeignKey(M365TenantUser, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name='memberships')
    first_seen_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = 'm365_group_memberships'
        constraints = [models.UniqueConstraint(fields=['group', 'member_object_id'], name='m365_membership_uniq')]

    def __str__(self):
        return f'{self.member_name or self.member_object_id} in {self.group_id}'


class M365TenantChange(models.Model):
    """One difference between two reads: added, removed or changed fields."""
    KIND_CHOICES = [('user', 'User'), ('group', 'Group'), ('membership', 'Group membership'),
                    ('ca_policy', 'Conditional Access policy'), ('security_defaults', 'Security defaults'),
                    ('secure_score', 'Secure Score')]
    CHANGE_CHOICES = [('added', 'Added'), ('removed', 'Removed'), ('changed', 'Changed')]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='+')
    connection = models.ForeignKey(M365Connection, on_delete=models.CASCADE, related_name='tenant_changes')
    snapshot = models.ForeignKey(M365TenantSnapshot, on_delete=models.CASCADE, related_name='changes')
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    change = models.CharField(max_length=10, choices=CHANGE_CHOICES)
    object_id = models.CharField(max_length=128, blank=True)
    label = models.CharField(max_length=320, blank=True)
    fields = models.JSONField(default=dict, blank=True, help_text='{field: [before, after]}')
    at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        db_table = 'm365_tenant_changes'
        ordering = ['-at', '-pk']
        indexes = [models.Index(fields=['connection', 'at'], name='m365_change_conn_at')]

    def __str__(self):
        return f'{self.kind} {self.change}: {self.label}'


class M365AdminProposal(models.Model):
    """A ticket-driven onboarding or offboarding plan for one tenant (109.3)."""
    KIND_ONBOARD, KIND_OFFBOARD = 'onboard', 'offboard'
    KIND_CHOICES = [(KIND_ONBOARD, 'Onboarding (new user)'), (KIND_OFFBOARD, 'Offboarding (leaver)')]
    PENDING_APPROVAL, APPROVED, EXECUTING, PARTIAL = 'pending_approval', 'approved', 'executing', 'partial'
    COMPLETED, FAILED, REJECTED, CANCELLED = 'completed', 'failed', 'rejected', 'cancelled'
    STATUS_CHOICES = [
        (PENDING_APPROVAL, 'Waiting for approval'),
        (APPROVED, 'Approved — ready to execute'),
        (EXECUTING, 'Executing'),
        (PARTIAL, 'Partly done — resumable'),
        (COMPLETED, 'Completed and confirmed'),
        (FAILED, 'Failed'),
        (REJECTED, 'Approval rejected'),
        (CANCELLED, 'Cancelled'),
    ]
    OPEN = {PENDING_APPROVAL, APPROVED, EXECUTING, PARTIAL}

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='+')
    connection = models.ForeignKey(M365Connection, on_delete=models.PROTECT, related_name='admin_proposals')
    ticket = models.ForeignKey('psa.Ticket', on_delete=models.PROTECT, related_name='m365_proposals')
    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    spec = models.JSONField(default=dict, help_text='The previewed plan (no secrets)')
    digest = models.CharField(max_length=64, help_text='SHA-256 of the exact plan; binds the approval')
    reason = models.CharField(max_length=500)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=PENDING_APPROVAL)
    approval = models.ForeignKey('rmm_permissions.RMMApproval', on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='+')
    approved_until = models.DateTimeField(null=True, blank=True,
                                          help_text='A partial execution may be resumed until then')
    target_object_id = models.CharField(max_length=64, blank=True,
                                        help_text='Graph id of the user created or acted on')
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    executed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    executed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'm365_admin_proposals'
        ordering = ['-created_at']
        indexes = [models.Index(fields=['organization', 'status'], name='m365_prop_org_status')]

    def __str__(self):
        return f'{self.get_kind_display()} {self.spec.get("upn", "")} — {self.organization} (#{self.pk})'

    @property
    def is_open(self):
        return self.status in self.OPEN


class M365AdminStep(models.Model):
    """One step of a proposal and its result. A step is done only when the
    provider's read-back confirms it."""
    PENDING, DONE, FAILED, WAITING, MANUAL, SKIPPED = 'pending', 'done', 'failed', 'waiting', 'manual', 'skipped'
    STATUS_CHOICES = [
        (PENDING, 'Not run yet'),
        (DONE, 'Done — confirmed by the provider'),
        (FAILED, 'Failed'),
        (WAITING, 'Sent — waiting for the provider to confirm'),
        (MANUAL, 'Manual — carry out outside Clientst0r'),
        (SKIPPED, 'Nothing to do'),
    ]
    FINAL = {DONE, MANUAL, SKIPPED}

    proposal = models.ForeignKey(M365AdminProposal, on_delete=models.CASCADE, related_name='steps')
    order = models.PositiveSmallIntegerField()
    key = models.CharField(max_length=40)
    label = models.CharField(max_length=300)
    params = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=PENDING)
    result_message = models.CharField(max_length=500, blank=True)
    provider_confirmation = models.JSONField(default=dict, blank=True,
                                             help_text='What the provider returned on read-back (no secrets)')
    attempts = models.PositiveSmallIntegerField(default=0)
    attempted_at = models.DateTimeField(null=True, blank=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'm365_admin_steps'
        ordering = ['proposal', 'order']
        constraints = [models.UniqueConstraint(fields=['proposal', 'order'], name='m365_step_order_uniq')]

    def __str__(self):
        return f'{self.label}: {self.get_status_display()}'
