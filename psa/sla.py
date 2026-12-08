"""
SLA computation helpers.

Phase 2c keeps it pragmatic: due-dates are computed from the priority's
`response_target_minutes` / `resolution_target_minutes` (overridden by the
contract SLA matrix, then by the customer's SLA overrides — 116.34),
anchored at `Ticket.created_at`. Business hours and holidays land in a later phase
(needs a calendar source we don't yet have).

Pause logic (v3.17.563): entering a status with `pauses_sla=True`
(Waiting on Client / Vendor) stamps `Ticket.sla_paused_at`. Leaving it
adds the elapsed time to `Ticket.sla_paused_minutes` and pushes both
due-dates out by the same amount, so time spent waiting on someone
else is not charged against the technician's SLA.

Until v3.17.563 this module's docstring claimed that already happened.
It did not: a paused status only suppressed the breach badge, the
declared `sla_paused_until` field was never written by any code, and a
ticket parked for three days came back with its original deadline and
breached immediately.

Breach state (v3.17.563): `refresh_breach_flags` persists the live
computation onto `Ticket.sla_breached_response` / `_resolution`. Those
columns are what the SLA breach report and the breach KPI read, and
nothing had ever set them, so both reported zero while the ticket badge
— computed live by the functions below — said otherwise.
"""
from __future__ import annotations

from datetime import timedelta

from django.utils import timezone


def _minutes(entry, key):
    """Positive int minutes from an SLA entry, or None when unset/invalid."""
    try:
        value = int(entry.get(key) or 0)
    except (TypeError, ValueError, AttributeError):
        return None
    return value if value > 0 else None


def _priority_key(ticket):
    return (
        getattr(ticket.priority, 'code', None)
        or getattr(ticket.priority, 'slug', None)
        or ''
    )


def _customer_override(ticket, prio_key):
    """The customer's effective SLA override for this priority (116.34):
    `Organization.sla_override_for`, per target — the customer's own value,
    else the nearest parent customer's value for that target. None when
    unset."""
    org = getattr(ticket, 'organization', None) if ticket.organization_id else None
    if org is None or not prio_key:
        return None
    try:
        entry = org.sla_override_for(prio_key)
    except Exception:  # noqa: BLE001 — a malformed override must not block ticket saves
        return None
    return entry if isinstance(entry, dict) else None


def compute_due_dates(ticket):
    """Return (first_response_due_at, resolution_due_at) — both UTC dt
    or None if priority has no targets.

    Precedence, per target (response and resolution independently):

    1. The customer's SLA override (`Organization.sla_overrides`; a target
       the customer leaves unset takes the nearest parent customer's value
       for that target, `Organization.sla_override_for`).
       The field's help text says it is used "instead of the contract /
       queue defaults"; until 116.34 nothing here read it.
    2. The active contract's per-priority SLA matrix
       (contract.sla_matrix = {"<priority_code>": {"response_minutes": int,
       "resolution_minutes": int}, ...}).
    3. The priority's default targets.

    An override that sets only one of the two targets leaves the other to
    the contract or the priority default. Only new computations (ticket
    create, priority change) use this; stored due dates are not
    recalculated.

    Pause credit (93.4): the window is anchored at `created_at` plus every
    completed pause (`sla_paused_minutes`), the same amount `resume_sla` has
    already pushed the stored deadlines out by. A pause still open
    (`sla_paused_at`) is not counted here: `resume_sla` adds it when the
    ticket leaves the paused status, so counting it now would charge it
    twice. A new ticket has no pause time, so create is unchanged.
    """
    if ticket.priority_id is None:
        return None, None
    base = ticket.created_at or timezone.now()
    paused = int(getattr(ticket, 'sla_paused_minutes', 0) or 0)
    if paused > 0:
        base += timedelta(minutes=paused)
    rt = int(getattr(ticket.priority, 'response_target_minutes', 0) or 0)
    res = int(getattr(ticket.priority, 'resolution_target_minutes', 0) or 0)
    prio_key = _priority_key(ticket)

    # Contract override — only when an active contract exists for the
    # ticket's client AND the matrix has an entry for this priority.
    try:
        from .models import Contract
        contract = Contract.for_ticket(ticket)
    except Exception:
        contract = None
    if contract and isinstance(contract.sla_matrix, dict):
        entry = contract.sla_matrix.get(prio_key) or contract.sla_matrix.get(prio_key.lower())
        if isinstance(entry, dict):
            rt = _minutes(entry, 'response_minutes') or rt
            res = _minutes(entry, 'resolution_minutes') or res

    # Customer override beats both.
    entry = _customer_override(ticket, prio_key)
    if entry:
        rt = _minutes(entry, 'response_minutes') or rt
        res = _minutes(entry, 'resolution_minutes') or res
    return (
        base + timedelta(minutes=rt) if rt else None,
        base + timedelta(minutes=res) if res else None,
    )


def _active_contract_for_org(org):
    from django.db.models import Q
    from .models import Contract
    today = timezone.localdate()
    return (Contract.objects.filter(client_org=org, status='active', start_date__lte=today)
            .filter(Q(end_date__isnull=True) | Q(end_date__gte=today)).first())


def inherited_targets(org, priorities=None):
    """What a new ticket for `org` would get per priority if `org` had no SLA
    override of its own: a parent customer's override, else the active
    contract's matrix, else the priority default — the same precedence as
    `compute_due_dates`, response and resolution independently.

    Returns ``{code: {'response': (minutes, source), 'resolution': (...)}}``
    where `source` is a short label ('parent customer X', 'contract Y',
    'priority default'). Used as the hint next to the override fields.
    """
    from .models import TicketPriority
    if priorities is None:
        priorities = list(TicketPriority.objects.order_by('sort_order', 'code'))
    contract = _active_contract_for_org(org) if getattr(org, 'pk', None) else None
    matrix = contract.sla_matrix if contract is not None and isinstance(contract.sla_matrix, dict) else {}
    out = {}
    for p in priorities:
        code = p.code or ''
        targets = {
            'response': (int(p.response_target_minutes or 0) or None, 'priority default'),
            'resolution': (int(p.resolution_target_minutes or 0) or None, 'priority default'),
        }
        entry = matrix.get(code) or matrix.get(code.lower())
        if isinstance(entry, dict):
            for key in ('response', 'resolution'):
                value = _minutes(entry, f'{key}_minutes')
                if value:
                    targets[key] = (value, f'contract {contract.name}')
        # Same per-target lookup as Organization.sla_override_for, started at
        # the parent: each target from the nearest ancestor that sets it.
        if getattr(org, 'pk', None):
            for key, (value, anc) in org.sla_override_sources(code, include_self=False).items():
                targets[key.replace('_minutes', '')] = (value, f'parent customer {anc.name}')
        out[code] = targets
    return out


DUE_DATE_FIELDS = ('first_response_due_at', 'resolution_due_at')


def apply_due_dates(ticket, *, save=True, keep_settled=False):
    """Set the due-date columns from the priority. Used on create, and on a
    priority change through `recompute_for_priority_change`.

    `keep_settled` (priority changes): a target already met or missed keeps
    its deadline. Once the first response (`first_response_at`) or the
    resolution (`resolved_at`) is recorded, that SLA was judged against the
    deadline in force at the time and `resume_sla` stops moving it, so a
    recompute — whose pause credit may include pauses after that point — must
    not move it either.
    """
    fr, res = compute_due_dates(ticket)
    if not (keep_settled and ticket.first_response_at):
        ticket.first_response_due_at = fr
    if not (keep_settled and ticket.resolved_at):
        ticket.resolution_due_at = res
    if save:
        ticket.save(update_fields=[*DUE_DATE_FIELDS, 'updated_at'])


def recompute_for_priority_change(ticket, prior_priority_id, *, save=True):
    """Roadmap 93.4: the one place a priority change on an existing ticket
    moves its SLA deadlines — staff quick action, mobile PATCH, alert
    escalation, workflow `set_priority`, AI-suggested priority.

    No-op (returns False) when the priority did not change, so a deadline
    edited by hand survives a save that re-sends the same priority. Otherwise
    the deadlines are recomputed from the new priority (contract matrix and
    customer overrides as on create) with the pause credit kept (see
    `compute_due_dates`) and settled targets left alone. `save=True` writes
    the priority with the deadlines; with `save=False` the caller writes
    `DUE_DATE_FIELDS` in its own save — one write, and a due date sent in the
    same request can still be applied after this and win.
    """
    if ticket.priority_id == prior_priority_id:
        return False
    apply_due_dates(ticket, save=False, keep_settled=True)
    if save:
        ticket.save(update_fields=['priority', *DUE_DATE_FIELDS, 'updated_at'])
    return True


def pause_sla(ticket, *, now=None, save=True):
    """Stamp the start of a pause. No-op if already paused."""
    if ticket.sla_paused_at is not None:
        return False
    ticket.sla_paused_at = now or timezone.now()
    if save:
        ticket.save(update_fields=['sla_paused_at', 'updated_at'])
    return True


def resume_sla(ticket, *, now=None, save=True):
    """Close out a pause and push the due-dates out by its duration.

    Returns the number of minutes credited. No-op if not paused.

    The deadlines move rather than the elapsed time being subtracted at
    comparison time, so a due-date shown in the UI, exported to a report, or
    handed to a workflow rule is the real one and every reader agrees.
    """
    if ticket.sla_paused_at is None:
        return 0
    now = now or timezone.now()
    elapsed = now - ticket.sla_paused_at
    minutes = max(0, int(elapsed.total_seconds() // 60))

    fields = ['sla_paused_at', 'sla_paused_minutes', 'updated_at']
    ticket.sla_paused_minutes = (ticket.sla_paused_minutes or 0) + minutes
    ticket.sla_paused_at = None

    if elapsed.total_seconds() > 0:
        if ticket.first_response_due_at and not ticket.first_response_at:
            ticket.first_response_due_at += elapsed
            fields.append('first_response_due_at')
        if ticket.resolution_due_at and not ticket.resolved_at:
            ticket.resolution_due_at += elapsed
            fields.append('resolution_due_at')

    if save:
        ticket.save(update_fields=fields)
    return minutes


def refresh_breach_flags(ticket, *, now=None, save=True):
    """Persist the live breach computation onto the ticket.

    `sla_breached_response` and `sla_breached_resolution` are what
    `reports.generators.PSASLABreachesReport` filters on and what the
    `sla_breach_count_30d` KPI counts. Nothing ever wrote them, so both
    reported zero breaches however many there had been, while the badge on the
    ticket — computed live by the functions above — said otherwise.

    Clears as well as sets: extending a deadline or reopening a ticket must not
    leave a breach recorded against it.

    But only where there is a deadline to judge against. With no
    `resolution_due_at` the question "did this breach?" has no answer, and
    "no answer" must not be written down as "no". A breach is a historical
    fact; clearing one requires evidence it did not happen, not an absence of
    evidence that it did. So a ticket with no SLA target keeps whatever is
    already recorded — including a flag set by an import, a migration, or an
    integration.

    Returns True when a flag changed.
    """
    now = now or timezone.now()
    changed = False

    if ticket.first_response_due_at:
        response = response_breached(ticket, now=now)
        if ticket.sla_breached_response != response:
            ticket.sla_breached_response = response
            changed = True

    if ticket.resolution_due_at:
        resolution = resolution_breached(ticket, now=now)
        if ticket.sla_breached_resolution != resolution:
            ticket.sla_breached_resolution = resolution
            changed = True

    if changed and save:
        ticket.save(update_fields=['sla_breached_response',
                                   'sla_breached_resolution', 'updated_at'])
    return changed


def is_paused(ticket):
    return bool(ticket.status_id and ticket.status.pauses_sla)


def is_resolved(ticket):
    return bool(ticket.resolved_at) or (ticket.status_id and ticket.status.is_terminal)


def response_breached(ticket, *, now=None):
    """True if the response SLA is breached AND we haven't yet responded."""
    if not ticket.first_response_due_at:
        return False
    if ticket.first_response_at is not None:
        # Already responded — was it on time?
        return ticket.first_response_at > ticket.first_response_due_at
    if is_paused(ticket):
        return False
    return (now or timezone.now()) > ticket.first_response_due_at


def resolution_breached(ticket, *, now=None):
    if not ticket.resolution_due_at:
        return False
    if ticket.resolved_at is not None:
        return ticket.resolved_at > ticket.resolution_due_at
    if is_paused(ticket) or is_resolved(ticket):
        # Paused means clock isn't running; resolved means done.
        return False
    return (now or timezone.now()) > ticket.resolution_due_at


def status_chip(ticket, *, now=None):
    """
    Return a dict for the UI: {kind, label, due_at, minutes_remaining}.
    `kind` ∈ {'breached', 'warning', 'on_track', 'paused', 'resolved', 'no_sla'}.
    Warning threshold = 25% of the resolution window remaining.
    """
    now = now or timezone.now()
    if is_resolved(ticket):
        return {'kind': 'resolved', 'label': 'Resolved'}
    if is_paused(ticket):
        return {'kind': 'paused', 'label': f'Paused ({ticket.status.name})'}
    if not ticket.resolution_due_at:
        return {'kind': 'no_sla', 'label': 'No SLA'}

    if response_breached(ticket, now=now) or resolution_breached(ticket, now=now):
        which = 'response' if response_breached(ticket, now=now) and not ticket.first_response_at else 'resolution'
        return {'kind': 'breached', 'label': f'SLA breached ({which})',
                'due_at': ticket.resolution_due_at}

    # Warning: < 25% of resolution window remaining
    if ticket.resolution_due_at and ticket.created_at:
        total = (ticket.resolution_due_at - ticket.created_at).total_seconds()
        remaining = (ticket.resolution_due_at - now).total_seconds()
        if total > 0 and remaining / total < 0.25:
            mins_left = int(max(0, remaining // 60))
            return {'kind': 'warning', 'label': f'SLA warning — {mins_left} min left',
                    'due_at': ticket.resolution_due_at,
                    'minutes_remaining': mins_left}

    remaining = (ticket.resolution_due_at - now).total_seconds()
    mins_left = int(max(0, remaining // 60))
    return {'kind': 'on_track', 'label': f'On track — {mins_left} min',
            'due_at': ticket.resolution_due_at, 'minutes_remaining': mins_left}


# -- Hygiene flags ----------------------------------------------------------

def hygiene_flags(ticket, has_time_entries=None):
    """Return a list of {key, message} dicts describing hygiene issues
    on this ticket. Used to surface "things to fix before close" hints.
    `has_time_entries`: whether the ticket has any time entry, when the
    caller already knows (the ticket page has read them)."""
    flags = []
    if not ticket.assigned_to_id:
        flags.append({'key': 'unassigned', 'message': 'No assignee'})
    if ticket.related_asset_id is None and ticket.organization.assets.exists() if hasattr(ticket.organization, 'assets') else False:
        flags.append({'key': 'no_asset', 'message': 'No asset linked (this client has assets)'})
    if not (ticket.time_entries.exists() if has_time_entries is None else has_time_entries):
        flags.append({'key': 'no_time', 'message': 'No time logged'})
    if ticket.first_response_due_at and not ticket.first_response_at and not is_paused(ticket):
        flags.append({'key': 'no_first_response', 'message': 'No first response yet'})
    return flags


# ---------------------------------------------------------------------------
# Recurring-issue detection (Phase 2c)
# ---------------------------------------------------------------------------

def find_similar_tickets(ticket, *, window_days=90, limit=5):
    """
    Cheap similarity match: same client + same asset (if set) + token
    overlap on subject. Returns list of (ticket, score) tuples sorted by
    score desc. Does not pull pgvector or external services — Phase 4
    can swap in something fancier.
    """
    from datetime import timedelta
    from django.db.models import Q
    from django.utils import timezone as _tz
    from psa.models import Ticket

    cutoff = _tz.now() - timedelta(days=window_days)
    # The ticket page shows each match's status: read with the row, not one
    # query per match (113.7).
    qs = Ticket.objects.filter(
        organization=ticket.organization,
        created_at__gte=cutoff,
    ).exclude(pk=ticket.pk).select_related('status').order_by('-created_at')

    if ticket.related_asset_id:
        # Same-asset hits are strong signals — check those first.
        same_asset = list(qs.filter(related_asset_id=ticket.related_asset_id)[:limit])
    else:
        same_asset = []

    # Token overlap on subject — keep tokens >= 4 chars to drop noise words
    subject_tokens = {t.lower() for t in (ticket.subject or '').split() if len(t) >= 4}
    # Score on the subject only; full rows are read for the matches shown
    # (113.7: hydrating up to 200 whole tickets cost the ticket page more
    # than the rest of its queries together).
    scored = []
    if subject_tokens and len(same_asset) < limit:
        candidates = qs.exclude(pk__in=[t.pk for t in same_asset]).values_list('pk', 'subject')[:200]
        for pk, subject in candidates:
            cand_tokens = {t.lower() for t in (subject or '').split() if len(t) >= 4}
            if not cand_tokens:
                continue
            overlap = len(subject_tokens & cand_tokens)
            if overlap == 0:
                continue
            # Jaccard-ish score
            score = overlap / float(len(subject_tokens | cand_tokens))
            if score >= 0.3:
                scored.append((pk, round(score, 2)))
        # Stable sort, as before: equal scores keep the newest-first order.
        scored.sort(key=lambda pair: pair[1], reverse=True)
        scored = scored[:limit - len(same_asset)]
        if scored:
            rows = qs.in_bulk([pk for pk, _score in scored])
            scored = [(rows[pk], score) for pk, score in scored if pk in rows]

    out = [(t, 1.0) for t in same_asset] + scored
    return out[:limit]
