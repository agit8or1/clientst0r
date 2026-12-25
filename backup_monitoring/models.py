"""
Customer backup monitoring.

Not the platform's own pre-upgrade backups (that is the `backups` app, which
this module never touches). These models record what customers' backup
products report: jobs, runs, repositories, the alerts derived from them, and
restore tests, which are tracked separately from backup success on purpose:
a backup that ran proves nothing about whether it can be restored.

Tenancy: one install serves exactly one MSP and `Organization` is a customer
of that MSP. Every data row carries `organization`, the customer whose data it
is (the boundary views filter on); NULL means not mapped to a customer yet and
is visible only to users who reach every customer. A connection is customer-
specific (`organization` set) or MSP-wide (`organization` NULL, e.g. one
Proxmox Backup Server serving many customers): its systems/jobs start
unmapped (or at `customer` if that pins them) and are mapped to customers in
the UI. Isolation is customer against customer.
"""
import secrets
import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from vault.secret_fields import SealedTextField

PROVIDER_PBS = 'pbs'
PROVIDER_RESTIC = 'restic'
PROVIDER_BORG = 'borg'
PROVIDER_KOPIA = 'kopia'
PROVIDER_COMET = 'comet'
PROVIDER_VEEAM = 'veeam'
PROVIDER_CHOICES = [
    (PROVIDER_PBS, 'Proxmox Backup Server'),
    (PROVIDER_COMET, 'Comet Backup (Management Server)'),
    (PROVIDER_VEEAM, 'Veeam Backup & Replication (REST API)'),
    (PROVIDER_RESTIC, 'restic (push reports)'),
    (PROVIDER_BORG, 'BorgBackup (push reports)'),
    (PROVIDER_KOPIA, 'Kopia (push reports)'),
]

RUN_SUCCESS, RUN_WARNING, RUN_FAILED, RUN_MISSED, RUN_RUNNING = (
    'success', 'warning', 'failed', 'missed', 'running')
RUN_STATUS_CHOICES = [
    (RUN_SUCCESS, 'Success'), (RUN_WARNING, 'Warning'), (RUN_FAILED, 'Failed'),
    (RUN_MISSED, 'Missed'), (RUN_RUNNING, 'Running'),
]


class BackupConnection(models.Model):
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='backup_connections',
                                     help_text='The customer this connection belongs to. Empty = MSP-wide '
                                               '(one backup server serving many customers).')
    customer = models.ForeignKey('core.Organization', on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='backup_connections_for_customer',
                                 help_text='Optional: pin everything this connection reports to one customer.')
    provider = models.CharField(max_length=20, choices=PROVIDER_CHOICES)
    name = models.CharField(max_length=120)
    # JSON blob, e.g. {"api_token": "user@realm!token:secret"}. Never echoed.
    credentials = SealedTextField(blank=True)
    base_url = models.URLField(blank=True, help_text='e.g. https://pbs.example.com:8007 (API providers only).')
    verify_tls = models.BooleanField(default=True)
    # SR-02: the server is on the MSP's or customer's private network.
    # Without it only public addresses are reached; loopback, link-local
    # and cloud metadata addresses are refused either way.
    allow_private_address = models.BooleanField(
        default=False, verbose_name='Server is on a private network',
        help_text='Allow a private (LAN) address such as 10.x, 172.16-31.x or 192.168.x. '
                  'Only MSP staff who manage every customer can change this; changes are audited.')

    # Push (ingest) providers: public id in the URL, secret signs the body.
    ingest_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    ingest_secret = SealedTextField(blank=True)
    last_ingest_at = models.DateTimeField(null=True, blank=True)

    last_poll_at = models.DateTimeField(null=True, blank=True,
                                        help_text='Last successful contact (poll or accepted report).')
    last_poll_attempt_at = models.DateTimeField(null=True, blank=True)
    last_poll_status = models.CharField(max_length=20, blank=True, help_text='ok / error')
    last_poll_error = models.TextField(blank=True)
    active = models.BooleanField(default=True)
    # What the last successful poll learned about the server itself: version,
    # which data the account could read, licensing / usage counts (74.8).
    # Shown on the connection list; never contains credentials.
    capabilities = models.JSONField(default=dict, blank=True)
    console_url = models.URLField(blank=True, help_text='Optional: the provider console address used for '
                                                        'deep links (defaults to the server address).')

    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return f'{self.name} ({self.get_provider_display()})'

    @property
    def is_push(self):
        from .providers import is_push_provider
        return is_push_provider(self.provider)

    @property
    def default_customer(self):
        return self.customer or self.organization

    def get_credentials(self):
        field = self._meta.get_field('credentials')
        try:
            return field.unseal_json(self.credentials)
        except Exception:
            return {}

    def set_credentials(self, data):
        self.credentials = self._meta.get_field('credentials').seal_json(data or {})

    def issue_ingest_secret(self):
        """New signing secret. Returned once; only the sealed copy is kept."""
        raw = secrets.token_urlsafe(32)
        self.ingest_secret = self._meta.get_field('ingest_secret').seal(raw)
        self.issued_ingest_secret = raw
        return raw

    @property
    def console_base(self):
        return (self.console_url or self.base_url or '').rstrip('/')

    def get_ingest_secret(self):
        if not self.ingest_secret:
            return ''
        try:
            return self._meta.get_field('ingest_secret').unseal_text(self.ingest_secret)
        except Exception:
            return ''


class BackupGroupMapping(models.Model):
    """A provider grouping (Comet user account or tenant) mapped to one
    customer, explicitly by a technician (never by name). Systems the
    connection reports under that group belong to that customer."""
    connection = models.ForeignKey(BackupConnection, on_delete=models.CASCADE, related_name='group_mappings')
    group_name = models.CharField(max_length=255)
    customer = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['group_name']
        constraints = [models.UniqueConstraint(fields=['connection', 'group_name'], name='uniq_bm_group_mapping')]

    def __str__(self):
        return f'{self.group_name} -> {self.customer}'


MATCH_UNMATCHED, MATCH_SUGGESTED, MATCH_CONFIRMED, MATCH_REJECTED = 'unmatched', 'suggested', 'confirmed', 'rejected'
MATCH_CHOICES = [(MATCH_UNMATCHED, 'Not matched'), (MATCH_SUGGESTED, 'Suggested match (review)'),
                 (MATCH_CONFIRMED, 'Matched'), (MATCH_REJECTED, 'Suggestion rejected')]


class ProtectedSystem(models.Model):
    connection = models.ForeignKey(BackupConnection, on_delete=models.CASCADE, related_name='systems')
    customer = models.ForeignKey('core.Organization', on_delete=models.CASCADE, null=True, blank=True,
                                 related_name='backup_protected_systems',
                                 help_text='Empty until mapped (systems found by an MSP-wide connection).')
    asset = models.ForeignKey('assets.Asset', on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='backup_systems')
    name = models.CharField(max_length=255)
    external_id = models.CharField(max_length=255)
    # What the provider says about the device, used only to suggest an asset
    # match (74.9); a suggestion is never a match until a technician confirms.
    hostname = models.CharField(max_length=255, blank=True)
    serial_number = models.CharField(max_length=255, blank=True)
    group_name = models.CharField(max_length=255, blank=True,
                                  help_text='Provider grouping, e.g. the Comet user account or tenant.')
    console_path = models.CharField(max_length=500, blank=True, help_text='Deep link path in the provider console.')
    match_state = models.CharField(max_length=12, choices=MATCH_CHOICES, default=MATCH_UNMATCHED)
    suggested_asset = models.ForeignKey('assets.Asset', on_delete=models.SET_NULL, null=True, blank=True,
                                        related_name='+')
    match_reason = models.CharField(max_length=200, blank=True)
    matched_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    matched_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']
        constraints = [models.UniqueConstraint(fields=['connection', 'external_id'], name='uniq_bm_system')]

    def __str__(self):
        return self.name

    @property
    def console_link(self):
        base = self.connection.console_base
        return f'{base}{self.console_path}' if base and self.console_path else ''


class BackupJob(models.Model):
    connection = models.ForeignKey(BackupConnection, on_delete=models.CASCADE, related_name='jobs')
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='backup_jobs',
                                     help_text='The customer whose data this job protects (empty = unmapped).')
    system = models.ForeignKey(ProtectedSystem, on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='jobs')
    external_id = models.CharField(max_length=255)
    name = models.CharField(max_length=255)
    schedule = models.CharField(max_length=255, blank=True)
    retention = models.CharField(max_length=255, blank=True)
    expected_interval_hours = models.PositiveIntegerField(
        null=True, blank=True, help_text='Overrides the policy "missed" threshold for this job.')
    # Denormalised from the runs (maintained by ingest.record_run).
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_status = models.CharField(max_length=10, blank=True)
    last_success_at = models.DateTimeField(null=True, blank=True)
    # Integrity verification the provider itself reports (PBS verify jobs,
    # Comet vault verification): a separate state from backup success and
    # from restore tests; never inferred from either (74.9).
    verification_state = models.CharField(max_length=10, blank=True, help_text='ok / failed / empty = not reported')
    verified_at = models.DateTimeField(null=True, blank=True)
    protected_bytes = models.BigIntegerField(null=True, blank=True)
    console_path = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']
        constraints = [models.UniqueConstraint(fields=['connection', 'external_id'], name='uniq_bm_job')]

    @property
    def console_link(self):
        base = self.connection.console_base
        return f'{base}{self.console_path}' if base and self.console_path else ''

    def __str__(self):
        return self.name


class BackupRun(models.Model):
    job = models.ForeignKey(BackupJob, on_delete=models.CASCADE, related_name='runs')
    connection = models.ForeignKey(BackupConnection, on_delete=models.CASCADE, related_name='runs')
    external_id = models.CharField(max_length=255)
    started_at = models.DateTimeField()
    finished_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=RUN_STATUS_CHOICES)
    bytes_processed = models.BigIntegerField(null=True, blank=True)
    duration_seconds = models.PositiveIntegerField(null=True, blank=True)
    message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-started_at']
        constraints = [models.UniqueConstraint(fields=['connection', 'external_id'], name='uniq_bm_run')]
        indexes = [models.Index(fields=['job', '-started_at'])]

    def __str__(self):
        return f'{self.job.name} {self.started_at:%Y-%m-%d %H:%M} {self.status}'


class BackupRepository(models.Model):
    connection = models.ForeignKey(BackupConnection, on_delete=models.CASCADE, related_name='repositories')
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='backup_repositories')
    external_id = models.CharField(max_length=255)
    name = models.CharField(max_length=255)
    total_bytes = models.BigIntegerField(null=True, blank=True)
    used_bytes = models.BigIntegerField(null=True, blank=True)
    available = models.BooleanField(default=True)
    message = models.CharField(max_length=500, blank=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['name']
        constraints = [models.UniqueConstraint(fields=['connection', 'external_id'], name='uniq_bm_repo')]

    def __str__(self):
        return self.name

    @property
    def used_pct(self):
        if not self.total_bytes or self.used_bytes is None:
            return None
        return round(100.0 * self.used_bytes / self.total_bytes, 1)


class BackupReplication(models.Model):
    """A copy of backups to a second location (PBS sync job, Comet
    replication target, Veeam backup copy). Replication success is its own
    state: a good backup says nothing about the copy, and the reverse."""
    STATE_OK, STATE_FAILED, STATE_RUNNING, STATE_UNKNOWN = 'ok', 'failed', 'running', 'unknown'
    STATE_CHOICES = [(STATE_OK, 'OK'), (STATE_FAILED, 'Failed'), (STATE_RUNNING, 'Running'),
                     (STATE_UNKNOWN, 'Not reported')]
    connection = models.ForeignKey(BackupConnection, on_delete=models.CASCADE, related_name='replications')
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='backup_replications')
    external_id = models.CharField(max_length=255)
    name = models.CharField(max_length=255)
    target = models.CharField(max_length=255, blank=True)
    state = models.CharField(max_length=10, choices=STATE_CHOICES, default=STATE_UNKNOWN)
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_success_at = models.DateTimeField(null=True, blank=True)
    lag_seconds = models.PositiveBigIntegerField(null=True, blank=True)
    message = models.CharField(max_length=500, blank=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['name']
        constraints = [models.UniqueConstraint(fields=['connection', 'external_id'], name='uniq_bm_replication')]

    def __str__(self):
        return self.name


class AssetBackupCoverage(models.Model):
    """An administrator's decision about an asset that no provider reports
    (74.9). Without a decision such an asset is **unknown**, never
    "not protected"."""
    DECISION_NOT_PROTECTED, DECISION_NOT_REQUIRED = 'not_protected', 'not_required'
    DECISION_CHOICES = [(DECISION_NOT_PROTECTED, 'Confirmed: no backup covers it'),
                        (DECISION_NOT_REQUIRED, 'Backup not required')]
    asset = models.OneToOneField('assets.Asset', on_delete=models.CASCADE, related_name='backup_coverage')
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE,
                                     related_name='backup_coverage_decisions')
    decision = models.CharField(max_length=15, choices=DECISION_CHOICES)
    note = models.CharField(max_length=500, blank=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    decided_at = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f'{self.asset}: {self.get_decision_display()}'


class RestoreTest(models.Model):
    """A restore somebody actually performed (or an imported record of one).
    Deliberately not derived from backup runs."""
    RESULT_PASSED, RESULT_PARTIAL, RESULT_FAILED = 'passed', 'partial', 'failed'
    RESULT_CHOICES = [(RESULT_PASSED, 'Passed'), (RESULT_PARTIAL, 'Partial'), (RESULT_FAILED, 'Failed')]
    SOURCE_CHOICES = [('manual', 'Recorded manually'), ('imported', 'Imported')]

    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE,
                                     related_name='backup_restore_tests')
    system = models.ForeignKey(ProtectedSystem, on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='restore_tests')
    system_name = models.CharField(max_length=255, blank=True,
                                   help_text='Used when the system is not one of the monitored systems.')
    tested_on = models.DateField()
    result = models.CharField(max_length=10, choices=RESULT_CHOICES)
    verified_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    verified_by_name = models.CharField(max_length=150, blank=True)
    notes = models.TextField(blank=True)
    source = models.CharField(max_length=10, choices=SOURCE_CHOICES, default='manual')
    # The restore request this test was recorded from, if any. A completed
    # request is not a verified restore by itself; this record (by a person,
    # with evidence) is.
    restore_request = models.ForeignKey('RestoreRequest', on_delete=models.SET_NULL, null=True, blank=True,
                                        related_name='restore_tests')
    created_at = models.DateTimeField(auto_now_add=True)

    EVIDENCE_ENTITY = 'restore_test'   # files.Attachment entity type of evidence files

    class Meta:
        ordering = ['-tested_on', '-pk']

    def __str__(self):
        return f'{self.system_name or self.system} restore {self.tested_on} {self.result}'

    @property
    def label(self):
        return self.system.name if self.system_id else self.system_name

    def evidence_files(self):
        from files.models import Attachment
        return Attachment.objects.filter(organization_id=self.organization_id, entity_type=self.EVIDENCE_ENTITY,
                                         entity_id=self.pk)


POINT_SOURCE_INVENTORY, POINT_SOURCE_HISTORY = 'inventory', 'job_history'
POINT_SOURCE_CHOICES = [(POINT_SOURCE_INVENTORY, 'Listed by the backup server'),
                        (POINT_SOURCE_HISTORY, 'From job history (pruning not visible)')]


class RecoveryPoint(models.Model):
    """A restore point / snapshot a provider reports. Read-only mirror:
    Clientst0r never creates, prunes or restores points in the product.

    `last_seen_at` is the as-of time: when the provider last listed it.
    Providers that list their full inventory (PBS snapshots, Veeam restore
    points) replace the connection's points on each poll, so a pruned point
    disappears; points taken from job history (Comet) are only added, and
    are labelled as such because pruning is not visible."""
    connection = models.ForeignKey(BackupConnection, on_delete=models.CASCADE, related_name='recovery_points')
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='backup_recovery_points',
                                     help_text='The customer whose data the point holds (empty = unmapped).')
    system = models.ForeignKey(ProtectedSystem, on_delete=models.CASCADE, null=True, blank=True,
                               related_name='recovery_points')
    job = models.ForeignKey(BackupJob, on_delete=models.CASCADE, null=True, blank=True,
                            related_name='recovery_points')
    external_id = models.CharField(max_length=255)
    point_at = models.DateTimeField(help_text='When the point was taken.')
    label = models.CharField(max_length=255, blank=True)
    kind = models.CharField(max_length=30, blank=True, help_text='e.g. snapshot, full, incremental.')
    size_bytes = models.BigIntegerField(null=True, blank=True)
    verification_state = models.CharField(max_length=10, blank=True, help_text='ok / failed / empty = not reported')
    protected = models.BooleanField(default=False, help_text='Pinned against pruning in the backup product.')
    source = models.CharField(max_length=12, choices=POINT_SOURCE_CHOICES, default=POINT_SOURCE_INVENTORY)
    first_seen_at = models.DateTimeField(default=timezone.now)
    last_seen_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-point_at']
        constraints = [models.UniqueConstraint(fields=['connection', 'external_id'], name='uniq_bm_recovery_point')]
        indexes = [models.Index(fields=['system', '-point_at']), models.Index(fields=['organization', '-point_at']),
                   models.Index(fields=['job', '-point_at'])]

    def __str__(self):
        return f'{self.label or self.external_id} {self.point_at:%Y-%m-%d %H:%M}'


RR_PENDING, RR_APPROVED, RR_DENIED, RR_IN_PROGRESS, RR_COMPLETED, RR_FAILED, RR_CANCELLED = (
    'pending', 'approved', 'denied', 'in_progress', 'completed', 'failed', 'cancelled')
RR_STATUS_CHOICES = [(RR_PENDING, 'Awaiting approval'), (RR_APPROVED, 'Approved'), (RR_DENIED, 'Denied'),
                     (RR_IN_PROGRESS, 'In progress'), (RR_COMPLETED, 'Completed'), (RR_FAILED, 'Failed'),
                     (RR_CANCELLED, 'Cancelled')]
RR_OPEN = (RR_PENDING, RR_APPROVED, RR_IN_PROGRESS)


class RestoreRequest(models.Model):
    """A request to restore a system from a recovery point (74.11).

    Clientst0r records and routes the request (approval + ticket); the restore
    itself is carried out by a technician in the backup product. No provider
    is called on any step of this record's life."""
    SCOPE_CHOICES = [('system', 'Whole system / VM'), ('files', 'Files or folders'),
                     ('application', 'Application data (database, mailbox ...)'), ('other', 'Other')]
    TARGET_CHOICES = [('original', 'Original location (overwrite)'), ('alternate', 'Alternate location')]
    VIA_CHOICES = [('staff', 'Technician'), ('portal', 'Customer portal')]

    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE,
                                     related_name='backup_restore_requests')
    system = models.ForeignKey(ProtectedSystem, on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='restore_requests')
    system_name = models.CharField(max_length=255)
    recovery_point = models.ForeignKey(RecoveryPoint, on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name='restore_requests')
    # Copy of the chosen point, kept when the provider prunes it.
    point_at = models.DateTimeField(null=True, blank=True)
    point_label = models.CharField(max_length=255, blank=True,
                                   help_text='Empty = the newest good point at the time of the restore.')
    scope = models.CharField(max_length=15, choices=SCOPE_CHOICES, default='files')
    target = models.CharField(max_length=10, choices=TARGET_CHOICES, default='alternate')
    details = models.TextField(help_text='What to restore and where.')
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='+')
    requested_via = models.CharField(max_length=10, choices=VIA_CHOICES, default='staff')
    status = models.CharField(max_length=12, choices=RR_STATUS_CHOICES, default=RR_PENDING)
    approval = models.ForeignKey('psa.PSAApproval', on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='+')
    ticket = models.ForeignKey('psa.Ticket', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=1000, blank=True)
    performed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='+')
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    outcome_notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['organization', 'status'])]

    def __str__(self):
        return f'Restore request #{self.pk}: {self.system_name}'

    @property
    def is_open(self):
        return self.status in RR_OPEN


class BackupAlertPolicy(models.Model):
    """Thresholds. One per organization; the row with organization NULL is the
    default for organizations without their own."""
    organization = models.OneToOneField('core.Organization', on_delete=models.CASCADE, null=True, blank=True,
                                        related_name='backup_alert_policy')
    missed_threshold_hours = models.PositiveIntegerField(default=26,
        help_text='Alert when a job has no successful run for this long.')
    consecutive_failures = models.PositiveIntegerField(default=2,
        help_text='Alert when the last N runs of a job all failed.')
    capacity_pct = models.PositiveIntegerField(default=85, help_text='Alert when a repository is this full.')
    alert_missing_protected_device = models.BooleanField(default=True,
        help_text='Alert when a protected system has no backup job.')
    restore_test_max_age_days = models.PositiveIntegerField(default=180,
        help_text='Restore tests older than this are shown as overdue.')
    auto_ticket = models.BooleanField(default=False,
        help_text='Open a PSA ticket for each new warning/critical alert (one per alert, never duplicated).')
    rpo_hours = models.PositiveIntegerField(null=True, blank=True,
        help_text='Recovery point objective: alert when the newest completed backup is older than this. '
                  'A device\'s own RPO (Customer 360 recovery objectives) takes precedence. Empty = off.')
    replication_lag_hours = models.PositiveIntegerField(default=24,
        help_text='Alert when a replication copy has not succeeded for this long.')
    alert_unprotected_assets = models.BooleanField(default=True,
        help_text='Alert for assets an administrator confirmed no backup covers.')
    alert_restore_failures = models.BooleanField(default=True,
        help_text='Alert when the latest restore test of a system failed.')
    # Retention compliance (recovery points the providers list). Empty = not
    # assessed; points are never judged against a policy nobody set.
    retention_min_points = models.PositiveIntegerField(null=True, blank=True,
        help_text='Each protected system should have at least this many recovery points. Empty = not checked.')
    retention_min_days = models.PositiveIntegerField(null=True, blank=True,
        help_text='The oldest recovery point should reach back at least this many days. Empty = not checked.')
    # Scheduled restore test reminders: a "restore test due" alert (and a
    # ticket when auto-ticketing is on) once a system's latest restore test is
    # older than restore_test_max_age_days or it was never tested. Off by default.
    restore_test_reminders = models.BooleanField(default=False,
        help_text='Remind (alert) when a protected system is due a restore test.')
    # Customer portal. Both off by default.
    portal_recovery_report = models.BooleanField(default=False,
        help_text="Customer portal: show the customer's recovery report (protection, last backup, last "
                  'verified restore, recovery points, open restore requests).')
    portal_restore_requests = models.BooleanField(default=False,
        help_text='Customer portal: portal users who may file tickets can request a restore. Requests are '
                  'approved by MSP staff; Clientst0r never starts a restore in the backup product.')
    updated_at = models.DateTimeField(auto_now=True)

    DEFAULTS = dict(missed_threshold_hours=26, consecutive_failures=2, capacity_pct=85,
                    alert_missing_protected_device=True, restore_test_max_age_days=180, auto_ticket=False,
                    rpo_hours=None, replication_lag_hours=24, alert_unprotected_assets=True,
                    alert_restore_failures=True, retention_min_points=None, retention_min_days=None,
                    restore_test_reminders=False, portal_recovery_report=False, portal_restore_requests=False)

    class Meta:
        verbose_name_plural = 'backup alert policies'

    def __str__(self):
        return f'Backup alert policy ({self.organization or "default"})'

    @classmethod
    def for_org(cls, organization):
        row = None
        if organization is not None:
            row = cls.objects.filter(organization=organization).first()
        return row or cls.objects.filter(organization__isnull=True).first() or cls(**cls.DEFAULTS)


ALERT_KINDS = [
    ('missed', 'Missed backup'),
    ('failed', 'Backup failed'),
    ('repeated_failures', 'Repeated failures'),
    ('capacity', 'Repository capacity'),
    ('repo_unavailable', 'Repository unavailable'),
    ('no_job', 'Protected system has no job'),
    ('stale', 'No recent data from connection'),
    ('rpo', 'Backup older than the RPO'),
    ('replication_failed', 'Replication failed'),
    ('replication_lag', 'Replication lagging'),
    ('unprotected', 'Device not protected'),
    ('restore_failed', 'Restore test failed'),
    ('restore_due', 'Restore test due'),
]
# Alerts about one backup job: cleared by a later successful backup.
JOB_ALERT_KINDS = ('missed', 'failed', 'repeated_failures', 'rpo')
ALERT_OPEN, ALERT_ACK, ALERT_RESOLVED = 'open', 'acknowledged', 'resolved'
ALERT_STATUS_CHOICES = [(ALERT_OPEN, 'Open'), (ALERT_ACK, 'Acknowledged'), (ALERT_RESOLVED, 'Resolved')]
SEVERITY_CHOICES = [('warning', 'Warning'), ('critical', 'Critical')]


class BackupAlert(models.Model):
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='backup_alerts',
                                     help_text='Customer the alert concerns; empty = MSP-wide / unmapped.')
    # Empty for customer-level alerts that no single connection raises
    # (unprotected device, failed restore test).
    connection = models.ForeignKey(BackupConnection, on_delete=models.CASCADE, null=True, blank=True,
                                   related_name='alerts')
    job = models.ForeignKey(BackupJob, on_delete=models.CASCADE, null=True, blank=True, related_name='alerts')
    replication = models.ForeignKey(BackupReplication, on_delete=models.CASCADE, null=True, blank=True,
                                    related_name='alerts')
    asset = models.ForeignKey('assets.Asset', on_delete=models.CASCADE, null=True, blank=True, related_name='+')
    system = models.ForeignKey(ProtectedSystem, on_delete=models.CASCADE, null=True, blank=True,
                               related_name='alerts')
    repository = models.ForeignKey(BackupRepository, on_delete=models.CASCADE, null=True, blank=True,
                                   related_name='alerts')
    kind = models.CharField(max_length=20, choices=ALERT_KINDS)
    severity = models.CharField(max_length=10, choices=SEVERITY_CHOICES, default='warning')
    status = models.CharField(max_length=15, choices=ALERT_STATUS_CHOICES, default=ALERT_OPEN)
    title = models.CharField(max_length=300)
    detail = models.TextField(blank=True)
    dedup_key = models.CharField(max_length=300)
    first_seen_at = models.DateTimeField(default=timezone.now)
    last_seen_at = models.DateTimeField(default=timezone.now)
    occurrences = models.PositiveIntegerField(default=1)
    acknowledged_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                        blank=True, related_name='+')
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    ticket = models.ForeignKey('psa.Ticket', on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='+')
    # How it ended: 'cleared' (condition gone), 'backup_succeeded' (a later
    # successful backup), 'technician' (a recorded decision).
    resolution = models.CharField(max_length=20, blank=True)
    resolved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    resolution_note = models.CharField(max_length=500, blank=True)

    class Meta:
        ordering = ['-last_seen_at']
        constraints = [
            # One live alert per (connection, key): a re-poll updates it.
            models.UniqueConstraint(fields=['connection', 'dedup_key'],
                                    condition=Q(status__in=['open', 'acknowledged']),
                                    name='uniq_bm_live_alert'),
            # Customer-level alerts (no connection): one live per customer + key.
            models.UniqueConstraint(fields=['organization', 'dedup_key'],
                                    condition=Q(status__in=['open', 'acknowledged'], connection__isnull=True),
                                    name='uniq_bm_live_customer_alert'),
        ]
        indexes = [models.Index(fields=['organization', 'status'])]

    def __str__(self):
        return self.title

    @property
    def is_live(self):
        return self.status != ALERT_RESOLVED
