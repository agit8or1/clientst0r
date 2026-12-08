"""116.29 change history, soft delete and approvals; 116.28 import batches.

* RecordChange       — before and after values of every change to a Customer
                       360 record (create, update, delete, restore), written by
                       model signals (customer360.history), so every path that
                       changes a record (web pages, REST API, import, bulk edit,
                       portal, approvals) is recorded the same way.
* DeletedRecord      — a snapshot of every deleted Customer 360 record, so an
                       authorized user can restore it (soft delete with
                       authorized restore). Restored rows keep their snapshot.
* CustomerGovernance — per customer switches: approval for changes to verified
                       critical records, and field protection for the financial
                       and security sections (each with the role permission it
                       needs). Everything is off until a customer administrator
                       turns it on.
* PendingChange      — a proposed change to a protected record. Its review is a
                       psa.PSAApproval (kind ``change``), so it is listed in the
                       existing Approvals queue; approving applies the change.
* ImportBatch        — one staged CSV import (116.28): parsed rows, per-row
                       validation, duplicates, the records it created, so it can
                       be previewed, committed and rolled back.

The organization columns on RecordChange and DeletedRecord deliberately carry
no database constraint: history outlives the records (and survives a cascade
that removes the customer's rows while they are being snapshotted).
"""
from django.conf import settings
from django.db import models

__all__ = ['RecordChange', 'DeletedRecord', 'CustomerGovernance', 'PendingChange', 'ImportBatch']

SOURCE_CHOICES = [
    ('web', 'Web page'),
    ('api', 'REST API'),
    ('import', 'Import'),
    ('bulk', 'Bulk edit'),
    ('portal', 'Customer portal'),
    ('approval', 'Approved change'),
    ('restore', 'Restore'),
    ('system', 'System'),
]


class RecordChange(models.Model):
    ACTION_CREATE = 'create'
    ACTION_UPDATE = 'update'
    ACTION_DELETE = 'delete'
    ACTION_RESTORE = 'restore'
    ACTION_CHOICES = [(ACTION_CREATE, 'Created'), (ACTION_UPDATE, 'Changed'), (ACTION_DELETE, 'Deleted'),
                      (ACTION_RESTORE, 'Restored')]

    organization = models.ForeignKey('core.Organization', on_delete=models.DO_NOTHING, db_constraint=False,
                                     related_name='+')
    record_key = models.CharField(max_length=100)          # "app_label.model_name"
    record_id = models.PositiveBigIntegerField()
    record_label = models.CharField(max_length=255, blank=True)
    action = models.CharField(max_length=10, choices=ACTION_CHOICES)
    # {field name: [before, after]} — JSON-safe values; foreign keys as ids.
    changes = models.JSONField(default=dict, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name='+')
    source = models.CharField(max_length=20, choices=SOURCE_CHOICES, default='system')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = 'c360_record_changes'
        ordering = ['-created_at', '-pk']
        indexes = [
            models.Index(fields=['organization', '-created_at'], name='c360_rchg_org'),
            models.Index(fields=['record_key', 'record_id'], name='c360_rchg_rec'),
        ]

    def __str__(self):
        return f'{self.get_action_display()} {self.record_label or self.record_key} #{self.record_id}'


class DeletedRecord(models.Model):
    organization = models.ForeignKey('core.Organization', on_delete=models.DO_NOTHING, db_constraint=False,
                                     related_name='+')
    record_key = models.CharField(max_length=100)
    record_id = models.PositiveBigIntegerField()
    record_label = models.CharField(max_length=255, blank=True)
    # django.core.serializers "python" output (fields, many-to-many ids), JSON-safe.
    snapshot = models.JSONField(default=list)
    deleted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    deleted_at = models.DateTimeField(auto_now_add=True, db_index=True)
    source = models.CharField(max_length=20, choices=SOURCE_CHOICES, default='system')
    restored_at = models.DateTimeField(null=True, blank=True)
    restored_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')

    class Meta:
        db_table = 'c360_deleted_records'
        ordering = ['-deleted_at', '-pk']
        indexes = [models.Index(fields=['organization', 'restored_at', '-deleted_at'], name='c360_del_org')]

    def __str__(self):
        return f'Deleted {self.record_label or self.record_key} #{self.record_id}'

    @property
    def is_restored(self):
        return self.restored_at is not None


PROTECT_PERM_CHOICES = [
    ('org_manage_settings', 'Manage customer settings'),
    ('reports_view_financial', 'View financial reports'),
    ('billing_manage_charges', 'Manage billing charges'),
    ('security_alerts_manage_connections', 'Manage security connections'),
    ('security_alerts_create_rules', 'Create security alert rules'),
]


class CustomerGovernance(models.Model):
    organization = models.OneToOneField('core.Organization', on_delete=models.CASCADE,
                                        related_name='c360_governance')
    require_change_approval = models.BooleanField(
        'Approval for changes to verified critical records', default=False,
        help_text='Changes to a verified critical record (profile, domains, vendor accounts, cloud services, '
                  'phone systems, backup and DR plans, security controls, support policy) go through an approval '
                  'unless the person holds the approver permission.')
    approver_perm = models.CharField(max_length=60, choices=PROTECT_PERM_CHOICES, default='org_manage_settings',
                                     help_text='Who may change verified critical records directly and approve '
                                               'requested changes.')
    protect_financial = models.BooleanField(
        'Protect the financial fields', default=False,
        help_text='Budget lines, roadmap cost estimates and vendor billing fields change only with the permission '
                  'below.')
    financial_perm = models.CharField(max_length=60, choices=PROTECT_PERM_CHOICES, default='reports_view_financial')
    protect_security = models.BooleanField(
        'Protect the security section', default=False,
        help_text='Security controls, exceptions and assessments change only with the permission below.')
    security_perm = models.CharField(max_length=60, choices=PROTECT_PERM_CHOICES, default='org_manage_settings')
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'c360_governance'

    def __str__(self):
        return f'Customer 360 change rules of {self.organization_id}'


class PendingChange(models.Model):
    STATUS_PENDING = 'pending'
    STATUS_APPLIED = 'applied'
    STATUS_REJECTED = 'rejected'
    STATUS_WITHDRAWN = 'withdrawn'
    STATUS_FAILED = 'failed'
    STATUS_CHOICES = [(STATUS_PENDING, 'Waiting for approval'), (STATUS_APPLIED, 'Approved and applied'),
                      (STATUS_REJECTED, 'Rejected'), (STATUS_WITHDRAWN, 'Withdrawn'),
                      (STATUS_FAILED, 'Approved, could not be applied')]

    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+')
    record_key = models.CharField(max_length=100)
    record_id = models.PositiveBigIntegerField()
    record_label = models.CharField(max_length=255, blank=True)
    changes = models.JSONField(default=dict)                 # {field: [before, after]}
    reason = models.TextField(blank=True, max_length=4000)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=STATUS_PENDING)
    approval = models.OneToOneField('psa.PSAApproval', on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='c360_pending_change')
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True, max_length=4000)

    class Meta:
        db_table = 'c360_pending_changes'
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['organization', 'status'], name='c360_pchg_org')]

    def __str__(self):
        return f'Change request #{self.pk} for {self.record_label}'

    @property
    def is_pending(self):
        return self.status == self.STATUS_PENDING


class ImportBatch(models.Model):
    STATUS_STAGED = 'staged'
    STATUS_COMMITTED = 'committed'
    STATUS_ROLLED_BACK = 'rolled_back'
    STATUS_CHOICES = [(STATUS_STAGED, 'Previewed, not imported'), (STATUS_COMMITTED, 'Imported'),
                      (STATUS_ROLLED_BACK, 'Rolled back')]

    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+')
    record_type = models.CharField(max_length=40)           # customer360.record_types segment
    filename = models.CharField(max_length=255, blank=True)
    columns = models.JSONField(default=list)                # header row as uploaded
    mapping = models.JSONField(default=dict)                # {column: field name or ''}
    rows = models.JSONField(default=list)                   # [{column: value}]
    results = models.JSONField(default=list)                # [{row, status, errors, existing_id}]
    skip_duplicates = models.BooleanField(default=True)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=STATUS_STAGED)
    created_ids = models.JSONField(default=list)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    committed_at = models.DateTimeField(null=True, blank=True)
    committed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='+')
    rolled_back_at = models.DateTimeField(null=True, blank=True)
    rolled_back_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                       blank=True, related_name='+')

    class Meta:
        db_table = 'c360_import_batches'
        ordering = ['-created_at', '-pk']

    def __str__(self):
        return f'Import #{self.pk} ({self.record_type})'

    def counts(self):
        out = {'valid': 0, 'duplicate': 0, 'error': 0, 'created': 0, 'skipped': 0}
        for r in self.results or []:
            out[r.get('status', 'error')] = out.get(r.get('status', 'error'), 0) + 1
        return out
