"""Vendor directory: which records and assets a product concerns, and questions to send (158).

Nothing here contacts a vendor. `letter()` only produces text for a person to
review, copy and send themselves.
"""
from __future__ import annotations

from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from assets.models import Asset

from .models import CryptoRecord, VendorProduct

CHECK_AGAIN = timedelta(days=180)
QUESTIONS = (
    'Which released versions support ML-KEM (FIPS 203) for key establishment, alone or in a hybrid mode?',
    'Which released versions support ML-DSA (FIPS 204) or SLH-DSA (FIPS 205) for signatures and certificates?',
    'If there is no support yet: which date have you published for general availability?',
    'Which firmware, licence or hardware is needed? Does the current model remain usable?',
    'Is it on by default? How does an administrator see that a connection used it?',
    'Can the older algorithms be switched off, and what stops working then?',
    'Until when do current models and versions receive security updates?',
    'Please send a link to the public documentation.',
)


def due(product, today=None):
    """A statement nobody has checked for half a year."""
    return product.verified_on is not None and (today or timezone.localdate()) - product.verified_on > CHECK_AGAIN


def _limit(rows, ids):
    return rows if ids is None else rows.filter(organization_id__in=ids)


def records(product, ids):
    """Records of this product at the customers `ids` (None = every customer)."""
    return _limit(CryptoRecord.objects.filter(
        vendor__iexact=product.vendor, component__icontains=product.product, retired_at=None), ids)


def assets(product, ids):
    return _limit(Asset.objects.filter(manufacturer__iexact=product.vendor).filter(
        Q(model__icontains=product.product) | Q(name__icontains=product.product)), ids)


class Directory:
    """Finds the entry for a record without a query each."""

    def __init__(self):
        self.by_vendor = {}
        for row in VendorProduct.objects.all():
            self.by_vendor.setdefault(row.vendor.casefold(), []).append((row.product.casefold(), row))

    def find(self, vendor, component):
        name = component.casefold()
        fits = [(len(product), row.pk, row) for product, row in self.by_vendor.get(vendor.casefold(), ())
                if product in name]
        return max(fits)[2] if fits else None


def letter(product):
    """Text of a request for information. It names no customer."""
    own = [line.strip() for line in product.open_questions.splitlines() if line.strip()]
    lines = [f'{number}. {text}' for number, text in enumerate([*QUESTIONS, *own], 1)]
    return (f'Subject: Post-quantum support in {product}\n\nHello,\n\nWe use {product} and are planning the move to '
            f'post-quantum cryptography. Could you answer these questions?\n\n' + '\n'.join(lines) + '\n\nThank you.')
