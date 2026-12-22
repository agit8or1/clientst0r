"""
Restore management command for Clientst0r
Restores encrypted backups of database and media files
"""

import os
import subprocess
import json
import tarfile
import tempfile
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.conf import settings
from django.utils import timezone


class Command(BaseCommand):
    help = 'Restore from encrypted backup file'

    def add_arguments(self, parser):
        parser.add_argument(
            'backup_file',
            type=str,
            help='Path to backup file to restore'
        )
        parser.add_argument(
            '--decrypt',
            action='store_true',
            help='Decrypt backup file before restoring'
        )
        parser.add_argument(
            '--skip-database',
            action='store_true',
            help='Skip database restore'
        )
        parser.add_argument(
            '--skip-media',
            action='store_true',
            help='Skip media files restore'
        )
        parser.add_argument(
            '--force',
            action='store_true',
            help='Force restore without confirmation'
        )
        parser.add_argument(
            '--allow-unverified',
            action='store_true',
            help='Restore an UNENCRYPTED archive written before integrity manifests existed. '
                 'Its content cannot be checked for changes.'
        )

    def handle(self, *args, **options):
        backup_file = Path(options['backup_file'])

        if not backup_file.exists():
            raise CommandError(f'Backup file not found: {backup_file}')

        # Safety confirmation
        if not options['force']:
            confirm = input(
                'WARNING: This will overwrite existing data. '
                'Type "yes" to continue: '
            )
            if confirm.lower() != 'yes':
                self.stdout.write('Restore cancelled')
                return

        self.stdout.write(self.style.WARNING('Starting restore process...'))

        try:
            # Create temporary directory for extraction
            with tempfile.TemporaryDirectory() as temp_dir:
                temp_path = Path(temp_dir)

                # Decrypt if needed
                encrypted = options['decrypt'] or backup_file.suffix == '.enc'
                if encrypted:
                    self.stdout.write('Decrypting backup...')
                    decrypted_file = self._decrypt_backup(backup_file, temp_path)
                    backup_file = decrypted_file

                # Extract archive
                self.stdout.write('Extracting backup archive...')
                extract_dir = self._extract_archive(backup_file, temp_path)

                # Integrity: every file against the authenticated manifest.
                self._verify_integrity(extract_dir, encrypted=encrypted,
                                       allow_unverified=options['allow_unverified'])

                # Read metadata
                metadata = self._read_metadata(extract_dir)
                self.stdout.write(f'Backup created: {metadata.get("backup_time", "unknown")}')
                self.stdout.write(f'Clientst0r version: {metadata.get("clientst0r_version", "unknown")}')

                # Restore database
                if not options['skip_database']:
                    self.stdout.write('Restoring database...')
                    self._restore_database(extract_dir)

                # Restore media files
                if not options['skip_media']:
                    self.stdout.write('Restoring media files...')
                    self._restore_media(extract_dir)

            self.stdout.write(self.style.SUCCESS('Restore completed successfully!'))
            self.stdout.write(self.style.WARNING(
                'Please restart the application for changes to take effect.'
            ))

        except Exception as e:
            self.stdout.write(self.style.ERROR(f'Restore failed: {str(e)}'))
            raise CommandError(f'Restore failed: {str(e)}')

    def _verify_integrity(self, extract_dir, *, encrypted, allow_unverified):
        """Refuse an archive whose files do not match its manifest (core.backup_integrity)."""
        from core.backup_integrity import BackupIntegrityError, ManifestMissing, verify
        try:
            result = verify(extract_dir)
        except ManifestMissing:
            if encrypted:
                self.stdout.write(self.style.WARNING(
                    'No integrity manifest (older backup); the encrypted archive itself was authenticated.'))
                return
            if not allow_unverified:
                raise CommandError('This unencrypted archive has no integrity manifest, so changes to it cannot '
                                   'be detected. Use --allow-unverified only if you trust where it was stored.')
            self.stdout.write(self.style.WARNING('Restoring an unverified archive (--allow-unverified).'))
            return
        except BackupIntegrityError as e:
            raise CommandError(f'Integrity check failed: {e}. Nothing was restored.')
        self.stdout.write(f'Integrity verified: {result["files"]} file(s) match the manifest.')

    def _decrypt_backup(self, encrypted_file, temp_dir):
        """Decrypt into a 0600 file in the private temporary directory.

        Archives written since 59.22 are streamed through the segmented
        AES-256-GCM reader (constant memory; truncation, reordering and changes
        are refused); older Fernet archives are still read (core.backup_crypto).
        APP_MASTER_KEY_PREVIOUS is tried too, so archives taken before a key
        rotation still restore during the transition."""
        from core.backup_crypto import FORMAT_FERNET, BackupDecryptError, decrypt_to_file
        decrypted_file = temp_dir / 'decrypted_backup.tar.gz'
        try:
            fmt = decrypt_to_file(encrypted_file, decrypted_file)
        except BackupDecryptError as e:
            raise CommandError(f'Decryption failed: {e}. Check your APP_MASTER_KEY.')
        if fmt == FORMAT_FERNET:
            self.stdout.write('Older archive format (single Fernet token): read into memory to decrypt.')
        return decrypted_file

    def _extract_archive(self, archive_file, temp_dir):
        """Extract tar/tar.gz archive with path traversal protection"""
        extract_dir = temp_dir / 'extracted'
        extract_dir.mkdir(exist_ok=True)

        with tarfile.open(archive_file, 'r:*') as tar:
            # Validate all members before extraction (prevent path traversal)
            for member in tar.getmembers():
                # Resolve the member path and ensure it's within extract_dir
                member_path = (extract_dir / member.name).resolve()
                if not str(member_path).startswith(str(extract_dir.resolve())):
                    raise CommandError(
                        f'Archive member {member.name} attempts path traversal. '
                        f'This archive may be malicious.'
                    )

                # Block absolute paths
                if member.name.startswith('/') or member.name.startswith('..'):
                    raise CommandError(
                        f'Archive member {member.name} uses absolute or parent paths. '
                        f'This archive may be malicious.'
                    )

            # Safe to extract after validation
            tar.extractall(extract_dir, filter='data')  # Use data filter (Python 3.12+)

        # Find backup directory (should be named 'backup')
        backup_dir = extract_dir / 'backup'
        if not backup_dir.exists():
            # Try to find it
            subdirs = list(extract_dir.iterdir())
            if subdirs:
                backup_dir = subdirs[0]
            else:
                raise CommandError('Invalid backup archive structure')

        return backup_dir

    def _read_metadata(self, backup_dir):
        """Read backup metadata"""
        metadata_file = backup_dir / 'metadata.json'
        if not metadata_file.exists():
            return {}

        with open(metadata_file, 'r') as f:
            return json.load(f)

    def _restore_database(self, backup_dir):
        """Restore database from SQL file"""
        db_file = backup_dir / 'database.sql'
        if not db_file.exists():
            self.stdout.write(self.style.WARNING('No database backup found, skipping'))
            return

        db_config = settings.DATABASES['default']

        if db_config['ENGINE'] == 'django.db.backends.mysql':
            # Credentials in a 0600 option file, never on the command line
            # where other local users can read them (59.22).
            from core.upgrade.snapshot import _mysql_defaults_file
            defaults = _mysql_defaults_file(backup_dir)
            from core.upgrade.snapshot import mysql_tools
            cmd = [
                mysql_tools()[1] or 'mysql',
                f'--defaults-extra-file={defaults}',
                '--default-character-set=utf8mb4',
                db_config['NAME']
            ]

            try:
                with open(db_file, 'rb') as f:
                    result = subprocess.run(cmd, stdin=f, stderr=subprocess.PIPE)
            finally:
                os.unlink(defaults)

            if result.returncode != 0:
                raise CommandError(f'Database restore failed: {result.stderr.decode()}')

        elif db_config['ENGINE'] == 'django.db.backends.sqlite3':
            # Through SQLite's backup API both ways (core/sqlite_copy.py): a
            # file copy would miss commits still in db.sqlite3-wal, and a
            # file copied over the live database would have the old -wal
            # replayed onto it.
            from django.db import connections

            from core.sqlite_copy import copy_database, restore_database
            current_db = Path(db_config['NAME'])
            if current_db.exists():
                backup_db = current_db.with_suffix('.bak')
                copy_database(current_db, backup_db)
                self.stdout.write(f'Current database backed up to: {backup_db}')

            # Restore from backup
            connections.close_all()
            if current_db.exists():
                restore_database(db_file, current_db)
            else:
                copy_database(db_file, current_db)

        else:
            raise CommandError(f"Unsupported database engine: {db_config['ENGINE']}")

        self.stdout.write(self.style.SUCCESS('Database restored successfully'))

    def _restore_media(self, backup_dir):
        """Restore media files"""
        media_backup = backup_dir / 'media'
        if not media_backup.exists():
            self.stdout.write(self.style.WARNING('No media backup found, skipping'))
            return

        media_root = Path(settings.MEDIA_ROOT)

        # Backup current media
        if media_root.exists():
            import shutil
            backup_media = media_root.parent / f'media_backup_{int(timezone.now().timestamp())}'
            shutil.copytree(media_root, backup_media)
            self.stdout.write(f'Current media backed up to: {backup_media}')

        # Create media root if it doesn't exist
        media_root.mkdir(parents=True, exist_ok=True)

        # Restore media files
        import shutil
        for item in media_backup.iterdir():
            dest = media_root / item.name
            if item.is_file():
                shutil.copy2(item, dest)
            elif item.is_dir():
                if dest.exists():
                    shutil.rmtree(dest)
                shutil.copytree(item, dest)

        self.stdout.write(self.style.SUCCESS('Media files restored successfully'))
