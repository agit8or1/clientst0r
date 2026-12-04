"""Contracts & Licensing (116.19) and Lifecycle & Roadmap (116.20) sections.

Neither model is registered with customer360.verification: budget lines are
financial records behind their own permission (the shared verify page only
checks ``assets_edit``), and roadmap items are plans, not facts about the
customer's environment.
"""
from .sections import register_section


def _finance_visible(request, org):
    from .finance import section_visible
    return section_visible(request, org)


def _finance_context(request, org):
    from .finance import section_context
    return section_context(request, org)


def _roadmap_visible(request, org):
    from .roadmap_section import section_visible
    return section_visible(request, org)


def _roadmap_context(request, org):
    from .roadmap_section import section_context
    return section_context(request, org)


register_section('finance', 'Contracts & Licensing', 'fa-file-signature', 'customer360/finance/_section.html',
                 order=82, visible=_finance_visible, context=_finance_context, group='business')
register_section('lifecycle', 'Lifecycle & Roadmap', 'fa-road', 'customer360/finance/_section_roadmap.html',
                 order=87, visible=_roadmap_visible, context=_roadmap_context, group='business')
