"""One plain sentence for a deletion the database refused (RESTRICT / PROTECT).

A location can be named in a collection authorization of Cryptographic Security
(158.2). It then stays, and so does a customer that owns it while another
customer's authorization names it. Who may not open authorizations reads only
that other records refer to it: never which ones, or whose.
"""
from __future__ import annotations


def _authorizations(user, objects):
    """How many of the records are authorizations this person may open."""
    from crypto_security import access
    from crypto_security.models import CollectionAuthorization
    rows = [row for row in objects if isinstance(row, CollectionAuthorization)]
    if user.is_superuser:       # also while the module is off: they can switch it on and look
        return len(rows)
    return sum(access.has_perm(user, row.organization, 'crypto_manage_authorization') for row in rows)


def explain(exc, user, name, instead) -> str:
    """`name` is what was to be deleted, `instead` what to do in its place."""
    objects = getattr(exc, 'restricted_objects', None) or getattr(exc, 'protected_objects', None) or ()
    if not objects and exc.args:        # a refusal written by us, such as a legal hold
        return f'{exc.args[0]} {instead}'
    count = _authorizations(user, objects)
    if count:
        subject = '1 authorization in Cryptographic Security refers' if count == 1 else (
            f'{count} authorizations in Cryptographic Security refer')
        why = f'{subject} to it. A revoked one counts too, because it shows what was allowed.'
    else:
        why = 'Other records still refer to it.'
    return f'{name} can\'t be deleted. {why} {instead}'
