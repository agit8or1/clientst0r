"""Versions of the policy profiles and which one applies where (158)."""
from django.conf import settings
from django.db import models

from core.models import Organization


class StandardVersion(models.Model):
    """One version of a profile as data. The document never changes after it is
    stored, so an old result can be reproduced with the version it names."""
    PROPOSED, ACTIVE, SUPERSEDED, REJECTED = 'proposed', 'active', 'superseded', 'rejected'
    STATUSES = ((PROPOSED, 'Waiting for review'), (ACTIVE, 'In use'), (SUPERSEDED, 'Replaced'), (REJECTED, 'Rejected'))
    ORIGINS = (('bundled', 'Came with a Clientst0r release'), ('imported', 'Imported by an administrator'))

    key = models.CharField(max_length=60)
    version = models.CharField(max_length=40)
    title = models.CharField(max_length=300)
    document = models.JSONField()
    sha256 = models.CharField(max_length=64)
    origin = models.CharField(max_length=10, choices=ORIGINS)
    status = models.CharField(max_length=12, choices=STATUSES, default=PROPOSED)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    note = models.CharField(max_length=300, blank=True)

    class Meta:
        db_table = 'crypto_security_standard'
        ordering = ['key', '-created_at', '-pk']
        constraints = [models.UniqueConstraint(fields=['key', 'sha256'], name='crypto_standard_unique')]
        indexes = [models.Index(fields=['key', 'status'], name='crypto_standard_state')]

    def __str__(self):
        return f'{self.title}, {self.version}'


class ProfileChoice(models.Model):
    """The profile a customer is compared with; customer 0 is the default."""
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, null=True, blank=True, related_name='+')
    organization_key = models.PositiveBigIntegerField(default=0, unique=True, editable=False)
    profile_key = models.CharField(max_length=60)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+',
                                   editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'crypto_security_profile_choice'

    def save(self, *args, **kwargs):
        self.organization_key = self.organization_id or 0
        super().save(*args, **kwargs)


class SourceCheck(models.Model):
    """Whether an official page behind a policy still reads as before. It only
    tells people to look; it never changes a policy."""
    SAME, CHANGED, FAILED = 'same', 'changed', 'failed'
    STATUSES = ((SAME, 'No change seen'), (CHANGED, 'Changed, please read it'), (FAILED, 'Could not be read'))

    url = models.CharField(max_length=300, unique=True)
    status = models.CharField(max_length=8, choices=STATUSES)
    digest = models.CharField(max_length=64, blank=True)
    tried_at = models.DateTimeField()
    read_at = models.DateTimeField(null=True, blank=True)
    changed_at = models.DateTimeField(null=True, blank=True)
    seen_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    seen_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'crypto_security_source_check'
        ordering = ['url']
        verbose_name = 'check of an official source'

    def __str__(self):
        return self.url
