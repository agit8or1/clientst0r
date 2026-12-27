"""
Bitwarden/Vaultwarden JSON export import utility.
Supports importing password vault data from Bitwarden JSON exports.

Where imported data lands (51.146). Everything Bitwarden keeps encrypted is
stored encrypted here too — never in the plaintext `notes` column or the
plaintext `custom_fields` JSON, which every `vault_view` user can read:

  * item notes (login, secure note, card, identity)  -> secure notes
    (`Password.set_secure_notes`, v2, organization-bound, reveal-only);
  * card number, CVV, cardholder name and expiry     -> secure notes,
    under a "[Card]" heading; the CVV also stays the entry's password as
    before; only the card brand stays in `custom_fields`;
  * identity data (names, address, SSN, passport, licence, ...) -> secure
    notes under an "[Identity]" heading;
  * hidden custom fields (Bitwarden type 1)           -> secure notes
    under a "[Hidden fields]" heading;
  * text and boolean custom fields stay in `custom_fields` (Bitwarden shows
    them unmasked too).

There is no per-field encrypted column for card or identity data, so the
secure-notes body is the encrypted home for it. Entries imported before
this change are moved by `manage.py vault_reencrypt_bitwarden_imports`.
"""
import json
import logging
import urllib.parse
from django.utils import timezone
from django.db import transaction
from .models import Password, PasswordFolder

logger = logging.getLogger('vault')


CARD_FIELDS = (
    ('cardholderName', 'Cardholder Name'),
    ('number', 'Card Number'),
    ('expMonth', 'Expiry Month'),
    ('expYear', 'Expiry Year'),
    ('code', 'CVV'),
)
# Keys earlier versions wrote into `custom_fields` for cards; all but Brand
# are secret-bearing (the reencrypt command moves them).
CARD_SECRET_KEYS = tuple(label for _, label in CARD_FIELDS)


def identity_label(key):
    """Bitwarden identity key (camelCase) as the label earlier versions used."""
    return ''.join([' ' + c if c.isupper() else c for c in key]).strip().title()


def compose_secure_notes(notes, sections):
    """One secure-notes body: the item's notes, then one "[Heading]" block
    of "Label: value" lines per non-empty section."""
    parts = []
    if notes:
        parts.append(str(notes))
    for heading, rows in sections:
        lines = [f'{label}: {value}' for label, value in rows if value not in (None, '')]
        if lines:
            parts.append(f'[{heading}]\n' + '\n'.join(lines))
    return '\n\n'.join(parts)


class BitwardenImporter:
    """Import passwords from Bitwarden JSON export."""

    # Map Bitwarden types to Clientst0r types
    TYPE_MAPPING = {
        1: 'website',      # Login
        2: 'other',        # Secure Note
        3: 'credit_card',  # Card
        4: 'other',        # Identity
    }

    # Map Bitwarden field types
    FIELD_TYPE_TEXT = 0
    FIELD_TYPE_HIDDEN = 1
    FIELD_TYPE_BOOLEAN = 2

    def __init__(self, organization, user, folder_prefix=''):
        """
        Initialize importer.

        Args:
            organization: Organization to import passwords into
            user: User performing the import (for created_by)
            folder_prefix: Optional prefix for folder names
        """
        self.organization = organization
        self.user = user
        self.folder_prefix = folder_prefix
        self.folder_map = {}  # Bitwarden folder ID -> Clientst0r PasswordFolder
        self.stats = {
            'folders_created': 0,
            'passwords_created': 0,
            'passwords_skipped': 0,
            'passwords_updated': 0,
            'errors': []
        }

    def import_from_json(self, json_data, update_existing=False):
        """
        Import passwords from Bitwarden JSON export.

        Args:
            json_data: Parsed JSON data from Bitwarden export
            update_existing: If True, update existing passwords with same title/username

        Returns:
            dict: Import statistics
        """
        try:
            with transaction.atomic():
                # Import folders first
                if 'folders' in json_data and json_data['folders']:
                    self._import_folders(json_data['folders'])

                # Import items (passwords)
                if 'items' in json_data and json_data['items']:
                    self._import_items(json_data['items'], update_existing)

        except Exception as e:
            logger.error("Bitwarden import failed (%s)", type(e).__name__)
            self.stats['errors'].append(f"Import failed: {str(e)}")

        return self.stats

    def _import_folders(self, folders):
        """Import Bitwarden folders."""
        for folder_data in folders:
            try:
                folder_id = folder_data.get('id')
                folder_name = folder_data.get('name') or 'Untitled Folder'

                # Add prefix if specified
                if self.folder_prefix:
                    folder_name = f"{self.folder_prefix}{folder_name}"

                # Check if folder exists
                existing_folder = PasswordFolder.objects.filter(
                    organization=self.organization,
                    name=folder_name,
                    parent=None
                ).first()

                if existing_folder:
                    self.folder_map[folder_id] = existing_folder
                else:
                    # Create folder
                    new_folder = PasswordFolder.objects.create(
                        organization=self.organization,
                        name=folder_name,
                        description=f'Imported from Bitwarden on {timezone.now().strftime("%Y-%m-%d")}'
                    )
                    self.folder_map[folder_id] = new_folder
                    self.stats['folders_created'] += 1
                    logger.info(f"Created folder: {folder_name}")

            except Exception as e:
                logger.error("Failed to import a Bitwarden folder (%s)", type(e).__name__)
                self.stats['errors'].append(f"Folder import error: {str(e)}")

    def _import_items(self, items, update_existing):
        """Import Bitwarden items (passwords)."""
        for item_data in items:
            try:
                # Skip deleted items
                if item_data.get('deletedDate'):
                    self.stats['passwords_skipped'] += 1
                    continue

                # Get item type
                item_type = item_data.get('type', 1)  # Default to Login
                self.TYPE_MAPPING.get(item_type, 'other')

                # Parse item based on type
                if item_type == 1:  # Login
                    self._import_login_item(item_data, update_existing)
                elif item_type == 2:  # Secure Note
                    self._import_note_item(item_data, update_existing)
                elif item_type == 3:  # Card
                    self._import_card_item(item_data, update_existing)
                elif item_type == 4:  # Identity
                    self._import_identity_item(item_data, update_existing)
                else:
                    logger.warning(f"Unknown item type {item_type}, skipping")
                    self.stats['passwords_skipped'] += 1

            except Exception as e:
                item_name = item_data.get('name', 'Unknown')
                logger.error("Failed to import Bitwarden item %s (%s)", item_name, type(e).__name__)  # never the message: it can quote a value
                self.stats['errors'].append(f"Item '{item_name}': {str(e)}")

    def _import_login_item(self, item_data, update_existing):
        """Import a login item."""
        name = item_data.get('name') or 'Untitled'
        login = item_data.get('login', {})

        # Handle null values from Bitwarden export (use 'or' instead of default)
        username = login.get('username') or ''
        password = login.get('password') or ''
        totp = login.get('totp') or ''

        # Get first URI if available (truncate if longer than 2000 chars)
        url = ''
        uris = login.get('uris', [])
        if uris and len(uris) > 0:
            url = uris[0].get('uri') or ''
            if len(url) > 2000:
                url = url[:1997] + '...'  # Truncate with ellipsis

        # Get folder
        folder = self._get_folder(item_data.get('folderId'))

        # Get notes (handle null values from Bitwarden export)
        notes = item_data.get('notes') or ''

        # Check if password exists
        existing = None
        if update_existing:
            existing = Password.objects.filter(
                organization=self.organization,
                title=name,
                username=username
            ).first()

        if existing:
            # Update existing password
            if password:
                existing.set_password(password)
            if url:
                existing.url = url
            if folder:
                existing.folder = folder
            if totp:
                # Parse otpauth:// URI if needed
                parsed_totp = self._parse_totp_secret(totp)
                existing.set_otp_secret(parsed_totp)
                existing.password_type = 'otp'

            # Import custom fields; notes and hidden fields go encrypted.
            hidden = self._import_custom_fields(existing, item_data.get('fields', []))
            self._store_secure(existing, notes, [('Hidden fields', hidden)])

            existing.last_modified_by = self.user
            existing.save()
            self.stats['passwords_updated'] += 1
            logger.info(f"Updated password: {name}")
        else:
            # Create new password
            if not password:
                # Skip items without password
                self.stats['passwords_skipped'] += 1
                return

            new_password = Password(
                organization=self.organization,
                folder=folder,
                title=name,
                username=username,
                url=url,
                password_type='otp' if totp else 'website',
                created_by=self.user,
                last_modified_by=self.user
            )
            new_password.set_password(password)

            if totp:
                # Parse otpauth:// URI if needed
                parsed_totp = self._parse_totp_secret(totp)
                new_password.set_otp_secret(parsed_totp)

            hidden = self._import_custom_fields(new_password, item_data.get('fields', []))
            self._store_secure(new_password, notes, [('Hidden fields', hidden)])
            new_password.save()

            self.stats['passwords_created'] += 1
            logger.info(f"Created password: {name}")

    def _import_note_item(self, item_data, update_existing):
        """Import a secure note item."""
        name = item_data.get('name') or 'Untitled Note'
        notes = item_data.get('notes') or ''
        folder = self._get_folder(item_data.get('folderId'))

        # Check if exists
        existing = None
        if update_existing:
            existing = Password.objects.filter(
                organization=self.organization,
                title=name,
                password_type='other'
            ).first()

        if existing:
            if folder:
                existing.folder = folder
            hidden = self._import_custom_fields(existing, item_data.get('fields', []))
            self._store_secure(existing, notes, [('Hidden fields', hidden)])
            existing.last_modified_by = self.user
            existing.save()
            self.stats['passwords_updated'] += 1
        else:
            # Create with dummy password (required field)
            new_note = Password(
                organization=self.organization,
                folder=folder,
                title=name,
                password_type='other',
                created_by=self.user,
                last_modified_by=self.user
            )
            new_note.set_password('***')  # Dummy password
            hidden = self._import_custom_fields(new_note, item_data.get('fields', []))
            self._store_secure(new_note, notes, [('Hidden fields', hidden)])
            new_note.save()
            self.stats['passwords_created'] += 1

    def _import_card_item(self, item_data, update_existing):
        """Import a card item."""
        name = item_data.get('name') or 'Untitled Card'
        card = item_data.get('card', {})
        folder = self._get_folder(item_data.get('folderId'))
        notes = item_data.get('notes') or ''

        # Only the brand is plaintext metadata; number, CVV, holder and
        # expiry are sealed in the secure notes (51.146).
        custom_fields = {}
        if card.get('brand'):
            custom_fields['Brand'] = card['brand']
        card_rows = [(label, card.get(key)) for key, label in CARD_FIELDS]

        # Check if exists
        existing = None
        if update_existing:
            existing = Password.objects.filter(
                organization=self.organization,
                title=name,
                password_type='credit_card'
            ).first()

        if existing:
            if folder:
                existing.folder = folder
            if not existing.custom_fields:
                existing.custom_fields = {}
            for key in CARD_SECRET_KEYS:
                existing.custom_fields.pop(key, None)
            existing.custom_fields.update(custom_fields)
            hidden = self._import_custom_fields(existing, item_data.get('fields', []))
            self._store_secure(existing, notes, [('Card', card_rows), ('Hidden fields', hidden)])
            existing.last_modified_by = self.user
            existing.save()
            self.stats['passwords_updated'] += 1
        else:
            new_card = Password(
                organization=self.organization,
                folder=folder,
                title=name,
                password_type='credit_card',
                custom_fields=custom_fields,
                created_by=self.user,
                last_modified_by=self.user
            )
            new_card.set_password(card.get('code') or '***')  # Use CVV as password
            hidden = self._import_custom_fields(new_card, item_data.get('fields', []))
            self._store_secure(new_card, notes, [('Card', card_rows), ('Hidden fields', hidden)])
            new_card.save()
            self.stats['passwords_created'] += 1

    def _import_identity_item(self, item_data, update_existing):
        """Import an identity item."""
        name = item_data.get('name') or 'Untitled Identity'
        identity = item_data.get('identity', {})
        folder = self._get_folder(item_data.get('folderId'))
        notes = item_data.get('notes') or ''

        # Identity data (SSN, passport, licence, address, ...) is sealed in
        # the secure notes, never in plaintext custom fields (51.146).
        identity_rows = [(identity_label(key), value) for key, value in (identity or {}).items() if value]

        # Check if exists
        existing = None
        if update_existing:
            existing = Password.objects.filter(
                organization=self.organization,
                title=name,
                password_type='other'
            ).first()

        if existing:
            if folder:
                existing.folder = folder
            if existing.custom_fields:
                for label, _ in identity_rows:
                    existing.custom_fields.pop(label, None)
            hidden = self._import_custom_fields(existing, item_data.get('fields', []))
            self._store_secure(existing, notes, [('Identity', identity_rows), ('Hidden fields', hidden)])
            existing.last_modified_by = self.user
            existing.save()
            self.stats['passwords_updated'] += 1
        else:
            new_identity = Password(
                organization=self.organization,
                folder=folder,
                title=name,
                password_type='other',
                created_by=self.user,
                last_modified_by=self.user
            )
            new_identity.set_password('***')  # Dummy password
            hidden = self._import_custom_fields(new_identity, item_data.get('fields', []))
            self._store_secure(new_identity, notes, [('Identity', identity_rows), ('Hidden fields', hidden)])
            new_identity.save()
            self.stats['passwords_created'] += 1

    def _import_custom_fields(self, password_obj, fields):
        """Import custom fields from a Bitwarden item.

        Text and boolean fields go to `custom_fields`. Hidden fields are
        returned as (name, value) rows for the encrypted secure notes and
        never written to `custom_fields`; a plaintext copy left there by an
        earlier import of the same field is removed."""
        hidden = []
        if not fields:
            return hidden

        for field in fields:
            field_name = field.get('name')
            field_value = field.get('value')
            field_type = field.get('type', self.FIELD_TYPE_TEXT)

            if not field_name:
                continue

            if field_type == self.FIELD_TYPE_HIDDEN:
                hidden.append((field_name, field_value))
                if password_obj.custom_fields:
                    password_obj.custom_fields.pop(field_name, None)
                continue

            # Convert boolean fields
            if field_type == self.FIELD_TYPE_BOOLEAN:
                field_value = 'Yes' if field_value else 'No'

            # Store in custom_fields JSON
            if not password_obj.custom_fields:
                password_obj.custom_fields = {}

            password_obj.custom_fields[field_name] = field_value
        return hidden

    def _store_secure(self, password_obj, notes, sections):
        """Seal the item's notes and secret sections in the secure notes.

        Nothing to store keeps the entry's existing secure notes. A plaintext
        `notes` value equal to the imported notes (a copy written by an
        earlier import) is cleared; other plaintext notes are left alone."""
        body = compose_secure_notes(notes, sections)
        if notes and (password_obj.notes or '') == notes:
            password_obj.notes = ''
        if body:
            password_obj.set_secure_notes(body)

    def _get_folder(self, folder_id):
        """Get Clientst0r folder from Bitwarden folder ID."""
        if not folder_id:
            return None
        return self.folder_map.get(folder_id)

    def _parse_totp_secret(self, totp):
        """
        Parse TOTP secret from Bitwarden export.
        Handles both raw base32 secrets and otpauth:// URIs.

        Args:
            totp: TOTP secret (raw base32 or otpauth:// URI)

        Returns:
            str: Cleaned base32 secret, or original value if parsing fails
        """
        if not totp:
            return totp

        # Handle otpauth:// URI format
        if totp.startswith('otpauth://'):
            try:
                parsed = urllib.parse.urlparse(totp)
                params = urllib.parse.parse_qs(parsed.query)
                if 'secret' in params:
                    secret = params['secret'][0]
                    logger.info(f"Extracted base32 secret from otpauth:// URI")
                    return secret
                else:
                    logger.warning(f"otpauth:// URI missing 'secret' parameter, storing as-is")
                    return totp
            except Exception as e:
                logger.error("Failed to parse otpauth:// URI (%s), storing as-is", type(e).__name__)
                return totp

        # Return raw secret as-is
        return totp


def import_bitwarden_json(file_content, organization, user, folder_prefix='', update_existing=False):
    """
    Import Bitwarden JSON export.

    Args:
        file_content: JSON file content (string or bytes)
        organization: Organization to import into
        user: User performing import
        folder_prefix: Optional prefix for folder names
        update_existing: If True, update existing passwords

    Returns:
        dict: Import statistics
    """
    try:
        # Parse JSON
        if isinstance(file_content, bytes):
            file_content = file_content.decode('utf-8')

        json_data = json.loads(file_content)

        # Validate format
        if 'items' not in json_data:
            raise ValueError("Invalid Bitwarden export format: missing 'items' field")

        # Perform import
        importer = BitwardenImporter(organization, user, folder_prefix)
        stats = importer.import_from_json(json_data, update_existing)

        return stats

    except json.JSONDecodeError as e:
        return {
            'folders_created': 0,
            'passwords_created': 0,
            'passwords_skipped': 0,
            'passwords_updated': 0,
            'errors': [f"Invalid JSON format: {str(e)}"]
        }
    except Exception as e:
        logger.error("Bitwarden import error (%s)", type(e).__name__)
        return {
            'folders_created': 0,
            'passwords_created': 0,
            'passwords_skipped': 0,
            'passwords_updated': 0,
            'errors': [str(e)]
        }
