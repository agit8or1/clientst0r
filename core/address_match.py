"""Exact comparison of e-mail addresses in the database (117.185).

`iexact` follows the collation of the column. MariaDB's utf8mb4_unicode_ci
also ignores accents and other look-alike characters, so an address on a
look-alike domain would count as somebody else's. Wherever an address decides
who somebody is, or what they may see, use `same_address` instead.
"""
import string

from django.db import connection
from django.db.models import F, Q
from django.db.models.functions import Collate, Lower
from django.db.models.lookups import Exact

_ASCII_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)


def ascii_lower(address):
    """Lower case for A to Z only: other characters never turn into them."""
    return (address or '').strip().translate(_ASCII_LOWER)


def same_address(field, address):
    """Q: `field` holds this address; only upper and lower case may differ."""
    address = ascii_lower(address)
    if not address:
        return Q(pk__in=[])
    match = Q(**{f'{field}__iexact': address})
    if connection.vendor == 'mysql':
        match &= Q(Exact(Collate(Lower(F(field)), 'utf8mb4_bin'), address))
    return match
