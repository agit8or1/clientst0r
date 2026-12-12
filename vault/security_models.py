from django.db import models


class VaultState(models.Model):
    locked = models.BooleanField(default=False)
    generation = models.PositiveBigIntegerField(default=0)


class VaultEvent(models.Model):
    actor = models.BigIntegerField()
    tenant = models.BigIntegerField(null=True)
    entry = models.BigIntegerField(null=True)
    kind = models.CharField(max_length=32)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=['actor', 'at'], name='vault_event_actor_time')]
