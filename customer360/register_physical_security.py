"""116.39 Physical security section on the customer page and its verifiable records."""
from . import physical_security
from .sections import register_section
from .verification import register_verifiable


def _register():
    from .models import AccessControlSystem, IntrusionAlarmSystem, VideoSurveillanceSystem
    register_verifiable(AccessControlSystem, lambda r: r.organization, 'Access control system',
                        default_frequency_days=180)
    register_verifiable(VideoSurveillanceSystem, lambda r: r.organization, 'Video surveillance system',
                        default_frequency_days=180)
    register_verifiable(IntrusionAlarmSystem, lambda r: r.organization, 'Intrusion alarm system',
                        default_frequency_days=180)

    register_section('physicalsecurity', 'Physical security', 'fa-door-closed',
                     'customer360/sections/physical_security.html', order=98,
                     visible=physical_security.section_visible, context=physical_security.section_context,
                     group='operations')


_register()
