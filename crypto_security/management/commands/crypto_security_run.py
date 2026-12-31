"""Background work of Cryptographic Security (158): queued file imports.

    python manage.py crypto_security_run

Does nothing while the module is off or the emergency stop is on. The
scheduler lets one copy run at a time, and every step claims its row first.
"""
from django.core.management.base import BaseCommand

from crypto_security import importing, switches


class Command(BaseCommand):
    help = 'Apply queued cryptographic inventory imports.'

    def handle(self, *args, **options):
        if not switches.module_enabled() or switches.suspended():
            self.stdout.write('Cryptographic Security is off or stopped.')
            return
        self.stdout.write(f'Imports finished: {importing.run_queue()}')
