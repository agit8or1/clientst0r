"""Service Intelligence name, tagline and icon (115.17).

Every page, panel, menu entry and help text that shows a Service Intelligence
part uses these constants, so the capability has one name and one icon
wherever it appears. ICON is a Font Awesome 6 class present in the vendored
static/vendor/fontawesome/6.5.1 (no CDN).
"""

NAME = 'Service Intelligence'
TAGLINE = 'Smarter tickets. Better communication. Consistent results.'
ICON = 'fa-compass'

# The six capabilities, each with the one-line contextual help shown on the
# administration page and as tooltips (key, title, help).
CAPABILITIES = (
    ('communication', 'Communication Intelligence',
     'Reply rules, response review, tone and clarity, and each customer\'s and contact\'s communication preferences.'),
    ('resolution', 'Resolution Intelligence',
     'Troubleshooting recommendations, internal notes, past resolutions and knowledge base suggestions.'),
    ('workflow', 'Workflow Intelligence',
     'Ticket checklists, process flows with branching, and reusable, versioned templates.'),
    ('field_service', 'Field Service Intelligence',
     'Onsite visit preparation: technician checklists, equipment, dispatch and onsite documentation.'),
    ('quality', 'Quality Intelligence',
     'Closure requirements, documentation completeness and resolution checks before a ticket is closed.'),
    ('insights', 'Service Insights',
     'Reporting on recurring issues, communication trends and coaching opportunities.'),
)
