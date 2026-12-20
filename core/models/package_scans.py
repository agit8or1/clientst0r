"""System and Python package scans, system warning notifications.

core.models.package_scans: moved verbatim from core/models.py (roadmap 153.71).
"""
from django.db import models


# ============================================================================
# System Package Scanning
# ============================================================================

class SystemPackageScan(models.Model):
    """
    Store results from system package vulnerability scans.
    Tracks OS package updates and security vulnerabilities.
    """
    scan_date = models.DateTimeField(auto_now_add=True)
    package_manager = models.CharField(
        max_length=50,
        help_text="Package manager used (apt, yum, dnf, pacman)"
    )
    total_packages = models.IntegerField(default=0)
    upgradeable_packages = models.IntegerField(default=0)
    security_updates = models.IntegerField(default=0)
    scan_data = models.JSONField(
        default=dict,
        help_text="Full scan results including package details"
    )

    class Meta:
        db_table = 'system_package_scans'
        ordering = ['-scan_date']
        indexes = [
            models.Index(fields=['-scan_date']),
        ]

    def __str__(self):
        return f"Scan {self.scan_date.strftime('%Y-%m-%d %H:%M')} - {self.security_updates} security updates"

    @property
    def has_security_updates(self):
        """Check if security updates are available"""
        return self.security_updates > 0

    @property
    def security_status(self):
        """Get security status as color/label"""
        if self.security_updates == 0:
            return 'success', 'Secure'
        elif self.security_updates < 5:
            return 'warning', 'Low Risk'
        elif self.security_updates < 20:
            return 'danger', 'Medium Risk'
        else:
            return 'danger', 'High Risk'


class PythonPackageScan(models.Model):
    """
    Store results from Python dependency vulnerability scans (pip-audit).
    Tracks installed Python packages and known CVEs.
    """
    scan_date = models.DateTimeField(auto_now_add=True)
    total_packages = models.IntegerField(default=0)
    vulnerable_packages = models.IntegerField(default=0, help_text='Distinct packages with at least one vuln')
    total_vulnerabilities = models.IntegerField(default=0, help_text='Total vuln findings (a package can have multiple)')
    critical_count = models.IntegerField(default=0)
    high_count = models.IntegerField(default=0)
    medium_count = models.IntegerField(default=0)
    low_count = models.IntegerField(default=0)
    unknown_count = models.IntegerField(default=0)
    scan_succeeded = models.BooleanField(default=True)
    scan_error = models.TextField(blank=True)
    scan_data = models.JSONField(
        default=dict,
        help_text='Full pip-audit results: list of {name, version, vulns: [{id, fix_versions, severity, summary}]}'
    )

    class Meta:
        db_table = 'python_package_scans'
        ordering = ['-scan_date']
        indexes = [
            models.Index(fields=['-scan_date']),
        ]

    def __str__(self):
        return f"Python scan {self.scan_date.strftime('%Y-%m-%d %H:%M')} — {self.total_vulnerabilities} vulns"

    @property
    def has_vulnerabilities(self):
        return self.total_vulnerabilities > 0

    @property
    def security_status(self):
        """Return (severity_class, label) tuple — same shape as SystemPackageScan."""
        if not self.scan_succeeded:
            return 'secondary', 'Scan failed'
        if self.critical_count > 0:
            return 'danger', 'Critical'
        if self.high_count > 0:
            return 'danger', 'High Risk'
        if self.medium_count > 0:
            return 'warning', 'Medium Risk'
        if self.low_count > 0 or self.unknown_count > 0:
            return 'warning', 'Low Risk'
        return 'success', 'Secure'

    @property
    def worst_severity(self):
        """Return the most severe severity present, or None."""
        if self.critical_count:
            return 'critical'
        if self.high_count:
            return 'high'
        if self.medium_count:
            return 'medium'
        if self.low_count:
            return 'low'
        if self.unknown_count:
            return 'unknown'
        return None


class SystemWarningNotification(models.Model):
    """
    Per-warning notification record. Used by the system_warnings_digest task
    to avoid emailing the same warning twice. Cleared/superseded when the
    underlying warning ID rotates (e.g. a new scan ID).
    """
    warning_id = models.CharField(
        max_length=200,
        unique=True,
        help_text='Stable warning id from system_warnings.collect_system_warnings()',
    )
    severity = models.CharField(max_length=20)
    title = models.TextField()
    notified_at = models.DateTimeField(auto_now_add=True)
    recipients_count = models.IntegerField(default=0)

    class Meta:
        db_table = 'system_warning_notifications'
        ordering = ['-notified_at']
        indexes = [
            models.Index(fields=['-notified_at']),
        ]

    def __str__(self):
        return f"{self.severity}: {self.warning_id}"
