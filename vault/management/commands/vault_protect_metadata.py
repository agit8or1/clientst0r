"""manage.py vault_protect_metadata [--apply] [--decrypt-all] [--org ID] — roadmap 151.17.

Converts the stored metadata of existing vault entries to the install's metadata
policy (vault.metadata): encrypts the columns the policy encrypts (and computes
their blind indexes), and decrypts columns it no longer encrypts. A dry run
(the default) only counts. With --apply each entry is rewritten in its own
transaction, read back and compared; an audit row records the counts.
``--decrypt-all`` decrypts every column whatever the policy says (needed before
reversing migration vault 0038). Never prints a value. High-security entries are
skipped (their protected metadata is not on the server).
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from vault import metadata
from vault import secret_fields as sf


def _read_back_differs(back, clear):
    return any((getattr(back, f) or '') != (clear[f] or '') for f in metadata.METADATA_FIELDS)


class Command(BaseCommand):
    help = 'Encrypt / decrypt stored vault metadata to match the metadata policy (dry run by default).'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Write the changes (default: dry run).')
        parser.add_argument('--decrypt-all', action='store_true',
                            help='Decrypt every metadata column, whatever the policy says.')
        parser.add_argument('--org', type=int, default=None, help='Only this customer (organization id).')

    def handle(self, *args, **opts):
        from vault.models import Password
        metadata.clear_cache()
        target = frozenset() if opts['decrypt_all'] else metadata.encrypted_fields()
        qs = Password._base_manager.filter(protection='server').order_by('pk')
        if opts['org'] is not None:
            qs = qs.filter(organization_id=opts['org'])
        counts = {'entries': 0, 'changed': 0, 'failed': 0}
        per_field = {f: {'encrypt': 0, 'decrypt': 0} for f in metadata.METADATA_FIELDS}
        for pk in qs.values_list('pk', flat=True).iterator():
            counts['entries'] += 1
            self._convert_one(pk, target, opts, counts, per_field)
        self._report(counts, per_field, opts)
        if opts['apply']:
            self._audit(counts, per_field, opts)
        if counts['failed']:
            raise CommandError(f"{counts['failed']} entries could not be converted (nothing was changed for them)")

    @staticmethod
    def _plan(stored, target):
        """{field: 'encrypt' | 'decrypt'} for the stored columns that do not match `target`."""
        plan = {}
        for field, value in stored.items():
            if not value:
                continue
            is_sealed = sf.is_sealed(value)
            if field in target and not is_sealed:
                plan[field] = 'encrypt'
            elif field not in target and is_sealed:
                plan[field] = 'decrypt'
        return plan

    @staticmethod
    def _index_changed(entry, target):
        return any(
            getattr(entry, metadata.bidx_column(f)) != (
                metadata.blind_index(entry.organization_id, f, getattr(entry, f)) if f in target else '')
            for f in metadata.INDEXED_FIELDS if getattr(entry, f) or getattr(entry, metadata.bidx_column(f)))

    def _convert_one(self, pk, target, opts, counts, per_field):
        """Count (and with --apply rewrite) one entry."""
        from vault.models import Password
        from vault import raw_columns
        raw = raw_columns.rows(Password._base_manager.filter(pk=pk), list(metadata.METADATA_FIELDS), limit=1)
        if not raw:
            return
        _pk, *values = raw[0]
        plan = self._plan(dict(zip(metadata.METADATA_FIELDS, values)), target)
        entry = Password._base_manager.get(pk=pk)
        index_changed = self._index_changed(entry, target)
        if not plan and not index_changed:
            return
        for field, action in plan.items():
            per_field[field][action] += 1
        counts['changed'] += 1
        if not opts['apply']:
            return
        try:
            self._rewrite(entry, target)
        except Exception as exc:  # noqa: BLE001 - recorded by class only, never the value
            counts['failed'] += 1
            self.stderr.write(f'entry {pk}: {type(exc).__name__}')

    def _report(self, counts, per_field, opts):
        mode = 'applied' if opts['apply'] else 'dry run'
        self.stdout.write(f"{mode}: {counts['entries']} entries checked, {counts['changed']} to change, "
                          f"{counts['failed']} failed")
        for field, c in per_field.items():
            if c['encrypt'] or c['decrypt']:
                self.stdout.write(f"  {field:14} encrypt {c['encrypt']}, decrypt {c['decrypt']}")

    @staticmethod
    def _target_columns(entry, clear, target):
        """Metadata columns and blind indexes of `clear` as stored under `target`."""
        columns = {}
        for f, value in clear.items():
            columns[f] = sf.seal(value, metadata.aad_for(f)) if (value and f in target) else value
        for f in metadata.INDEXED_FIELDS:
            columns[metadata.bidx_column(f)] = (metadata.blind_index(entry.organization_id, f, clear[f])
                                                if (clear[f] and f in target) else '')
        return columns

    def _rewrite(self, entry, target):
        """Rewrite the metadata columns and indexes of one entry under `target`
        and read them back."""
        from vault.models import Password
        clear = {f: getattr(entry, f) for f in metadata.METADATA_FIELDS}
        if any(v and sf.is_sealed(v) for v in clear.values()):
            raise ValueError('unreadable value')  # from_db_value could not open it
        columns = self._target_columns(entry, clear, target)
        from django.db.models import TextField, Value
        with transaction.atomic():
            # As stored: Value(TextField) bypasses MetadataTextField's own sealing.
            Password._base_manager.filter(pk=entry.pk).update(
                **{name: Value(v or '', output_field=TextField()) for name, v in columns.items()})
            back = Password._base_manager.get(pk=entry.pk)
            if _read_back_differs(back, clear):
                raise ValueError('read-back mismatch')

    def _audit(self, counts, per_field, opts):
        from audit.guard import require_audit
        require_audit('vault_protect_metadata', user=None, action='update',
                      object_type='vault_metadata', object_id=0, object_repr='Vault metadata',
                      description=(f"Vault metadata converted to the policy: {counts['changed']} of "
                                   f"{counts['entries']} entries changed, {counts['failed']} failed"),
                      extra_data={'channel': 'system', 'event_class': 'vault', 'counts': counts,
                                  'fields': {f: c for f, c in per_field.items() if c['encrypt'] or c['decrypt']},
                                  'decrypt_all': bool(opts['decrypt_all']), 'organization_id': opts['org']})
