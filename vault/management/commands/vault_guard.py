from django.core.management.base import BaseCommand, CommandError
from vault.security import change_lock, key_required
from vault.security_models import VaultState


class Command(BaseCommand):
    help = 'Manage instance-wide vault containment from a trusted console.'

    def add_arguments(self, parser):
        parser.add_argument('action', choices=['status', 'lock', 'recover', 'keys', 'rotation-review'])
        parser.add_argument('--confirm-recovery', action='store_true')

    def handle(self, action, confirm_recovery, **options):
        if action == 'rotation-review':
            from datetime import timedelta
            from django.utils import timezone
            from vault.security_models import VaultEvent
            rows = VaultEvent.objects.filter(kind='access', entry__isnull=False,
                                             at__gte=timezone.now() - timedelta(hours=24))
            self.stdout.write('tenant_id,entry_id')
            for tenant, entry in rows.values_list('tenant', 'entry').distinct().iterator():
                self.stdout.write(f'{tenant},{entry}')
            return
        if action == 'keys':
            from accounts.models import PasskeyCredential
            for key in PasskeyCredential.objects.filter(
                    confirmed=True, backup_eligible=False, backup_state=False, clone_warning=False):
                self.stdout.write(f'{key.user_id} {key.pk} {key.credential_hash}')
            return
        if action == 'recover' and not confirm_recovery:
            raise CommandError('Confirm incident review with --confirm-recovery')
        if action != 'status':
            change_lock(action == 'lock', 0)
        locked = VaultState.objects.filter(pk=1, locked=True).exists()
        self.stdout.write(f'Locked={locked} approved key required={key_required()}')
