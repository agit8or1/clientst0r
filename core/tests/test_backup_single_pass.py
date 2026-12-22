"""Single-pass verified restore of off-host archives (roadmap 59.21) and streamed
encryption of ``manage.py backup`` archives (roadmap 59.22).

Everything runs on scratch SQLite files and temporary directories; nothing
touches the production database, media or keys. Archives are built with the
product's own writers, then damaged on purpose (segments flipped, swapped,
dropped or appended; hostile tar members) to prove that nothing is handed to a
restore unless every check passed.
"""
import base64
import io
import json
import os
import stat
import tarfile
import tempfile
from pathlib import Path

from django.core.management import call_command, load_command_class
from django.core.management.base import CommandError
from django.test import SimpleTestCase, override_settings

from core import backup_crypto
from core.offhost_backup import archive as arc
from core.offhost_backup import crypto, service
from core.tests.test_offhost_backup import _Env

SEG = 1024
STEP = SEG + crypto.TAG


def _build(env, key, *, seg=SEG):
    """An off-host archive of the scratch install, written by write_archive."""
    staging = Path(tempfile.mkdtemp(dir=env.tmp.name))
    out = Path(env.tmp.name) / f'a-{os.urandom(4).hex()}.csbk'
    with open(out, 'wb') as f:
        w = crypto.EncryptingWriter(f, key, segment_size=seg)
        arc.write_archive(w, staging, media_root=str(env.media), sqlite_source=str(env.db))
        w.close()
    return out


def _plain(path, key):
    buf = io.BytesIO()
    with open(path, 'rb') as f:
        crypto.decrypt_stream(f, buf, key)
    return buf.getvalue()


def _encrypt(plain, key, path, seg=SEG):
    with open(path, 'wb') as f:
        w = crypto.EncryptingWriter(f, key, segment_size=seg)
        w.write(plain)
        w.close()
    return path


def _repack(plain, extra=(), drop=()):
    """The same tar.gz plus hostile members: (TarInfo, bytes or None)."""
    src = tarfile.open(fileobj=io.BytesIO(plain), mode='r:gz')
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode='w:gz') as dst:
        for m in src.getmembers():
            if m.name in drop:
                continue
            dst.addfile(m, src.extractfile(m) if m.isfile() else None)
        for info, data in extra:
            dst.addfile(info, io.BytesIO(data) if data is not None else None)
    return out.getvalue()


def _info(name, data=b'', kind=tarfile.REGTYPE, link=''):
    i = tarfile.TarInfo(name)
    i.type, i.size, i.linkname, i.mode = kind, len(data) if kind == tarfile.REGTYPE else 0, link, 0o600
    return i


class _Base(SimpleTestCase):
    def setUp(self):
        self.env = _Env()
        self.addCleanup(self.env.cleanup)
        self.key = crypto.generate_key()
        self.root = Path(self.env.tmp.name)

    def assert_nothing_extracted(self, dest, created=True):
        if created:
            self.assertFalse(dest.exists(), 'a destination created for the extraction is removed on failure')
        else:
            self.assertEqual(list(dest.iterdir()), [], 'nothing is left in a given empty directory')


class SinglePassExtractTests(_Base):
    """``check-archive --extract-to``: one read, every check, then the checked extraction."""

    def test_verified_extraction_is_kept_and_private(self):
        enc = _build(self.env, self.key)
        dest = self.root / 'restore'
        ok, checks, root = service.extract_verified(enc, self.key, dest)
        self.assertTrue(ok, checks)
        names = [c for c, _o, _d in checks]
        for name in ('download hash', 'decrypt', 'archive listing', 'manifest', 'checksums', 'database integrity',
                     'row counts'):
            self.assertIn(name, names)
        self.assertEqual(root, dest.absolute() / 'backup')
        self.assertEqual((root / 'media' / 'attachments' / 'a.txt').read_text(), 'attachment body')
        self.assertEqual((root / 'media' / 'logo.png').read_bytes(), (self.env.media / 'logo.png').read_bytes())
        self.assertTrue((root / 'database.sqlite3').is_file())
        self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((root / 'database.sqlite3').stat().st_mode), 0o600)
        self.assertEqual(sorted(p.name for p in dest.iterdir()), ['backup'], 'no staging directory left behind')

    def test_single_pass_writes_no_decrypted_tar(self):
        enc = _build(self.env, self.key)
        work = self.root / 'work'
        work.mkdir()
        reads = []
        real = crypto.DecryptingReader.read

        def counting(this, n=-1):
            out = real(this, n)
            reads.append(len(out))
            return out
        from unittest import mock
        with mock.patch.object(crypto.DecryptingReader, 'read', counting):
            ok, checks = service.verify_file(enc, self.key, work)
        self.assertTrue(ok, checks)
        self.assertEqual([p.name for p in work.iterdir()], ['x'], 'no decrypted archive file is written')
        self.assertEqual(sum(reads), len(_plain(enc, self.key)), 'the plaintext is read exactly once')

    def test_existing_empty_directory_is_accepted(self):
        dest = self.root / 'empty'
        dest.mkdir(mode=0o755)
        ok, checks, root = service.extract_verified(_build(self.env, self.key), self.key, dest)
        self.assertTrue(ok, checks)
        self.assertTrue(root.is_dir())
        self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o700)

    def test_non_empty_or_file_target_refused(self):
        enc = _build(self.env, self.key)
        dest = self.root / 'busy'
        dest.mkdir()
        (dest / 'keep.txt').write_text('mine')
        with self.assertRaisesRegex(arc.ArchiveError, 'not empty'):
            service.extract_verified(enc, self.key, dest)
        self.assertEqual(sorted(p.name for p in dest.iterdir()), ['keep.txt'])
        f = self.root / 'afile'
        f.write_text('x')
        with self.assertRaisesRegex(arc.ArchiveError, 'not a directory'):
            service.extract_verified(enc, self.key, f)
        link = self.root / 'link'
        link.symlink_to(self.root / 'nowhere')
        with self.assertRaisesRegex(arc.ArchiveError, 'not a directory'):
            service.extract_verified(enc, self.key, link)

    def test_wrong_key_extracts_nothing(self):
        dest = self.root / 'restore'
        ok, checks, root = service.extract_verified(_build(self.env, self.key), crypto.generate_key(), dest)
        self.assertFalse(ok)
        self.assertIsNone(root)
        self.assertIn('different backup key', ' '.join(d for _c, _o, d in checks))
        self.assert_nothing_extracted(dest)

    def _damaged(self, mutate):
        enc = _build(self.env, self.key)
        blob = enc.read_bytes()
        self.assertGreater(len(blob), crypto.HEADER_SIZE + 6 * STEP, 'the archive spans many segments')
        bad = self.root / 'bad.csbk'
        bad.write_bytes(mutate(blob))
        dest = self.root / f'restore-{os.urandom(3).hex()}'
        ok, checks, root = service.extract_verified(bad, self.key, dest)
        self.assertFalse(ok, checks)
        self.assertIsNone(root)
        self.assertEqual([c for c, o, _d in checks if not o], ['decrypt'], checks)
        self.assert_nothing_extracted(dest)

    def test_tampered_segment(self):
        def flip(b):
            b = bytearray(b)
            b[crypto.HEADER_SIZE + 3 * STEP + 10] ^= 1
            return bytes(b)
        self._damaged(flip)

    def test_reordered_segments(self):
        h = crypto.HEADER_SIZE
        self._damaged(lambda b: b[:h + STEP] + b[h + 2 * STEP:h + 3 * STEP] + b[h + STEP:h + 2 * STEP]
                      + b[h + 3 * STEP:])

    def test_truncated_at_a_segment_boundary(self):
        """Dropping whole segments from the end is caught even after the tar itself ended."""
        h = crypto.HEADER_SIZE

        def cut(b):
            n = (len(b) - h - 1) // STEP          # full segments before the final one
            return b[:h + n * STEP]
        self._damaged(cut)

    def test_truncated_mid_segment(self):
        self._damaged(lambda b: b[:-7])

    def test_extended(self):
        self._damaged(lambda b: b + b[-STEP:])

    def test_header_changed(self):
        def hdr(b):
            b = bytearray(b)
            b[20] ^= 1                              # inside the salt
            return bytes(b)
        self._damaged(hdr)

    def test_expected_hash_mismatch_refused(self):
        enc = _build(self.env, self.key)
        dest = self.root / 'restore'
        ok, checks, _root = service.extract_verified(enc, self.key, dest, expected_sha256='0' * 64)
        self.assertFalse(ok)
        self.assertEqual(checks[0][0], 'download hash')
        self.assert_nothing_extracted(dest)


class HostileArchiveTests(_Base):
    """Authentic encryption around a hostile tar: refused, nothing written outside the target."""

    def _refused(self, plain, text):
        bad = _encrypt(plain, self.key, self.root / f'h-{os.urandom(3).hex()}.csbk')
        dest = self.root / f'restore-{os.urandom(3).hex()}'
        ok, checks, root = service.extract_verified(bad, self.key, dest)
        self.assertFalse(ok, checks)
        self.assertIsNone(root)
        self.assertIn(text, ' '.join(d for _c, o, d in checks if not o))
        self.assert_nothing_extracted(dest)
        self.assertFalse((self.root / 'escaped').exists())
        self.assertFalse(Path('/tmp/escaped-59-21').exists())

    def setUp(self):
        super().setUp()
        self.plain = _plain(_build(self.env, self.key), self.key)

    def test_path_traversal(self):
        self._refused(_repack(self.plain, [(_info('backup/../../escaped', b'x'), b'x')]), 'unexpected member')

    def test_absolute_path(self):
        self._refused(_repack(self.plain, [(_info('/tmp/escaped-59-21', b'x'), b'x')]), 'unexpected member')

    def test_outside_backup_root(self):
        self._refused(_repack(self.plain, [(_info('elsewhere/x', b'x'), b'x')]), 'unexpected member')

    def test_symlink_and_hardlink(self):
        self._refused(_repack(self.plain, [(_info('backup/media/l', kind=tarfile.SYMTYPE, link='/etc/passwd'),
                                            None)]), 'unexpected member')
        self._refused(_repack(self.plain, [(_info('backup/media/h', kind=tarfile.LNKTYPE,
                                                  link='backup/manifest.json'), None)]), 'unexpected member')

    def test_device_and_fifo(self):
        self._refused(_repack(self.plain, [(_info('backup/media/f', kind=tarfile.FIFOTYPE), None)]),
                      'unexpected member')

    def test_duplicate_member(self):
        self._refused(_repack(self.plain, [(_info('backup/media/attachments/a.txt', b'evil'), b'evil')]),
                      'appears twice')

    def test_key_file(self):
        self._refused(_repack(self.plain, [(_info('backup/keys.env', b'K=1'), b'K=1')]), 'key file')

    def test_file_not_in_manifest(self):
        self._refused(_repack(self.plain, [(_info('backup/media/extra.php', b'<?php'), b'<?php')]),
                      'not in the manifest')

    def test_file_missing_from_archive(self):
        self._refused(_repack(self.plain, drop=('backup/media/logo.png',)), 'missing')

    def test_changed_manifest_checksum(self):
        src = tarfile.open(fileobj=io.BytesIO(self.plain), mode='r:gz')
        manifest = json.loads(src.extractfile('backup/manifest.json').read())
        manifest['members']['media/logo.png']['sha256'] = '0' * 64
        data = json.dumps(manifest).encode()
        self._refused(_repack(self.plain, [(_info('backup/manifest.json', data), data)],
                              drop=('backup/manifest.json',)), 'checksum mismatch')


class ArchiveCompatibilityTests(_Base):
    """Archives written before 59.21 (one gzip member at level 9, tarfile ``w|gz``)
    pass the new single-pass check, and new archives (several gzip members, one
    per level change) are still a plain tar.gz for older readers: Python's gzip
    module, tarfile ``r:gz`` (the two-step reader older versions use) and tar(1)."""

    def test_archive_from_the_previous_writer_still_restores(self):
        plain = _plain(_build(self.env, self.key), self.key)
        old = io.BytesIO()
        with tarfile.open(fileobj=io.BytesIO(plain), mode='r:gz') as src, \
                tarfile.open(fileobj=old, mode='w|gz', compresslevel=9) as dst:
            for m in src.getmembers():
                dst.addfile(m, src.extractfile(m))
        enc = _encrypt(old.getvalue(), self.key, self.root / 'old.csbk', seg=crypto.SEGMENT_SIZE)
        ok, checks, _root = service.extract_verified(enc, self.key, self.root / 'r-old')
        self.assertTrue(ok, checks)

    def test_incompressible_uploads_are_stored_and_text_compressed(self):
        (self.env.media / 'big.jpg').write_bytes(os.urandom(600 << 10))
        (self.env.media / 'notes.txt').write_bytes(b'ticket notes line\n' * 40000)
        self.assertEqual(arc.level_for(self.env.media / 'big.jpg', 600 << 10), arc.STORE_LEVEL)
        self.assertEqual(arc.level_for(self.env.media / 'notes.txt', 18 * 40000), arc.GZIP_LEVEL)
        plain = _plain(_build(self.env, self.key), self.key)
        self.assertGreater(plain.count(b'\x1f\x8b\x08'), 1, 'several gzip members')
        self.assertLess(len(plain), (600 << 10) + 18 * 40000 // 4, 'text is compressed, random bytes stored')

    def test_new_archive_through_the_older_readers(self):
        import gzip
        import shutil
        import subprocess
        (self.env.media / 'big.jpg').write_bytes(os.urandom(600 << 10))
        enc = _build(self.env, self.key)
        plain = self.root / 'plain.tar.gz'
        crypto.decrypt_file(enc, plain, self.key)
        work = arc.private_dir(self.root / 'two-step')
        ok, checks, manifest = arc.check_extracted(plain, work)
        self.assertTrue(ok, checks)
        self.assertEqual(manifest['db']['engine'], 'sqlite')
        with tarfile.open(plain, 'r:gz') as tar:
            names = tar.getnames()
            self.assertEqual(tar.extractfile('backup/media/big.jpg').read(),
                             (self.env.media / 'big.jpg').read_bytes())
        self.assertIn('backup/manifest.json', names)
        self.assertTrue(gzip.decompress(plain.read_bytes()))
        if shutil.which('tar'):
            out = subprocess.run(['tar', '-tzf', str(plain)], capture_output=True, text=True, check=True).stdout
            self.assertEqual(sorted(out.split()), sorted(names))


class CheckArchiveCommandTests(_Base):
    def _key_file(self):
        kf = self.root / 'key.txt'
        kf.write_text(self.key)
        os.chmod(kf, 0o600)
        return kf

    def test_extract_to(self):
        enc = _build(self.env, self.key)
        dest = self.root / 'restore'
        out = io.StringIO()
        call_command('offhost_backup', 'check-archive', str(enc), '--key-file', str(self._key_file()),
                     '--extract-to', str(dest), stdout=out)
        self.assertIn('passed verification', out.getvalue())
        self.assertIn('Verified extraction', out.getvalue())
        self.assertTrue((dest / 'backup' / 'manifest.json').is_file())

    def test_extract_to_failure_leaves_nothing(self):
        enc = _build(self.env, self.key)
        blob = bytearray(enc.read_bytes())
        blob[len(blob) // 2] ^= 1
        enc.write_bytes(bytes(blob))
        dest = self.root / 'restore'
        with self.assertRaisesRegex(CommandError, 'Nothing was extracted'):
            call_command('offhost_backup', 'check-archive', str(enc), '--key-file', str(self._key_file()),
                         '--extract-to', str(dest), stdout=io.StringIO())
        self.assertFalse(dest.exists())

    def test_check_only(self):
        enc = _build(self.env, self.key)
        out = io.StringIO()
        call_command('offhost_backup', 'check-archive', str(enc), '--key-file', str(self._key_file()), stdout=out)
        self.assertIn('passed verification', out.getvalue())


KEY_A = base64.b64encode(os.urandom(32)).decode()
KEY_B = base64.b64encode(os.urandom(32)).decode()


def _backup_dir(root):
    """A ``manage.py backup`` staging directory: metadata, media, a dump and the integrity manifest."""
    from core import backup_integrity
    b = root / f'staged-{os.urandom(3).hex()}'
    (b / 'media' / 'docs').mkdir(parents=True)
    (b / 'media' / 'docs' / 'r.txt').write_text('restored upload')
    (b / 'media' / 'docs' / 'photo.jpg').write_bytes(os.urandom(8000))   # incompressible: several segments
    (b / 'database.sql').write_text('-- synthetic dump\n')
    (b / 'metadata.json').write_text(json.dumps({'backup_time': 'test', 'database_engine': 'sqlite3'}))
    backup_integrity.write(b)
    return b


@override_settings(APP_MASTER_KEY=KEY_A, APP_MASTER_KEY_PREVIOUS='')
class OnHostStreamedEncryptionTests(SimpleTestCase):
    """manage.py backup / restore (59.22): streamed AES-256-GCM, old Fernet archives still restore."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='onhost-backup-'))
        self.addCleanup(__import__('shutil').rmtree, self.tmp, True)

    def _write_new(self, seg=None):
        staged = _backup_dir(self.tmp)
        out = self.tmp / f'clientst0r_backup_{os.urandom(3).hex()}.tar.gz.enc'
        cmd = load_command_class('core', 'backup')
        if seg:
            from unittest import mock
            real = backup_crypto.open_writer
            with mock.patch('core.backup_crypto.open_writer', lambda sink: real(sink, segment_size=seg)):
                cmd._create_encrypted_archive(staged, out)
        else:
            cmd._create_encrypted_archive(staged, out)
        return out

    def _write_fernet(self):
        """What manage.py backup wrote before 59.22: one Fernet token over the whole tar.gz."""
        from vault.encryption import get_fernet
        staged = _backup_dir(self.tmp)
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode='w:gz') as tar:
            tar.add(staged, arcname='backup')
        out = self.tmp / f'clientst0r_backup_old_{os.urandom(3).hex()}.tar.gz.enc'
        out.write_bytes(get_fernet().encrypt(buf.getvalue()))
        return out

    def _restore_media(self, archive):
        media = self.tmp / f'media-{os.urandom(3).hex()}'
        with override_settings(MEDIA_ROOT=str(media)):
            call_command('restore', str(archive), '--force', '--skip-database', stdout=io.StringIO())
        return (media / 'docs' / 'r.txt').read_text()

    def test_new_archive_is_streamed_format_and_restores(self):
        enc = self._write_new()
        data = enc.read_bytes()
        self.assertTrue(data.startswith(backup_crypto.MAGIC), 'format marker')
        self.assertEqual(stat.S_IMODE(enc.stat().st_mode), 0o600)
        self.assertNotIn(b'restored upload', data)
        self.assertEqual(backup_crypto.detect(enc), backup_crypto.FORMAT_STREAM)
        self.assertEqual(self._restore_media(enc), 'restored upload')
        self.assertEqual(sorted(p.name for p in self.tmp.glob('*.tar.gz')), [], 'no plaintext archive on disk')

    def test_old_fernet_archive_still_restores(self):
        old = self._write_fernet()
        self.assertEqual(backup_crypto.detect(old), backup_crypto.FORMAT_FERNET)
        self.assertEqual(self._restore_media(old), 'restored upload')

    def test_previous_master_key_still_opens(self):
        enc, old = self._write_new(), self._write_fernet()
        with override_settings(APP_MASTER_KEY=KEY_B, APP_MASTER_KEY_PREVIOUS=KEY_A):
            for a in (enc, old):
                self.assertEqual(self._restore_media(a), 'restored upload')

    def test_wrong_master_key_refused(self):
        enc, old = self._write_new(), self._write_fernet()
        with override_settings(APP_MASTER_KEY=KEY_B):
            for a in (enc, old):
                with self.assertRaisesRegex(CommandError, 'Decryption failed'):
                    self._restore_media(a)
            with self.assertRaisesRegex(backup_crypto.BackupDecryptError, 'different APP_MASTER_KEY'):
                backup_crypto.decrypt_to_file(enc, self.tmp / 'nope.tar.gz')
            self.assertFalse((self.tmp / 'nope.tar.gz').exists())

    def test_tamper_truncate_reorder_extend_refused(self):
        enc = self._write_new(seg=SEG)
        blob = enc.read_bytes()
        h = crypto.HEADER_SIZE
        self.assertGreater(len(blob), h + 3 * STEP)
        flipped = bytearray(blob)
        flipped[h + STEP + 5] ^= 1
        n_full = (len(blob) - h - 1) // STEP
        cases = {
            'tampered': bytes(flipped),
            'reordered': blob[:h] + blob[h + STEP:h + 2 * STEP] + blob[h:h + STEP] + blob[h + 2 * STEP:],
            'truncated at a boundary': blob[:h + n_full * STEP],
            'truncated': blob[:-3],
            'extended': blob + blob[-STEP:],
        }
        for label, bad in cases.items():
            p = self.tmp / f'bad-{os.urandom(3).hex()}.tar.gz.enc'
            p.write_bytes(bad)
            out = self.tmp / f'out-{os.urandom(3).hex()}.tar.gz'
            with self.assertRaises(backup_crypto.BackupDecryptError, msg=label):
                backup_crypto.decrypt_to_file(p, out)
            self.assertFalse(out.exists(), f'{label}: partial output removed')
            with self.assertRaisesRegex(CommandError, 'Decryption failed', msg=label):
                self._restore_media(p)

    def test_offhost_key_cannot_open_onhost_archive(self):
        """Different magic and context: an on-host archive is not an off-host one."""
        enc = self._write_new()
        with self.assertRaises(crypto.BackupCryptoError):
            with open(enc, 'rb') as f:
                crypto.decrypt_stream(f, io.BytesIO(), crypto.generate_key())

    def test_unknown_format_refused(self):
        p = self.tmp / 'junk.tar.gz.enc'
        p.write_bytes(b'not a backup at all')
        with self.assertRaisesRegex(backup_crypto.BackupDecryptError, 'unknown format'):
            backup_crypto.decrypt_to_file(p, self.tmp / 'junk.out')
