"""Security (116.17) and Backup & DR (116.18) sections and verifiable records."""
from . import backup_dr_section, secbak_access, security_profile
from .sections import register_section
from .verification import register_verifiable


def _security_check(request, obj):
    return secbak_access.can_edit_security(request, obj.organization)


def _backup_check(request, obj):
    return secbak_access.can_edit_backup(request, obj.organization)


def _register():
    from .models import BackupPlan, DisasterRecoveryPlan, SecurityControl

    register_verifiable(SecurityControl, lambda c: c.organization, 'Security control record',
                        edit_perm=secbak_access.SECURITY_EDIT_PERM, default_frequency_days=365,
                        object_check=_security_check)
    register_verifiable(BackupPlan, lambda p: p.organization, 'Backup plan',
                        edit_perm=secbak_access.BACKUP_EDIT_PERM, default_frequency_days=180,
                        object_check=_backup_check)
    register_verifiable(DisasterRecoveryPlan, lambda p: p.organization, 'DR plan',
                        edit_perm=secbak_access.BACKUP_EDIT_PERM, default_frequency_days=365,
                        object_check=_backup_check)

    register_section('security', 'Security', 'fa-shield-halved', 'customer360/_section_security.html', order=96,
                     visible=security_profile.visible, context=security_profile.section_context,
                     group='operations')
    register_section('backup', 'Backup & DR', 'fa-life-ring', 'customer360/_section_backup.html', order=97,
                     visible=backup_dr_section.visible, context=backup_dr_section.section_context,
                     group='operations')


_register()
