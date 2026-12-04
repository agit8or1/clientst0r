"""116.18 Backup and disaster recovery profile.

Monitoring data (jobs, runs, repositories, restore tests) stays in
`backup_monitoring` and is read from there, never copied:

* `BackupPlan` documents what the customer's backup should be: provider (a
  customer vendor account and/or a backup_monitoring connection), the
  protected systems (assets), schedule, retention, offsite, immutable,
  encryption and replication. `expected_frequency_hours` is what coverage
  checks monitoring data against (customer360.backup_coverage).
* `DisasterRecoveryPlan` with `RecoveryObjective` rows: per critical system
  its RTO / RPO, recovery order and procedure document.
* Restore tests are `backup_monitoring.RestoreTest` rows, so the backup
  module's restore-test list and "restore test overdue" alerts see them.
  `RestoreTestDetail` adds only what that table lacks (asset, duration,
  evidence document, plan) — one-to-one, nothing repeated.
"""
from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from core.models import BaseModel, Organization
from core.utils import OrganizationManager


class BackupPlan(BaseModel):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='c360_backup_plans')
    name = models.CharField(max_length=200, help_text='e.g. "Nightly server backup" or "Microsoft 365 backup"')
    vendor_account = models.ForeignKey(
        'customer360.CustomerVendorAccount', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        help_text="Backup provider from the customer's vendor accounts")
    backup_connection = models.ForeignKey(
        'backup_monitoring.BackupConnection', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        help_text='Backup monitoring source that reports these backups, if any')
    provider_name = models.CharField(max_length=200, blank=True,
                                     help_text='Product or platform, when no vendor account is linked')
    protected_assets = models.ManyToManyField('assets.Asset', blank=True, related_name='c360_backup_plans',
                                              help_text='Systems this plan protects')
    schedule = models.CharField(max_length=255, blank=True, help_text='e.g. "Daily 01:00, hourly snapshots 08–18"')
    expected_frequency_hours = models.PositiveIntegerField(
        default=26, validators=[MinValueValidator(1), MaxValueValidator(24 * 366)],
        help_text='Longest acceptable time between successful backups. Monitoring data older than this '
                  'shows as stale, not as covered.')
    retention = models.CharField(max_length=255, blank=True, help_text='e.g. "30 daily, 12 monthly, 7 yearly"')
    offsite = models.BooleanField(null=True, blank=True, help_text='A copy is kept offsite')
    offsite_location = models.CharField(max_length=255, blank=True)
    immutable = models.BooleanField(null=True, blank=True, help_text='Backups are immutable / write-once')
    encrypted = models.BooleanField(null=True, blank=True, help_text='Backups are encrypted')
    replication = models.BooleanField(null=True, blank=True, help_text='Backups are replicated to a second target')
    replication_target = models.CharField(max_length=255, blank=True)
    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True, help_text='Retired plans are kept as history')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', editable=False)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', editable=False)

    objects = OrganizationManager()

    class Meta:
        db_table = 'customer360_backup_plans'
        ordering = ['-is_active', 'name']
        indexes = [models.Index(fields=['organization', 'is_active'], name='c360_bkplan_org_act')]

    def __str__(self):
        return self.name

    @property
    def provider_label(self):
        if self.vendor_account_id:
            return str(self.vendor_account.vendor)
        if self.backup_connection_id:
            return str(self.backup_connection)
        return self.provider_name


class DisasterRecoveryPlan(BaseModel):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='c360_dr_plans')
    name = models.CharField(max_length=200, default='Disaster recovery plan')
    dr_location = models.CharField(max_length=255, blank=True,
                                   help_text='Where systems are recovered (DR site, cloud region, provider)')
    dr_site = models.ForeignKey('locations.Location', on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='+', help_text='DR site, when it is one of the documented locations')
    activation_criteria = models.TextField(blank=True, help_text='When and by whom the plan is invoked')
    procedure_document = models.ForeignKey('docs.Document', on_delete=models.SET_NULL, null=True, blank=True,
                                           related_name='+', help_text='DR runbook')
    bcp_document = models.ForeignKey('docs.Document', on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='+', help_text='Business continuity plan')
    emergency_contacts = models.ManyToManyField('assets.Contact', blank=True, related_name='c360_dr_plans')
    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', editable=False)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', editable=False)

    objects = OrganizationManager()

    class Meta:
        db_table = 'customer360_dr_plans'
        ordering = ['-is_active', 'name']
        indexes = [models.Index(fields=['organization', 'is_active'], name='c360_drplan_org_act')]

    def __str__(self):
        return self.name


class RecoveryObjective(BaseModel):
    """RTO / RPO and recovery order for one critical system of a DR plan."""
    plan = models.ForeignKey(DisasterRecoveryPlan, on_delete=models.CASCADE, related_name='objectives')
    asset = models.ForeignKey('assets.Asset', on_delete=models.CASCADE, related_name='c360_recovery_objectives')
    rto_minutes = models.PositiveIntegerField(null=True, blank=True, help_text='Recovery time objective (minutes)')
    rpo_minutes = models.PositiveIntegerField(null=True, blank=True, help_text='Recovery point objective (minutes)')
    recovery_order = models.PositiveSmallIntegerField(default=10, help_text='Lower numbers are recovered first')
    procedure_document = models.ForeignKey('docs.Document', on_delete=models.SET_NULL, null=True, blank=True,
                                           related_name='+', help_text='Recovery procedure for this system')
    notes = models.TextField(blank=True)

    class Meta:
        db_table = 'customer360_recovery_objectives'
        ordering = ['plan', 'recovery_order', 'pk']
        constraints = [models.UniqueConstraint(fields=['plan', 'asset'], name='c360_recobj_plan_asset')]

    def __str__(self):
        return f'{self.asset} in {self.plan}'


class RestoreTestDetail(models.Model):
    """What Customer 360 adds to a backup_monitoring.RestoreTest."""
    restore_test = models.OneToOneField('backup_monitoring.RestoreTest', on_delete=models.CASCADE,
                                        related_name='c360_detail')
    asset = models.ForeignKey('assets.Asset', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    backup_plan = models.ForeignKey(BackupPlan, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='restore_tests')
    duration_minutes = models.PositiveIntegerField(null=True, blank=True)
    evidence_document = models.ForeignKey('docs.Document', on_delete=models.SET_NULL, null=True, blank=True,
                                          related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'customer360_restore_test_details'

    def __str__(self):
        return f'Details of restore test {self.restore_test_id}'
