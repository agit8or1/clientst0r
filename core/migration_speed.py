"""Faster migration-state rendering for `manage.py migrate` (roadmap 51.158).

Applying a migration re-renders the historical models it touches, and with this
project's ~880 interconnected models almost every relational operation
re-renders nearly all of them. Each re-render deconstructs every ForeignKey,
and `ForeignKey.deconstruct()` asks the global app registry for the swappable
setting of its target (`apps.get_swappable_settings_name`), a scan over every
installed model. Django caches that lookup with `functools.cache`, but the cache
lives on the class method, so every `StateApps.clear_cache()` (each model the
migration state registers) also empties the global registry's cache: the scan
runs thousands of times per migration. It was about a third of the time spent
rendering migration state.

The answer only depends on the settings and the installed (global) models,
neither of which a migration run changes, so while `migrate` runs the global
registry gets its own cache, which only `apps.clear_cache()` on the global
registry itself empties (installed apps or AUTH_USER_MODEL changing, as in
tests). Migration states (StateApps) are untouched, and the patch is removed
when the command finishes.
"""
import functools
from contextlib import contextmanager

from django.apps import apps as global_apps
from django.apps.registry import Apps

_ATTR = 'get_swappable_settings_name'


def _uncached_lookup():
    fn = Apps.get_swappable_settings_name
    return getattr(fn, '__wrapped__', None)


@contextmanager
def global_swappable_cache(registry=global_apps):
    """Give `registry` an instance-level cache for get_swappable_settings_name.

    No-op (yields False) when Django's implementation is not the expected
    cached method, or when the registry already has an instance override.
    """
    lookup = _uncached_lookup()
    if lookup is None or _ATTR in vars(registry):
        yield False
        return
    setattr(registry, _ATTR, functools.cache(functools.partial(lookup, registry)))
    try:
        yield True
    finally:
        vars(registry).pop(_ATTR, None)
