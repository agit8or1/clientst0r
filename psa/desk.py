"""Concurrent-update check for the ticket page and the split workspace (113.22).

A technician's form carries two markers from the moment the ticket was shown:

  last_seen_comment_id   the newest comment id rendered (the ticket page had
                         this check since v3.17.6xx; now also the pane)
  seen_rev               the time the ticket was shown (ISO 8601)

Before a reply, an internal note or a status / priority / owner change is
applied, :func:`changes_since` lists what *other people* did after that:
new comments the viewer may read (system notes included, so a status move
shows as "Status changed: New -> In progress") and, for MSP staff, audited
changes to the ticket itself (who, what, when). Anything listed holds the
submit: the text stays as the user's draft and the user chooses to send
anyway (``confirm_stale=1``), review the ticket, or keep editing. The check
runs on the server; a client that sends no markers is not checked (API
clients and older pages behave as before).
"""
from __future__ import annotations

from datetime import datetime

from django.utils import timezone

MAX_CHANGES = 20


def parse_rev(raw):
    raw = (raw or '').strip()
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(raw.replace('Z', '+00:00'))
    except ValueError:
        return None
    if timezone.is_naive(value):
        value = timezone.make_aware(value)
    return value


def rev_of(ticket) -> str:
    """The marker a form carries: now (server time), so anything saved after
    the page was built counts as new."""
    return timezone.now().isoformat()


def _who(user, fallback='Someone'):
    if user is None:
        return fallback
    return user.get_full_name() or user.username


def changes_since(ticket, user, *, last_seen_comment_id=None, seen_rev=None):
    """[{who, what, when}] newest last: what others changed since the markers."""
    from .visibility import is_msp_staff, visible_comments
    out = []
    audit_marks = []
    if seen_rev is not None and is_msp_staff(user):
        from audit.models import AuditLog
        for a in (AuditLog.objects.filter(object_type='psa.Ticket', object_id=ticket.pk, timestamp__gt=seen_rev,
                                          action__in=('update', 'delete'))
                  .exclude(user=user).select_related('user').order_by('timestamp')[:MAX_CHANGES]):
            out.append({'who': _who(a.user, a.username or 'Someone'), 'what': a.description or 'Changed the ticket',
                        'when': a.timestamp})
            audit_marks.append((a.user_id, a.timestamp))
    comments = visible_comments(ticket, user).exclude(author=user).select_related('author')
    if last_seen_comment_id is not None:
        comments = comments.filter(pk__gt=last_seen_comment_id)
    elif seen_rev is not None:
        comments = comments.filter(created_at__gt=seen_rev)
    else:
        comments = comments.none()
    for c in comments.order_by('pk')[:MAX_CHANGES]:
        if c.is_system and any(uid == c.author_id and abs((ts - c.created_at).total_seconds()) < 5
                               for uid, ts in audit_marks):
            continue  # the audited change above already says this
        if c.is_system:
            what = c.body[:200]
        elif c.is_internal:
            what = 'Internal note: ' + c.body[:160]
        else:
            what = 'Reply: ' + c.body[:160]
        who = _who(c.author, c.author_name or c.author_email or ('System' if c.is_system else 'Customer'))
        out.append({'who': who, 'what': what, 'when': c.created_at})
    out.sort(key=lambda x: x['when'])
    return out[:MAX_CHANGES]


def as_json(changes):
    return [{'who': c['who'], 'what': c['what'], 'when': timezone.localtime(c['when']).isoformat(),
             'when_label': timezone.localtime(c['when']).strftime('%H:%M')} for c in changes]


def summary_text(changes, limit=4):
    parts = [f'{c["who"]} at {timezone.localtime(c["when"]):%H:%M}: {c["what"]}' for c in changes[:limit]]
    more = len(changes) - limit
    return '; '.join(parts) + (f'; and {more} more' if more > 0 else '')


def markers_from_post(post):
    """(last_seen_comment_id or None, seen_rev or None, confirmed)"""
    raw = (post.get('last_seen_comment_id') or '').strip()
    last_seen = int(raw) if raw.isdigit() else None
    return last_seen, parse_rev(post.get('seen_rev')), (post.get('confirm_stale') or '') == '1'



def fresh_markers(ticket, user):
    """New markers after the user has seen a list of changes ("keep editing")."""
    from django.db.models import Max
    from .visibility import visible_comments
    return {'rev': timezone.now().isoformat(),
            'last_comment_id': visible_comments(ticket, user).aggregate(m=Max('pk'))['m'] or 0}
