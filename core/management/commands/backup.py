"""
Backup management command for Clientst0r
Creates encrypted backups of database and media files
"""

import os
import json
import tarfile
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.conf import settings
from django.utils import timezone

from core.offhost_backup import archive as tar_writer


class Command(BaseCommand):
    help = 'Create encrypted backup of database and media files'

    def add_arguments(self, parser):
        parser.add_argument(
            '--output-dir',
            type=str,
            default=str(Path(settings.BASE_DIR) / 'backups'),
            help='Directory to store backup files (default: BASE_DIR/backups)'
        )
        parser.add_argument(
            '--encrypt',
            action='store_true',
            default=True,
            help='Encrypt the backup (default: on)'
        )
        parser.add_argument(
            '--no-encrypt',
            dest='encrypt',
            action='store_false',
            help='Write the archive in the clear. The archive holds the whole '
                 'database — every ticket, document and customer record. Vault '
                 'secrets stay encrypted inside it, nothing else does.'
        )
        parser.add_argument(
            '--include-media',
            action='store_true',
            default=True,
            help='Include media files in backup'
        )
        parser.add_argument(
            '--compress',
            action='store_true',
            default=True,
            help='Compress backup file'
        )
        parser.add_argument(
            '--retention-days',
            type=int,
            default=30,
            help='Number of days to retain backups'
        )

    def handle(self, *args, **options):
        output_dir = Path(options['output_dir'])
        output_dir.mkdir(parents=True, exist_ok=True)
        # A database dump is readable by anyone who can read the directory.
        # mkdir's default lands on 0755 under a normal umask; narrow it.
        try:
            os.chmod(output_dir, 0o700)
        except OSError:
            self.stdout.write(self.style.WARNING(
                f'Could not restrict permissions on {output_dir}; check them by hand.'
            ))

        if not options['encrypt']:
            self.stdout.write(self.style.WARNING(
                'Writing an UNENCRYPTED backup. The archive contains the whole '
                'database in the clear — tickets, documents, customer records. '
                'Vault secrets stay encrypted inside it; nothing else does. '
                'Store it somewhere you would be willing to store the database.'
            ))

        timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')
        backup_name = f'clientst0r_backup_{timestamp}'

        self.stdout.write(self.style.SUCCESS(f'Starting backup: {backup_name}'))

        try:
            # Create temporary backup directory
            temp_dir = output_dir / f'{backup_name}_temp'
            temp_dir.mkdir(exist_ok=True)

            # Backup database
            self.stdout.write('Backing up database...')
            self._backup_database(temp_dir)

            # Backup media files if requested
            if options['include_media']:
                self.stdout.write('Backing up media files...')
                self._backup_media(temp_dir)

            # Create backup metadata
            self._create_metadata(temp_dir, timestamp)

            # Integrity manifest (SHA-256 of every file + HMAC under a key
            # derived from APP_MASTER_KEY): restore refuses a changed archive.
            from core.backup_integrity import write as write_manifest
            write_manifest(temp_dir)

            # Create the archive. Encrypted (the default): the tar is streamed
            # through the segmented AES-256-GCM writer (core.backup_crypto,
            # 59.22), so no unencrypted archive is written to disk and memory
            # use does not grow with the archive.
            self.stdout.write('Creating backup archive...')
            suffix = '.tar.gz' if options['compress'] else '.tar'
            if options['encrypt']:
                self.stdout.write('Encrypting backup (streaming)...')
                archive_file = output_dir / f'{backup_name}{suffix}.enc'
                self._create_encrypted_archive(temp_dir, archive_file, compress=options['compress'])
            elif options['compress']:
                archive_file = output_dir / f'{backup_name}{suffix}'
                self._create_compressed_archive(temp_dir, archive_file)
            else:
                archive_file = output_dir / f'{backup_name}{suffix}'
                self._create_archive(temp_dir, archive_file)

            try:
                os.chmod(archive_file, 0o600)
            except OSError:
                pass

            # Cleanup temp directory
            self._cleanup_temp(temp_dir)

            # Clean old backups
            if options['retention_days'] > 0:
                self._cleanup_old_backups(output_dir, options['retention_days'])

            file_size = archive_file.stat().st_size / (1024 * 1024)  # MB
            self.stdout.write(self.style.SUCCESS(
                f'Backup completed successfully!'
            ))
            self.stdout.write(f'Location: {archive_file}')
            self.stdout.write(f'Size: {file_size:.2f} MB')

        except Exception as e:
            self.stdout.write(self.style.ERROR(f'Backup failed: {str(e)}'))
            raise CommandError(f'Backup failed: {str(e)}')

    def _backup_database(self, temp_dir):
        """Backup database to SQL file"""
        db_config = settings.DATABASES['default']
        db_file = temp_dir / 'database.sql'

        if db_config['ENGINE'] == 'django.db.backends.mysql':
            # The off-host backup's dump (59.22): credentials in a 0600 option
            # file, never on the command line; --single-transaction --quick
            # --routines --triggers --hex-blob --no-tablespaces, utf8mb4.
            from core.offhost_backup.archive import ArchiveError, run_mysqldump
            try:
                run_mysqldump(db_file)
            except ArchiveError as e:
                raise CommandError(f'Database backup failed: {e}')

        elif db_config['ENGINE'] == 'django.db.backends.sqlite3':
            # SQLite's backup API, not a file copy: in WAL mode recent
            # commits are still in db.sqlite3-wal (core/sqlite_copy.py).
            from core.sqlite_copy import copy_database
            copy_database(db_config['NAME'], db_file)

        else:
            raise CommandError(f"Unsupported database engine: {db_config['ENGINE']}")

        return db_file

    def _backup_media(self, temp_dir):
        """Backup media files"""
        media_root = Path(settings.MEDIA_ROOT)
        if not media_root.exists():
            self.stdout.write(self.style.WARNING('Media directory does not exist, skipping'))
            return

        media_backup = temp_dir / 'media'
        media_backup.mkdir(exist_ok=True)

        # Copy media files. The vault root key file never goes into a backup
        # (roadmap 151.3), even if someone put it under MEDIA_ROOT.
        import shutil
        from vault.keystore import is_excluded_path

        def _ignore(directory, names):
            return [n for n in names if is_excluded_path(os.path.join(directory, n))]

        for item in media_root.iterdir():
            if is_excluded_path(item):
                continue
            if item.is_file():
                shutil.copy2(item, media_backup)
            elif item.is_dir():
                shutil.copytree(item, media_backup / item.name, dirs_exist_ok=True, ignore=_ignore)

    def _create_metadata(self, temp_dir, timestamp):
        """Create backup metadata file"""
        from django import VERSION as DJANGO_VERSION
        import sys

        metadata = {
            'backup_time': timestamp,
            'clientst0r_version': getattr(settings, 'VERSION', 'unknown'),
            'django_version': '.'.join(map(str, DJANGO_VERSION)),
            'python_version': sys.version,
            'database_engine': settings.DATABASES['default']['ENGINE'],
        }

        metadata_file = temp_dir / 'metadata.json'
        with open(metadata_file, 'w') as f:
            json.dump(metadata, f, indent=2)

    def _create_archive(self, source_dir, archive_file):
        """Create tar archive"""
        with tarfile.open(archive_file, 'w') as tar:
            tar.add(source_dir, arcname='backup')

    def _create_compressed_archive(self, source_dir, archive_file):
        """Create compressed tar.gz archive (gzip level per file, as the off-host backup: 59.21)."""
        fd = os.open(str(archive_file), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'wb') as sink:
            self._write_tar(sink, source_dir, compress=True)

    @staticmethod
    def _write_tar(sink, source_dir, *, compress):
        if not compress:
            with tarfile.open(fileobj=sink, mode='w|') as tar:
                tar.add(source_dir, arcname='backup')
            return
        tar, gz = tar_writer.open_tar_writer(sink)
        with tar:
            tar_writer.add_tree(tar, gz, source_dir, 'backup')
        gz.close()

    def _create_encrypted_archive(self, source_dir, archive_file, *, compress=True):
        """Stream the tar(.gz) straight into the encrypting writer (core.backup_crypto)."""
        from core.backup_crypto import open_writer
        fd = os.open(str(archive_file), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, 'wb') as sink:
                writer = open_writer(sink)
                self._write_tar(writer, source_dir, compress=compress)
                writer.close()
        except BaseException:
            Path(archive_file).unlink(missing_ok=True)
            raise

    def _cleanup_temp(self, temp_dir):
        """Remove temporary backup directory"""
        import shutil
        shutil.rmtree(temp_dir, ignore_errors=True)

    def _cleanup_old_backups(self, backup_dir, retention_days):
        """Remove backups older than retention period"""
        import time

        cutoff_time = time.time() - (retention_days * 86400)
        removed_count = 0

        for backup_file in backup_dir.glob('clientst0r_backup_*'):
            if backup_file.stat().st_mtime < cutoff_time:
                backup_file.unlink()
                removed_count += 1

        if removed_count > 0:
            self.stdout.write(f'Removed {removed_count} old backup(s)')
