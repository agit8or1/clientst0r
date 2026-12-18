"""
Management command to check passwords against breach databases.
"""
from django.core.management.base import BaseCommand
from django.utils import timezone
from datetime import timedelta
from vault.models import Password, PasswordBreachCheck
from vault.breach_checker import PasswordBreachChecker
from audit.models import AuditLog


class Command(BaseCommand):
    help = 'Check all passwords against breach databases (HaveIBeenPwned)'

    def add_arguments(self, parser):
        from core import scheduler_routes
        scheduler_routes.add_argument(parser)
        parser.add_argument(
            '--force',
            action='store_true',
            help='Force check even if recently checked'
        )
        parser.add_argument(
            '--password-id',
            type=int,
            help='Check specific password by ID'
        )
        parser.add_argument(
            '--organization-id',
            type=int,
            help='Check passwords for specific organization'
        )

    def handle(self, *args, **options):
        from core import scheduler_routes
        if scheduler_routes.skip(self, options, 'password_breach_scan'):
            return
        checker = PasswordBreachChecker()
        verbosity = options.get('verbosity', 1)

        # Build queryset
        passwords = Password.objects.all()

        if options['password_id']:
            passwords = passwords.filter(id=options['password_id'])

        if options['organization_id']:
            passwords = passwords.filter(organization_id=options['organization_id'])

        # Filter by scan frequency unless forced
        if not options['force']:
            passwords = self._filter_by_scan_frequency(passwords)

        checked = 0
        breached = 0
        errors = 0

        # 151.9: every read goes through the vault policy as unattended
        # server use. Locked-down, host-proof and classification-refused
        # entries are skipped and listed (codes and ids) in the job's single
        # audit row, written before the first password is decrypted; no row,
        # nothing decrypted (the scheduled task then records the failure).
        from django.core.management.base import CommandError
        from vault.server_use import ServerUse, ServerUseAuditError, ServerUseRefused
        use = ServerUse('breach_scan', description='Password breach scan (k-anonymity, only a hash prefix '
                                                   'leaves the server)')
        allowed = use.screen(passwords.select_related('organization'))
        self.stdout.write(f"Checking {len(allowed)} passwords...")
        for code, ids in sorted(use.refused.items()):
            self.stdout.write(self.style.WARNING(
                f"Skipped {len(ids)} entries refused by the vault policy ({code}): "
                f"ids {', '.join(str(i) for i in ids[:50])}{' ...' if len(ids) > 50 else ''}"))
        try:
            use.begin()
        except ServerUseAuditError as exc:
            raise CommandError(str(exc)) from exc

        for password in allowed:
            try:
                if not password.encrypted_password:
                    continue
                plaintext = use.read(password, password.get_password)
                is_breached, count = checker.check_password(plaintext)
                plaintext = None

                # Create breach check record
                PasswordBreachCheck.objects.create(
                    password=password,
                    is_breached=is_breached,
                    breach_count=count
                )

                checked += 1
                # Entry ids, not titles (G-31): this output lands in logs.
                if is_breached:
                    breached += 1
                    self.stdout.write(
                        self.style.WARNING(
                            f"⚠️  BREACHED: vault entry {password.id} "
                            f"(found {count:,} times in breaches)"
                        )
                    )
                else:
                    if verbosity >= 2:
                        self.stdout.write(
                            self.style.SUCCESS(
                                f"✓ Safe: vault entry {password.id}"
                            )
                        )

            except ServerUseRefused as refused:
                self.stdout.write(self.style.WARNING(
                    f"Skipped vault entry {password.id}: refused by the vault policy ({refused.code})"))
            except Exception as e:
                errors += 1
                self.stdout.write(
                    self.style.ERROR(
                        f"❌ Error checking vault entry {password.id}: {type(e).__name__}"
                    )
                )

        # Summary
        self.stdout.write("\n" + "="*60)
        self.stdout.write(
            self.style.SUCCESS(
                f"✓ Checked: {checked} passwords"
            )
        )
        if breached > 0:
            self.stdout.write(
                self.style.WARNING(
                    f"⚠️  Breached: {breached} passwords need attention"
                )
            )
        else:
            self.stdout.write(
                self.style.SUCCESS(
                    f"✓ No breached passwords found"
                )
            )
        if errors > 0:
            self.stdout.write(
                self.style.ERROR(
                    f"❌ Errors: {errors} passwords could not be checked"
                )
            )
        if use.refused_count:
            self.stdout.write(self.style.WARNING(
                f"Skipped: {use.refused_count} entries refused by the vault policy "
                f"(see the vault_server_use audit entry)"))
        self.stdout.write("="*60)

        # Log to audit trail
        try:
            AuditLog.objects.create(
                action='scan',
                object_type='password',
                description=f"Password breach scan: {checked} checked, {breached} breached, {errors} errors",
                organization=use._organization(),
                extra_data={
                    'checked': checked,
                    'breached': breached,
                    'errors': errors,
                    'refused': use.summary()['refused'],
                }
            )
        except Exception as e:
            self.stdout.write(
                self.style.WARNING(f"Could not create audit log: {e}")
            )

    def _filter_by_scan_frequency(self, passwords):
        """
        Filter passwords based on their scan frequency setting.
        Only returns passwords that need checking based on last check time.
        """
        from django.conf import settings

        # Get default frequency
        default_freq = settings.HIBP_DEFAULT_SCAN_FREQUENCY

        # Calculate which passwords need checking
        now = timezone.now()
        password_ids = []

        for password in passwords.only('id', 'custom_fields'):
            # Get scan frequency for this password (default to 24 hours)
            freq = password.custom_fields.get('hibp_scan_frequency', default_freq) if password.custom_fields else default_freq
            cutoff = now - timedelta(hours=int(freq))

            # Check if password needs scanning
            last_check = password.breach_checks.first()
            if not last_check or last_check.checked_at < cutoff:
                password_ids.append(password.id)

        return Password.objects.filter(id__in=password_ids)
