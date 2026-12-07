"""Communication rules (115.1) and preferences (115.3) — the engine.

Public functions
  effective_rules(ticket, user)            -> [EffectiveRule(rule, source)]
  explain_rules(target)                    -> every matching rule with its status (configuration preview)
  check_reply(ticket, user, text)          -> [Finding]
  effective_preferences(ticket)            -> {field: {'value', 'label', 'source'}}
  gate_public_reply(ticket, user, text, …) -> GateResult   (the ONE check every public-reply path runs)
  approve_held_reply / reject_held_reply / withdraw_held_reply
  can_manage_rules / can_override / can_approve / can_view_preferences / can_edit_preferences

Checks are a registry (CHECKERS). Every check today is deterministic and needs
no AI. An AI-backed check registers the same way with ``ai=True`` and raises
CheckUnavailable (or anything else) when it cannot run; a rule whose check
cannot run is FAIL CLOSED when it is mandatory or at "require correction" /
"require supervisor approval": the reply is held for approval, never sent
unchecked. Only the audited exception (superuser, with a reason) or an
approver releases it.

Findings are phrased as possible concerns about the text, never as a judgment
of the technician's attitude or intent, and never quote a detected secret.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Callable, NamedTuple

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models.communication import (
    LEVEL_ACKNOWLEDGE, LEVEL_APPROVAL, LEVEL_CORRECT, LEVEL_DISABLED, LEVEL_INFO, LEVEL_RANK, LEVEL_WARN,
    PREFERENCE_FIELDS, SCOPE_FIELD, SCOPE_INSTALLATION, SCOPE_RANK,
)

MIN_EXCEPTION_REASON = 10


# ---------------------------------------------------------------------------
# Check registry
# ---------------------------------------------------------------------------

class CheckUnavailable(Exception):
    """A check could not run (provider down, timeout, invalid answer, limit)."""


@dataclass
class CheckContext:
    ticket: object = None
    user: object = None
    closing: bool = False


@dataclass
class Checker:
    key: str
    label: str
    help: str
    run: Callable          # (text, params, ctx) -> list[str]  (one message per concern)
    defaults: dict = field(default_factory=dict)
    ai: bool = False
    # Form fields this check uses: subset of {'words', 'values'}
    uses: tuple = ()
    min_words: int = 1     # lowest allowed word limit

    def clean_params(self, params):
        out = dict(self.defaults)
        out.update({k: v for k, v in (params or {}).items() if v not in (None, '')})
        if 'words' in self.uses:
            try:
                out['words'] = int(out.get('words'))
            except (TypeError, ValueError):
                raise ValueError('Enter a whole number of words.')
            if not self.min_words <= out['words'] <= 20000:
                raise ValueError(f'The word limit must be between {self.min_words} and 20000.')
        if 'values' in self.uses:
            vals = out.get('values') or []
            if isinstance(vals, str):
                vals = [v for v in vals.splitlines()]
            vals = [str(v).strip() for v in vals if str(v).strip()]
            if len(vals) > 500:
                raise ValueError('At most 500 entries.')
            if any(len(v) > 200 for v in vals):
                raise ValueError('Each entry can be at most 200 characters.')
            out['values'] = vals
            if self.key == 'banned_phrase' and not vals:
                raise ValueError('List at least one phrase, one per line.')
            if self.key == 'unexplained_acronyms' and not vals:
                raise ValueError('List at least one acronym, one per line (e.g. "DNS = Domain Name System").')
        return out


CHECKERS: dict[str, Checker] = {}


def register(checker: Checker):
    CHECKERS[checker.key] = checker
    return checker


def checker_choices():
    return [(c.key, c.label) for c in CHECKERS.values()]


LEVEL_BADGE = {LEVEL_INFO: 'bg-info text-dark', LEVEL_WARN: 'bg-warning text-dark',
               LEVEL_ACKNOWLEDGE: 'bg-warning text-dark', LEVEL_CORRECT: 'bg-danger',
               LEVEL_APPROVAL: 'bg-danger', LEVEL_DISABLED: 'bg-secondary'}


def level_label(level):
    from .models.communication import LEVEL_CHOICES
    return dict(LEVEL_CHOICES).get(level, level)


def word_count(text):
    return len(re.findall(r"[\w'’-]+", text or ''))


_NEGATION = re.compile(r"\b(?:never|not|don't|do\s+not|won't|will\s+not|no\s+need\s+to|shouldn't|should\s+not|"
                       r"doesn't|does\s+not|isn't|nobody|no\s+one)\b[^.?!\n]{0,40}$", re.I)
_CRED_NOUN = (r"(?:pass\s?words?|passcodes?|pass\s?phrases?|pin(?:\s?(?:codes?|numbers?))?|"
              r"(?:mfa|2fa|two[- ]factor|verification|security|one[- ]time|authenticator|authentication|sms|"
              r"login|access|recovery|backup)\s+codes?|otp|one[- ]time\s+passwords?|credentials?|"
              r"log[- ]?in\s+details|sign[- ]in\s+details|security\s+answers?|recovery\s+keys?)")
_ASK = (r"(?:send|give|provide|share|tell|text|e-?mail|reply\s+with|forward|read\s+(?:out|back|me)|"
        r"let\s+(?:me|us)\s+know|need|what(?:'s|\s+is|\s+are)|can\s+i\s+have|may\s+i\s+have)")
_BENIGN_BETWEEN = re.compile(r"\b(?:if|whether|when|once|after|chang\w*|reset\w*|updat\w*|set|receiv\w*|chose|"
                             r"chosen|choos\w*|creat\w*|forg\w*|remember\w*|unlock\w*|expir\w*|new|temporary)\b",
                             re.I)


def _credential_request(text, params, ctx):
    nouns = _CRED_NOUN
    extra = [re.escape(v) for v in params.get('values') or []]
    if extra:
        nouns = f"(?:{_CRED_NOUN}|{'|'.join(extra)})"
    pattern = re.compile(rf"\b{_ASK}\b(?P<between>[^.?!\n]{{0,40}}?)\b{nouns}\b", re.I)
    for m in pattern.finditer(text):
        if _NEGATION.search(text[max(0, m.start() - 60):m.start()]):
            continue
        if _BENIGN_BETWEEN.search(m.group('between') or ''):
            continue
        return ['This reply may ask the customer to send a password, PIN or sign-in code. Customers are '
                'usually told never to share these; consider asking them to reset it or to use a secure '
                'channel instead.']
    code_from = re.compile(rf"\b{_ASK}\b[^.?!\n]{{0,40}}\bcode\b[^.?!\n]{{0,30}}\b(?:authenticator|text\s+message|"
                           r"sms|phone|app)\b", re.I)
    m = code_from.search(text)
    if m and not _NEGATION.search(text[max(0, m.start() - 60):m.start()]):
        return ['This reply may ask the customer for a verification code from their phone or app. Such codes '
                'should not be shared; consider another way to verify.']
    return []


_SECRET_PATTERNS = [
    ('a private key', re.compile(r'-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----')),
    ('an access key', re.compile(r'\bAKIA[0-9A-Z]{16}\b')),
    ('an API token', re.compile(r'\b(?:sk-ant-|sk-|rk_live_|sk_live_|ghp_|gho_|ghs_|github_pat_|glpat-|'
                                r'xox[abprs]-)[A-Za-z0-9_-]{16,}')),
    ('a signed token', re.compile(r'\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{10,}')),
    ('an authorization header', re.compile(r'(?i)\b(?:authorization:\s*)?bearer\s+[A-Za-z0-9._~+/=-]{20,}')),
    ('a password in a link', re.compile(r'\b[a-z][a-z0-9+.-]*://[^\s:/@]+:[^\s@/]+@', re.I)),
]
_LABELLED = re.compile(r"(?i)\b(?:pass\s?words?|passwd|pwd|passcode|pin|secret|api[ _-]?key|access[ _-]?key|"
                       r"client[ _-]?secret|token|wi-?fi\s+key)\b\s*(?:is|:|=|-|was\s+set\s+to|set\s+to)\s*"
                       r"[\"'`]?(?P<value>[^\s\"'`]{4,})")
_NOT_A_VALUE = {
    'the', 'your', 'this', 'that', 'same', 'now', 'still', 'required', 'expired', 'reset', 'changed', 'below',
    'above', 'attached', 'correct', 'incorrect', 'wrong', 'valid', 'invalid', 'needed', 'missing', 'blank',
    'empty', 'locked', 'case-sensitive', 'unchanged', 'stored', 'saved', 'set', 'shown', 'hidden', 'sent',
    'working', 'not', 'being', 'going', 'only', 'what', 'whatever', 'something', 'available', 'there', 'here',
}


def _looks_secret(value):
    v = value.rstrip('.,;:!?)]}')
    if len(v) < 4 or v.lower() in _NOT_A_VALUE:
        return False
    if v.isdigit():
        return len(v) >= 4
    has_digit = any(c.isdigit() for c in v)
    has_symbol = any(not c.isalnum() for c in v)
    mixed = any(c.isupper() for c in v[1:]) and any(c.islower() for c in v)
    return has_digit or has_symbol or (mixed and len(v) >= 8)


def _secret_in_reply(text, params, ctx):
    kinds = [label for label, rx in _SECRET_PATTERNS if rx.search(text)]
    for m in _LABELLED.finditer(text):
        if _looks_secret(m.group('value')):
            kinds.append('a password or code')
            break
    for v in params.get('values') or []:
        try:
            if re.search(v, text):
                kinds.append('text matching a configured secret pattern')
                break
        except re.error:
            continue
    if not kinds:
        return []
    what = ', '.join(dict.fromkeys(kinds))
    return [f'This reply may contain {what}. Anything pasted here is stored on the ticket and may be '
            'e-mailed; consider removing it and using a secure message instead.']


_NEXT_STEP = re.compile(
    r"(?i)\bnext\s+steps?\b|\bI(?:'ll|\s+will)\b|\bwe(?:'ll|\s+will)\b|\bplease\b|\bcould\s+you\b|\bcan\s+you\b|"
    r"\bwould\s+you\b|\blet\s+(?:me|us)\s+know\b|\bonce\s+you\b|\bwhen\s+you\b|\bfollow[- ]?up\b|"
    r"\bby\s+(?:today|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday|end\s+of)\b|"
    r"\b(?:expect|scheduled|booked|plan\s+to|going\s+to)\b|\bresolved\b|\bno\s+further\s+action\b|\?")
_LIST_LINE = re.compile(r'(?m)^\s*(?:\d+[.)]|[-*•])\s+\S')


def _missing_next_steps(text, params, ctx):
    if ctx.closing:
        return []
    if word_count(text) < int(params.get('words') or 0):
        return []
    if _NEXT_STEP.search(text) or _LIST_LINE.search(text):
        return []
    return ['This reply may not tell the customer what happens next (who does what, and when). Consider '
            'adding a next step or an expected time.']


def _too_long(text, params, ctx):
    n, limit = word_count(text), int(params['words'])
    if n > limit:
        return [f'This reply is {n} words, longer than the {limit} words set for this customer or team. '
                'A shorter reply, or a summary first, may be easier to read.']
    return []


def _too_short(text, params, ctx):
    n, limit = word_count(text), int(params['words'])
    if n < limit:
        return [f'This reply is {n} word{"s" if n != 1 else ""}, shorter than the {limit} words expected. '
                'It may not give the customer enough to go on.']
    return []


def _split_pair(entry):
    for sep in ('=>', '=', ':'):
        if sep in entry:
            a, b = entry.split(sep, 1)
            return a.strip(), b.strip()
    return entry.strip(), ''


def _banned_phrase(text, params, ctx):
    out = []
    for entry in params.get('values') or []:
        phrase, instead = _split_pair(entry) if '=>' in entry else (entry.strip(), '')
        if phrase and re.search(rf'(?<!\w){re.escape(phrase)}(?!\w)', text, re.I):
            msg = f'This reply contains "{phrase}", wording your organization asks technicians to avoid.'
            if instead:
                msg += f' Suggested instead: "{instead}".'
            out.append(msg)
    return out


def _unexplained_acronyms(text, params, ctx):
    out = []
    for entry in params.get('values') or []:
        acronym, expansion = _split_pair(entry)
        if not acronym:
            continue
        rx = re.compile(rf'(?<![\w-]){re.escape(acronym)}(?![\w-])')
        m = rx.search(text)
        if not m:
            continue
        if expansion and expansion.lower() in text.lower():
            continue
        after = text[m.end():m.end() + 3]
        before = text[max(0, m.start() - 2):m.start()]
        if after.lstrip().startswith('(') or before.rstrip().endswith('('):
            continue
        msg = f'This reply uses "{acronym}" without explaining it; the customer may not know the term.'
        if expansion:
            msg += f' ({acronym} = {expansion})'
        out.append(msg)
    return out


register(Checker('credential_request', 'Asks for a password or code',
                 'Flags wording that asks the customer to send a password, PIN or sign-in code. '
                 'Optional values: extra terms to treat as credentials, one per line.',
                 _credential_request, uses=('values',)))
register(Checker('secret_in_reply', 'Password, key or token pasted in the reply',
                 'Flags private keys, API tokens, labelled passwords and passwords in links. Optional values: '
                 'extra regular expressions, one per line.', _secret_in_reply, uses=('values',)))
register(Checker('missing_next_steps', 'No next step',
                 'Flags a reply that does not say what happens next. Word limit: replies shorter than this '
                 'are not checked (0 checks every reply).',
                 _missing_next_steps, defaults={'words': 0}, uses=('words',), min_words=0))
register(Checker('too_long', 'Reply too long', 'Flags replies with more words than the limit.',
                 _too_long, defaults={'words': 300}, uses=('words',)))
register(Checker('too_short', 'Reply too short', 'Flags replies with fewer words than the limit.',
                 _too_short, defaults={'words': 5}, uses=('words',)))
register(Checker('banned_phrase', 'Wording to avoid',
                 'One phrase per line; "phrase => suggestion" adds a suggested alternative.',
                 _banned_phrase, uses=('values',)))
register(Checker('unexplained_acronyms', 'Unexplained acronyms',
                 'One acronym per line, optionally "DNS = Domain Name System". Flagged unless the reply '
                 'explains it (the expansion appears, or brackets follow).',
                 _unexplained_acronyms, uses=('values',)))

# ---------------------------------------------------------------------------
# Scope matching and inheritance
# ---------------------------------------------------------------------------

@dataclass
class Target:
    """What a rule is matched against. Any part may be missing (preview)."""
    organization_id: int | None = None
    contact_id: int | None = None
    queue_id: int | None = None
    ticket_type_id: int | None = None
    priority_id: int | None = None
    user_id: int | None = None
    role_ids: frozenset = frozenset()


def _role_ids(user, organization_id=None):
    """Every role template `user` works under at `organization_id`: the
    global role, the roles of access groups covering that customer (every
    customer for an all-customers group; only those when no customer is
    known) and, for staff without a global role, the role templates of
    memberships covering it. A role-scope rule applies when it names any of
    them."""
    if user is None:
        return frozenset()
    ids = set()
    try:
        profile = user.profile
    except Exception:
        profile = None
    global_id = getattr(profile, 'global_role_template_id', None) if profile is not None else None
    if global_id:
        ids.add(global_id)
    try:
        from accounts import access_groups
        for g in access_groups.group_grants(user):
            if g.role is None:
                continue
            if g.org_ids is None or (organization_id is not None and organization_id in g.org_ids):
                ids.add(g.role.pk)
    except Exception:
        pass
    if not global_id and organization_id is not None:
        try:
            from accounts.permission_utils import memberships_covering
            for m in memberships_covering(user, organization_id):
                if m.role_template_id:
                    ids.add(m.role_template_id)
        except Exception:
            pass
    return frozenset(ids)


def target_for(ticket=None, user=None, organization=None, contact=None):
    t = Target()
    if ticket is not None:
        t.organization_id = ticket.organization_id
        t.contact_id = ticket.contact_id
        t.queue_id = ticket.queue_id
        t.ticket_type_id = ticket.ticket_type_id
        t.priority_id = ticket.priority_id
    if organization is not None:
        t.organization_id = getattr(organization, 'pk', organization)
    if contact is not None:
        t.contact_id = getattr(contact, 'pk', contact)
    if user is not None:
        t.user_id = user.pk
        t.role_ids = _role_ids(user, t.organization_id)
    return t


_TARGET_ATTR = {'queue': 'queue_id', 'ticket_type': 'ticket_type_id', 'priority': 'priority_id',
                'technician': 'user_id', 'customer': 'organization_id', 'contact': 'contact_id'}


def _matching_rules(target):
    """One query: every active rule whose scope matches `target`."""
    from .models.communication import CommunicationRule
    q = Q(scope=SCOPE_INSTALLATION)
    for scope, attr in _TARGET_ATTR.items():
        value = getattr(target, attr)
        if value is not None:
            q |= Q(scope=scope, **{f'{SCOPE_FIELD[scope]}_id': value})
    if target.role_ids:
        q |= Q(scope='role', **{f"{SCOPE_FIELD['role']}_id__in": sorted(target.role_ids)})
    return list(CommunicationRule.objects.filter(is_active=True).filter(q)
                .select_related('queue', 'ticket_type', 'priority', 'role', 'technician', 'organization',
                                'contact'))


def _sort_key(rule):
    return (SCOPE_RANK.get(rule.scope, 0), rule.pk)


class EffectiveRule(NamedTuple):
    rule: object
    source: str        # where it came from, e.g. "Customer: ACME" or "Installation (everyone) — mandatory"


def _resolve(rules):
    """-> (effective [(rule, source)], explanation rows)."""
    by_key = {}
    for r in rules:
        if r.rule_key in CHECKERS:
            by_key.setdefault(r.rule_key, []).append(r)
    effective, rows = [], []
    for key in sorted(by_key):
        cands = sorted(by_key[key], key=_sort_key)
        winner = cands[-1]
        mandatory = [r for r in cands if r.mandatory and r.scope == SCOPE_INSTALLATION
                     and r.level != LEVEL_DISABLED]
        for r in cands:
            if r is winner:
                status = 'applies' if r.level != LEVEL_DISABLED else 'disabled'
            elif r in mandatory:
                status = 'mandatory'
            else:
                status = 'overridden'
            rows.append({'rule': r, 'source': r.source_label, 'status': status,
                         'overridden_by': winner.source_label if status == 'overridden' else '',
                         'check': CHECKERS[key].label})
        if winner.level != LEVEL_DISABLED:
            effective.append(EffectiveRule(winner, winner.source_label + (' — mandatory' if winner.mandatory else '')))
        for r in mandatory:
            if r is not winner:
                effective.append(EffectiveRule(r, r.source_label + ' — mandatory'))
    return effective, rows


def effective_rules(ticket, user):
    """The rules that apply to `user` replying on `ticket`, each with the
    scope it came from. Most specific scope wins per check; mandatory
    installation rules always apply in addition."""
    return _resolve(_matching_rules(target_for(ticket=ticket, user=user)))[0]


def explain_rules(target):
    """Configuration preview: every matching rule and what became of it."""
    effective, rows = _resolve(_matching_rules(target))
    return {'effective': effective, 'rows': rows}


# ---------------------------------------------------------------------------
# Checking a reply
# ---------------------------------------------------------------------------

@dataclass
class Finding:
    rule_id: int
    rule_key: str
    rule_name: str
    level: str
    message: str
    source: str
    mandatory: bool = False
    unavailable: bool = False
    guidance: str = ''

    def to_dict(self):
        out = asdict(self)
        out['level_label'] = level_label(self.level)
        out['badge'] = LEVEL_BADGE.get(self.level, 'bg-secondary')
        return out


def _run_rule(er, text, ctx):
    rule = er.rule
    checker = CHECKERS[rule.rule_key]
    base = dict(rule_id=rule.pk, rule_key=rule.rule_key, rule_name=rule.name, source=er.source,
                mandatory=rule.mandatory, guidance=rule.guidance or '')
    try:
        params = checker.clean_params(rule.parameters or {})
        messages = checker.run(text, params, ctx)
        if not isinstance(messages, (list, tuple)) or not all(isinstance(m, str) for m in messages):
            raise CheckUnavailable('invalid answer from the check')
    except Exception as exc:  # fail closed below — any failure is "could not run"
        fail_closed = rule.mandatory or LEVEL_RANK[rule.level] >= LEVEL_RANK[LEVEL_CORRECT]
        reason = str(exc)[:200] if isinstance(exc, CheckUnavailable) else exc.__class__.__name__
        if fail_closed:
            return [Finding(level=LEVEL_APPROVAL, unavailable=True, **base,
                            message=f'The check "{checker.label}" could not run ({reason}). This rule is '
                                    'required, so the reply is held for approval rather than sent unchecked.')]
        return [Finding(level=LEVEL_INFO, unavailable=True, **base,
                        message=f'The check "{checker.label}" could not run ({reason}); the reply was not '
                                'checked against it.')]
    return [Finding(level=rule.level, message=m, **base) for m in messages]


def check_reply(ticket, user, text, *, rules=None, closing=False):
    """Findings for `text` as a public reply by `user` on `ticket`. Duplicate
    messages (a mandatory rule and a more specific one finding the same
    thing) are kept once, at the higher level."""
    rules = effective_rules(ticket, user) if rules is None else rules
    ctx = CheckContext(ticket=ticket, user=user, closing=closing)
    found = {}
    for er in rules:
        for f in _run_rule(er, text or '', ctx):
            key = (f.rule_key, f.message)
            if key not in found or LEVEL_RANK[f.level] > LEVEL_RANK[found[key].level]:
                found[key] = f
    return sorted(found.values(), key=lambda f: -LEVEL_RANK[f.level])


def decide(findings, acknowledged=False):
    """'blocked' > 'held' > 'needs_ack' > 'acknowledged' > 'sent' (with
    findings) > 'clean'. Correction comes before approval so an approver is
    never asked to send text that still needs fixing."""
    levels = {f.level for f in findings}
    if LEVEL_CORRECT in levels:
        return 'blocked'
    if LEVEL_APPROVAL in levels:
        return 'held'
    if LEVEL_ACKNOWLEDGE in levels:
        return 'acknowledged' if acknowledged else 'needs_ack'
    return 'sent' if findings else 'clean'


# ---------------------------------------------------------------------------
# Preferences
# ---------------------------------------------------------------------------

def preference_rows(organization_id, contact_id=None):
    from .models.communication import CommunicationPreference
    q = Q(contact__isnull=True)
    if contact_id:
        q |= Q(contact_id=contact_id)
    rows = list(CommunicationPreference.objects.filter(organization_id=organization_id).filter(q))
    customer = next((r for r in rows if r.contact_id is None), None)
    contact = next((r for r in rows if r.contact_id is not None), None)
    return customer, contact


def merge_preferences(customer, contact):
    out = {}
    for name in PREFERENCE_FIELDS:
        for row, source in ((contact, 'contact'), (customer, 'customer')):
            value = getattr(row, name, '') if row is not None else ''
            if value:
                label = value
                display = getattr(row, f'get_{name}_display', None)
                if display is not None:
                    label = display()
                out[name] = {'value': value, 'label': label, 'source': source}
                break
    return out


def effective_preferences(ticket):
    """Communication preference for the ticket's contact, falling back field
    by field to the customer's. {} when nothing is set."""
    return merge_preferences(*preference_rows(ticket.organization_id, ticket.contact_id))


# ---------------------------------------------------------------------------
# Permissions
# ---------------------------------------------------------------------------

def _active(user):
    return bool(user is not None and user.is_authenticated and user.is_active)


def can_manage_rules(user):
    """Installation-wide policy: superusers only (like PSA global settings)."""
    return _active(user) and user.is_superuser


def can_override(user):
    """The documented exception path: superusers only, always with a reason."""
    return _active(user) and user.is_superuser


def can_approve(user, held):
    """Supervisor approval: never the author; superuser, or a technician who
    may work other technicians' tickets at that customer (tech_access
    review_others). The caller resolves the ticket through the user's ticket
    scope first."""
    if not _active(user) or held.author_id == user.pk:
        return False
    from psa.visibility import is_msp_staff
    if not is_msp_staff(user):
        return False
    if user.is_superuser:
        return True
    from tech_access.resolver import decide as ta_decide
    return ta_decide(user, held.ticket.organization, 'review_others', ticket=held.ticket).allowed


def _in_scope(user, organization_id):
    from accounts.permission_utils import staff_client_org_ids
    from psa.visibility import is_msp_staff
    if not _active(user) or not is_msp_staff(user):
        return False
    scope = staff_client_org_ids(user)
    return scope is None or organization_id in scope


def can_view_preferences(user, organization_id):
    from accounts.permission_utils import user_has_org_perm
    return _in_scope(user, organization_id) and user_has_org_perm(user, organization_id, 'tickets_view')


def can_edit_preferences(user, organization_id):
    from accounts.permission_utils import user_has_org_perm
    return _in_scope(user, organization_id) and user_has_org_perm(user, organization_id, 'tickets_edit')


# ---------------------------------------------------------------------------
# The gate every public-reply path runs
# ---------------------------------------------------------------------------

@dataclass
class GateResult:
    decision: str                       # clean, sent, acknowledged, corrected, needs_ack, blocked, held,
                                        # exception, refused (exception asked without permission / reason)
    findings: list = field(default_factory=list)
    record: object = None
    held: object = None
    error: str = ''

    @property
    def proceed(self):
        """Post the reply now."""
        return self.decision in ('clean', 'sent', 'acknowledged', 'corrected', 'exception')

    def finish(self, comment):
        """Link the posted comment to the audit record."""
        if self.record is not None and comment is not None:
            type(self.record).objects.filter(pk=self.record.pk).update(comment=comment)

    def findings_dicts(self):
        return [f.to_dict() for f in self.findings]

    def summary(self):
        if self.decision == 'blocked':
            return ('This reply needs a change before it can be sent. It was NOT sent; your text is kept '
                    'as a draft.')
        if self.decision == 'needs_ack':
            return ('Please review the possible concerns below and tick "I have reviewed these" to send. '
                    'Nothing was sent; your text is kept as a draft.')
        if self.decision == 'held':
            return 'This reply was held for supervisor approval. It will not be sent until an approver sends it.'
        if self.decision == 'refused':
            return self.error
        return ''


def _audit(user, ticket, description, extra, request=None):
    from audit.models import AuditLog
    ip = path = ''
    if request is not None:
        from core.client_ip import get_client_ip
        ip, path = get_client_ip(request), request.path
    AuditLog.log(user=user, action='update', organization=ticket.organization,
                 object_type='service_intelligence.ReplyCheckRecord', object_id=extra.get('record'),
                 object_repr=f'reply check on {ticket.ticket_number}', description=description,
                 ip_address=ip or None, path=path, extra_data=extra)


def gate_public_reply(ticket, user, text, *, acknowledged=False, exception_reason='', channel='web',
                      send_email=False, cc_emails=(), parent_comment=None, has_secure_message=False,
                      request=None, closing=False):
    """Run the communication rules on a public reply before it is posted.

    Only MSP technicians are checked; customer users and internal notes are
    never passed here. With no rule configured this costs one query and
    writes nothing. When the result says ``held`` a HeldReply was created and
    the caller must NOT post the reply.
    """
    from psa.visibility import is_msp_staff
    from .models.communication import HeldReply, ReplyCheckRecord
    if not is_msp_staff(user):
        return GateResult('clean')
    rules = effective_rules(ticket, user)
    if not rules:
        return GateResult('clean')
    findings = check_reply(ticket, user, text, rules=rules, closing=closing)
    decision = decide(findings, acknowledged=acknowledged)
    now = timezone.now()
    words = word_count(text)
    exception_reason = (exception_reason or '').strip()

    if decision in ('blocked', 'held', 'needs_ack') and exception_reason:
        if not can_override(user):
            return GateResult('refused', findings,
                              error='Only an administrator can send a reply by exception. Nothing was sent.')
        if len(exception_reason) < MIN_EXCEPTION_REASON:
            return GateResult('refused', findings,
                              error=f'Give a reason of at least {MIN_EXCEPTION_REASON} characters for the '
                                    'exception. Nothing was sent.')
        record = ReplyCheckRecord.objects.create(
            ticket=ticket, user=user, channel=channel, findings=[f.to_dict() for f in findings],
            decision='exception', word_count=words, exception_by=user, exception_reason=exception_reason,
            decided_at=now)
        _audit(user, ticket, f'Reply on {ticket.ticket_number} sent by exception over communication rules',
               {'event': 'communication_exception', 'record': record.pk, 'reason': exception_reason,
                'would_have_been': decision, 'rules': sorted({f.rule_id for f in findings})}, request)
        return GateResult('exception', findings, record)

    if decision == 'held' and has_secure_message:
        # The encrypted secure message is never parked in plain text.
        decision = 'blocked'
        findings = findings + [Finding(rule_id=0, rule_key='held_secure', rule_name='Supervisor approval',
                                       level=LEVEL_CORRECT, source='', message=(
                                           'This reply needs supervisor approval, and a secure message cannot '
                                           'wait for approval. Remove the secure message and send it '
                                           'separately once the reply is approved.'))]

    if decision == 'clean':
        _resolve_previous(ticket, user, now)
        return GateResult('clean')

    if decision in ('sent', 'acknowledged'):
        prior = _resolve_previous(ticket, user, now)
        record = ReplyCheckRecord.objects.create(
            ticket=ticket, user=user, channel=channel, findings=[f.to_dict() for f in findings],
            decision='corrected' if (prior and decision == 'sent' and not any(
                LEVEL_RANK[f.level] >= LEVEL_RANK[LEVEL_WARN] for f in findings)) else decision,
            word_count=words, decided_at=now)
        return GateResult(decision, findings, record)

    with transaction.atomic():
        record = ReplyCheckRecord.objects.create(
            ticket=ticket, user=user, channel=channel, findings=[f.to_dict() for f in findings],
            decision=decision, word_count=words)
        held = None
        if decision == 'held':
            held = HeldReply.objects.create(
                ticket=ticket, author=user, body=text, send_email=bool(send_email),
                cc_emails=list(cc_emails or []), parent_comment=parent_comment, check_record=record)
    if held is not None:
        _audit(user, ticket, f'Reply on {ticket.ticket_number} held for supervisor approval',
               {'event': 'communication_held', 'record': record.pk, 'held_reply': held.pk,
                'rules': sorted({f.rule_id for f in findings})}, request)
    return GateResult(decision, findings, record, held)


def _resolve_previous(ticket, user, now):
    """Mark earlier refused attempts on this ticket as resolved; True if any."""
    from .models.communication import ReplyCheckRecord
    return bool(ReplyCheckRecord.objects.filter(
        ticket=ticket, user=user, decision__in=('blocked', 'needs_ack'), resolved_at__isnull=True,
    ).update(resolved_at=now))


# ---------------------------------------------------------------------------
# Held replies
# ---------------------------------------------------------------------------

class HeldReplyError(Exception):
    pass


def approve_held_reply(held, approver, *, note='', request=None):
    """Send a held reply as its author's reply. Returns the TicketComment.
    E-mailing it (when the author asked) is the caller's job, after commit."""
    from psa.models import Ticket, TicketComment
    from .models.communication import HeldReply, ReplyCheckRecord
    if not can_approve(approver, held):
        raise HeldReplyError('You cannot approve this reply.')
    with transaction.atomic():
        locked = HeldReply.objects.select_for_update().get(pk=held.pk)
        if locked.status != 'pending':
            raise HeldReplyError('This reply was already decided.')
        now = timezone.now()
        comment = TicketComment.objects.create(
            ticket=locked.ticket, author=locked.author, body=locked.body, is_internal=False, is_system=False,
            parent_comment=locked.parent_comment, cc_emails=locked.cc_emails if locked.send_email else [])
        locked.status, locked.decided_by, locked.decided_at = 'sent', approver, now
        locked.decision_note, locked.comment = note.strip(), comment
        locked.save(update_fields=['status', 'decided_by', 'decided_at', 'decision_note', 'comment'])
        ReplyCheckRecord.objects.filter(pk=locked.check_record_id).update(
            decision='approved', approved_by=approver, decided_at=now, comment=comment)
        ticket = locked.ticket
        fields = {'updated_by': approver, 'updated_at': now, 'last_tech_response_at': now}
        if not ticket.first_response_at:
            fields['first_response_at'] = now
        Ticket.objects.filter(pk=ticket.pk).update(**fields)
    _audit(approver, ticket, f'Held reply on {ticket.ticket_number} approved and sent',
           {'event': 'communication_approved', 'record': locked.check_record_id, 'held_reply': locked.pk,
            'comment': comment.pk, 'author': locked.author_id}, request)
    held.status, held.comment = 'sent', comment
    return comment


def reject_held_reply(held, approver, *, note, request=None):
    from .models.communication import HeldReply, ReplyCheckRecord
    if not can_approve(approver, held):
        raise HeldReplyError('You cannot decide on this reply.')
    note = (note or '').strip()
    if not note:
        raise HeldReplyError('Say why, so the author can revise the reply.')
    now = timezone.now()
    n = HeldReply.objects.filter(pk=held.pk, status='pending').update(
        status='rejected', decided_by=approver, decided_at=now, decision_note=note)
    if not n:
        raise HeldReplyError('This reply was already decided.')
    ReplyCheckRecord.objects.filter(pk=held.check_record_id).update(decision='rejected', decided_at=now)
    _audit(approver, held.ticket, f'Held reply on {held.ticket.ticket_number} rejected',
           {'event': 'communication_rejected', 'record': held.check_record_id, 'held_reply': held.pk,
            'note': note}, request)


def withdraw_held_reply(held, user, request=None):
    """The author takes the reply back; its text returns as their draft."""
    from psa.models import TicketDraft
    from .models.communication import HeldReply, ReplyCheckRecord
    if held.author_id != user.pk:
        raise HeldReplyError('Only the author can withdraw this reply.')
    now = timezone.now()
    n = HeldReply.objects.filter(pk=held.pk, status='pending').update(
        status='withdrawn', decided_by=user, decided_at=now)
    if not n:
        raise HeldReplyError('This reply was already decided.')
    ReplyCheckRecord.objects.filter(pk=held.check_record_id).update(decision='withdrawn', decided_at=now)
    TicketDraft.objects.update_or_create(user=user, ticket=held.ticket,
                                         defaults={'body': held.body, 'is_internal': False})
    _audit(user, held.ticket, f'Held reply on {held.ticket.ticket_number} withdrawn by its author',
           {'event': 'communication_withdrawn', 'record': held.check_record_id, 'held_reply': held.pk},
           request)


__all__ = [
    'CHECKERS', 'CheckUnavailable', 'Checker', 'EffectiveRule', 'Finding', 'GateResult', 'HeldReplyError',
    'LEVEL_ACKNOWLEDGE', 'LEVEL_APPROVAL', 'LEVEL_CORRECT', 'LEVEL_DISABLED', 'LEVEL_INFO', 'LEVEL_WARN',
    'Target', 'approve_held_reply', 'can_approve', 'can_edit_preferences', 'can_manage_rules', 'can_override',
    'can_view_preferences', 'check_reply', 'decide', 'effective_preferences', 'effective_rules',
    'explain_rules', 'gate_public_reply', 'register', 'reject_held_reply', 'target_for', 'withdraw_held_reply',
]
