"""119.3 Normalized technology catalog (spec section 7).

Public interface (the 119.5 inventory writers and the 119.10 correlator call
these; nothing here makes an outbound call):

    resolve(vendor, product, version) -> CatalogMatch(product, edition, version_parsed, basis, confidence, ...)
    resolve_many(items) -> [CatalogMatch]       one catalog read for the whole batch
    get_index() -> CatalogIndex                 .family_ids(product_id) for family matches
    versions.evaluate(version, ranges, fixed=, fixed_builds=, scheme=, vendor_scheme=, backports=)
    versions.compare / versions.parse / versions.validate_ranges
    review.record_unmatched(rows)               feed unmatched / ambiguous strings to the review queue
    lifecycle.lifecycle_state(product) / lifecycle.fix_installed(required, installed, product)

Only a deterministic match (``CatalogMatch.deterministic``: identifier,
exact or normalized alias, product name, token alias) may confirm that a
customer is affected; a fuzzy suggestion never does (audit B7).
"""
from .resolver import CatalogMatch, get_index, invalidate, resolve, resolve_many  # noqa: F401

__all__ = ['CatalogMatch', 'get_index', 'invalidate', 'resolve', 'resolve_many']
