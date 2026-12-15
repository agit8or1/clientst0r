"""119.29 runtime coordination of threat intelligence work (no customer data).

IntelDataStamp   one row; its generation is bumped whenever intelligence data
                 is ingested or correlated, so cached dashboard results of every
                 worker process are dropped at once (threat_exposure.ti_cache).
IntelJobLease    one row per running background job: a slot number (unique,
                 below the configured concurrency) and the task (unique, so one
                 job of a kind runs at a time). Stale leases expire.
"""
from django.db import models


class IntelDataStamp(models.Model):
    generation = models.PositiveBigIntegerField(default=0)
    bumped_at = models.DateTimeField(null=True, blank=True)
    reason = models.CharField(max_length=60, blank=True)

    class Meta:
        verbose_name = 'threat intelligence data stamp'

    def __str__(self):
        return f'generation {self.generation}'


class IntelJobLease(models.Model):
    slot = models.PositiveSmallIntegerField(unique=True)
    task = models.CharField(max_length=60, unique=True)
    started_at = models.DateTimeField()
    expires_at = models.DateTimeField()

    class Meta:
        ordering = ['slot']

    def __str__(self):
        return f'{self.task} (slot {self.slot})'
