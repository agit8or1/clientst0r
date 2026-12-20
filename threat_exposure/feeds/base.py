"""The feed fetcher interface (119.2), shared by 119.6 (core feeds),
119.7 (ecosystem and vendor feeds) and 119.8 (news) so they can be built in
parallel.

A fetcher turns one IntelSource into normalized records. It never writes
models itself: the registry (119.6, feeds/registry.py) opens an
IntelFetchRun, calls `fetch`, hands the records to the store (119.9 for
advisories / threats, 119.8 for news), and records counts, checkpoint and a
redacted error. Rules every fetcher follows (PROGRAM 1.3 and owner
decisions):

* outbound HTTP only through threat_exposure.http (119.4): bounded timeout,
  limited retries with backoff, per-host rate limit, SSRF policy, generic
  User-Agent `Clientst0r/<version>`, never an e-mail address;
* incremental: start from `checkpoint` (cursor, Last-Modified, ETag) and
  return the next one; idempotent when replayed;
* public data only: no customer inventory or name is ever sent;
* no live network under tests (fixtures in threat_exposure/tests/fixtures/ti/);
* news is metadata only (headline, short sanitized summary, dates, link).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Protocol, runtime_checkable

RECORD_KINDS = ('advisory', 'threat_signal', 'news', 'lifecycle', 'supersedence', 'threat_facts')


@dataclass
class FeedRecord:
    """One normalized record. `kind` picks the store:
    advisory      payload keys follow models.Advisory / AdvisoryAffected
    threat_signal KEV / EPSS facts for a CVE (payload: cve, kev_*, epss_*)
    news          payload keys follow models.NewsItem
    lifecycle     product lifecycle dates (catalog, 119.3)
    supersedence  KB / update supersedence (catalog, 119.3)
    threat_facts  additive industries / regions for a non-CVE threat stored
                  by an earlier run of the same source (STIX relationships
                  that arrive on a later page, 119.8)"""
    kind: str
    source_record_id: str
    payload: dict[str, Any] = field(default_factory=dict)
    raw_ref: str = ''

    def __post_init__(self):
        if self.kind not in RECORD_KINDS:
            raise ValueError(f'unknown feed record kind {self.kind!r}')
        if not self.source_record_id:
            raise ValueError('a feed record needs its source record id')


@dataclass
class FetchResult:
    records: list[FeedRecord] = field(default_factory=list)
    checkpoint: dict[str, Any] = field(default_factory=dict)
    http_status: int | None = None
    not_modified: bool = False
    rate_limited_until: Any = None
    failed: int = 0
    errors: list[str] = field(default_factory=list)  # redacted, never a credential


@runtime_checkable
class FeedFetcher(Protocol):
    """Implemented by one module per source; registered by key with the
    119.6 registry."""
    key: str            # IntelSource.key it serves (built-in sources) or a fetcher type for custom feeds
    kinds: tuple        # IntelSource kinds it can serve
    default_interval_minutes: int

    def fetch(self, source, checkpoint: dict) -> FetchResult:  # pragma: no cover - protocol
        ...


def iter_records(results: Iterable[FetchResult]):
    for res in results:
        yield from res.records
