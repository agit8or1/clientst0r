"""Synthetic benchmark databases for the endpoint benchmark (roadmap 153.3).

Builds a NEW SQLite database for one profile and marks it as a disposable
benchmark database, for scripts/bench/endpoint_bench.py:

    nice -n 10 /home/administrator/venv/bin/python scripts/bench/endpoint_dataset.py \\
        /var/tmp/clientst0r-opt-bench/small/bench.sqlite3 --profile small \\
        [--template /var/tmp/clientst0r-opt-bench/migrated.template]

Profiles (bench_profiles.PROFILES): customers / assets / technicians / tickets
  small        25 /     500 /   5 /    10,000
  medium      100 /   5,000 /  25 /   100,000
  large       500 /  25,000 / 100 /   500,000   (defined; not run on the 31 GB development host so far)
  enterprise 1000 / 100,000 / 250 / 1,000,000   (defined; not run: SQLite file and seed time out of scope)

The records come from scripts/ux/seed_scale.py (customers, sites, contacts,
assets with RMM device rows, documents and the knowledge base, vault entries,
contracts, quotes, charges, invoices, tickets with 2-6 comments and 0-3 time
entries each) and the dashboard extras of scripts/bench/dashboard_dataset.py
(site coordinates, WAN links, RMM alerts, website monitors, customer health
snapshots). On top: one portal user (a customer contact with portal access to
the first customer) and memberships of one all-customer technician in every
customer (the mobile API lists only member customers). Fixed seeds, so a profile is reproducible.

Everything is invented (.example domains, RFC 1918 / 192.0.2.x addresses,
placeholder secrets, unusable passwords). Safety: seed_scale.check_target (a
new or empty file under /var/tmp or the temporary directory (TMPDIR), never the production
database); demo settings (throwaway keys, the deployment's .env is never
read). On success the marker file <db>.bench.json is written next to the
database; endpoint_bench.py refuses a database without it.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import random
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / 'scripts' / 'demo'), str(ROOT / 'scripts' / 'ux'),
                str(ROOT / 'scripts' / 'bench')]

import bench_profiles  # noqa: E402  (pure)
import seed_scale  # noqa: E402  (pure until generate() runs)

SEED = 20261217
PORTAL_USERNAME = 'bench.portal'


def add_portal_user(log=print):
    from django.contrib.auth import get_user_model

    from accounts.models import Membership, Role, RoleTemplate
    from accounts.portal_access import ADDON_FLAGS
    from core.models import Organization
    from psa.models import ClientPSASettings

    msp = Organization.objects.get(name='Scale MSP Services')
    org = Organization.objects.exclude(pk=msp.pk).order_by('pk').first()
    ClientPSASettings.objects.update_or_create(organization=org, defaults={'enabled': True, 'portal_enabled': True})
    User = get_user_model()
    u, _ = User.objects.get_or_create(username=PORTAL_USERNAME,
                                      defaults={'email': f'portal@{org.slug}.example', 'first_name': 'Pat',
                                                'last_name': 'Portal'})
    u.set_unusable_password()
    u.save()
    m, _ = Membership.objects.get_or_create(user=u, organization=org,
                                            defaults={'role': Role.READONLY, 'is_active': True})
    for key in ADDON_FLAGS:
        rt = RoleTemplate.objects.filter(seed_key=key, organization__isnull=True).first()
        if rt is not None:
            m.additional_roles.add(rt)
    log(f'  portal user {u.username} on organization {org.pk}')
    return org.pk


def add_portal_users(count, log=print):
    """Portal sign-ins for the first `count` customers beyond the first (bench.portal0001 ...), each a read-only
    member with the portal add-ons, so the portal is measured with many portal users (153.150). Unusable passwords."""
    from django.contrib.auth import get_user_model

    from accounts.models import Membership, Role, RoleTemplate
    from accounts.portal_access import ADDON_FLAGS
    from core.models import Organization
    from psa.models import ClientPSASettings

    msp = Organization.objects.get(name='Scale MSP Services')
    templates = [rt for rt in (RoleTemplate.objects.filter(seed_key=k, organization__isnull=True).first()
                               for k in ADDON_FLAGS) if rt is not None]
    User = get_user_model()
    made = 0
    for i, org in enumerate(Organization.objects.exclude(pk=msp.pk).order_by('pk')[1:count + 1], start=1):
        ClientPSASettings.objects.update_or_create(organization=org,
                                                   defaults={'enabled': True, 'portal_enabled': True})
        u, created = User.objects.get_or_create(username=f'bench.portal{i:04d}',
                                                defaults={'email': f'portal{i:04d}@{org.slug}.example'})
        if created:
            u.set_unusable_password()
            u.save()
        m, _ = Membership.objects.get_or_create(user=u, organization=org,
                                                defaults={'role': Role.READONLY, 'is_active': True})
        for rt in templates:
            m.additional_roles.add(rt)
        made += created
    log(f'  extra portal users: {made}')
    return made


MOBILE_USERNAME = 'scale.tech01'


def add_mobile_memberships(log=print):
    """The mobile API lists only customers the user is a member of (api_mobile.scoping): give the first
    all-customer technician an active Editor membership in every customer, as a field technician has."""
    from django.contrib.auth import get_user_model

    from accounts.models import Membership, Role
    from core.models import Organization
    user = get_user_model().objects.get(username=MOBILE_USERNAME)
    msp = Organization.objects.get(name='Scale MSP Services')
    n = 0
    for org in Organization.objects.exclude(pk=msp.pk).order_by('pk'):
        _m, created = Membership.objects.get_or_create(user=user, organization=org,
                                                       defaults={'role': Role.EDITOR, 'is_active': True})
        n += created
    log(f'  mobile memberships for {MOBILE_USERNAME}: {n}')
    return n


def upgrade(db):
    """Add what later versions of this script create to an existing marked benchmark database."""
    path, marker = bench_profiles.check_bench_db(db, True)
    os.chdir(ROOT)
    os.environ['DEMO_DIR'] = str(path.parent)
    os.environ['DJANGO_SETTINGS_MODULE'] = 'demo_settings'
    import django
    django.setup()
    from django.conf import settings
    from django.db import connections
    settings.DATABASES['default']['NAME'] = str(path)
    connections['default'].settings_dict['NAME'] = str(path)
    marker.setdefault('counts', {})['mobile_memberships'] = add_mobile_memberships()
    bench_profiles.marker_path(path).write_text(json.dumps(marker, indent=1, default=str) + '\n')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('db', help='path of the NEW SQLite database (under /var/tmp or the temporary directory (TMPDIR))')
    ap.add_argument('--profile', choices=sorted(bench_profiles.PROFILES))
    ap.add_argument('--upgrade', action='store_true',
                    help='add the newer records (mobile memberships) to an existing benchmark database')
    ap.add_argument('--template', help='a migrated empty database to start from (seed_scale --save-template)')
    ap.add_argument('--save-template', help='after migrating, also save the empty migrated database here')
    args = ap.parse_args(argv)
    if args.upgrade:
        return upgrade(args.db)
    if not args.profile:
        ap.error('--profile is required')
    path = seed_scale.check_target(args.db)
    prof = bench_profiles.PROFILES[args.profile]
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

    import dashboard_dataset
    import sqlite3
    t0 = time.perf_counter()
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
    counts = bench_profiles.seed_counts(args.profile)
    print('plan', counts, 'technicians', prof['technicians'], flush=True)
    result = seed_scale.generate(counts, with_rmm=True, seed=SEED, technicians=prof['technicians'])
    result.update(dashboard_dataset.extras(random.Random(SEED + 1)))
    result['portal_org_id'] = add_portal_user()
    result['mobile_memberships'] = add_mobile_memberships()
    if prof.get('portal_users'):
        result['extra_portal_users'] = add_portal_users(prof['portal_users'])
    connections.close_all()
    con = sqlite3.connect(str(path))
    con.execute('PRAGMA journal_mode=DELETE')
    con.execute('ANALYZE')
    con.execute('VACUUM')
    con.close()
    result['total_seconds'] = round(time.perf_counter() - t0, 1)
    result['size_mb'] = round(path.stat().st_size / 1e6, 1)
    marker = bench_profiles.marker_path(path)
    marker.write_text(json.dumps({'kind': bench_profiles.MARKER_KIND, 'profile': args.profile,
                                  'requested': prof, 'seed': SEED, 'counts': result}, indent=1, default=str) + '\n')
    print('counts', result, flush=True)
    print(f'marker {marker}', flush=True)
    return result


if __name__ == '__main__':
    main()
