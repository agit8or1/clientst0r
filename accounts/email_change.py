"""Confirming an account's own e-mail change (117.175).

The account address decides more than where mail goes: a customer user sees
the tickets whose requester has that address (psa.visibility.own_tickets_q).
So an address a user enters for themselves counts only once a link sent to
it was opened by the same signed-in user, and never while another account
uses it. Protected accounts (tech_access.services.email_is_protected) keep
their stricter rule, a second administrator's approval.

The pending change lives in the signed link, not in the database: it names
the account, the address it had and the new one, and stops working after a
day or as soon as the address changes.
"""
from __future__ import annotations

import logging

from django.contrib.auth import get_user_model
from django.core import signing
from django.core.mail import send_mail
from django.urls import reverse

logger = logging.getLogger('accounts')

SALT = 'accounts.email_change'
MAX_AGE = 24 * 60 * 60
MAX_LINKS_PER_HOUR = 5


def make_token(user, new_email):
    return signing.dumps({'u': user.pk, 'o': (user.email or '').lower(), 'n': new_email}, salt=SALT, compress=True)


def read_token(user, token):
    """The new address in a link that is valid for `user` right now, else ''."""
    try:
        data = signing.loads(token or '', salt=SALT, max_age=MAX_AGE)
    except signing.BadSignature:
        return ''
    if data.get('u') != user.pk or data.get('o') != (user.email or '').lower():
        return ''
    return data.get('n') or ''


def address_taken(user, address):
    return get_user_model().objects.filter(email__iexact=address).exclude(pk=user.pk).exists()


def send_link(user, new_email, request):
    """Send the confirmation link to the new address. '' or why it was not sent."""
    from core.shared_counter import hit
    if hit(f'email_change:{user.pk}', 3600) > MAX_LINKS_PER_HOUR:
        return 'Too many address changes were requested. Try again in an hour.'
    url = request.build_absolute_uri(reverse('accounts:email_change_confirm', args=[make_token(user, new_email)]))
    try:
        send_mail('Confirm your new e-mail address',
                  f'Hello {user.first_name or user.username},\n\n'
                  f'Open this link while signed in to use this address for your account:\n\n{url}\n\n'
                  'The link works for 24 hours. If you did not ask for this, ignore this message.\n',
                  None, [new_email], fail_silently=False)
    except Exception as exc:
        logger.warning('e-mail change link not sent for user %s: %s', user.pk, type(exc).__name__)
        return 'The confirmation e-mail could not be sent. Ask your administrator to change the address.'
    return ''


def apply_change(user, token, request):
    """Make the confirmed address the account's own. '' or why it was refused."""
    from audit.models import AuditLog
    from tech_access.services import email_is_protected
    new_email = read_token(user, token)
    if not new_email or email_is_protected(user):
        return 'This link is no longer valid. Change the address on your profile again.'
    # Said only to someone who can read that mailbox, so it reveals nothing new.
    if address_taken(user, new_email):
        return 'Another account already uses this address. Ask your administrator for help.'
    old = user.email or ''
    user.email = new_email
    user.save(update_fields=['email'])
    from core.client_ip import get_client_ip
    AuditLog.objects.create(user=user, username=user.get_username(), action='update', object_type='user',
                            object_id=user.pk, object_repr=user.get_username(), ip_address=get_client_ip(request),
                            description='Changed own e-mail address (confirmed by link)')
    if old:
        try:
            send_mail('Your e-mail address was changed',
                      f'Hello {user.first_name or user.username},\n\nThe e-mail address of your account was '
                      'changed. If this was not you, tell your administrator right away.\n',
                      None, [old], fail_silently=False)
        except Exception as exc:
            logger.warning('e-mail change notice not sent for user %s: %s', user.pk, type(exc).__name__)
    return ''
