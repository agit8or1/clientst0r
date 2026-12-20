"""Password reuse check results (roadmap 151.20).

One row per administrator-started reuse check: which customers it covered and,
per customer, how many entries were read, how many share their password with
another entry of the same customer, and the groups of entry ids that share one.
Equality only: no password, hash, digest or other value derived from a secret
is ever stored (the comparison keys are HMACs under a random key that lives
only in the memory of the request that ran the check).
"""
from __future__ import annotations

from django.conf import settings
from django.db import models


class VaultPasswordHealthCheck(models.Model):
    at = models.DateTimeField(auto_now_add=True, db_index=True)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                           related_name='+')
    install_wide = models.BooleanField(default=False, help_text='Covered every customer.')
    organization_ids = models.JSONField(default=list, blank=True, help_text='Customers covered (ids).')
    results = models.JSONField(
        default=dict, blank=True,
        help_text='{customer id: {"checked": n, "reused": n, "groups": [[entry ids], ...]}}; ids and counts only.')
    refused = models.JSONField(default=dict, blank=True, help_text='{refusal code: count} (lockdown, host-proof, ...).')
    unreadable = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = 'vault_password_health_checks'
        ordering = ['-at', '-id']

    def __str__(self):
        return f'password reuse check {self.pk} {self.at:%Y-%m-%d %H:%M}'
