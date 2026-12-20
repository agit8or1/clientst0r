"""
Files views - private attachment upload / serving
"""
import mimetypes
from io import BytesIO
from PIL import Image
from django.core.files.uploadedfile import InMemoryUploadedFile
from django.shortcuts import get_object_or_404
from django.http import HttpResponse, Http404, JsonResponse
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_http_methods
from core.middleware import get_request_organization
from . import upload_rules
from .models import Attachment


# Types a browser may render in place. Everything else is sent as a download,
# so an uploaded HTML/SVG/XML file (or a forged upload Content-Type) can never
# run script on this origin.
INLINE_TYPES = {
    'image/png', 'image/jpeg', 'image/gif', 'image/bmp', 'image/webp',
    'application/pdf', 'text/plain',
}


def _delivery_type(filename):
    """(Content-Type, inline?) from the stored file name, never the upload's own header."""
    guessed = mimetypes.guess_type(filename or '')[0] or 'application/octet-stream'
    if guessed in INLINE_TYPES:
        return guessed, True
    return 'application/octet-stream', False


@login_required
@require_http_methods(["GET", "HEAD"])
def serve_attachment(request, pk):
    """
    Stream an attachment of the selected organization.

    Shares core.media_views with /media/: same permission rule, same
    MEDIA_ROOT containment check, same safe headers. (This used to hand off to
    an nginx X-Accel location aliased to a directory files are never stored
    in, so it 404'd on every production install.)
    """
    from core.media_views import (
        MEDIA_REGISTRY, resolve_under_media_root, stream_file,
    )

    org = get_request_organization(request)
    attachment = get_object_or_404(Attachment, pk=pk, organization=org)
    rule = next(r for r in MEDIA_REGISTRY
                if r.model == 'files.Attachment' and r.field == 'file')
    if not attachment.file or not rule.authorize(request.user, attachment):
        raise Http404("File not found")
    from vault.attachments import is_vault_attachment, serve as serve_vault_attachment
    if is_vault_attachment(attachment):
        # 151.9: decided like a reveal and audited per file before it is opened.
        return serve_vault_attachment(request, attachment, attachment.file.name, attachment.original_filename)
    full_path = resolve_under_media_root(attachment.file.name)
    return stream_file(request, full_path, attachment.file.name,
                       attachment.original_filename)


# entity_type -> model the attachment hangs off. An upload must name a row of
# the selected customer (vehicles are MSP-wide, so they only have to exist).
from files.access import ENTITY_MODELS as _ENTITY_MODELS  # noqa: E402


def _entity_exists(entity_type, entity_id, org):
    spec = _ENTITY_MODELS.get(entity_type)
    if spec is None:
        return True
    from django.apps import apps
    app_label, model_name, org_scoped = spec
    try:
        model = apps.get_model(app_label, model_name)
    except LookupError:
        return False
    manager = getattr(model, 'all_objects', None) or model._default_manager
    qs = manager.filter(pk=entity_id)
    if org_scoped:
        qs = qs.filter(organization_id=org.pk)
    return qs.exists()


def _vault_entry_editable(request, entity_id, org):
    """151.9 (INVENTORY G-20): a file on a vault entry is part of the entry:
    vault.policy decides `edit` (customer permission, personal owner only,
    lockdown, suspension). The refusal is audited."""
    from vault.models import Password
    from vault.policy import AccessRequest, audit_denial, decide
    entry = Password.objects.filter(pk=entity_id, organization_id=org.pk).first()
    if entry is None:
        return False
    access = AccessRequest(user=request.user, request=request, channel='web', action='edit', credential=entry)
    decision = decide(access)
    if not decision.allowed:
        audit_denial(access, decision)
    return decision.allowed


def _deny(message):
    return JsonResponse({'error': message}, status=403)


@login_required
@require_http_methods(["POST"])
def upload_attachment(request):
    """
    Upload attachment. Expects multipart form with:
    - file
    - entity_type
    - entity_id
    - description (optional)

    Needs `files_upload` for the selected customer, and the entity must be
    one of that customer's.
    """
    from accounts.permission_utils import user_has_org_perm
    from files.access import record_files_perm
    org = get_request_organization(request)
    if org is None:
        return HttpResponse("Select a customer first", status=400)
    if not user_has_org_perm(request.user, org, 'files_upload'):
        return _deny("Your role does not include the 'files_upload' permission for this customer.")
    if 'file' not in request.FILES:
        return HttpResponse("No file provided", status=400)

    uploaded_file = request.FILES['file']
    entity_type = request.POST.get('entity_type')
    entity_id = request.POST.get('entity_id')

    if not entity_type or not entity_id:
        return HttpResponse("Missing entity_type or entity_id", status=400)

    # Security: Validate entity_type against whitelist
    VALID_ENTITY_TYPES = ['password', 'asset', 'document', 'contact', 'integration', 'rack', 'vehicle']
    if entity_type not in VALID_ENTITY_TYPES:
        # Never echo the submitted value back (it is request data).
        return HttpResponse("Invalid entity_type", status=400, content_type='text/plain; charset=utf-8')

    # Security: Validate entity_id is a valid integer
    try:
        entity_id = int(entity_id)
    except ValueError:
        return HttpResponse("Invalid entity_id: must be an integer", status=400)

    # 117.41: a member limited to own / assigned records uploads to those records only
    # (checked after the input is validated, so malformed input is a 400, never echoed).
    if not record_files_perm(request.user, org.pk, entity_type, entity_id, 'files_upload'):
        return _deny("Your role does not include the 'files_upload' permission for this record.")

    if not _entity_exists(entity_type, entity_id, org):
        raise Http404("Not found")
    if entity_type == 'password' and not _vault_entry_editable(request, entity_id, org):
        return _deny("Attaching a file to a vault entry needs permission to edit that entry.")

    # Check image limit (max 20 images per entity for assets and racks)
    if entity_type in ['asset', 'rack']:
        existing_count = Attachment.objects.filter(
            organization=org,
            entity_type=entity_type,
            entity_id=entity_id,
            content_type__startswith='image/'
        ).count()

        if existing_count >= 20:
            return JsonResponse({'error': 'Maximum of 20 images allowed per item'}, status=400)

    # Security: Validate file size (max 25MB)
    MAX_FILE_SIZE = upload_rules.MAX_FILE_SIZE
    if uploaded_file.size > MAX_FILE_SIZE:
        return HttpResponse(f"File too large: maximum size is {MAX_FILE_SIZE // (1024*1024)}MB", status=400)

    # Security: Validate file extension against whitelist
    ALLOWED_EXTENSIONS = upload_rules.ALLOWED_EXTENSIONS

    filename = uploaded_file.name.lower()
    file_ext = filename.rsplit('.', 1)[-1] if '.' in filename else ''

    if not file_ext or file_ext not in ALLOWED_EXTENSIONS:
        return HttpResponse("File type not allowed", status=400)

    # Security: Block dangerous filenames
    # (whole extension segments, so report.json passes and x.js.txt does not — 51.151)
    if upload_rules.has_dangerous_extension(filename):
        return HttpResponse("File type not allowed", status=400)

    # Security: Validate file content matches extension (magic bytes verification)
    uploaded_file.seek(0)  # Reset file pointer
    file_header = uploaded_file.read(512)  # Read first 512 bytes for magic byte checking
    uploaded_file.seek(0)  # Reset again for later processing

    # Magic bytes signatures for common file types
    MAGIC_BYTES = upload_rules.MAGIC_BYTES

    # Verify magic bytes if we have a signature for this file type
    if file_ext in MAGIC_BYTES:
        valid_magic = False
        for magic in MAGIC_BYTES[file_ext]:
            if file_header.startswith(magic):
                valid_magic = True
                break

        if not valid_magic:
            return HttpResponse("Invalid file", status=400)

    # Optimize images
    IMAGE_EXTENSIONS = {'jpg', 'jpeg', 'png', 'gif', 'bmp', 'webp'}
    if file_ext in IMAGE_EXTENSIONS and file_ext != 'svg':  # Don't optimize SVG (vector format)
        # Decode with the allow-listed decoders only, and require the decoded
        # format to be the one the extension claims: a .png that is really
        # EPS/TIFF/anything else is rejected, not stored as-is (v3.17.629).
        from core.image_safety import open_image
        expected = {'jpg': {'JPEG', 'MPO'}, 'jpeg': {'JPEG', 'MPO'}, 'png': {'PNG'}, 'gif': {'GIF'},
                    'bmp': {'BMP'}, 'webp': {'WEBP'}}[file_ext]
        try:
            probe = open_image(uploaded_file)
            probe.verify()
            if probe.format not in expected:
                raise ValueError(probe.format)
        except Exception:
            return HttpResponse("Invalid image file", status=400)
        uploaded_file.seek(0)
        try:
            img = open_image(uploaded_file)

            # Convert RGBA to RGB if saving as JPEG
            if img.mode in ('RGBA', 'LA', 'P') and file_ext in ('jpg', 'jpeg'):
                rgb_img = Image.new('RGB', img.size, (255, 255, 255))
                rgb_img.paste(img, mask=img.split()[-1] if img.mode == 'RGBA' else None)
                img = rgb_img

            # Resize if too large (max 2000px on longest side)
            max_dimension = 2000
            if max(img.size) > max_dimension:
                img.thumbnail((max_dimension, max_dimension), Image.Resampling.LANCZOS)

            # Save optimized image to BytesIO
            output = BytesIO()
            save_format = 'JPEG' if file_ext in ('jpg', 'jpeg') else file_ext.upper()

            if save_format == 'JPEG':
                img.save(output, format=save_format, quality=85, optimize=True)
            elif save_format == 'PNG':
                img.save(output, format=save_format, optimize=True)
            else:
                img.save(output, format=save_format)

            output.seek(0)

            # Replace uploaded_file with optimized version
            uploaded_file = InMemoryUploadedFile(
                output,
                'ImageField',
                uploaded_file.name,
                uploaded_file.content_type,
                output.getbuffer().nbytes,
                None
            )
        except Exception:
            # If optimization fails, use original file
            pass

    # Create attachment
    attachment = Attachment(
        organization=org,
        entity_type=entity_type,
        entity_id=entity_id,
        file=uploaded_file,
        original_filename=uploaded_file.name,
        file_size=uploaded_file.size,
        content_type=mimetypes.guess_type(uploaded_file.name)[0] or 'application/octet-stream',
        uploaded_by=request.user,
        description=request.POST.get('description', '')
    )
    attachment.save()

    return JsonResponse({
        'id': attachment.id,
        'url': attachment.file.url,
        'filename': attachment.original_filename,
        'file_size_human': f"{attachment.file_size // 1024} KB" if attachment.file_size >= 1024 else f"{attachment.file_size} B",
    }, status=201)


@login_required
@require_http_methods(["POST"])
def delete_attachment(request, pk):
    """Delete an attachment owned by the selected customer. Needs
    `files_delete` for that customer; audited."""
    from files.access import record_files_perm
    org = get_request_organization(request)
    attachment = get_object_or_404(Attachment, pk=pk, organization=org)
    # 117.41: org-wide files_delete, or the attachment's record is in the reach
    # of a grant limited to own / assigned records.
    if not record_files_perm(request.user, org.pk, attachment.entity_type, attachment.entity_id, 'files_delete'):
        return _deny("Your role does not include the 'files_delete' permission for this customer.")
    try:
        from audit.models import AuditLog
        AuditLog.log(
            user=request.user, action='delete', organization=org,
            object_type='files.Attachment', object_id=attachment.pk,
            object_repr=attachment.original_filename[:255],
            description=(f'Deleted attachment {attachment.original_filename} '
                         f'({attachment.entity_type} #{attachment.entity_id})'),
            path=request.path,
        )
    except Exception:
        pass
    attachment.file.delete(save=False)
    attachment.delete()
    return JsonResponse({'success': True})
