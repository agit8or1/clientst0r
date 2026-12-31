"""What a customer's inventory looked like at an assessment (158). Never changed afterwards."""
from django.conf import settings
from django.db import models

from core.models import Organization


class SnapshotContent(models.Model):
    """The records of one moment. Snapshots with the same content share a row."""
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='+')
    sha256 = models.CharField(max_length=64)
    rows = models.JSONField(help_text='One list per record, in the order of snapshots.FIELDS.')

    class Meta:
        db_table = 'crypto_security_snapshot_content'
        constraints = [models.UniqueConstraint(fields=['organization', 'sha256'], name='crypto_snapshot_content')]


class Snapshot(models.Model):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='+')
    content = models.ForeignKey(SnapshotContent, on_delete=models.CASCADE, related_name='+')
    taken_at = models.DateTimeField()
    taken_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    # The policy the results were judged by; its document is kept in StandardVersion.
    profile_key = models.CharField(max_length=60)
    profile_title = models.CharField(max_length=300)
    profile_version = models.CharField(max_length=40)
    figures = models.JSONField()

    class Meta:
        db_table = 'crypto_security_snapshot'
        ordering = ['-taken_at', '-pk']
        indexes = [models.Index(fields=['organization', 'taken_at'], name='crypto_snapshot_time')]

    def __str__(self):
        return f'{self.taken_at:%Y-%m-%d %H:%M}'
