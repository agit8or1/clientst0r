"""Time-based workflow triggers (roadmap 91.6), run by psa_sla_workflow_tick.

no_response
    ``timer_config = {"after": "4 business hours", "party": "customer"}``.
    Fires on an open ticket that has awaited a public reply from ``party``
    (psa.workflow_timing: tech, customer, vendor or any) for at least
    ``after``, counted from the last public reply (the ticket's creation when
    there is none), in business hours on the ticket's SLA calendar when the
    duration says "business". Once per waiting period: a new public reply
    starts a new period.
scheduled
    ``timer_config = {"every": "1 day"}`` (5 minutes to 31 days). Once per
    period the rule runs on every open ticket in its scope (at most
    PSA_WORKFLOW_SCHEDULED_TICKET_LIMIT, default 500); its conditions pick
    which ones it acts on. The period is claimed on the rule row with a
    conditional UPDATE, so two ticks never run one period twice.
vendor_follow_up_due
    Fires once for each value of Ticket.vendor_follow_up_at after it passes.

Per-customer overrides (91.8): a customer that switched an MSP-wide rule off
is skipped; an override's ``timer_config`` replaces those keys for that
customer's tickets ("after" and "party"; a schedule is one per rule).

One firing per occasion: WorkflowTimerMark (rule, ticket, key) is unique and
claimed before the rule runs. Tickets marked since the occasion began are left
out in the query, so a long-running wait is not re-evaluated every tick.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Exists, F, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone

from . import workflow_timing

logger = logging.getLogger('psa.workflow_timers')

MIN_EVERY = timedelta(minutes=5)
MAX_EVERY = timedelta(days=31)
DEFAULT_TICKET_LIMIT = 2000
DEFAULT_SCHEDULED_LIMIT = 500


def config_errors(trigger, config) -> list:
    """Problems with a rule's timer settings (shown on the rule form)."""
    if trigger not in ('no_response', 'scheduled'):
        return []
    if not isinstance(config, dict):
        return ['Timer settings must be a JSON object.']
    try:
        if trigger == 'no_response':
            workflow_timing.parse_duration(config.get('after'))
            if (config.get('party') or 'any') not in workflow_timing.PARTIES:
                return ['"No reply" rules wait for tech, customer, vendor or any.']
        else:
            every = workflow_timing.parse_duration(config.get('every'))
            if every.business or not (MIN_EVERY <= every.delta <= MAX_EVERY):
                return ['A schedule runs every 5 minutes to 31 days (clock time, not business hours).']
    except ValueError as exc:
        return [f'Timer: {exc}']
    return []


def _overrides(rule):
    from .models import WorkflowRuleOverride
    if rule.organization_id is not None:
        return {}
    return {o.organization_id: o for o in WorkflowRuleOverride.objects.filter(rule=rule)}


def effective_config(rule, org_id, overrides=None) -> dict:
    cfg = dict(rule.timer_config or {})
    override = (overrides if overrides is not None else _overrides(rule)).get(org_id)
    if override is not None and isinstance(override.timer_config, dict):
        cfg.update({k: v for k, v in override.timer_config.items() if k in ('after', 'party') and v})
    return cfg


def _open_tickets(rule, overrides):
    from .models import Ticket
    qs = Ticket.objects.filter(~Q(status__is_terminal=True))
    if rule.organization_id is not None:
        qs = qs.filter(organization_id=rule.organization_id)
    off = [org for org, o in overrides.items() if o.is_disabled]
    if off:
        qs = qs.exclude(organization_id__in=off)
    return qs


def _mark(rule, ticket, key) -> bool:
    from .models import WorkflowTimerMark
    try:
        with transaction.atomic():
            WorkflowTimerMark.objects.create(rule=rule, ticket=ticket, key=key[:64], created_at=timezone.now())
    except IntegrityError:
        return False
    return True


def _not_marked_since(rule, field):
    from .models import WorkflowTimerMark
    return ~Exists(WorkflowTimerMark.objects.filter(rule=rule, ticket=OuterRef('pk'), created_at__gte=OuterRef(field)))


def _limit():
    return int(getattr(settings, 'PSA_WORKFLOW_TIMER_TICKET_LIMIT', DEFAULT_TICKET_LIMIT))


def _shortest_wait(rule, overrides):
    """The shortest 'after' of the rule and its overrides (a lower bound in
    clock time: working time never runs faster than the clock)."""
    waits = []
    for org_id in [None] + list(overrides):
        try:
            waits.append(workflow_timing.parse_duration(effective_config(rule, org_id, overrides).get('after')).delta)
        except ValueError:
            continue
    return min(waits) if waits else None


def _no_response_due(ticket, cfg, now):
    """The waiting-period start when the rule is due on `ticket`, else None."""
    try:
        duration = workflow_timing.parse_duration(cfg.get('after'))
    except ValueError:
        return None
    party = cfg.get('party') or 'any'
    since = workflow_timing.waiting_since(ticket, party)
    if since is None or workflow_timing.elapsed(ticket, since, now, duration.business) < duration.delta:
        return None
    return since


def run_no_response(rule, now) -> int:
    from .workflow_engine import fire_one
    overrides = _overrides(rule)
    shortest = _shortest_wait(rule, overrides)
    if shortest is None:
        return 0
    from .models import TicketComment
    last_public = (TicketComment.objects.filter(ticket=OuterRef('pk'), is_internal=False, is_system=False)
                   .order_by('-created_at').values('created_at')[:1])
    qs = (_open_tickets(rule, overrides)
          .annotate(wf_ref=Coalesce(Subquery(last_public), F('created_at')))
          .filter(wf_ref__lte=now - shortest)
          .filter(_not_marked_since(rule, 'wf_ref'))
          .select_related('status', 'organization').order_by('pk'))
    if (rule.timer_config or {}).get('party') == 'vendor' and not overrides:
        qs = qs.filter(waiting_on_vendor=True)
    fired = 0
    for ticket in qs[:_limit()]:
        cfg = effective_config(rule, ticket.organization_id, overrides)
        since = _no_response_due(ticket, cfg, now)
        if since is not None and _mark(rule, ticket, f'nr:{since.isoformat()}'):
            fired += int(fire_one(rule, ticket, 'no_response'))
    return fired


def run_vendor_follow_up(rule, now) -> int:
    from .workflow_engine import fire_one
    overrides = _overrides(rule)
    qs = (_open_tickets(rule, overrides)
          .filter(vendor_follow_up_at__isnull=False, vendor_follow_up_at__lte=now)
          .filter(_not_marked_since(rule, 'vendor_follow_up_at'))
          .select_related('status', 'organization').order_by('vendor_follow_up_at', 'pk'))
    fired = 0
    for ticket in qs[:_limit()]:
        if _mark(rule, ticket, f'vf:{ticket.vendor_follow_up_at.isoformat()}'):
            fired += int(fire_one(rule, ticket, 'vendor_follow_up_due'))
    return fired


def claim_slot(rule, now) -> bool:
    """Claim the current period of a scheduled rule (once across workers)."""
    from .models import WorkflowRule
    try:
        every = workflow_timing.parse_duration((rule.timer_config or {}).get('every'))
    except ValueError:
        return False
    seconds = max(int(MIN_EVERY.total_seconds()), int(every.delta.total_seconds()))
    slot = int(now.timestamp()) // seconds
    return WorkflowRule.objects.filter(pk=rule.pk).filter(
        Q(timer_last_slot__isnull=True) | Q(timer_last_slot__lt=slot)).update(timer_last_slot=slot) == 1


def run_scheduled(rule, now) -> int:
    from .workflow_engine import fire_one
    if not claim_slot(rule, now):
        return 0
    limit = int(getattr(settings, 'PSA_WORKFLOW_SCHEDULED_TICKET_LIMIT', DEFAULT_SCHEDULED_LIMIT))
    tickets = (_open_tickets(rule, _overrides(rule)).select_related('status', 'priority', 'queue', 'organization')
               .order_by('pk')[:limit])
    return sum(int(fire_one(rule, t, 'scheduled')) for t in tickets)


RUNNERS = {'no_response': run_no_response, 'scheduled': run_scheduled,
           'vendor_follow_up_due': run_vendor_follow_up}


def tick(now=None) -> dict:
    """Evaluate every active time-based rule. Returns fired counts per trigger."""
    from .models import WorkflowRule
    now = now or timezone.now()
    counts = {k: 0 for k in RUNNERS}
    for rule in WorkflowRule.objects.filter(trigger__in=list(RUNNERS), is_active=True).order_by('sort_order', 'pk'):
        try:
            counts[rule.trigger] += RUNNERS[rule.trigger](rule, now)
        except Exception:
            logger.exception('workflow timer rule %s failed', rule.pk)
    return counts
