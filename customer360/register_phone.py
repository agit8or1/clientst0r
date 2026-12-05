"""Phone systems section (116.38) and its verifiable records."""
from .sections import register_section
from .verification import register_verifiable


def _visible(request, org):
    from .phone import section_visible
    return section_visible(request, org)


def _context(request, org):
    from .phone import section_context
    return section_context(request, org)


def _readable(request, obj):
    from .phone import can_view
    return can_view(request, obj.organization)


def _register():
    from .models import PhoneNumber, PhoneSystem, PhoneTrunk
    register_verifiable(PhoneSystem, lambda r: r.organization, 'Phone system', default_frequency_days=180,
                        object_check=_readable)
    register_verifiable(PhoneNumber, lambda r: r.organization, 'Phone number', default_frequency_days=365,
                        object_check=_readable)
    register_verifiable(PhoneTrunk, lambda r: r.organization, 'Trunk / circuit', default_frequency_days=365,
                        object_check=_readable)
    register_section('phone', 'Phone systems', 'fa-phone', 'customer360/phone/_section.html', order=79,
                     visible=_visible, context=_context, group='environment')


_register()
