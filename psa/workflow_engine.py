"""
PSA workflow rule engine.

Fires from psa/signals.py on ticket and comment events. Each rule is a
small JSON DSL — evaluate the condition, run the actions in order. Rule
errors are caught and stored on the rule row so a single bad rule never
breaks ticket save flow.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from django.contrib.auth.models import User
from django.utils import timezone


logger = logging.getLogger('psa.workflow_engine')

# fire_rule chains: the rules currently running on this thread, outermost
# first. A rule that is already in the chain is refused (a loop), and so is
# a chain deeper than MAX_CHAIN_DEPTH. psa.workflow_graph validates the same
# at save time; this is the run-time backstop for rules saved before that.
import threading as _threading

_chain_state = _threading.local()
MAX_CHAIN_DEPTH = 8
# Actions one top-level ticket event may run in total, across every rule it
# sets off (rules reacting to other rules' saves included). A backstop: the
# chain check below already stops a rule re-entering itself.
MAX_ACTIONS_PER_EVENT = 50


# Roadmap 91.1 / 91.9: firing limits across events. A rule may run at most
# max_fires_per_hour times in any hour (all tickets) and
# max_fires_per_ticket_per_hour times on one ticket; blank on the rule = these
# defaults (settings PSA_WORKFLOW_MAX_FIRES_PER_HOUR /
# PSA_WORKFLOW_MAX_FIRES_PER_TICKET_PER_HOUR). Counted from the run log
# (psa.workflow_runs), which keeps at most 500 runs per rule, so a per-rule
# limit can never be set above that.
DEFAULT_MAX_FIRES_PER_HOUR = 300
DEFAULT_MAX_FIRES_PER_TICKET_PER_HOUR = 20
LIMIT_CEILING = 500
LIMIT_WINDOW_SECONDS = 3600


def default_limits():
    """(per rule per hour, per ticket per hour) install-wide defaults."""
    from django.conf import settings as _s

    def _val(name, fallback):
        try:
            v = int(getattr(_s, name, fallback))
        except (TypeError, ValueError):
            v = fallback
        return max(1, min(LIMIT_CEILING, v))
    return (_val('PSA_WORKFLOW_MAX_FIRES_PER_HOUR', DEFAULT_MAX_FIRES_PER_HOUR),
            _val('PSA_WORKFLOW_MAX_FIRES_PER_TICKET_PER_HOUR', DEFAULT_MAX_FIRES_PER_TICKET_PER_HOUR))


def effective_limits(rule):
    """(per rule per hour, per ticket per hour) for `rule`."""
    per_rule, per_ticket = default_limits()
    if getattr(rule, 'max_fires_per_hour', None):
        per_rule = max(1, min(LIMIT_CEILING, int(rule.max_fires_per_hour)))
    if getattr(rule, 'max_fires_per_ticket_per_hour', None):
        per_ticket = max(1, min(LIMIT_CEILING, int(rule.max_fires_per_ticket_per_hour)))
    return per_rule, per_ticket


def limit_problem(rule, ticket):
    """Why `rule` may not run on `ticket` now (its firing limits), or ''.
    Returns (reason, per_ticket) where per_ticket says which limit was hit."""
    from datetime import timedelta
    from .models import WorkflowRuleRun
    per_rule, per_ticket = effective_limits(rule)
    since = timezone.now() - timedelta(seconds=LIMIT_WINDOW_SECONDS)
    recent = WorkflowRuleRun.objects.filter(rule_id=rule.pk, started_at__gte=since).exclude(outcome='rate_limited')
    if getattr(ticket, 'pk', None) and recent.filter(ticket_id=ticket.pk).count() >= per_ticket:
        return (f'firing limit: already ran {per_ticket} time{"s" if per_ticket != 1 else ""} on ticket '
                f'{ticket.ticket_number} in the last hour; not run'), True
    if recent.count() >= per_rule:
        return (f'firing limit: already ran {per_rule} time{"s" if per_rule != 1 else ""} in the last hour; '
                'not run'), False
    return '', False


def _chain():
    stack = getattr(_chain_state, 'stack', None)
    if stack is None:
        stack = _chain_state.stack = []
    return stack


# ---- Condition evaluator --------------------------------------------------

def _get(ticket, key: str):
    """Pull a comparable scalar from the ticket for condition checking."""
    if key == 'priority':
        return getattr(getattr(ticket, 'priority', None), 'code', None)
    if key == 'queue':
        return getattr(getattr(ticket, 'queue', None), 'name', None)
    if key == 'status':
        return getattr(getattr(ticket, 'status', None), 'slug', None)
    if key == 'ticket_type':
        return getattr(getattr(ticket, 'ticket_type', None), 'slug', None)
    if key == 'is_unassigned':
        return ticket.assigned_to_id is None
    if key == 'is_paused':
        try:
            return bool(ticket.status_id and ticket.status.pauses_sla)
        except Exception:
            return False
    if key == 'subject':
        return ticket.subject or ''
    if key == 'waiting_on_vendor':
        return bool(getattr(ticket, 'waiting_on_vendor', False))
    if key == 'sla_pct_elapsed':
        # Phase 14 v3 (v3.17.286): SLA-driven automation.
        # Returns 0..100+ percent of resolution SLA window elapsed.
        # 0 if no resolution_due_at is set on the ticket.
        return _sla_pct_elapsed(ticket)
    return None


def _sla_pct_elapsed(ticket) -> float:
    """How far through the resolution-SLA window the ticket is, in working
    time on the ticket's SLA calendar (93.2, psa.sla.pct_elapsed)."""
    from .sla import pct_elapsed
    return pct_elapsed(ticket)


SPECIAL_CONDITION_KEYS = ('any', 'all', 'subject_contains', 'sla_pct_at_least', 'awaiting_reply_from')


def matches(ticket, condition: Dict[str, Any]) -> bool:
    """Evaluate a single condition dict against a ticket. Empty = always True."""
    if not condition:
        return True
    if not isinstance(condition, dict):
        return False

    # Boolean combinators
    if 'any' in condition:
        return any(matches(ticket, c) for c in (condition.get('any') or []))
    if 'all' in condition:
        return all(matches(ticket, c) for c in (condition.get('all') or []))

    # Specials
    if 'subject_contains' in condition:
        needle = (condition['subject_contains'] or '').lower()
        if needle and needle not in (ticket.subject or '').lower():
            return False

    # Phase 14 v3 (v3.17.286): SLA-percent threshold. Truthy when the
    # ticket has burned through at least N% of its resolution SLA window.
    if 'sla_pct_at_least' in condition:
        try:
            threshold = float(condition['sla_pct_at_least'])
        except (TypeError, ValueError):
            return False
        if _sla_pct_elapsed(ticket) < threshold:
            return False

    # Roadmap 91.6: true while the ticket awaits a public reply from that
    # party (psa.workflow_timing.awaiting).
    if 'awaiting_reply_from' in condition:
        from .workflow_timing import awaiting
        if not awaiting(ticket, str(condition['awaiting_reply_from'] or '')):
            return False

    # Generic field comparisons
    for key, val in condition.items():
        if key in SPECIAL_CONDITION_KEYS:
            continue
        if key.endswith('__in'):
            base = key[:-4]
            cur = _get(ticket, base)
            if cur not in (val or []):
                return False
        elif key.endswith('__not'):
            base = key[:-5]
            cur = _get(ticket, base)
            if cur == val:
                return False
        else:
            cur = _get(ticket, key)
            if cur != val:
                return False
    return True


# ---- Action runner --------------------------------------------------------

def _resolve_user(username: Optional[str]) -> Optional[User]:
    if not username:
        return None
    return User.objects.filter(username=username, is_active=True).first()


class ActionSkipped(Exception):
    """An action that was not carried out; the rule's other actions still run
    and the reason is kept on the rule's last error."""


class BudgetExceeded(ValueError):
    """More than MAX_ACTIONS_PER_EVENT actions for one ticket event (a
    ValueError, as before; the subclass lets the run log tell it apart)."""


class ActionHeld(ActionSkipped):
    """An action that was recorded but waits for a person (a charge above the
    rule's automatic limit, roadmap 91.4). Not an error on the rule."""


class TransientActionError(RuntimeError):
    """A failure worth another attempt (a mail server that did not answer).
    The rest of the branch is retried with backoff (roadmap 91.7)."""


# What counts as transient: the class above and operating-system level errors
# (connection refused or reset, timeouts, SMTP errors). Anything else is a
# definite failure and is not retried.
TRANSIENT_ERRORS = (TransientActionError, OSError)

# Steps that stop the branch and keep the rest for later (roadmap 91.6):
# psa.workflow_pending stores them.
PAUSE_TYPES = ('delay', 'wait_until', 'require_approval')


class LoopRefused(ValueError):
    """fire_rule refused: the target is already running, or the chain is too
    deep (a ValueError, as before)."""


def _staff_q():
    """The assignment pools: MSP staff (superusers and User Type Staff, not
    the Django admin-site flag, 117.44)."""
    from .visibility import msp_staff_q
    return msp_staff_q()


def _assignable(ticket, users):
    """Users from ``users`` who may be given this ticket (SR-03)."""
    from .routing.engine import assignment_problem
    return [u for u in users if assignment_problem(u, ticket) is None]


def _check_assignee(ticket, user, action):
    from .routing.engine import assignment_problem
    problem = assignment_problem(user, ticket)
    if problem:
        raise ActionSkipped(f'{action}: {user.username} was not assigned ({problem})')


def _check_watcher(ticket, user):
    """Staff pass the assignment check; a customer user may only watch their
    own organization's tickets."""
    from .visibility import is_msp_staff
    if is_msp_staff(user):
        from .routing.engine import assignment_problem
        problem = assignment_problem(user, ticket)
    else:
        from accounts.models import Membership
        own = Membership.objects.filter(user=user, organization_id=ticket.organization_id, is_active=True).exists()
        problem = None if own else 'not a member of this customer'
    if problem:
        raise ActionSkipped(f'add_watcher: {user.username} was not added ({problem})')


def _create_charge_row(Charge, ticket, client, description, amount, action, is_credit, date_cls):
    return Charge.objects.create(
        organization=ticket.organization,
        client_org=client,
        description=description,
        amount=amount,
        currency=action.get('currency') or 'USD',
        charge_date=date_cls.today(),
        is_credit=is_credit,
        recurrence='once',
        notes=f'Auto-created by workflow rule for ticket {ticket.ticket_number}',
    )


def notify_recipient(ticket, action) -> User:
    """The staff user a notify_user step writes to ("@assignee" = the
    ticket's technician). Raises ActionSkipped when there is nobody allowed."""
    name = (action.get('username') or '').strip()
    if name == '@assignee':
        user = ticket.assigned_to if ticket.assigned_to_id else None
    else:
        user = _resolve_user(name)
    if user is None or not user.is_active:
        raise ActionSkipped(f'notify_user: no active user {name!r}')
    from .routing.engine import assignment_problem
    from .visibility import is_msp_staff
    problem = None if is_msp_staff(user) else 'not MSP staff'
    problem = problem or assignment_problem(user, ticket)
    if problem:
        raise ActionSkipped(f'notify_user: {user.username} was not notified ({problem})')
    if not user.email:
        raise ActionSkipped(f'notify_user: {user.username} has no e-mail address')
    return user


def _notify_user(ticket, action):
    """E-mail a technician about the ticket (roadmap 91.6). A mail server
    failure is transient: the step is retried with backoff (91.7)."""
    from django.conf import settings as _s
    from django.core.mail import send_mail

    from .notifications import _ticket_url
    user = notify_recipient(ticket, action)
    subject = ' '.join(str(action.get('subject') or 'Workflow notification').split())[:150]
    message = str(action.get('message') or '').strip()[:2000]
    body = (f'{message}\n\n' if message else '') + (
        f'Ticket {ticket.ticket_number}: {ticket.subject}\nOpen it: {_ticket_url(ticket)}\n')
    try:
        send_mail(subject=f'[{ticket.ticket_number}] {subject}', message=body,
                  from_email=getattr(_s, 'DEFAULT_FROM_EMAIL', None) or 'noreply@localhost',
                  recipient_list=[user.email], fail_silently=False)
    except OSError as exc:  # SMTP errors, refused or reset connections, timeouts
        raise TransientActionError(f'notify_user: mail to {user.username} not sent ({type(exc).__name__})') from exc


def _set_vendor_follow_up(ticket, action):
    """Mark the ticket as waiting on the vendor and set when to chase them."""
    from .workflow_timing import add, parse_duration
    duration = parse_duration(action.get('in') or action)
    ticket.waiting_on_vendor = True
    ticket.vendor_follow_up_at = add(ticket, timezone.now(), duration)
    ticket.save(update_fields=['waiting_on_vendor', 'vendor_follow_up_at', 'updated_at'])


# ---- Pool assignment pickers (read-only; shared with the dry run) -----------

def pick_round_robin(ticket, action) -> User:
    """The active staff user (optionally in `group`) who may be given this
    ticket and was assigned least recently; never-assigned users first, then
    lowest pk. Raises ActionSkipped when nobody qualifies. Reads only."""
    from .models import Ticket as _T
    from django.db.models import Max
    candidates = User.objects.filter(_staff_q(), is_active=True)
    grp = action.get('group')
    if grp:
        candidates = candidates.filter(groups__name=grp)
    candidates = _assignable(ticket, candidates)
    if not candidates:
        raise ActionSkipped('assign_round_robin: no technician in the pool may be given this customer\'s tickets')
    last_assigned = (_T.objects
                     .filter(assigned_to__in=candidates)
                     .values('assigned_to_id')
                     .annotate(latest=Max('updated_at')))
    latest_by_user = {r['assigned_to_id']: r['latest'] for r in last_assigned}
    return sorted(
        candidates,
        key=lambda u: (
            latest_by_user.get(u.id) is not None,
            latest_by_user.get(u.id),
            u.id,
        ),
    )[0]


def _least_loaded(candidates, allowed):
    from django.db.models import Count, Q as _Q
    return candidates.filter(pk__in=allowed).annotate(
        open_count=Count('psa_assigned_tickets',
                         filter=~_Q(psa_assigned_tickets__status__is_terminal=True)),
    ).order_by('open_count', 'id').first()


def pick_skill_match(ticket, action) -> User:
    """A member of the action's `skill_group` who may be given this ticket,
    fewest open tickets first. Reads only."""
    skill = (action.get('skill_group') or '').strip()
    if not skill:
        raise ValueError('assign_skill_match requires "skill_group"')
    candidates = User.objects.filter(_staff_q(), is_active=True, groups__name=skill)
    allowed = [u.pk for u in _assignable(ticket, candidates)]
    if not allowed:
        raise ActionSkipped('assign_skill_match: no technician in the group may be given this customer\'s tickets')
    return _least_loaded(candidates, allowed)


def pick_load_balanced(ticket, action) -> User:
    """The active staff user (optionally in `group`) with the fewest open
    tickets who may be given this ticket. Reads only."""
    candidates = User.objects.filter(_staff_q(), is_active=True)
    grp = action.get('group')
    if grp:
        candidates = candidates.filter(groups__name=grp)
    allowed = [u.pk for u in _assignable(ticket, candidates)]
    if not allowed:
        raise ActionSkipped('assign_load_balanced: no technician in the pool may be given this customer\'s tickets')
    return _least_loaded(candidates, allowed)


def parse_charge_amount(action):
    """The create_charge amount as a positive Decimal (ValueError otherwise)."""
    from decimal import Decimal as _D
    try:
        amount = _D(str(action.get('amount') or '0'))
    except Exception:
        raise ValueError('create_charge: invalid "amount"')
    if amount <= 0:
        raise ValueError('create_charge: "amount" must be positive')
    return amount


def charge_needs_approval(rule_pk, amount) -> bool:
    """True when a create_charge of `amount` by rule `rule_pk` must wait for
    billing approval: the rule has no automatic limit, or the amount is
    above it (roadmap 91.4)."""
    from .models import WorkflowRule
    limit = WorkflowRule.objects.filter(pk=rule_pk).values_list('charge_auto_limit', flat=True).first()
    return limit is None or amount > limit


def find_chained_rule(ticket, name):
    """The active rule `name` a fire_rule step on this ticket runs: MSP-wide
    or the ticket's own customer's (None when there is none)."""
    from .models import WorkflowRule
    from django.db.models import Q
    return WorkflowRule.objects.filter(
        Q(organization__isnull=True) | Q(organization_id=ticket.organization_id),
        name=name, is_active=True,
    ).first()


def in_dry_run() -> bool:
    """True while psa.workflow_dry_run is planning on this thread."""
    return bool(getattr(_chain_state, 'dry_run', False))


class DryRunViolation(RuntimeError):
    """Something tried to run a workflow action during a dry run."""


def run_action(ticket, action: Dict[str, Any]) -> None:
    """Run a single action dict against a ticket. Raises on bad input.
    Inside a rule firing, the step and its result go to the run log
    (psa.workflow_runs, roadmap 91.2)."""
    if in_dry_run():
        raise DryRunViolation('workflow actions cannot run during a dry run')
    from . import workflow_runs
    entry = workflow_runs.action_started(action, len(_chain()))
    try:
        _run_action(ticket, action)
    except ActionHeld as exc:
        workflow_runs.action_done(entry, 'held', exc)
        raise
    except ActionSkipped as exc:
        workflow_runs.action_done(entry, 'refused', exc)
        raise
    except TRANSIENT_ERRORS as exc:
        workflow_runs.action_done(entry, 'retry', exc)
        raise
    except Exception as exc:
        workflow_runs.action_done(entry, 'error', exc)
        raise
    workflow_runs.action_done(entry, 'ok')


def _run_action(ticket, action: Dict[str, Any]) -> None:
    if in_dry_run():
        # Roadmap 91.3: a dry run plans actions, it never carries them out.
        raise DryRunViolation('workflow actions cannot run during a dry run')
    used = 0
    if _chain():  # inside a rule firing: count against the event's budget
        used = getattr(_chain_state, 'actions', 0) + 1
        _chain_state.actions = used
    if used > MAX_ACTIONS_PER_EVENT:
        raise BudgetExceeded(f'more than {MAX_ACTIONS_PER_EVENT} workflow actions for one ticket '
                             'event; the remaining actions were not run')
    from .models import (
        Queue, TicketComment, TicketPriority, TicketWatcher,
    )
    atype = (action or {}).get('type', '')

    if atype == 'set_priority':
        code = action.get('code')
        p = TicketPriority.objects.filter(code=code).first()
        if p:
            from .sla import DUE_DATE_FIELDS, recompute_for_priority_change
            prior_priority_id = ticket.priority_id
            ticket.priority = p
            # 93.4: the SLA deadlines follow the new priority (pause credit
            # kept), in the same save; unchanged priority leaves them alone.
            fields = ['priority', 'updated_at']
            if recompute_for_priority_change(ticket, prior_priority_id, save=False):
                fields[1:1] = DUE_DATE_FIELDS
            ticket.save(update_fields=fields)

    elif atype == 'set_queue':
        name = action.get('name')
        q = Queue.objects.filter(name=name, is_active=True).first()
        if q:
            ticket.queue = q
            ticket.save(update_fields=['queue', 'updated_at'])

    elif atype == 'assign_to':
        u = _resolve_user(action.get('username'))
        if u:
            _check_assignee(ticket, u, 'assign_to')
            ticket.assigned_to = u
            ticket.save(update_fields=['assigned_to', 'updated_at'])

    elif atype == 'add_watcher':
        u = _resolve_user(action.get('username'))
        if u:
            _check_watcher(ticket, u)
            TicketWatcher.objects.get_or_create(ticket=ticket, user=u)

    elif atype == 'add_internal_note':
        body = (action.get('body') or '').strip()
        if body:
            TicketComment.objects.create(
                ticket=ticket, body=body[:5000],
                is_internal=True, is_system=True,
                source='workflow',
            )

    elif atype == 'add_tag':
        tag = (action.get('tag') or '').strip()
        if tag:
            tags = list(ticket.tags or [])
            if tag not in tags:
                tags.append(tag)
                ticket.tags = tags
                ticket.save(update_fields=['tags', 'updated_at'])

    elif atype == 'assign_round_robin':
        # Phase 14 v8 (v3.17.287): the pool member assigned least recently.
        ticket.assigned_to = pick_round_robin(ticket, action)
        ticket.save(update_fields=['assigned_to', 'updated_at'])

    elif atype == 'assign_skill_match':
        # Phase 14 v8 (v3.17.287): a member of `skill_group`, fewest open
        # tickets first.
        ticket.assigned_to = pick_skill_match(ticket, action)
        ticket.save(update_fields=['assigned_to', 'updated_at'])

    elif atype == 'assign_load_balanced':
        # Phase 14 v8 (v3.17.287): fewest currently-open assigned tickets.
        ticket.assigned_to = pick_load_balanced(ticket, action)
        ticket.save(update_fields=['assigned_to', 'updated_at'])

    elif atype == 'create_charge':
        # Phase 14 v11 (v3.17.289): cross-module — when a ticket workflow
        # decides to bill the client (e.g. after-hours emergency, expedited
        # part), record a one-off Charge against the ticket's organization.
        from datetime import date as _d
        from .models import Charge as _C
        amount = parse_charge_amount(action)
        description = (action.get('description') or
                        f'Auto-charge for ticket {ticket.ticket_number}')[:300]
        is_credit = bool(action.get('is_credit'))
        # The MSP tenant that owns the workflow rule = ticket.organization;
        # the client to bill is the same since tickets are filed against
        # the client_org. Some installs use a separate `organization` for
        # the MSP and `client_org` for the customer; default to ticket.organization
        # for both, which works for single-tenant SaaS.
        client = getattr(ticket, 'client_org', None) or ticket.organization
        # Billing once per (rule, ticket), whatever re-fires the rule
        # (security review SR-01). The key row is claimed first, inside the
        # same transaction as the charge, so two concurrent firings cannot
        # both bill.
        from django.db import IntegrityError, transaction
        from .models import WorkflowCharge as _WC
        chain = _chain()
        if not chain or not ticket.pk:
            raise ActionSkipped('create_charge: only a saved workflow rule can create a charge')
        rule_pk = chain[-1]
        if _WC.objects.filter(rule_id=rule_pk, ticket_id=ticket.pk).exists():
            raise ActionSkipped(f'create_charge: ticket {ticket.ticket_number} was already charged by this rule')
        currency = (action.get('currency') or 'USD')[:8]
        # Roadmap 91.4: only amounts up to the rule's automatic limit are
        # billed at once; anything larger (every charge when the rule has no
        # limit) is held for someone with billing_manage_charges.
        held = charge_needs_approval(rule_pk, amount)
        try:
            with transaction.atomic():
                key = _WC.objects.create(
                    rule_id=rule_pk, ticket_id=ticket.pk,
                    status=_WC.STATUS_PENDING if held else _WC.STATUS_CREATED,
                    amount=amount, currency=currency, description=description, is_credit=is_credit)
                if not held:
                    key.charge = _create_charge_row(_C, ticket, client, description, amount,
                                                    action, is_credit, _d)
                    key.save(update_fields=['charge'])
        except IntegrityError:
            raise ActionSkipped(f'create_charge: ticket {ticket.ticket_number} was already charged by this rule')
        if held:
            logger.info('workflow rule %s held a charge on ticket %s for approval (%s %s)', rule_pk, ticket.pk,
                        amount, currency)
            raise ActionHeld(f'create_charge: {amount} {currency} waits for billing approval '
                             "(above this rule's automatic charge limit)")
        logger.info('workflow rule %s charged ticket %s (%s %s)', rule_pk, ticket.pk,
                    amount, action.get('currency') or 'USD')

    elif atype == 'notify_user':
        _notify_user(ticket, action)

    elif atype == 'set_vendor_follow_up':
        _set_vendor_follow_up(ticket, action)

    elif atype in PAUSE_TYPES:
        # Only reached inside "Run another rule": a wait belongs to the rule
        # whose own branch it is in (psa.workflow_pending).
        raise ActionSkipped(f'{atype}: wait steps run only in a rule\'s own branch, not when chained')

    elif atype == 'fire_rule':
        # Phase 14 v4 (v3.17.285): multi-step orchestration. Chain
        # to another WorkflowRule by name within the same org.
        # Loop / depth protection: the per-thread chain (_chain) below.
        name = (action.get('name') or '').strip()
        if not name:
            raise ValueError('fire_rule requires "name"')
        nxt = find_chained_rule(ticket, name)
        if nxt is None:
            raise ValueError(f'fire_rule: no active rule named {name!r}')
        chain = _chain()
        if nxt.pk in chain:
            raise LoopRefused(f'fire_rule: {name!r} is already running in this chain (loop)')
        if len(chain) >= MAX_CHAIN_DEPTH:
            raise LoopRefused(f'fire_rule: chain deeper than {MAX_CHAIN_DEPTH} rules')
        # Run nested rule's actions inline (skip the cron-like trigger
        # filter — chained execution intentionally bypasses trigger
        # matching since the parent already fired).
        chain.append(nxt.pk)
        try:
            if matches(ticket, nxt.conditions or {}):
                for sub in (nxt.actions or []):
                    run_action(ticket, sub)
            else:
                for sub in (nxt.else_actions or []):
                    run_action(ticket, sub)
        finally:
            chain.pop()

    else:
        raise ValueError(f'Unknown action type: {atype!r}')


# ---- Rule runner ----------------------------------------------------------

class RunContext:
    """One firing of a rule as it moves through its branch: the key its
    delayed and retried continuations share (roadmap 91.6 / 91.7), the
    version that started it, and (for a continuation) the pending row and a
    callback that commits progress with each step."""

    def __init__(self, rule, trigger, branch_name, *, run_key=None, version_id=None, pending=None,
                 attempt=0, on_done=None):
        import uuid
        self.rule = rule
        self.trigger = trigger
        self.branch_name = branch_name
        self.run_key = run_key or uuid.uuid4().hex
        self.version_id = version_id
        self.pending = pending
        self.attempt = attempt
        self.on_done = on_done
        self.outcome = None   # 'waiting' / 'retrying' / 'error' when the branch stopped early
        self.message = ''
        self.retry_error = None  # set when a retry row's own step failed again


def _run_step(ticket, action, ctx, position):
    """One action; with ctx.on_done the action and its progress mark commit
    together, so a worker that dies between steps never repeats one."""
    if ctx.on_done is None:
        run_action(ticket, action)
        return
    from django.db import transaction
    refused = None
    with transaction.atomic():
        try:
            run_action(ticket, action)
        except ActionSkipped as exc:  # held or refused: still done, keep its rows
            refused = exc
        ctx.on_done(position)
    if refused is not None:
        raise refused


def run_branch(rule, ticket, actions, ctx, *, base_index=0, start=0):
    """Run ``actions[start:]`` (their absolute step numbers start at
    ``base_index``) with the rule on the chain. A wait step stores the rest
    and stops; a transient failure stores the rest for a retry and stops.
    Returns the refusal messages (ActionSkipped)."""
    from . import workflow_pending
    chain = _chain()
    chain.append(rule.pk)
    skipped = []
    try:
        for position in range(start, len(actions)):
            action = actions[position]
            index = base_index + position
            if isinstance(action, dict) and action.get('type') in PAUSE_TYPES:
                workflow_pending.pause(ticket, action, actions[position + 1:], index, ctx)
                break
            try:
                _run_step(ticket, action, ctx, position)
            except ActionHeld:
                pass
            except ActionSkipped as exc:
                skipped.append(str(exc))
            except TRANSIENT_ERRORS as exc:
                workflow_pending.retry_later(ticket, actions[position:], index, ctx, exc)
                break
    finally:
        chain.pop()
    return skipped


def _pick_branch(rule, ticket):
    """(actions, 'then'|'else') for the ticket, or (None, '') when nothing runs."""
    if matches(ticket, rule.conditions or {}):
        return rule.actions or [], 'then'
    if rule.else_actions:
        # Phase 14 v2 (v3.17.285): conditional routing — when the main
        # condition fails AND else_actions are configured, run them instead.
        # This still counts as a "fire" so the cooldown / fire_count tracks
        # both branches.
        return rule.else_actions, 'else'
    return None, ''


def _over_limit(rule, ticket, trigger) -> bool:
    """Roadmap 91.9: firing limits across events. Over a limit the rule is
    not run; the cut-off is recorded and shown."""
    from . import workflow_runs
    problem, per_ticket = limit_problem(rule, ticket)
    if not problem:
        return False
    workflow_runs.record_cutoff(rule, ticket, trigger, problem, per_ticket=per_ticket)
    logger.warning('workflow rule %s on ticket %s: %s', rule.pk, ticket.pk, problem)
    rule.last_error = problem[:1000]
    rule.save(update_fields=['last_error'])
    return True


def _claim_once(rule, ticket) -> bool:
    """Claimed before the actions run (153.85, RUN-07): written after them, an
    action that raised left the marker unwritten, so the actions before it
    (note, assignment, watcher) ran again at every tick. A failure is recorded,
    not retried. The unique (rule, ticket) pair also stops two runs firing it
    at once."""
    from django.db import IntegrityError, transaction

    from .models import WorkflowRuleFiring
    try:
        with transaction.atomic():
            WorkflowRuleFiring.objects.create(rule=rule, ticket=ticket)
    except IntegrityError:
        return False
    return True


def _already_fired_once(rule, ticket) -> bool:
    # Phase 14 v3 (v3.17.286): once-per-(rule,ticket) guard for SLA tick
    # rules so cron-driven fires don't spam.
    from .models import WorkflowRuleFiring
    return bool(getattr(rule, 'fire_once_per_ticket', False) and ticket.pk
                and WorkflowRuleFiring.objects.filter(rule=rule, ticket=ticket).exists())


def start_event():
    """A new top-level event (no rule running on this thread): a fresh
    action budget."""
    if not _chain():
        _chain_state.actions = 0


def fire_one(rule, ticket, trigger) -> bool:
    """Run one rule on one ticket (conditions, limits, once-per-ticket guard,
    run log). True when its branch ran. Errors are kept on the rule."""
    from . import workflow_runs, workflow_versions
    chain = _chain()
    if rule.pk in chain:
        # The rule's own action saved the ticket, which fires the trigger
        # again: running it now would re-enter it (SR-01).
        workflow_runs.note_reentry(rule.pk)
        return False
    run = None
    try:
        if _already_fired_once(rule, ticket):
            return False
        branch, branch_name = _pick_branch(rule, ticket)
        if branch is None or _over_limit(rule, ticket, trigger):
            return False
        if getattr(rule, 'fire_once_per_ticket', False) and ticket.pk and not _claim_once(rule, ticket):
            return False
        ctx = RunContext(rule, trigger, branch_name, version_id=workflow_versions.current_id(rule))
        run = workflow_runs.begin(rule, ticket, trigger, branch, chain, branch_name, ctx=ctx)
        skipped = run_branch(rule, ticket, branch, ctx)
        rule.last_fired_at = timezone.now()
        rule.fire_count = (rule.fire_count or 0) + 1
        rule.last_error = '; '.join(skipped)[:1000]
        rule.save(update_fields=['last_fired_at', 'fire_count', 'last_error'])
        workflow_runs.finish(run)
        return True
    except Exception as exc:
        workflow_runs.finish(run, error=exc)
        logger.exception('workflow rule %s failed', rule.pk)
        rule.last_error = str(exc)[:1000]
        rule.save(update_fields=['last_error'])
        return False


def rules_for(ticket, trigger):
    """Active rules on `trigger` for the ticket's customer: MSP-wide ones and
    the customer's own, minus MSP-wide rules that customer switched off
    (roadmap 91.8; another customer's override never applies)."""
    from django.db.models import Exists, OuterRef, Q

    from .models import WorkflowRule, WorkflowRuleOverride
    off = WorkflowRuleOverride.objects.filter(rule=OuterRef('pk'), organization_id=ticket.organization_id,
                                              is_disabled=True)
    return (WorkflowRule.objects.filter(
        Q(organization__isnull=True) | Q(organization_id=ticket.organization_id),
        trigger=trigger, is_active=True)
        .exclude(Exists(off))
        .order_by('sort_order', 'pk'))


def fire(trigger: str, ticket, *, prior_status=None) -> int:
    """
    Run all active rules in the ticket's organization that match `trigger`
    AND whose conditions evaluate true. Returns the number of rules fired.
    Errors per rule are captured to WorkflowRule.last_error.
    """
    if ticket is None or not ticket.organization_id:
        return 0
    if in_dry_run():
        return 0
    chain = _chain()
    start_event()
    if chain and len(chain) >= MAX_CHAIN_DEPTH:
        logger.warning('workflow: %s for ticket %s not run, %d rules already running',
                       trigger, ticket.pk, len(chain))
        return 0
    return sum(1 for rule in rules_for(ticket, trigger) if fire_one(rule, ticket, trigger))
