"""External copy of the audit chain (roadmap 94.1).

The chain (audit.chain) makes a changed or removed row detectable, but it
lives in the same database as the rows: someone holding the database and the
key could rewrite history. This module sends every sealed entry, in chain
order, to a destination outside the server that Clientst0r can append to but
not delete from:

* **Syslog over TLS** (RFC 5424 messages, RFC 5425 octet-counted framing,
  facility "log audit") for rsyslog, syslog-ng, Graylog and most SIEM
  collectors;
* **HTTPS** — one POST of JSON lines per batch with a bearer token, or the
  Splunk HTTP Event Collector format.

Each message carries the entry's ``chain_seq``, ``chain_mac`` and key id, so
the copy shows a gap (a missing sequence number) and, with the chain key, every
MAC can be checked against it.

Fault isolation (CLAUDE.md): shipping runs only from the scheduler's
``audit_chain`` task (``tick()``), never during a page render; connections
have bounded timeouts; a failing destination backs off (2, 4, 8 … up to 60
minutes) and the rest still ship; a destination that falls behind is a system
warning. Pruning refuses to delete entries an enabled destination has not
accepted yet (audit.chain.prune_before).
"""
from __future__ import annotations

import json
import logging
import socket
import ssl
import time
from datetime import timedelta

from django.utils import timezone

logger = logging.getLogger('audit.shipping')

FORMAT = 'clientst0r-audit-v1'
BATCH = 200
CONNECT_TIMEOUT = 5
IO_TIMEOUT = 15
TICK_BUDGET_SECONDS = 30
BACKOFF_MAX = timedelta(minutes=60)
# A destination this far behind the oldest unshipped sealed entry is a
# system warning (the scheduler task runs every 5 minutes).
LAG_WARNING = timedelta(hours=1)
SYSLOG_PRI = 13 * 8 + 6          # facility 13 (log audit), severity 6 (informational)
APP_NAME = 'clientst0r'


class ShipError(Exception):
    pass


# ---------------------------------------------------------------------------
# Messages
# ---------------------------------------------------------------------------

def _install():
    try:
        from core.models import SystemSetting
        url = (SystemSetting.get_settings().site_url or '').strip()
        if url:
            from urllib.parse import urlsplit
            return urlsplit(url).hostname or url
    except Exception:
        pass
    return socket.gethostname()


def record(row, install=None):
    from .chain import _row_dict
    return {'format': FORMAT, 'install': install or _install(), **_row_dict(row)}


def _hostname_field(install):
    # RFC 5424 HOSTNAME: printable US-ASCII, no spaces, at most 255.
    h = ''.join(c for c in (install or '-') if 33 <= ord(c) <= 126)[:255]
    return h or '-'


def syslog_message(rec):
    """One RFC 5424 message: structured data carries the chain position, the
    MSG part is the full JSON record."""
    ts = rec.get('timestamp') or timezone.now().isoformat()
    sd = (f'[clientst0r@32473 seq="{int(rec["chain_seq"])}" mac="{rec["chain_mac"]}" '
          f'kid="{rec.get("chain_kid") or ""}"]')
    body = json.dumps(rec, default=str, sort_keys=True, separators=(',', ':'))
    line = (f'<{SYSLOG_PRI}>1 {ts} {_hostname_field(rec.get("install"))} {APP_NAME} - audit {sd} '
            f'﻿{body}').encode('utf-8')
    return str(len(line)).encode() + b' ' + line      # RFC 5425 octet counting


# ---------------------------------------------------------------------------
# Transports
# ---------------------------------------------------------------------------

def _ssl_context(target):
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    if (target.ca_pem or '').strip():
        try:
            ctx.load_verify_locations(cadata=target.ca_pem)
        except ssl.SSLError as e:
            raise ShipError(f'The CA certificate could not be read ({e.reason or e}).')
    return ctx


def _resolve(host, port):
    """The collector's address under the LAN policy: private addresses are
    fine (collectors usually live on the LAN); cloud metadata and other
    non-unicast addresses are refused."""
    from core.safe_http import UnsafeURLError, lan_controller_policy, resolve_public_addresses
    try:
        addrs = resolve_public_addresses(host, port, lan_controller_policy())
    except UnsafeURLError as e:
        raise ShipError(str(e))
    except OSError as e:
        raise ShipError(f'{host} could not be resolved ({e.__class__.__name__}).')
    if not addrs:
        raise ShipError(f'{host} could not be resolved.')
    return addrs[0]


def _open_syslog(target):
    ip = _resolve(target.host, target.port)
    ctx = _ssl_context(target)
    try:
        raw = socket.create_connection((ip, target.port), timeout=CONNECT_TIMEOUT)
    except OSError as e:
        raise ShipError(f'Could not connect to {target.host}:{target.port} ({e.__class__.__name__}).')
    try:
        raw.settimeout(IO_TIMEOUT)
        return ctx.wrap_socket(raw, server_hostname=target.host)
    except ssl.SSLCertVerificationError as e:
        raw.close()
        raise ShipError(f'The collector\'s certificate was not accepted ({e.verify_message or e}).')
    except (ssl.SSLError, OSError) as e:
        raw.close()
        raise ShipError(f'TLS with {target.host} failed ({e.__class__.__name__}).')


def send_syslog(target, records):
    sock = _open_syslog(target)
    try:
        for rec in records:
            sock.sendall(syslog_message(rec))
    except OSError as e:
        raise ShipError(f'Sending to {target.host} failed ({e.__class__.__name__}).')
    finally:
        try:
            sock.close()
        except OSError:
            pass


def _session():
    import requests
    from core.safe_http import guard_session, lan_controller_policy
    return guard_session(requests.Session(), lan_controller_policy())


def send_https(target, records):
    import requests
    from core.safe_http import UnsafeURLError, lan_controller_policy, validate_url
    try:
        validate_url(target.url, lan_controller_policy())
    except UnsafeURLError as e:
        raise ShipError(str(e))
    if not target.url.lower().startswith('https://'):
        raise ShipError('The endpoint must use https://.')
    if target.http_format == 'splunk_hec':
        body = '\n'.join(json.dumps({'event': r, 'sourcetype': FORMAT, 'source': APP_NAME,
                                     'host': r.get('install')}, default=str) for r in records)
        headers = {'Authorization': f'Splunk {target.token}', 'Content-Type': 'application/json'}
    else:
        body = '\n'.join(json.dumps(r, default=str, sort_keys=True) for r in records) + '\n'
        headers = {'Content-Type': 'application/x-ndjson'}
        if target.token:
            headers['Authorization'] = f'Bearer {target.token}'
    kwargs = {'data': body.encode('utf-8'), 'headers': headers, 'timeout': (CONNECT_TIMEOUT, IO_TIMEOUT),
              'allow_redirects': False}
    if (target.ca_pem or '').strip():
        import tempfile
        with tempfile.NamedTemporaryFile('w', suffix='.pem') as ca:
            # The extra CA plus the system store.
            import certifi
            with open(certifi.where(), encoding='utf-8') as system:
                ca.write(system.read() + '\n' + target.ca_pem)
            ca.flush()
            return _post(target, kwargs | {'verify': ca.name}, requests)
    return _post(target, kwargs, requests)


def _post(target, kwargs, requests):
    try:
        r = _session().post(target.url, **kwargs)
    except requests.exceptions.SSLError:
        raise ShipError('The endpoint\'s certificate was not accepted.')
    except requests.RequestException as e:
        raise ShipError(f'The endpoint could not be reached ({e.__class__.__name__}).')
    if not 200 <= r.status_code < 300:
        raise ShipError(f'The endpoint answered HTTP {r.status_code}.')


def send(target, records):
    if target.kind == target.SYSLOG:
        send_syslog(target, records)
    else:
        send_https(target, records)


# ---------------------------------------------------------------------------
# Shipping
# ---------------------------------------------------------------------------

def _backoff(failures):
    return min(timedelta(minutes=2 ** min(failures, 6)), BACKOFF_MAX)


def ship_target(target, deadline=None):
    """Send what ``target`` has not accepted yet, in batches, until it is
    caught up or ``deadline`` (time.monotonic()) passes. Returns the number
    of entries accepted. A failure is recorded and backs off; it is never
    raised to the caller."""
    from .models import AuditChainState, AuditLog, AuditShipTarget
    state = AuditChainState.get()
    install = _install()
    sent = 0
    now = timezone.now()
    AuditShipTarget.objects.filter(pk=target.pk).update(last_attempt_at=now)
    start = max(target.shipped_through_seq, 0)
    try:
        while start < state.head_seq and (deadline is None or time.monotonic() < deadline):
            rows = list(AuditLog.objects.filter(chain_seq__gt=start, chain_seq__lte=state.head_seq)
                        .order_by('chain_seq')[:BATCH])
            if not rows:
                break
            send(target, [record(r, install) for r in rows])
            start = rows[-1].chain_seq
            sent += len(rows)
            AuditShipTarget.objects.filter(pk=target.pk).update(
                shipped_through_seq=start, last_ok_at=timezone.now(), last_error='', failures=0,
                next_attempt_at=None)
        # No error: the destination is reachable and caught up (or the
        # deadline stopped a long backlog, which the next tick continues).
        AuditShipTarget.objects.filter(pk=target.pk).update(
            last_ok_at=timezone.now(), last_error='', failures=0, next_attempt_at=None)
    except ShipError as e:
        failures = target.failures + 1
        AuditShipTarget.objects.filter(pk=target.pk).update(
            last_error=str(e)[:500], failures=failures, next_attempt_at=timezone.now() + _backoff(failures))
        logger.warning('audit copy to %s failed: %s', target.name, e)
    except Exception as e:  # never let one destination stop the scheduler task
        failures = target.failures + 1
        AuditShipTarget.objects.filter(pk=target.pk).update(
            last_error=f'Unexpected error ({e.__class__.__name__}).', failures=failures,
            next_attempt_at=timezone.now() + _backoff(failures))
        logger.exception('audit copy to %s failed', target.name)
    return sent


def tick(budget=TICK_BUDGET_SECONDS):
    """Scheduler entry (after audit.chain.seal): ship to every enabled
    destination that is due. Returns {name: entries sent}."""
    from django.db.models import Q
    from .models import AuditShipTarget
    deadline = time.monotonic() + budget
    out = {}
    due = AuditShipTarget.objects.filter(enabled=True).filter(
        Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=timezone.now()))
    for target in due:
        if time.monotonic() >= deadline:
            break
        out[target.name] = ship_target(target, deadline)
    return out


def send_test(target):
    """A test message outside the chain (seq 0), for the Test button.
    Returns '' on success or the error text."""
    rec = {'format': FORMAT, 'install': _install(), 'chain_seq': 0, 'chain_mac': '', 'chain_kid': '',
           'timestamp': timezone.now().isoformat(), 'action': 'test',
           'description': 'Clientst0r audit copy test message (not part of the audit chain)'}
    try:
        send(target, [rec])
    except ShipError as e:
        return str(e)
    return ''


# ---------------------------------------------------------------------------
# Status
# ---------------------------------------------------------------------------

def lag(target, state=None):
    """(entries behind, age of the oldest entry not yet accepted or None)."""
    from .models import AuditChainState, AuditLog
    state = state or AuditChainState.get()
    behind = max(state.head_seq - target.shipped_through_seq, 0)
    if not behind:
        return 0, None
    oldest = (AuditLog.objects.filter(chain_seq__gt=target.shipped_through_seq)
              .order_by('chain_seq').values_list('timestamp', flat=True).first())
    return behind, (timezone.now() - oldest) if oldest else None


def min_shipped_seq():
    """The lowest sequence number every enabled destination has accepted
    (None when none is enabled). Pruning stops there."""
    from .models import AuditShipTarget
    seqs = list(AuditShipTarget.objects.filter(enabled=True).values_list('shipped_through_seq', flat=True))
    return min(seqs) if seqs else None


def system_warnings():
    from .models import AuditChainState, AuditShipTarget
    out = []
    state = AuditChainState.get()
    for t in AuditShipTarget.objects.filter(enabled=True):
        behind, age = lag(t, state)
        if behind and age is not None and age >= LAG_WARNING:
            from django.urls import reverse
            hours = int(age.total_seconds() // 3600)
            out.append({
                'id': f'audit_ship_lag:{t.pk}:{timezone.now():%Y%m%d}',
                'severity': 'high',
                'category': 'audit_chain',
                'title': f'Audit log copy "{t.name}" is {behind} entries behind',
                'detail': (f'The oldest entry not yet copied to {t.destination} is about {hours} hour(s) old.'
                           + (f' Last error: {t.last_error}' if t.last_error else '')
                           + ' Entries are kept until the copy catches up.')[:300],
                'action_url': reverse('audit:external_copy'),
                'action_label': 'Open external copy',
                'source_date': t.last_ok_at or t.created_at,
            })
    return out
