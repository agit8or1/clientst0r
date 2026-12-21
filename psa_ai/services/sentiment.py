"""
Customer sentiment (OPTIONAL AI, roadmap 56.10).

The configured model reads the tone of each new customer message and
records one of a small fixed set of labels (positive / neutral / frustrated
/ angry), a 0-100 score (0 = very unhappy) and a one-line reason, for
technicians only. It never replies, never changes a ticket's priority or
anything else, and nothing it writes reaches a customer.

Gates (all re-read every time a message is queued and again just before the
provider is called):
  * the AI master switch `psa_ai_enabled` and PSA are on;
  * AIInstallationSettings.sentiment_enabled is on (off by default; only
    messages written after it was last switched on are considered);
  * the customer's AIBusinessPolicy exists, doesn't exclude the customer
    from AI or from sentiment, and shares ticket text;
  * a model profile the policy allows (never a technician's own key) passes
    profiles.profile_refusal, and the budget (customer daily / monthly and
    installation-wide) has room.

Which messages: public, non-system ticket comments whose sender
psa.conversation.classify_sender calls the customer (portal posts, inbound
e-mail from the customer's addresses, replies by the customer's users), and
a ticket's opening request when classify_opening calls it the customer.
Internal notes and technician replies are never queued.

What is sent: this system prompt (prompts/system_sentiment.md) and the text
of that one message, after the customer's sharing rules (contact names and
network identifiers masked unless shared) and credential redaction, cut to
MESSAGE_CHARS, wrapped as untrusted content. Never the subject, other
messages, attachments, device data or vault content; gateway.call_provider
checks the vault boundary again.

Runs off the request path: `queue_new()` and `run_pending()` are called by
the every-minute scheduled task `poll_analysis_jobs` (and the
`customer_sentiment` command); in AI_GATEWAY_MODE=worker the gateway worker
runs the provider calls. Bounded batches, the gateway's timeouts, and at
most MAX_ATTEMPTS tries with exponential backoff for provider/network
errors. The output must be one JSON object with exactly the three keys and
valid values; anything else is stored as failed (never guessed).
"""
from __future__ import annotations

import json
import logging
import re
from datetime import timedelta

import requests
from django.db import IntegrityError, transaction
from django.db.models import Max
from django.utils import timezone

from . import budget, gateway, gateway_keys, profiles
from .guardrails import wrap_user_content
from .secret_scrub import scrub_patterns

logger = logging.getLogger('psa_ai')

PROMPT = 'system_sentiment.md'
MESSAGE_CHARS = 4000
SCAN_BATCH = 200
RUN_BATCH = 20
MAX_ATTEMPTS = 3
MAX_OUTPUT_TOKENS = 300
STALE_RUNNING = timedelta(minutes=15)
# Transactions can commit out of id order (MariaDB/MySQL under concurrency),
# so a message may appear with an id behind the cursor. Every scan also
# looks back over messages written in this window; message_key keeps each
# message to one row.
LOOKBACK = timedelta(minutes=15)
REASON_CHARS = 200
TREND_DELTA = 15


class InvalidResult(Exception):
    pass


# --- switches --------------------------------------------------------------------

def _settings():
    from psa_ai.models import AIInstallationSettings
    return AIInstallationSettings.objects.filter(pk=1).first()


def enabled() -> bool:
    """The install switch, only while AI features and PSA are on. The AI
    master switch is read first (cached per request), so pages pay no query
    for this while AI is off."""
    from core.ai_gate import ai_features_enabled
    if not ai_features_enabled():
        return False
    try:
        from psa.feature_flags import is_psa_enabled
        if not is_psa_enabled():
            return False
    except Exception:
        return False
    row = _settings()
    return bool(row is not None and row.sentiment_enabled)


def visible_to(user) -> bool:
    """Sentiment is shown only to MSP staff, and only while it is switched on."""
    from psa.visibility import is_msp_staff
    return bool(user is not None and getattr(user, 'is_authenticated', False) and is_msp_staff(user)
                and enabled())


# --- eligibility -------------------------------------------------------------------

def refusal(organization, policy=None) -> str:
    """'' when this customer's messages may be analysed now, else why not."""
    from psa.feature_flags import is_psa_enabled_for_client
    policy = policy if policy is not None else profiles.policy_for(organization)
    if not is_psa_enabled_for_client(organization):
        return 'PSA is not enabled for this customer.'
    if policy is None:
        return 'This customer has no AI policy.'
    if policy.ai_excluded:
        return profiles.EXCLUDED_MESSAGE
    if policy.sentiment_excluded:
        return 'This customer is excluded from customer sentiment.'
    if not policy.share_ticket_text:
        return "This customer's AI policy doesn't share ticket text."
    return ''


def choose_profile(organization, policy):
    """The policy's default profile, else its primary, else the first
    economical allowed profile, else the first allowed one. No actor, so a
    technician's own key is never used."""
    from psa_ai.models import AIModelProfile
    if policy is None:
        return None
    usable = [p for p in AIModelProfile.objects.filter(enabled=True).order_by('name')
              if not profiles.profile_refusal(p, organization, None, policy, None)]
    for pk in (policy.default_profile_id, policy.primary_profile_id):
        for p in usable:
            if pk and p.pk == pk:
                return p
    return next((p for p in usable if p.economical), usable[0] if usable else None)


# --- which messages -------------------------------------------------------------------

def is_customer_comment(comment, directory=None) -> bool:
    from psa.conversation import ROLE_CUSTOMER, classify_sender
    if comment.is_internal or comment.is_system:
        return False
    return classify_sender(comment, comment.ticket, directory=directory).role == ROLE_CUSTOMER


def is_customer_opening(ticket, directory=None) -> bool:
    from psa.conversation import ROLE_CUSTOMER, classify_opening
    if not (ticket.description or '').strip():
        return False
    return classify_opening(ticket, directory=directory).role == ROLE_CUSTOMER


def _state(since):
    """The scan cursors, started just before `since` when it changed."""
    from psa.models import Ticket, TicketComment
    from psa_ai.models import AISentimentState
    state, _ = AISentimentState.objects.get_or_create(pk=1)
    if state.cursor_since != since:
        state.comment_cursor = (TicketComment.objects.filter(created_at__lt=since)
                                .aggregate(m=Max('pk'))['m'] or 0)
        state.ticket_cursor = Ticket.objects.filter(created_at__lt=since).aggregate(m=Max('pk'))['m'] or 0
        state.cursor_since = since
        state.save()
    return state


def _queue(ticket, comment, at, key, cache) -> bool:
    from psa_ai.models import CustomerSentiment
    org = ticket.organization
    if org.pk not in cache:
        cache[org.pk] = refusal(org)
    if cache[org.pk]:
        return False
    try:
        with transaction.atomic():
            CustomerSentiment.objects.create(organization=org, ticket=ticket, comment=comment,
                                             message_key=key, message_at=at)
        return True
    except IntegrityError:
        return False  # already queued: one row per message


def queue_new(limit=SCAN_BATCH) -> int:
    """Queue customer messages written since the switch was turned on.
    The cursors only move on; each scan also re-checks messages of the last
    LOOKBACK behind them (committed late, out of id order) that have no row
    yet. The unique message_key keeps every message to one row."""
    from psa.conversation import _Directory
    from psa.models import Ticket, TicketComment
    from psa_ai.models import AISentimentState
    if not enabled():
        return 0
    row = _settings()
    since = row.sentiment_enabled_at
    if since is None:
        return 0
    state = _state(since)
    cache, queued, dirs = {}, 0, {}
    from django.db.models import Exists, OuterRef
    from psa_ai.models import CustomerSentiment
    window = max(since, timezone.now() - LOOKBACK)
    ticket_fields = ('organization', 'created_by', 'contact')
    comment_fields = ('ticket', 'ticket__organization', 'author', 'author__profile')
    tickets = list(Ticket.objects.filter(pk__gt=state.ticket_cursor, created_at__gte=since)
                   .select_related(*ticket_fields).order_by('pk')[:limit])
    late_tickets = list(Ticket.objects.filter(pk__lte=state.ticket_cursor, created_at__gte=window)
                        .exclude(Exists(CustomerSentiment.objects.filter(ticket=OuterRef('pk'), comment=None)))
                        .select_related(*ticket_fields).order_by('pk')[:limit])
    for t in late_tickets + tickets:
        d = dirs.setdefault(t.pk, _Directory(t))
        if is_customer_opening(t, d):
            queued += _queue(t, None, t.created_at, f't:{t.pk}', cache)
    public = TicketComment.objects.filter(is_internal=False, is_system=False)
    comments = list(public.filter(pk__gt=state.comment_cursor, created_at__gte=since)
                    .select_related(*comment_fields).order_by('pk')[:limit])
    late_comments = list(public.filter(pk__lte=state.comment_cursor, created_at__gte=window)
                         .exclude(Exists(CustomerSentiment.objects.filter(comment=OuterRef('pk'))))
                         .select_related(*comment_fields).order_by('pk')[:limit])
    for c in late_comments + comments:
        d = dirs.setdefault(c.ticket_id, _Directory(c.ticket))
        if is_customer_comment(c, d):
            queued += _queue(c.ticket, c, c.created_at, f'c:{c.pk}', cache)
    # The cursors move to the newest id looked at; internal and system
    # comments are never read (filtered in the query).
    updates = {'last_run_at': timezone.now()}
    if tickets:
        updates['ticket_cursor'] = tickets[-1].pk
    if comments:
        updates['comment_cursor'] = comments[-1].pk
    AISentimentState.objects.filter(pk=1).update(**updates)
    return queued


# --- the model call --------------------------------------------------------------------

def _system_prompt() -> str:
    from pathlib import Path
    return (Path(__file__).resolve().parent.parent / 'prompts' / PROMPT).read_text().strip()


def message_text(row, policy) -> str:
    """The one message, as it would be sent: sharing rules, redaction, length cap."""
    from .tenant_rules import sharing_rules
    from .troubleshoot import _contact_names, _Masker
    ticket = row.ticket
    body = row.comment.body if row.comment_id else ticket.description
    hosts = []
    if ticket.related_asset_id:
        hosts.append(getattr(ticket.related_asset, 'hostname', ''))
    names = _contact_names(ticket)
    if row.comment_id:
        names += [row.comment.author_name]
        if row.comment.author_id:
            names += [row.comment.author.get_full_name(), row.comment.author.first_name,
                      row.comment.author.last_name]
    mask = _Masker(sharing_rules(policy), names, hosts)
    return scrub_patterns(mask(body or '', MESSAGE_CHARS))


_FENCE = re.compile(r'^```(?:json)?\s*(.*?)\s*```$', re.S | re.I)


def parse(text):
    """(label, score, reason) from the model's answer, or InvalidResult.
    Exactly one JSON object with exactly label, score and reason; the label
    from the fixed set, the score an integer 0-100, the reason one non-empty
    line. A single markdown code fence around the object is tolerated."""
    from psa_ai.models import CustomerSentiment
    raw = (text or '').strip()
    m = _FENCE.match(raw)
    if m:
        raw = m.group(1).strip()
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        raise InvalidResult('The model did not answer with JSON.')
    if not isinstance(data, dict) or set(data) != {'label', 'score', 'reason'}:
        raise InvalidResult('The model answer does not have exactly label, score and reason.')
    label, score, reason = data['label'], data['score'], data['reason']
    if not isinstance(label, str) or label.strip().lower() not in CustomerSentiment.LABELS:
        raise InvalidResult('The model answered with a label outside the fixed set.')
    if isinstance(score, bool) or not isinstance(score, int) or not 0 <= score <= 100:
        raise InvalidResult('The model answered with a score that is not an integer from 0 to 100.')
    if not isinstance(reason, str) or not reason.strip():
        raise InvalidResult('The model answered without a reason.')
    reason = ' '.join(scrub_patterns(reason).split())
    if len(reason) > REASON_CHARS:
        reason = reason[:REASON_CHARS - 1].rstrip() + '…'
    return label.strip().lower(), score, reason


def _finish(row_pk, **fields):
    from psa_ai.models import CustomerSentiment
    CustomerSentiment.objects.filter(pk=row_pk).update(**fields)


def _retry_or_fail(row, error):
    attempts = row.attempts + 1
    if attempts >= MAX_ATTEMPTS:
        _finish(row.pk, status=row.FAILED, attempts=attempts, error=error[:500], analysed_at=timezone.now())
    else:
        _finish(row.pk, status=row.PENDING, attempts=attempts, error=error[:500],
                next_attempt_at=timezone.now() + timedelta(minutes=2 ** attempts), started_at=None)


def claim(row) -> bool:
    from psa_ai.models import CustomerSentiment
    return CustomerSentiment.objects.filter(pk=row.pk, status=CustomerSentiment.PENDING).update(
        status=CustomerSentiment.RUNNING, started_at=timezone.now()) == 1


def _ask(row, profile, text):
    """One provider call: (result, error, transient, tokens in, tokens out).
    Invalid output is an error, never a guessed result; only provider
    outages (5xx, unreachable) are transient and retried."""
    t_in = t_out = 0
    try:
        answer, t_in, t_out = gateway.call_provider(profile, _system_prompt(), wrap_user_content(text))
        return parse(answer), None, False, t_in, t_out
    except InvalidResult as e:
        logger.warning('customer sentiment %s: invalid model output (%s)', row.pk, e)
        return None, str(e), False, t_in, t_out
    except gateway.GatewayRefusal as e:
        return None, e.message, e.status >= 500, t_in, t_out
    except gateway.BlockedDestinationError:
        return None, 'The provider address is not an allowed destination.', False, t_in, t_out
    except gateway_keys.GatewayKeyError as e:
        return None, str(e), False, t_in, t_out
    except requests.RequestException:
        return None, 'Could not reach the provider.', True, t_in, t_out
    except Exception:
        logger.exception('customer sentiment %s failed', row.pk)
        return None, 'The model run failed.', False, t_in, t_out


def execute(row):
    """Analyse one claimed (running) row and store the validated result."""
    from psa_ai.models import CustomerSentiment
    from .prompt_versions import prompt_version
    row = (CustomerSentiment.objects.select_related('organization', 'ticket', 'ticket__related_asset',
                                                    'ticket__contact', 'comment', 'comment__author')
           .get(pk=row.pk))
    org = row.organization
    if not enabled():
        return _finish(row.pk, status=row.REFUSED, error='Customer sentiment or AI features were turned off.',
                       analysed_at=timezone.now())
    policy = profiles.policy_for(org)
    why = refusal(org, policy)
    profile = choose_profile(org, policy) if not why else None
    if not why and profile is None:
        why = 'No AI model profile is enabled and allowed for this customer.'
    if why:
        return _finish(row.pk, status=row.REFUSED, error=why[:500], analysed_at=timezone.now())
    profile.max_output_tokens = min(profile.max_output_tokens or MAX_OUTPUT_TOKENS, MAX_OUTPUT_TOKENS)
    text = message_text(row, policy)
    _, _, cost = profiles.estimate(profile, len(text))
    if cost and not budget.reserve(org, cost, policy.daily_budget_cents * 100):
        why = budget.installation_refusal(cost) or "The customer's AI budget doesn't cover this analysis."
        return _finish(row.pk, status=row.REFUSED, error=why[:500], profile=profile, analysed_at=timezone.now())
    _finish(row.pk, profile=profile, resolved_model=f'{profile.provider}/{profile.model}'[:150],
            prompt_version=prompt_version(PROMPT), reserved_cost=cost)
    result, error, transient, t_in, t_out = _ask(row, profile, text)
    actual = profiles.actual_cost(profile, t_in, t_out) if (t_in or t_out) else 0
    budget.settle(org, cost, actual)
    spent = {'input_tokens': row.input_tokens + t_in, 'output_tokens': row.output_tokens + t_out,
             'actual_cost': row.actual_cost + min(actual, cost)}
    if result is not None:
        label, score, reason = result
        _finish(row.pk, status=row.SUCCEEDED, label=label, score=score, reason=reason, error='',
                attempts=row.attempts + 1, analysed_at=timezone.now(), **spent)
        row.refresh_from_db()
        if row.is_negative:
            notify(row)
        return
    _finish(row.pk, **spent)
    if transient:
        return _retry_or_fail(row, error)
    _finish(row.pk, status=row.FAILED, attempts=row.attempts + 1, error=error[:500], analysed_at=timezone.now())


def reset_stale(now=None) -> int:
    """Rows left running by a process that died go back to the queue (as a try)."""
    from psa_ai.models import CustomerSentiment
    now = now or timezone.now()
    n = 0
    for row in CustomerSentiment.objects.filter(status=CustomerSentiment.RUNNING,
                                                started_at__lt=now - STALE_RUNNING):
        if row.reserved_cost and not row.analysed_at:
            budget.release(row.organization, row.reserved_cost)
        _retry_or_fail(row, 'The analysis did not finish.')
        n += 1
    return n


def due(limit=RUN_BATCH):
    from django.db.models import Q
    from psa_ai.models import CustomerSentiment
    now = timezone.now()
    return list(CustomerSentiment.objects.filter(status=CustomerSentiment.PENDING)
                .filter(Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now))
                .order_by('created_at', 'pk')[:limit])


def run_pending(limit=RUN_BATCH) -> int:
    """Analyse due rows here. In worker mode only the gateway worker may
    open provider keys, so the scheduler leaves them to it."""
    if gateway_keys.mode() == 'worker' and not gateway_keys.is_worker_process():
        return 0
    reset_stale()
    done = 0
    for row in due(limit):
        if claim(row):
            try:
                execute(row)
            except Exception:
                logger.exception('customer sentiment %s failed', row.pk)
                _retry_or_fail(row, 'The analysis failed.')
            done += 1
    return done


def tick() -> dict:
    """Queue new customer messages, then analyse due ones."""
    return {'queued': queue_new(), 'analysed': run_pending()}


# --- notification -------------------------------------------------------------------

def notify(row):
    """Tell the assigned technician about a frustrated or angry message
    (only with sentiment_notify on). The message text and the model's reason
    are not put in the e-mail; the technician opens the ticket."""
    from psa_ai.models import CustomerSentiment
    settings_row = _settings()
    if settings_row is None or not settings_row.sentiment_notify or row.notified_at:
        return False
    ticket = row.ticket
    user = ticket.assigned_to if ticket.assigned_to_id else None
    from psa.visibility import is_msp_staff
    if user is None or not user.is_active or not is_msp_staff(user):
        return False
    if CustomerSentiment.objects.filter(pk=row.pk, notified_at__isnull=True).update(
            notified_at=timezone.now()) != 1:
        return False
    try:
        from psa import notifications as n
        label = row.get_label_display().lower()
        org_name = getattr(ticket.organization, 'name', '') or 'a customer'
        subject = f'[{ticket.ticket_number}] Customer sounds {label} - {ticket.subject[:80]}'
        body = (f'A new message from {org_name} on ticket {ticket.ticket_number} reads as {label} '
                f'(score {row.score}/100, customer sentiment, OPTIONAL AI).\n\n'
                f'This is an automatic reading of the tone, not a fact. Open the ticket: {n._ticket_url(ticket)}\n')
        n._send_email(user, subject, body, digest=True)
        n._send_push(user, f'{ticket.ticket_number}: customer sounds {label}', org_name, ticket,
                     tag=f'sentiment-{ticket.pk}')
    except Exception:
        logger.exception('customer sentiment notification for %s failed', row.pk)
    return True


# --- reading results (staff only) ----------------------------------------------------------

def trend(scores) -> str:
    """'worsening' / 'improving' / 'steady' from newest-first scores, '' with fewer than two."""
    if len(scores) < 2:
        return ''
    delta = scores[0] - scores[1]
    if delta <= -TREND_DELTA:
        return 'worsening'
    if delta >= TREND_DELTA:
        return 'improving'
    return 'steady'


def ticket_summary(ticket) -> dict | None:
    """Latest result, trend and counts for one ticket, or None when nothing
    was queued for it. Callers check visible_to(user) first."""
    from psa_ai.models import CustomerSentiment
    rows = list(CustomerSentiment.objects.filter(ticket=ticket).order_by('-message_at', '-pk')[:20])
    if not rows:
        return None
    done = [r for r in rows if r.status == CustomerSentiment.SUCCEEDED]
    return {'latest': rows[0], 'latest_analysed': done[0] if done else None,
            'trend': trend([r.score for r in done]),
            'recent': done[:5], 'not_analysed': sum(1 for r in rows if r.status != CustomerSentiment.SUCCEEDED)}


def latest_by_ticket(ticket_ids) -> dict:
    """{ticket id: newest analysed row} for a ticket list."""
    from psa_ai.models import CustomerSentiment
    out = {}
    for r in (CustomerSentiment.objects.filter(ticket_id__in=list(ticket_ids), status=CustomerSentiment.SUCCEEDED)
              .order_by('ticket_id', '-message_at', '-pk').only('ticket_id', 'status', 'label', 'score', 'message_at')):
        out.setdefault(r.ticket_id, r)
    return out


def decorate_tickets(user, tickets):
    """Set `t.sentiment` (newest analysed row, or None) on each ticket, for staff only."""
    if not tickets or not visible_to(user):
        return tickets
    latest = latest_by_ticket(t.pk for t in tickets)
    for t in tickets:
        t.sentiment = latest.get(t.pk)
    return tickets
