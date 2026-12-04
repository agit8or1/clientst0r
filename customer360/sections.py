"""Customer 360 sections on the customer page (Phase 116.2).

The customer page (accounts:organization_detail, accounts/client_workspace.py)
keeps its built-in tabs and URLs (``?tab=tickets`` ...). Customer 360 areas
add their own sections here; the workspace shows each one as a further tab
at ``?tab=<key>``:

    from customer360.sections import register_section
    register_section('vendors', 'Vendors', 'fa-handshake',
                     'customer360/sections/vendors.html', order=65,
                     visible=lambda request, org: ...,   # cheap: runs on every customer page
                     context=lambda request, org: {...}, # runs only when the section is open
                     group='business')

Rules:

* ``visible(request, org)`` runs for every section on every customer page,
  so it must be cheap (a permission check and at most one ``exists()``). A
  section is visible only when the user may see it AND it has data or the
  user can create its first record. Use customer360.access for the
  permission part; it is memoized per request.
* ``context(request, org)`` runs only for the section being shown; its dict
  is the template's ``ws``. The template is included inside the workspace
  page, with ``organization``, ``c360_section`` and ``ws`` in context.
* ``order`` places the tab among the built-in tabs, which sit at
  0 (Overview), 10 (Tickets), 20 (Assets), 30 (RMM), 40 (Contacts),
  50 (Documents), 60 (Passwords), 70 (Contracts), 80 (Billing),
  90 (Projects), 100 (Activity), 110 (Members). Ties keep registration order.
* ``group`` is one of GROUPS; it labels the section in the workspace
  (``data-group`` on the tab) and keeps related sections together when they
  share an order range.
* Keys are lowercase letters only (the workspace tab strip and its tests
  read ``data-key="[a-z]+"``) and may not reuse a built-in tab key.

Sections register from ``customer360/register_<area>.py`` modules, which
the app imports at start-up (customer360.apps).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Optional

GROUPS = ('profile', 'environment', 'business', 'operations', 'quality')

_KEY_RE = re.compile(r'^[a-z]{2,30}$')


@dataclass(frozen=True)
class Section:
    key: str
    title: str
    icon: str
    template: str
    order: int
    visible: Callable
    context: Callable
    group: str
    seq: int = 0

    def is_visible(self, request, org) -> bool:
        try:
            return bool(self.visible(request, org))
        except Exception:  # noqa: BLE001 — a broken section never breaks the customer page
            import logging
            logging.getLogger(__name__).exception('Customer 360 section %s visibility failed', self.key)
            return False

    def build_context(self, request, org) -> dict:
        return dict(self.context(request, org) or {})


_SECTIONS: dict[str, Section] = {}


def _builtin_keys():
    from accounts.client_workspace import TAB_KEYS
    return set(TAB_KEYS)


def _deny(request, org):
    return False


def _empty(request, org):
    return {}


def register_section(key, title, icon, template, order=200, visible=None, context=None, group='profile'):
    """Add (or replace, same key) a Customer 360 section. `visible` defaults
    to never visible, so a section without a rule is not shown."""
    if not _KEY_RE.match(key or ''):
        raise ValueError(f'Section key {key!r} must be 2–30 lowercase letters.')
    if key in _builtin_keys():
        raise ValueError(f'Section key {key!r} is a built-in customer page tab.')
    if group not in GROUPS:
        raise ValueError(f'Section group {group!r} must be one of {", ".join(GROUPS)}.')
    seq = _SECTIONS[key].seq if key in _SECTIONS else len(_SECTIONS)
    section = Section(key=key, title=str(title), icon=icon, template=template, order=int(order),
                      visible=visible or _deny, context=context or _empty, group=group, seq=seq)
    _SECTIONS[key] = section
    return section


def unregister_section(key):
    _SECTIONS.pop(key, None)


def get_section(key) -> Optional[Section]:
    return _SECTIONS.get(key)


def all_sections():
    return sorted(_SECTIONS.values(), key=lambda s: (s.order, s.seq))


def visible_sections(request, org):
    """Sections this request may see for `org`, in display order."""
    return [s for s in all_sections() if s.is_visible(request, org)]
