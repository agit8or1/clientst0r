"""One configuration screen per integration provider.

Owner request 2026-12-09: every integration gets its own configuration screen
instead of one form with a provider drop-down shared by every provider of a
category (accounting, PSA, RMM, distributors, ...).

This module is the small shared framework behind that. It holds data, not
views: each category (``ProviderCategory``) lists its providers
(``ProviderSpec``) with what the provider's screen needs to show — label, icon
from the bundled Font Awesome set, how it authenticates, the form fields it
uses (with provider-specific labels and help), the fields required on create,
where to find the credentials, setup steps, a documentation link, webhook
notes and whether a connection test exists.

The views of each category stay where they are and keep every permission,
ownership, audit and step-up check they had. They take the provider from the
URL (``<category>/<provider-slug>/new/``) or from the stored connection
(``<pk>/edit/``) instead of from a posted drop-down, pass ``provider`` and
``category`` to their template, and save only the fields the provider uses so a
field that is not on the screen is never blanked.

Templates show a field with ``{% if 'client_id' in provider.fields %}`` and
take labels and help from ``provider.labels`` / ``provider.help`` with the
category default as fallback. ``integrations/_provider_header.html`` renders
the provider's heading, auth method and setup help;
``integrations/_provider_tiles.html`` renders the category's provider picker
(one tile per provider, its configured connections under it, "Add" opening the
provider's screen).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType

from django.urls import NoReverseMatch, reverse


AUTH_METHODS = MappingProxyType({
    'oauth2': 'OAuth 2.0 sign-in (client ID and secret, then Connect)',
    'oauth2_client_credentials': 'OAuth 2.0 client credentials (client ID and secret)',
    'api_key': 'API key',
    'api_key_secret': 'API key and secret',
    'api_token': 'API token',
    'basic': 'Username and password',
    'token_pairing': 'Pairing with a one-time code',
    'webhook': 'Inbound webhook with a shared secret',
    'jwt': 'Shared JWT secret',
    'wopi': 'WOPI proof key (no shared secret)',
    'none': 'No credentials (public lookup or manual entry)',
})


def _slug(key: str) -> str:
    return key.replace('_', '-')


@dataclass(frozen=True)
class ProviderSpec:
    """What one provider's configuration screen shows."""
    key: str                      # the stored provider_type value
    label: str
    icon: str = 'fa-plug'         # bundled Font Awesome 6 (solid) class
    auth: str = 'api_key'         # a key of AUTH_METHODS
    fields: tuple = ()            # form field names this provider uses
    required: tuple = ()          # of those, required when the connection is created
    secrets: tuple = ()           # write-only fields: blank on edit keeps the stored value
    labels: dict = field(default_factory=dict)   # field -> provider-specific label
    help: dict = field(default_factory=dict)     # field -> provider-specific help text
    placeholders: dict = field(default_factory=dict)
    summary: str = ''             # one sentence on the tile and under the heading
    key_location: str = ''        # where in the provider's portal the credentials are
    steps: tuple = ()             # setup steps, in order
    docs_url: str = ''            # the provider's own documentation
    webhook: str = ''             # what webhooks do for this provider ('' = none)
    test_connection: bool = False
    available: bool = True        # False = listed type without an implementation yet
    # Device actions Clientst0r can request through this provider (63.23), as
    # {action label: status}. A status reads "verified" only after a sandbox
    # verification; until then "not verified" (or "not offered").
    actions: dict = field(default_factory=dict)

    @property
    def slug(self) -> str:
        return _slug(self.key)

    @property
    def auth_label(self) -> str:
        return AUTH_METHODS.get(self.auth, self.auth)

    def uses(self, name: str) -> bool:
        return name in self.fields

    def is_secret(self, name: str) -> bool:
        return name in self.secrets

    def missing_required(self, data, *, creating: bool, stored=None, labels=None) -> list:
        """Labels of required fields left blank.

        On edit a blank secret keeps the stored value, so it only counts as
        missing when nothing is stored for it (``stored`` maps field -> bool).
        """
        stored = stored or {}
        labels = {**(labels or {}), **self.labels}
        missing = []
        for name in self.required:
            value = data.get(name)
            if isinstance(value, str):
                value = value.strip()
            if value not in (None, '', [], ()):
                continue
            if not creating and (name not in self.secrets or stored.get(name)):
                continue
            missing.append(labels.get(name) or name.replace('_', ' ').capitalize())
        return missing


@dataclass(frozen=True)
class ProviderCategory:
    """A category of integrations (accounting, PSA, RMM, ...)."""
    key: str
    label: str
    providers: tuple
    list_url: str                 # URL name of the category page (picker)
    new_url: str                  # URL name taking the provider slug
    edit_url: str = ''            # URL name taking the connection pk
    icon: str = 'fa-plug'
    intro: str = ''
    # Default labels for the category's fields (a provider may override).
    labels: dict = field(default_factory=dict)
    provider_attr: str = 'provider_type'   # the model field holding the provider key

    def provider_key(self, connection) -> str:
        return getattr(connection, self.provider_attr, '') or ''

    def get(self, slug_or_key: str):
        """The available provider for a URL slug or stored key, else None."""
        for spec in self.providers:
            if slug_or_key in (spec.slug, spec.key):
                return spec if spec.available else None
        return None

    def for_connection(self, connection):
        """The spec for a stored connection, even for a type without one.

        A connection whose provider type has no spec (an older or unavailable
        type) still opens: it gets a screen with every field of the category so
        nothing stored becomes unreachable.
        """
        key = self.provider_key(connection)
        for spec in self.providers:
            if spec.key == key:
                return spec
        label = key
        getter = (getattr(connection, f'get_{self.provider_attr}_display', None)
                  or getattr(connection, 'get_provider_type_display', None))
        if callable(getter):
            label = getter()
        all_fields = tuple(dict.fromkeys(f for s in self.providers for f in s.fields))
        all_secrets = tuple(dict.fromkeys(f for s in self.providers for f in s.secrets))
        return ProviderSpec(key=key, label=label, fields=all_fields, secrets=all_secrets,
                            summary='This provider type has no dedicated screen; every field is shown.')

    @property
    def available(self) -> tuple:
        return tuple(s for s in self.providers if s.available)

    @property
    def unavailable(self) -> tuple:
        return tuple(s for s in self.providers if not s.available)

    def new_url_for(self, spec) -> str:
        return reverse(self.new_url, args=[spec.slug])

    def edit_url_for(self, connection) -> str:
        if not self.edit_url:
            return ''
        try:
            return reverse(self.edit_url, args=[connection.pk])
        except NoReverseMatch:
            return ''

    def _conn_row(self, conn):
        active = getattr(conn, 'is_active', None)
        if active is None:
            active = getattr(conn, 'active', True)
        return {'obj': conn, 'edit_url': self.edit_url_for(conn), 'inactive': not active}

    def tiles(self, connections=(), can_add=True):
        """One entry per available provider with its connections under it."""
        by_key = {}
        for conn in connections:
            by_key.setdefault(self.provider_key(conn), []).append(conn)
        out = []
        for spec in self.available:
            conns = by_key.pop(spec.key, [])
            out.append({
                'spec': spec,
                'connections': [self._conn_row(c) for c in conns],
                'add_url': self.new_url_for(spec) if can_add else '',
            })
        # Connections of a type without a tile (unavailable or legacy) are
        # still listed so they can be opened and edited.
        for key, conns in by_key.items():
            spec = self.for_connection(conns[0])
            out.append({
                'spec': spec,
                'connections': [self._conn_row(c) for c in conns],
                'add_url': '',
            })
        return out

    def missing_required(self, spec, data, *, creating: bool, stored=None) -> list:
        return spec.missing_required(data, creating=creating, stored=stored, labels=self.labels)

    def screen_context(self, spec, **extra) -> dict:
        ctx = {'category': self, 'provider': spec,
               'field_labels': {**self.labels, **spec.labels}}
        ctx.update(extra)
        return ctx


def redirect_to_picker(request, category, query_key='provider'):
    """Old generic "create" URL: open the provider's screen or the picker.

    ``?provider=<key>`` (or ``?provider_type=``) goes straight to that
    provider's own screen; anything else lands on the category's picker.
    """
    from django.shortcuts import redirect
    wanted = request.GET.get(query_key) or request.GET.get('provider_type') or ''
    spec = category.get(wanted) if wanted else None
    if spec is not None:
        return redirect(category.new_url_for(spec))
    return redirect(category.list_url)
