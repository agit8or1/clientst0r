"""116.26: what customers may see of their Customer 360 profile in the portal.

Per customer and per section switches (PortalExposure), all off by default,
set by MSP staff holding Manage customer settings at that customer. The portal
page (/portal/profile/) shows only the switched-on sections, built from an
explicit list of customer-safe fields:

* inventory — asset name, type, manufacturer, model and warranty end (no
  addresses, serial numbers, credentials, notes or monitoring data);
* contacts — name, title, e-mail, phone and roles, with "these details are
  right" (verifies the contact's roles, customer360.verification) and "send a
  correction";
* technology roadmap — title, category, priority, status and target (never
  cost estimates);
* IT budget plan (116.43, its own switch) — the roadmap items' one-time
  and recurring cost estimates and the yearly totals of the items that count
  in the budget, with how many lines have no estimate (no budget lines,
  sources, owners or notes);
* security summary — counts of security controls by verification result;
* backup summary — plan names with offsite / encrypted / immutable flags and
  DR plan names (no schedules, targets, procedures or provider accounts);
* contracts and warranties — active agreements (name, type, dates) and asset
  warranty end dates;
* approvals — a link to the existing portal Approvals page;
* purchasing preferences and documentation corrections — sent as
  documentation proposals (customer360.doc_proposals model, psa.PSAApproval of
  kind ``change``) that staff review in the Approvals queue; nothing a
  customer sends changes a record by itself.

Never shown: vault entries or any credential reference, internal notes,
special instructions, staff-only fields, infrastructure details (IPs, hosts,
network, sites' access codes), financial records.
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import access
from core.client_ip import get_client_ip

SUBMIT_KINDS = ('contact_fix', 'purchasing', 'inventory_fix', 'doc_fix')
KIND_FLAG = {'contact_fix': 'verify_contacts', 'purchasing': 'purchasing_preferences',
             'inventory_fix': 'show_inventory', 'doc_fix': 'submit_corrections'}


def exposure_for(org):
    from .models import PortalExposure
    return PortalExposure.objects.filter(organization=org).first()


def _audit(request, action, org, object_type, obj, description, **extra):
    from audit.models import AuditLog
    AuditLog.log(user=request.user, action=action, organization=org, object_type=object_type,
                 object_id=getattr(obj, 'pk', None), object_repr=str(obj)[:255], description=description,
                 ip_address=get_client_ip(request), path=request.path[:500],
                 extra_data={'event': f'customer360_{object_type}_{action}', **extra})


# -- staff: the switches -----------------------------------------------------------------

@login_required
def exposure_settings(request, org_id):
    from .models import PortalExposure, PortalSubmission
    org = access.get_org_or_404(request, org_id)
    access.require_edit(request, org, 'org_manage_settings')
    exp = exposure_for(org) or PortalExposure(organization=org)
    keys = [k for k, _l, _h in PortalExposure.SECTIONS]
    if request.method == 'POST':
        before = {k: getattr(exp, k) for k in keys}
        for k in keys:
            setattr(exp, k, request.POST.get(k) == '1')
        exp.updated_by = request.user
        exp.save()
        after = {k: getattr(exp, k) for k in keys}
        _audit(request, 'update', org, 'portal_exposure', exp, f'Portal profile sections of {org.name} saved.',
               changed=sorted(k for k in keys if before[k] != after[k]), enabled=exp.enabled())
        messages.success(request, 'Portal sections saved.')
        return redirect('customer360:portal_exposure', org.pk)
    rows = [{'key': k, 'label': label, 'help': help_text, 'on': getattr(exp, k)}
            for k, label, help_text in PortalExposure.SECTIONS]
    submissions = PortalSubmission.objects.filter(organization=org).select_related(
        'submitted_by', 'contact', 'asset', 'proposal')[:50]
    return render(request, 'customer360/portal/settings.html', {
        'organization': org, 'rows': rows, 'submissions': submissions,
        'back': reverse('accounts:organization_detail', args=[org.pk])})


# -- portal: the page --------------------------------------------------------------------

def _portal_org(request):
    exp = exposure_for(request.portal_membership.organization)
    if exp is None or not exp.enabled():
        raise Http404('Not available')
    return request.portal_membership.organization, exp


def _inventory(org):
    from assets.models import Asset
    return list(Asset.objects.filter(organization=org).order_by('name')
                .values('id', 'name', 'asset_type', 'manufacturer', 'model', 'warranty_expiry')[:500])


def _contacts(org):
    from assets.models import Contact
    from .models import ContactRole
    contacts = list(Contact.objects.filter(organization=org).order_by('last_name', 'first_name')
                    .only('id', 'first_name', 'last_name', 'title', 'email', 'phone')[:300])
    labels = dict(ContactRole.ROLE_CHOICES)
    roles = {}
    for cid, role in ContactRole.objects.filter(organization=org).values_list('contact_id', 'role'):
        roles.setdefault(cid, []).append(labels.get(role, role))
    return [{'c': c, 'roles': sorted(roles.get(c.pk, []))} for c in contacts]


def _roadmap(org):
    from .models import TechnologyRoadmapItem
    return list(TechnologyRoadmapItem.objects.filter(organization=org, archived=False)
                .order_by('target_year', 'target_quarter', 'title')[:200])


def _roadmap_budget(org):
    from . import finance, it_budget
    counted, _apart = it_budget.budget_items(org)
    years = it_budget.horizon()
    rows = [{'title': i.title, 'target': i.target_label, 'status': i.get_status_display(),
             'one_time': finance.money(i.estimated_cost, i.currency) if i.estimated_cost is not None else '',
             'recurring': (f'{finance.money(i.recurring_cost, i.currency)} {i.get_recurring_period_display().lower()}'
                           if i.recurring_cost is not None else '')} for i in counted[:200]]
    return {'plans': it_budget.build_plan([it_budget.item_line(i) for i in counted], years), 'rows': rows}


def _security(org):
    from django.db.models import Count
    from .models import SecurityControl
    labels = dict(SecurityControl._meta.get_field('verification_result').choices or [])
    rows = (SecurityControl.objects.filter(organization=org).values('verification_result')
            .annotate(n=Count('id')).order_by('verification_result'))
    return [{'label': labels.get(r['verification_result'], r['verification_result'] or 'Not verified'),
             'n': r['n']} for r in rows]


def _backups(org):
    from .models import BackupPlan, DisasterRecoveryPlan
    return {
        'plans': list(BackupPlan.objects.filter(organization=org, is_active=True)
                      .values('name', 'offsite', 'encrypted', 'immutable').order_by('name')),
        'dr': list(DisasterRecoveryPlan.objects.filter(organization=org, is_active=True)
                   .values_list('name', flat=True).order_by('name')),
    }


def _contracts(org):
    from django.db.models import Q
    from assets.models import Asset
    out = {'agreements': [], 'warranties': []}
    try:
        from psa.models import Contract
        today = timezone.localdate()
        out['agreements'] = list(
            Contract.objects.filter(client_org=org, status='active', start_date__lte=today)
            .filter(Q(end_date__isnull=True) | Q(end_date__gte=today)).order_by('name')[:100])
    except Exception:  # noqa: BLE001 — PSA tables absent on a minimal install
        out['agreements'] = []
    out['warranties'] = list(Asset.objects.filter(organization=org, warranty_expiry__isnull=False)
                             .order_by('warranty_expiry').values('name', 'warranty_expiry')[:200])
    return out


# (exposure flag, context key, loader): each block is loaded only when the customer's exposure turns it on.
_PROFILE_BLOCKS = (
    ('show_inventory', 'inventory', _inventory),
    ('verify_contacts', 'contacts', _contacts),
    ('show_roadmap', 'roadmap', _roadmap),
    ('show_roadmap_budget', 'roadmap_budget', _roadmap_budget),
    ('show_security_summary', 'security', _security),
    ('show_backup_summary', 'backups', _backups),
    ('show_contracts', 'contracts', _contracts),
)


def portal_profile(request):
    org, exp = _portal_org(request)
    ctx = {'organization': org, 'exp': exp, 'current': 'c360_profile'}
    for flag, key, loader in _PROFILE_BLOCKS:
        if getattr(exp, flag):
            ctx[key] = loader(org)
    ctx['can_submit'] = any(getattr(exp, KIND_FLAG[k]) for k in SUBMIT_KINDS)
    ctx['submit_kinds'] = [(k, label) for k, label in _kind_labels() if getattr(exp, KIND_FLAG[k])]
    response = render(request, 'customer360/portal/profile.html', ctx)
    response['Cache-Control'] = 'no-store, private'
    return response


def _kind_labels():
    from .models import PortalSubmission
    labels = dict(PortalSubmission.KIND_CHOICES)
    return [(k, labels[k]) for k in SUBMIT_KINDS]


@require_POST
def portal_contact_confirm(request, contact_id):
    from assets.models import Contact
    from .models import ContactRole, PortalSubmission
    from .verification import verify
    org, exp = _portal_org(request)
    if not exp.verify_contacts:
        raise Http404
    contact = get_object_or_404(Contact, pk=contact_id, organization=org)
    with transaction.atomic():
        for role in ContactRole.objects.filter(contact=contact, organization=org):
            verify(role, request.user, source='manual', confidence='medium',
                   note=f'Confirmed by {request.user.get_full_name() or request.user.username} in the portal')
        sub = PortalSubmission.objects.create(organization=org, kind=PortalSubmission.KIND_CONTACT_OK,
                                              contact=contact, summary=f'{contact} confirmed'[:200],
                                              submitted_by=request.user)
    _audit(request, 'update', org, 'portal_submission', sub, f'{contact} confirmed by the customer in the portal.',
           kind=sub.kind, contact=contact.pk)
    messages.success(request, f'Thank you — {contact} is confirmed.')
    return redirect(reverse('portal:c360_profile') + '#contacts')


@require_POST
def portal_submit(request):
    from assets.models import Asset, Contact
    from .models import PortalSubmission
    org, exp = _portal_org(request)
    kind = request.POST.get('kind', '')
    if kind not in SUBMIT_KINDS or not getattr(exp, KIND_FLAG[kind]):
        raise Http404
    summary = (request.POST.get('summary') or '').strip()[:200]
    body = (request.POST.get('body') or '').strip()[:4000]
    if not summary or not body:
        messages.error(request, 'Give a short summary and the details.')
        return redirect(reverse('portal:c360_profile') + '#send')
    contact = asset = None
    if request.POST.get('contact'):
        contact = Contact.objects.filter(pk=request.POST.get('contact'), organization=org).first()
        if contact is None:
            raise Http404
    if request.POST.get('asset'):
        asset = Asset.objects.filter(pk=request.POST.get('asset'), organization=org).first()
        if asset is None:
            raise Http404
    with transaction.atomic():
        sub = PortalSubmission.objects.create(organization=org, kind=kind, contact=contact, asset=asset,
                                              summary=summary, body=body, submitted_by=request.user)
        sub.proposal = _proposal(request, org, sub)
        sub.save(update_fields=['proposal'])
    _audit(request, 'create', org, 'portal_submission', sub,
           f'{sub.get_kind_display()} sent from the portal: {summary}', kind=kind, proposal=sub.proposal_id)
    messages.success(request, 'Thank you — your support team will review it.')
    return redirect(reverse('portal:c360_profile') + '#send')


def _proposal(request, org, sub):
    """A documentation proposal and its review row (Approvals queue), like a
    technician's proposal from a ticket but with no ticket."""
    from psa.models import PSAApproval
    from .doc_proposals import APPROVAL_KIND, APPROVAL_OBJECT_TYPE, NEW_DOC_KEY
    from .models import DocumentationProposal
    about = sub.contact or sub.asset
    label = f'From the customer portal — {sub.get_kind_display()}' + (f': {about}' if about else '')
    who = request.user.get_full_name() or request.user.username
    proposal = DocumentationProposal.objects.create(
        organization=org, ticket=None, ticket_number='', target_key=NEW_DOC_KEY, target_id=None,
        target_label=label[:255], summary=sub.summary, proposed_change=sub.body,
        reason=f'Sent by {who} (customer) from the portal.', created_by=request.user)
    proposal.approval = PSAApproval.objects.create(
        organization=org, kind=APPROVAL_KIND, object_type=APPROVAL_OBJECT_TYPE, object_id=proposal.pk,
        object_repr=f'Documentation update #{proposal.pk}', requested_by=request.user,
        request_comment=sub.summary)
    proposal.save(update_fields=['approval'])
    return proposal


def portal_nav_enabled(request):
    """For the portal navigation: is any profile section switched on for the
    active customer?"""
    m = getattr(request, 'portal_membership', None)
    if m is None:
        return False
    memo = getattr(request, '_c360_portal_nav', None)
    if memo is None:
        exp = exposure_for(m.organization)
        memo = bool(exp and exp.enabled())
        try:
            request._c360_portal_nav = memo
        except AttributeError:
            pass
    return memo
