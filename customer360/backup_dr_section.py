"""116.18 Backup & DR section on the customer page (?tab=backup)."""
from __future__ import annotations

from django.db.models import Prefetch, Q
from django.urls import reverse
from django.utils import timezone

from . import backup_coverage, secbak_access

RESTORE_TEST_ROWS = 25


def visible(request, org):
    """Cheap: memoized permission checks plus at most one exists()."""
    if not secbak_access.can_view_backup(request, org):
        return False
    if secbak_access.can_edit_backup(request, org):
        return True
    from core.models import Organization
    return Organization.objects.filter(pk=org.pk).filter(
        Q(c360_backup_plans__isnull=False) | Q(c360_dr_plans__isnull=False)).exists()


def restore_tests(org, limit=RESTORE_TEST_ROWS):
    """Restore test history of `org` from backup_monitoring (recorded here or
    on the backup monitoring pages), newest first, with Customer 360 details."""
    from backup_monitoring.models import RestoreTest
    return list(RestoreTest.objects.filter(organization=org)
                .select_related('system', 'verified_by', 'c360_detail', 'c360_detail__asset',
                                'c360_detail__evidence_document', 'c360_detail__backup_plan')[:limit])


def section_context(request, org):
    if not secbak_access.can_view_backup(request, org):
        return {}
    from .models import BackupPlan, DisasterRecoveryPlan, RecoveryObjective
    from .verification import verifications_for
    now = timezone.now()
    plans = list(BackupPlan.objects.filter(organization=org)
                 .select_related('vendor_account__vendor', 'backup_connection')
                 .prefetch_related('protected_assets'))
    dr_plans = list(DisasterRecoveryPlan.objects.filter(organization=org)
                    .select_related('dr_site', 'procedure_document', 'bcp_document')
                    .prefetch_related('emergency_contacts',
                                      Prefetch('objectives', queryset=RecoveryObjective.objects
                                               .select_related('asset', 'procedure_document'))))
    rows, truncated = backup_coverage.coverage(org, now)
    plan_v = verifications_for(plans, now) if plans else {}
    dr_v = verifications_for(dr_plans, now) if dr_plans else {}
    from core.feature_gates import feature_on
    return {
        'organization': org,
        'plans': [{'plan': p, 'v': plan_v.get(p.pk)} for p in plans],
        'dr_plans': [{'plan': p, 'v': dr_v.get(p.pk)} for p in dr_plans],
        'coverage_rows': rows,
        'coverage_gaps': backup_coverage.gaps(rows),
        'coverage_truncated': truncated,
        'covered_count': sum(1 for r in rows if r.covered),
        'restore_tests': restore_tests(org),
        'monitoring_on': feature_on('backup_monitoring_enabled'),
        'can_edit': secbak_access.can_edit_backup(request, org),
        'return_to': reverse('accounts:organization_detail', args=[org.pk]) + '?tab=backup',
    }
