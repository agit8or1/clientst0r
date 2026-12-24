"""Staff pages for a document's share links and file attachments (107.2).

Share links: time-limited, revocable, read-only links to one document or one of its versions (docs.share). Needs the
right to edit the document; the raw link is shown once, only its hash is kept. Attachments: files kept with the
document, stored and checked by the same rules as every other attachment (files.upload_rules, private storage,
files_* permissions on the document, downloads through files:serve_attachment).
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from .. import share
from ..models import DocumentShareLink, DocumentVersion
from ..permissions import can_edit
from .common import _get_accessible_document, _is_staff_request

EXPIRY_CHOICES = [(1, '1 hour'), (24, '1 day'), (24 * 7, '7 days'), (24 * 30, '30 days'), (24 * 90, '90 days')]
MAX_VIEWS_CAP = 100000


def _shareable_document(request, pk):
    """The document, when this person may share it: staff who may edit it, on a customer document."""
    document = _get_accessible_document(request, pk)
    if not _is_staff_request(request) or not can_edit(request.user, document):
        raise PermissionDenied('Sharing a document needs permission to edit it.')
    return document


def _parse_max_views(raw):
    """(limit or None, error)."""
    raw = (raw or '').strip()
    if not raw:
        return None, ''
    if not raw.isdigit() or not 0 < int(raw) <= MAX_VIEWS_CAP:
        return None, 'Maximum views must be a whole number of at least 1.'
    return int(raw), ''


def _parse_version(number, document):
    """(DocumentVersion or None, error)."""
    number = (number or '').strip()
    if not number:
        return None, ''
    if not number.isdigit():
        return None, 'Choose a version from the list.'
    version = DocumentVersion.objects.filter(document=document, version_number=int(number)).first()
    return version, ('' if version else 'That version does not exist.')


def _parse_form(post, document):
    """(options dict, error) from the create form."""
    password = post.get('password', '')
    if password and len(password) < share.MIN_PASSWORD:
        return None, f'The password must be at least {share.MIN_PASSWORD} characters.'
    max_views, error = _parse_max_views(post.get('max_views'))
    if not error:
        version, error = _parse_version(post.get('version'), document)
    if error:
        return None, error
    return {'version': version, 'password': password, 'max_views': max_views,
            'hours': post.get('hours'), 'label': (post.get('label') or '').strip()}, ''


def _create(request, document):
    blocker = share.sharing_blocker(document)
    if blocker:
        messages.error(request, blocker)
        return None
    options, error = _parse_form(request.POST, document)
    if options is None:
        messages.error(request, error)
        return None
    link, raw = share.create_link(request.user, document, **options)
    share.audit(request.user, link, 'create',
                f'Created a share link for "{document.title}" expiring {link.expires_at:%Y-%m-%d %H:%M}',
                request=request)
    return link, request.build_absolute_uri(reverse('doc_share:view', args=[raw]))


@login_required
@require_http_methods(['GET', 'POST'])
def document_shares(request, pk):
    """List a document's share links; a POST creates one and shows its address once."""
    document = _shareable_document(request, pk)
    new_url = new_link = None
    if request.method == 'POST':
        made = _create(request, document)
        if made:
            new_link, new_url = made
    links = document.share_links.select_related('created_by', 'revoked_by', 'version')
    response = render(request, 'docs/document_shares.html', {
        'document': document, 'links': links, 'new_url': new_url, 'new_link': new_link,
        'blocker': share.sharing_blocker(document), 'expiry_choices': EXPIRY_CHOICES,
        'default_hours': share.DEFAULT_HOURS, 'min_password': share.MIN_PASSWORD,
        'versions': document.versions.order_by('-version_number')[:30]})
    response['Cache-Control'] = 'no-store, private'
    return response


@login_required
@require_http_methods(['POST'])
def document_share_revoke(request, pk, link_id):
    document = _shareable_document(request, pk)
    link = get_object_or_404(DocumentShareLink, pk=link_id, document=document,
                             organization_id=document.organization_id)
    if share.revoke_link(link, request.user):
        share.audit(request.user, link, 'update', f'Revoked the share link for "{document.title}"', request=request)
        messages.success(request, 'The link no longer works.')
    return redirect('docs:document_shares', pk=document.pk)


# ---------------------------------------------------------------------------
# Attachments
# ---------------------------------------------------------------------------

def _attachment_perm(request, document, perm) -> bool:
    from files.access import record_files_perm
    if not document.organization_id or document.is_global:
        return False
    return record_files_perm(request.user, document.organization_id, 'document', document.pk, perm)


def attachments_for(request, document):
    """The document's attachments the person may list (files_view), newest first."""
    from files.models import Attachment
    if not _attachment_perm(request, document, 'files_view'):
        return Attachment.objects.none()
    return (Attachment.objects.filter(organization_id=document.organization_id, entity_type='document',
                                      entity_id=document.pk).select_related('uploaded_by'))


def _audit_attachment(request, document, attachment, action, text):
    try:
        from audit.models import AuditLog
        AuditLog.log(user=request.user, action=action, organization=document.organization,
                     object_type='files.Attachment', object_id=attachment.pk,
                     object_repr=attachment.original_filename[:255], description=text[:1000], path=request.path)
    except Exception:
        import logging
        logging.getLogger('docs').exception('Could not write attachment audit log')


def _store_upload(request, document, uploaded):
    """(attachment, error). Same checks as files:upload_attachment (files.upload_rules)."""
    from files import upload_rules
    from files.models import Attachment
    content = uploaded.read(upload_rules.MAX_FILE_SIZE + 1)
    uploaded.seek(0)
    problem = upload_rules.check_file(uploaded.name, content, uploaded.content_type)
    if problem:
        return None, problem
    attachment = Attachment(
        organization_id=document.organization_id, entity_type='document', entity_id=document.pk, file=uploaded,
        original_filename=uploaded.name[:255], file_size=uploaded.size,
        content_type=upload_rules.content_type_for(uploaded.name), uploaded_by=request.user,
        description=(request.POST.get('description') or '')[:500])
    attachment.save()
    return attachment, ''


@login_required
@require_http_methods(['POST'])
def document_attachment_upload(request, pk):
    document = _get_accessible_document(request, pk)
    if not can_edit(request.user, document) or not _attachment_perm(request, document, 'files_upload'):
        raise PermissionDenied("Your role does not include the 'files_upload' permission for this document.")
    uploaded = request.FILES.get('file')
    if uploaded is None:
        messages.error(request, 'Choose a file to attach.')
    else:
        attachment, problem = _store_upload(request, document, uploaded)
        if attachment is None:
            messages.error(request, f'Not attached: {problem}.')
        else:
            _audit_attachment(request, document, attachment, 'create',
                              f'Attached {attachment.original_filename} to "{document.title}"')
            messages.success(request, f'Attached {attachment.original_filename}.')
    return redirect('docs:document_detail', slug=document.slug)


@login_required
@require_http_methods(['POST'])
def document_attachment_delete(request, pk, attachment_id):
    from files.models import Attachment
    document = _get_accessible_document(request, pk)
    if not _attachment_perm(request, document, 'files_delete'):
        raise PermissionDenied("Your role does not include the 'files_delete' permission for this document.")
    attachment = Attachment.objects.filter(pk=attachment_id, organization_id=document.organization_id,
                                           entity_type='document', entity_id=document.pk).first()
    if attachment is None:
        raise Http404
    _audit_attachment(request, document, attachment, 'delete',
                      f'Removed {attachment.original_filename} from "{document.title}"')
    attachment.file.delete(save=False)
    attachment.delete()
    messages.success(request, 'Attachment removed.')
    return redirect('docs:document_detail', slug=document.slug)
