from django.conf import settings
from django.db import models


class ImportRun(models.Model):
    """One uploaded inventory file: previewed, then applied or discarded. The
    file itself is staged encrypted and deleted when the run ends; only its
    name, checksum and counts stay."""

    PREVIEW, QUEUED, RUNNING, DONE = 'preview', 'queued', 'running', 'done'
    DISCARDED, FAILED = 'discarded', 'failed'
    STATUSES = ((PREVIEW, 'Waiting for you'), (QUEUED, 'In the queue'), (RUNNING, 'Being imported'), (DONE, 'Imported'),
                (DISCARDED, 'Discarded'), (FAILED, 'Failed'))

    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+')
    source = models.CharField(max_length=20)
    filename = models.CharField(max_length=200)
    sha256 = models.CharField(max_length=64)
    stage_name = models.CharField(max_length=200, blank=True)
    options = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=20, choices=STATUSES, default=PREVIEW)
    counts = models.JSONField(default=dict, blank=True)
    note = models.CharField(max_length=300, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ('-created_at', '-pk')
        indexes = [models.Index(fields=('organization', '-created_at'), name='crypto_import_org'),
                   models.Index(fields=('status',), name='crypto_import_status')]

    def __str__(self):
        return self.filename
