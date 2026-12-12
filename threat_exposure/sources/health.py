"""Source health (119.4, spec 24 and CLAUDE.md fault isolation): one state
per intelligence source, computed from stored fields only (never a call).

A disabled, never-synced, failing, rate-limited or stale source is never
shown as healthy, and its label carries the last successful sync, so stale
data is never read as current and a failed source never implies a secure
customer.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from django.utils import timezone

DISABLED, NEVER, OK, STALE, FAILING, RATE_LIMITED, NO_FETCHER = (
    'disabled', 'never', 'ok', 'stale', 'failing', 'rate_limited', 'no_fetcher')
LABELS = {DISABLED: 'Disabled', NEVER: 'Never synchronized', OK: 'Current', STALE: 'Stale',
          FAILING: 'Failing', RATE_LIMITED: 'Rate limited', NO_FETCHER: 'No fetcher yet'}
BADGES = {DISABLED: 'neutral', NEVER: 'warn', OK: 'success', STALE: 'warn', FAILING: 'danger',
          RATE_LIMITED: 'warn', NO_FETCHER: 'neutral'}


@dataclass(frozen=True)
class SourceHealth:
    state: str
    last_success: datetime | None
    last_attempt: datetime | None
    error: str = ''
    rate_limited_until: datetime | None = None

    @property
    def label(self):
        return LABELS[self.state]

    @property
    def badge(self):
        return BADGES[self.state]

    @property
    def healthy(self):
        return self.state == OK


def source_health(source, now=None, *, has_fetcher=None) -> SourceHealth:
    now = now or timezone.now()
    kw = {'last_success': source.last_success_at, 'last_attempt': source.last_attempt_at,
          'error': source.last_error or '', 'rate_limited_until': source.rate_limited_until}
    if not source.enabled:
        return SourceHealth(DISABLED, **kw)
    if has_fetcher is False:
        return SourceHealth(NO_FETCHER, **kw)
    if source.rate_limited_until and source.rate_limited_until > now:
        return SourceHealth(RATE_LIMITED, **kw)
    if source.consecutive_failures and (source.last_success_at is None or source.last_attempt_at is None
                                        or source.last_attempt_at >= source.last_success_at):
        return SourceHealth(FAILING, **kw)
    if source.last_success_at is None:
        return SourceHealth(NEVER, **kw)
    if source.is_stale(now):
        return SourceHealth(STALE, **kw)
    return SourceHealth(OK, **kw)
