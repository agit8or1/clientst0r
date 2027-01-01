"""
Django management command to clean up imported PSA/RMM organizations.
Usage: python manage.py cleanup_imported_orgs [--dry-run] [--psa] [--rmm]
"""
from django.core.management.base import BaseCommand
from django.db import transaction
from django.contrib.contenttypes.models import ContentType
from django.db.models import DO_NOTHING, SET_NULL, ProtectedError, RestrictedError

from core.models import Organization
from core.customer_deletion import describe, finalized_financial_records
from integrations.models import ExternalObjectMap, PSAConnection, RMMConnection

# Copies of what the PSA or RMM holds: removed with an imported customer.
IMPORTED_COPIES = {
    'integrations.ExternalObjectMap', 'integrations.PSACompany', 'integrations.PSAContact', 'integrations.PSATicket',
    'integrations.RMMDevice', 'integrations.RMMAlert', 'integrations.RMMSoftware', 'integrations.RMMDeviceSnapshot',
}


def own_data(org):
    """Names of the records that would be deleted with the customer and are
    not copies from the PSA or RMM: tickets, contacts, contracts and anything
    else Clientst0r holds. Empty when there are none."""
    names = []
    for rel in Organization._meta.get_fields(include_hidden=True):
        if not (rel.auto_created and not rel.concrete and getattr(rel, 'on_delete', None)):
            continue
        model = rel.related_model
        if rel.on_delete in (SET_NULL, DO_NOTHING) or model._meta.label in IMPORTED_COPIES:
            continue
        name = str(model._meta.verbose_name_plural)
        if name not in names and model._base_manager.filter(**{rel.field.name: org}).exists():
            names.append(name)
    return sorted(names)


class Command(BaseCommand):
    help = 'Clean up imported PSA/RMM organizations that have no other data'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Show what would be deleted without actually deleting',
        )
        parser.add_argument(
            '--psa',
            action='store_true',
            help='Only clean up PSA-imported organizations',
        )
        parser.add_argument(
            '--rmm',
            action='store_true',
            help='Only clean up RMM-imported organizations',
        )
        parser.add_argument(
            '--force',
            action='store_true',
            help='Delete organizations even if they have other data (use with caution!)',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        psa_only = options['psa']
        rmm_only = options['rmm']
        force = options['force']

        self.stdout.write(self.style.HTTP_INFO('Organization Cleanup Tool'))
        self.stdout.write(self.style.HTTP_INFO('=' * 50))

        if dry_run:
            self.stdout.write(self.style.WARNING('DRY RUN MODE - No deletions will occur'))
            self.stdout.write('')

        total_deleted = 0

        # Clean up PSA imported organizations
        if not rmm_only:
            psa_deleted = self._cleanup_psa_orgs(dry_run, force)
            total_deleted += psa_deleted

        # Clean up RMM imported organizations
        if not psa_only:
            rmm_deleted = self._cleanup_rmm_orgs(dry_run, force)
            total_deleted += rmm_deleted

        self.stdout.write('')
        self.stdout.write(self.style.HTTP_INFO('=' * 50))
        if dry_run:
            self.stdout.write(self.style.WARNING(f'WOULD DELETE: {total_deleted} organizations'))
            self.stdout.write('Run without --dry-run to actually delete')
        else:
            self.stdout.write(self.style.SUCCESS(f'✓ Deleted {total_deleted} organizations'))

    def _delete(self, org):
        """False when the database keeps the customer: a legal hold, or another
        customer's record that refers to one of its locations."""
        try:
            with transaction.atomic():
                org.delete()
        except (ProtectedError, RestrictedError):
            self.stdout.write(f'  ⏭  Skipping "{org.name}" - other records still refer to it')
            return False
        return True

    def _cleanup_psa_orgs(self, dry_run, force):
        """Clean up PSA-imported organizations."""
        self.stdout.write(self.style.HTTP_INFO('Scanning PSA-imported organizations...'))

        # Customers linked to a PSA company (the RMM ones are handled below)
        psa_mappings = ExternalObjectMap.objects.filter(
            local_type='organization', connection_type=ContentType.objects.get_for_model(PSAConnection)
        ).order_by('pk')
        prefixes = dict(PSAConnection.objects.values_list('pk', 'org_name_prefix'))

        deleted_count = 0

        for mapping in psa_mappings:
            try:
                org = Organization.objects.get(id=mapping.local_id)
            except Organization.DoesNotExist:
                # Orphaned mapping
                self.stdout.write(f'  ⚠ Orphaned mapping for org ID {mapping.local_id}')
                if not dry_run:
                    mapping.delete()
                continue

            has_data = own_data(org)

            psa_data_count = (
                org.psa_companies.count() +
                org.psa_contacts.count() +
                org.psa_tickets.count()
            )

            if has_data and not force:
                self.stdout.write(
                    f'  ⏭  Skipping "{org.name}" - has data of its own ({", ".join(has_data)})'
                )
                continue

            # Roadmap 117.75: finalized billing records are never deleted,
            # not even with --force.
            records = finalized_financial_records(org)
            if records:
                self.stdout.write(
                    f'  ⏭  Skipping "{org.name}" - has finalized billing records ({describe(records)})'
                )
                continue

            # The import also links customers that were already there.
            prefix = prefixes.get(mapping.connection_id)
            if not force and not (prefix and org.name.startswith(prefix)):
                self.stdout.write(
                    f'  ⏭  Skipping "{org.name}" - no PSA prefix '
                    f'(may be manually created)'
                )
                continue

            # This org is safe to delete (only has PSA data)
            self.stdout.write(
                f'  🗑  "{org.name}" - PSA data: {psa_data_count}, other data: {"yes" if has_data else "no"}'
            )

            if not dry_run and not self._delete(org):
                continue

            deleted_count += 1

        self.stdout.write(
            self.style.SUCCESS(f'PSA: {"Would delete" if dry_run else "Deleted"} {deleted_count} organizations')
        )
        self.stdout.write('')

        return deleted_count

    def _cleanup_rmm_orgs(self, dry_run, force):
        """Clean up RMM-imported organizations."""
        self.stdout.write(self.style.HTTP_INFO('Scanning RMM-imported organizations...'))

        # Find organizations that have RMM devices
        orgs_with_rmm = Organization.objects.filter(
            rmm_devices__isnull=False
        ).distinct()

        deleted_count = 0

        for org in orgs_with_rmm:
            has_data = own_data(org)

            rmm_device_count = org.rmm_devices.count()

            if has_data and not force:
                self.stdout.write(
                    f'  ⏭  Skipping "{org.name}" - has data of its own ({", ".join(has_data)})'
                )
                continue

            # Roadmap 117.75: finalized billing records are never deleted,
            # not even with --force.
            records = finalized_financial_records(org)
            if records:
                self.stdout.write(
                    f'  ⏭  Skipping "{org.name}" - has finalized billing records ({describe(records)})'
                )
                continue

            # Check if this org has RMM prefix (more likely to be auto-imported)
            has_rmm_prefix = False
            for conn in RMMConnection.objects.all():
                if conn.org_name_prefix and org.name.startswith(conn.org_name_prefix):
                    has_rmm_prefix = True
                    break

            if not has_rmm_prefix and not force:
                self.stdout.write(
                    f'  ⏭  Skipping "{org.name}" - no RMM prefix '
                    f'(may be manually created)'
                )
                continue

            # This org is safe to delete (only has RMM devices)
            self.stdout.write(
                f'  🗑  "{org.name}" - RMM devices: {rmm_device_count}, other data: {"yes" if has_data else "no"}'
            )

            if not dry_run and not self._delete(org):
                continue

            deleted_count += 1

        self.stdout.write(
            self.style.SUCCESS(f'RMM: {"Would delete" if dry_run else "Deleted"} {deleted_count} organizations')
        )
        self.stdout.write('')

        return deleted_count
