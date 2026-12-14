"""
Emergency lockdown recovery code and rotation workflow (roadmap 151.14, WP-10).

  VaultLockdownRecoveryCode  one row (pk=1): the Argon2id hash of the lockdown
                             recovery code. The code itself is shown once when
                             it is generated and never stored, logged, audited
                             or put in a URL. Recovering a lockdown needs the
                             server console (manage.py vault_lockdown recover)
                             and this code.
  VaultRotationTask          one row per credential on a lockdown's review list
                             (disclosed in the 30 days before activation, or
                             while it was active): rotate it at the source,
                             then record that it was done. Clientst0r never
                             changes third-party passwords itself.

These are separate models (not fields on VaultSecuritySettings / VaultLockdown)
so the migration only creates tables: both of those models are created in an
unreleased migration, and the release check (scripts/check_migrations.py)
refuses AddField on them.
"""
from __future__ import annotations

from django.conf import settings as django_settings
from django.db import IntegrityError, models, transaction
from django.utils import timezone

USER_MODEL = django_settings.AUTH_USER_MODEL


class VaultLockdownRecoveryCode(models.Model):
    """The lockdown recovery code, as an Argon2id hash only (pk=1)."""
    VIA_CHOICES = [('console', 'Server console'), ('ui', 'Web interface')]

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    code_hash = models.CharField(max_length=255, help_text='Argon2id hash (argon2-cffi encoded form).')
    set_at = models.DateTimeField(default=timezone.now)
    set_by = models.ForeignKey(USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    set_via = models.CharField(max_length=10, choices=VIA_CHOICES, default='console')
    version = models.PositiveIntegerField(default=1, help_text='Counts code replacements.')

    class Meta:
        db_table = 'vault_lockdown_recovery_code'
        verbose_name = 'Vault lockdown recovery code'

    def __str__(self):
        return f'lockdown recovery code v{self.version}'


class VaultRotationTask(models.Model):
    """Rotate a credential at its source after a lockdown (ARCHITECTURE §7.5)."""
    STATUS_OPEN, STATUS_ROTATED, STATUS_NOT_NEEDED = 'open', 'rotated', 'not_needed'
    STATUS_CHOICES = [
        (STATUS_OPEN, 'Open'),
        (STATUS_ROTATED, 'Rotated'),
        (STATUS_NOT_NEEDED, 'Not needed'),
    ]

    lockdown = models.ForeignKey('vault.VaultLockdown', on_delete=models.CASCADE, related_name='rotation_tasks')
    password = models.ForeignKey('vault.Password', on_delete=models.DO_NOTHING, db_constraint=False,
                                 related_name='+')
    organization_id = models.BigIntegerField(null=True, blank=True, db_index=True,
                                             help_text='The credential\'s customer when the task was created.')
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=STATUS_OPEN, db_index=True)
    disclosure_count = models.PositiveIntegerField(default=0)
    last_disclosed_at = models.DateTimeField(null=True, blank=True)
    assigned_to = models.ForeignKey(USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    completed_by = models.ForeignKey(USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='+')
    completed_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = 'vault_rotation_task'
        ordering = ['status', '-last_disclosed_at', 'id']
        constraints = [
            models.UniqueConstraint(fields=['lockdown', 'password'], name='vault_rotation_task_uniq'),
        ]

    def __str__(self):
        return f'rotate password {self.password_id} (lockdown {self.lockdown_id}, {self.status})'


def get_recovery_code_row(using=None):
    return VaultLockdownRecoveryCode.objects.db_manager(using).filter(pk=1).first()


def save_recovery_code_hash(code_hash, *, user=None, via='console', using=None):
    """Insert or replace the single row. Returns it."""
    manager = VaultLockdownRecoveryCode.objects.db_manager(using)
    now = timezone.now()
    with transaction.atomic(using=manager.db):
        row = manager.select_for_update().filter(pk=1).first()
        if row is None:
            try:
                with transaction.atomic(using=manager.db):
                    return manager.create(pk=1, code_hash=code_hash, set_at=now, set_by=user, set_via=via)
            except IntegrityError:
                row = manager.get(pk=1)
        row.code_hash = code_hash
        row.set_at = now
        row.set_by = user
        row.set_via = via
        row.version = row.version + 1
        row.save(update_fields=['code_hash', 'set_at', 'set_by', 'set_via', 'version'])
        return row
