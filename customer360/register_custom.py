"""Custom sections on the customer page (116.23): one "Custom" tab holding
every custom section that applies to the customer and that the user may read."""
from .sections import register_section


def _visible(request, org):
    from . import access
    if not access.can_view(request, org):
        return False
    from . import custom_sections as cs
    return bool(cs.readable_sections(request, org))


def _context(request, org):
    from . import custom_sections as cs
    from .models import CustomSectionRecord
    out = []
    template = cs.customer_template(org, request)
    sections = cs.readable_sections(request, org)
    records = {}
    for r in CustomSectionRecord.objects.filter(organization=org, section__in=sections).order_by('pk'):
        records.setdefault(r.section_id, []).append(r)
    for s in sections:
        rows = [{'record': r, 'rows': cs.display_rows(s, r, request.user, org)} for r in records.get(s.pk, [])]
        out.append({'section': s, 'records': rows, 'can_edit': cs.can_edit_section(request, org, s)})
    from .standards_views import can_edit_defaults
    return {'custom_sections': out, 'template': template, 'can_manage_templates': can_edit_defaults(request.user)}


register_section('custom', 'Custom', 'fa-shapes', 'customer360/sections/custom.html', order=195,
                 visible=_visible, context=_context, group='profile')
