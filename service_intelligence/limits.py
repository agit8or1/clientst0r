"""115.13 / 115.14: the hub's usage limits for Service Intelligence AI calls.

    from service_intelligence.limits import LimitExceeded, check_and_count, add_tokens
    try:
        usage = check_and_count(user, organization, tokens=estimate, feature='troubleshooting')
    except LimitExceeded as e:
        ...show e.message; no provider call...
    text, t_in, t_out = <provider call>
    add_tokens(usage, t_in + t_out)

Limits (ServiceIntelligenceSettings, 0 = no limit of that kind):

  max_ai_requests_per_user_per_hour   requests by this user in the last 60 minutes
  max_ai_requests_per_day             requests by everyone since local midnight
  monthly_token_limit                 tokens used this calendar month plus `tokens`

Each accepted check records one AIUsage row before the call, so a request
that then fails at the provider still counts (a failing provider cannot be
retried in a loop past the limits). These limits come on top of psa_ai's
per-customer budgets (budget.reserve), which the provider call path applies
as well. Unreadable settings fail closed.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from django.db.models import F, Sum
from django.utils import timezone

logger = logging.getLogger('service_intelligence.limits')


class LimitExceeded(Exception):
    def __init__(self, message):
        super().__init__(message)
        self.message = message


def _month_start(now):
    local = timezone.localtime(now)
    return local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def usage_summary(user=None, now=None) -> dict:
    from .models import AIUsage
    now = now or timezone.now()
    day_start = timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)
    out = {
        'day_requests': AIUsage.objects.filter(created_at__gte=day_start).count(),
        'month_tokens': AIUsage.objects.filter(created_at__gte=_month_start(now))
        .aggregate(s=Sum('tokens'))['s'] or 0,
    }
    if user is not None and getattr(user, 'pk', None):
        out['user_hour_requests'] = AIUsage.objects.filter(
            user=user, created_at__gte=now - timedelta(hours=1)).count()
    return out


def check_and_count(user, organization, tokens: int = 0, feature: str = ''):
    """Record one request and return its AIUsage row, or raise LimitExceeded
    with a message for the technician. `tokens` is the estimate checked
    against the monthly token limit."""
    from .models import AIUsage, ServiceIntelligenceSettings
    try:
        si = ServiceIntelligenceSettings.load()
        now = timezone.now()
        uid = getattr(user, 'pk', None)
        if si.max_ai_requests_per_user_per_hour and uid:
            n = AIUsage.objects.filter(user_id=uid, created_at__gte=now - timedelta(hours=1)).count()
            if n >= si.max_ai_requests_per_user_per_hour:
                raise LimitExceeded(f'You have reached the limit of {si.max_ai_requests_per_user_per_hour} '
                                    'Service Intelligence AI requests per hour. Try again later.')
        if si.max_ai_requests_per_day:
            day_start = timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)
            if AIUsage.objects.filter(created_at__gte=day_start).count() >= si.max_ai_requests_per_day:
                raise LimitExceeded(f"Today's limit of {si.max_ai_requests_per_day} Service Intelligence AI "
                                    'requests for this installation is reached.')
        if si.monthly_token_limit:
            used = AIUsage.objects.filter(created_at__gte=_month_start(now)).aggregate(s=Sum('tokens'))['s'] or 0
            if used + max(0, int(tokens or 0)) > si.monthly_token_limit:
                raise LimitExceeded("This month's Service Intelligence AI token limit is reached "
                                    f'({used} of {si.monthly_token_limit} tokens used).')
        return AIUsage.objects.create(user_id=uid, organization_id=getattr(organization, 'pk', organization),
                                      feature=(feature or '')[:40])
    except LimitExceeded:
        raise
    except Exception:  # noqa: BLE001 — unreadable limits: refuse rather than call a provider unchecked
        logger.exception('Service Intelligence limits could not be checked')
        raise LimitExceeded('Service Intelligence usage limits could not be checked, so the request was not sent.')


def add_tokens(usage, tokens: int):
    """Add the tokens a call actually used to its usage row."""
    from .models import AIUsage
    if usage is None or not tokens:
        return
    AIUsage.objects.filter(pk=usage.pk).update(tokens=F('tokens') + max(0, int(tokens)))


def prune(now=None, keep_days: int = 62) -> int:
    """Usage rows are only needed for the current hour, day and month."""
    from .models import AIUsage
    now = now or timezone.now()
    n, _ = AIUsage.objects.filter(created_at__lt=now - timedelta(days=keep_days)).delete()
    return n
