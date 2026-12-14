"""Stored credentials stay with the address they were saved for (51.149).

A connection edit screen never shows its stored secrets: a blank secret
input keeps the stored value. That must not hold once the address the
credentials are sent to changes (base URL, host, tenant, region, account
subdomain, ...): otherwise a user who may edit the address but has never
seen the secret could point the connection somewhere else and have the
next connection test or sync deliver it there. So, when any destination
field changes, every stored secret on that screen must be entered again;
a blank one is refused with a field error and nothing is saved.

One implementation for every connection screen:

- Django forms use :class:`DestinationBoundSecretsMixin` (the
  integrations ``KeepStoredSecretsMixin`` builds on it; MDM, backup
  monitoring and AI model profiles too);
- hand-written views (distributors, SMTP, LDAP, off-host backup) call
  :func:`destination_changes` and :func:`secrets_to_reenter` directly.

``integrations.credential_destination`` re-exports this module.

Every saved destination change is recorded with
:func:`audit_destination_change`: old and new host only, never a secret,
a URL's user information, path or query.
"""
from urllib.parse import urlsplit

REENTER_MESSAGE = ('The address this connection uses changed, so enter this credential again. '
                   'Stored credentials are only used with the address they were saved for.')


def _normalise(value):
    if value is None:
        return ''
    return str(value).strip().rstrip('/').lower()


def destination_changes(before, after):
    """``{field: (old, new)}`` for every destination field whose value
    differs. ``after`` holds only the fields the screen actually submits; a
    field it leaves out keeps its stored value and is not a change."""
    return {field: (before.get(field) or '', new or '')
            for field, new in after.items()
            if _normalise(before.get(field)) != _normalise(new)}


def secrets_to_reenter(changes, entered, stored):
    """The secret inputs that would silently reuse a stored value at a new
    address: blank in ``entered`` while ``stored`` has a value. Empty when
    the destination did not change (blank keeps the stored value, as
    before)."""
    if not changes:
        return []
    return [name for name, value in entered.items()
            if not (value or '').strip() and stored.get(name)]


def describe_destination(value):
    """What the audit trail records for an address: ``host[:port]`` for a
    URL (never user information, path or query), the bare value otherwise
    (a tenant ID, region or subdomain)."""
    text = (str(value) if value is not None else '').strip()
    if not text:
        return '(blank)'
    if '://' in text or '@' in text or '/' in text:
        try:
            parts = urlsplit(text if '://' in text else f'//{text}')
            host = parts.hostname or ''
            port = parts.port
        except ValueError:
            return '(unparseable address)'
        if not host:
            return '(unparseable address)'
        return f'{host}:{port}' if port else host
    return text[:200]


def audit_destination_change(request, obj, changes, object_type, organization=None):
    """One audit entry per saved destination change (old and new host)."""
    if not changes:
        return
    from audit.models import AuditLog
    from core.client_ip import get_client_ip
    moved = {field: {'from': describe_destination(old), 'to': describe_destination(new)}
             for field, (old, new) in changes.items()}
    summary = '; '.join(f'{field}: {m["from"]} -> {m["to"]}' for field, m in moved.items())
    AuditLog.log(
        user=request.user, action='update',
        organization=organization if organization is not None else getattr(obj, 'organization', None),
        object_type=object_type, object_id=obj.pk, object_repr=str(getattr(obj, 'name', obj))[:255],
        description=f'Connection address changed ({summary}); stored credentials had to be entered again.'[:1000],
        ip_address=get_client_ip(request) or None, path=request.path,
        extra_data={'destination_change': moved},
    )


class DestinationBoundSecretsMixin:
    """For a ModelForm whose blank secret inputs keep the stored value.

    ``DESTINATION_FIELDS``: the form fields that decide where credentials
    are sent. ``destination_secret_fields(cleaned_data)`` returns
    ``{form field: credential key}`` for the secrets that go to that
    address (default ``DESTINATION_SECRETS``). Call
    ``_refuse_stored_secrets_at_new_destination(cleaned_data)`` from
    ``clean()`` before any blank secret is filled from storage; it sets
    ``self.destination_changes`` for the view's audit entry and returns it.
    """
    DESTINATION_FIELDS = ()
    DESTINATION_SECRETS = {}

    def destination_secret_fields(self, cleaned_data):
        return {name: key for name, key in self.DESTINATION_SECRETS.items() if name in self.fields}

    def _destination_before(self):
        return {f: getattr(self.instance, f, '') for f in self.DESTINATION_FIELDS}

    def _destination_after(self, cleaned_data):
        # Only what the screen submits; a field it leaves out (another
        # provider's screen) keeps its stored value.
        return {f: cleaned_data.get(f) for f in self.DESTINATION_FIELDS
                if f in self.fields and f in cleaned_data and not self.fields[f].disabled}

    def _compute_destination_changes(self, cleaned_data):
        if getattr(self, '_destination_changes_done', False):
            return self.destination_changes
        self._destination_changes_done = True
        self.destination_changes = {}
        if self.instance is not None and self.instance.pk:
            self.destination_changes = destination_changes(self._destination_before(),
                                                           self._destination_after(cleaned_data))
        return self.destination_changes

    def stored_secret_flags(self, fields):
        """``{form field: True when a value is stored}``; by default from
        the instance's ``get_credentials()``."""
        stored_creds = self.instance.get_credentials() or {}
        return {name: bool(stored_creds.get(key)) for name, key in fields.items()}

    def _refuse_stored_secrets_at_new_destination(self, cleaned_data):
        changes = self._compute_destination_changes(cleaned_data)
        if not changes:
            return changes
        fields = self.destination_secret_fields(cleaned_data)
        entered = {name: cleaned_data.get(name) for name in fields}
        stored = self.stored_secret_flags(fields)
        for name in secrets_to_reenter(changes, entered, stored):
            self.add_error(name, REENTER_MESSAGE)
        return changes
