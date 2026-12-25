"""Dashboard benchmark on an isolated dataset (audit 2026-12-16, Phase 4).

Measures, in process (Django test client, demo settings, the dataset made by
scripts/bench/dashboard_dataset.py), for each viewer and dashboard view:

  * the dashboard page: server time cold (caches cleared, first request) and
    warm (median / min / max of --runs), SQL query count and SQL time,
    response size, peak Python memory of one request (tracemalloc);
  * every widget fragment on the viewer's grid (core:dashboard_widget at the
    cell size the page asks for), the figures refresh (core:dashboard_kpis),
    the map data (locations:dashboard_map_data: time, queries, JSON bytes,
    sites) and the integration strip refresh;
  * the initial page's static transfer (script and stylesheet tags of the
    rendered page, raw and gzip -6) and what the map loads lazily;
  * the refresh schedule the page sets up: requests per minute with the tab
    open, from the widgets' data-refresh and the figures/map/strip timers.

Read-only apart from session rows. Refuses a database that is not a
generated benchmark database. Outbound HTTP is refused for the whole run
(socket connect to anything but a local address raises), so a render that
would call a provider fails loudly instead of being timed.

    nice -n 10 python scripts/bench/dashboard_bench.py /var/tmp/clientst0r-bench/c1000/demo.sqlite3 \\
        --runs 7 --json /var/tmp/clientst0r-bench/c1000/before.json
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import pathlib
import re
import resource
import socket
import statistics
import sys
import time
import tracemalloc

ROOT = pathlib.Path(__file__).resolve().parents[2]
os.chdir(ROOT)
sys.path[:0] = [str(ROOT), str(ROOT / 'scripts' / 'demo')]

PROD_DB = pathlib.Path('/home/administrator/db.sqlite3')


def _no_outbound():
    real = socket.socket.connect

    def guarded(self, address):
        host = address[0] if isinstance(address, tuple) else address
        if isinstance(host, str) and host not in ('127.0.0.1', '::1', 'localhost') and not host.startswith('/'):
            raise RuntimeError(f'benchmark: outbound connection to {host!r} refused')
        return real(self, address)
    socket.socket.connect = guarded


def setup(db):
    db = pathlib.Path(db).resolve()
    if not db.is_file() or db == PROD_DB.resolve():
        sys.exit(f'Refusing: {db} is not a benchmark database file.')
    os.environ['DEMO_DIR'] = str(db.parent)
    os.environ['DJANGO_SETTINGS_MODULE'] = 'demo_settings'
    import django
    django.setup()
    from django.conf import settings
    from django.db import connections
    settings.DATABASES['default']['NAME'] = str(db)
    connections['default'].settings_dict['NAME'] = str(db)
    # demo_settings loads templates uncached (for screenshot work); production
    # caches compiled templates, so measure with the cached loader.
    from django.template import engines
    for tpl in settings.TEMPLATES:
        if tpl['BACKEND'].endswith('DjangoTemplates'):
            loaders = tpl['OPTIONS'].get('loaders') or ['django.template.loaders.filesystem.Loader',
                                                         'django.template.loaders.app_directories.Loader']
            if loaders and loaders[0] != 'django.template.loaders.cached.Loader' and \
                    not (isinstance(loaders[0], tuple) and loaders[0][0].endswith('cached.Loader')):
                tpl['OPTIONS']['loaders'] = [('django.template.loaders.cached.Loader', list(loaders))]
    engines._engines = {}
    engines.__dict__.pop('templates', None)
    import logging
    logging.disable(logging.WARNING)
    from core.models import Organization
    if not Organization.objects.filter(name='Scale MSP Services').exists():
        sys.exit('Refusing: no "Scale MSP Services" organization, not a generated benchmark database.')
    _no_outbound()
    return db


def client_for(user, org):
    from django.conf import settings
    from django.contrib.sessions.backends.db import SessionStore
    from django.test import Client
    st = SessionStore()
    st['_auth_user_id'] = str(user.pk)
    st['_auth_user_backend'] = 'django.contrib.auth.backends.ModelBackend'
    st['_auth_user_hash'] = user.get_session_auth_hash()
    if org is not None:
        st['current_organization_id'] = org.pk
        st['organization_id'] = org.pk
    else:
        st['global_view_mode'] = True   # the client switcher's "Global View"
    st.create()
    c = Client(SERVER_NAME='localhost')
    c.cookies[settings.SESSION_COOKIE_NAME] = st.session_key
    return c


def clear_caches():
    from django.core.cache import caches
    from django.db import connections
    for alias in caches:
        caches[alias].clear()
    connections.close_all()


class _SqlTimer:
    """Wall time spent inside the database driver for every statement
    (connection.execute_wrapper, perf_counter). Django's captured query
    times are rounded to whole milliseconds, which reads 0 for most of the
    dashboard's sub-millisecond queries."""

    def __init__(self):
        self.ms = 0.0

    def __call__(self, execute, sql, params, many, context):
        t0 = time.perf_counter()
        try:
            return execute(sql, params, many, context)
        finally:
            self.ms += (time.perf_counter() - t0) * 1000


def timed(c, path, runs, *, cold=True, memory=True):
    """Cold request (caches cleared), then `runs` warm ones; the last warm
    one's queries; then one request under tracemalloc for the peak."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    out = {'path': path}
    if cold:
        clear_caches()
        with CaptureQueriesContext(connection) as ctx:
            t0 = time.perf_counter()
            r = c.get(path)
            out['cold_ms'] = round((time.perf_counter() - t0) * 1000, 1)
        out['cold_queries'] = len(ctx.captured_queries)
    times, sql = [], []
    nq = 0
    r = None
    for _ in range(runs):
        timer = _SqlTimer()
        with CaptureQueriesContext(connection) as ctx, connection.execute_wrapper(timer):
            t0 = time.perf_counter()
            r = c.get(path)
            times.append((time.perf_counter() - t0) * 1000)
        nq = len(ctx.captured_queries)
        sql.append(timer.ms)
    out.update(status=r.status_code, median_ms=round(statistics.median(times), 1), min_ms=round(min(times), 1),
               max_ms=round(max(times), 1), queries=nq, sql_ms=round(statistics.median(sql), 2),
               bytes=len(r.content))
    if memory:
        tracemalloc.start()
        tracemalloc.reset_peak()
        c.get(path)
        _cur, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        out['peak_mb'] = round(peak / 1e6, 2)
    return out, r


def static_sizes(html):
    """Scripts and stylesheets the page loads up front (by tag), raw and gzip."""
    from django.contrib.staticfiles import finders
    from django.conf import settings
    prefix = settings.STATIC_URL
    rows = []
    seen = set()
    for kind, url in ([('js', m) for m in re.findall(r'<script[^>]+src="([^"]+)"', html)]
                      + [('css', m) for m in re.findall(r'<link[^>]+href="([^"]+\.css[^"]*)"', html)]):
        if url in seen:
            continue
        seen.add(url)
        path = url.split('?', 1)[0]
        if not path.startswith(prefix):
            rows.append({'kind': kind, 'url': url, 'raw': None, 'gzip': None})
            continue
        found = finders.find(path[len(prefix):])
        if not found:
            rows.append({'kind': kind, 'url': url, 'raw': None, 'gzip': None})
            continue
        data = pathlib.Path(found).read_bytes()
        rows.append({'kind': kind, 'url': path, 'raw': len(data), 'gzip': len(gzip.compress(data, 6))})
    tot = {}
    for k in ('js', 'css'):
        rs = [r for r in rows if r['kind'] == k and r['raw']]
        tot[k] = {'files': len(rs), 'raw': sum(r['raw'] for r in rs), 'gzip': sum(r['gzip'] for r in rs)}
    return {'files': rows, 'totals': tot}


def lazy_sizes(fragment_html):
    from django.contrib.staticfiles import finders
    from django.conf import settings
    out = {}
    for attr, url in re.findall(r'data-(leaflet-js|leaflet-css|cluster-js|cluster-css)="([^"]+)"', fragment_html):
        found = finders.find(url.split('?', 1)[0][len(settings.STATIC_URL):])
        if found:
            data = pathlib.Path(found).read_bytes()
            out[attr] = {'raw': len(data), 'gzip': len(gzip.compress(data, 6))}
    return out


def refresh_plan(html, page):
    """Requests per minute the open page makes: widget timers (data-refresh
    of each grid article), the figures row, the strip and the map's own
    timer (read from the shipped JS)."""
    per_min = {}
    shown = re.sub(r'<template\b.*?</template>', '', html, flags=re.S)   # hidden widgets are inert templates
    for key, secs in re.findall(r'data-key="([a-z0-9_]+)"[^>]*?data-refresh="(\d+)"', shown):
        if int(secs) > 0:
            per_min[f'widget:{key}'] = round(60 / int(secs), 3)
    kpi = re.search(r'data-kpi-refresh="(\d+)"', html)
    if kpi and int(kpi.group(1)) > 0 and 'data-dash-kpis' in html:
        per_min['figures (dashboard_kpis)'] = round(60 / int(kpi.group(1)), 3)
    strip = re.search(r'data-dash-strip[^>]*data-refresh="(\d+)"', html) or \
        re.search(r'data-integration-strip[^>]*data-refresh="(\d+)"', html)
    if strip:
        per_min['integration strip'] = round(60 / int(strip.group(1)), 3)
    return {'per_minute': per_min, 'total_per_minute': round(sum(per_min.values()), 2)}


def bench_view(label, user, org, runs, widgets_runs):
    from django.urls import reverse
    c = client_for(user, org)
    page, r = timed(c, reverse('core:dashboard'), runs)
    html = r.content.decode('utf-8', 'replace')
    if r.status_code != 200:
        return {'label': label, 'page': page, 'error': f'status {r.status_code}'}
    m = re.search(r'<script id="dash-layout" type="application/json">(.*?)</script>', html, re.S)
    layout = json.loads(m.group(1)) if m else {}
    widgets = []
    url = reverse('core:dashboard_widget', args=['WIDGET_KEY'])
    frag_map = ''
    for w in layout.get('widgets', []):
        path = url.replace('WIDGET_KEY', w['key']) + f"?w={w['w']}&h={w['h']}"
        res, rr = timed(c, path, widgets_runs, cold=False)
        res['key'] = w['key']
        widgets.append(res)
        if w['key'] == 'map':
            frag_map = rr.content.decode('utf-8', 'replace')
    extra = {}
    kpis_url = reverse('core:dashboard_kpis')
    extra['kpis'], _ = timed(c, kpis_url, widgets_runs, cold=False)
    try:
        strip_url = reverse('integrations:status_strip')
        extra['status_strip'], _ = timed(c, strip_url, widgets_runs, cold=False)
    except Exception as exc:  # noqa: BLE001
        extra['status_strip'] = {'error': repr(exc)}
    mres, mr = timed(c, reverse('locations:dashboard_map_data'), widgets_runs, cold=False)
    if mr.status_code == 200:
        d = json.loads(mr.content)
        mres.update(sites=d.get('mapped'), missing=d.get('missing'), truncated=d.get('truncated'),
                    gzip_bytes=len(gzip.compress(mr.content, 6)))
    extra['map_data'] = mres
    # The map's two-minute refresh when nothing changed: with an ETag the page
    # sends If-None-Match (152.74); without one it downloads everything again.
    # Each refresh sends the ETag of the answer just before it (as the page
    # does); a site whose stored state changes in between (the generated data
    # ages) rightly answers 200, so the statuses of every run are recorded.
    if mr.status_code == 200:
        times, statuses, sizes = [], [], []
        etag = mr.get('ETag')
        for _ in range(widgets_runs):
            hdr = {'HTTP_IF_NONE_MATCH': etag} if etag else {}
            t0 = time.perf_counter()
            last = c.get(reverse('locations:dashboard_map_data'), **hdr)
            times.append((time.perf_counter() - t0) * 1000)
            statuses.append(last.status_code)
            sizes.append(len(last.content))
            etag = last.get('ETag') or etag
        extra['map_refresh_unchanged'] = {'status': statuses[-1], 'statuses': statuses, 'bytes': sizes[-1],
                                          'median_ms': round(statistics.median(times), 1),
                                          'conditional': bool(mr.get('ETag')), 'queries': None, 'sql_ms': None}
    return {'label': label, 'page': page, 'widgets': widgets, 'endpoints': extra,
            'static': static_sizes(html), 'map_lazy_assets': lazy_sizes(frag_map) if frag_map else {},
            'refresh': refresh_plan(html, page)}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('db')
    ap.add_argument('--runs', type=int, default=7)
    ap.add_argument('--widget-runs', type=int, default=3)
    ap.add_argument('--json')
    ap.add_argument('--label', default='')
    args = ap.parse_args(argv)
    db = setup(args.db)
    from django.contrib.auth import get_user_model
    from core.models import Organization
    User = get_user_model()
    msp = Organization.objects.get(name='Scale MSP Services')
    first = Organization.objects.exclude(pk=msp.pk).order_by('pk').first()
    views = [   # (label, user, one client instead of Global View)
        ('superuser, Global View', 'scale.super', False),
        ('superuser, one client', 'scale.super', True),
        ('technician (all clients), Global View', 'scale.tech01', False),
        ('scoped L1 technician (10% of clients), Global View', 'scale.l1', False),
        ('scoped L1 technician, one client', 'scale.l1', True),
    ]
    results = []
    t0 = time.perf_counter()
    for label, username, one_client in views:
        org = first if one_client else None
        user = User.objects.get(username=username)
        res = bench_view(label, user, org, args.runs, args.widget_runs)
        p = res['page']
        print(f"{label}: page {p.get('median_ms')} ms (cold {p.get('cold_ms')}), {p.get('queries')} q "
              f"({p.get('sql_ms')} ms SQL), peak {p.get('peak_mb')} MB", flush=True)
        for w in res.get('widgets', []):
            print(f"   {w['key']:<22} {w['median_ms']:>8} ms {w['queries']:>4} q {w['sql_ms']:>8} ms SQL "
                  f"{w['bytes']:>8} B peak {w.get('peak_mb')} MB status {w['status']}", flush=True)
        for k, e in res.get('endpoints', {}).items():
            if 'median_ms' in e:
                print(f"   [{k}] {e['median_ms']} ms {e['queries']} q {e['sql_ms']} ms SQL {e['bytes']} B "
                      f"{'HTTP ' + str(e['status']) + ' ' if e.get('status') != 200 else ''}"
                      f"{'sites ' + str(e.get('sites')) if 'sites' in e else ''}", flush=True)
        results.append(res)
    from django.db.models import Count  # noqa: F401
    from health_score.models import CustomerHealthSnapshot
    from integrations.models import RMMDevice
    from locations.models import WAN, Location
    from psa.models import Ticket
    meta = {
        'database': str(db), 'size_mb': round(db.stat().st_size / 1e6, 1), 'label': args.label,
        'clients': Organization.objects.exclude(pk=msp.pk).count(), 'sites': Location.objects.count(),
        'wans': WAN.objects.count(), 'tickets': Ticket.objects.count(), 'rmm_devices': RMMDevice.objects.count(),
        'health_snapshots': CustomerHealthSnapshot.objects.count(), 'runs': args.runs,
        'widget_runs': args.widget_runs, 'nproc': os.cpu_count(), 'load_average': os.getloadavg(),
        'max_rss_mb': round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
        'seconds': round(time.perf_counter() - t0, 1),
    }
    out = {'meta': meta, 'views': results}
    print('meta', meta, flush=True)
    if args.json:
        pathlib.Path(args.json).write_text(json.dumps(out, indent=1, default=str))
    return out


if __name__ == '__main__':
    main()
