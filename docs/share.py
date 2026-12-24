"""Document share links (107.2): creating, looking up, redacting and recording.

A shared page is read-only and shows only what a customer may read: internal-only blocks are removed
(`Document.render_for_client`), credential-shaped text is redacted (the same pattern net that protects AI prompts,
`psa_ai.services.secret_scrub`; it never opens the vault), and links into the vault are reduced to their text. Vault
entries are never embedded in or fetched for a shared page, and a document's attachments are not part of a link.
"""
from __future__ import annotations

import hashlib
import re
import secrets
from datetime import timedelta

from django.contrib.auth.hashers import check_password, make_password
from django.db.models import F, Q
from django.utils import timezone

from .share_models import MAX_FAILED_PASSWORDS, DocumentShareLink

MIN_HOURS, MAX_HOURS, DEFAULT_HOURS = 1, 24 * 90, 24 * 7
MIN_PASSWORD = 8

_VAULT_LINK = re.compile(r'<a\b[^>]*\bhref\s*=\s*["\'][^"\']*/vault/[^"\']*["\'][^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL)


def hash_token(token: str) -> str:
    return hashlib.sha256((token or '').encode()).hexdigest()


def clamp_hours(value) -> int:
    try:
        hours = int(value)
    except (TypeError, ValueError):
        hours = DEFAULT_HOURS
    return max(MIN_HOURS, min(MAX_HOURS, hours))


def sharing_blocker(document) -> str:
    """'' when `document` may be shared by link, otherwise why not."""
    if document.is_global or not document.organization_id:
        return 'Global knowledge base articles are not shared by link.'
    if document.is_template:
        return 'Templates are not shared by link.'
    if document.content_type == 'file':
        return 'Uploaded files are not shared by link.'
    if not document.is_live:
        return 'Only published documents can be shared.'
    return ''


def create_link(user, document, *, version=None, hours=DEFAULT_HOURS, password='', max_views=None, label=''):
    """(link, raw_token). The raw token exists only in this return value."""
    raw = secrets.token_urlsafe(32)
    link = DocumentShareLink.objects.create(
        organization_id=document.organization_id, document=document, version=version,
        label=(label or '')[:120], token_hash=hash_token(raw), token_prefix=raw[:6],
        password_hash=make_password(password) if password else '',
        expires_at=timezone.now() + timedelta(hours=clamp_hours(hours)),
        max_views=max_views or None, created_by=user)
    return link, raw


def revoke_link(link, user) -> bool:
    if link.revoked_at:
        return False
    link.revoked_at = timezone.now()
    link.revoked_by = user
    link.save(update_fields=['revoked_at', 'revoked_by'])
    return True


def find_link(token):
    if not token or len(token) > 100:
        return None
    return (DocumentShareLink.objects.select_related('document', 'version', 'organization')
            .filter(token_hash=hash_token(token)).first())


def unavailable_reason(link) -> str:
    """'' when the link may be shown now, otherwise a short code."""
    status = link.status()
    if status != 'active':
        return status
    document = link.document
    if sharing_blocker(document) or document.organization_id != link.organization_id:
        return 'unavailable'
    return ''


def password_ok(link, password) -> bool:
    return bool(link.password_hash) and check_password(password or '', link.password_hash)


def register_failure(link) -> None:
    DocumentShareLink.objects.filter(pk=link.pk).update(failed_attempts=F('failed_attempts') + 1)
    link.failed_attempts += 1


def consume_view(link) -> bool:
    """Count one view unless the link's view limit is used up (race-safe)."""
    changed = (DocumentShareLink.objects.filter(pk=link.pk, revoked_at__isnull=True,
                                                failed_attempts__lt=MAX_FAILED_PASSWORDS)
               .filter(Q(max_views__isnull=True) | Q(view_count__lt=F('max_views')))
               .update(view_count=F('view_count') + 1, last_viewed_at=timezone.now()))
    return bool(changed)


def shared_html(link) -> tuple[str, str]:
    """(title, safe HTML) of what the link shows: the pinned version or the live document."""
    from docs.models import Document
    from psa_ai.services.secret_scrub import scrub_patterns
    source = link.document
    if link.version_id:
        v = link.version
        source = Document(title=v.title, body=v.body, content_type=v.content_type)
    html = scrub_patterns(source.render_for_client())
    return source.title, _VAULT_LINK.sub(r'\1', html)


def audit(user, link, action, description, *, request=None, success=True):
    """Audit entry for a link action; never blocks it, never holds the token."""
    try:
        from audit.models import AuditLog
        from core.client_ip import get_client_ip
        AuditLog.log(
            user=user, action=action, organization=link.organization,
            object_type='docs.DocumentShareLink', object_id=link.pk,
            object_repr=f'{link.document.title[:200]} ({link.token_prefix}…)',
            description=description[:1000], success=success,
            ip_address=get_client_ip(request) if request is not None else None,
            extra_data={'document_id': link.document_id, 'version_id': link.version_id,
                        'expires_at': link.expires_at.isoformat(), 'password_protected': link.has_password})
    except Exception:
        import logging
        logging.getLogger('docs').exception('Could not write share link audit log')
