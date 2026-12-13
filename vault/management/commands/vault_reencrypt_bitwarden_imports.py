"""Move plaintext secrets left by earlier Bitwarden imports into encrypted
storage (51.146).

Before 51.146 the Bitwarden importer wrote item notes to the plaintext
`Password.notes` column and card numbers, CVVs, identity data and hidden
custom fields to the plaintext `Password.custom_fields` JSON. This command
finds those values and seals them in the entry's secure notes
(`Password.set_secure_notes`: v2, organization-bound, reveal-only).

Which entries it touches:

  * every entry whose `custom_fields` holds keys other than the ones the
    application itself writes (`hibp_scan_frequency`; `Brand` on card
    entries). Only the Bitwarden importer writes other keys. The original
    Bitwarden field type (text or hidden) was not recorded, so every such
    field is treated as secret-bearing and moved;
  * every entry in a folder the importer created ("Imported from Bitwarden
    on ...");
  * optionally, entries a given user created in a given period
    (`--created-by`, `--created-after`, `--created-before`), for imported
    secure notes that carry no other marker.

For the entries found, the plaintext `notes` are moved too. Nothing is
lost: the moved text is appended to the existing secure notes and is
shown through the reveal flow.

Dry run by default. Output is counts only — never titles, values or
entry contents. `--apply` writes, one entry per transaction, with one audit
row for the run. It never runs automatically (no data migration calls it).
"""
from __future__ import annotations

from datetime import datetime

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

APP_KEYS = frozenset({'hibp_scan_frequency'})
CARD_PLAIN_KEYS = frozenset({'Brand'})
FOLDER_MARKER = 'Imported from Bitwarden'
SECTION = 'Imported fields'


def movable_keys(password):
    """custom_fields keys of `password` that the importer wrote and that
    must not stay in plaintext."""
    fields = password.custom_fields or {}
    if not isinstance(fields, dict):
        return []
    keep = set(APP_KEYS)
    if password.password_type == 'credit_card':
        keep |= CARD_PLAIN_KEYS
    return sorted(k for k in fields if k not in keep)


def _parse_date(value, name):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise CommandError(f'{name} must be an ISO date or datetime (YYYY-MM-DD[THH:MM]).')
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed)
    return parsed


class Command(BaseCommand):
    help = ('Move plaintext notes and custom fields left by earlier Bitwarden imports into encrypted '
            'secure notes. Dry run unless --apply; prints counts only.')

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Write the changes (default: dry run).')
        parser.add_argument('--organization', help='Limit to one organization (slug or id).')
        parser.add_argument('--created-by', help='Also include entries this user (username) created ...')
        parser.add_argument('--created-after', help='... on or after this date (ISO) ...')
        parser.add_argument('--created-before', help='... and before this date (ISO).')

    def _candidates(self, opts):
        from vault.models import Password
        qs = Password.objects.all()
        if opts.get('organization'):
            from core.models import Organization
            ref = opts['organization']
            org = Organization.objects.filter(Q(slug=ref) | Q(pk=int(ref) if str(ref).isdigit() else None)).first()
            if org is None:
                raise CommandError('Organization not found.')
            qs = qs.filter(organization=org)
        marker = Q(folder__description__startswith=FOLDER_MARKER) | ~Q(custom_fields={})
        self.window_ids = set()
        if opts.get('created_by'):
            from django.contrib.auth import get_user_model
            user = get_user_model().objects.filter(username=opts['created_by']).first()
            if user is None:
                raise CommandError('User not found.')
            window = Q(created_by=user)
            after = _parse_date(opts.get('created_after'), '--created-after')
            before = _parse_date(opts.get('created_before'), '--created-before')
            if after:
                window &= Q(created_at__gte=after)
            if before:
                window &= Q(created_at__lt=before)
            self.window_ids = set(qs.filter(window).values_list('pk', flat=True))
            marker |= window
        elif opts.get('created_after') or opts.get('created_before'):
            raise CommandError('--created-after/--created-before need --created-by.')
        return qs.filter(marker).select_related('folder').order_by('pk')

    def handle(self, *args, **opts):
        from vault.bitwarden_import import compose_secure_notes
        apply = bool(opts.get('apply'))
        counts = {'scanned': 0, 'entries': 0, 'fields': 0, 'notes': 0, 'failed': 0}
        for pw in self._candidates(opts).iterator():
            counts['scanned'] += 1
            keys = movable_keys(pw)
            in_marked_set = bool(keys) or self._marked(pw, opts)
            move_notes = bool((pw.notes or '').strip()) and in_marked_set
            if not keys and not move_notes:
                continue
            counts['entries'] += 1
            counts['fields'] += len(keys)
            counts['notes'] += 1 if move_notes else 0
            if not apply:
                continue
            try:
                with transaction.atomic():
                    self._move(pw, keys, move_notes, compose_secure_notes)
            except Exception:
                # Never print the exception: it could quote a value.
                counts['failed'] += 1
                counts['entries'] -= 1
                counts['fields'] -= len(keys)
                counts['notes'] -= 1 if move_notes else 0
        mode = 'Moved' if apply else 'Dry run — would move'
        self.stdout.write(
            f"{mode}: {counts['entries']} entr{'y' if counts['entries'] == 1 else 'ies'} "
            f"({counts['fields']} custom field value(s), {counts['notes']} plaintext note(s)); "
            f"{counts['scanned']} candidate(s) scanned; {counts['failed']} failed.")
        if not apply:
            self.stdout.write('Nothing was changed. Run again with --apply to move the values.')
        else:
            from audit.models import AuditLog
            AuditLog.log(
                user=None, action='update', object_type='password',
                object_repr='Bitwarden import re-encryption',
                description=(f"Bitwarden import re-encryption: {counts['entries']} entries, "
                             f"{counts['fields']} custom field values, {counts['notes']} notes moved "
                             f"to secure notes; {counts['failed']} failed"),
                extra_data={'event': 'vault_reencrypt_bitwarden_imports', **counts},
                success=counts['failed'] == 0,
            )
        return None

    def _marked(self, pw, opts):
        """True when the entry is a known import (folder or explicit window)."""
        folder = pw.folder
        if folder is not None and (folder.description or '').startswith(FOLDER_MARKER):
            return True
        return pw.pk in self.window_ids

    def _move(self, pw, keys, move_notes, compose_secure_notes):
        from vault.models import Password
        pw = Password.objects.select_for_update().get(pk=pw.pk)
        existing = pw.get_secure_notes() if pw.encrypted_notes else ''
        fields = dict(pw.custom_fields or {})
        rows = [(k, fields.pop(k)) for k in keys if k in fields]
        text_parts = [p for p in (existing, pw.notes if move_notes else '') if p]
        body = compose_secure_notes('\n\n'.join(text_parts), [(SECTION, rows)])
        pw.set_secure_notes(body)
        if move_notes:
            pw.notes = ''
        pw.custom_fields = fields
        pw.save(update_fields=['encrypted_notes', 'notes', 'custom_fields', 'updated_at'])
        # The sealed copy must read back before the plaintext is gone.
        check = Password.objects.get(pk=pw.pk)
        if check.get_secure_notes() != body:
            raise RuntimeError('secure notes did not read back')
