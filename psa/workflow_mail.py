"""The workflow step "E-mail a technician" through the delivery outbox
(roadmap 91.11).

`store` writes the message to `core.delivery_outbox` (kind `workflow_email`)
in the transaction of the step, `deliver_outbox_row` sends it after commit.

What commits together
  A continued branch (after a wait, an approval or a retry): the stored
  message and the step's progress mark, in one transaction. A worker that dies
  before that commit leaves neither, one that dies after it leaves both, so
  running the step again never stores a second message.
  The first pass of a rule keeps no progress and is never resumed: the message
  commits with the ticket change when that runs in a transaction, otherwise on
  its own. One case can still store it twice: a rule started by "Run another
  rule" on a first pass stores a message, a later step of that same rule cannot
  be stored, and the whole "Run another rule" step is tried again.

What is not promised
  Delivery is at least once. When a worker stops after the mail server took
  the message and before the row is marked delivered, it is sent again once
  the lease runs out. Every attempt carries the same Message-ID, so the copy
  can be recognised (many mail systems drop it).

The row holds ids and the rule's own text, never an address or ticket content:
recipient, access and ticket are read again when it is sent.
"""
from __future__ import annotations

import re
import smtplib

from django.conf import settings

KIND = 'workflow_email'
DEFAULT_DOMAIN = 'clientst0r.local'
_LABEL = r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
_DOMAIN = re.compile(rf'{_LABEL}(?:\.{_LABEL})*', re.IGNORECASE)


def store(ticket, user, action) -> str:
    """Store the message in the current transaction; returns the run log text.
    Raises TransientActionError when it could not be stored."""
    from core import delivery_outbox

    from .workflow_engine import TransientActionError
    row_id = delivery_outbox.enqueue(KIND, {
        'ticket_id': ticket.pk, 'organization_id': ticket.organization_id, 'user_id': user.pk,
        'subject': ' '.join(str(action.get('subject') or 'Workflow notification').split())[:150],
        'message': str(action.get('message') or '').strip()[:2000],
    })
    if row_id is None:
        raise TransientActionError(f'notify_user: the e-mail to {user.username} could not be stored')
    return f'e-mail to {user.username} handed to the delivery outbox (delivery {row_id})'


def message_id(row) -> str:
    """The same Message-ID for every attempt of one row. A domain setting that
    is not a plain host name is ignored (it would make the header invalid)."""
    domain = str(getattr(settings, 'PSA_OUTBOUND_MESSAGE_ID_DOMAIN', None) or '').strip()
    if len(domain) > 253 or not _DOMAIN.fullmatch(domain):
        domain = DEFAULT_DOMAIN
    return f'<workflow-{row.event_id.hex}@{domain}>'


def _target(payload):
    """(ticket, recipient) as they are now; Cancel when the message must not go out."""
    from django.contrib.auth.models import User

    from core.delivery_outbox import Cancel

    from .models import Ticket
    from .workflow_engine import ActionSkipped, check_recipient
    ticket = Ticket.objects.select_related('organization').filter(pk=payload.get('ticket_id')).first()
    if ticket is None:
        raise Cancel('The ticket was deleted.')
    if ticket.organization_id != payload.get('organization_id'):
        raise Cancel('The ticket now belongs to another customer.')
    user = User.objects.filter(pk=payload.get('user_id')).first()
    if user is None:
        raise Cancel('The recipient was deleted.')
    try:
        check_recipient(ticket, user)
    except ActionSkipped as exc:
        raise Cancel(str(exc)) from exc
    return ticket, user


def _sender():
    """(connection, from address): Settings -> Email when it is set up, else
    Django's own mail settings (a mail server on this host), as before."""
    from core.delivery_outbox import Retry
    from core.mailer import default_from_email, get_smtp_connection
    from core.models import SystemSetting
    conf = SystemSetting.get_settings()
    if not conf.smtp_enabled or not conf.smtp_host:
        return None, getattr(settings, 'DEFAULT_FROM_EMAIL', None) or 'noreply@localhost'
    connection = get_smtp_connection(conf)
    if connection is None:
        raise Retry('Could not connect to the e-mail server.')
    return connection, default_from_email(conf)


def _refused(exc) -> bool:
    """A definite no to this address or this message (5xx), not worth a retry."""
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return bool(exc.recipients) and all(code >= 500 for code, _text in exc.recipients.values())
    return isinstance(exc, smtplib.SMTPDataError) and exc.smtp_code >= 500


def deliver_outbox_row(row):
    """`core.delivery_outbox` handler for kind `workflow_email`."""
    from django.core.mail import EmailMessage

    from core.delivery_outbox import GiveUp, Retry

    from .notifications import _ticket_url
    payload = row.payload or {}
    ticket, user = _target(payload)
    connection, from_email = _sender()
    text = payload.get('message') or ''
    body = (f'{text}\n\n' if text else '') + (
        f'Ticket {ticket.ticket_number}: {ticket.subject}\nOpen it: {_ticket_url(ticket)}\n')
    mail = EmailMessage(subject=f'[{ticket.ticket_number}] {payload.get("subject") or "Workflow notification"}',
                        body=body, from_email=from_email, to=[user.email], connection=connection,
                        headers={'Message-ID': message_id(row)})
    try:
        sent = mail.send(fail_silently=False)
    except OSError as exc:  # SMTP errors, refused or reset connections, timeouts
        if _refused(exc):
            raise GiveUp(f'The mail server refused the message ({type(exc).__name__}).') from exc
        raise Retry(f'Sending failed ({type(exc).__name__}).') from exc
    if not sent:
        raise Retry('The mail server accepted no recipient.')
