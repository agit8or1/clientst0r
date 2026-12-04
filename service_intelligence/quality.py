"""115.11 Quality Intelligence: closure requirements (no AI).

Public functions
----------------
resolve_policy(ticket)
    Which requirements apply to `ticket` and where each was inherited from
    (for the configuration preview and the readiness page).
closure_problems(ticket, user=None, *, summary=None, skip=())
    The applied requirements the ticket does not meet yet and that no active
    override covers: [{key, title, detail, fix_url}]. Empty = may close.
closure_status(ticket, user=None, *, summary=None)
    Every applied requirement with its state (met / missing / overridden).
closeout_messages(ticket, *, summary, show_labels, check_time)
    The strings psa.closeout.closeout_errors adds: the one hook every close
    path runs (web Close button and status menu, merge, change verification,
    mobile API, AI actions, RMM verify-and-close).
can_override(user, ticket) / can_manage_policies(user)
    Permission checks (see OVERRIDE_PERMISSION).
record_override(ticket, user, keys, reason, *, request=None)
    Writes ClosureOverride + an audit log entry.

Scope precedence (most specific first): customer, queue, ticket category
(type), priority, installation-wide. An installation-wide rule marked
mandatory cannot be switched off by a more specific rule. With no policy rows
nothing applies and closing behaves exactly as before.
"""
from __future__ import annotations

import logging

from django.urls import reverse

from service_intelligence.models.quality import (
    REQ_APPROVAL, REQ_CHECKLIST, REQ_CONFIRMED, REQ_DOCUMENTATION, REQ_EVIDENCE, REQ_NOTIFIED, REQ_POST_TEST,
    REQ_RESOLUTION, REQ_ROOT_CAUSE, REQ_TIME, REQUIREMENT_CHOICES, REQUIREMENT_KEYS, SCOPE_CUSTOMER,
    SCOPE_INSTALLATION, SCOPE_PRECEDENCE, SCOPE_PRIORITY, SCOPE_QUEUE, SCOPE_TICKET_TYPE,
)

logger = logging.getLogger('service_intelligence.quality')

# Overrides, supervisor approval and policy administration need this role
# permission (held by the Organization Administrator and Service Manager
# roles: "manage PSA workflow rules"), on the ticket's customer, as MSP staff.
OVERRIDE_PERMISSION = 'psa_manage_workflow_rules'

# Required checklist items stay a hard rule of the existing close-out (52.28),
# so this requirement can't be overridden here.
NOT_OVERRIDABLE = frozenset({REQ_CHECKLIST})

# "Resolution documented" asks for more than the close-out's non-empty summary.
MIN_RESOLUTION_CHARS = 20

TITLES = dict(REQUIREMENT_CHOICES)

DETAILS = {
    REQ_CHECKLIST: 'Complete the required checklist steps.',
    REQ_ROOT_CAUSE: 'Record the root cause of the problem.',
    REQ_RESOLUTION: f'Write a resolution summary of at least {MIN_RESOLUTION_CHARS} characters.',
    REQ_EVIDENCE: 'Attach evidence (screenshot, log, photo) to the ticket.',
    REQ_NOTIFIED: 'Send the customer a public reply after work started.',
    REQ_CONFIRMED: 'Record that the customer confirmed the fix.',
    REQ_APPROVAL: 'A supervisor must approve closing this ticket.',
    REQ_DOCUMENTATION: 'Link a KB article or document, or record what documentation was updated.',
    REQ_POST_TEST: 'Record a passed post-resolution test.',
    REQ_TIME: 'Log time on this ticket.',
}

SCOPE_ORDER = {s: i for i, s in enumerate(SCOPE_PRECEDENCE)}


# ---------------------------------------------------------------------------
# Policy resolution
# ---------------------------------------------------------------------------

def _matching_policies(ticket):
    from django.db.models import Q

    from service_intelligence.models.quality import ClosureRequirementPolicy
    q = Q(scope=SCOPE_INSTALLATION)
    if ticket.organization_id:
        q |= Q(scope=SCOPE_CUSTOMER, organization_id=ticket.organization_id)
    if ticket.queue_id:
        q |= Q(scope=SCOPE_QUEUE, queue_id=ticket.queue_id)
    if ticket.ticket_type_id:
        q |= Q(scope=SCOPE_TICKET_TYPE, ticket_type_id=ticket.ticket_type_id)
    if ticket.priority_id:
        q |= Q(scope=SCOPE_PRIORITY, priority_id=ticket.priority_id)
    return list(ClosureRequirementPolicy.objects.filter(q).select_related(
        'organization', 'queue', 'ticket_type', 'priority'))


def resolve_policy(ticket, policies=None):
    """{key: {key, title, enabled, mandatory, source, source_label, policy,
    guidance, overruled}} for every requirement that has a rule anywhere in
    the ticket's scopes. `enabled` is the effective answer; `source` is the
    scope that decided it; `overruled` lists more specific rules that a
    mandatory installation rule overrode."""
    policies = _matching_policies(ticket) if policies is None else policies
    by_key = {}
    for p in policies:
        by_key.setdefault(p.requirement, []).append(p)
    out = {}
    for key in REQUIREMENT_KEYS:
        rows = sorted(by_key.get(key, []), key=lambda p: SCOPE_ORDER.get(p.scope, 99))
        if not rows:
            continue
        mandatory = next((p for p in rows if p.scope == SCOPE_INSTALLATION and p.mandatory and p.enabled), None)
        if mandatory is not None:
            decider = mandatory
            overruled = [p for p in rows if p is not mandatory and not p.enabled]
        else:
            decider = rows[0]
            overruled = []
        out[key] = {
            'key': key,
            'title': TITLES[key],
            'enabled': bool(decider.enabled),
            'mandatory': mandatory is not None,
            'source': decider.scope,
            'source_label': decider.scope_label,
            'policy': decider,
            'guidance': decider.guidance or next((p.guidance for p in rows if p.guidance), ''),
            'overruled': overruled,
            'considered': rows,
        }
    return out


def applied_requirements(ticket, policies=None):
    return [r for r in resolve_policy(ticket, policies).values() if r['enabled']]


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------

def _record(ticket):
    from service_intelligence.models.quality import TicketClosureRecord
    return TicketClosureRecord.objects.filter(ticket_id=ticket.pk).first() or TicketClosureRecord(ticket=ticket)


def _cycle_start(record):
    return record.cycle_started_at


def _work_started_at(ticket, record):
    first = (ticket.time_entries.order_by('started_at').values_list('started_at', flat=True).first())
    start = first or ticket.created_at
    if record.cycle_started_at and (start is None or record.cycle_started_at > start):
        start = record.cycle_started_at
    return start


def _met(key, ticket, record, summary):
    """True when `ticket` satisfies requirement `key`."""
    if key == REQ_CHECKLIST:
        return not ticket.has_outstanding_checklist
    if key == REQ_ROOT_CAUSE:
        return bool((record.root_cause or '').strip())
    if key == REQ_RESOLUTION:
        text = (summary if summary is not None else ticket.resolution_summary) or ''
        return len(text.strip()) >= MIN_RESOLUTION_CHARS
    if key == REQ_EVIDENCE:
        return ticket.attachments.exists()
    if key == REQ_NOTIFIED:
        from psa.visibility import msp_staff_q
        from django.contrib.auth import get_user_model
        staff_ids = get_user_model().objects.filter(msp_staff_q()).values('pk')
        return ticket.comments.filter(
            is_internal=False, is_system=False, author_id__in=staff_ids,
            created_at__gte=_work_started_at(ticket, record),
        ).exists()
    if key == REQ_CONFIRMED:
        return record.in_cycle(record.customer_confirmed_at)
    if key == REQ_APPROVAL:
        return record.in_cycle(record.supervisor_approved_at)
    if key == REQ_DOCUMENTATION:
        if ticket.related_kb_article_id or ticket.related_documentation_id:
            return True
        if record.documentation_updated_at and (record.documentation_note or '').strip():
            return True
        return ticket.kb_links.exists()
    if key == REQ_POST_TEST:
        return bool(record.post_test_passed) and record.in_cycle(record.post_test_at)
    if key == REQ_TIME:
        return ticket.time_entries.filter(ended_at__isnull=False, duration_minutes__gt=0).exists()
    return True


def active_overrides(ticket, record=None):
    from service_intelligence.models.quality import ClosureOverride
    record = record or _record(ticket)
    qs = ClosureOverride.objects.filter(ticket_id=ticket.pk).select_related('user')
    if record.cycle_started_at:
        qs = qs.filter(created_at__gte=record.cycle_started_at)
    return list(qs)


def overridden_keys(overrides):
    keys = set()
    for o in overrides:
        keys.update(k for k in (o.requirements or []) if k not in NOT_OVERRIDABLE)
    return keys


def fix_url(ticket, key):
    """Where to fix `key` (the readiness page, or the ticket's own panel)."""
    number = ticket.ticket_number
    detail = reverse('psa:ticket_detail', kwargs={'ticket_number': number})
    readiness = reverse('service_intelligence:quality_ticket', kwargs={'ticket_number': number})
    return {
        REQ_CHECKLIST: detail + '#closeout-checklist',
        REQ_RESOLUTION: detail + '#closeTicketModal',
        REQ_EVIDENCE: detail + '#composer',
        REQ_NOTIFIED: detail + '#composer',
        REQ_TIME: detail + '#conversation',
    }.get(key, readiness + f'#req-{key}')


def closure_status(ticket, user=None, *, summary=None, policies=None):
    """Every applied requirement as {key, title, detail, guidance, source,
    source_label, mandatory, state ('met'|'missing'|'overridden'), fix_url}."""
    applied = applied_requirements(ticket, policies)
    if not applied:
        return []
    record = _record(ticket)
    overrides = active_overrides(ticket, record)
    covered = overridden_keys(overrides)
    rows = []
    for req in applied:
        key = req['key']
        if _met(key, ticket, record, summary):
            state = 'met'
        elif key in covered:
            state = 'overridden'
        else:
            state = 'missing'
        rows.append({
            'key': key, 'title': req['title'], 'detail': DETAILS[key], 'guidance': req['guidance'],
            'source': req['source'], 'source_label': req['source_label'], 'mandatory': req['mandatory'],
            'state': state, 'fix_url': fix_url(ticket, key), 'overridable': key not in NOT_OVERRIDABLE,
        })
    return rows


def closure_problems(ticket, user=None, *, summary=None, skip=()):
    """Unmet, not-overridden requirements: [{key, title, detail, fix_url}].

    `summary`: the resolution text being submitted (the close-out form's,
    before it is saved). `skip`: requirement keys this path doesn't check
    (a merge has no time of its own to log)."""
    return [
        {'key': r['key'], 'title': r['title'], 'detail': r['guidance'] or r['detail'],
         'fix_url': r['fix_url']}
        for r in closure_status(ticket, user, summary=summary)
        if r['state'] == 'missing' and r['key'] not in skip
    ]


def closeout_messages(ticket, *, summary=None, show_labels=True, check_time=True,
                      checklist_reported=False):
    """Messages for psa.closeout.closeout_errors (the single close-out check).

    Fails closed: if the requirements can't be evaluated the close is
    refused with an explanation rather than let through unchecked."""
    skip = set()
    if not check_time:
        skip.add(REQ_TIME)
    if checklist_reported:
        skip.add(REQ_CHECKLIST)  # the close-out already said so
    try:
        problems = closure_problems(ticket, summary=summary, skip=skip)
    except Exception:  # noqa: BLE001
        logger.exception('closure requirements check failed for ticket %s', getattr(ticket, 'pk', None))
        return ['Closure requirements could not be checked; try again or ask an administrator.']
    if not problems:
        return []
    if not show_labels:
        return ['Closure requirements for this ticket are not met yet.']
    return [f'Closure requirement not met — {p["title"]}: {p["detail"]}' for p in problems]


# ---------------------------------------------------------------------------
# Permissions and overrides
# ---------------------------------------------------------------------------

def can_override(user, ticket):
    """MSP staff holding OVERRIDE_PERMISSION on the ticket's customer."""
    from accounts.permission_utils import user_has_org_perm
    from psa.visibility import is_msp_staff
    if not is_msp_staff(user):
        return False
    return user_has_org_perm(user, ticket.organization_id, OVERRIDE_PERMISSION)


def can_approve(user, ticket):
    """Supervisor approval: the same permission, and not one's own ticket
    (superusers excepted, so a one-person shop can still close)."""
    if not can_override(user, ticket):
        return False
    return user.is_superuser or ticket.assigned_to_id != user.pk


def can_manage_policies(user):
    from accounts.permission_utils import user_has_perm
    from psa.visibility import is_msp_staff
    return is_msp_staff(user) and user_has_perm(user, OVERRIDE_PERMISSION)


def _audit(request, user, ticket, description, extra):
    from audit.models import AuditLog
    ip = None
    path = ''
    if request is not None:
        from core.client_ip import get_client_ip
        ip = get_client_ip(request)
        path = request.path
    AuditLog.log(
        user=user, action='update', organization=ticket.organization,
        object_type='psa.Ticket', object_id=ticket.pk, object_repr=ticket.ticket_number,
        description=description, ip_address=ip, path=path, extra_data=extra,
    )


def record_override(ticket, user, keys, reason, *, request=None):
    """Record an override. Raises PermissionDenied / ValueError."""
    from django.core.exceptions import PermissionDenied

    from service_intelligence.models.quality import ClosureOverride
    if not can_override(user, ticket):
        raise PermissionDenied('You may not override closure requirements on this ticket.')
    reason = (reason or '').strip()
    if len(reason) < 10:
        raise ValueError('Give a reason of at least 10 characters for the override.')
    keys = [k for k in dict.fromkeys(keys or []) if k in REQUIREMENT_KEYS]
    if not keys:
        raise ValueError('Pick at least one requirement to override.')
    blocked = [k for k in keys if k in NOT_OVERRIDABLE]
    if blocked:
        raise ValueError('Required checklist steps cannot be overridden; complete or remove them.')
    override = ClosureOverride.objects.create(ticket=ticket, user=user, requirements=keys, reason=reason[:5000])
    _audit(request, user, ticket,
           f'Closure requirements overridden on {ticket.ticket_number}: {", ".join(TITLES[k] for k in keys)}',
           {'event': 'closure_override', 'override_id': override.pk, 'requirements': keys, 'reason': reason[:1000]})
    try:
        from psa.models import TicketComment
        TicketComment.objects.create(
            ticket=ticket, author=user, is_internal=True, is_system=True,
            body=(f'Closure requirements overridden by {user.username}: '
                  f'{", ".join(TITLES[k] for k in keys)}. Reason: {reason[:1000]}'))
    except Exception:  # noqa: BLE001 — the override and audit entry are the record
        logger.exception('override note failed for ticket %s', ticket.pk)
    return override


def audit_record_change(request, ticket, description, extra):
    _audit(request, request.user, ticket, description, extra)
