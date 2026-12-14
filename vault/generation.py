"""
Cross-worker generations for the vault (roadmap 151.2, WP-03).

Modelled on accounts.authz_cache (AuthzGeneration): the state lives in the
database, so a change made by one gunicorn worker is seen by every other
worker on its next request, with no cache to expire and across restarts.

  policy generation    vault.VaultPolicyGeneration (one row). Bumped by every
                       change to lockdowns, suspensions and security settings
                       (signals in vault.models_security) and by whoever
                       changes policy rows later (classification, hardware-key
                       rules, detection settings). vault.policy_state keys its
                       per-process snapshot on it.
  session generation   vault.VaultSessionGeneration (install / customer /
                       user counters). A vault unlock or fresh-auth records
                       session_generation(user, org); the stamp is valid only
                       while the value is unchanged.

Bumps run inside the caller's transaction (a change that rolls back takes its
bump with it). Reads are one indexed SELECT without a lock. A read that fails
raises PolicyStateUnavailable: callers deciding on a disclosure must fail
closed (deny with `policy_unavailable`).
"""
from __future__ import annotations

from django.db import DEFAULT_DB_ALIAS, IntegrityError, connections, transaction
from django.db.models import F, Q, Sum

_UNSET = object()


class PolicyStateUnavailable(Exception):
    """The vault security state could not be read. Fail closed."""


def _alias(using):
    return using or DEFAULT_DB_ALIAS


# --- policy generation -------------------------------------------------------------

def mark_state_written(using=None) -> None:
    """Note that the open transaction changed vault security state. A
    snapshot or generation read while it is open may hold rows (or a
    generation number) that never commit, so neither is cached
    (vault.policy_state.snapshot, current_generation).

    The mark lives on the connection, not on the transaction block objects:
    Django reuses one Atomic object for every call of an @transaction.atomic
    function (and across threads), so a mark or identity check on the block
    could outlive the transaction it was made in (151.13 fix). Each mark
    records the savepoint ids open when it was made (unique per connection,
    never reused). It applies while the open savepoints are a prefix of the
    marked ones or extend them (released savepoints merge into their parent,
    so the mark stays); a different savepoint at a marked depth means the
    marked one was rolled back. Marks are dropped after commit and whenever
    the connection is seen outside a transaction. A mark made in an outer
    transaction that rolled back stays until then: never caching is the
    safe side."""
    alias = _alias(using)
    connection = connections[alias]
    if not connection.in_atomic_block:
        return  # autocommit: the write is committed already
    marks = getattr(connection, '_vault_state_marks', None)
    if marks is None:
        marks = connection._vault_state_marks = []
    marks.append(tuple(connection.savepoint_ids))
    try:
        transaction.on_commit(lambda: _clear_state_written(connection), using=alias)
    except Exception:  # pragma: no cover - the mark stays (conservative)
        pass


def _clear_state_written(connection):
    if not connection.in_atomic_block:
        connection._vault_state_marks = []


def _mark_applies(marked, current) -> bool:
    n = min(len(marked), len(current))
    return tuple(marked[:n]) == tuple(current[:n])


def state_written_in_open_transaction(using=None) -> bool:
    connection = connections[_alias(using)]
    marks = getattr(connection, '_vault_state_marks', None)
    if not marks:
        return False
    if not connection.in_atomic_block:
        # The transaction ended (committed or rolled back) since the mark.
        connection._vault_state_marks = []
        return False
    current = tuple(connection.savepoint_ids)
    live = [m for m in marks if _mark_applies(m, current)]
    connection._vault_state_marks = live
    return bool(live)


def bump_policy_generation(using=None) -> None:
    """Advance the policy generation by one (inside the caller's transaction).

    Errors propagate: a lockdown that cannot bump the generation must not be
    reported as active, so the caller's transaction fails with it."""
    from .models_security import VaultPolicyGeneration
    alias = _alias(using)
    manager = VaultPolicyGeneration.objects.db_manager(alias)
    mark_state_written(alias)
    with transaction.atomic(using=alias):
        if manager.filter(pk=1).update(value=F('value') + 1):
            return
        try:
            with transaction.atomic(using=alias):
                manager.create(pk=1, value=1)
                return
        except IntegrityError:
            pass
        manager.filter(pk=1).update(value=F('value') + 1)


_POLICY_SQL = 'SELECT value FROM vault_policy_generation WHERE id = 1'
_table_seen = set()  # aliases where a read has worked in this process


def read_policy_generation(using=None) -> int:
    """The current policy generation, read from the database now (one
    primary-key SELECT, no lock, no cache). 0 before the first bump.
    Raises PolicyStateUnavailable when it cannot be read."""
    alias = _alias(using)
    try:
        connection = connections[alias]
        if connection.in_atomic_block and alias not in _table_seen:
            # A failed read (the table missing before migrate) must not
            # poison the caller's transaction. Once a read has worked in this
            # process the table is there and the savepoint pair is skipped
            # (as accounts.authz_cache.shared_generation does).
            with transaction.atomic(using=alias):
                with connection.cursor() as cursor:
                    cursor.execute(_POLICY_SQL)
                    row = cursor.fetchone()
        else:
            with connection.cursor() as cursor:
                cursor.execute(_POLICY_SQL)
                row = cursor.fetchone()
    except Exception as exc:  # table missing, database down: fail closed
        raise PolicyStateUnavailable(str(exc.__class__.__name__)) from exc
    _table_seen.add(alias)
    return int(row[0]) if row else 0


def current_generation(request=None, *, fresh=False, using=None) -> int:
    """The policy generation. With `request`, read once per request and
    memoized on it (pass fresh=True to re-read, e.g. inside the disclosure
    transaction)."""
    if request is not None and not fresh:
        value = getattr(request, '_vault_policy_generation', _UNSET)
        if value is not _UNSET:
            return value
    value = read_policy_generation(using=using)
    if request is not None and not state_written_in_open_transaction(using):
        # Not memoised while this transaction changed vault state: the value
        # may roll back and be reused by a different committed change.
        try:
            request._vault_policy_generation = value
        except Exception:  # pragma: no cover - read-only request object
            pass
    return value


# --- session generation ------------------------------------------------------------

def bump_session_generation(scope='install', scope_id=0, using=None) -> None:
    """End every vault unlock / fresh-auth stamp in scope ('install',
    'organization' with a customer id, 'user' with a user id)."""
    from .models_security import VaultSessionGeneration
    if scope not in dict(VaultSessionGeneration.SCOPE_CHOICES):
        raise ValueError(f'unknown session generation scope {scope!r}')
    scope_id = 0 if scope == VaultSessionGeneration.SCOPE_INSTALL else int(getattr(scope_id, 'pk', scope_id))
    alias = _alias(using)
    manager = VaultSessionGeneration.objects.db_manager(alias)
    with transaction.atomic(using=alias):
        qs = manager.filter(scope=scope, scope_id=scope_id)
        if qs.update(value=F('value') + 1):
            return
        try:
            with transaction.atomic(using=alias):
                manager.create(scope=scope, scope_id=scope_id, value=1)
                return
        except IntegrityError:
            pass
        qs.update(value=F('value') + 1)


def session_generation(user=None, organization=None, using=None) -> int:
    """Sum of the install, user and customer session counters (one SELECT).
    Each counter only increases, so the sum changes whenever any of them is
    bumped. Raises PolicyStateUnavailable when it cannot be read."""
    from .models_security import VaultSessionGeneration as SG
    cond = Q(scope=SG.SCOPE_INSTALL, scope_id=0)
    user_id = getattr(user, 'pk', user)
    if user_id:
        cond |= Q(scope=SG.SCOPE_USER, scope_id=int(user_id))
    org_id = getattr(organization, 'pk', organization)
    if org_id:
        cond |= Q(scope=SG.SCOPE_ORGANIZATION, scope_id=int(org_id))
    alias = _alias(using)
    try:
        if connections[alias].in_atomic_block:
            with transaction.atomic(using=alias):
                total = SG.objects.using(alias).filter(cond).aggregate(total=Sum('value'))['total']
        else:
            total = SG.objects.using(alias).filter(cond).aggregate(total=Sum('value'))['total']
    except Exception as exc:
        raise PolicyStateUnavailable(str(exc.__class__.__name__)) from exc
    return int(total or 0)


def session_stamp_valid(stamp, user=None, organization=None, using=None) -> bool:
    """True while `stamp` (an earlier session_generation()) is still
    current. A missing stamp or an unreadable state is never valid."""
    if stamp is None:
        return False
    try:
        return int(stamp) == session_generation(user, organization, using=using)
    except (PolicyStateUnavailable, TypeError, ValueError):
        return False
