"""
IMAP poller — converts inbound email to PSA tickets.

Designed for cron (every 5 minutes is the default poll_interval). For
each active EmailIngestionConfig:
  1. Connect via IMAP (SSL by default).
  2. Fetch UNREAD messages from the configured folder.
  3. For each message, in order:
       (a) Match In-Reply-To against an existing EmailMessage.message_id
           in the same organization — append the body as a public reply
           comment (Phase 10.1).
       (b) Walk the References chain right-to-left and try the same
           org-scoped Message-ID lookup (Phase 10.1).
       (c) Subject-regex fallback — if `subject_ticket_pattern` matches a
           ticket number we own, append a comment.
       (d) Otherwise create a new Ticket with source='email'.
       Either way, persist an EmailMessage row capturing headers so the
       NEXT inbound reply can thread cleanly.
  4. Mark the message as Seen.

Errors per config are stored on the config row; one bad config doesn't
break the others.
"""
from __future__ import annotations

import email
import logging
import re
from email.header import decode_header
from email.utils import getaddresses

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from core.address_match import same_address
from psa.email_parsing import (
    clean_reply_body, detect_auto_responder, parse_authentication_results,
    sanitize_html, spam_keyword_score,
)
from psa.models import (
    EmailIngestionConfig, EmailMessage, EmailRoutingRule, Ticket,
    TicketAttachment, TicketComment, TicketStatus,
)


from psa.subject_pattern import PatternError, compile_pattern, find_ticket_number

logger = logging.getLogger('psa.email_ingest')


def _decode(s) -> str:
    if not s:
        return ''
    if isinstance(s, bytes):
        try:
            return s.decode('utf-8', errors='replace')
        except Exception:
            return str(s)
    return str(s)


def _decode_header(s: str) -> str:
    if not s:
        return ''
    try:
        parts = decode_header(s)
        decoded = []
        for text, charset in parts:
            if isinstance(text, bytes):
                decoded.append(text.decode(charset or 'utf-8', errors='replace'))
            else:
                decoded.append(text)
        return ''.join(decoded)
    except Exception:
        return _decode(s)


def _addresses(msg, *headers) -> list[str]:
    """The addresses in these headers. They are read before anything is
    decoded: an encoded name can hold brackets and commas that would otherwise
    move or hide the real address (117.186)."""
    raw = [str(value) for name in headers for value in msg.get_all(name, [])]
    return [addr for _, addr in getaddresses(raw) if addr]


def _sender(msg) -> tuple[str, str]:
    """(name, address) of the sender; empty when it is not exactly one."""
    raw = [str(value) for value in msg.get_all('From', [])]
    found = [pair for pair in getaddresses(raw) if '@' in pair[1]]
    if len(raw) != 1 or len(found) != 1 or '<@' in raw[0]:
        return '', ''
    return _decode_header(found[0][0]).strip(), found[0][1]


def _extract_bodies(msg) -> tuple[str, str]:
    """
    Return (text_body, html_body). Either may be empty. Phase 10.2 will
    swap the crude regex-strip for real HTML sanitization.
    """
    text_body = ''
    html_body = ''
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            disp = str(part.get('Content-Disposition') or '')
            if 'attachment' in disp.lower():
                continue
            payload = part.get_payload(decode=True) or b''
            charset = part.get_content_charset() or 'utf-8'
            decoded = payload.decode(charset, errors='replace')
            if ctype == 'text/plain' and not text_body:
                text_body = decoded
            elif ctype == 'text/html' and not html_body:
                html_body = decoded
    else:
        payload = msg.get_payload(decode=True) or b''
        charset = msg.get_content_charset() or 'utf-8'
        decoded = payload.decode(charset, errors='replace')
        if (msg.get_content_type() or '').lower() == 'text/html':
            html_body = decoded
        else:
            text_body = decoded

    if not text_body and html_body:
        text_body = re.sub(r'<[^>]+>', '', html_body)  # Phase 10.2 → psa.email_parsing.sanitize_html (nh3)
    return text_body, html_body


def _extract_text_body(msg) -> str:
    """Compatibility shim — preserves the v3.17.166 callable signature."""
    text, _ = _extract_bodies(msg)
    return text


def _ingest_attachments(msg, *, ticket, comment) -> tuple[int, int]:
    """
    Walk ``msg`` for parts with ``Content-Disposition: attachment``, write
    each one as a TicketAttachment if it passes the MIME allowlist + size
    cap, and return (saved_count, skipped_count).

    Skipped files are logged at WARNING level so ops can see what got
    rejected without failing the whole poll cycle.
    """
    if not msg.is_multipart():
        return 0, 0

    max_bytes = getattr(settings, 'PSA_EMAIL_ATTACHMENT_MAX_BYTES',
                        25 * 1024 * 1024)
    allowlist = set(getattr(settings, 'PSA_EMAIL_ATTACHMENT_MIME_ALLOWLIST', []))

    saved = 0
    skipped = 0
    for part in msg.walk():
        disp = str(part.get('Content-Disposition') or '')
        if 'attachment' not in disp.lower():
            continue
        payload = part.get_payload(decode=True)
        if not payload:
            continue

        ctype = (part.get_content_type() or '').lower()
        # Permit ``image/*`` shorthand in the allowlist.
        ctype_match = (
            ctype in allowlist
            or any(p.endswith('/*') and ctype.startswith(p[:-1]) for p in allowlist)
        )
        if not ctype_match:
            logger.warning(
                'attachment rejected (mime not in allowlist): ticket=%s mime=%s',
                ticket.ticket_number, ctype,
            )
            skipped += 1
            continue
        if len(payload) > max_bytes:
            logger.warning(
                'attachment rejected (oversize): ticket=%s mime=%s bytes=%d',
                ticket.ticket_number, ctype, len(payload),
            )
            skipped += 1
            continue

        filename = _decode_header(part.get_filename() or '') or 'attachment'
        # Strip path components defensively — never trust a header.
        filename = filename.replace('/', '_').replace('\\', '_')[:255]
        # SR-06: the sender's declared type is only the allowlist gate above;
        # the name must not hide an executable or HTML, the content must match
        # the extension, and the stored type comes from the name.
        from files import upload_rules
        from psa.attachment_rules import BLOCKED_INNER, TYPES_BY_EXT
        parts = filename.lower().split('.')
        if any(p in BLOCKED_INNER for p in parts[1:]) or upload_rules.check_magic(filename, payload[:512]):
            logger.warning('attachment rejected (name or content): ticket=%s mime=%s',
                           ticket.ticket_number, ctype)
            skipped += 1
            continue
        stored_type = TYPES_BY_EXT.get(parts[-1]) if len(parts) > 1 else None
        stored_type = stored_type or upload_rules.content_type_for(filename)

        TicketAttachment.objects.create(
            ticket=ticket,
            comment=comment,
            file=ContentFile(payload, name=filename),
            filename=filename,
            content_type=stored_type[:100],
            size_bytes=len(payload),
            is_internal=False,
        )
        saved += 1
    return saved, skipped


def _quarantine_reason(msg, *, dmarc_strict: bool, spam_threshold: int) -> str:
    """
    Phase 10.3: classify ``msg`` for quarantine BEFORE any ticket / contact
    work happens. Returns a one-line reason string when the message should
    be quarantined; '' otherwise.

    Order:
      1. Auto-responder / NDR / out-of-office headers + heuristics.
      2. More than one sender header: nobody can say which one was checked.
      3. DMARC verdict (only enforced when ``dmarc_strict``).
      4. Spam-keyword score (only enforced when ``spam_threshold > 0``).
    """
    reason = detect_auto_responder(msg)
    if reason:
        return reason
    if len(msg.get_all('From', [])) > 1:
        return 'more than one From header'

    if dmarc_strict:
        verdicts = parse_authentication_results(msg)
        dmarc = verdicts.get('dmarc')
        if dmarc and dmarc not in ('pass', 'bestguesspass'):
            return f'DMARC verdict={dmarc}'

    if spam_threshold > 0:
        # Score against subject + body together — phishing subjects often
        # contain markers the body avoids.
        subject = _decode_header(msg.get('Subject') or '')
        text_body, _html = _extract_bodies(msg)
        score = spam_keyword_score(f'{subject}\n{text_body}')
        if score >= spam_threshold:
            return f'spam keyword score={score} (threshold={spam_threshold})'
    return ''


def _route_for_sender(sender_email: str, msp_org):
    """
    Phase 10.3: walk active EmailRoutingRule rows owned by ``msp_org``
    in priority order; return the first match or None.
    """
    if not sender_email or msp_org is None:
        return None
    qs = (EmailRoutingRule.objects
          .filter(organization=msp_org, enabled=True)
          .select_related('target_client_org', 'queue_override',
                          'priority_override')
          .order_by('order', 'name'))
    for rule in qs:
        if rule.matches(sender_email):
            return rule
    return None


def _is_staff_sender(sender_email: str) -> bool:
    """True when the From address belongs to an active MSP staff user — a tech
    replying from their mailbox is not the customer answering."""
    if not sender_email:
        return False
    from django.contrib.auth import get_user_model
    from psa.visibility import is_msp_staff
    users = get_user_model().objects.filter(
        same_address('email', sender_email), is_active=True)
    return any(is_msp_staff(u) for u in users[:5])


def _associate_requester(organization, sender_email):
    """Phase 10.3.1: the existing Contact and customer user behind a new
    emailed ticket. Returns ``(contact, user)``; either may be None.

    Only ``organization`` is searched: the customer the message was assigned
    to (the mailbox's customer, or the routing rule's target). A contact or
    member with the same address at another customer is never linked.

    Matching is on the full address, case-insensitive. When more than one
    contact (or more than one user) at that customer has the address, e.g. a
    shared front-desk mailbox, nothing is linked for that kind: guessing the
    wrong person is worse than leaving the field for a technician. Users must
    have an active membership at the customer and are customer-side users;
    MSP staff are never recorded as the requester. Nothing is created.
    """
    email_addr = (sender_email or '').strip().lower()
    if organization is None or '@' not in email_addr:
        return None, None

    from assets.models import Contact
    contacts = list(Contact.objects.filter(
        same_address('email', email_addr), organization=organization).order_by('pk')[:2])
    contact = contacts[0] if len(contacts) == 1 else None

    from django.contrib.auth import get_user_model
    from psa.visibility import is_msp_staff
    users = [
        u for u in get_user_model().objects.filter(
            same_address('email', email_addr), is_active=True,
            memberships__organization=organization,
            memberships__is_active=True,
        ).distinct().order_by('pk')[:3]
        if not is_msp_staff(u)
    ]
    user = users[0] if len(users) == 1 else None
    return contact, user


def _thread_target(msg, organization) -> Ticket | None:
    """
    Header-based threading. Returns the matching Ticket or None.

    Order: In-Reply-To first, then walk References right-to-left.
    Cross-org isolation is enforced by the organization filter on the
    EmailMessage lookup — org A's Message-ID never resolves a ticket in
    org B, even on collision.
    """
    in_reply_to = (msg.get('In-Reply-To') or '').strip()
    if in_reply_to:
        match = (EmailMessage.objects
                 .filter(organization=organization, message_id=in_reply_to)
                 .select_related('ticket')
                 .first())
        if match:
            return match.ticket

    references = msg.get('References') or ''
    for ref_id in reversed(EmailMessage.parse_references(references)):
        match = (EmailMessage.objects
                 .filter(organization=organization, message_id=ref_id)
                 .select_related('ticket')
                 .first())
        if match:
            return match.ticket
    return None


def _is_participant(ticket, sender_email, msg) -> bool:
    """Whether the sender already belongs to `ticket` (117.178): its
    requester, contact or someone copied on it, or an account that may open
    it. A message that failed DMARC does not prove its sender."""
    addr = (sender_email or '').strip().lower()
    if not addr or parse_authentication_results(msg).get('dmarc') in ('fail', 'permerror'):
        return False
    known = {(ticket.requester_email or '').lower()} | {a.lower() for a in ticket.cc_emails or []}
    if ticket.contact_id:
        known.add((ticket.contact.email or '').lower())
    if addr in known:
        return True
    from django.contrib.auth import get_user_model
    from psa.visibility import user_can_view_ticket
    users = get_user_model().objects.filter(same_address('email', addr), is_active=True)[:5]
    return any(user_can_view_ticket(u, ticket) for u in users)


def _ticket_pattern(config):
    """The configuration's subject pattern, checked (psa.subject_pattern)."""
    try:
        return compile_pattern(config.subject_ticket_pattern)
    except PatternError as exc:
        raise RuntimeError(str(exc)) from None


class Command(BaseCommand):
    help = ('Poll mailboxes (IMAP or Microsoft 365 Graph) for active '
            'EmailIngestionConfig rows and create tickets.')

    def add_arguments(self, parser):
        parser.add_argument('--config-id', type=int)

    def handle(self, *args, **options):
        from psa.feature_flags import skip_job_while_psa_off
        if skip_job_while_psa_off(self, 'psa_poll_email'):
            return
        qs = EmailIngestionConfig.objects.filter(is_active=True)
        if options.get('config_id'):
            qs = qs.filter(pk=options['config_id'])

        if not qs.exists():
            self.stdout.write(self.style.WARNING('No active email-ingestion configs.'))
            return

        new_status = TicketStatus.objects.filter(slug='new').first()
        if new_status is None:
            self.stdout.write(self.style.ERROR('Run psa_seed_defaults first — no "new" TicketStatus.'))
            return

        for config in qs.select_related('default_queue', 'default_priority',
                                        'default_type', 'organization',
                                        'm365_connection'):
            try:
                created, replied = self._poll_one(config, new_status)
            except Exception as exc:
                config.last_poll_status = 'error'
                config.last_error = str(exc)[:1000]
                config.last_poll_at = timezone.now()
                config.save(update_fields=['last_poll_status', 'last_error', 'last_poll_at'])
                self.stdout.write(self.style.ERROR(f'{config.name}: {exc}'))
                logger.exception('email poll failed for config %s', config.pk)
                continue

            config.last_poll_status = 'ok'
            config.last_error = ''
            config.last_poll_at = timezone.now()
            config.save(update_fields=['last_poll_status', 'last_error', 'last_poll_at'])
            self.stdout.write(self.style.SUCCESS(
                f'{config.name}: created {created} new + {replied} reply comment(s)'
            ))

    def _poll_one(self, config, new_status):
        """Dispatch to the configured message source (IMAP or M365 Graph)."""
        if config.source == EmailIngestionConfig.SOURCE_GRAPH:
            return self._poll_graph(config, new_status)
        return self._poll_imap(config, new_status)

    def _poll_imap(self, config, new_status):
        password = config.get_password()
        if not password:
            raise RuntimeError('No password configured')

        from psa.imap_guard import open_mailbox
        mail = open_mailbox(config.imap_host, config.imap_port, config.use_ssl)
        mail.login(config.username, password)
        try:
            mail.select(config.folder)
            typ, data = mail.search(None, 'UNSEEN')
            if typ != 'OK':
                return 0, 0
            ids = (data[0] or b'').split()

            ticket_pattern = _ticket_pattern(config)
            # Phase 10.3: per-config gating tunables.
            dmarc_strict = config.enforce_dmarc
            spam_threshold = config.spam_keyword_threshold
            created_count = 0
            replied_count = 0

            for msg_id in ids:
                typ, msg_data = mail.fetch(msg_id, '(RFC822)')
                if typ != 'OK' or not msg_data or not msg_data[0]:
                    continue
                raw = msg_data[0][1]
                msg = email.message_from_bytes(raw)

                result = self._process_message(
                    config, new_status, msg,
                    dmarc_strict=dmarc_strict, spam_threshold=spam_threshold,
                    ticket_pattern=ticket_pattern,
                )
                if result == 'created':
                    created_count += 1
                elif result == 'replied':
                    replied_count += 1

                mail.store(msg_id, '+FLAGS', '\\Seen')

            return created_count, replied_count
        finally:
            try:
                mail.logout()
            except Exception:
                pass

    def _poll_graph(self, config, new_status):
        """Issue #142 — poll a Microsoft 365 mailbox via the Graph API instead
        of IMAP (for tenants that can't enable IMAP). Reuses the linked
        M365Connection's app-registration credentials. Each unread message's
        full MIME is fetched and fed through the SAME processing pipeline as
        IMAP, then marked read (mirrors IMAP's \\Seen)."""
        from integrations.providers.m365 import M365Provider

        conn = config.m365_connection
        mailbox = (config.graph_mailbox or '').strip()
        if conn is None or not mailbox:
            raise RuntimeError(
                'Graph source requires a linked M365 connection and a mailbox address.')
        if not conn.is_active:
            raise RuntimeError(f'Linked M365 connection "{conn.name}" is inactive.')

        creds = conn.get_credentials()
        provider = M365Provider(conn.tenant_id, creds.get('client_id', ''),
                                creds.get('client_secret', ''))

        folder = config.folder or 'inbox'
        if folder.upper() == 'INBOX':
            folder = 'inbox'  # Graph well-known folder name is lowercase.

        ticket_pattern = _ticket_pattern(config)
        dmarc_strict = config.enforce_dmarc
        spam_threshold = config.spam_keyword_threshold
        created_count = 0
        replied_count = 0

        for message_id in provider.list_unread_message_ids(mailbox, folder):
            try:
                raw = provider.get_message_mime(mailbox, message_id)
            except Exception:
                logger.exception('Graph: failed to fetch MIME for message %s', message_id)
                continue
            msg = email.message_from_bytes(raw)

            result = self._process_message(
                config, new_status, msg,
                dmarc_strict=dmarc_strict, spam_threshold=spam_threshold,
                ticket_pattern=ticket_pattern,
                graph_message_id=message_id,
            )
            if result == 'created':
                created_count += 1
            elif result == 'replied':
                replied_count += 1

            # Mark read so it isn't reprocessed. A failure here is non-fatal:
            # better to risk one duplicate on the next run than to crash the
            # whole poll for the remaining messages.
            try:
                provider.mark_message_read(mailbox, message_id)
            except Exception:
                logger.exception('Graph: failed to mark message %s read', message_id)

        return created_count, replied_count

    def _process_message(self, config, new_status, msg, *, dmarc_strict,
                         spam_threshold, ticket_pattern, graph_message_id=''):
        """Turn one parsed ``email.message.Message`` into a ticket or reply
        comment. Source-agnostic — shared by the IMAP and Graph poll paths.

        ``graph_message_id`` is the immutable Graph id (Graph source only); it
        is stored on the inbound EmailMessage row so a later staff reply can use
        POST /messages/{id}/reply and preserve the M365 conversation (issue #142).

        Returns one of 'created' | 'replied' | 'quarantined' | 'skipped'. The
        caller is responsible for marking the source message read afterwards.
        """
        subject = _decode_header(msg.get('Subject', '')).strip()[:300]
        from_name, from_email = _sender(msg)
        text_body, html_body = _extract_bodies(msg)
        body = text_body.strip()[:50000]

        message_id_hdr = (msg.get('Message-ID') or '').strip()[:998]
        in_reply_to_hdr = (msg.get('In-Reply-To') or '').strip()[:998]
        references_hdr = msg.get('References') or ''

        # Phase 10.3: quarantine gate — auto-responder, DMARC, spam.
        # Quarantined inbound is persisted with was_quarantined=True but NEVER
        # creates a ticket. Skips threading + attachment ingest below.
        quarantine = _quarantine_reason(
            msg, dmarc_strict=dmarc_strict, spam_threshold=spam_threshold,
        )
        if quarantine:
            if message_id_hdr:
                EmailMessage.objects.get_or_create(
                    organization=config.organization,
                    message_id=message_id_hdr,
                    defaults={
                        'ingestion_config': config,
                        'direction': 'in',
                        'in_reply_to': in_reply_to_hdr,
                        'references': references_hdr[:8000],
                        'from_email': (from_email or '')[:320],
                        'subject': subject[:998],
                        'headers_raw': '\n'.join(f'{k}: {v}' for k, v in msg.items())[:16000],
                        'body_text': text_body[:50000],
                        'body_html': sanitize_html(html_body)[:200000],
                        'was_quarantined': True,
                        'quarantine_reason': quarantine[:200],
                        'graph_message_id': graph_message_id or '',
                        'transport': 'graph' if graph_message_id else '',
                    },
                )
            logger.info('quarantined inbound msg=%r reason=%s',
                        message_id_hdr or '(no message-id)', quarantine)
            return 'quarantined'

        # Phase 10.3: routing rule — sender-domain glob → per-client remap.
        # The MSP's configured ingestion-config organization is the *MSP
        # tenant*; routing rules belong to the MSP and may redirect this
        # message into one of its client orgs.
        routing_rule = _route_for_sender(from_email, config.organization)
        target_org = routing_rule.target_client_org if routing_rule else config.organization
        target_queue = (routing_rule.queue_override if routing_rule and routing_rule.queue_override
                        else config.default_queue)
        target_priority = (routing_rule.priority_override if routing_rule and routing_rule.priority_override
                           else config.default_priority)

        with transaction.atomic():
            # Duplicate delivery guard. The (organization, message_id) row is
            # claimed before any ticket or comment is written, inside one
            # transaction: the same Message-ID seen again (a re-fetched unread
            # message, two pollers at once) finds the claim and is skipped, so it
            # never makes a second ticket, comment, assignment or notification.
            # Rolled back with everything else if processing fails. Messages with
            # no Message-ID are processed as before.
            claim = None
            if message_id_hdr:
                claim, fresh = EmailMessage.objects.get_or_create(
                    organization=target_org,
                    message_id=message_id_hdr,
                    defaults={
                        'ticket': None,
                        'ingestion_config': config,
                        'direction': 'in',
                        'in_reply_to': in_reply_to_hdr,
                        'references': references_hdr[:8000],
                        'from_email': (from_email or '')[:320],
                        'subject': subject[:998],
                        'headers_raw': '\n'.join(f'{k}: {v}' for k, v in msg.items())[:16000],
                        'body_text': text_body[:50000],
                        'body_html': sanitize_html(html_body)[:200000],
                        'graph_message_id': graph_message_id or '',
                        'transport': 'graph' if graph_message_id else '',
                    },
                )
                if not fresh:
                    logger.info('duplicate inbound msg=%r skipped (already processed)', message_id_hdr)
                    return 'skipped'

            # Threading order:
            # 1. In-Reply-To / References against existing EmailMessage rows
            # 2. Subject-regex fallback (legacy tickets without captured headers)
            # 3. New ticket
            # A ticket number can be guessed, so on its own it only attaches a
            # message from someone already on the ticket (117.178). Anyone
            # else gets a ticket of their own, with a note for the technician.
            target = _thread_target(msg, target_org)
            named_ticket = None
            if target is None:
                number = find_ticket_number(ticket_pattern, subject)
                if number:
                    target = Ticket.objects.filter(
                        ticket_number=number,
                        organization=target_org,
                    ).first()
                if target is not None and not _is_participant(target, from_email, msg):
                    named_ticket, target = target, None
            may_copy = target is None or _is_participant(target, from_email, msg)

            comment = None
            if target is not None:
                # Replies to an existing thread: drop the customer's signature +
                # the quoted history so the comment shows only what's new.
                cleaned_reply = clean_reply_body(body)[:50000].strip()
                comment = TicketComment.objects.create(
                    ticket=target,
                    body=cleaned_reply or body or '(empty email body)',
                    is_internal=False,
                    is_system=False,
                    author_name=from_name or from_email or 'email',
                    author_email=from_email or '',
                    source='email',
                )
                result = 'replied'
                # A reply from the customer (not from one of our own staff
                # addresses) puts the ticket back in the technician's court:
                # stamp last_client_response_at and leave any waiting-on-client
                # status — the same bookkeeping the portal reply path does.
                if not _is_staff_sender(from_email):
                    try:
                        from psa.my_work import record_customer_reply
                        record_customer_reply(target, via='email')
                    except Exception:
                        logger.exception('customer-reply bookkeeping failed for %s',
                                         target.ticket_number)
            else:
                # New tickets keep the full body so context (quoted screenshots /
                # FYI) isn't lost.
                # Phase 10.3.1: link the sender's existing contact / customer
                # user at this customer only. Replies above never change the
                # requester of the ticket they thread onto.
                contact, requester_user = _associate_requester(target_org, from_email)
                requester_name = from_name or ''
                if not requester_name:
                    if contact is not None:
                        requester_name = contact.full_name.strip()
                    elif requester_user is not None:
                        requester_name = requester_user.get_full_name()
                target = Ticket.objects.create(
                    organization=target_org,
                    subject=subject or '(no subject)',
                    description=body,
                    queue=target_queue,
                    priority=target_priority,
                    ticket_type=config.default_type,
                    status=new_status,
                    source='email',
                    visibility='client',
                    client_can_view=True,
                    requester_name=requester_name[:200],
                    requester_email=from_email[:254] if from_email else '',
                    contact=contact,
                    created_by=requester_user,
                )
                if named_ticket is not None:
                    TicketComment.objects.create(
                        ticket=target, is_internal=True, is_system=True, source='email',
                        body=f'The subject names {named_ticket.ticket_number}, but the sender is not on that '
                             'ticket, so this was opened separately. Merge the two if they belong together.')
                if contact is not None or requester_user is not None:
                    logger.info('email ticket %s linked to contact=%s user=%s',
                                target.ticket_number,
                                getattr(contact, 'pk', None),
                                getattr(requester_user, 'pk', None))
                result = 'created'

            # v3.17.654: people the customer copied stay copied on our replies.
            # Our own mailbox addresses and the sender are left out. On an
            # existing ticket only someone already on it can add people.
            try:
                from psa.ticket_secure import merge_cc, parse_addresses
                cc_valid, _ = parse_addresses(_addresses(msg, 'Cc'))
                own = {(getattr(config, a, '') or '') for a in ('email_address', 'username', 'graph_mailbox')}
                if cc_valid and may_copy and not _is_staff_sender(from_email):
                    merge_cc(target, cc_valid, exclude=own | {from_email or ''})
            except Exception:
                logger.exception('cc capture failed for ticket %s', target.ticket_number)

            # Phase 10.2: ingest attachments (allowlist + size capped).
            # Logged-only on rejection — never crash the poll loop.
            try:
                _ingest_attachments(msg, ticket=target, comment=comment)
            except Exception:
                logger.exception('attachment ingest failed for ticket %s',
                                 target.ticket_number)

            # Persist the inbound EmailMessage so the NEXT reply threads cleanly.
            # Skip silently when Message-ID is missing or already seen — we don't
            # want a single buggy mail client to crash the poll loop. body_html is
            # sanitized at write time so the Phase 10.4 conversation panel can
            # render it directly.
            if claim is not None:
                to_addrs = _addresses(msg, 'To', 'Cc')
                # The claim row was created up front (ticket empty); fill it in
                # now that the ticket is known. Same fields as before.
                claim.ticket = target
                claim.to_emails = to_addrs[:50]
                claim.save(update_fields=['ticket', 'to_emails'])
                if target.last_inbound_message_id != message_id_hdr:
                    target.last_inbound_message_id = message_id_hdr
                    target.save(update_fields=['last_inbound_message_id'])

            return result
