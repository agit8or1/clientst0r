"""Set, rotate, show or remove the TLS client certificate Clientst0r presents
to a Rem0te peer that pins one (SR-23, roadmap 63.17).

  manage.py rem0te_client_cert <connection id> --cert cert.pem --key key.pem
  manage.py rem0te_client_cert <connection id> --show
  manage.py rem0te_client_cert <connection id> --clear

The key must be unencrypted PEM and belong to the certificate; an expired
certificate is refused. The pair is stored encrypted on the connection and
the change is audit-logged. Give Rem0te the printed SHA-256 to pin.
"""
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Set, rotate, show or remove the TLS client certificate presented to a Rem0te peer.'

    def add_arguments(self, parser):
        parser.add_argument('connection_id', type=int)
        parser.add_argument('--cert', help='PEM certificate file')
        parser.add_argument('--key', help='PEM private key file (unencrypted)')
        parser.add_argument('--show', action='store_true')
        parser.add_argument('--clear', action='store_true')

    def handle(self, *args, **o):
        from integrations.models import RMMConnection
        from integrations.rem0te import client_cert
        conn = RMMConnection.objects.filter(pk=o['connection_id']).first()
        if conn is None:
            raise CommandError('No such connection.')
        if o['clear']:
            removed = client_cert.clear_certificate(conn)
            self.stdout.write('Removed.' if removed else 'No client certificate was set.')
            return
        if o['cert'] or o['key']:
            if not (o['cert'] and o['key']):
                raise CommandError('Give both --cert and --key.')
            try:
                with open(o['cert'], encoding='ascii') as fh:
                    cert = fh.read(client_cert.MAX_PEM + 1)
                with open(o['key'], encoding='ascii') as fh:
                    key = fh.read(client_cert.MAX_PEM + 1)
                facts = client_cert.set_certificate(conn, cert, key)
            except (OSError, UnicodeDecodeError) as exc:
                raise CommandError(f'Could not read the files: {exc.__class__.__name__}')
            except client_cert.ClientCertError as exc:
                raise CommandError(str(exc))
        else:
            facts = client_cert.status(conn)
            if not facts:
                self.stdout.write('No client certificate is set.')
                return
        self.stdout.write(f'SHA-256 {facts["sha256"]}  expires {facts["not_after"]}  subject {facts["subject"]}')
        if facts.get('previous_sha256'):
            self.stdout.write(f'Replaced {facts["previous_sha256"]}')
