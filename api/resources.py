"""
Per-resource scopes for API keys (roadmap 51.85, SR-34).

A key can be limited to the resources it needs (tickets, assets, documents,
...) on top of its organization reach (`APIKey.scope`) and its Permission
Level (`APIKey.role`). The resource scope only ever narrows: the level, the
owner's live permissions, organization reach, network rules, expiry and rate
limits still apply exactly as before.

`APIKey.resource_scopes`:

* ``None`` - unrestricted. Every key made before 51.85 keeps this until
  someone edits its resources, so existing integrations behave as before.
* a dict ``{resource: 'read' | 'write'}`` - the key reaches only the listed
  resources; ``write`` includes ``read``. A resource not listed is refused.

Every view that accepts an API key names its resource with an
``api_resource`` attribute (`api_resource_view` for function views). A view
that names none is refused to every scoped key (fail closed) and stays open
to unrestricted keys; `api.tests_resource_scopes` walks the URL patterns so
a new endpoint without a resource is caught.
"""
from __future__ import annotations

READ = 'read'
WRITE = 'write'
NONE = 'none'
ACCESS_VALUES = (READ, WRITE)

# The API root page lists the endpoint links only; any key may read it.
INDEX = '__index__'

# (value, label, help). The order is the order shown on the key form.
RESOURCES = (
    ('tickets', 'Tickets', 'Tickets and their replies'),
    ('assets', 'Assets and hardware', 'Assets, hardware models, devices, ports and cables'),
    ('documents', 'Documents', 'Knowledge base and customer documents'),
    ('contacts', 'Contacts', 'Customer contacts'),
    ('customer_records', 'Customer records', 'Customer 360 records, sites and site sheets'),
    ('organizations', 'Customers', 'Customer (organization) details'),
    ('tags', 'Tags', 'Tags used to label records'),
    ('leads', 'Sales leads', 'Inbound lead capture'),
    ('billing', 'Billing and invoices', 'Invoices, quotes and billing records'),
    ('vault', 'Password vault', 'Stored credentials; off unless ticked'),
    ('topology', 'Network topology data',
     'Push neighbour and switch-port tables for review (supplied data only; nothing is collected)'),
    ('threat_intel', 'Threat intelligence ingestion',
     'Push inventory observations, advisories, news and threat records (119.22)'),
    ('crypto_security', 'Cryptographic Security',
     'Read the cryptographic inventory, findings, readiness and reports; hand in inventory records'),
)
RESOURCE_VALUES = tuple(r[0] for r in RESOURCES)
RESOURCE_LABELS = {r[0]: r[1] for r in RESOURCES}

# What a key made from the web form starts with: nothing (least privilege,
# 51.92). The person picks every resource and its access explicitly; a form
# that sends no choice is refused rather than given a default reach.
DEFAULT_NEW_KEY = {}

SAFE_METHODS = ('GET', 'HEAD', 'OPTIONS')


def api_resource_view(resource):
    """Decorator naming the resource of a plain (function) view that accepts
    an API key. Apply it outermost so the URL pattern's callback carries it."""
    if resource != INDEX and resource not in RESOURCE_VALUES:
        raise ValueError(f'Unknown API resource {resource!r}')

    def wrap(view):
        view.api_resource = resource
        return view
    return wrap


def view_resource(callback):
    """The resource a URL callback declares, or None when it declares none."""
    if callback is None:
        return None
    for holder in (getattr(callback, 'cls', None), getattr(callback, 'view_class', None), callback):
        if holder is None:
            continue
        resource = getattr(holder, 'api_resource', None)
        if resource:
            return resource
    return None


def scopes_valid(value) -> bool:
    """Stored value is None (unrestricted) or a dict of known access values.
    Anything else refuses the key (fail closed)."""
    if value is None:
        return True
    if not isinstance(value, dict):
        return False
    return all(isinstance(k, str) and v in ACCESS_VALUES for k, v in value.items())


def check(api_key, django_request):
    """(allowed, resource, needed) for this request with `api_key`.

    Unrestricted keys (resource_scopes None) are always allowed here; the
    other checks decide. Scoped keys need the request's resource with at
    least the access the method needs."""
    scopes = getattr(api_key, 'resource_scopes', None)
    method = (getattr(django_request, 'method', '') or '').upper()
    needed = READ if method in SAFE_METHODS else WRITE
    match = getattr(django_request, 'resolver_match', None)
    resource = view_resource(match.func) if match is not None else None
    if scopes is None:
        return True, resource, needed
    if resource == INDEX:
        return needed == READ, resource, needed
    if resource not in RESOURCE_VALUES:
        return False, resource, needed
    granted = scopes.get(resource)
    allowed = granted == WRITE or (granted == READ and needed == READ)
    return allowed, resource, needed


def refusal_message(resource, needed):
    if resource not in RESOURCE_VALUES and resource != INDEX:
        return 'This API key is limited to specific resources and may not use this endpoint.'
    label = RESOURCE_LABELS.get(resource, resource)
    verb = 'read' if needed == READ else 'change'
    return f'This API key may not {verb} {label}.'


def parse(post, default=None):
    """{resource: access} from the key form (`resource_<name>` = none/read/
    write). Raises ValidationError for an unknown value or an empty choice.
    A form that sends no resource fields at all gets `default` (a copy) when
    a non-empty one is given; otherwise it is refused like an empty choice."""
    from django.core.exceptions import ValidationError
    if default and not any(f'resource_{r}' in post for r in RESOURCE_VALUES):
        return dict(default)
    out = {}
    for resource in RESOURCE_VALUES:
        value = (post.get(f'resource_{resource}') or NONE).strip().lower()
        if value == NONE:
            continue
        if value not in ACCESS_VALUES:
            raise ValidationError(f'Unknown access "{value}" for {RESOURCE_LABELS[resource]}.')
        out[resource] = value
    if not out:
        raise ValidationError('Choose at least one resource this key may use.')
    return out


def form_rows(scopes):
    """Rows for the key form: (value, label, help, current access)."""
    current = DEFAULT_NEW_KEY if scopes is None else scopes
    return [(value, label, help_text, current.get(value, NONE))
            for value, label, help_text in RESOURCES]


def summary(scopes):
    """[(label, access)] in form order; empty for an unrestricted key."""
    if scopes is None:
        return []
    return [(label, scopes[value]) for value, label, _ in RESOURCES if value in scopes]
