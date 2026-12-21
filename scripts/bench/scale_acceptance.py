"""Scale acceptance runner for the 60/1,200, 250/5,000 and 500/10,000 customer/endpoint tiers (roadmap 153.150).

SQLite (a disposable file under /var/tmp, made by endpoint_dataset.py with the scale60/scale250/scale500 profile):

    nice -n 10 python scripts/bench/scale_acceptance.py --tier 60 --disposable-db \\
        --sqlite /var/tmp/clientst0r-scale/scale60/bench.sqlite3 --seed --runs 20

MariaDB (CI job .github/workflows/scale-acceptance.yml; a local server works the same with BENCH_MYSQL_* set):

    BENCH_MYSQL_NAME=bench_scale60 BENCH_MYSQL_USER=root BENCH_MYSQL_PASSWORD=... BENCH_MYSQL_HOST=127.0.0.1 \\
        python scripts/bench/scale_acceptance.py --tier 60 --disposable-db --mysql --seed --runs 20

The dataset is synthetic (scripts/ux/seed_scale.py plus the dashboard extras and portal users of
endpoint_dataset.py): customers, sites, contacts, assets with RMM devices, documents, vault entries with
placeholder secrets, tickets with comments and time, charges, quotes, invoices, a portal sign-in per
tier-defined customer. Guards, all required: --disposable-db; SQLite files must be new/marked benchmark
databases under /var/tmp (bench_profiles.check_bench_db, never db.sqlite3); a MariaDB database must be named
bench_*/scratch_*/scale_*, on 127.0.0.1/localhost, different from DB_NAME, and EMPTY when seeding. The deployment's
.env is never read (scripts/demo/demo_settings.py).

Measured per page and API list: p50 and p95 server time (in-process Django test client, no network, TLS or
gunicorn), query count and duplicate queries, response bytes. Results: JSON and Markdown in --out-dir
(docs/optimization/scale/ by default) with machine, Python, database engine and version, commit and date.
Hardware figures are read from /proc, never assumed.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import pathlib
import random
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / 'scripts' / 'demo'), str(ROOT / 'scripts' / 'ux'),
                str(ROOT / 'scripts' / 'bench')]

import bench_profiles  # noqa: E402  (pure)

SEED = 20261221
DEFAULT_OUT = ROOT / 'docs' / 'optimization' / 'scale'


def _mysql_settings():
    env = os.environ
    return {
        'ENGINE': 'django.db.backends.mysql', 'NAME': env.get('BENCH_MYSQL_NAME', ''),
        'USER': env.get('BENCH_MYSQL_USER', 'root'), 'PASSWORD': env.get('BENCH_MYSQL_PASSWORD', ''),
        'HOST': env.get('BENCH_MYSQL_HOST', '127.0.0.1'), 'PORT': env.get('BENCH_MYSQL_PORT', '3306'),
        'OPTIONS': {'init_command': "SET sql_mode='STRICT_TRANS_TABLES'", 'charset': 'utf8mb4'},
        'CONN_MAX_AGE': 0,
    }


def configure_mysql(confirmed):
    """Guard (before Django is imported), then point the demo settings at the scratch MariaDB database."""
    spec = _mysql_settings()
    bench_profiles.check_scratch_server(spec['NAME'], spec['HOST'], confirmed)
    os.environ['DEMO_DIR'] = os.environ.get('DEMO_DIR', '/var/tmp/clientst0r-scale/mysql-demo')
    os.environ['DJANGO_SETTINGS_MODULE'] = 'demo_settings'
    import django
    django.setup()
    from django.conf import settings
    from django.db import connections
    settings.DATABASES['default'].clear()
    settings.DATABASES['default'].update(spec)
    settings.DATABASES['default'].setdefault('ATOMIC_REQUESTS', False)
    settings.DATABASES['default'].setdefault('AUTOCOMMIT', True)
    settings.DATABASES['default'].setdefault('TIME_ZONE', None)
    settings.DATABASES['default'].setdefault('CONN_HEALTH_CHECKS', False)
    settings.DATABASES['default'].setdefault('TEST', {})
    try:
        del connections['default']
    except KeyError:
        pass
    return spec


def _refuse_nonempty():
    """Seeding only into an empty database: no tables, or no organizations."""
    from django.db import connection
    names = connection.introspection.table_names()
    if 'core_organization' in names:
        from core.models import Organization
        if Organization.objects.exists():
            raise bench_profiles.Refused('Refusing: the database already holds organizations; seed only an empty one.')


def seed_mysql(profile):
    """Migrate and seed the scratch MariaDB database in this process (the SQLite path is endpoint_dataset.py)."""
    import endpoint_dataset
    import dashboard_dataset
    import seed_scale
    from django.core.management import call_command
    from django.db import connections
    prof = bench_profiles.PROFILES[profile]
    t0 = time.perf_counter()
    from django.db import connection
    if 'core_organization' in connection.introspection.table_names():
        _refuse_nonempty()
    call_command('migrate', interactive=False, verbosity=0)
    print(f'migrated in {time.perf_counter() - t0:.0f}s', flush=True)
    _refuse_nonempty()
    call_command('psa_seed_defaults', verbosity=0)
    counts = bench_profiles.seed_counts(profile)
    print('plan', counts, 'technicians', prof['technicians'], flush=True)
    result = seed_scale.generate(counts, with_rmm=True, seed=endpoint_dataset.SEED, technicians=prof['technicians'])
    result.update(dashboard_dataset.extras(random.Random(endpoint_dataset.SEED + 1)))
    result['portal_org_id'] = endpoint_dataset.add_portal_user()
    result['mobile_memberships'] = endpoint_dataset.add_mobile_memberships()
    result['extra_portal_users'] = endpoint_dataset.add_portal_users(prof.get('portal_users', 0))
    connections.close_all()
    result['total_seconds'] = round(time.perf_counter() - t0, 1)
    print('counts', result, flush=True)
    return result


def prepare_django_mysql(profile):
    """Dashboard_bench.setup()'s adjustments (cached templates, no outbound connections), without its file check."""
    import dashboard_bench
    from django.conf import settings
    from django.template import engines
    for tpl in settings.TEMPLATES:
        if tpl['BACKEND'].endswith('DjangoTemplates'):
            loaders = tpl['OPTIONS'].get('loaders') or ['django.template.loaders.filesystem.Loader',
                                                         'django.template.loaders.app_directories.Loader']
            if loaders and not (isinstance(loaders[0], tuple) or str(loaders[0]).endswith('cached.Loader')):
                tpl['OPTIONS']['loaders'] = [('django.template.loaders.cached.Loader', list(loaders))]
    engines._engines = {}
    engines.__dict__.pop('templates', None)
    import logging
    logging.disable(logging.WARNING)
    dashboard_bench._no_outbound()


def render_markdown(doc):
    m = doc['meta']
    lines = [f"# Scale acceptance, tier {m['tier']} ({m['requested']['customers']:,} customers / "
             f"{m['requested']['assets']:,} endpoints), {m['database']}", '',
             f"Run {m['date']} on commit `{m['commit']}` (v{m['app_version']}). Generated by "
             f"`scripts/bench/scale_acceptance.py`; do not edit by hand.", '',
             '## Environment', '',
             f"- Machine: {m.get('cpu') or 'unknown CPU'}, {m.get('cpus')} logical CPUs, {m.get('ram_gb')} GB RAM "
             f"({m['platform']}); load average at start {m['load_average_start']}",
             f"- Python {m['python']}, Django {m['django']}, database {m['database']}",
             f"- Dataset: {json.dumps(m.get('dataset'), default=str)}",
             f"- Runs per page: {m['runs']} warm (nearest-rank percentiles; p95 of 20 runs is the 19th fastest)",
             f"- Settings: {m['settings']}", '',
             '## Pages and API lists', '',
             '| Page | State | p50 ms | p95 ms | cold ms | Queries | Dup. queries | SQL ms | Bytes |',
             '|---|---|---:|---:|---:|---:|---:|---:|---:|']
    for r in doc['endpoints']:
        if 'median_ms' in r:
            lines.append(f"| {r['label']} | {r['state']} | {r['median_ms']} | {r['p95_ms']} | {r['cold_ms']} | "
                         f"{r['queries']} | {r['duplicate_queries']} | {r['sql_ms']} | {r['bytes']:,} |")
        else:
            lines.append(f"| {r['label']} | {r['state']} | - | - | - | - | - | - | {r.get('reason', '')} |")
    lines += ['', 'State MEASURED means HTTP 200; any other state is shown as recorded and is not a pass. '
              'Time is server time in one process; network, TLS, gunicorn workers and browser rendering are not '
              'included.', '']
    return '\n'.join(lines)


def _load_results(out_dir):
    """{(tier, engine): result document} for every result file in out_dir."""
    docs = {}
    for path in sorted(pathlib.Path(out_dir).glob('tier*-*.json')):
        d = json.loads(path.read_text())
        docs[(d['meta']['tier'], d['meta']['engine'])] = d
    return docs


def _labels_in(docs):
    """Endpoint labels in first-seen order over all result documents."""
    labels = []
    for r in (r for d in docs.values() for r in d['endpoints']):
        if r['label'] not in labels:
            labels.append(r['label'])
    return labels


def _summary_cell(d, label):
    """One table cell: NOT RUN without a result file, p50 / p95 and queries when measured, else the row state."""
    if d is None:
        return 'NOT RUN'
    row = next((r for r in d.get('endpoints', []) if r['label'] == label), None)
    if row and 'median_ms' in row:
        return f"{row['median_ms']:.0f} / {row['p95_ms']:.0f} ms, {row['queries']} q"
    return (row or {}).get('state', 'NOT RUN')


def _run_conditions(key, d):
    m = d['meta']
    return (f"- {key[1]} {key[0]}: {m['date']}, commit `{str(m['commit'])[:9]}`, {m['database']}, "
            f"{m.get('cpus')} CPUs, load average at start {m['load_average_start'][0]:.1f}")


def summarize(out_dir):
    """docs/optimization/SCALE.md: p50 / p95 / queries per page for every tier and engine found in out_dir; a
    tier and engine with no result file is listed as NOT RUN."""
    docs = _load_results(out_dir)
    cols = [(t, e) for e in ('sqlite', 'mariadb') for t in sorted(bench_profiles.TIERS, key=int)]
    labels = _labels_in(docs)
    lines = ['# Scale acceptance results (153.150)', '',
             'Generated by `python scripts/bench/scale_acceptance.py --summary` from the per-run files in '
             '`docs/optimization/scale/` (full tables, machine and dataset per run are in the `.md` next to each '
             '`.json`). Cells show p50 / p95 ms and the query count. NOT RUN means no result file exists for that '
             'tier and engine.', '', '| Page | ' + ' | '.join(f'{e} {t}' for t, e in cols) + ' |',
             '|---|' + '---|' * len(cols)]
    for label in labels:
        cells = [_summary_cell(docs.get(key), label) for key in cols]
        lines.append(f'| {label} | ' + ' | '.join(cells) + ' |')
    lines += ['', 'Run conditions per column:', '']
    lines += [_run_conditions(key, docs[key]) for key in cols if docs.get(key)]
    (pathlib.Path(out_dir).parent / 'SCALE.md').write_text('\n'.join(lines) + '\n')


def _prepare_sqlite(args, profile):
    """(db, marker, engine) for a guarded SQLite benchmark database, seeded first when --seed is given."""
    db = pathlib.Path(args.sqlite)
    if args.seed:
        cmd = [sys.executable, str(ROOT / 'scripts' / 'bench' / 'endpoint_dataset.py'), str(db),
               '--profile', profile]
        if pathlib.Path(args.template).is_file():
            cmd += ['--template', args.template]
        subprocess.run(cmd, check=True)
    db, marker = bench_profiles.check_bench_db(db, args.confirmed)
    import dashboard_bench
    dashboard_bench.setup(db)
    return db, marker, 'sqlite'


def _prepare_mariadb(args, profile, prof):
    """(db, marker, engine) for the guarded scratch MariaDB database, seeded first when --seed is given."""
    bench_profiles.check_scratch_server(os.environ.get('BENCH_MYSQL_NAME', ''),
                                        os.environ.get('BENCH_MYSQL_HOST', '127.0.0.1'), args.confirmed)
    configure_mysql(args.confirmed)
    counts = seed_mysql(profile) if args.seed else {}
    prepare_django_mysql(profile)
    db = pathlib.Path(os.environ['BENCH_MYSQL_NAME'])
    marker = {'profile': profile, 'requested': prof, 'counts': counts or None}
    return db, marker, 'mariadb'


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--summary', action='store_true', help='rebuild docs/optimization/SCALE.md from --out-dir and exit')
    ap.add_argument('--tier', choices=sorted(bench_profiles.TIERS))
    ap.add_argument(bench_profiles.CONFIRM_FLAG, dest='confirmed', action='store_true')
    eng = ap.add_mutually_exclusive_group()
    eng.add_argument('--sqlite', metavar='DB', help='disposable SQLite benchmark database (see endpoint_dataset.py)')
    eng.add_argument('--mysql', action='store_true', help='scratch MariaDB database from BENCH_MYSQL_* variables')
    ap.add_argument('--seed', action='store_true', help='create the dataset first (SQLite: new file; MariaDB: empty db)')
    ap.add_argument('--runs', type=int, default=20)
    ap.add_argument('--out-dir', default=str(DEFAULT_OUT))
    ap.add_argument('--template', default='/var/tmp/clientst0r-opt-bench/migrated.template')
    args = ap.parse_args(argv)
    if args.summary:
        return summarize(args.out_dir)
    if not args.tier or not (args.sqlite or args.mysql):
        ap.error('--tier and one of --sqlite / --mysql are required')
    profile = bench_profiles.TIERS[args.tier]
    prof = bench_profiles.PROFILES[profile]
    out_dir = pathlib.Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.sqlite:
        db, marker, engine = _prepare_sqlite(args, profile)
    else:
        db, marker, engine = _prepare_mariadb(args, profile, prof)
    import endpoint_bench
    doc = endpoint_bench.run_endpoints(db, marker, args.runs, labels=endpoint_bench.SCALE_LABELS)
    doc['meta'].update(tier=args.tier, engine=engine, date=datetime.datetime.now(datetime.timezone.utc).astimezone().date().isoformat(),
                       requested=prof)
    stem = f'tier{args.tier}-{engine}'
    (out_dir / f'{stem}.json').write_text(json.dumps(doc, indent=1, default=str) + '\n')
    (out_dir / f'{stem}.md').write_text(render_markdown(doc))
    print(f'wrote {out_dir / stem}.json and .md', flush=True)
    bad = [r['label'] for r in doc['endpoints'] if r.get('state') != 'MEASURED']
    if bad:
        print('NOT MEASURED (state other than MEASURED):', ', '.join(bad), flush=True)
    return doc


if __name__ == '__main__':
    main()
