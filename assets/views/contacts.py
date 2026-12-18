"""Contact list, detail, ratings, notes, create, edit and delete.

assets.views.contacts: moved verbatim from assets/views.py (roadmap 153.71).
"""
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import Http404, JsonResponse
from core.middleware import get_request_organization
from core.decorators import require_write, require_organization_context
from core.org_handoff import org_handoff
from core.tenancy import get_org_object_or_404
from ..models import Asset, Contact, ContactRating, ContactNote
from ..forms import ContactForm
from monitoring.access import org_flag_required, owner
from core.tenancy import is_cross_tenant_user


@login_required
def contact_list(request):
    """
    List all contacts in current organization or all contacts in global view.
    """
    org = get_request_organization(request)

    in_global_view = not org and is_cross_tenant_user(request)

    from accounts.permission_utils import filter_by_org_perm
    if in_global_view:
        # Global view: the contacts of the customers where the user holds
        # assets_view (117.4: per grant, not every customer for any staff member).
        contacts = Contact.objects.all().select_related('organization')
    else:
        # Organization view: show only contacts for current org
        contacts = Contact.objects.for_organization(org)
    # 117.4: the grant's record scope applies, as on the asset list (Contact has no
    # owner / assignee field, so a grant limited to own / assigned records reaches none).
    contacts = filter_by_org_perm(contacts, request.user, 'assets_view')

    return render(request, 'assets/contact_list.html', {
        'contacts': contacts,
        'in_global_view': in_global_view,
    })


@login_required
def contact_detail(request, pk):
    """
    View contact details.
    """
    org = get_request_organization(request)
    contact = get_org_object_or_404(Contact, org, pk=pk)
    from accounts.permission_utils import can_view_row
    if not can_view_row(request.user, contact, 'assets_view'):
        raise Http404  # same answer as the list (117.4)

    # Get assets associated with this contact
    # FIX: Add select_related for query optimization
    assets = Asset.objects.filter(
        organization=org,
        primary_contact=contact
    ).select_related('organization', 'equipment_model')

    from django.db.models import Avg, Count
    ratings_qs = ContactRating.objects.filter(contact=contact).select_related('rated_by')
    avg_data = ratings_qs.aggregate(avg=Avg('rating'), count=Count('id'))
    notes_qs = ContactNote.objects.filter(contact=contact).select_related('author')
    if not request.user.is_superuser:
        notes_qs = notes_qs.filter(is_private=False) | notes_qs.filter(author=request.user)

    # Staff: the contact's default ticket site (Phase 60.6), set on the PSA
    # requester sites page.
    from psa.feature_flags import is_psa_enabled
    from psa.visibility import is_msp_staff
    show_ticket_site = is_psa_enabled() and is_msp_staff(request.user)
    default_ticket_site = None
    if show_ticket_site:
        from psa.models import RequesterDefaultSite
        row = RequesterDefaultSite.objects.filter(
            organization=org, contact=contact).select_related('location').first()
        default_ticket_site = row.location if row else None

    return render(request, 'assets/contact_detail.html', {
        'show_ticket_site': show_ticket_site,
        'default_ticket_site': default_ticket_site,
        'contact': contact,
        'assets': assets,
        'ratings': ratings_qs,
        'avg_rating': round(avg_data['avg'], 1) if avg_data['avg'] else None,
        'rating_count': avg_data['count'],
        'notes': notes_qs,
    })


@login_required
@org_flag_required('assets_edit', owner(Contact))
def contact_add_rating(request, pk):
    """Submit a rating + feedback for a contact."""
    org = get_request_organization(request)
    contact = get_org_object_or_404(Contact, org, pk=pk)

    if request.method != 'POST':
        return JsonResponse({'ok': False, 'error': 'POST required'}, status=405)

    try:
        rating_val = int(request.POST.get('rating', 0))
    except (ValueError, TypeError):
        rating_val = 0

    if rating_val not in range(1, 6):
        return JsonResponse({'ok': False, 'error': 'Invalid rating (1-5)'}, status=400)

    feedback = request.POST.get('feedback', '').strip()
    obj = ContactRating.objects.create(
        contact=contact,
        rated_by=request.user,
        rating=rating_val,
        feedback=feedback,
    )

    from django.db.models import Avg, Count
    agg = ContactRating.objects.filter(contact=contact).aggregate(avg=Avg('rating'), count=Count('id'))

    return JsonResponse({
        'ok': True,
        'rating_id': obj.id,
        'avg': round(agg['avg'], 1) if agg['avg'] else rating_val,
        'count': agg['count'],
        'by': request.user.get_full_name() or request.user.username,
        'feedback': feedback,
        'created': obj.created_at.strftime('%b %d, %Y'),
    })


@login_required
@org_flag_required('assets_edit', owner(Contact))
def contact_add_note(request, pk):
    """Add or edit a note on a contact."""
    org = get_request_organization(request)
    contact = get_org_object_or_404(Contact, org, pk=pk)

    if request.method != 'POST':
        return JsonResponse({'ok': False, 'error': 'POST required'}, status=405)

    note_id = request.POST.get('note_id', '').strip()
    body = request.POST.get('body', '').strip()
    is_private = request.POST.get('is_private') == '1'

    if not body:
        return JsonResponse({'ok': False, 'error': 'Note body required'}, status=400)

    if note_id:
        note = get_object_or_404(ContactNote, id=note_id, contact=contact)
        if note.author != request.user and not request.user.is_superuser:
            return JsonResponse({'ok': False, 'error': 'Not your note'}, status=403)
        note.body = body
        note.is_private = is_private
        note.save()
    else:
        note = ContactNote.objects.create(
            contact=contact, author=request.user, body=body, is_private=is_private
        )

    return JsonResponse({
        'ok': True,
        'note_id': note.id,
        'body': note.body,
        'is_private': note.is_private,
        'by': request.user.get_full_name() or request.user.username,
        'created': note.created_at.strftime('%b %d, %Y'),
    })


@login_required
@org_flag_required('assets_edit', owner(Contact))
def contact_delete_note(request, pk, note_id):
    """Delete a note (author or superuser only)."""
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'error': 'POST required'}, status=405)
    org = get_request_organization(request)
    contact = get_org_object_or_404(Contact, org, pk=pk)
    note = get_object_or_404(ContactNote, id=note_id, contact=contact)

    if note.author != request.user and not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Not your note'}, status=403)

    note.delete()
    return JsonResponse({'ok': True})


@login_required
@org_handoff
@require_write
@require_organization_context
@org_flag_required('assets_create')
def contact_create(request):
    """
    Create new contact. `?title=` (readiness "Add the contact") fills in the
    title / role; nothing is saved until the form is submitted.
    """
    org = get_request_organization(request)

    if request.method == 'POST':
        form = ContactForm(request.POST, organization=org)
        if form.is_valid():
            contact = form.save(commit=False)
            contact.organization = org
            contact.save()
            messages.success(request, f"Contact '{contact.full_name}' created successfully.")
            return redirect('assets:contact_detail', pk=contact.pk)
    else:
        from core.prefill import text_param
        title = text_param(request, 'title', Contact._meta.get_field('title').max_length)
        form = ContactForm(organization=org, initial={'title': title} if title else None)

    return render(request, 'assets/contact_form.html', {
        'form': form,
        'action': 'Create',
    })


@login_required
@require_write
@org_flag_required('assets_edit', owner(Contact))
def contact_edit(request, pk):
    """
    Edit contact.
    """
    org = get_request_organization(request)
    contact = get_org_object_or_404(Contact, org, pk=pk)

    if request.method == 'POST':
        form = ContactForm(request.POST, instance=contact, organization=org)
        if form.is_valid():
            contact = form.save()
            messages.success(request, f"Contact '{contact.full_name}' updated successfully.")
            return redirect('assets:contact_detail', pk=contact.pk)
    else:
        form = ContactForm(instance=contact, organization=org)

    return render(request, 'assets/contact_form.html', {
        'form': form,
        'contact': contact,
        'action': 'Edit',
    })


@login_required
@require_write
@org_flag_required('assets_delete', owner(Contact))
def contact_delete(request, pk):
    """
    Delete contact.
    """
    org = get_request_organization(request)
    contact = get_org_object_or_404(Contact, org, pk=pk)

    if request.method == 'POST':
        name = contact.full_name
        contact.delete()
        messages.success(request, f"Contact '{name}' deleted successfully.")
        return redirect('assets:contact_list')

    return render(request, 'assets/contact_confirm_delete.html', {
        'contact': contact,
    })
