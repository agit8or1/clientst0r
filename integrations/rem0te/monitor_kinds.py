"""
The six Rem0te monitor kinds contract revision 3 does not carry
(pairing.REM0TE_KINDS_NOT_SENT): AGENT_SILENT, DRIVE_FREE, UPTIME_LONG,
UPDATES_MISSING, UPDATE_FAILED, WARRANTY_EXPIRING.

Clientst0r's handlers exist, but a kind is accepted only when revision 4
(proposed, inactive — revision4.py) is active for the connection and Rem0te
lists the kind in `alert_kinds`. Otherwise the connection page keeps
showing it as "not sent", and an event carrying it is skipped as not
understood exactly as before (alerts._skip).

An accepted alert is validated as a revision-3 alert apart from its kind,
plus its kind's `detail` payload against the proposed schema, and then goes
the usual way: one ticket per (connection, alert id) — or the alert policy,
when it is on — with the detail as plain-text lines.

WARRANTY_EXPIRING is also produced locally from the Asset's warranty fields
(warranty.py). Both paths share one dedupe key per asset and expiry date
(psa_ai.MonitorTicketKey), so the same warranty never opens two tickets.
"""
from __future__ import annotations

from . import client, revision4, schema

KINDS = {
    'AGENT_SILENT': {'label': 'Agent not checking in', 'category': 'offline'},
    'DRIVE_FREE': {'label': 'Free space on other fixed drives', 'category': 'disk'},
    'UPTIME_LONG': {'label': 'Not restarted in a long time', 'category': 'reboot_pending'},
    'UPDATES_MISSING': {'label': 'Security updates missing', 'category': 'windows_update'},
    'UPDATE_FAILED': {'label': 'Update install failed', 'category': 'windows_update'},
    'WARRANTY_EXPIRING': {'label': 'Hardware warranty expiring', 'category': 'other'},
}
# A revision-3 kind with no meaning of its own, used only to check the rest
# of an accepted alert against the vendored schema.
_STAND_IN = 'EVENT_MATCH'


def sent_by_peer(connection) -> set:
    """The kinds this connection's Rem0te sends (revision 4 active and listed)."""
    listed = revision4.additions(connection).get('alert_kinds') or []
    return {k for k in listed if k in KINDS}


def accepted(connection, kind) -> bool:
    return kind in KINDS and kind in sent_by_peer(connection)


def detail_errors(kind, detail) -> list[str]:
    d = revision4.definition('monitor-detail', kind)
    if d is None:
        return [f'no detail schema for {kind}']
    if detail is None:
        return []
    return schema.errors_for(d, detail)


def errors(connection, signed, peer_rev) -> list[str] | None:
    """None when the event's kind is not one of these accepted kinds (the
    caller's ordinary validation stands); otherwise the errors of the event
    checked as revision 3 apart from its kind, plus its detail."""
    try:
        alert = signed['alert_event']['alert']
        kind = alert['kind']
    except (KeyError, TypeError):
        return None
    if not isinstance(kind, str) or not accepted(connection, kind):
        return None
    stand_in = dict(alert, kind=_STAND_IN)
    stand_in.pop('detail', None)
    copy = dict(signed, alert_event=dict(signed['alert_event'], alert=stand_in))
    errs, _unknown, _rev = schema.errors_from_peer('signed-alert-event', copy, peer_rev)
    return errs + detail_errors(kind, alert.get('detail'))


def detail_lines(alert) -> list[str]:
    """Plain-text ticket lines for an accepted kind's detail (bounded)."""
    kind = alert.get('kind') if isinstance(alert, dict) else None
    detail = alert.get('detail') if isinstance(alert, dict) else None
    if kind not in KINDS or not isinstance(detail, dict) or detail_errors(kind, detail):
        return []
    out = ['', f'{KINDS[kind]["label"]} (from Rem0te):']
    for k, v in list(detail.items())[:8]:
        if isinstance(v, list):
            v = ', '.join(client.safe_text(x, 16) for x in v[:20])
        out.append(f'{client.safe_text(k, 40)}: {client.safe_text(v, 120)}')
    return out


def warranty_key(asset_pk, expires_on) -> str:
    """The dedupe key one warranty expiry ticket holds, whoever reports it."""
    return f'warranty:{asset_pk}:{expires_on}'
