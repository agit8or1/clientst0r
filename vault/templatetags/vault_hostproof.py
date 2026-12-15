"""``{% hp_script "vault/hp/hpcrypto.js" %}``: a same-origin <script> with Subresource Integrity (151.16).

SRI pins the exact bytes of the high-security scripts the page loads, so a
tampered or stale copy in a cache or on a CDN-like proxy fails to run. It does
not protect against the server itself (the page carrying the hash comes from the
same origin) — see docs/vault_security/THREAT_MODEL.md.
"""
import base64
import hashlib
from functools import lru_cache

from django import template
from django.contrib.staticfiles import finders
from django.templatetags.static import static
from django.utils.html import format_html

register = template.Library()


@lru_cache(maxsize=16)
def _integrity(path, mtime):
    found = finders.find(path)
    with open(found, 'rb') as fh:
        digest = hashlib.sha384(fh.read()).digest()
    return 'sha384-' + base64.b64encode(digest).decode()


def integrity_for(path):
    import os
    found = finders.find(path)
    if not found:
        raise template.TemplateSyntaxError(f'static file {path!r} not found')
    return _integrity(path, os.path.getmtime(found))


@register.simple_tag
def hp_script(path):
    return format_html('<script src="{}" integrity="{}" defer></script>', static(path), integrity_for(path))
