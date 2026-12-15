"""Vendor prioritisation by customer inventory (119.7, requirement 8.17).

Vendor advisory sources (MSRC, Red Hat, Siemens, FortiGuard ...) matter most
when a customer actually runs that vendor's products. This module reads the
119.5 technology inventory (current observations, the catalog manufacturer
when identified, else the reported vendor) and:

* `inventory_vendors()` -> {normalized vendor: observation count};
* `boosted_sources()` -> {source key: (vendor label, count)} for vendor
  sources whose vendor appears in the inventory;
* `effective_priority(source, boosted)` -> the order the feed job runs
  sources in: a boosted vendor source runs `BOOST` places earlier than its
  configured priority (and wins ties); every other source keeps its priority.

It never sends inventory anywhere: the inventory only decides the order in
which already-enabled local fetchers run, and which disabled vendor sources the
source page recommends.
"""
from __future__ import annotations

import re

BOOST = 10
MAX_ROWS = 50000

# Built-in vendor sources and the vendor names (normalized) they cover.
VENDOR_SOURCES = {
    'msrc': ('Microsoft', ('microsoft', 'microsoft corporation')),
    'csaf_redhat': ('Red Hat', ('red hat', 'redhat', 'red hat inc')),
    'csaf_siemens': ('Siemens', ('siemens', 'siemens ag')),
    'fortiguard_psirt': ('Fortinet', ('fortinet', 'fortinet inc', 'fortigate')),
}


def normalize(name):
    return re.sub(r'\s+', ' ', re.sub(r'[^a-z0-9 ]+', ' ', str(name or '').lower())).strip()


def inventory_vendors():
    """{normalized vendor: number of current observations} over every customer (bounded)."""
    from ..models import InventoryObservation
    counts = {}
    rows = (InventoryObservation.objects.filter(is_current=True)
            .values_list('product__manufacturer__normalized_name', 'vendor_reported')[:MAX_ROWS])
    for catalog_name, reported in rows:
        key = normalize(catalog_name or reported)
        if key:
            counts[key] = counts.get(key, 0) + 1
    return counts


def boosted_sources(vendors=None):
    vendors = inventory_vendors() if vendors is None else vendors
    out = {}
    for key, (label, names) in VENDOR_SOURCES.items():
        n = sum(vendors.get(normalize(v), 0) for v in names)
        if n:
            out[key] = (label, n)
    return out


def effective_priority(source, boosted):
    prio = source.priority if source.priority is not None else 100
    return prio - BOOST if source.key in boosted else prio
