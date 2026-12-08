"""115.15: the one Service Intelligence panel on the ticket page.

Each part of Service Intelligence registers its own section once, at import
time (for example from its AppConfig.ready() or its views module):

    from service_intelligence.panel import register_section

    register_section('checklist', 'Checklist', 'service_intelligence/_checklist_section.html',
                     order=30, visible=lambda request, ticket: True)

`template` is a template name (or a Template object). It is included with the ticket page's context plus
`ticket`, `si_section` (the Section) and `request`. `visible(request,
ticket)` decides per request; keep it cheap (no query per row, ideally none —
psa:ticket_detail has a query budget in core/tests/test_page_budgets.py) and
fail closed: a callable that raises hides its section. AI controls inside a
section check service_intelligence.switches.ai_feature_enabled() themselves.

With no visible section the panel renders nothing at all.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable, Optional

logger = logging.getLogger('service_intelligence.panel')


@dataclass(frozen=True)
class Section:
    key: str
    title: str
    template: str
    order: int = 100
    visible: Optional[Callable] = None
    icon: str = ''
    context: Optional[Callable] = None
    heading: bool = True  # False: the section template draws its own heading

    @property
    def help_key(self) -> str:
        """115.17: the contextual help entry (service_intelligence.help) for this section."""
        return SECTION_HELP.get(self.key, '')


SECTION_HELP = {'communication': 'reply_rules', 'workflows': 'checklist', 'quality': 'closure', 'field': 'visit',
                'resolution_suggestions': 'resolution', 'resolution_note': 'resolution'}


_REGISTRY: dict = {}


def register_section(key, title, template, order=100, visible=None, icon='', context=None, heading=True):
    """Add (or replace, by key) a panel section. `visible` is
    callable(request, ticket) -> bool; None means always visible. `context` is
    callable(request, ticket, page) -> dict merged into the panel's template
    context (use a key unique to the section); `page` is the ticket page's
    context, so a section can reuse what the page already read instead of
    querying again. It runs only for visible sections."""
    if visible is not None and not callable(visible):
        raise TypeError('visible must be callable(request, ticket) -> bool')
    if context is not None and not callable(context):
        raise TypeError('context must be callable(request, ticket, page) -> dict')
    section = Section(key=key, title=str(title), template=template, order=order, visible=visible, icon=icon,
                      context=context, heading=heading)
    _REGISTRY[key] = section
    return section


def unregister_section(key):
    """Remove a section (tests)."""
    _REGISTRY.pop(key, None)


def registered_sections():
    return sorted(_REGISTRY.values(), key=lambda s: (s.order, s.key))


def sections_for(request, ticket):
    """The sections this request may see on this ticket, in order."""
    out = []
    for section in registered_sections():
        if section.visible is None:
            out.append(section)
            continue
        try:
            if section.visible(request, ticket):
                out.append(section)
        except Exception:  # noqa: BLE001 — a broken section hides itself, never the page
            logger.exception('Service Intelligence panel section %s failed its visibility check', section.key)
    return out


def build_context(request, ticket, page=None):
    """Template context for the panel body: the visible sections and what
    their `context` callables add. `page` is extra context the caller already
    has (the panel view passes the ticket's checklist rows). A broken section
    is logged and shows nothing; it never breaks the panel."""
    from service_intelligence import branding
    sections = sections_for(request, ticket)
    ctx = dict(page or {})
    for section in sections:
        if section.context is None:
            continue
        try:
            ctx.update(section.context(request, ticket, ctx) or {})
        except Exception:  # noqa: BLE001
            logger.exception('Service Intelligence section %s context failed', section.key)
    ctx.update({'ticket': ticket, 'request': request, 'si_sections': sections,
                'si_name': branding.NAME, 'si_icon': branding.ICON, 'si_tagline': branding.TAGLINE})
    return ctx
