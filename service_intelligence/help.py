"""115.17: contextual help for each Service Intelligence capability.

One entry per capability screen: a short text shown next to the control and
a link to its section of the Service Intelligence guide (Clientst0r Docs,
docs/SERVICE_INTELLIGENCE.md). Templates use

    {% include "service_intelligence/_help.html" with help_key="closure_review" %}

and core/tests check that every `heading` is a real heading of the guide, so a
help link never points at nothing.
"""
from __future__ import annotations

from django.urls import reverse

from . import branding

GUIDE_SLUG = 'service-intelligence'

# key: (capability key from branding.CAPABILITIES, title, text, guide heading)
HELP = {
    'reply_rules': ('communication', 'Reply rules',
                    'Rules check replies to customers before they are sent; the enforcement level decides whether '
                    'a finding informs, warns, needs acknowledgment, correction or approval.', 'Reply rules'),
    'response_review': ('communication', 'Response review',
                        'Analyze response lists possible concerns about the wording with a reason and a suggestion; '
                        'apply or ignore each one. Built-in checks work without AI; AI review and rewrites are '
                        'optional.', 'Response review'),
    'preferences': ('communication', 'Communication preferences',
                    "How a customer or contact wants to be written to; shown in the reply editor and used by the "
                    'response review.', 'Customer communication preferences'),
    'quality_reporting': ('insights', 'Communication quality reporting',
                          'Recurring concerns, scores, triggered rules, acknowledgments and overrides. Coaching '
                          'input, not a basis for discipline on its own.', 'Communication quality reporting'),
    'checklist': ('workflow', 'Ticket checklist',
                  'Steps with dependencies, approvals, evidence and subtasks. Recommended templates match the '
                  "ticket's type, queue, priority or subject.", "A ticket's checklist"),
    'process_flow': ('workflow', 'Process flow', 'IF/THEN branches on step outcomes, shown as a flow.',
                     'Branches and the process flow'),
    'templates': ('workflow', 'Checklist templates',
                  'Versioned templates: drafts are approved before use, tickets keep the version they started '
                  'with.', 'Checklist templates'),
    'workflow_generation': ('workflow', 'Workflow generation',
                            'A proposed checklist built from the ticket, inactive until you approve it. Disruptive '
                            'steps wait for answers first.', 'Workflow generation (OPTIONAL AI)'),
    'knowledge': ('resolution', 'Knowledge reuse',
                  'Template success rates, improvement and duplicate suggestions, and recurring issues; nothing '
                  'published changes without approval.', 'Knowledge reuse and template success rates'),
    'visit': ('field_service', 'Visit preparation', 'A checklist tied to a dispatch appointment, completed from a '
              'phone.', 'Preparing a visit'),
    'dispatch': ('field_service', 'Checklist progress on the dispatch board',
                 "Each appointment shows its ticket's checklist progress.", 'Preparing a visit'),
    'closure': ('quality', 'Closure requirements',
                'What must be done before a ticket closes; an authorized override is audited.',
                'Closing a ticket with requirements'),
    'closure_review': ('quality', 'Closure review',
                       'Looks for missing documentation, unanswered customer questions and knowledge base '
                       'opportunities before closing. Built-in checks; AI review is optional.', 'Closure review'),
    'resolution': ('resolution', 'Suggested solutions and AI notes',
                   'OPTIONAL AI troubleshooting suggestions and internal notes, unverified until reviewed.',
                   'Resolution Intelligence (OPTIONAL AI)'),
    'kb': ('resolution', 'Service Intelligence and the knowledge base',
           'Checklist steps can be built from an article; resolutions and recurring issues suggest new articles.',
           'Knowledge reuse and template success rates'),
    'settings': ('insights', 'Service Intelligence settings',
                 'Independent switches for every OPTIONAL AI part, limits, retention and customer exclusions.',
                 'The settings page'),
}


def anchor(heading: str) -> str:
    from core.guides import _slug
    return _slug(heading, {})


def entry(key: str) -> dict:
    """{'title', 'text', 'url', 'capability', 'name', 'icon'} or {} for an unknown key."""
    row = HELP.get(key)
    if row is None:
        return {}
    capability, title, text, heading = row
    cap_title = next((t for k, t, _h in branding.CAPABILITIES if k == capability), branding.NAME)
    try:
        url = reverse('core:guide', args=[GUIDE_SLUG]) + '#' + anchor(heading)
    except Exception:  # noqa: BLE001 — docs URL missing: text only
        url = ''
    return {'title': title, 'text': text, 'url': url, 'capability': cap_title, 'name': branding.NAME,
            'icon': branding.ICON}
