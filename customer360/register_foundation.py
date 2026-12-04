"""Foundation registrations (116.1–116.4): the Profile and Contact roles
sections, and the verifiable records CustomerProfile, ContactRole and
docs.Document (through its own review fields)."""
from . import overview
from .sections import register_section
from .verification import DocumentAdapter, register_verifiable


def _may_edit_document(request, document):
    from docs.permissions import can_edit
    return bool(can_edit(request.user, document))


def _register():
    from docs.models import Document
    from .models import ContactRole, CustomerProfile

    register_verifiable(CustomerProfile, lambda p: p.organization, 'Customer profile',
                        default_frequency_days=365)
    register_verifiable(ContactRole, lambda r: r.organization, 'Contact role',
                        default_frequency_days=180)
    register_verifiable(Document, lambda d: d.organization, 'Document', edit_perm='docs_edit',
                        adapter=DocumentAdapter(), object_check=_may_edit_document)

    register_section('profile', 'Profile', 'fa-id-card', 'customer360/sections/profile.html', order=5,
                     visible=overview.profile_visible, context=overview.profile_context, group='profile')
    register_section('roles', 'Contact roles', 'fa-user-tag', 'customer360/sections/roles.html', order=45,
                     visible=overview.roles_visible, context=overview.roles_context, group='profile')


_register()
