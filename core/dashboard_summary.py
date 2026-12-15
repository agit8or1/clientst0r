"""Daily summary line under the dashboard title (Phase 152.4).

"Good afternoon, Dewey. 4 critical or high-priority tickets and 1 missed SLA
deadline need attention. 2 monitors are down."

Deterministic, no AI: the greeting follows the hour in the user's time zone
(the active time zone, set from the profile by the middleware), the name is
the user's first name (else the username), and the figures are the ones the
dashboard's figures count, in the same scope (each gated as its figure is):

    critical  open critical / high-priority tickets  (Critical / high)
    breached  open tickets past their SLA deadline   (SLA breached)
    down      website monitors that are down         (Monitors down)
    approvals approvals waiting for this user        (Pending approvals;
              only when that figure is on the dashboard: the queues cost
              several reads)

Nothing urgent: "Nothing urgent needs your attention right now." Figures the
user may not see are never mentioned.
"""
from __future__ import annotations

from django.utils import timezone


def greeting(now=None):
    hour = timezone.localtime(now).hour
    if hour < 5:
        return 'Good evening'
    if hour < 12:
        return 'Good morning'
    if hour < 18:
        return 'Good afternoon'
    return 'Good evening'


def _n(count, one, many):
    return f'{count} {one if count == 1 else many}'


def join(parts):
    if len(parts) <= 1:
        return ''.join(parts)
    return ', '.join(parts[:-1]) + ' and ' + parts[-1]


def sentence(name, counts, now=None):
    """The summary text from {'critical', 'breached', 'down', 'approvals'}
    (a missing or None figure is not mentioned)."""
    hello = greeting(now) + (f', {name}.' if name else '.')
    attention = []
    if counts.get('critical'):
        attention.append(_n(counts['critical'], 'critical or high-priority ticket',
                            'critical or high-priority tickets'))
    if counts.get('breached'):
        attention.append(_n(counts['breached'], 'missed SLA deadline', 'missed SLA deadlines'))
    out = [hello]
    if attention:
        single = len(attention) == 1 and attention[0].startswith('1 ')
        out.append(join(attention) + (' needs attention.' if single else ' need attention.'))
    if counts.get('down'):
        out.append(_n(counts['down'], 'monitor is down.', 'monitors are down.'))
    if counts.get('approvals'):
        out.append(_n(counts['approvals'], 'approval is waiting for you.', 'approvals are waiting for you.'))
    if len(out) == 1:
        out.append('Nothing urgent needs your attention right now.')
    return ' '.join(out)


def counts_for(request, org, kpis):
    """The figures behind the summary, read from the dashboard's figure
    contexts already built (`kpis`: {key: ctx}) where possible, else from the
    same builders when the user may see that figure."""
    from core import dashboard_widgets as dw
    pairs = {
        'critical': ('kpi_critical', 'g_kpi_critical'),
        'breached': ('kpi_overdue', 'g_kpi_breached'),
        'down': ('kpi_monitors_down', 'g_kpi_monitors_down'),
        'approvals': ('kpi_approvals', 'g_kpi_approvals'),
    }
    out = {}
    for name, (org_key, global_key) in pairs.items():
        key = org_key if org is not None else global_key
        ctx = kpis.get(key)
        if ctx is None and name != 'approvals':
            widget = dw.BY_KEY.get(key)
            if widget is not None and dw.widget_available(request, widget):
                try:
                    ctx = widget.build(request, org)
                except Exception:
                    ctx = None
        if ctx and isinstance(ctx.get('value'), int):
            out[name] = ctx['value']
    return out


def summary(request, org, kpis):
    user = request.user
    name = (user.first_name or '').strip() or user.get_username()
    counts = counts_for(request, org, kpis)
    return {'text': sentence(name, counts), 'counts': counts,
            'urgent': bool(counts.get('critical') or counts.get('breached') or counts.get('down'))}
