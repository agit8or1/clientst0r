"""The published installer password is never accepted.

Until v3.17.895, install.sh created the superuser ``admin`` with a fixed
password that was printed by the installer and written in the public install
documentation. Any install where nobody changed it could be signed into by
anyone who could reach the sign-in page. A forced change at first sign-in would
not help: whoever signs in first, owner or attacker, sets the new password.

So the published value is refused outright:

* ``RefusePublishedPasswordBackend`` sits right after the Axes backend in
  AUTHENTICATION_BACKENDS. Every sign-in path (staff sign-in, customer portal,
  mobile API, Connect) goes through ``django.contrib.auth.authenticate``; when
  the submitted password is the published value it raises PermissionDenied,
  which makes ``authenticate`` stop and return None for every backend. The
  submitted value is compared with the constant, not with any account, so the
  refusal says nothing about whether the account exists or what its password
  is. Axes still counts the attempt.
* ``PublishedPasswordValidator`` (AUTH_PASSWORD_VALIDATORS) stops it being set
  again through any form that validates passwords.

The owner of an install still on that password resets it from the server
shell (``python manage.py changepassword <username>``), which proves server
access. New installs get a random password from install.sh.
"""
from __future__ import annotations

import hmac
import logging

from django.core.exceptions import PermissionDenied, ValidationError

logger = logging.getLogger('core')

# Kept here only to refuse them: the value install.sh set before v3.17.895, and the example value the
# Docker guide (docker/README.md) showed for DJANGO_SUPERUSER_PASSWORD, which may have been copied.
PUBLISHED_PASSWORDS = ('ChangeMe123!', 'secure-admin-password')

REQUEST_FLAG = '_published_password_refused'

REFUSED_MESSAGE = (
    'This password is the former installer default, which was published and can no longer be used to sign in. '
    'An administrator with access to the server can set a new password with: '
    'python manage.py changepassword <username>'
)


def is_published(password) -> bool:
    if not isinstance(password, str) or not password:
        return False
    given = password.encode('utf-8')
    found = False
    for value in PUBLISHED_PASSWORDS:
        # Constant time, and every value is compared.
        found |= hmac.compare_digest(given, value.encode('utf-8'))
    return found


class RefusePublishedPasswordBackend:
    """Authenticates nobody. Raises PermissionDenied for the published password
    so no later backend is asked."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        if password is not None and is_published(password):
            if request is not None:
                setattr(request, REQUEST_FLAG, True)
            # The username is not logged: it may be a mistyped password.
            logger.warning('Sign-in refused: the former published installer password was submitted.')
            raise PermissionDenied('published installer password')
        return None

    # Deliberately no get_user(): this backend never signs anyone in, and a
    # backend with get_user() could be picked by code that chooses "the first
    # backend able to load a user" (e.g. django.test.Client.force_login).


class PublishedPasswordValidator:
    def validate(self, password, user=None):
        if is_published(password):
            raise ValidationError(
                'This password was published as the installer default and cannot be used.',
                code='published_password',
            )

    def get_help_text(self):
        return 'Your password cannot be the former published installer default.'
