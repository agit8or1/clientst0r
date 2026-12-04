"""Cloud & Applications section (116.15 / 116.16) and its verifiable records."""
from .sections import register_section
from .verification import register_verifiable


def _visible(request, org):
    from .cloud import section_visible
    return section_visible(request, org)


def _context(request, org):
    from .cloud import section_context
    return section_context(request, org)


def _register():
    from .models import BusinessApplication, CloudService
    register_verifiable(CloudService, lambda s: s.organization, 'Cloud service', default_frequency_days=180)
    register_verifiable(BusinessApplication, lambda a: a.service.organization, 'Business application',
                        default_frequency_days=180)
    register_section('cloud', 'Cloud & Applications', 'fa-cloud', 'customer360/cloud/_section.html', order=78,
                     visible=_visible, context=_context, group='environment')


_register()
