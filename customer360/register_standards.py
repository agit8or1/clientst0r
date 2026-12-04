"""Technology Standards section on the customer page (116.6 / 116.7)."""
from . import standards_section
from .sections import register_section


def _context(request, org):
    return standards_section.section_context(request, org) or {}


register_section(standards_section.SECTION_KEY, standards_section.SECTION_LABEL, standards_section.SECTION_ICON,
                 'customer360/_section_standards.html', order=95, visible=standards_section.visible,
                 context=_context, group='business')
