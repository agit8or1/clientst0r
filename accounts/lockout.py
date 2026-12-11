"""
Administrative lockout protection (117.2).

Only superusers manage users, restore access (accounts.authz_review) and
assign global roles, so the install must always keep at least one active
superuser. Any change that would deactivate, demote or delete the last one
is refused, whatever path makes it (user pages, Django admin, LDAP / Azure
sync, imports, shell): accounts.signals calls `check_user_change` before a
User is saved and `check_user_delete` before one is deleted.

Break-glass recovery stays local: `manage.py createsuperuser` on the server.
"""
from __future__ import annotations

from django.core.exceptions import ValidationError

MESSAGE = ('This is the last active superuser: keep at least one active superuser so users and permissions '
           'can still be managed. Make another account a superuser first.')


class LastAdministratorError(ValidationError):
    pass


def _other_active_superusers(user_pk):
    from django.contrib.auth.models import User
    return User.objects.filter(is_active=True, is_superuser=True).exclude(pk=user_pk).exists()


def would_remove_last_superuser(user_pk, was_active_superuser, is_active, is_superuser) -> bool:
    if not was_active_superuser or (is_active and is_superuser):
        return False
    return not _other_active_superusers(user_pk)


def check_user_change(instance, before):
    """Raise LastAdministratorError when saving `instance` (whose stored
    values are `before`: {'is_active', 'is_superuser'}) would leave no active
    superuser."""
    if not before:
        return
    was = bool(before.get('is_active')) and bool(before.get('is_superuser'))
    if would_remove_last_superuser(instance.pk, was, bool(instance.is_active), bool(instance.is_superuser)):
        _record_refusal(instance, 'change')
        raise LastAdministratorError(MESSAGE)


def check_user_delete(instance):
    from django.contrib.auth.models import User
    stored = User.objects.filter(pk=instance.pk).values('is_active', 'is_superuser').first()
    if stored and stored['is_active'] and stored['is_superuser'] and not _other_active_superusers(instance.pk):
        _record_refusal(instance, 'delete')
        raise LastAdministratorError(MESSAGE)


def _record_refusal(instance, what):
    from . import role_audit
    role_audit.record('account.lockout_refused', target_type='user', target_id=instance.pk,
                      target_repr=getattr(instance, 'username', ''), success=False,
                      extra={'change': what})
