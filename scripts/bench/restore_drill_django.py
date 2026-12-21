"""Django-side steps of the timed restore drill (roadmap 59.13), run by scripts/bench/restore_drill.py in a separate
process per install, with ``DJANGO_SETTINGS_MODULE=restore_drill_settings`` and ``DRILL_INSTALL`` set:

    python scripts/bench/restore_drill_django.py prepare-source DRILL_DIR [--media-mb N] [--v3-entries N]
    python scripts/bench/restore_drill_django.py snapshot OUT.json         row counts of every table
    python scripts/bench/restore_drill_django.py verify-target DRILL_DIR OUT.json

prepare-source adds what the scale dataset (endpoint_dataset.py) does not have to the SOURCE install: synthetic
uploaded files with Attachment rows, a vault root key file with an offline recovery kit, vault entries sealed under
that root key (envelope v3, next to the dataset's legacy entries under APP_MASTER_KEY), and the off-host backup set up
with a mounted-directory destination, as an administrator does on the Off-host Backups page. The escrowed secrets
(the install's keys, the backup key, the recovery kit and its passphrase) go to DRILL_DIR/escrow, the stand-in for the
operator's password manager. Expected values for verification (vault digests, uploaded-file checksums) go to
DRILL_DIR/expected.json: SHA-256 digests only, never the synthetic secrets themselves.

All data is synthetic; both installs are disposable directories checked by restore_drill_guard.
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import random
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT), str(HERE)]

import restore_drill_guard as G  # noqa: E402  (pure)

LEGACY_SAMPLE = 200
SEED = 20261221
SUPERUSER = 'scale.super'
MSP_NAME = 'Scale MSP Services'


def _setup():
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'restore_drill_settings')
    import django
    django.setup()


def _digest(pk, value):
    return hashlib.sha256(f'{pk}:{value}'.encode()).hexdigest()


# ---------------------------------------------------------------------------
# source preparation
# ---------------------------------------------------------------------------

def _file_sizes(total_bytes, rng):
    """Sizes of synthetic uploads adding up to about total_bytes: mostly 20 KB-1 MB, some 1-8 MB."""
    sizes, left = [], total_bytes
    while left > 0:
        n = rng.randint(20_000, 1_000_000) if rng.random() < 0.85 else rng.randint(1_000_000, 8_000_000)
        n = min(n, left)
        sizes.append(n)
        left -= n
    return sizes


def add_media(media_mb, log=print):
    """Synthetic uploaded files (random bytes: like PDFs, images and Office files they do not compress) attached to
    assets across all customers, with Attachment rows pointing at them."""
    from django.conf import settings

    from assets.models import Asset
    from core.models import Organization
    from files.models import Attachment
    rng = random.Random(SEED)
    msp = Organization.objects.get(name=MSP_NAME)
    assets = list(Asset.objects.exclude(organization=msp).order_by('pk').values_list('pk', 'organization_id'))
    media = pathlib.Path(settings.MEDIA_ROOT)
    rows = []
    for i, size in enumerate(_file_sizes(media_mb * 1_000_000, rng)):
        asset_pk, org_id = assets[(i * 7919) % len(assets)]
        rel = f'{org_id}/asset/{asset_pk}/drill-{i:06d}.bin'
        path = media / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(os.urandom(size))
        rows.append(Attachment(organization_id=org_id, entity_type='asset', entity_id=asset_pk, file=rel,
                               original_filename=f'synthetic-{i:06d}.bin', file_size=size,
                               content_type='application/octet-stream', description='Restore drill upload.'))
    Attachment.objects.bulk_create(rows, batch_size=500)
    log(f'  uploaded files: {len(rows)}, {sum(r.file_size for r in rows) / 1e6:.0f} MB')
    return len(rows)


def init_root_key(escrow, log=print):
    """vault_keys init, then export the offline recovery kit to the escrow directory (passphrase file 0600)."""
    import secrets

    from django.core.management import call_command
    passphrase = escrow / 'kit-passphrase.txt'
    G.write_private(passphrase, secrets.token_urlsafe(24) + '\n')
    call_command('vault_keys', 'init', stdout=_Null())
    call_command('vault_keys', 'export-recovery-kit', '--out', str(escrow / 'root-kit.json'),
                 '--passphrase-file', str(passphrase), stdout=_Null())
    log('  vault root key file created, recovery kit exported')


class _Null:
    def write(self, *_a, **_k):
        pass

    def flush(self):
        pass


def add_envelope_entries(per_customer, log=print):
    """Vault entries sealed under the root key (envelope v3): new writes switched on as the vault migration does."""
    from core.models import Organization
    from vault.models import Password
    from vault.models_keystore import VaultCryptoState
    state = VaultCryptoState.load()
    state.envelope_writes = True
    state.save()
    rng = random.Random(SEED + 2)
    made = []
    for org in Organization.objects.exclude(name=MSP_NAME).order_by('pk'):
        for j in range(per_customer):
            secret = f'Drill-{rng.randint(10 ** 9, 10 ** 10 - 1)}'
            p = Password(title=f'Drill envelope entry {j + 1}', organization=org, username=f'drill_{j + 1}')
            p.set_password(secret)
            p.save()
            made.append((p.pk, secret))
    log(f'  envelope v3 vault entries: {len(made)}')
    return made


def vault_digests(v3_made):
    """{pk: digest} for a fixed sample of legacy entries (read back now, under this install's keys) and every
    envelope entry made by the drill."""
    from vault.models import Password
    out = {str(pk): _digest(pk, secret) for pk, secret in v3_made}
    v3 = {pk for pk, _ in v3_made}
    legacy = Password.objects.exclude(pk__in=v3).order_by('pk')[:LEGACY_SAMPLE]
    for p in legacy:
        out[str(p.pk)] = _digest(p.pk, p.get_password())
    return out, len(legacy)


def setup_offhost(drill, escrow, log=print):
    """Off-host backup to a mounted directory (DRILL_DIR/offhost), key generated, escrowed and confirmed."""
    from django.utils import timezone

    from core.models import OffhostBackupConfig
    from core.offhost_backup import crypto
    dest = drill / 'offhost'
    dest.mkdir(mode=0o700, exist_ok=True)
    key = crypto.generate_key()
    G.write_private(escrow / 'backup-key.txt', key + '\n')
    cfg = OffhostBackupConfig.get()
    cfg.destination_type = cfg.DEST_LOCAL
    cfg.local_path = str(dest)
    cfg.backup_key = key
    cfg.backup_key_fingerprint = crypto.key_fingerprint(key)
    cfg.backup_key_created_at = cfg.backup_key_acknowledged_at = timezone.now()
    cfg.enabled = True
    cfg.save()
    log(f'  off-host backup: mounted directory {dest}, key {cfg.backup_key_fingerprint}')


def prepare_source(drill, media_mb, v3_per_customer):
    _setup()
    drill = G.check_drill_dir(drill, confirmed=True)
    escrow = drill / 'escrow'
    escrow.mkdir(mode=0o700, exist_ok=True)
    t0 = time.perf_counter()
    files = add_media(media_mb)
    init_root_key(escrow)
    made = add_envelope_entries(v3_per_customer)
    digests, legacy_n = vault_digests(made)
    setup_offhost(drill, escrow)
    from django.conf import settings
    expected = {'vault_digests': digests, 'vault_legacy_sampled': legacy_n, 'vault_v3_made': len(made),
                'media_checksums': G.tree_checksums(settings.MEDIA_ROOT), 'media_files': files,
                'prepare_seconds': round(time.perf_counter() - t0, 1)}
    (drill / 'expected.json').write_text(json.dumps(expected, indent=1) + '\n', encoding='utf-8')
    print(json.dumps({k: v for k, v in expected.items() if not isinstance(v, dict)}), flush=True)


# ---------------------------------------------------------------------------
# row counts
# ---------------------------------------------------------------------------

def table_counts():
    from django.db import connection
    with connection.cursor() as cur:
        names = sorted(connection.introspection.table_names(cur))
        qn = connection.ops.quote_name
        out = {}
        for t in names:
            cur.execute(f'SELECT COUNT(*) FROM {qn(t)}')  # nosec B608 -- table names from introspection
            out[t] = cur.fetchone()[0]
    return out


def snapshot(out_path):
    _setup()
    pathlib.Path(out_path).write_text(json.dumps(table_counts(), indent=1, sort_keys=True) + '\n')


# ---------------------------------------------------------------------------
# target verification
# ---------------------------------------------------------------------------

def check_vault(expected):
    """Decrypt every sampled entry in the restored database and compare its digest."""
    from vault.models import Password
    want = expected['vault_digests']
    bad, ok = [], 0
    for p in Password.objects.filter(pk__in=[int(k) for k in want]):
        try:
            same = _digest(p.pk, p.get_password()) == want[str(p.pk)]
        except Exception as e:  # noqa: BLE001  any decryption error is a failed check
            bad.append(f'{p.pk}: {e.__class__.__name__}')
            continue
        ok += same
        if not same:
            bad.append(f'{p.pk}: value differs')
    found = Password.objects.filter(pk__in=[int(k) for k in want]).count()
    if found != len(want):
        bad.append(f'{len(want) - found} sampled entries missing')
    from vault.crypto import CRYPTO_VERSION_ENVELOPE
    v3 = Password.objects.filter(pk__in=[int(k) for k in want], crypto_version=CRYPTO_VERSION_ENVELOPE).count()
    return {'sampled': len(want), 'decrypted_ok': ok, 'envelope_v3': v3, 'legacy': found - v3,
            'failures': bad[:20], 'ok': not bad and ok == len(want)}


def check_attachments(expected):
    """Every Attachment row's file exists in the restored MEDIA_ROOT with the source checksum."""
    from django.conf import settings

    from files.models import Attachment
    sums = expected['media_checksums']
    media = pathlib.Path(settings.MEDIA_ROOT)
    bad = []
    rows = list(Attachment.objects.values_list('file', flat=True))
    for rel in rows:
        p = media / rel
        if not p.is_file():
            bad.append(f'{rel}: missing')
        elif rel in sums and G.file_sha256(p) != sums[rel]:
            bad.append(f'{rel}: checksum differs')
    return {'attachments': len(rows), 'failures': bad[:20], 'ok': not bad}


def keystore_status():
    from vault import keystore
    keystore.clear_cache()
    s = keystore.status()
    return {'mode': s['mode'], 'present_kids': s['present_kids'], 'referenced_kids': s['referenced_kids'],
            'problems': s['problems'], 'ok': s['mode'] == 'ready'}


def make_session():
    """A signed-in session for the synthetic superuser (as the benchmarks do), for the HTTP checks."""
    from django.contrib.auth import get_user_model
    from django.contrib.sessions.backends.db import SessionStore

    from core.models import Organization
    user = get_user_model().objects.get(username=SUPERUSER)
    org = Organization.objects.exclude(name=MSP_NAME).order_by('pk').first()
    st = SessionStore()
    st['_auth_user_id'] = str(user.pk)
    st['_auth_user_backend'] = 'django.contrib.auth.backends.ModelBackend'
    st['_auth_user_hash'] = user.get_session_auth_hash()
    st['current_organization_id'] = st['organization_id'] = org.pk
    st.create()
    return {'session_key': st.session_key, 'pages': sample_pages(org)}


def sample_pages(org):
    """(label, path) of the pages fetched through the started application after the restore."""
    from django.urls import reverse

    from assets.models import Asset
    from psa.models import Ticket
    from vault.models import Password
    asset = Asset.objects.filter(organization=org).order_by('pk').first()
    pw = Password.objects.filter(organization=org).order_by('pk').first()
    ticket = Ticket.objects.filter(organization=org).order_by('-created_at').first()
    return [('dashboard', reverse('core:dashboard')),
            ('customer detail', reverse('accounts:organization_detail', args=[org.pk])),
            ('asset detail (with restored uploads)', reverse('assets:asset_detail', args=[asset.pk])),
            ('vault list', reverse('vault:password_list')),
            ('vault entry', reverse('vault:password_detail', args=[pw.pk])),
            ('ticket list', reverse('psa:ticket_list')),
            ('ticket detail', reverse('psa:ticket_detail', args=[ticket.ticket_number]))]


def vault_probe(drill, out_path):
    """check_vault on its own: run before the root key file is restored, to show what the database alone opens."""
    _setup()
    drill = G.check_drill_dir(drill, confirmed=True)
    expected = json.loads((drill / 'expected.json').read_text())
    pathlib.Path(out_path).write_text(json.dumps(check_vault(expected), indent=1) + '\n')


def fingerprints(manifest_path, out_path):
    """Procedure step 5: the archive manifest's key fingerprints against the keys now in this install's .env."""
    _setup()
    from core.upgrade.snapshot import REQUIRED_KEYS, _setting_or_env, key_fingerprint
    want = json.loads(pathlib.Path(manifest_path).read_text()).get('key_fingerprints') or {}
    have = {k: key_fingerprint(k, _setting_or_env(k)) for k in REQUIRED_KEYS}
    mismatched = [k for k in REQUIRED_KEYS if want.get(k) != have[k]]
    pathlib.Path(out_path).write_text(json.dumps({'checked': list(REQUIRED_KEYS), 'mismatched': mismatched}))


def _copy_template(template):
    """SQLite seeding only: start from a migrated empty database (seed_scale --save-template), read with the backup
    API; migrate then adds whatever is newer. Saves the slow first migrate; the restore never uses it."""
    import sqlite3

    from django.conf import settings
    dst_path = settings.DATABASES['default']['NAME']
    src = sqlite3.connect(f'file:{template}?mode=ro', uri=True)
    dst = sqlite3.connect(str(dst_path))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def seed(profile, out_path, template=None):
    """The 153.150 scale dataset (scale_acceptance.seed_mysql: migrate, seed_scale.generate, dashboard extras, portal
    users), in this install's database, which must be empty."""
    _setup()
    from django.db import connection
    if connection.vendor == 'sqlite' and template:
        _copy_template(template)
    if connection.vendor == 'sqlite':
        from django.db.backends.signals import connection_created

        def fast(sender, connection, **kw):   # seeding only; the restore uses the production settings
            connection.cursor().execute('PRAGMA synchronous=OFF')
        connection_created.connect(fast)
    sys.path[:0] = [str(ROOT / 'scripts' / 'demo'), str(ROOT / 'scripts' / 'ux')]
    import scale_acceptance
    result = scale_acceptance.seed_mysql(profile)
    pathlib.Path(out_path).write_text(json.dumps(result, indent=1, default=str) + '\n')


def verify_target(drill, out_path):
    _setup()
    drill = G.check_drill_dir(drill, confirmed=True)
    expected = json.loads((drill / 'expected.json').read_text())
    t0 = time.perf_counter()
    result = {'row_counts': table_counts()}
    result['vault'] = check_vault(expected)
    result['attachments'] = check_attachments(expected)
    result['keystore'] = keystore_status()
    result['http_context'] = make_session()
    result['seconds'] = round(time.perf_counter() - t0, 2)
    pathlib.Path(out_path).write_text(json.dumps(result, indent=1, sort_keys=True) + '\n')


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    sub = ap.add_subparsers(dest='step', required=True)
    p = sub.add_parser('prepare-source')
    p.add_argument('drill')
    p.add_argument('--media-mb', type=int, default=1024)
    p.add_argument('--v3-per-customer', type=int, default=1)
    p = sub.add_parser('snapshot')
    p.add_argument('out')
    p = sub.add_parser('seed')
    p.add_argument('profile')
    p.add_argument('out')
    p.add_argument('--template')
    p = sub.add_parser('vault-probe')
    p.add_argument('drill')
    p.add_argument('out')
    p = sub.add_parser('fingerprints')
    p.add_argument('manifest')
    p.add_argument('out')
    p = sub.add_parser('verify-target')
    p.add_argument('drill')
    p.add_argument('out')
    a = ap.parse_args(argv)
    if a.step == 'prepare-source':
        prepare_source(a.drill, a.media_mb, a.v3_per_customer)
    elif a.step == 'snapshot':
        snapshot(a.out)
    elif a.step == 'seed':
        seed(a.profile, a.out, a.template)
    elif a.step == 'vault-probe':
        vault_probe(a.drill, a.out)
    elif a.step == 'fingerprints':
        fingerprints(a.manifest, a.out)
    else:
        verify_target(a.drill, a.out)


if __name__ == '__main__':
    main()
