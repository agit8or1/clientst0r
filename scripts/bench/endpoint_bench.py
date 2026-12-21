"""Endpoint benchmark on a disposable synthetic database (roadmap 153.3).

    nice -n 10 /home/administrator/venv/bin/python scripts/bench/endpoint_bench.py \\
        /var/tmp/clientst0r-opt-bench/small/bench.sqlite3 --disposable-db --runs 20 \\
        --json /var/tmp/clientst0r-opt-bench/small/bench.json

Refuses to run unless bench_profiles.check_bench_db accepts the database: the
--disposable-db flag, a file under /var/tmp or the temporary directory (TMPDIR) that is not
db.sqlite3 / the production database, with the <db>.bench.json marker that
scripts/bench/endpoint_dataset.py writes. Then dashboard_bench.setup() checks
it again and requires the synthetic MSP. Outbound connections are refused for
the whole run (a render that would call a provider fails loudly).

Per endpoint, in process (Django test client, scripts/demo/demo_settings.py,
cached template loader as in production):

* cold: caches cleared and connections closed, then the first request (time,
  queries);
* warm: --runs further requests: median, P95 and P99 (nearest rank; with fewer
  than 100 runs P99 is the slowest run), min and max wall time; SQL query count
  and SQL time (perf_counter around every execute(), median of the runs; SQLite work done
  while rows are fetched is not included, see docs/optimization/RESULTS.md);
  duplicate queries (identical SQL with identical parameters executed again in
  the same request) and the three slowest statements (SQL with placeholders),
  from the last warm run;
* one further request under tracemalloc for the peak Python allocation;
* payload bytes of the last response.

Not measured: the middleware demo_settings removes (2FA enforcement, the
lockout backend, the IP firewall), network, TLS, gunicorn and static files.
DRF throttles are switched off for the run so repeated requests are not
answered 429; nothing else is changed. Read-only apart from session and
mobile-token rows and whatever a GET view records (for example last-seen
timestamps).
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import platform
import resource
import statistics
import subprocess
import sys
import time
import tracemalloc

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'scripts' / 'bench')]

import bench_profiles  # noqa: E402  (pure)

VIEWERS = {
    'anon': None,
    'super': ('scale.super', None),             # superuser, Global View
    'super_org': ('scale.super', 'first'),      # superuser with the first customer selected
    'l1': ('scale.l1', None),                   # scoped L1 technician (10 % of customers), Global View
    'portal': ('bench.portal', 'first'),        # customer portal user of the first customer
    'mobile': ('scale.tech01', None),           # mobile API token of a technician who is a member of every customer
}

# (label, url name, args key, viewer, query string)
ENDPOINTS = [
    ('login page', 'two_factor:login', None, 'anon', ''),
    ('dashboard (scoped L1 tech)', 'core:dashboard', None, 'l1', ''),
    ('dashboard (superuser)', 'core:dashboard', None, 'super', ''),
    ('dashboard figures refresh', 'core:dashboard_kpis', None, 'super', ''),
    ('dashboard map data', 'locations:dashboard_map_data', None, 'super', ''),
    ('dashboard map data (scoped L1)', 'locations:dashboard_map_data', None, 'l1', ''),
    ('client list', 'accounts:organization_list', None, 'super', ''),
    ('client detail / Client 360 workspace', 'accounts:organization_detail', 'org', 'super_org', ''),
    ('customer operations', 'core:customer_ops', 'org', 'super_org', ''),
    ('ticket list', 'psa:ticket_list', None, 'super', ''),
    ('ticket list (scoped L1)', 'psa:ticket_list', None, 'l1', ''),
    ('ticket search', 'psa:ticket_list', None, 'super', 'q=printer'),
    ('ticket detail', 'psa:ticket_detail', 'ticket', 'super_org', ''),
    ('ticket create form', 'psa:ticket_create', None, 'super_org', ''),
    ('global search', 'core:search', None, 'super', 'q=printer'),
    ('asset list', 'assets:asset_list', None, 'super', ''),
    ('asset detail', 'assets:asset_detail', 'asset', 'super_org', ''),
    ('documents list', 'docs:document_list', None, 'super', ''),
    ('knowledge base', 'psa:kb_browse', None, 'super', ''),
    ('vault list', 'vault:password_list', None, 'super_org', ''),
    ('website monitors', 'monitoring:website_monitor_list', None, 'super', ''),
    ('WAN monitors', 'monitoring:wan_monitor_list', None, 'super', ''),
    ('reports index', 'reports:home', None, 'super', ''),
    ('PSA wallboard page', 'reports:wallboard', None, 'super', ''),
    ('wallboard data', 'reports:wallboard_data', None, 'super', ''),
    ('invoice list', 'psa:invoice_list', None, 'super', ''),
    ('invoice detail', 'psa:invoice_detail', 'invoice', 'super', ''),
    ('quote detail', 'psa:quote_detail', 'quote', 'super', ''),
    ('scheduling', 'scheduling:scheduling_dashboard', None, 'super', ''),
    ('dispatch board', 'psa:dispatch_board', None, 'super', ''),
    ('API: organizations', 'api:organization-list', None, 'super', ''),
    ('API: assets', 'api:asset-list', None, 'super', ''),
    ('mobile API: dashboard', 'api_mobile:dashboard', None, 'mobile', ''),
    ('mobile API: tickets', 'api_mobile:ticket_list', None, 'mobile', ''),
    ('mobile API: assets', 'api_mobile:asset_list', None, 'mobile', ''),
    ('portal home (ticket list)', 'portal:ticket_list', None, 'portal', ''),
    ('portal knowledge base', 'portal:kb_list', None, 'portal', ''),
    # 153.150 scale acceptance: the pages and API lists the tiers are judged on that were not above.
    ('billing queue (Ready for Billing)', 'psa:billing_review', None, 'super', ''),
    ('Customer 360 tabs', 'customer360:workspace_tabs', 'org', 'super_org', ''),
    ('portal ticket detail', 'portal:ticket_detail', 'ticket', 'portal', ''),
    ('API: contacts', 'api:contact-list', None, 'super', ''),
    ('API: vault entries (metadata)', 'api:password-list', None, 'super', ''),
    ('API: documents', 'api:document-list', None, 'super', ''),
]

# The pages of the 153.150 acceptance run (labels above), in the order of the roadmap text.
SCALE_LABELS = [
    'dashboard (superuser)', 'dashboard (scoped L1 tech)', 'dashboard figures refresh', 'ticket list',
    'ticket list (scoped L1)', 'ticket detail', 'client detail / Client 360 workspace', 'Customer 360 tabs',
    'asset list', 'vault list', 'billing queue', 'portal home', 'portal ticket detail', 'API: organizations',
    'API: assets', 'API: contacts', 'API: vault entries', 'API: documents', 'mobile API: tickets',
]


def _body_bytes(r):
    if getattr(r, 'streaming', False):
        return sum(len(c) for c in r.streaming_content)
    return len(r.content)


class _StatementTimer:
    """Total SQL time (as dashboard_bench._SqlTimer) plus each statement's own time."""

    def __init__(self):
        self.ms = 0.0
        self.statements = []

    def __call__(self, execute, sql, params, many, context):
        t0 = time.perf_counter()
        try:
            return execute(sql, params, many, context)
        finally:
            ms = (time.perf_counter() - t0) * 1000
            self.ms += ms
            self.statements.append((ms, sql))


def measure(do_request, runs):
    """Cold, warm and memory measurement of one endpoint. do_request() -> response."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    from dashboard_bench import clear_caches
    out = {}
    clear_caches()
    with CaptureQueriesContext(connection) as ctx:
        t0 = time.perf_counter()
        r = do_request()
        out['cold_ms'] = round((time.perf_counter() - t0) * 1000, 1)
    out['cold_queries'] = len(ctx.captured_queries)
    times, sql_ms, nqs = [], [], []
    captured = []
    for _ in range(runs):
        timer = _StatementTimer()
        with CaptureQueriesContext(connection) as ctx, connection.execute_wrapper(timer):
            t0 = time.perf_counter()
            r = do_request()
            times.append((time.perf_counter() - t0) * 1000)
        nqs.append(len(ctx.captured_queries))
        sql_ms.append(timer.ms)
        captured = [(q['sql'], None) for q in ctx.captured_queries]
    dup, top = bench_profiles.duplicate_queries(captured)
    slowest = sorted(timer.statements, key=lambda x: -x[0])[:3]
    out.update(status=r.status_code, runs=runs,
               median_ms=round(statistics.median(times), 1),
               p95_ms=round(bench_profiles.percentile(times, 95), 1),
               p99_ms=round(bench_profiles.percentile(times, 99), 1),
               min_ms=round(min(times), 1), max_ms=round(max(times), 1),
               queries=nqs[-1], queries_min=min(nqs), queries_max=max(nqs),
               duplicate_queries=dup, top_duplicates=top,
               slowest_statements=[{'ms': round(ms, 2), 'sql': sql[:400]} for ms, sql in slowest],
               sql_ms=round(statistics.median(sql_ms), 2), bytes=_body_bytes(r))
    if r.status_code in (301, 302, 303, 307, 308):
        out['redirect'] = r.get('Location')
    tracemalloc.start()
    tracemalloc.reset_peak()
    do_request()
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    out['peak_mb'] = round(peak / 1e6, 2)
    return out


def context_ids():
    from core.models import Organization
    from docs.models import Document
    from psa.models import Invoice, Quote, Ticket
    from assets.models import Asset
    msp = Organization.objects.get(name='Scale MSP Services')
    first = Organization.objects.exclude(pk=msp.pk).order_by('pk').first()
    t = Ticket.objects.filter(organization=first).order_by('-created_at').first()
    return {
        'first': first,
        'org': [first.pk],
        'ticket': [t.ticket_number],
        'asset': [Asset.objects.filter(organization=first).order_by('pk').values_list('pk', flat=True).first()],
        'invoice': [Invoice.objects.filter(client_org=first).order_by('pk').values_list('pk', flat=True).first()],
        'quote': [Quote.objects.filter(client_org=first).order_by('pk').values_list('pk', flat=True).first()],
        'document': [Document.objects.filter(organization=first).order_by('pk').values_list('slug', flat=True).first()],
    }


def make_clients(ctx):
    from django.contrib.auth import get_user_model
    from django.test import Client

    from api_mobile.models import MobileAuthToken
    from dashboard_bench import client_for
    User = get_user_model()
    clients = {}
    for key, spec in VIEWERS.items():
        if spec is None:
            clients[key] = (Client(SERVER_NAME='localhost'), {})
            continue
        username, org = spec
        user = User.objects.get(username=username)
        if key == 'mobile':
            raw, _row = MobileAuthToken.issue(user, device_label='endpoint benchmark')
            clients[key] = (Client(SERVER_NAME='localhost'), {'HTTP_AUTHORIZATION': f'Token {raw}'})
        else:
            clients[key] = (client_for(user, ctx['first'] if org == 'first' else None), {})
    return clients


def _db_label(sqlite3):
    from django.db import connection
    if connection.vendor == 'sqlite':
        return 'SQLite ' + sqlite3.sqlite_version
    with connection.cursor() as cur:
        cur.execute('SELECT VERSION()')
        version = cur.fetchone()[0]
        return f'MariaDB {version}' if 'mariadb' in version.lower() else f'{connection.vendor} {version}'


def _versions(db):
    import django
    import sqlite3
    try:
        sha = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT, capture_output=True, text=True,
                             check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        sha = None
    try:
        sys.path.insert(0, str(ROOT))
        from config.version import VERSION
    except Exception:  # noqa: BLE001
        VERSION = None
    mem = None
    try:
        with open('/proc/meminfo') as fh:
            mem = round(int(fh.readline().split()[1]) / 1024 / 1024, 1)
    except OSError:
        pass
    cpu = None
    try:
        with open('/proc/cpuinfo') as fh:
            cpu = next((ln.split(':', 1)[1].strip() for ln in fh if ln.startswith('model name')), None)
    except OSError:
        pass
    return {'commit': sha, 'app_version': VERSION, 'python': platform.python_version(),
            'django': django.get_version(), 'database': _db_label(sqlite3),
            'platform': platform.platform(), 'cpu': cpu, 'cpus': os.cpu_count(), 'ram_gb': mem}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('db')
    ap.add_argument(bench_profiles.CONFIRM_FLAG, dest='confirmed', action='store_true',
                    help='confirm the database is a disposable benchmark copy (required)')
    ap.add_argument('--runs', type=int, default=20)
    ap.add_argument('--only', help='comma-separated substrings of endpoint labels to run')
    ap.add_argument('--json')
    ap.add_argument('--merge-into', help='also store this run under profiles.<profile> of a combined baseline JSON '
                                         '(docs/optimization/baseline-bench.json)')
    args = ap.parse_args(argv)
    db, marker = bench_profiles.check_bench_db(args.db, args.confirmed)   # before Django is imported

    import dashboard_bench
    dashboard_bench.setup(db)
    out = run_endpoints(db, marker, args.runs, args.only, args.json)
    if args.merge_into:
        merge_into(pathlib.Path(args.merge_into), marker['profile'], out)
    return out


def _selected(label, only, prefixes):
    """True when the endpoint passes the --only substrings and the label prefixes (empty filters pass all)."""
    if only and not any(s in label.lower() for s in only):
        return False
    return not prefixes or any(label.lower().startswith(x) for x in prefixes)


def _print_row(label, row):
    if 'median_ms' in row:
        print(f"{label:<40} {row['status']} med {row['median_ms']:>8} p95 {row['p95_ms']:>8} "
              f"cold {row['cold_ms']:>8} ms  q {row['queries']:>4} dup {row['duplicate_queries']:>4} "
              f"sql {row['sql_ms']:>8} ms  {row['bytes']:>8} B  peak {row['peak_mb']} MB", flush=True)
    else:
        print(f"{label:<40} {row['state']}: {row.get('reason')}", flush=True)


def _measure_endpoint(endpoint, ctx, clients, runs):
    """One endpoint's result row; NOT RUN when its URL does not resolve, ERROR when the request raises."""
    from django.urls import NoReverseMatch, reverse
    label, name, arg_key, viewer, qs = endpoint
    row = {'label': label, 'url_name': name, 'viewer': viewer}
    try:
        path = reverse(name, args=ctx[arg_key] if arg_key else None) + (f'?{qs}' if qs else '')
    except (NoReverseMatch, KeyError) as exc:
        row.update(state='NOT RUN', reason=f'URL not resolvable: {exc}')
        print(f'NOT RUN  {label}: {exc}', flush=True)
        return row
    client, headers = clients[viewer]
    row['path'] = path
    try:
        row.update(measure(lambda: client.get(path, **headers), runs))
        row['state'] = 'MEASURED' if row['status'] == 200 else f'HTTP {row["status"]}'
    except Exception as exc:  # noqa: BLE001 - recorded, never reported as a measurement
        row.update(state='ERROR', reason=repr(exc)[:300])
    _print_row(label, row)
    return row


def run_endpoints(db, marker, runs, only_arg=None, json_path=None, labels=None):
    """Measure the endpoints on the (already configured and guarded) database and return {'meta', 'endpoints'}.
    `labels` limits to endpoints whose label starts with one of the given prefixes (SCALE_LABELS)."""
    from rest_framework.throttling import BaseThrottle
    BaseThrottle.allow_request = lambda self, request, view: True

    ctx = context_ids()
    clients = make_clients(ctx)
    only = [s.strip().lower() for s in (only_arg or '').split(',') if s.strip()]
    prefixes = [x.lower() for x in (labels or [])]
    load_start = os.getloadavg()
    t0 = time.perf_counter()
    results = [_measure_endpoint(ep, ctx, clients, runs) for ep in ENDPOINTS if _selected(ep[0], only, prefixes)]
    meta = {
        'profile': marker['profile'], 'requested': marker.get('requested'), 'dataset': marker.get('counts'),
        'database_file': str(db), 'size_mb': round(db.stat().st_size / 1e6, 1) if db.is_file() else None,
        'runs': runs,
        'percentiles': 'nearest rank over the warm runs; P99 equals the slowest run below 100 runs',
        'settings': 'scripts/demo/demo_settings.py (no 2FA, lockout or firewall middleware), cached template '
                    'loader, LocMem cache, DRF throttles off, in-process test client (single process)',
        **_versions(db),
        'load_average_start': load_start, 'load_average_end': os.getloadavg(),
        'max_rss_mb': round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
        'seconds': round(time.perf_counter() - t0, 1),
    }
    out = {'meta': meta, 'endpoints': results}
    if json_path:
        pathlib.Path(json_path).write_text(json.dumps(out, indent=1, default=str) + '\n')
    print('meta', json.dumps(meta, default=str), flush=True)
    return out

def merge_into(path, profile, run):
    """Store one run under profiles.<profile> of the combined baseline; profiles never run stay NOT RUN."""
    try:
        doc = json.loads(path.read_text())
    except FileNotFoundError:
        doc = {}
    profiles = doc.setdefault('profiles', {})
    for name in bench_profiles.PROFILES:
        profiles.setdefault(name, {'state': 'NOT RUN', 'reason': 'not executed yet', 'requested':
                                   bench_profiles.PROFILES[name]})
    profiles[profile] = json.loads(json.dumps(run, default=str))
    doc['profiles'] = {k: profiles[k] for k in bench_profiles.PROFILES}
    path.write_text(json.dumps(doc, indent=1) + '\n')


if __name__ == '__main__':
    main()
