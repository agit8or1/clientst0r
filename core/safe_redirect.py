"""Same-site redirect targets.

Every redirect whose target comes from the request (a ``next`` field, the
Referer header) goes through ``safe_next`` / ``safe_referer``. A target is
used only when Django's ``url_has_allowed_host_and_scheme`` accepts it for
this request's own host (and, on HTTPS, only an https or relative URL);
anything else gets the caller's fallback.

``startswith('/') and not startswith('//')`` is not enough on its own:
browsers treat ``/\\evil.example`` as ``//evil.example``. Backslashes,
control characters and leading or trailing whitespace are therefore refused
outright; a real same-site URL never contains them.
"""
import re

from django.utils.http import url_has_allowed_host_and_scheme

_UNSAFE = re.compile(r'[\x00-\x1f\x7f\\]')


def safe_next(request, candidate, fallback='/'):
    """Return ``candidate`` if it is a URL on this site, else ``fallback``.

    ``fallback`` may be a path or a URL pattern name (``redirect()`` resolves
    either); it is trusted and returned unchanged.
    """
    if (not isinstance(candidate, str) or not candidate or candidate != candidate.strip()
            or _UNSAFE.search(candidate)):
        return fallback
    if url_has_allowed_host_and_scheme(candidate, allowed_hosts={request.get_host()},
                                       require_https=request.is_secure()):
        return candidate
    return fallback


# Same-site URLs that are not pages a person was on. A request the service
# worker makes itself (its offline-copy fetch) carries /sw.js as its Referer,
# and redirecting "back" there showed the worker's source as a page (seen
# after switching to Global View with "stay on page").
_NOT_PAGES = re.compile(r'^/(?:sw\.js$|favicon\.ico$|csp-report/|static/|media/)')


def safe_referer(request, fallback='/'):
    """The Referer if it is a page on this site, else ``fallback``."""
    from urllib.parse import urlsplit
    referer = safe_next(request, request.META.get('HTTP_REFERER'), fallback)
    if referer != fallback and _NOT_PAGES.match(urlsplit(referer).path or '/'):
        return fallback
    return referer


def safe_post_next(request, fallback='/'):
    """The POSTed ``next`` field if it is on this site, else ``fallback``."""
    return safe_next(request, request.POST.get('next'), fallback)


def safe_redirect(request, candidate, fallback='/'):
    """``redirect()`` to ``candidate`` when it is a URL on this site, else to
    ``fallback`` (a trusted path or URL pattern name)."""
    from django.shortcuts import redirect
    return redirect(safe_next(request, candidate, fallback))


def redirect_to_current_path(request, fallback='/'):
    """Redirect back to the page that was requested (the PRG pattern after a
    form error). ``request.path`` is the path Django routed here, but it is
    still checked like any other request-derived target, so a path that a
    browser would read as another host (``//host``, ``/\\host``) can never
    become a redirect."""
    return safe_redirect(request, request.path, fallback)
