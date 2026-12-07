"""116.13: equipment and site photos uploaded from the site sheet.

Stored as files.Attachment rows (entity_type 'location', entity_id the
location, organization the customer whose sheet it is), so a location shared
by several customers keeps each customer's photos apart. Every upload is
decoded with the allow-listed decoders and re-encoded (core.image_safety),
which drops EXIF data such as the phone's GPS position. Served through
core.media_views, whose rule for these rows also asks for the site sheet's
read permission.
"""
from customer360 import sites

ENTITY_TYPE = 'location'
MAX_PER_LOCATION = 40
MAX_BYTES = 15 * 1024 * 1024
MAX_EDGE = 2400
ALLOWED_FORMATS = {'JPEG', 'MPO', 'PNG', 'WEBP', 'GIF'}


def for_location(org, location):
    from files.models import Attachment
    return (Attachment.objects.filter(organization=org, entity_type=ENTITY_TYPE, entity_id=location.pk)
            .select_related('uploaded_by').order_by('-created_at'))


def can_see(request, org):
    return sites.has_perm(request, org, 'files_view')


def can_upload(request, org):
    return sites.can_edit(request, org) and can_see(request, org) and sites.has_perm(request, org, 'files_upload')


def can_delete(request, org):
    return sites.can_edit(request, org) and can_see(request, org) and sites.has_perm(request, org, 'files_delete')


def store(request, org, location, upload, caption=''):
    """Save one photo; ValidationError when it is refused."""
    from django.core.exceptions import ValidationError

    from core.image_safety import sanitize_image
    from files.models import Attachment
    if for_location(org, location).count() >= MAX_PER_LOCATION:
        raise ValidationError(f'This site already has {MAX_PER_LOCATION} photos. Delete one first.')
    clean = sanitize_image(upload, max_bytes=MAX_BYTES, max_edge=MAX_EDGE, allowed=ALLOWED_FORMATS)
    caption = (caption or '').strip()[:200]
    original = (getattr(upload, 'name', '') or 'photo')[:200]
    return Attachment.objects.create(
        organization=org, entity_type=ENTITY_TYPE, entity_id=location.pk, file=clean,
        original_filename=original, file_size=clean.size,
        content_type='image/png' if clean.name.endswith('.png') else 'image/jpeg',
        uploaded_by=request.user, description=caption)
