"""Registers each Service Intelligence area's section in the ticket panel
(115.15). Imported once from ServiceIntelligenceConfig.ready()."""
from service_intelligence.panel import register_section


def _workflows_context(request, ticket, page):
    from service_intelligence import workflows_panel
    # The ticket page already read the checklist rows: reuse them (no query).
    return {'si_workflows': workflows_panel.panel_context(request, ticket, items=page.get('checklist_items'))}


def _quality_context(request, ticket, page):
    from service_intelligence import quality_panel
    return quality_panel.panel_context(request, ticket)


def _staff(request, ticket):
    from psa.visibility import is_msp_staff
    return is_msp_staff(request.user)


def _communication_context(request, ticket, page):
    from service_intelligence import communication_panel
    composer = page.get('si_comm') or {}
    # The composer already read the preferences: reuse them (no query).
    return {'si_communication': communication_panel.panel_context(
        request, ticket, preferences=composer.get('preferences'))}


def register_all():
    from service_intelligence import field_panel, quality_panel
    register_section('communication', 'Communication', 'service_intelligence/_panel_communication.html',
                     order=20, visible=_staff, icon='fa-comments', context=_communication_context)
    register_section('workflows', 'Checklist', 'service_intelligence/_panel_workflows_section.html', order=30,
                     visible=_staff, icon='fa-list-check', context=_workflows_context, heading=False)
    register_section('quality', 'Closure readiness', 'service_intelligence/_panel_quality.html', order=60,
                     visible=quality_panel.visible, icon='fa-clipboard-check', context=_quality_context)
    register_section('field', 'Visit preparation', 'service_intelligence/_panel_field.html', order=40,
                     visible=_staff, icon='fa-truck-fast', context=field_panel.panel_context)
