"""Knowledge-base import, data export and demo data import.

core.settings_views.data: moved verbatim from core/settings_views.py (roadmap 153.71).
"""
from core.error_responses import public_error
from django.contrib import messages
from django.shortcuts import redirect, render
from audit.guard import audited_export
from django.contrib.auth.decorators import login_required, user_passes_test
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_POST
from django.utils import timezone
from vault.disclosure import no_store_view
from ..models import Organization
from .common import is_superuser, logger


@login_required
@user_passes_test(is_superuser)
@ensure_csrf_cookie
def settings_kb_import(request):
    """Knowledge Base article import settings and management."""
    from docs.models import Document, DocumentCategory

    # Get current statistics
    total_articles = Document.objects.count()
    global_articles = Document.objects.filter(organization__isnull=True).count()
    categories = DocumentCategory.objects.all().order_by('name')

    # Get category statistics
    category_stats = []
    for category in categories:
        count = Document.objects.filter(
            category=category,
            organization__isnull=True
        ).count()
        category_stats.append({
            'name': category.name,
            'count': count
        })

    context = {
        'current_tab': 'kb_import',
        'total_articles': total_articles,
        'global_articles': global_articles,
        'category_stats': category_stats,
        'categories_count': categories.count(),
    }

    return render(request, 'core/settings_kb_import.html', context)


@require_POST
@login_required
@user_passes_test(is_superuser)
def import_kb_articles(request):
    """Import KB articles from seed command."""
    from django.http import JsonResponse
    from django.core.management import call_command
    from io import StringIO
    import time

    source = request.POST.get('source', 'local')  # 'local' or 'github'
    delete_existing = request.POST.get('delete_existing') == 'true'

    try:
        # Capture command output
        out = StringIO()

        # Start time tracking
        start_time = time.time()

        if source == 'github':
            # Import from GitHub (which internally calls seed_professional_kb)
            call_command('fetch_kb_from_github', delete=delete_existing, stdout=out)
        else:
            # Import locally generated professional articles
            call_command('seed_professional_kb', stdout=out)

        # Calculate duration
        duration = time.time() - start_time

        # Get updated statistics
        from docs.models import Document
        total_articles = Document.objects.count()
        global_articles = Document.objects.filter(organization__isnull=True).count()

        return JsonResponse({
            'success': True,
            'message': f'Successfully imported KB articles from {source}',
            'output': out.getvalue(),
            'duration': round(duration, 2),
            'total_articles': total_articles,
            'global_articles': global_articles,
        })

    except Exception as e:
        return JsonResponse({
            'success': False,
            'message': public_error(e, 'Import failed', log=logger)
        })


@require_POST
@login_required
@user_passes_test(is_superuser)
def delete_global_kb_articles(request):
    """Delete all global KB articles."""
    from django.http import JsonResponse
    from docs.models import Document

    try:
        # Delete only global articles (not organization-specific ones)
        deleted_count, _ = Document.objects.filter(organization__isnull=True).delete()

        return JsonResponse({
            'success': True,
            'message': f'Deleted {deleted_count} global KB articles',
            'deleted_count': deleted_count
        })

    except Exception as e:
        return JsonResponse({
            'success': False,
            'message': public_error(e, 'Delete failed', log=logger)
        })


@login_required
@user_passes_test(is_superuser)
def settings_data_export(request):
    """Data export settings and options."""
    from accounts.passkeys import has_passkey
    from tech_access.protected import has_fresh_auth
    from assets.models import Asset, Contact
    from docs.models import Document
    from vault.models import Password

    # These counts head a page whose button exports exactly these rows, so
    # they follow the same scope the export does: the selected organization
    # and its descendants, or the whole install in global view.
    from core.middleware import get_request_organization

    org = get_request_organization(request)

    def _count(model):
        return (model.objects.count() if org is None
                else model.objects.for_organization(org).count())

    stats = {
        'assets': _count(Asset),
        'contacts': _count(Contact),
        'documents': _count(Document),
        'passwords': _count(Password),
    }

    context = {
        'current_tab': 'data_export',
        'stats': stats,
        'export_organization': org,
        'has_passkey': has_passkey(request.user),
        'identity_confirmed': has_fresh_auth(request),
    }

    return render(request, 'core/settings_data_export.html', context)


@login_required
@user_passes_test(is_superuser)
@no_store_view
@audited_export('data_export')
def export_data(request):
    """Export data in specified format, after the superuser confirmed their
    identity with this form or within the last five minutes."""
    from django.http import JsonResponse, HttpResponse
    import json

    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Invalid request method'})

    from tech_access.protected import confirm_identity
    refused = confirm_identity(request)
    if refused:
        messages.error(request, f'{refused} Nothing was exported.')
        return redirect('core:settings_data_export')

    export_format = request.POST.get('format', 'json')  # 'json', 'hudu', 'itglue'
    export_type = request.POST.get('type', 'all')  # 'all', 'assets', 'contacts', 'docs', 'passwords'

    # `_format_for_hudu` / `_format_for_itglue` map assets, documents and
    # contacts; neither maps passwords. Asking for passwords in one of those
    # formats produced a successful download containing no passwords at all,
    # with nothing to say so. Refuse instead of returning silence.
    if export_type == 'passwords' and export_format in ('hudu', 'itglue'):
        return JsonResponse({
            'success': False,
            'message': (
                f'The {export_format} format does not carry passwords. Export '
                'passwords as JSON, or export another data type in this format.'
            ),
        }, status=400)

    from core.middleware import get_request_organization

    org = get_request_organization(request)

    def _scoped(model):
        """Everything, or this organization and its descendants.

        The export used to read `Model.objects.all()` regardless of the
        organization selected in the switcher, so a superuser exporting while
        looking at one client silently got every client in the install.
        """
        return model.objects.all() if org is None else model.objects.for_organization(org)

    try:
        # Build export data based on type
        export_data = {}

        if export_type in ['all', 'assets']:
            from assets.models import Asset
            assets = _scoped(Asset).select_related('equipment_model', 'primary_contact')
            export_data['assets'] = [_serialize_asset(asset, export_format) for asset in assets]

        if export_type in ['all', 'contacts']:
            from assets.models import Contact
            contacts = _scoped(Contact)
            export_data['contacts'] = [_serialize_contact(contact, export_format) for contact in contacts]

        if export_type in ['all', 'documents']:
            from docs.models import Document
            documents = _scoped(Document)
            export_data['documents'] = [_serialize_document(doc, export_format) for doc in documents]

        # Note: Passwords require special handling for security
        if export_type == 'passwords':
            from vault.models import Password
            # Personal (My Vault) entries belong to their owner, not the
            # install: never part of an administrator export (51.147).
            passwords = _scoped(Password).filter(is_personal=False)
            # 151.9: each entry goes through the vault policy as an export
            # (lockdown, the classification's export allowance, MFA);
            # refused entries are left out and listed by id and reason.
            exportable, refused_export = _exportable_passwords(request, passwords)
            export_data['passwords'] = [_serialize_password(pwd, export_format) for pwd in exportable]
            if refused_export:
                export_data['passwords_refused'] = refused_export

        # Format the export based on target system
        if export_format == 'hudu':
            formatted_data = _format_for_hudu(export_data)
        elif export_format == 'itglue':
            formatted_data = _format_for_itglue(export_data)
        else:
            formatted_data = export_data
            if 'passwords' in export_data:
                # The values are this install's ciphertext. Nothing else can
                # read them, which is worth stating in the file rather than
                # leaving whoever receives it to discover it.
                formatted_data = {
                    'export_info': {
                        'source': 'Clientst0r',
                        'format': 'json',
                        'organization': org.name if org else 'all organizations',
                        'passwords_note': (
                            'password_encrypted values are ciphertext readable only '
                            'by the Clientst0r install that produced them. They '
                            'cannot be imported into another system.'
                        ),
                    },
                    **export_data,
                }

        # Generate filename
        timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')
        filename = f'clientst0r_export_{export_type}_{timestamp}.json'

        # Return as downloadable file
        response = HttpResponse(
            json.dumps(formatted_data, indent=2, default=str),
            content_type='application/json'
        )
        response['Content-Disposition'] = f'attachment; filename="{filename}"'

        return response

    except Exception as e:
        return JsonResponse({
            'success': False,
            'message': public_error(e, 'Export failed', log=logger)
        })


def _serialize_asset(asset, format_type):
    """Serialize asset to dictionary."""
    data = {
        'id': asset.id,
        'name': asset.name,
        'asset_type': asset.asset_type,
        'manufacturer': asset.manufacturer,
        'model': asset.model,
        'serial_number': asset.serial_number,
        'asset_tag': asset.asset_tag,
        'hostname': asset.hostname,
        'ip_address': asset.ip_address,
        'mac_address': asset.mac_address,
        # `Asset` has neither a `location` nor a `status` field — reading
        # them raised AttributeError on the first asset, so the export has
        # never produced anything but {"success": false} for the Assets and
        # All types. Status lives in `custom_fields`, the way
        # `assets.views.asset_list` filters it; there is no location field at
        # all, so the key is dropped rather than invented.
        'status': (asset.custom_fields or {}).get('status', ''),
        'purchase_date': asset.purchase_date,
        'warranty_expiry': asset.warranty_expiry,
        'notes': asset.notes,
        'custom_fields': asset.custom_fields,
    }

    if asset.equipment_model:
        data['equipment_model'] = asset.equipment_model.model_name
        data['equipment_vendor'] = asset.equipment_model.vendor.name

    return data




def _serialize_contact(contact, format_type):
    """Serialize contact to dictionary."""
    return {
        'id': contact.id,
        'first_name': contact.first_name,
        'last_name': contact.last_name,
        'email': contact.email,
        'phone': contact.phone,
        'title': contact.title,
        'notes': contact.notes,
    }


def _serialize_document(doc, format_type):
    """Serialize document to dictionary."""
    return {
        'id': doc.id,
        'title': doc.title,
        'content': doc.body,
        'category': doc.category.name if doc.category else None,
        'tags': [tag.name for tag in doc.tags.all()],
        'is_global': doc.organization is None,
        'created_at': doc.created_at,
        'updated_at': doc.updated_at,
    }


def _exportable_passwords(request, passwords):
    """(entries the vault policy lets `request.user` export, {code: [ids]}
    of the refused ones). Each refusal is audited (rate-limited)."""
    from vault.policy import AccessRequest, audit_denial, decide
    allowed, refused = [], {}
    for pwd in passwords:
        access = AccessRequest(user=request.user, request=request, channel='export', action='export',
                               credential=pwd)
        decision = decide(access)
        if decision.allowed:
            allowed.append(pwd)
            continue
        refused.setdefault(decision.code, []).append(pwd.pk)
        audit_denial(access, decision)
    return allowed, refused


def _serialize_password(pwd, format_type):
    """Serialize password to dictionary (encrypted value only)."""
    return {
        'id': pwd.id,
        'title': pwd.title,
        'username': pwd.username,
        'url': pwd.url,
        'password_type': pwd.password_type,
        'notes': pwd.notes,
        # Ciphertext only — never the decrypted value. The field is
        # `encrypted_password`; this read `password_encrypted`, which does not
        # exist, so the passwords export raised on its first row.
        'password_encrypted': pwd.encrypted_password,
        # Secure notes are treated like the password: ciphertext only.
        'secure_notes_encrypted': pwd.encrypted_notes,
    }


def _format_for_hudu(data):
    """Format data for Hudu API compatibility."""
    # Hudu API structure
    formatted = {
        'export_info': {
            'source': 'Clientst0r',
            'format': 'hudu',
            'version': '1.0',
        },
        'data': {}
    }

    # Map to Hudu structure
    if 'assets' in data:
        formatted['data']['assets'] = [
            {
                'asset_type': asset['asset_type'],
                'name': asset['name'],
                'serial_number': asset.get('serial_number', ''),
                'asset_tag': asset.get('asset_tag', ''),
                'manufacturer': asset.get('manufacturer', ''),
                'model': asset.get('model', ''),
                'notes': asset.get('notes', ''),
                'fields': asset.get('custom_fields', {}),
            }
            for asset in data['assets']
        ]

    if 'documents' in data:
        formatted['data']['kb_articles'] = [
            {
                'name': doc['title'],
                'content': doc['content'],
                'category': doc.get('category', ''),
            }
            for doc in data['documents']
        ]

    return formatted


def _format_for_itglue(data):
    """Format data for IT Glue API compatibility."""
    # IT Glue API structure
    formatted = {
        'export_info': {
            'source': 'Clientst0r',
            'format': 'itglue',
            'version': '1.0',
        },
        'data': {
            'type': 'export',
            'attributes': {}
        }
    }

    # Map to IT Glue structure
    if 'assets' in data:
        formatted['data']['attributes']['configurations'] = [
            {
                'type': 'configurations',
                'attributes': {
                    'name': asset['name'],
                    'configuration_type_name': asset['asset_type'],
                    'manufacturer_name': asset.get('manufacturer', ''),
                    'model_name': asset.get('model', ''),
                    'serial_number': asset.get('serial_number', ''),
                    'asset_tag': asset.get('asset_tag', ''),
                    'notes': asset.get('notes', ''),
                }
            }
            for asset in data['assets']
        ]

    if 'contacts' in data:
        formatted['data']['attributes']['contacts'] = [
            {
                'type': 'contacts',
                'attributes': {
                    'first_name': contact['first_name'],
                    'last_name': contact['last_name'],
                    'contact_emails': [{'value': contact['email']}] if contact.get('email') else [],
                    'contact_phones': [{'value': contact['phone']}] if contact.get('phone') else [],
                    'title': contact.get('title', ''),
                    'notes': contact.get('notes', ''),
                }
            }
            for contact in data['contacts']
        ]

    return formatted


@login_required
@user_passes_test(is_superuser)
def import_demo_data(request):
    """Import Acme Corporation demo data - automatically creates 'Acme Corporation' org."""
    from django.http import JsonResponse
    from django.core.management import call_command
    from accounts.models import Membership
    import io
    from contextlib import redirect_stdout, redirect_stderr

    if request.method != 'POST':
        return JsonResponse({
            'success': False,
            'message': 'Invalid request method'
        })

    # Wrap entire function in try/except to ensure we always return JSON
    try:
        logger.info(f"Demo data import requested by user: {request.user.username}")

        # Create APP_MASTER_KEY only when none is configured. A configured key
        # is never replaced (117.19): replacing it made every secret already
        # encrypted under it unreadable. No key material is logged.
        from pathlib import Path
        from django.conf import settings
        from vault.master_key_setup import MasterKeySetupError, ensure_master_key
        try:
            ensure_master_key(Path(settings.BASE_DIR) / '.env')
        except MasterKeySetupError as e:
            return JsonResponse({'success': False, 'message': f'✗ {e}'})
        except OSError as e:
            return JsonResponse({
                'success': False,
                'message': public_error(e, '✗ Failed to auto-generate APP_MASTER_KEY', log=logger)
                + '\n\nPlease check file permissions on .env file.'
            })

        # Validate that encryption actually works before proceeding
        logger.info("Validating encryption functionality...")
        try:
            from vault.encryption_v2 import encrypt_v2, decrypt_v2
            test_data = "test-encryption-validation-12345"
            encrypted = encrypt_v2(test_data)
            decrypted = decrypt_v2(encrypted)
            if decrypted != test_data:
                raise ValueError("Decrypted data doesn't match original")
            logger.info("✓ Encryption validation passed")
        except Exception as e:
            logger.error(f"Encryption validation failed: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return JsonResponse({
                'success': False,
                'message': public_error(e, '✗ Encryption validation failed', log=logger) + '\n\nThe APP_MASTER_KEY may be invalid.',
            })

        # Get or create Acme Corporation organization
        organization, created = Organization.objects.get_or_create(
            name='Acme Corporation',
            defaults={
                'description': 'Demo company with sample data for testing and demonstration',
                'is_active': True,
            }
        )

        if created:
            logger.info(f"Created new 'Acme Corporation' organization (ID: {organization.id})")
        else:
            logger.info(f"Using existing 'Acme Corporation' organization (ID: {organization.id})")

        # Add current user to the organization if not already a member
        membership_created = False
        if not Membership.objects.filter(
            user=request.user,
            organization=organization
        ).exists():
            Membership.objects.create(
                user=request.user,
                organization=organization,
                role='admin'
            )
            membership_created = True
            logger.info(f"Added user {request.user.username} as admin to Acme Corporation")
        else:
            logger.info(f"User {request.user.username} already member of Acme Corporation")

        # Run import synchronously (it's fast enough) for better error handling and feedback
        logger.info(f"Starting demo data import for organization ID {organization.id}")
        try:
            # Capture stdout and stderr from management command
            stdout_buffer = io.StringIO()
            stderr_buffer = io.StringIO()

            with redirect_stdout(stdout_buffer), redirect_stderr(stderr_buffer):
                call_command(
                    'import_demo_data',
                    organization=str(organization.id),
                    user=request.user.username,
                    force=True  # Always force when importing from web UI
                )

            logger.info(f"✓ Demo data import completed successfully for organization ID {organization.id}")

            # Update session to automatically switch to Acme Corporation
            request.session['current_organization_id'] = organization.id
            request.session.modified = True

            action = 'created' if created else 'using existing'
            membership_msg = ' Added you as admin to the organization.' if membership_created else ''

            return JsonResponse({
                'success': True,
                'message': f'✓ Demo data imported successfully! {action.capitalize()} "Acme Corporation" organization.{membership_msg} Automatically switched to Acme Corporation - refresh the page to see: equipment catalog (22+ vendors), 5 documents, 3 diagrams, 10 assets, 5 passwords, and 5 workflows.',
                'organization_id': organization.id,
                'organization_name': organization.name,
                'auto_switched': True
            })

        except Exception as e:
            logger.error(f"✗ Demo data import FAILED for organization ID {organization.id}: {e}")
            import traceback
            logger.error(traceback.format_exc())

            return JsonResponse({
                'success': False,
                'message': public_error(e, 'Demo data import failed', log=logger),
            })

    except Exception as e:
        # Catch-all exception handler for any unhandled errors
        logger.error(f"✗ CRITICAL ERROR in demo data import: {e}")
        import traceback
        logger.error(traceback.format_exc())

        return JsonResponse({
            'success': False,
            'message': public_error(e, 'Critical error during demo data import', log=logger),
        })
