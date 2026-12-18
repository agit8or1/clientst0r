"""Benchmark profiles and the disposable-database guard (roadmap 153.3).

Pure: no Django import, so the guard runs before anything touches a database
and the unit tests run anywhere (scripts/bench/test_bench_profiles.py).
"""
from __future__ import annotations

import json
import pathlib
import tempfile

PROD_DB = pathlib.Path('/home/administrator/db.sqlite3')
# Where a disposable benchmark database may live: /var/tmp (survives a reboot, for the large datasets) and this
# process's temporary directory (TMPDIR). An allow-list for the guard below, not a temporary file.
ALLOWED_ROOTS = (pathlib.Path('/var/tmp'), pathlib.Path(tempfile.gettempdir()))
MARKER_KIND = 'clientst0r-endpoint-bench-db'
CONFIRM_FLAG = '--disposable-db'

# customers / assets (endpoints) / technicians / tickets, as requested for Phase 153.
PROFILES = {
    'small': dict(customers=25, assets=500, technicians=5, tickets=10_000),
    'medium': dict(customers=100, assets=5_000, technicians=25, tickets=100_000),
    'large': dict(customers=500, assets=25_000, technicians=100, tickets=500_000),
    'enterprise': dict(customers=1_000, assets=100_000, technicians=250, tickets=1_000_000),
}


class Refused(SystemExit):
    """A guard refusal; a SystemExit so the command line exits non-zero."""


def seed_counts(profile):
    """The counts dict seed_scale.generate() takes, for a profile: the
    requested customers / assets / tickets, other records in proportion
    (4 contacts, 4 documents, 4 vault entries and 12 invoices per customer)."""
    p = PROFILES[profile]
    c = p['customers']
    return dict(customers=c, endpoints=p['assets'], tickets=p['tickets'], documents=4 * c + 10,
                credentials=4 * c, contacts=4 * c, invoices=12 * c)


def marker_path(db):
    db = pathlib.Path(db)
    return db.with_name(db.name + '.bench.json')


def check_bench_db(db, confirmed, allowed_roots=ALLOWED_ROOTS):
    """Return (resolved path, marker dict) of a database the benchmark may
    use, or raise Refused. Every condition is required:

    * the explicit confirmation flag (--disposable-db) was given;
    * it is not the production database and not named db.sqlite3;
    * it is an existing file under /var/tmp or a Claude scratchpad;
    * the marker <db>.bench.json written by endpoint_dataset.py exists and
      names this kind of database.
    """
    if not confirmed:
        raise Refused(f'Refusing: pass {CONFIRM_FLAG} to confirm the database is a disposable benchmark copy.')
    p = pathlib.Path(db).expanduser().resolve()
    if p == PROD_DB.resolve() or p.name == 'db.sqlite3':
        raise Refused(f'Refusing: {p} looks like an application database (db.sqlite3), not a benchmark copy.')
    if not any(r.resolve() in p.parents for r in allowed_roots):
        roots = ', '.join(str(r) for r in allowed_roots)
        raise Refused(f'Refusing: {p} is not under an allowed location ({roots}).')
    if not p.is_file():
        raise Refused(f'Refusing: {p} does not exist (make it with scripts/bench/endpoint_dataset.py).')
    m = marker_path(p)
    try:
        marker = json.loads(m.read_text(encoding='utf-8'))
    except FileNotFoundError:
        raise Refused(f'Refusing: {m} is missing; only databases made by endpoint_dataset.py are benchmarked.')
    except (OSError, ValueError) as exc:
        raise Refused(f'Refusing: {m} is unreadable ({exc}).')
    if not isinstance(marker, dict) or marker.get('kind') != MARKER_KIND or marker.get('profile') not in PROFILES:
        raise Refused(f'Refusing: {m} is not an endpoint benchmark marker.')
    return p, marker


def percentile(values, pct):
    """Nearest-rank percentile (pct in 0..100) of a non-empty list: the
    smallest value with at least pct % of the values at or below it. With
    fewer than 100 samples P99 is the maximum; that is stated, not hidden."""
    if not values:
        raise ValueError('no values')
    s = sorted(values)
    import math
    k = max(1, math.ceil(pct / 100 * len(s)))
    return s[k - 1]


def duplicate_queries(captured):
    """Number of executions beyond the first of an identical statement with
    identical parameters, and the top repeated statements. `captured` is a
    list of (sql, params) pairs (Django's captured SQL already has the
    parameters interpolated, so params may be None)."""
    counts = {}
    for sql, params in captured:
        key = (sql, repr(params))
        counts[key] = counts.get(key, 0) + 1
    dup = sum(n - 1 for n in counts.values() if n > 1)
    top = sorted(((n, k[0]) for k, n in counts.items() if n > 1), key=lambda x: (-x[0], x[1]))[:5]
    return dup, [{'count': n, 'sql': s[:300]} for n, s in top]
