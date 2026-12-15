"""manage.py vault_fix_plaintext_totp [--apply] — roadmap 151.17.

Old imports stored some TOTP seeds as unencrypted ``otpauth://`` URIs; they were
re-encrypted lazily on first use only. This command, started by an
administrator, encrypts every remaining one now (the entry's current format:
envelope v3 or the legacy TOTP key), one entry per transaction with a durable
audit row, then reads it back. Dry run by default. Never prints a value; refuses
high-security entries (they have no server-side seed).
"""
from django.core.management.base import BaseCommand
from django.db import transaction


class Command(BaseCommand):
    help = 'Encrypt legacy TOTP seeds still stored as unencrypted otpauth:// URIs (dry run unless --apply).'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Encrypt them (otherwise only count).')

    def handle(self, *args, **opts):
        from audit.guard import require_audit
        from vault.models import Password
        rows = list(Password._base_manager.filter(otp_secret__startswith='otpauth://', protection='server')
                    .values_list('pk', flat=True))
        self.stdout.write(f'Unencrypted TOTP seeds found: {len(rows)}')
        if not opts['apply']:
            self.stdout.write('Dry run: nothing changed. Run with --apply to encrypt them.')
            return
        done = failed = 0
        for pk in rows:
            try:
                with transaction.atomic():
                    entry = Password._base_manager.select_for_update().get(pk=pk)
                    value = entry.otp_secret
                    if not value.startswith('otpauth://'):
                        continue  # changed meanwhile
                    entry.set_otp_secret(value)
                    entry.save(update_fields=['otp_secret', 'crypto_version'])
                    fresh = Password._base_manager.get(pk=pk)
                    if fresh.otp_secret.startswith('otpauth://') or fresh.get_otp_secret() != value:
                        raise ValueError('read-back mismatch')
                    require_audit('vault_totp_encrypted', user=None, action='update',
                                  organization=entry.organization, object_type='password', object_id=pk,
                                  object_repr=(entry.title or '')[:255],
                                  description='Legacy unencrypted TOTP seed encrypted (vault_fix_plaintext_totp)',
                                  extra_data={'channel': 'system', 'field': 'totp_seed'})
                    del value
                done += 1
            except Exception as exc:  # noqa: BLE001 - reported by id and error class only
                failed += 1
                self.stderr.write(f'  vault entry {pk}: not changed ({type(exc).__name__})')
        self.stdout.write(f'Encrypted: {done}; failed: {failed}')
