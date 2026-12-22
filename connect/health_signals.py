"""79.77: connected-application signals in the customer health score
(health_score, Phase 78). Registered from ConnectConfig.ready; left out
altogether while Agit8or Connect is off (Signal.enabled), so a standalone
install computes exactly what it computed before.

technical
  * connect_devices    — Rem0te device health: share of current devices online
  * connect_incidents  — open critical / high incidents from active connections
backup
  * connect_backups    — St0r backup status: share of current backup clients
                         reported current (backup status, not a verified restore)
security
  * connect_firewalls  — OPNManager firewall connectivity: share of current
                         firewalls online (degraded counts half)

Unknown is not healthy (health_score.registry): a subject whose observation
is stale, whose connection is no longer active, or whose state is unknown is
left out of the ratio and named in the explanation; with no current, known
subject the signal is unknown (or stale), never scored as good and never as
zero risk. The incident signal is scored only while the customer has current
data from an active connection (no incidents from a silent source is not
evidence of health). Existing signals and their weights are unchanged; each
signal has the registry's default weight and can be set to 0 in the health
score settings.
"""
from __future__ import annotations

from . import c360, identity

SOURCE = 'Agit8or Connect'


def _enabled(config):
    return identity.enabled()


def _summary(ctx):
    cache = ctx.extra.setdefault('connect_c360', {})
    if 'summary' not in cache:
        cache['summary'] = c360.summary(ctx.client.pk, now=ctx.now)
    return cache['summary']


def _not_scored(sec, what):
    from health_score.registry import unknown
    if sec['total'] == 0:
        return unknown(f'No {what} reported by a connected application for this customer.', source=SOURCE)
    parts = []
    if sec['stale']:
        parts.append(f"{sec['stale']} stale")
    if sec['disconnected']:
        parts.append(f"{sec['disconnected']} from a disconnected source")
    unknown_n = sum(sec['current'].values())
    if unknown_n:
        parts.append(f'{unknown_n} with an unknown state')
    text = (f"No current, known {what} state ({', '.join(parts)}): left out of the score, neither healthy nor "
            'unhealthy.')
    status = 'stale' if sec['stale'] and not sec['disconnected'] and not unknown_n else 'unknown'
    return unknown(text, source=SOURCE, status=status, as_of=sec['stale_newest'])


def _ratio_signal(ctx, name, good, half=(), what='', noun=''):
    from health_score.registry import result
    sec = _summary(ctx)['sections'][name]
    cur = sec['current']
    known = {st: n for st, n in cur.items() if st in good or st in half or st in BAD[name]}
    total = sum(known.values())
    if not total:
        return _not_scored(sec, what)
    value = 100.0 * (sum(known.get(s, 0) for s in good) + 0.5 * sum(known.get(s, 0) for s in half)) / total
    left_out = sec['stale'] + sec['disconnected'] + sum(cur.values()) - total
    text = ', '.join(f'{n} {c360.STATE_LABELS[sec["schema"]].get(st, st)}' for st, n in sorted(known.items()))
    text = f'{text} of {total} current {noun}.'
    if left_out:
        text += f' {left_out} stale, disconnected or unknown left out (not counted as healthy).'
    return result(value, ctx.grade(value), sec['newest'], SOURCE, [], text)


BAD = {'device': ('offline',), 'backup': ('overdue', 'failed'), 'firewall': ('offline',)}


def connect_devices(ctx):
    return _ratio_signal(ctx, 'device', ('online',), what='device', noun='devices (Rem0te)')


def connect_backups(ctx):
    out = _ratio_signal(ctx, 'backup', ('current',), what='backup', noun='backup clients (St0r)')
    if out.get('value') is not None:
        out['explanation'] += ' Backup status as reported by St0r; not a verified restore.'
    return out


def connect_firewalls(ctx):
    return _ratio_signal(ctx, 'firewall', ('online',), half=('degraded',), what='firewall',
                         noun='firewalls (OPNManager)')


def connect_incidents(ctx):
    from health_score.registry import result, unknown
    data = _summary(ctx)
    current = any(sum(sec['current'].values()) for sec in data['sections'].values())
    inc = data['incidents']
    if not current:
        return unknown('No current data from an active connected application: open incidents are not scored '
                       '(no incidents from a silent source is no evidence of health).', source=SOURCE)
    critical, severe = inc['critical_live'], inc['severe_live']
    value = max(0.0, 100.0 - 25 * critical - 10 * (severe - critical))
    text = (f'{critical} critical and {severe - critical} high open incident{"s" if severe - critical != 1 else ""} '
            'reported by active connected applications.')
    if inc['from_inactive']:
        text += f" {inc['from_inactive']} open incident(s) from a disconnected source left out."
    return result(value, ctx.grade(value), data['now'], SOURCE, [], text)


def register():
    from health_score.registry import signal
    common = dict(enabled=_enabled)
    signal('technical', 'connect_devices', 'Connected devices online (Rem0te)',
           description='79.77: share of devices Rem0te currently reports online; stale, disconnected and unknown '
                       'devices are left out.', **common)(connect_devices)
    signal('technical', 'connect_incidents', 'Open critical/high incidents (connected applications)',
           description='79.77: 100 minus 25 per critical and 10 per high open incident from active connections; '
                       'unknown without current connected data.', **common)(connect_incidents)
    signal('backup', 'connect_backups', 'Backup status current (St0r)',
           description='79.77: share of backup clients St0r currently reports current (backup status, not a '
                       'verified restore); overdue and failed count against it.', **common)(connect_backups)
    signal('security', 'connect_firewalls', 'Firewalls online (OPNManager)',
           description='79.77: share of firewalls OPNManager currently reports online (degraded counts half); '
                       'stale, disconnected and unknown firewalls are left out.', **common)(connect_firewalls)
