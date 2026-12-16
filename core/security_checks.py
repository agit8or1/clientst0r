"""System checks for security settings Django's own checks cannot see."""
from django.conf import settings
from django.core.checks import Error, Tags, register


def check_csrf_middleware(app_configs=None, **kwargs):
    """Stands in for Django's security.W003 (silenced in config/settings.py).

    W003 looks for the literal 'django.middleware.csrf.CsrfViewMiddleware'
    path, so it always fired for core.csrf_middleware.MultiDomainCsrfViewMiddleware.
    This check accepts any configured CsrfViewMiddleware subclass, fails when
    there is none, and runs on every `check`, not only with --deploy.
    """
    from django.middleware.csrf import CsrfViewMiddleware
    from django.utils.module_loading import import_string
    for path in getattr(settings, 'MIDDLEWARE', None) or []:
        try:
            cls = import_string(path)
        except ImportError:
            continue
        if isinstance(cls, type) and issubclass(cls, CsrfViewMiddleware):
            return []
    return [Error(
        'No CSRF middleware is configured: MIDDLEWARE has no CsrfViewMiddleware or subclass of it.',
        hint="Add 'core.csrf_middleware.MultiDomainCsrfViewMiddleware' to MIDDLEWARE.",
        id='core.E052')]


def register_checks():
    register(check_csrf_middleware, Tags.security)
