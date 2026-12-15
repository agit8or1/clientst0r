"""Tamper evidence for the audit log (security review SR-07).

Rows are written as before and sealed shortly after (scheduler task
``audit_chain``, or ``manage.py audit_chain seal``): in id order, each row
gets the next sequence number and

    chain_mac = HMAC-SHA256(key, previous chain_mac + canonical(row))

The key is derived from APP_MASTER_KEY (falling back to SECRET_KEY on
installs without one), which lives in the environment, not the database. So
someone with database access alone can change or remove rows, but cannot
produce MACs that verify:

- a changed row no longer matches its MAC;
- a removed row leaves a gap in the sequence;
- removed rows at the end no longer reach the recorded head;
- a row slipped in among sealed history is reported as unsealed.

The head (sequence and MAC) is also written to the application log on every
seal, so a copy exists outside the database for installs that ship logs.

Retention (``prune_before``) removes only sealed rows from the start of the
chain, after writing them to a compressed archive; the chain then starts from
the last removed row's MAC, so verification still covers what remains. The
retention policies (audit.retention, 151.8) set how long each class of entry
is kept at least; the first entry still inside its period stops a clean-up.

Keys (151.8): when the vault root key file holds an audit key, new rows are
sealed with a key derived from it (chain_kid "root:a1"), separate from every
encryption key; rows sealed earlier keep the APP_MASTER_KEY-derived kid and
still verify. Once the chain uses a root-file key it never falls back.

What it does not do on its own: stop someone holding both the database and
the key from rewriting history. The external copy (audit.shipping, 94.1)
covers that: every sealed entry is also sent to a syslog collector or HTTPS
endpoint outside the server, and pruning waits until every enabled copy has
accepted what it would delete.
"""
from __future__ import annotations

import gzip
import hashlib
import hmac
import json
import logging
import os
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.utils import timezone

logger = logging.getLogger('audit.chain')

SEAL_BATCH = 2000
VERIFY_EVERY = timedelta(hours=24)
_LABEL = b'clientst0r audit chain v1'


# ---------------------------------------------------------------------------
# Keys
# ---------------------------------------------------------------------------

def _derive(secret):
    if not secret:
        return None
    if isinstance(secret, str):
        secret = secret.encode()
    return hmac.new(secret, _LABEL, hashlib.sha256).digest()


def _kid(key):
    return hashlib.sha256(b'kid:' + key).hexdigest()[:16]


# Rows sealed with an audit key from the vault root key file (151.8, WP-11)
# carry chain_kid "root:<kid>" (e.g. "root:a1"); rows sealed before carry the
# 16-hex kid of the APP_MASTER_KEY-derived key and stay verifiable with it.
ROOT_KID_PREFIX = 'root:'
_ROOT_LABEL = b'clientst0r audit chain v2 root-file'


class AuditKeyUnavailable(Exception):
    """The audit chain key that must be used cannot be loaded. Sealing stops
    (fail closed) instead of falling back to a weaker key; the message names
    the problem, never key material."""


def _derive_root(raw):
    return hmac.new(raw, _ROOT_LABEL, hashlib.sha256).digest()


def _legacy_key():
    key = _derive(getattr(settings, 'APP_MASTER_KEY', '') or settings.SECRET_KEY)
    return _kid(key), key


def _root_file():
    """The parsed vault root key file, or None in legacy mode (no file).
    Raises vault.keystore.KeystoreError when a file exists but is unusable."""
    from vault import keystore
    try:
        return keystore.load()
    except keystore.RootKeyMissing:
        return None


def root_key_in_use():
    """True once any entry was sealed with a root-file audit key."""
    from .models import AuditChainState
    state = AuditChainState.objects.filter(pk=1).only('root_key_required').first()
    return bool(state and state.root_key_required)


def current_key():
    """(chain_kid, key) for new seals: the newest active audit key of the
    vault root key file when it has one, else the APP_MASTER_KEY-derived key.

    Fails closed (AuditKeyUnavailable) when a root key file exists but cannot
    be used, or when the chain already uses a root-file key and the file (or
    its audit key) is gone: never a silent fall back to the weaker key."""
    from vault import keystore
    try:
        f = _root_file()
        active = [e for e in f.audit_keys if e['status'] == 'active'] if f is not None else []
    except keystore.KeystoreError as e:
        raise AuditKeyUnavailable(f'the audit chain key cannot be loaded: {e}') from None
    if active:
        return ROOT_KID_PREFIX + active[-1]['kid'], _derive_root(active[-1]['key'])
    if root_key_in_use():
        raise AuditKeyUnavailable('the audit chain is sealed with an audit key from the vault root key file, '
                                  'which is no longer available' + ('' if f is None else ' in that file'))
    return _legacy_key()


def _keys(problems_out=None):
    """Every key a sealed row may have used: the root-file audit keys (any
    status), then the APP_MASTER_KEY-derived current and previous keys. A root
    key file that cannot be loaded is reported through ``problems_out``."""
    out = {}
    from vault import keystore
    try:
        f = _root_file()
        for e in (f.audit_keys if f is not None else []):
            out[ROOT_KID_PREFIX + e['kid']] = _derive_root(e['key'])
    except keystore.KeystoreError as e:
        if problems_out is not None:
            problems_out.append(str(e))
    for secret in (getattr(settings, 'APP_MASTER_KEY', ''), getattr(settings, 'APP_MASTER_KEY_PREVIOUS', ''),
                   settings.SECRET_KEY):
        key = _derive(secret)
        if key:
            out.setdefault(_kid(key), key)
    return out


def key_source(kid):
    """Human label for a chain_kid (never key material)."""
    if not kid:
        return 'not sealed yet'
    if kid.startswith(ROOT_KID_PREFIX):
        return f'vault root key file, audit key {kid[len(ROOT_KID_PREFIX):]}'
    return 'install key (APP_MASTER_KEY)'


# ---------------------------------------------------------------------------
# Canonical form
# ---------------------------------------------------------------------------

def canonical(row):
    """The bytes a row's MAC covers: every recorded field, in a fixed order."""
    ts = row.timestamp
    data = [
        row.pk, row.chain_seq, row.user_id, row.username, row.action, row.object_type, row.object_id,
        row.object_repr, row.description, row.organization_id, row.ip_address, row.user_agent, row.path,
        ts.isoformat(timespec='microseconds') if ts else None, row.extra_data, bool(row.success),
    ]
    return json.dumps(data, sort_keys=True, separators=(',', ':'), default=str).encode()


def _mac(key, prev_mac, row):
    return hmac.new(key, prev_mac.encode() + b'\n' + canonical(row), hashlib.sha256).hexdigest()


# ---------------------------------------------------------------------------
# Seal
# ---------------------------------------------------------------------------

def seal(batch=SEAL_BATCH):
    """Seal unsealed rows in id order. Returns how many were sealed.

    Safe to run from several processes: the state row is advanced with a
    compare-and-set on head_seq, so a second sealer that read the same head
    rolls back instead of forking the chain. Raises AuditKeyUnavailable (and
    seals nothing) when the key it must use cannot be loaded."""
    from .models import AuditChainState, AuditLog
    kid, key = current_key()
    total = 0
    while True:
        with transaction.atomic():
            state = AuditChainState.get()
            rows = list(AuditLog.objects.filter(chain_seq__isnull=True).order_by('pk')[:batch])
            if not rows:
                break
            # head_mac is the last sealed row's MAC; after a clean-up that
            # removed everything it equals base_mac, and both start empty.
            seq, prev = state.head_seq, state.head_mac
            for row in rows:
                seq += 1
                row.chain_seq = seq
                row.chain_kid = kid
                row.chain_mac = _mac(key, prev, row)
                prev = row.chain_mac
            AuditLog.objects.bulk_update(rows, ['chain_seq', 'chain_mac', 'chain_kid'])
            now = timezone.now()
            extra = {'root_key_required': True} if kid.startswith(ROOT_KID_PREFIX) else {}
            moved = AuditChainState.objects.filter(pk=state.pk, head_seq=state.head_seq).update(
                head_seq=seq, head_mac=prev, sealed_at=now, **extra)
            if not moved:
                transaction.set_rollback(True)
                logger.warning('audit chain: another sealer advanced the head; stopping this run')
                break
        total += len(rows)
        logger.info('audit chain head seq=%s mac=%s', seq, prev)
        if len(rows) < batch:
            break
    return total


# ---------------------------------------------------------------------------
# Verify
# ---------------------------------------------------------------------------

def verify(record=True, max_problems=20):
    """Walk the chain from its base to its head. Returns (ok, problems).

    Records the result on AuditChainState: when, ok, the problems, the first
    broken sequence number (``first_broken_seq``) and a summary (entries
    checked, per key). An entry whose key cannot be loaded fails the check:
    what cannot be verified is never reported as verified."""
    import time
    from .models import AuditChainState, AuditLog
    started = time.monotonic()
    state = AuditChainState.get()
    key_problems = []
    keys = _keys(key_problems)
    problems = []
    first_broken = None
    per_kid = {}
    checked = 0

    def broken(seq, text):
        nonlocal first_broken
        problems.append(text)
        if seq is not None and (first_broken is None or seq < first_broken):
            first_broken = seq

    expected, prev = state.base_seq, state.base_mac
    last_mac = prev
    qs = (AuditLog.objects.filter(chain_seq__isnull=False).order_by('chain_seq')
          .only('id', 'chain_seq', 'chain_mac', 'chain_kid', 'user_id', 'username', 'action', 'object_type',
                'object_id', 'object_repr', 'description', 'organization_id', 'ip_address', 'user_agent',
                'path', 'timestamp', 'extra_data', 'success'))
    max_pk = 0
    for row in qs.iterator(chunk_size=2000):
        if len(problems) >= max_problems:
            break
        max_pk = max(max_pk, row.pk)
        checked += 1
        per_kid[row.chain_kid or ''] = per_kid.get(row.chain_kid or '', 0) + 1
        if row.chain_seq <= state.base_seq:
            broken(row.chain_seq, f'entry #{row.chain_seq} is older than the start of the chain')
            continue
        if row.chain_seq != expected + 1:
            broken(expected + 1, f'entries #{expected + 1}–#{row.chain_seq - 1} are missing')
        key = keys.get(row.chain_kid)
        if key is None:
            if (row.chain_kid or '').startswith(ROOT_KID_PREFIX):
                why = '; '.join(key_problems) or 'it is not in the vault root key file'
                broken(row.chain_seq, f'entry #{row.chain_seq} was sealed with {key_source(row.chain_kid)}, '
                                      f'which cannot be loaded ({why[:300]})')
            else:
                broken(row.chain_seq, f'entry #{row.chain_seq} was sealed with an unknown key '
                                      f'({row.chain_kid or "none"})')
        elif not hmac.compare_digest(_mac(key, prev, row), row.chain_mac):
            broken(row.chain_seq, f'entry #{row.chain_seq} (id {row.pk}) does not match its seal: changed, '
                                  'or the entry before it was removed')
        expected, prev, last_mac = row.chain_seq, row.chain_mac, row.chain_mac
    if len(problems) < max_problems:
        if expected != state.head_seq or (state.head_seq and last_mac != state.head_mac):
            broken(expected + 1, f'the chain ends at #{expected} but the recorded head is #{state.head_seq}: '
                                 'the newest sealed entries were removed or changed')
        inserted = AuditLog.objects.filter(chain_seq__isnull=True, pk__lt=max_pk)
        count = inserted.count()
        if count:
            first_pk = inserted.order_by('pk').values_list('pk', flat=True).first()
            after = (AuditLog.objects.filter(chain_seq__isnull=False, pk__gt=first_pk).order_by('pk')
                     .values_list('chain_seq', flat=True).first())
            broken(after, f'{count} unsealed entr{"y sits" if count == 1 else "ies sit"} among sealed '
                          'history (added after the fact)')
    ok = not problems
    if record:
        summary = {'checked': checked, 'kids': per_kid, 'base_seq': state.base_seq, 'head_seq': state.head_seq,
                   'seconds': round(time.monotonic() - started, 3)}
        AuditChainState.objects.filter(pk=state.pk).update(
            verified_at=timezone.now(), verify_ok=ok, verify_detail='\n'.join(problems)[:5000],
            first_broken_seq=first_broken, verify_summary=summary)
    if not ok:
        logger.error('audit chain verification failed: %s', '; '.join(problems[:5]))
    return ok, problems


def tick():
    """Scheduler entry: seal, copy to the external destinations, and
    verify once a day."""
    from .models import AuditChainState
    try:
        sealed = seal()
    except AuditKeyUnavailable as e:
        # Nothing is sealed with a weaker key; the copy and the daily check
        # still run on what is sealed, and a system warning names the problem.
        logger.error('audit chain: sealing stopped: %s', e)
        sealed = 0
    try:
        from . import shipping
        shipping.tick()
    except Exception:  # the copy never stops sealing or verification
        logger.exception('audit copy failed')
    state = AuditChainState.get()
    verified = None
    if state.verified_at is None or timezone.now() - state.verified_at >= VERIFY_EVERY:
        verified, _ = verify()
    return sealed, verified


# ---------------------------------------------------------------------------
# External checkpoints (security audit 2026-12-15, item 7)
# ---------------------------------------------------------------------------

CHECKPOINT_FORMAT = 'cs0r-audit-checkpoint-v1'


def checkpoint():
    """The chain head as a small JSON-able record an administrator keeps
    outside the server (printed copy, another host, a ticket). It holds no
    secret and no key: the sequence number and the seal (an HMAC output) of
    the newest sealed entry, and where the chain starts.

    Later, ``verify_checkpoint`` checks that the live chain still contains
    that entry with that seal. Anyone who rewrites history from before the
    checkpoint - even holding the audit key, which lets them produce seals
    that verify on the server - changes that seal, so the kept copy exposes
    it. Entries written after the newest checkpoint have only the server's
    own verification and the external copy (audit.shipping) behind them."""
    from .models import AuditChainState
    seal()
    state = AuditChainState.get()
    kid = ''
    if state.head_seq:
        from .models import AuditLog
        kid = (AuditLog.objects.filter(chain_seq=state.head_seq).values_list('chain_kid', flat=True).first()
               or '')
    return {
        'format': CHECKPOINT_FORMAT, 'seq': state.head_seq, 'mac': state.head_mac, 'kid': kid,
        'base_seq': state.base_seq, 'base_mac': state.base_mac,
        'sealed_at': state.sealed_at.isoformat() if state.sealed_at else None,
        'created_at': timezone.now().isoformat(),
    }


def verify_checkpoint(cp):
    """(ok, problems) for a checkpoint taken earlier. Fails when the entry it
    names is gone, carries another seal, or the chain no longer reaches it.
    An entry removed by a recorded retention clean-up is checked against the
    chain's start instead; one removed further back cannot be checked and is
    reported as such (never as verified)."""
    from .models import AuditChainState, AuditLog
    problems = []
    if not isinstance(cp, dict) or cp.get('format') != CHECKPOINT_FORMAT:
        return False, ['not an audit checkpoint']
    try:
        seq = int(cp.get('seq'))
    except (TypeError, ValueError):
        return False, ['the checkpoint has no sequence number']
    mac = str(cp.get('mac') or '')
    if seq == 0:
        return True, []
    state = AuditChainState.get()
    if state.head_seq < seq:
        problems.append(f'the chain ends at #{state.head_seq}, before checkpoint #{seq}: newer entries were '
                        'removed or the database was rolled back')
    elif seq < state.base_seq:
        problems.append(f'entry #{seq} was removed by a retention clean-up (the chain now starts at '
                        f'#{state.base_seq}); check it against the archive written by that clean-up')
    elif seq == state.base_seq:
        if not hmac.compare_digest(state.base_mac, mac):
            problems.append(f'the chain start #{seq} does not carry the checkpoint seal: history was rewritten')
    else:
        row_mac = AuditLog.objects.filter(chain_seq=seq).values_list('chain_mac', flat=True).first()
        if row_mac is None:
            problems.append(f'entry #{seq} named by the checkpoint is missing')
        elif not hmac.compare_digest(row_mac, mac):
            problems.append(f'entry #{seq} carries another seal than the checkpoint: history up to it was '
                            'rewritten')
    if problems:
        logger.error('audit checkpoint verification failed: %s', '; '.join(problems))
    return not problems, problems


# ---------------------------------------------------------------------------
# Export and retention
# ---------------------------------------------------------------------------

def _row_dict(row):
    return {
        'id': row.pk, 'chain_seq': row.chain_seq, 'chain_mac': row.chain_mac, 'chain_kid': row.chain_kid,
        'timestamp': row.timestamp.isoformat() if row.timestamp else None,
        'user_id': row.user_id, 'username': row.username, 'action': row.action,
        'object_type': row.object_type, 'object_id': row.object_id, 'object_repr': row.object_repr,
        'description': row.description, 'organization_id': row.organization_id,
        'ip_address': row.ip_address, 'user_agent': row.user_agent, 'path': row.path,
        'extra_data': row.extra_data, 'success': row.success,
    }


def export(queryset, path):
    """Write rows as gzip'd JSON lines (owner-only file). Returns the count."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    n = 0
    with os.fdopen(fd, 'wb') as raw, gzip.GzipFile(fileobj=raw, mode='wb') as gz:
        for row in queryset.order_by('chain_seq', 'pk').iterator(chunk_size=2000):
            gz.write(json.dumps(_row_dict(row), default=str).encode() + b'\n')
            n += 1
        gz.flush()
        raw.flush()
        os.fsync(raw.fileno())
    return n


def archive_dir():
    from core.upgrade import journal
    return Path(journal.backup_root()) / 'audit-archive'


class PruneRefused(Exception):
    pass


def prune_before(cutoff):
    """Archive, then delete, sealed entries older than ``cutoff`` from the
    start of the chain. Returns ``(deleted, archive_path or None)``.

    Only a contiguous run from the chain's base is removed, so the chain
    stays verifiable from its new base. Refuses when the chain does not
    verify: a clean-up must not erase the evidence of tampering."""
    from .models import AuditChainState, AuditLog
    try:
        seal()
    except AuditKeyUnavailable as e:
        raise PruneRefused(f'Nothing was deleted: new entries cannot be sealed ({e}).') from None
    ok, problems = verify()
    if not ok:
        raise PruneRefused('The audit log does not verify, so nothing was deleted: ' + problems[0])
    state = AuditChainState.get()
    first_kept = (AuditLog.objects.filter(chain_seq__isnull=False, timestamp__gte=cutoff)
                  .order_by('chain_seq').values_list('chain_seq', flat=True).first())
    last_removed = (first_kept - 1) if first_kept is not None else state.head_seq
    # Not past the first entry its retention policy still keeps (151.8): the
    # chain is removed oldest-first, so that entry stops the clean-up.
    from . import retention
    try:
        protected = retention.first_protected_seq(state.base_seq)
    except Exception as e:  # noqa: BLE001 - a policy that cannot be read deletes nothing
        logger.error('audit prune: retention policies could not be read (%s)', type(e).__name__)
        raise PruneRefused('Nothing was deleted: the audit retention policies could not be read.') from None
    if protected is not None and protected - 1 < last_removed:
        last_removed = protected - 1
    # Not before every enabled external copy has these entries (94.1).
    from .shipping import min_shipped_seq
    shipped = min_shipped_seq()
    if shipped is not None and shipped < last_removed:
        if shipped <= state.base_seq:
            raise PruneRefused('Nothing was deleted: these entries have not been copied to every enabled '
                               'external destination yet (Audit log → External copy).')
        last_removed = shipped
    if last_removed <= state.base_seq:
        return 0, None
    doomed = AuditLog.objects.filter(chain_seq__gt=state.base_seq, chain_seq__lte=last_removed)
    stamp = timezone.now().strftime('%Y%m%dT%H%M%S')
    path = archive_dir() / f'audit-{state.base_seq + 1}-{last_removed}-{stamp}.jsonl.gz'
    written = export(doomed, path)
    boundary = AuditLog.objects.filter(chain_seq=last_removed).values_list('chain_mac', flat=True).first()
    from .guard import AuditUnavailable
    try:
        deleted = _delete_and_record(doomed, state, last_removed, boundary, path, cutoff)
    except AuditUnavailable:
        raise PruneRefused('Nothing was deleted: the clean-up could not be recorded in the audit log.')
    logger.info('audit chain pruned #%s-#%s (%s rows, archive %s)', state.base_seq + 1, last_removed,
                deleted, path)
    if written != deleted:
        logger.error('audit prune: archived %s rows but deleted %s', written, deleted)
    return deleted, path


def _delete_and_record(doomed, state, last_removed, boundary, path, cutoff):
    from .models import AuditChainState
    with transaction.atomic():
        deleted = doomed.delete()[0]
        AuditChainState.objects.filter(pk=state.pk).update(base_seq=last_removed, base_mac=boundary or '')
        # The deletion and its record commit together (117.11): when the
        # record cannot be written, nothing is deleted.
        from .guard import require_audit
        require_audit('audit_log_prune', user=None, action='delete', object_type='audit_log',
                      description=f'Audit entries #{state.base_seq + 1}-#{last_removed} deleted '
                                  f'(retention clean-up; archived to {path.name})',
                      extra_data={'event': 'audit_chain_prune', 'first_seq': state.base_seq + 1,
                                  'last_seq': last_removed, 'deleted': deleted, 'archive': path.name,
                                  'cutoff': cutoff.isoformat()})
    return deleted


# ---------------------------------------------------------------------------
# Warnings (151.8)
# ---------------------------------------------------------------------------

VERIFY_STALE = timedelta(hours=48)


def system_warnings():
    """Entries for core.system_warnings: the chain cannot be sealed with the
    key it must use, or it has not been verified for two days (a check that
    did not run is not a check that passed). The failed-check warning itself
    is core.system_warnings._warnings_from_audit_chain."""
    from .models import AuditChainState
    out = []
    now = timezone.now()
    try:
        current_key()
    except AuditKeyUnavailable as e:
        out.append({
            'id': 'audit_chain_key_unavailable', 'severity': 'critical', 'category': 'audit_chain',
            'title': 'New audit log entries cannot be sealed',
            'detail': (str(e)[:240] + '. Entries are still written but not sealed into the tamper-evident chain '
                       'until the key is available again (python manage.py vault_keys status).'),
            'action_url': '', 'action_label': '', 'source_date': now,
        })
    state = AuditChainState.objects.filter(pk=1).first()
    if state and state.head_seq and (state.verified_at is None or now - state.verified_at >= VERIFY_STALE):
        out.append({
            'id': f'audit_chain_unverified:{now:%Y%m%d}', 'severity': 'high', 'category': 'audit_chain',
            'title': 'The audit log has not been checked for tampering recently',
            'detail': ('Last check: ' + (f'{state.verified_at:%Y-%m-%d %H:%M} UTC' if state.verified_at else 'never')
                       + '. The scheduler task "Audit Log Seal and Tamper Check" verifies it daily; check that it '
                         'runs, or run python manage.py audit_chain verify.'),
            'action_url': _integrity_url(), 'action_label': 'Audit integrity', 'source_date': now,
        })
    return out


def _integrity_url():
    try:
        from django.urls import reverse
        return reverse('audit:integrity')
    except Exception:  # noqa: BLE001
        return ''
