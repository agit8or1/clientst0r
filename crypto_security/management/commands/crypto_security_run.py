"""Background work of Cryptographic Security (158): queued imports, daily
assessments and exceptions that reached their end date.

    python manage.py crypto_security_run

Does nothing while the module is off. The scheduler runs one copy at a time.
"""
from django.core.management.base import BaseCommand

from crypto_security import jobs


class Command(BaseCommand):
    help = 'Run the queued and scheduled work of Cryptographic Security.'

    def handle(self, *args, **options):
        self.stdout.write(f'Cryptographic Security: {jobs.run()}')
