"""Security classification policy rows (roadmap 151.7, ARCHITECTURE §1.3, §4.1).

One row per (customer, classification); the customer is NULL for the global
row. ``settings`` holds policy field values (only the names in
``vault.classification.POLICY_FIELDS`` are read; anything else is ignored),
``mandatory_fields`` (global rows only) lists the fields a customer row may
not relax. Saving or deleting a row bumps the vault policy generation, so the
change applies on the next request on every worker.

No secret value is ever stored here.
"""
from __future__ import annotations

from django.conf import settings as django_settings
from django.db import models
from django.db.models.signals import post_delete, post_save

from core.models import Organization

CLASSIFICATION_CHOICES = [
    ('standard', 'Standard'),
    ('sensitive', 'Sensitive'),
    ('privileged', 'Privileged'),
    ('critical', 'Critical'),
]


class VaultClassificationPolicy(models.Model):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='+', help_text='Empty for the install-wide policy.')
    classification = models.CharField(max_length=16, choices=CLASSIFICATION_CHOICES)
    settings = models.JSONField(default=dict, blank=True)
    mandatory_fields = models.JSONField(default=list, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name='+')

    class Meta:
        db_table = 'vault_classification_policy'
        verbose_name = 'Vault classification policy'
        verbose_name_plural = 'Vault classification policies'
        constraints = [
            models.UniqueConstraint(fields=['organization', 'classification'],
                                    name='uniq_vault_class_policy_org'),
            models.UniqueConstraint(fields=['classification'], condition=models.Q(organization__isnull=True),
                                    name='uniq_vault_class_policy_global'),
        ]

    def __str__(self):
        scope = self.organization_id and f'customer {self.organization_id}' or 'global'
        return f'{self.classification} policy ({scope})'


def _bump_on_change(sender, using=None, **kwargs):
    from .generation import bump_policy_generation
    bump_policy_generation(using=using)


post_save.connect(_bump_on_change, sender=VaultClassificationPolicy, dispatch_uid='vault_policy_gen_save_class')
post_delete.connect(_bump_on_change, sender=VaultClassificationPolicy, dispatch_uid='vault_policy_gen_del_class')
