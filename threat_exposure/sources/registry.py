"""Fetcher and record-sink registry (119.4): the plumbing around the
119.2 `feeds.base.FeedFetcher` contract.

    register_fetcher(fetcher)        a FeedFetcher (or a FeedConnector); by its key
    fetcher_for(source) -> fetcher | None
                                     a built-in source by its key, a custom source by
                                     `checkpoint['fetcher']` (a fetcher type key)
    fetchers() -> {key: fetcher}
    register_sink(kind, func)        func(source, records, run) -> (new, updated, failed)
    sink_for(kind) -> func | None

The fetchers are registered by their owning ids (119.6 / 119.7 / 119.8, from
`feeds/registry.py` or their own modules); the stores register sinks per
record kind (119.9 advisories and threat signals, 119.8 news, 119.3
lifecycle and supersedence). `runner.run_source` ties them together.
"""
from __future__ import annotations

from ..feeds.base import RECORD_KINDS, FeedFetcher

_FETCHERS: dict = {}
_SINKS: dict = {}


def register_fetcher(fetcher):
    if not isinstance(fetcher, FeedFetcher):
        raise TypeError(f'{fetcher!r} does not implement feeds.base.FeedFetcher')
    if not getattr(fetcher, 'key', ''):
        raise ValueError('a fetcher needs a key')
    _FETCHERS[fetcher.key] = fetcher
    return fetcher


def unregister_fetcher(key):
    _FETCHERS.pop(key, None)


def fetchers():
    return dict(_FETCHERS)


def fetcher_for(source):
    if source is None:
        return None
    found = _FETCHERS.get(source.key)
    if found is None and not source.is_builtin:
        found = _FETCHERS.get(str((source.checkpoint or {}).get('fetcher') or ''))
    if found is not None and getattr(found, 'kinds', None) and source.kind not in found.kinds:
        return None
    return found


def register_sink(kind, func):
    if kind not in RECORD_KINDS:
        raise ValueError(f'unknown record kind {kind!r}')
    _SINKS[kind] = func
    return func


def unregister_sink(kind):
    _SINKS.pop(kind, None)


def sink_for(kind):
    return _SINKS.get(kind)
