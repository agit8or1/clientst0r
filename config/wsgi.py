"""
WSGI config for Clientst0r
"""
import gc
import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

application = get_wsgi_application()


def _freeze_startup_objects():
    """Load the URLconf (and with it every view module) now, then move
    everything allocated so far out of the garbage collector's reach.

    The modules, classes and URL patterns live as long as the worker, but the
    collector's full passes walk all of them again: with ~200k such objects a
    full pass took ~150 ms in the middle of whichever request triggered it.
    gc.freeze() leaves them out of those passes; objects made by requests are
    collected as before."""
    try:
        from django.urls import get_resolver
        get_resolver().url_patterns  # noqa: B018 - imports the views
    except Exception:  # pragma: no cover - the first request reports it as before
        pass
    warm = os.environ.get('CLIENTST0R_WARM_WORKERS', '1') != '0'
    if warm:
        warm_urls()
    gc.collect()
    gc.freeze()
    if warm:
        start_template_warmup()


def warm_urls():
    """Build the URL resolver's reverse tables for every namespace now (the
    first reverse() in a worker otherwise paid ~0.3-1.5 s). Cheap, so it runs
    before the worker takes requests."""
    try:
        from django.urls import get_resolver

        def walk(resolver, depth=0):
            resolver.reverse_dict  # noqa: B018 - builds the tables
            if depth < 8:
                for _prefix, sub in list(resolver.namespace_dict.values()):
                    walk(sub, depth + 1)
        walk(get_resolver())
    except Exception:  # pragma: no cover
        pass


def _template_names(engine):
    from pathlib import Path
    names = set()
    for loader in engine.template_loaders:
        for inner in getattr(loader, 'loaders', [loader]):
            get_dirs = getattr(inner, 'get_dirs', None)
            for d in (get_dirs() if get_dirs else []):
                root = Path(d)
                if root.is_dir():
                    names.update(str(p.relative_to(root)) for p in root.rglob('*.html'))
    return sorted(names)


def warm_templates(freeze=True):
    """Compile every template into the cached loader, the layout first.

    Each page otherwise compiled its templates on its first visit in each
    worker: 0.2-1 s extra per page for the first minutes after an update's
    reload, across eight workers. Read-only: no database access, nothing
    rendered. A template that does not compile (an unused third-party one)
    is skipped; its page reports the error as before. Afterwards the compiled
    templates, which live as long as the worker, leave the collector's full
    passes like the startup objects."""
    try:
        from django.conf import settings
        from django.template import engines
        from django.template.backends.django import DjangoTemplates
        if settings.DEBUG:  # no cached loader: compiled templates would not be kept
            return 0
        done = 0
        for backend in engines.all():
            if not isinstance(backend, DjangoTemplates):
                continue
            engine = backend.engine
            names = _template_names(engine)
            first = [n for n in ('base.html', 'core/_primary_nav.html', 'core/_primary_nav_group.html')
                     if n in names]
            for name in first + [n for n in names if n not in first]:
                try:
                    engine.get_template(name)
                    done += 1
                except Exception:
                    pass
        if freeze:
            gc.collect()
            gc.freeze()
        return done
    except Exception:  # pragma: no cover
        return 0


def start_template_warmup():
    """warm_templates() in a background thread, so the worker takes requests
    straight away: on an update's reload gunicorn retires the old workers as
    soon as the new ones are spawned, and a longer boot would hold requests
    in the socket queue for those seconds."""
    import threading
    t = threading.Thread(target=warm_templates, name='clientst0r-template-warmup', daemon=True)
    t.start()
    return t


if os.environ.get('CLIENTST0R_GC_FREEZE', '1') != '0':
    _freeze_startup_objects()
