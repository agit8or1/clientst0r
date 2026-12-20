"""Key rotation and re-encryption jobs (roadmap 151.10, docs/vault_security/ARCHITECTURE.md §2.7).

A job records what is being rotated, how far it got and which items failed.
It never holds a secret value or key material: progress is counts and a row
cursor, failures are ``{"ref": <record uuid or key row id>, "error": <class>}``.
``VaultLegacyCiphertext`` keeps the original legacy ciphertext of a record that
a ``legacy_to_v3`` job re-encrypted, so the migration tooling (151.18) can
verify and roll back; a value that was stored in clear before (an old plaintext
``otpauth://`` URI, an unencrypted license key) is kept in its legacy
*encrypted* form, never in clear.
"""
from django.conf import settings
from django.db import models
from django.db.models import Q


JOB_KINDS = [
    ('root_rewrap', 'Root key rotation: re-wrap customer keys'),
    ('customer_kek', 'Customer key rotation: re-wrap record keys'),
    ('credential_dek', 'Credential key rotation: re-encrypt fields'),
    ('legacy_to_v3', 'Legacy format to envelope v3'),
    ('fields_to_v3', 'Integration secrets to the root-derived key'),
]

JOB_STATUSES = [
    ('pending', 'Not started'),
    ('running', 'Running'),
    ('paused', 'Paused'),
    ('verifying', 'Verifying'),
    ('complete', 'Complete'),
    ('failed', 'Failed'),
    ('cancelled', 'Cancelled'),
]

ACTIVE_STATUSES = ('pending', 'running', 'paused', 'verifying')


class VaultKeyRotationJob(models.Model):
    kind = models.CharField(max_length=20, choices=JOB_KINDS)
    status = models.CharField(max_length=12, choices=JOB_STATUSES, default='pending')
    organization = models.ForeignKey('core.Organization', null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name='+')
    owner_user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+', help_text='Personal vault scope (customer key and migration '
                                                               'jobs of one user).')
    record_uuid = models.UUIDField(null=True, blank=True)
    target = models.CharField(max_length=100, blank=True,
                              help_text='Column a fields_to_v3 job converts ("app.Model.field"), label only.')
    dry_run = models.BooleanField(default=False)
    old_kid = models.CharField(max_length=64, blank=True, help_text='Key ids being replaced (labels only).')
    new_kid = models.CharField(max_length=32, blank=True, help_text='Key id written by this job (label only).')
    new_key_ref = models.PositiveIntegerField(null=True, blank=True,
                                              help_text='Row id of the new customer key (customer_kek jobs).')
    batch_size = models.PositiveIntegerField(default=200)
    total = models.PositiveIntegerField(default=0)
    processed = models.PositiveIntegerField(default=0)
    failed_count = models.PositiveIntegerField(default=0)
    conflicts = models.PositiveIntegerField(default=0, help_text='Items changed by someone else mid-batch; retried.')
    cursor = models.BigIntegerField(default=0, help_text='Highest row id handled in the current pass.')
    cursor_key = models.CharField(max_length=64, blank=True,
                                  help_text='Last primary key handled (fields_to_v3 jobs; any key type).')
    passes = models.PositiveSmallIntegerField(default=1)
    batches = models.PositiveIntegerField(default=0)
    lock_ms_total = models.PositiveIntegerField(default=0, help_text='Time spent inside write transactions.')
    lock_ms_max = models.PositiveIntegerField(default=0, help_text='Longest single write transaction.')
    work_ms_total = models.PositiveIntegerField(default=0, help_text='Total batch time including preparation.')
    error_summary = models.JSONField(default=list, blank=True,
                                     help_text='[{"ref", "error"}] only: record uuids or key row ids and error '
                                               'classes, never values.')
    detail = models.CharField(max_length=300, blank=True, help_text='Last status message (no values).')
    claim_token = models.CharField(max_length=32, blank=True)
    heartbeat_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    created_by_label = models.CharField(max_length=150, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    started_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    started_by_label = models.CharField(max_length=150, blank=True,
                                        help_text='Who started it (user name, or the OS user at the console).')
    finished_at = models.DateTimeField(null=True, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True,
                                       help_text='When the verification pass found no item left on the old key.')

    class Meta:
        db_table = 'vault_key_rotation_jobs'
        ordering = ['-created_at', '-id']
        indexes = [models.Index(fields=['status', 'kind'], name='vault_rotjob_status_kind')]
        constraints = [
            models.CheckConstraint(condition=Q(organization__isnull=True) | Q(owner_user__isnull=True),
                                   name='vault_rotjob_one_scope'),
        ]

    def __str__(self):
        return f'{self.get_kind_display()} #{self.pk} ({self.status})'

    @property
    def is_active(self):
        return self.status in ACTIVE_STATUSES

    @property
    def percent(self):
        if not self.total:
            return 100 if self.status == 'complete' else 0
        return min(100, int(self.processed * 100 / self.total))

    @property
    def scope_label(self):
        if self.organization_id:
            return self.organization.name if self.organization else f'customer {self.organization_id}'
        if self.owner_user_id:
            return f'personal vault of {self.owner_user.username}' if self.owner_user else 'personal vault'
        if self.record_uuid:
            return f'entry {self.record_uuid}'
        if self.target:
            return f'column {self.target}'
        return 'install-wide'


class VaultLegacyCiphertext(models.Model):
    """The legacy-format column value of a record before a ``legacy_to_v3`` job
    re-encrypted it. Ciphertext only (see module docstring). Kept until the
    migration tooling's finalize step; only the administrator-started purge
    (vault.migration_tools.purge_legacy_copies, 151.18) deletes them."""
    record_uuid = models.UUIDField()
    model_label = models.CharField(max_length=40, help_text='e.g. vault.password')
    purpose = models.CharField(max_length=40)
    value = models.TextField()
    reencoded = models.BooleanField(default=False, help_text='The original was stored in clear; this is its '
                                                             'legacy-encrypted form.')
    job = models.ForeignKey(VaultKeyRotationJob, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'vault_legacy_ciphertexts'
        ordering = ['record_uuid', 'purpose']
        constraints = [
            models.UniqueConstraint(fields=['record_uuid', 'purpose'], name='vault_legacyct_record_purpose'),
        ]

    def __str__(self):
        return f'legacy {self.model_label} {self.record_uuid} {self.purpose}'


MIGRATION_STAGES = [
    ('preflight', 'Preflight'),
    ('dry_run', 'Dry run'),
    ('run', 'Migration started'),
    ('verify', 'Verification'),
    ('rollback', 'Rollback'),
    ('writes', 'Write switch'),
    ('restore_test', 'Backup restore test'),
    ('finalize', 'Finalize'),
    ('purge', 'Purge of the kept legacy copies'),
]


class VaultMigrationRun(models.Model):
    """One step of the legacy-to-envelope migration (roadmap 151.18,
    ``vault.migration_tools``): a preflight, a dry run, the start of the
    migration, a verification, a rollback or a write-switch change, by whom and
    with what result. ``report`` holds counts, record uuids / row keys and error
    classes only; ``backup`` describes the backup the operator relied on (file
    name, size, time, SHA-256), never its content."""
    stage = models.CharField(max_length=12, choices=MIGRATION_STAGES)
    ok = models.BooleanField(null=True, help_text='None while the jobs of a dry run or migration still run.')
    at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                           related_name='+')
    by_label = models.CharField(max_length=150, blank=True)
    backup = models.JSONField(default=dict, blank=True)
    report = models.JSONField(default=dict, blank=True)
    job_ids = models.JSONField(default=list, blank=True)
    detail = models.CharField(max_length=300, blank=True)

    class Meta:
        db_table = 'vault_migration_runs'
        ordering = ['-at', '-id']
        indexes = [models.Index(fields=['stage', '-at'], name='vault_migrun_stage_at')]

    def __str__(self):
        state = 'running' if self.ok is None else ('ok' if self.ok else 'failed')
        return f'{self.get_stage_display()} #{self.pk} ({state})'
