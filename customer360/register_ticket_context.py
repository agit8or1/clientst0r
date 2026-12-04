"""116.24 Customer context: the Service Intelligence ticket panel section
(loaded with the panel, MSP staff only)."""
from service_intelligence.panel import register_section as register_panel_section

from . import ticket_context

register_panel_section('customer_context', 'Customer context', 'customer360/_ticket_context_panel.html', order=12,
                       visible=ticket_context.panel_visible, icon='fa-address-card',
                       context=ticket_context.panel_context)
