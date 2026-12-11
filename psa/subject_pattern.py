"""The subject pattern that threads an inbound email to an existing ticket.

Each email configuration has a regular expression (``subject_ticket_pattern``,
default ``PSA-\\d{4}-\\d{6}``) that finds a ticket number in the subject of an
incoming message. The pattern is written by an administrator, the subject by
whoever sends the email, so both sides are bounded here:

- the pattern must compile, be at most ``MAX_PATTERN_LENGTH`` characters, and
  may not use constructs whose matching time can grow without bound
  (back-references, or a quantified group that itself contains a quantifier,
  such as ``(a+)+``);
- only the first ``MAX_SUBJECT_LENGTH`` characters of a subject are searched
  (the RFC 5322 line length; a ticket number is always near the start).

The poller and the settings form both use these functions, so a pattern that
would be refused on save is also refused when an older row still holds one.
"""
from __future__ import annotations

import re

DEFAULT_PATTERN = r'PSA-\d{4}-\d{6}'
MAX_PATTERN_LENGTH = 200
MAX_SUBJECT_LENGTH = 998

_REPEAT_BRACE = re.compile(r'\{\d{0,4},\d{0,4}\}')
_ANY_BRACE = re.compile(r'\{\d{0,4}(?:,\d{0,4})?\}')


def _quantifier_at(pattern, i, *, unbounded_only):
    """Length of the quantifier starting at pattern[i], or 0.

    unbounded_only: only *, + and {m,n} count (a repeat of a group); ? and
    {n} cannot make the inner repetition ambiguous."""
    if i >= len(pattern):
        return 0
    c = pattern[i]
    if c in '*+':
        return 1
    if c == '?' and not unbounded_only:
        return 1
    if c == '{':
        m = (_REPEAT_BRACE if unbounded_only else _ANY_BRACE).match(pattern, i, i + 12)
        return len(m.group(0)) if m else 0
    return 0


def _has_nested_quantifier(pattern) -> bool:
    """True for a group that contains a repetition and is itself repeated:
    (a+)+, (\\w*x)*, (a{1,9}){2,} ... One linear pass: escapes and character
    classes are skipped, each open group remembers whether it repeats anything."""
    stack = []          # per open group: does it contain a quantifier?
    i, n = 0, len(pattern)
    while i < n:
        c = pattern[i]
        if c == '\\':
            i += 2
            continue
        if c == '[':
            i += 1
            if i < n and pattern[i] == '^':
                i += 1
            if i < n and pattern[i] == ']':
                i += 1
            while i < n and pattern[i] != ']':
                i += 2 if pattern[i] == '\\' else 1
            i += 1
            continue
        if c == '(':
            stack.append(False)
            i += 1
            if i < n and pattern[i] == '?':      # (?:  (?=  (?!  (?<=  (?<!  (?P<name>  (?i)
                i += 1
                if pattern.startswith(('<=', '<!'), i):
                    i += 2
                elif pattern.startswith(('P<', '<'), i):
                    close = pattern.find('>', i)
                    i = close + 1 if close != -1 else n
                else:
                    while i < n and (pattern[i].isalpha() or pattern[i] == '-'):
                        i += 1
                    if i < n and pattern[i] in ':=!>':
                        i += 1
            continue
        if c == ')':
            inner = stack.pop() if stack else False
            i += 1
            q = _quantifier_at(pattern, i, unbounded_only=True)
            if q and inner:
                return True
            if stack and (inner or _quantifier_at(pattern, i, unbounded_only=False)):
                stack[-1] = True
            continue
        q = _quantifier_at(pattern, i, unbounded_only=False)
        if q:
            if stack:
                stack[-1] = True
            i += q
            continue
        i += 1
    return False


# \1 .. \99 and (?P=name): back-references can make matching exponential.
_BACKREFERENCE = re.compile(r'\\[1-9]|\(\?P=')


class PatternError(ValueError):
    """The pattern is not usable; the message is safe to show an administrator."""


def check_pattern(pattern) -> str:
    """The pattern itself when it is usable, else PatternError."""
    if not isinstance(pattern, str) or not pattern:
        raise PatternError('Enter a subject pattern.')
    if len(pattern) > MAX_PATTERN_LENGTH:
        raise PatternError(f'The subject pattern may be at most {MAX_PATTERN_LENGTH} characters.')
    if _BACKREFERENCE.search(pattern):
        raise PatternError('The subject pattern may not use back-references.')
    if _has_nested_quantifier(pattern):
        raise PatternError('The subject pattern may not repeat a group that already contains a '
                           'repetition, such as (a+)+.')
    try:
        re.compile(pattern)
    except re.error:
        raise PatternError('The subject pattern is not a valid regular expression.') from None
    return pattern


def compile_pattern(pattern):
    """Compiled pattern, or PatternError."""
    return re.compile(check_pattern(pattern))


def find_ticket_number(compiled, subject) -> str:
    """The first match of ``compiled`` in the start of ``subject``, or ''."""
    m = compiled.search(str(subject or '')[:MAX_SUBJECT_LENGTH])
    return m.group(0) if m else ''
