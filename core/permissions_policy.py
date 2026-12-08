"""Per-view opt-in for browser features the site-wide Permissions-Policy turns off.

`config.settings.PERMISSIONS_POLICY` disables the camera, microphone and
geolocation on every page. A field page that needs one of them (the asset
scanner's camera, dictation's microphone, the location stamped on a
signature) opts in for this origin only, with the decorator below; every
other page keeps the feature off. The browser still asks the user before a
page may use any of them.

    @allow_browser_features('camera')
    def asset_scan(request): ...
"""
from functools import wraps

# Features a view may turn on. Anything else stays as settings say.
ALLOWED = frozenset({'camera', 'microphone', 'geolocation'})
ATTR = '_permissions_policy_self'


def allow_browser_features(*features):
    unknown = set(features) - ALLOWED
    if unknown:
        raise ValueError(f'Not an opt-in browser feature: {", ".join(sorted(unknown))}')

    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            response = view_func(request, *args, **kwargs)
            current = set(getattr(response, ATTR, ()) or ())
            setattr(response, ATTR, current | set(features))
            return response
        return wrapper
    return decorator


def self_allowed(response):
    """Features this response opted into (see SecurityHeadersMiddleware)."""
    return set(getattr(response, ATTR, ()) or ()) & ALLOWED
