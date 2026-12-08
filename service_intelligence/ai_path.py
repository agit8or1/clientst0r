"""115.14: the one safe path every later OPTIONAL AI part of Service
Intelligence takes to a model provider (response review 115.2, coaching
summaries 115.4, workflow generation 115.10, closure review 115.11, knowledge
suggestions 115.12). The same rules as Resolution Intelligence (115.5 / 115.6):

    from service_intelligence import ai_path
    try:
        answer = ai_path.call(user, 'closure_review_ai', organization=ticket.organization, ticket=ticket,
                              system=SYSTEM, instructions='Review ...',
                              items=[('ticket description', ticket.description), ...],
                              feature='closure_review')
    except ai_path.Refused as e:
        ...show e.message; nothing was sent...
    data = ai_path.json_object(answer.text)

What `call` enforces, in this order, before anything leaves the process:

  * the hub switch through switches.ai_feature_enabled (master AI switch
    SystemSetting.psa_ai_enabled, the named switch, customer exclusions);
  * MSP staff only; with a ticket, the technician's `analyze` AI capability
    on that ticket (psa_ai.permissions.has_capability), so the context is
    never wider than what the requesting technician may see;
  * one customer per call: every item comes from `organization` (callers
    build items from that customer's records only — no cross-customer
    analysis);
  * the customer's AI policy (psa_ai.services.policy_call.prepare /
    prepare_for_org: policy present, not excluded, analysis allowed, sharing
    rules allow ticket text, a usable model profile, in-process gateway);
  * every item redacted (ai_safety.redact) and fenced as untrusted data
    (ai_safety.wrap_untrusted); the system prompt carries
    UNTRUSTED_INSTRUCTIONS;
  * the hub limits (limits.check_and_count before, add_tokens after) on top of
    the customer's budget reservation in complete_for_org;
  * the provider call with the gateway's bounded timeout; never retried.

The answer is untrusted too: callers parse it with json_object and validate
every field (nothing an answer says is executed, sent to a customer or
published without a person accepting it). Every call is audited without the
prompt text.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Iterable, Optional, Tuple

from .ai_safety import UNTRUSTED_INSTRUCTIONS, redact, wrap_untrusted

logger = logging.getLogger('service_intelligence.ai_path')

MAX_ITEMS = 40
MAX_ITEM_CHARS = 6000


class Refused(Exception):
    def __init__(self, message, status=403):
        super().__init__(message)
        self.message, self.status = message, status


@dataclass
class Answer:
    text: str
    model_label: str
    input_tokens: int = 0
    output_tokens: int = 0
    redactions: dict = field(default_factory=dict)


def available(user, switch: str, organization, ticket=None) -> Tuple[bool, str]:
    """(ok, reason) without calling anything: the cheap gates (switch,
    staff, capability). Used to decide whether an AI control is shown."""
    from .switches import ai_feature_enabled
    if not ai_feature_enabled(switch, organization):
        return False, 'This AI feature is switched off for this customer.'
    if user is None or not getattr(user, 'is_authenticated', False) or not getattr(user, 'is_active', False):
        return False, 'Sign in first.'
    from psa.visibility import is_msp_staff
    if not is_msp_staff(user):
        return False, 'MSP staff only.'
    if ticket is not None:
        from psa_ai.permissions import has_capability
        if not has_capability(user, organization, 'analyze', ticket=ticket):
            return False, "Your technician access doesn't include AI analysis on this ticket."
    return True, ''


def build_prompt(instructions: str, items: Iterable[Tuple[str, str]], counts: Optional[dict] = None) -> str:
    """The user prompt: instructions, then every item redacted and fenced."""
    lines = [instructions.strip()]
    n = 0
    for label, text in items or ():
        n += 1
        if n > MAX_ITEMS:
            break
        lines.append(wrap_untrusted(label, redact(text or '', counts=counts), max_chars=MAX_ITEM_CHARS))
    if n == 0:
        lines.append('(no material shared)')
    return '\n'.join(lines)


def _audit(user, organization, switch, feature, extra):
    from audit.models import AuditLog
    try:
        AuditLog.log(user=user, action='create', organization=organization,
                     object_type='service_intelligence.AICall', object_id=None,
                     object_repr=f'Service Intelligence AI: {feature}'[:255],
                     description=f'OPTIONAL AI call ({switch}) for {feature}'[:1000], extra_data=extra)
    except Exception:  # noqa: BLE001
        logger.exception('audit log for a Service Intelligence AI call failed')


def call(user, switch: str, *, organization, system: str, instructions: str, items=(), ticket=None,
         feature: str = '', needs_ticket_text: bool = True) -> Answer:
    """One provider call under every rule above. Raises Refused with a
    message for the technician; nothing is sent when it does."""
    from psa_ai.services import policy_call
    from . import limits

    ok, reason = available(user, switch, organization, ticket=ticket)
    if not ok:
        raise Refused(reason, 404 if 'switched off' in reason else 403)
    if ticket is not None and ticket.organization_id != getattr(organization, 'pk', organization):
        raise Refused('The ticket belongs to another customer.', 403)
    try:
        policy, profile = policy_call.prepare_for_org(organization, user)
        if needs_ticket_text and not policy.share_ticket_text:
            raise policy_call.PolicyRefused("This customer's sharing rules withhold ticket text from AI.")
    except policy_call.PolicyRefused as e:
        raise Refused(str(e), 403)

    counts: dict = {}
    user_text = build_prompt(instructions, items, counts)
    system_text = f'{system.strip()}\n\n{UNTRUSTED_INSTRUCTIONS}'
    from psa_ai.services import profiles
    t_in_est, t_out_est, _ = profiles.estimate(profile, len(system_text) + len(user_text))
    try:
        usage = limits.check_and_count(user, organization, tokens=t_in_est + t_out_est, feature=feature or switch)
    except limits.LimitExceeded as e:
        raise Refused(e.message, 429)
    try:
        text, t_in, t_out = policy_call.complete_for_org(organization, policy, profile, system_text, user_text)
    except policy_call.PolicyRefused as e:
        raise Refused(str(e), 429)
    except policy_call.ProviderFailed as e:
        logger.warning('Service Intelligence AI call %s failed: %s', feature, e)
        raise Refused(f'The AI provider did not answer ({e}). Nothing was saved; try again later.', 502)
    limits.add_tokens(usage, t_in + t_out)
    label = policy_call.model_label(profile)
    _audit(user, organization, switch, feature or switch,
           {'ticket': getattr(ticket, 'pk', None), 'model': label, 'redactions': counts,
            'input_tokens': t_in, 'output_tokens': t_out})
    return Answer(text=text or '', model_label=label, input_tokens=t_in, output_tokens=t_out, redactions=counts)


def json_object(text: str) -> dict:
    """The answer's JSON object, or Refused (502) when there is none."""
    from psa_ai.services.analysis_result import InvalidResult, _json_object
    try:
        data = _json_object(text)
    except InvalidResult as e:
        raise Refused(f'The AI answer could not be used ({e}). Nothing was saved.', 502)
    if not isinstance(data, dict):
        raise Refused('The AI answer could not be used (not an object). Nothing was saved.', 502)
    return data


def clean_text(value, max_chars=600) -> str:
    """A model string made safe to show: psa_ai's output cleaning plus
    the Service Intelligence redaction. Non-strings become ''."""
    from psa_ai.services.troubleshoot_result import _clean
    if not isinstance(value, str):
        return ''
    out = _clean(value, max_chars, {'filtered': 0, 'not_read_only': 0, 'not_allowlisted': 0})
    return redact(out) if out else ''


def clean_list(value, max_items=8, max_chars=400) -> list:
    if not isinstance(value, list):
        return []
    out = []
    for v in value[:max_items]:
        t = clean_text(v, max_chars)
        if t:
            out.append(t)
    return out
