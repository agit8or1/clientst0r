"""manage.py vault_crypto_report [--org ID] [--json] — roadmap 151.17.

Which vault metadata is stored in clear (and therefore in backups and search),
which high-security entries carry it inside their client-side ciphertext, and
how many legacy TOTP seeds are still unencrypted. Counts only, never values.
"""
import json

from django.core.management.base import BaseCommand

from vault.metadata_report import build_report


class Command(BaseCommand):
    help = 'Report vault metadata stored in clear and legacy unencrypted TOTP seeds (counts only).'

    def add_arguments(self, parser):
        parser.add_argument('--org', type=int, default=None, help='Only this customer (organization id).')
        parser.add_argument('--json', action='store_true', help='Machine-readable output.')

    def handle(self, *args, **opts):
        report = build_report(opts['org'])
        if opts['json']:
            self.stdout.write(json.dumps(report, indent=2, sort_keys=True))
            return
        w = self.stdout.write
        w(f"Vault entries: {report['total']} ({report['host_proof']} high-security, client-side encrypted)")
        w('Fields stored in clear (entries with a value; searchable and in every backup):')
        for field, n in report['clear'].items():
            w(f'  {field:14} {n}')
        w('Metadata stored encrypted by the metadata policy (exact-match search via blind index; notes not '
          'searchable):')
        for field, n in report['encrypted'].items():
            w(f'  {field:14} {n}')
        w('Policy now encrypts: ' + (', '.join(report['policy_encrypted_fields']) or 'nothing (all in clear)'))
        w('Metadata inside high-security ciphertext (not stored in clear, not searchable):')
        for field, n in report['protected_in_ciphertext'].items():
            w(f'  {field:14} {n}')
        w(f"Entries with custom fields (review for secrets kept there): {report['entries_with_custom_fields']}")
        if report['plaintext_totp']:
            w(self.style.WARNING(f"Legacy TOTP seeds stored unencrypted: {report['plaintext_totp']} "
                                 '(encrypt them: manage.py vault_fix_plaintext_totp --apply)'))
        else:
            w('Legacy TOTP seeds stored unencrypted: 0')
