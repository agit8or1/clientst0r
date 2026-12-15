"""Customer 360 actions (116.1, 116.3, 116.4).

Reading happens on the customer page (accounts:organization_detail) through
the section registry; these views only change records. Every view:

* answers 404 to customer users and for customers outside the user's reach
  (customer360.access.get_org_or_404 — the customer page's own rule);
* needs the edit permission at that customer (access.require_edit, 403);
* writes an AuditLog entry for every change.
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from . import access
from .forms import ContactRolesForm, CustomerProfileForm, CustomerTermForm, VerifyForm
from .models import ContactPreference, ContactRole, CustomerProfile, CustomerTerm
from core.client_ip import get_client_ip
from audit.guard import audited_export


def _audit(request, action, org, object_type, obj, description, **extra):
    from audit.models import AuditLog
    AuditLog.log(user=request.user, action=action, organization=org, object_type=object_type,
                 object_id=getattr(obj, 'pk', None), object_repr=str(obj)[:255], description=description,
                 ip_address=get_client_ip(request), path=request.path[:500],
                 extra_data={'event': f'customer360_{object_type}_{action}', **extra})


def _section_url(org, tab):
    return reverse('accounts:organization_detail', args=[org.pk]) + f'?tab={tab}'


def _safe_next(request, value, fallback):
    if value and url_has_allowed_host_and_scheme(value, allowed_hosts={request.get_host()},
                                                 require_https=request.is_secure()):
        return value
    return fallback


# -- 116.1 verification --------------------------------------------------------

@login_required
@require_POST
def verify_record(request, model_key, pk):
    """Verify a registered record, or set another status on it."""
    from .verification import mark, registration_by_key, verify
    reg = registration_by_key(model_key)
    if reg is None or not access.is_staff(request.user):
        raise Http404('No such record.')
    obj = get_object_or_404(reg.model, pk=pk)
    org = reg.organization_getter(obj)
    if org is None or not access.can_view(request, org):
        raise Http404('No such record.')
    access.require_edit(request, org, reg.edit_perm)
    if reg.object_check is not None and not reg.object_check(request, obj):
        raise PermissionDenied('You may not change this record.')

    form = VerifyForm(request.POST)
    fallback = reverse('accounts:organization_detail', args=[org.pk])
    if not form.is_valid():
        messages.error(request, 'The verification request was not valid.')
        return redirect(_safe_next(request, request.POST.get('next'), fallback))
    data = form.cleaned_data
    try:
        if data['action'] == VerifyForm.ACTION_VERIFY:
            info = verify(obj, request.user, source=data['source'] or 'manual',
                          confidence=data['confidence'], note=data['note'])
            verb = 'verified'
        else:
            if not data['status']:
                raise ValueError('Choose a status.')
            info = mark(obj, data['status'], request.user, note=data['note'] or None)
            verb = f'set to {info.status_label}'
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(_safe_next(request, data.get('next'), fallback))
    _audit(request, 'update', org, 'verification', obj, f'{reg.label} "{obj}" {verb}.',
           record=reg.key, record_id=obj.pk, status=info.status, source=info.source,
           confidence=info.confidence)
    messages.success(request, f'{reg.label} {verb}.')
    return redirect(_safe_next(request, data.get('next'), fallback))


# -- 116.3 profile -----------------------------------------------------------------

@login_required
def profile_edit(request, org_id):
    org = access.get_org_or_404(request, org_id)
    access.require_edit(request, org)
    profile = CustomerProfile.objects.filter(organization=org).first() or CustomerProfile(organization=org)
    created = profile.pk is None
    if request.method == 'POST':
        form = CustomerProfileForm(request.POST, instance=profile)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.organization = org
            obj.updated_by = request.user
            obj.save()
            _audit(request, 'create' if created else 'update', org, 'customer_profile', obj,
                   f'Customer profile of {org.name} {"created" if created else "updated"}.',
                   fields=sorted(form.changed_data))
            messages.success(request, 'Customer profile saved.')
            return redirect(_section_url(org, 'profile'))
    else:
        form = CustomerProfileForm(instance=profile)
    return render(request, 'customer360/profile_form.html', {
        'organization': org, 'form': form, 'created': created,
        'cancel_url': _section_url(org, 'profile'),
    })


# Inline editing of one simple profile field from the Profile section (116.27).
INLINE_PROFILE_FIELDS = ('dba', 'industry', 'business_type', 'account_manager', 'employee_count',
                         'special_instructions')


def _field_value(profile, name):
    v = getattr(profile, f'{name}_id' if name == 'account_manager' else name, None)
    return '' if v is None else str(v)


def _norm(v):
    # Browsers send line breaks as CRLF; compare the text, not the line endings.
    return v.replace('\r\n', '\n').strip()


@login_required
@require_POST
def profile_field(request, org_id):
    """Save one profile field in place. The full profile form validates the
    change (the other fields keep their stored values), and `expected` – the
    value the page showed – refuses the save when someone else changed the
    field in the meantime."""
    org = access.get_org_or_404(request, org_id)
    access.require_edit(request, org)
    name = request.POST.get('field', '')
    if name not in INLINE_PROFILE_FIELDS:
        raise Http404
    back = _section_url(org, 'profile') + '#c360-profile'
    with transaction.atomic():
        profile = (CustomerProfile.objects.select_for_update().filter(organization=org).first()
                   or CustomerProfile(organization=org))
        created = profile.pk is None
        if _norm(_field_value(profile, name)) != _norm(request.POST.get('expected', '')):
            messages.error(request, 'Not saved: this field was changed by someone else. Check the new value and try again.')
            return redirect(back)
        data = {f: _field_value(profile, f) for f in INLINE_PROFILE_FIELDS}
        data[name] = request.POST.get(name, '')
        form = CustomerProfileForm(data, instance=profile)
        if not form.is_valid():
            errs = form.errors.get(name) or [e for es in form.errors.values() for e in es]
            messages.error(request, f'{form.fields[name].label}: {" ".join(errs)}')
            return redirect(back)
        if not form.changed_data:
            return redirect(back)
        obj = form.save(commit=False)
        obj.organization = org
        obj.updated_by = request.user
        obj.save()
    _audit(request, 'create' if created else 'update', org, 'customer_profile', obj,
           f'Customer profile of {org.name} {"created" if created else "updated"} ({form.fields[name].label}).',
           fields=sorted(form.changed_data), inline=True)
    messages.success(request, f'{form.fields[name].label} saved.')
    return redirect(back)


@login_required
@require_POST
def term_add(request, org_id):
    org = access.get_org_or_404(request, org_id)
    access.require_edit(request, org)
    form = CustomerTermForm(request.POST, organization=org)
    if form.is_valid():
        term = form.save(commit=False)
        term.organization = org
        term.created_by = request.user
        term.save()
        _audit(request, 'create', org, 'customer_term', term, f'Glossary term "{term.term}" added.')
        messages.success(request, f'Added "{term.term}" to the glossary.')
    else:
        messages.error(request, ' '.join(e for errs in form.errors.values() for e in errs))
    return redirect(_section_url(org, 'profile'))


@login_required
@require_POST
def term_delete(request, org_id, term_id):
    org = access.get_org_or_404(request, org_id)
    access.require_edit(request, org)
    term = get_object_or_404(CustomerTerm, pk=term_id, organization=org)
    _audit(request, 'delete', org, 'customer_term', term, f'Glossary term "{term.term}" removed.',
           meaning=term.meaning)
    term.delete()
    messages.success(request, 'Glossary term removed.')
    return redirect(_section_url(org, 'profile'))


# -- 116.4 contact roles -------------------------------------------------------------

@login_required
def contact_roles(request, org_id, contact_id):
    from assets.models import Contact
    org = access.get_org_or_404(request, org_id)
    access.require_edit(request, org)
    contact = get_object_or_404(Contact, pk=contact_id, organization=org)
    current = set(ContactRole.objects.filter(contact=contact).values_list('role', flat=True))
    pref = ContactPreference.objects.filter(contact=contact).first()
    if request.method == 'POST':
        form = ContactRolesForm(request.POST)
        if form.is_valid():
            wanted = set(form.cleaned_data['roles'])
            channel = form.cleaned_data['preferred_channel']
            note = form.cleaned_data['preference_note']
            with transaction.atomic():
                removed = current - wanted
                added = wanted - current
                ContactRole.objects.filter(contact=contact, role__in=removed).delete()
                for role in sorted(added):
                    ContactRole.objects.create(contact=contact, organization=org, role=role,
                                               created_by=request.user)
                pref_changed = (pref.preferred_channel if pref else '', pref.note if pref else '') != (channel, note)
                if pref_changed:
                    if pref is None:
                        pref = ContactPreference(contact=contact, organization=org)
                    pref.preferred_channel = channel
                    pref.note = note
                    pref.updated_by = request.user
                    pref.save()
            if added or removed or pref_changed:
                _audit(request, 'update', org, 'contact_roles', contact,
                       f'Roles of {contact} changed.', added=sorted(added), removed=sorted(removed),
                       preferred_channel=channel)
                messages.success(request, f'Saved roles of {contact}.')
            return redirect(_safe_next(request, request.POST.get('next'), _section_url(org, 'roles')))  # nosemgrep: python.django.security.django-using-request-post-after-is-valid.django-using-request-post-after-is-valid -- next is not a form field; _safe_next allows same-site URLs only
    else:
        form = ContactRolesForm(initial={
            'roles': sorted(current),
            'preferred_channel': pref.preferred_channel if pref else '',
            'preference_note': pref.note if pref else '',
        })
    return render(request, 'customer360/contact_roles_form.html', {
        'organization': org, 'contact': contact, 'form': form,
        'cancel_url': _section_url(org, 'roles'),
    })


# -- 116.27 per-user tab visibility ------------------------------------------------

@login_required
def workspace_tabs(request, org_id):
    """Choose which Customer 360 sections this user sees as tabs on the
    customer page; the others stay one click away under More. A personal
    display preference: it hides nothing from anyone and changes no record.
    Sections not offered here (not visible at this customer) keep their
    current choice."""
    from customer360.sections import visible_sections
    org = access.get_org_or_404(request, org_id)
    sections = [s for s in visible_sections(request, org) if s.show_tab]
    profile = request.user.profile
    tucked = {k for k in (profile.workspace_tucked_tabs or []) if isinstance(k, str)}
    back = reverse('accounts:organization_detail', args=[org.pk])
    if request.method == 'POST':
        shown = set(request.POST.getlist('show'))
        offered = {s.key for s in sections}
        tucked = (tucked - offered) | {k for k in offered if k not in shown}
        profile.workspace_tucked_tabs = sorted(tucked)
        profile.save(update_fields=['workspace_tucked_tabs'])
        messages.success(request, 'Tabs saved. Sections you unticked are under More.')
        return redirect(back)
    return render(request, 'customer360/workspace_tabs.html', {
        'organization': org, 'back': back,
        'rows': [{'section': s, 'shown': s.key not in tucked} for s in sections],
    })


# -- 116.28 export -----------------------------------------------------------------

@login_required
@audited_export('customer360_export', object_type='customer360.records', own_entry=True)
def export_records(request, org_id):
    """Download this customer's Customer 360 records as JSON (customer360.export),
    audited."""
    import json

    from django.core.serializers.json import DjangoJSONEncoder
    from django.http import HttpResponse
    from django.utils.text import slugify

    from . import export
    org = access.get_org_or_404(request, org_id)
    payload = export.build(request, org)
    _audit(request, 'export', org, 'records', org,
           f'Customer 360 records of {org.name} exported ({sum(payload["counts"].values())} records).',
           counts=payload['counts'], omitted=payload['omitted'])
    body = json.dumps(payload, cls=DjangoJSONEncoder, indent=1, ensure_ascii=False)
    response = HttpResponse(body, content_type='application/json; charset=utf-8')
    name = slugify(org.name) or f'customer-{org.pk}'
    response['Content-Disposition'] = (f'attachment; filename="customer360-{name}-'
                                       f'{timezone_now_date()}.json"')
    response['Cache-Control'] = 'no-store'
    return response


def timezone_now_date():
    from django.utils import timezone
    return timezone.localdate().isoformat()


@login_required
def ticket_facts(request, ticket_number):
    """116.40: the ticket's compact Customer 360 card body, fetched after the
    ticket page loads. MSP staff only; the ticket is looked up within the
    user's customer scope, so other customers' tickets are 404."""
    from django.http import Http404
    from django.shortcuts import get_object_or_404, render
    from psa.views import _scoped_ticket_qs
    from . import access, ticket_facts as facts
    if request.method != 'GET' or not access.is_staff(request.user):
        raise Http404
    ticket = get_object_or_404(_scoped_ticket_qs(request).select_related('organization'),
                               ticket_number=ticket_number)
    response = render(request, 'customer360/_ticket_facts.html', {'f': facts.build(request, ticket)})
    response['Cache-Control'] = 'no-store'
    return response
