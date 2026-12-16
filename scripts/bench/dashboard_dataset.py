"""Isolated benchmark datasets for the dashboard (audit 2026-12-16, Phase 4).

Builds a NEW SQLite database with N client organizations and records in
proportion, for measuring the dashboard (scripts/bench/dashboard_bench.py):

    nice -n 10 python scripts/bench/dashboard_dataset.py /var/tmp/clientst0r-bench/c100/demo.sqlite3 --clients 100

Per client (deterministic, fixed seed):
  * the scale dataset of scripts/ux/seed_scale.py (contacts, endpoints with
    RMM device rows, tickets with comments and time entries, documents, vault
    entries, contracts, quotes, charges, invoices) at dashboard ratios:
    4 endpoints, 6 tickets, 2 contacts, 1 document, 1 credential, 1 invoice;
  * its sites (about 1.5 per client), 90 % with coordinates spread over the
    continental US, 10 % without (the map's "missing coordinates" count);
  * a WAN link on 40 % of sites, mostly up and checked recently, some down,
    under maintenance, erroring or stale;
  * 2 endpoints per site placed at the site (asset <-> location relationship),
    RMM device rows online / offline with fresh or stale data, active RMM
    alerts on 4 % of devices; open tickets linked to a site (Ticket.site);
  * one website monitor (up, mostly; some down / warning);
  * a customer health snapshot computed by the real scorer
    (health_score.scoring.compute_and_save) for every client.
Integration connections (install-wide, not per client): an active RMM
connection that synced, a PSA connection whose last sync failed, an inactive
one; their stored health only (no outbound call is ever made).

Safety (from seed_scale.check_target): the target must be a new or empty
file under /var/tmp or a Claude scratchpad, never the production database;
settings are scripts/demo/demo_settings.py (throwaway keys, the deployment's
.env is never read).
"""
from __future__ import annotations

import argparse
import os
import pathlib
import random
import sys
import time
from datetime import timedelta

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / 'scripts' / 'demo'), str(ROOT / 'scripts' / 'ux')]

import seed_scale  # noqa: E402  (pure until generate() runs)

SEED = 20261216


def counts_for(clients):
    n = int(clients)
    return dict(customers=n, endpoints=4 * n, tickets=6 * n, documents=n + len(seed_scale.KB_TOPICS),
                credentials=n, contacts=2 * n, invoices=n)


def _coords(rng, i):
    # Continental US box, clustered loosely around six metro areas so that
    # marker clustering has something realistic to do.
    centres = [(39.96, -83.0), (43.61, -116.2), (43.66, -70.26), (47.25, -122.44), (30.27, -97.74),
               (46.78, -92.1), (41.88, -87.63), (33.75, -84.39), (39.74, -104.99), (34.05, -118.24)]
    if rng.random() < 0.7:
        lat, lng = centres[i % len(centres)]
        return round(lat + rng.gauss(0, 0.6), 6), round(lng + rng.gauss(0, 0.8), 6)
    return round(rng.uniform(25.5, 48.5), 6), round(rng.uniform(-123.5, -70.5), 6)


def extras(rng, log=print):
    """Dashboard-specific records on top of the scale dataset."""
    from decimal import Decimal

    from django.db import transaction
    from django.utils import timezone

    from assets.models import Asset, Relationship
    from core.models import Organization
    from integrations.models import PSAConnection, RMMAlert, RMMConnection, RMMDevice
    from locations.models import WAN, Location
    from monitoring.models import WebsiteMonitor
    from psa.models import Ticket

    now = timezone.now()
    msp = Organization.objects.get(name='Scale MSP Services')
    t0 = time.perf_counter()

    # -- coordinates ------------------------------------------------------
    locs = list(Location.objects.exclude(organization=msp).order_by('id'))
    for i, loc in enumerate(locs):
        if i % 10 == 9:
            continue  # 10 % without coordinates
        lat, lng = _coords(rng, i)
        loc.latitude, loc.longitude = Decimal(str(lat)), Decimal(str(lng))
        if i % 23 == 0:
            loc.is_primary = True
    Location.objects.bulk_update(locs, ['latitude', 'longitude', 'is_primary'], batch_size=1000)
    log(f'  sites {len(locs)} ({sum(1 for x in locs if x.latitude is not None)} with coordinates)')

    # -- WAN links -----------------------------------------------------------
    wans = []
    for i, loc in enumerate(locs):
        if rng.random() >= 0.4:
            continue
        roll = rng.random()
        status, alert, result, checked = 'active', 'up', 'up', now - timedelta(minutes=rng.randint(1, 9))
        if roll < 0.04:
            status, alert, result = 'down', 'down', 'down'
        elif roll < 0.07:
            status = 'maintenance'
        elif roll < 0.10:
            result = 'error'
        elif roll < 0.16:
            checked = now - timedelta(hours=rng.randint(2, 48))  # stale
        wans.append(WAN(location=loc, organization_id=loc.organization_id, name=f'{loc.name} fibre',
                        wan_type='fiber', isp_name='Example ISP', monitoring_enabled=True,
                        monitor_target=f'192.0.2.{i % 250 + 1}', monitor_interval_minutes=5, status=status,
                        alert_state=alert, last_check_result=result, last_checked_at=checked))
    seed_scale._bulk(WAN, wans)
    log(f'  WAN links {len(wans)}')

    # -- integration connections (stored health only) ----------------------
    rmm = RMMConnection.objects.filter(organization=msp).first()
    if rmm is not None:
        rmm.is_active, rmm.sync_enabled = True, True
        rmm.last_sync_at, rmm.last_sync_status = now - timedelta(minutes=12), 'success'
        rmm.save(update_fields=['is_active', 'sync_enabled', 'last_sync_at', 'last_sync_status'])
    RMMConnection.objects.create(organization=msp, provider_type='ninjaone', name='Scale RMM (off)',
                                 base_url='https://rmm2.scale.example', is_active=False, sync_enabled=False)
    PSAConnection.objects.create(organization=msp, provider_type='connectwise_manage', name='Scale PSA',
                                 base_url='https://psa.scale.example', is_active=True, sync_enabled=True,
                                 last_sync_at=now - timedelta(hours=3), last_sync_status='error',
                                 last_error='Synthetic: the provider answered 503.')

    # -- devices placed at sites, their freshness, alerts -----------------
    assets_by_org = {}
    for aid, oid in Asset.objects.exclude(organization=msp).order_by('id').values_list('id', 'organization_id'):
        assets_by_org.setdefault(oid, []).append(aid)
    rels, used = [], {}
    for loc in locs:
        pool = assets_by_org.get(loc.organization_id) or []
        k = used.get(loc.organization_id, 0)
        for aid in pool[k:k + 2]:
            rels.append(Relationship(organization_id=loc.organization_id, source_type='asset', source_id=aid,
                                     target_type='location', target_id=loc.pk, relation_type='related'))
        used[loc.organization_id] = k + 2
    seed_scale._bulk(Relationship, rels)
    devs = list(RMMDevice.objects.order_by('id'))
    for d in devs:
        d.is_online = rng.random() < 0.82
        d.data_refreshed_at = now - (timedelta(minutes=rng.randint(1, 50)) if rng.random() < 0.9
                                     else timedelta(days=rng.randint(2, 20)))
    RMMDevice.objects.bulk_update(devs, ['is_online', 'data_refreshed_at'], batch_size=1000)
    alerts = []
    for d in devs:
        if rng.random() < 0.04:
            alerts.append(RMMAlert(organization_id=d.organization_id, connection_id=d.connection_id, device=d,
                                   external_id=f'scale-alert-{d.pk}', alert_type='performance',
                                   message='Synthetic: CPU above threshold for 15 minutes.',
                                   severity=rng.choice(('critical', 'error', 'warning', 'info')),
                                   status='active', triggered_at=now - timedelta(hours=rng.randint(1, 72))))
    seed_scale._bulk(RMMAlert, alerts)
    log(f'  site placements {len(rels)}, rmm devices {len(devs)}, active rmm alerts {len(alerts)}')

    # -- open tickets about a site -----------------------------------------
    sites_by_org = {}
    for loc in locs:
        sites_by_org.setdefault(loc.organization_id, []).append(loc.pk)
    open_t = list(Ticket.objects.exclude(status__is_terminal=True).only('id', 'organization_id', 'site_id'))
    linked = []
    for t in open_t:
        s = sites_by_org.get(t.organization_id)
        if s and rng.random() < 0.35:
            t.site_id = rng.choice(s)
            linked.append(t)
    Ticket.objects.bulk_update(linked, ['site'], batch_size=1000)
    log(f'  open tickets {len(open_t)}, linked to a site {len(linked)}')

    # -- website monitors ------------------------------------------------------
    mons = []
    for o in Organization.objects.exclude(pk=msp.pk).order_by('id').only('id', 'slug'):
        roll = rng.random()
        status = 'down' if roll < 0.03 else ('warning' if roll < 0.08 else 'active')
        mons.append(WebsiteMonitor(organization_id=o.pk, name='Website', url=f'https://{o.slug}.example',
                                   status=status, alert_state='down' if status == 'down' else 'up',
                                   last_checked_at=now - timedelta(minutes=rng.randint(1, 50)),
                                   last_status_code=200 if status != 'down' else 503,
                                   last_response_time_ms=rng.randint(80, 900)))
    seed_scale._bulk(WebsiteMonitor, mons)
    log(f'  website monitors {len(mons)}')

    # -- customer health (the real scorer) -------------------------------
    from health_score import scoring
    done = 0
    t1 = time.perf_counter()
    for o in Organization.objects.exclude(pk=msp.pk).order_by('id').iterator(chunk_size=500):
        with transaction.atomic():
            scoring.compute_and_save(o, now=now)
        done += 1
        if done % 1000 == 0:
            log(f'    health snapshots {done} ({time.perf_counter() - t1:.0f}s)')
    log(f'  health snapshots {done} in {time.perf_counter() - t1:.0f}s')
    return {'sites': len(locs), 'wans': len(wans), 'placements': len(rels), 'rmm_alerts': len(alerts),
            'site_tickets': len(linked), 'monitors': len(mons), 'health_snapshots': done,
            'extras_seconds': round(time.perf_counter() - t0, 1)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('db', help='path of the NEW SQLite database (under /var/tmp or the scratchpad)')
    ap.add_argument('--clients', type=int, required=True)
    ap.add_argument('--template', help='a migrated empty database to start from (seed_scale --save-template)')
    ap.add_argument('--save-template', help='after migrating, also save the empty migrated database here')
    args = ap.parse_args(argv)
    path = seed_scale.check_target(args.db)
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chdir(ROOT)
    os.environ['DEMO_DIR'] = str(path.parent)
    os.environ['DJANGO_SETTINGS_MODULE'] = 'demo_settings'
    import django
    django.setup()
    from django.conf import settings
    from django.core.management import call_command
    from django.db import connections
    from django.db.backends.signals import connection_created

    settings.DATABASES['default']['NAME'] = str(path)
    connections['default'].settings_dict['NAME'] = str(path)

    def fast(sender, connection, **kw):
        if connection.vendor == 'sqlite':
            connection.cursor().execute('PRAGMA synchronous=OFF')
            connection.cursor().execute('PRAGMA journal_mode=MEMORY')
    connection_created.connect(fast)

    t0 = time.perf_counter()
    import sqlite3
    if args.template:
        src = sqlite3.connect(f'file:{args.template}?mode=ro', uri=True)
        dst = sqlite3.connect(str(path))
        src.backup(dst)
        dst.close()
        src.close()
    call_command('migrate', interactive=False, verbosity=0)
    if args.save_template:
        connections.close_all()
        s2, d2 = sqlite3.connect(str(path)), sqlite3.connect(args.save_template)
        s2.backup(d2)
        d2.close()
        s2.close()
    print(f'migrated in {time.perf_counter() - t0:.0f}s', flush=True)
    call_command('psa_seed_defaults', verbosity=0)
    counts = counts_for(args.clients)
    print('plan', counts, flush=True)
    result = seed_scale.generate(counts, with_rmm=True, seed=SEED)
    result.update(extras(random.Random(SEED + 1)))
    # Fold the WAL and the free pages so the file is a fair, compact baseline.
    connections.close_all()
    con = sqlite3.connect(str(path))
    con.execute('PRAGMA journal_mode=DELETE')
    con.execute('ANALYZE')
    con.close()
    result['total_seconds'] = round(time.perf_counter() - t0, 1)
    result['size_mb'] = round(path.stat().st_size / 1e6, 1)
    print('counts', result, flush=True)
    return result


if __name__ == '__main__':
    main()
