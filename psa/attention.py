"""Needs attention: the tickets that need someone to act, ranked (Batch 2,
owner request 2026-12-09).

One definition, shared by the dashboard panel (core.dashboard_widgets
``attention`` / ``g_attention``) and the ticket list's ``?attention=`` filter,
so every count on the panel equals the rows of the list it links to.

Reasons
-------
Every ticket is open (psa.my_work.open_q: not closed, status not terminal).
Each reason reuses an existing predicate; nothing here invents a deadline.

Urgency tiers (dashboard redesign, Phase 152.7, owner spec 2026-12-15). The
reasons are ordered by tier, so a routine approval or a low-priority ticket can
never outrank a critical outage or a P1:

    1  critical         an open site outage (psa.routing AlertIncident on the
                        ticket), or clock running and P1 / a priority named
                        Critical, or impact Critical
    2  sla_breached     clock running, SLA deadline passed
                        (psa.my_work.sla_bucket_qs 'breached')
    3  high             clock running, P2 / a priority named High
    4  sla_at_risk      clock running, deadline within core.workspace.SLA_SOON
                        (sla_bucket_qs 'at_risk')
    5  unassigned       clock running, nobody assigned (nobody owns its SLA)
    6  escalated        escalated by the customer (Ticket.escalated_at)
       customer_replied the customer wrote after the last staff reply
                        (psa.my_work.customer_replied_q)
       first_response   clock running, no first response made yet
    7  held_reply       a public reply held for supervisor approval that this
                        viewer may approve (service_intelligence.communication
                        .can_approve: never the author)
       approval         a ticket approval this viewer can decide now, or a CAB
                        vote waiting on them (psa.ticket_workspace.approval_rows,
                        the ticket list's Approvals view), or a checklist
                        step waiting for an approval this viewer may give
                        (service_intelligence.workflows.can_approve_step, 115.21)
    8  followup         one of the viewer's own ticket reminders is due
                        (psa.reminders, private to their owner)

Before 152.7 the order put breached SLAs, held replies and approvals above
critical / high tickets; ``critical`` and ``high`` replace the old combined
``urgent`` reason (a ``?attention=urgent`` link now opens the unfiltered list).

A status that pauses the SLA clock (waiting on the customer or a vendor)
keeps a ticket out of the clock-based reasons; only an action someone owes
right now (an open outage, a held reply, an approval, an escalation, a
customer reply, a due reminder) brings a paused ticket back.

The order above is the precedence: a ticket shows once, with the first
reason that applies as its primary reason and the others as secondary
indicators. Rows sort by that rank, then the next SLA deadline (paused
clocks have none), the priority's sort order, age and id, so the order is
deterministic.

Scopes (whose tickets)
----------------------
    mine   assigned to the viewer, plus tickets where the viewer has a held
           reply or approval to decide or a reminder due
    team   assigned to the viewer or to anyone sharing one of their access
           groups (tech_access.TechnicianGroup), unassigned tickets, plus the
           viewer's own actions as for mine
    all    every ticket the viewer may see

A scope only narrows the ticket list's own scope (psa.views._scoped_ticket_qs,
optionally one customer); it never grants anything.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from django.db.models import BooleanField, Case, Count, DateTimeField, F, IntegerField, Q, Value, When
from django.utils import timezone

logger = logging.getLogger('psa.attention')

# key: (label, action needed, icon, tone), in precedence order.
REASONS = {
    'critical': ('Critical / outage', 'Restore service', 'fa-tower-broadcast', 'danger'),
    'sla_breached': ('SLA breached', 'Fix SLA breach', 'fa-circle-exclamation', 'danger'),
    'high': ('High priority', 'Work high-priority ticket', 'fa-bolt', 'danger'),
    'sla_at_risk': ('SLA at risk', 'Act before SLA', 'fa-hourglass-half', 'warning'),
    'unassigned': ('Unassigned', 'Assign an owner', 'fa-user-plus', 'warning'),
    'escalated': ('Escalated', 'Handle escalation', 'fa-arrow-up-right-dots', 'warning'),
    'customer_replied': ('Customer replied', 'Reply to customer', 'fa-reply', 'info'),
    'first_response': ('First response', 'Send first response', 'fa-comment-dots', 'info'),
    'held_reply': ('Held reply', 'Review held reply', 'fa-hand', 'info'),
    'approval': ('Approval', 'Decide approval', 'fa-circle-check', 'info'),
    'followup': ('Follow-up due', 'Follow up', 'fa-bell', 'neutral'),
}
ORDER = tuple(REASONS)
RANK = {k: i for i, k in enumerate(ORDER)}
# The owner's urgency tiers (1 = most urgent); see the module docstring.
TIER = {'critical': 1, 'sla_breached': 2, 'high': 3, 'sla_at_risk': 4, 'unassigned': 5,
        'escalated': 6, 'customer_replied': 6, 'first_response': 6,
        'held_reply': 7, 'approval': 7, 'followup': 8}
VIEWER_REASONS = ('held_reply', 'approval', 'followup')

SCOPES = {'mine': 'Mine', 'team': 'Team', 'all': 'All permitted clients'}

URGENT_CODES = ('P1', 'P2')
URGENT_NAMES = ('critical', 'high')
CRITICAL_CODES = ('P1',)
CRITICAL_NAMES = ('critical',)
HIGH_CODES = ('P2',)
HIGH_NAMES = ('high',)

# Bounds: rows read per viewer source; the panel shows at most PANEL_ROWS.
SOURCE_LIMIT = 200
PANEL_ROWS = 10

# A Q no row matches (an empty `pk__in` is avoided inside conditional
# aggregates).
NEVER = Q(pk__isnull=True)


def reason_label(key):
    return REASONS[key][0] if key in REASONS else ''


def urgent_priority_q(prefix: str = 'priority__') -> Q:
    q = Q(**{f'{prefix}code__in': URGENT_CODES})
    for name in URGENT_NAMES:
        q |= Q(**{f'{prefix}name__iexact': name})
    return q


def _priority_q(codes, names, prefix='priority__'):
    q = Q(**{f'{prefix}code__in': codes})
    for name in names:
        q |= Q(**{f'{prefix}name__iexact': name})
    return q


def critical_priority_q(prefix: str = 'priority__') -> Q:
    return _priority_q(CRITICAL_CODES, CRITICAL_NAMES, prefix)


def high_priority_q(prefix: str = 'priority__') -> Q:
    return _priority_q(HIGH_CODES, HIGH_NAMES, prefix) & ~critical_priority_q(prefix)


def outage_q():
    """An open site outage (psa.routing.AlertIncident) recorded on the ticket:
    several devices at one site offline together. The relation is stored by
    the alert pipeline, never guessed."""
    try:
        from psa.routing.models import AlertIncident
    except Exception:  # noqa: BLE001 — routing is optional
        return NEVER
    # Not correlated (no OuterRef): the reason Qs also run inside aggregates
    # over annotated querysets, which Django wraps in a subquery.
    return Q(pk__in=AlertIncident.objects.filter(status='open', ticket__isnull=False).values('ticket_id'))


def _ids_q(ids):
    return Q(pk__in=sorted(ids)) if ids else NEVER


# ---------------------------------------------------------------------------
# Viewer-specific sources (approvals, held replies, reminders)
# ---------------------------------------------------------------------------

@dataclass
class Viewer:
    """Ticket ids per viewer reason, and the sources that failed."""
    ids: dict = field(default_factory=lambda: {k: set() for k in VIEWER_REASONS})
    errors: list = field(default_factory=list)

    @property
    def all_ids(self):
        out = set()
        for v in self.ids.values():
            out |= v
        return out


def _held_ids(request, ticket_pks):
    from psa.visibility import is_msp_staff
    if not is_msp_staff(request.user):
        return set()
    from service_intelligence import communication as comm
    from service_intelligence.models import HeldReply
    held = (HeldReply.objects.filter(status='pending', ticket__in=ticket_pks)
            .exclude(author=request.user)
            .select_related('ticket', 'ticket__organization')
            .order_by('created_at', 'pk')[:SOURCE_LIMIT])
    return {h.ticket_id for h in held if comm.can_approve(request.user, h)}


def _approval_ids(request, tickets_qs):
    from psa.visibility import is_msp_staff
    if not is_msp_staff(request.user):
        return set()
    from psa.ticket_workspace import approval_rows
    return {r['ticket'].pk for r in approval_rows(request, tickets_qs)
            if r['ticket'] is not None and (r['can_decide'] or r['kind'] == 'cab')}


def _step_approval_ids(request, ticket_pks):
    """115.21: checklist steps waiting for an approval (requires_approval,
    not approved, still pending) that this viewer may approve
    (service_intelligence.workflows.can_approve_step, one check per
    customer)."""
    from psa.visibility import is_msp_staff
    if not is_msp_staff(request.user):
        return set()
    from service_intelligence.workflows import can_approve_step
    from .models import TicketChecklistItem
    rows = (TicketChecklistItem.objects
            .filter(ticket__in=ticket_pks, requires_approval=True, approved_at__isnull=True,
                    status=TicketChecklistItem.STATUS_PENDING, is_completed=False,
                    na_by_branch=False)
            .select_related('ticket').order_by('ticket_id', 'pk')[:SOURCE_LIMIT])
    allowed = {}
    out = set()
    for item in rows:
        org_id = item.ticket.organization_id
        if org_id not in allowed:
            allowed[org_id] = can_approve_step(request.user, item.ticket)
        if allowed[org_id]:
            out.add(item.ticket_id)
    return out


def _reminder_ids(request, tickets_qs, now):
    from psa.visibility import is_msp_staff
    if not is_msp_staff(request.user):
        return set()
    from psa.reminders import reminders_for
    return set(reminders_for(request.user, tickets_qs).filter(remind_at__lte=now)
               .values_list('ticket_id', flat=True)[:SOURCE_LIMIT])


def viewer_sources(request, tickets_qs, now=None):
    """Ticket ids where this viewer has something to do, among `tickets_qs`
    (open tickets of the viewer's scope). A failing source is recorded in
    `errors` and contributes nothing; it never takes the page down."""
    now = now or timezone.now()
    v = Viewer()
    pks = tickets_qs.values('pk')
    sources = (
        ('held_reply', lambda: _held_ids(request, pks)),
        ('approval', lambda: _approval_ids(request, tickets_qs) | _step_approval_ids(request, pks)),
        ('followup', lambda: _reminder_ids(request, tickets_qs, now)),
    )
    for key, fn in sources:
        try:
            v.ids[key] = set(fn())
        except Exception:  # noqa: BLE001 — one broken source must not hide the rest
            logger.exception('needs attention: %s source failed', key)
            v.errors.append(key)
    return v


# ---------------------------------------------------------------------------
# Predicates
# ---------------------------------------------------------------------------

def ensure_activity(qs):
    """qs with psa.my_work.annotate_activity()'s columns (added once)."""
    if 'sla_due_at' in qs.query.annotations:
        return qs
    from psa.my_work import annotate_activity
    return annotate_activity(qs)


def reason_qs(viewer, now=None):
    """{reason: Q} over an annotate_activity() queryset of open tickets."""
    from psa.my_work import EPOCH, sla_bucket_qs
    now = now or timezone.now()
    b = sla_bucket_qs('sla_due_at', now)
    running = Q(status__pauses_sla=False)
    q = {
        'critical': outage_q() | (running & (critical_priority_q() | Q(impact='critical'))),
        'sla_breached': b['breached'],
        'high': running & high_priority_q(),
        'sla_at_risk': b['at_risk'],
        'unassigned': running & Q(assigned_to__isnull=True),
        'escalated': Q(escalated_at__isnull=False),
        'customer_replied': (Q(customer_activity_at__gt=EPOCH)
                             & Q(customer_activity_at__gt=F('staff_activity_at'))),
        'first_response': running & Q(first_response_at__isnull=True),
        'held_reply': _ids_q(viewer.ids['held_reply']),
        'approval': _ids_q(viewer.ids['approval']),
        'followup': _ids_q(viewer.ids['followup']),
    }
    return {k: q[k] for k in ORDER}


def any_q(reasons):
    out = NEVER
    for q in reasons.values():
        out |= q
    return out


def team_user_ids(user):
    """The viewer and everyone sharing one of their access groups."""
    from django.contrib.auth import get_user_model
    ids = set(get_user_model().objects.filter(technician_groups__members=user)
              .values_list('pk', flat=True).distinct())
    ids.add(user.pk)
    return ids


def scope_q(user, scope, viewer):
    own = _ids_q(viewer.all_ids)
    if scope == 'mine':
        return Q(assigned_to=user) | own
    if scope == 'team':
        return (Q(assigned_to_id__in=sorted(team_user_ids(user))) | Q(assigned_to__isnull=True)
                | own)
    return Q()


def is_dispatcher(user):
    """Dispatchers and managers: assign rights at any customer
    (tickets_assign), superusers, and Django staff without a role (who
    reach every customer, psa.views._django_staff_without_role)."""
    if user.is_superuser:
        return True
    from psa.views import _django_staff_without_role
    if _django_staff_without_role(user):
        return True
    from accounts.permission_utils import orgs_with_perm
    return orgs_with_perm(user, 'tickets_assign') != set()


@dataclass
class Prepared:
    qs: object             # open, in scope, any reason; annotated with att_rank / att_due
    reasons: dict
    viewer: Viewer


def prepare(request, tickets_qs, scope='all', now=None, viewer=None):
    """Open tickets of `tickets_qs` in `scope` that need attention for any
    reason, annotated with ``att_rank`` (primary reason's rank) and
    ``att_due`` (next SLA deadline; none while the clock is paused)."""
    from psa.my_work import open_q
    now = now or timezone.now()
    base = ensure_activity(tickets_qs).filter(open_q())
    if viewer is None:
        viewer = viewer_sources(request, base, now)
    reasons = reason_qs(viewer, now)
    qs = base.filter(scope_q(request.user, scope, viewer)).filter(any_q(reasons))
    qs = qs.annotate(
        att_rank=Case(*[When(q, then=Value(RANK[k])) for k, q in reasons.items()],
                      default=Value(len(ORDER)), output_field=IntegerField()),
        att_due=Case(When(status__pauses_sla=True, then=Value(None)), default=F('sla_due_at'),
                     output_field=DateTimeField()),
    )
    return Prepared(qs=qs, reasons=reasons, viewer=viewer)


ORDERING = ('att_rank', F('att_due').asc(nulls_last=True), 'priority__sort_order', 'created_at', 'pk')


def filter_for_list(request, qs, reason, scope, now=None):
    """The ticket list's ``?attention=<reason|any>&ascope=<scope>`` filter.
    Returns the narrowed queryset, ordered like the panel."""
    p = prepare(request, qs, scope, now)
    out = p.qs
    if reason in p.reasons:
        out = out.filter(p.reasons[reason])
    return out


def counts(prepared):
    """{'total': n, reason: n...}: tickets having each reason (a ticket counts
    under every reason it has; total counts it once). One query."""
    agg = {k: Count('pk', filter=q) for k, q in prepared.reasons.items()}
    return prepared.qs.aggregate(total=Count('pk'), **agg)


def _ranked(prepared, limit, counts=None):
    """The first `limit` tickets in ORDERING. With `counts` (counts(): the
    tickets having each reason), one query over the tickets of the most
    urgent reasons only (152.78) instead of ranking every ticket that needs
    attention: walking the reasons in rank order, stop at the first reason
    that alone has `limit` tickets; every ticket outside those reasons has a
    later primary reason (att_rank), so the first `limit` rows are inside
    them. Reasons nobody has are left out of the predicate. Same rows, same
    order, one query whatever the data."""
    related = ('organization', 'site', 'priority', 'status', 'assigned_to')
    qs = prepared.qs
    if counts is not None:
        keys = []
        for key in sorted(ORDER, key=lambda k: RANK[k]):
            n = counts.get(key) or 0
            if n:
                keys.append(key)
            if n >= limit:
                break
        else:
            keys = None   # no reason alone fills the rows: rank them all
        if keys:
            cond = Q()
            for key in keys:
                cond |= prepared.reasons[key]
            qs = qs.filter(cond)
    return list(qs.select_related(*related).order_by(*ORDERING)[:limit])


def rows(prepared, limit=PANEL_ROWS, now=None, counts=None):
    """The first `limit` tickets with their reasons (two queries)."""
    now = now or timezone.now()
    tickets = _ranked(prepared, limit, counts)
    if not tickets:
        return []
    flags = {}
    sql_reasons = {k: q for k, q in prepared.reasons.items() if k not in VIEWER_REASONS}
    annotations = {f'f_{k}': Case(When(q, then=Value(True)), default=Value(False),
                                  output_field=BooleanField())
                   for k, q in sql_reasons.items()}
    for r in (prepared.qs.filter(pk__in=[t.pk for t in tickets])
              .annotate(**annotations).values('pk', *annotations)):
        flags[r['pk']] = {k for k in sql_reasons if r[f'f_{k}']}
    out = []
    for t in tickets:
        have = set(flags.get(t.pk, ()))
        for k in VIEWER_REASONS:
            if t.pk in prepared.viewer.ids[k]:
                have.add(k)
        keys = [k for k in ORDER if k in have]
        out.append(_row(t, keys, now))
    return out


def _short(delta):
    from psa.ticket_workspace import short_delta
    return short_delta(delta)


def _row(t, keys, now):
    from django.urls import reverse
    primary = keys[0] if keys else ''
    paused = bool(t.status_id and t.status.pauses_sla)
    due = None if paused else t.att_due
    if paused:
        deadline, tone = 'SLA paused', 'neutral'
    elif due is None:
        deadline, tone = 'No SLA', 'neutral'
    elif due < now:
        deadline, tone = f'{_short(now - due)} overdue', 'danger'
    else:
        # "Soon" is working time on the ticket's SLA calendar (93.2).
        from core.workspace import SLA_SOON
        from psa.sla import due_within
        deadline, tone = f'in {_short(due - now)}', 'warning' if due_within(t, due, now, SLA_SOON) else 'neutral'
    which = ''
    if due is not None:
        which = ('First response' if t.first_response_at is None and t.first_response_due_at is not None
                 else 'Resolution')
    owner = ''
    if t.assigned_to_id:
        owner = t.assigned_to.get_full_name() or t.assigned_to.get_username()
    from core.dashboard_widgets import short_age
    return {
        'pk': t.pk,
        'number': t.ticket_number,
        'subject': t.subject,
        'customer': t.organization.name if t.organization_id else '',
        'site': t.site.name if t.site_id else '',
        'priority': t.priority.code if t.priority_id else '',
        'priority_name': t.priority.name if t.priority_id else '',
        'urgent': bool(t.priority_id and (t.priority.code in URGENT_CODES
                                          or t.priority.name.lower() in URGENT_NAMES)),
        'status': t.status.name if t.status_id else '',
        'owner': owner,
        'age': short_age(t.created_at, now),
        'created_at': t.created_at,
        'reason': primary,
        'tier': TIER.get(primary, len(ORDER)),
        'parent_id': t.parent_ticket_id,
        'duplicate_of_id': t.duplicate_of_id,
        'reason_label': REASONS[primary][0] if primary else '',
        'action': REASONS[primary][1] if primary else '',
        'icon': REASONS[primary][2] if primary else '',
        'tone': REASONS[primary][3] if primary else 'neutral',
        'secondary': [{'key': k, 'label': REASONS[k][0], 'icon': REASONS[k][2], 'tone': REASONS[k][3]}
                      for k in keys[1:]],
        'due': due,
        'deadline': deadline,
        'deadline_which': which,
        'deadline_tone': tone,
        'url': reverse('psa:ticket_detail', args=[t.ticket_number]),
        'preview_url': reverse('psa:ticket_preview', args=[t.ticket_number]),
    }
