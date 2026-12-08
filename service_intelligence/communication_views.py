"""Communication Intelligence pages (115.1 / 115.3).

Rules (superusers), customer and contact preferences (technicians who may
work that customer's tickets), the configuration preview, the reply check
JSON endpoint used by the ticket composer, and held replies (approve, reject,
withdraw). Helpers used by the ticket reply paths: refuse_reply_redirect
(ticket page) and api_refusal (mobile API).
"""
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from psa.feature_flags import require_psa_enabled

from . import communication as comm
from .communication_forms import PreferenceForm, RuleForm
from .models.communication import (
    LEVEL_CHOICES, SCOPE_CHOICES, CommunicationPreference, CommunicationRule, HeldReply,
)

SESSION_KEY = 'si_reply_check'


# ---------------------------------------------------------------------------
# Helpers for the reply paths
# ---------------------------------------------------------------------------

def refuse_reply_redirect(request, ticket, body, gate, detail_url, send_email=False):
    """The ticket page's answer when the gate did not let the reply through."""
    from psa.models import TicketDraft
    if gate.decision == 'held':
        TicketDraft.objects.filter(user=request.user, ticket=ticket).delete()
        messages.info(request, gate.summary())
        return redirect(detail_url + '#composer')
    TicketDraft.objects.update_or_create(user=request.user, ticket=ticket,
                                         defaults={'body': body, 'is_internal': False})
    store = request.session.get(SESSION_KEY) or {}
    store[str(ticket.pk)] = {'decision': gate.decision, 'summary': gate.summary(),
                             'findings': gate.findings_dicts()}
    request.session[SESSION_KEY] = store
    if gate.decision == 'needs_ack':
        messages.warning(request, gate.summary())
    else:
        messages.error(request, gate.summary())
    return redirect(detail_url + ('?send_email=1' if send_email else '') + '#composer')


def api_refusal(gate):
    """(payload, HTTP status) for the mobile API."""
    payload = {'detail': gate.summary(), 'decision': gate.decision, 'findings': gate.findings_dicts()}
    if gate.decision == 'held':
        payload['held_reply_id'] = gate.held.pk
        return payload, 202
    if gate.decision == 'needs_ack':
        payload['acknowledge_required'] = True
        return payload, 409
    if gate.decision == 'refused':
        return payload, 403
    return payload, 422


def composer_context(request, ticket):
    """Context for templates/service_intelligence/communication/_composer.html
    on the ticket page. One fixed query (the preferences) whatever the data:
    the ticket page budget has no room for more. Pending held replies are
    shown by the Service Intelligence panel (communication_panel) and the
    held-replies queue; the author is told on posting."""
    store = request.session.get(SESSION_KEY) or {}
    last = store.pop(str(ticket.pk), None)
    if last is not None:
        request.session[SESSION_KEY] = store
    return {
        'preferences': comm.effective_preferences(ticket),
        'last_check': last,
        'can_override': comm.can_override(request.user),
        'check_url': reverse('service_intelligence:communication_check', args=[ticket.ticket_number]),
        'review_url': reverse('service_intelligence:response_review', args=[ticket.ticket_number]),
        'rewrite_url': reverse('service_intelligence:response_rewrite', args=[ticket.ticket_number]),
        'feedback_url': reverse('service_intelligence:response_review_feedback', args=[ticket.ticket_number]),
        'min_reason': comm.MIN_EXCEPTION_REASON,
    }


def _ticket_for(request, ticket_number):
    from psa.views import _scoped_ticket_qs
    return get_object_or_404(_scoped_ticket_qs(request), ticket_number=ticket_number)


def _staff_only(request):
    from psa.visibility import is_msp_staff
    if not is_msp_staff(request.user):
        raise Http404


# ---------------------------------------------------------------------------
# Reply check (JSON, used by the composer's "Check reply" button)
# ---------------------------------------------------------------------------

@login_required
@require_psa_enabled
@require_POST
def check(request, ticket_number):
    _staff_only(request)
    ticket = _ticket_for(request, ticket_number)
    text = (request.POST.get('body') or '')[:100000]
    findings = comm.check_reply(ticket, request.user, text)
    decision = comm.decide(findings)
    return JsonResponse({
        'decision': decision,
        'findings': [f.to_dict() for f in findings],
        'can_override': comm.can_override(request.user),
        'word_count': comm.word_count(text),
    })


# ---------------------------------------------------------------------------
# 115.2 Response review (built-in checks; OPTIONAL AI analysis and rewrites)
# ---------------------------------------------------------------------------

@login_required
@require_psa_enabled
@require_POST
def response_review(request, ticket_number):
    """Analyze the draft reply: concerns with reasons and suggestions, and
    a score. Never sends anything."""
    from . import response_review as rr
    _staff_only(request)
    ticket = _ticket_for(request, ticket_number)
    return JsonResponse(rr.review(ticket, request.user, request.POST.get('body') or ''))


@login_required
@require_psa_enabled
@require_POST
def response_rewrite(request, ticket_number):
    """OPTIONAL AI: one rewrite of the draft for the technician to accept or reject."""
    from . import ai_path, response_review as rr
    _staff_only(request)
    ticket = _ticket_for(request, ticket_number)
    try:
        out = rr.rewrite(ticket, request.user, request.POST.get('body') or '', request.POST.get('action') or '')
    except ai_path.Refused as e:
        return JsonResponse({'ok': False, 'message': e.message}, status=e.status)
    return JsonResponse(dict(out, ok=True))


@login_required
@require_psa_enabled
@require_POST
def response_review_feedback(request, ticket_number):
    """How many suggestions / rewrites of one review the technician
    accepted and rejected (for communication quality reporting)."""
    from . import response_review as rr
    from .models import ResponseReview
    _staff_only(request)
    ticket = _ticket_for(request, ticket_number)
    rid = request.POST.get('review_id') or ''
    rec = get_object_or_404(ResponseReview, pk=int(rid) if rid.isdigit() else 0, ticket=ticket,
                            user=request.user)
    try:
        rr.record_feedback(rec, int(request.POST.get('accepted') or 0), int(request.POST.get('rejected') or 0))
    except ValueError:
        return JsonResponse({'ok': False}, status=400)
    return JsonResponse({'ok': True})


# ---------------------------------------------------------------------------
# Rules (superusers)
# ---------------------------------------------------------------------------

def _require_rules_admin(request):
    if not comm.can_manage_rules(request.user):
        raise Http404


@login_required
@require_psa_enabled
def rules(request):
    _require_rules_admin(request)
    rows = list(CommunicationRule.objects.select_related(
        'queue', 'ticket_type', 'priority', 'role', 'technician', 'organization', 'contact'))
    rank = {k: i for i, (k, _l) in enumerate(SCOPE_CHOICES)}
    rows.sort(key=lambda r: (r.rule_key, rank.get(r.scope, 0), r.name))
    for r in rows:
        r.check_label = comm.CHECKERS[r.rule_key].label if r.rule_key in comm.CHECKERS else r.rule_key
    return render(request, 'service_intelligence/communication/rules.html', {
        'rules': rows, 'checkers': list(comm.CHECKERS.values()), 'levels': LEVEL_CHOICES,
    })


@login_required
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def rule_edit(request, pk=None):
    _require_rules_admin(request)
    from audit.models import AuditLog
    rule = get_object_or_404(CommunicationRule, pk=pk) if pk else CommunicationRule()
    form = RuleForm(request.POST or None, instance=rule)
    if request.method == 'POST' and form.is_valid():
        obj = form.save(commit=False)
        if not obj.pk:
            obj.created_by = request.user
        obj.updated_by = request.user
        obj.save()
        AuditLog.log(user=request.user, action='update' if pk else 'create', object_type='service_intelligence.CommunicationRule',
                     object_id=obj.pk, object_repr=obj.name,
                     description=f'Communication rule "{obj.name}" saved ({obj.level}, {obj.source_label})',
                     path=request.path, extra_data={'rule_key': obj.rule_key, 'level': obj.level,
                                                    'scope': obj.scope, 'mandatory': obj.mandatory,
                                                    'parameters': obj.parameters, 'active': obj.is_active})
        messages.success(request, f'Rule "{obj.name}" saved.')
        return redirect('service_intelligence:communication_rules')
    return render(request, 'service_intelligence/communication/rule_form.html', {
        'form': form, 'rule': rule, 'checkers': list(comm.CHECKERS.values()),
    })


@login_required
@require_psa_enabled
def rule_contacts(request):
    """115.1: one customer's contacts for the rule form's contact list
    (JSON). Rules administrators only, like the form."""
    _require_rules_admin(request)
    from assets.models import Contact
    from .communication_forms import contact_label
    raw = request.GET.get('customer') or ''
    if not raw.isdigit():
        return JsonResponse({'contacts': []})
    rows = Contact.objects.filter(organization_id=int(raw), organization__is_active=True) \
        .order_by('last_name', 'first_name')[:1000]
    return JsonResponse({'contacts': [{'id': c.pk, 'name': contact_label(c)} for c in rows]})


@login_required
@require_psa_enabled
@require_POST
def rule_delete(request, pk):
    _require_rules_admin(request)
    from audit.models import AuditLog
    rule = get_object_or_404(CommunicationRule, pk=pk)
    AuditLog.log(user=request.user, action='delete', object_type='service_intelligence.CommunicationRule',
                 object_id=rule.pk, object_repr=rule.name, path=request.path,
                 description=f'Communication rule "{rule.name}" deleted',
                 extra_data={'rule_key': rule.rule_key, 'level': rule.level, 'scope': rule.scope})
    rule.delete()
    messages.success(request, 'Rule deleted.')
    return redirect('service_intelligence:communication_rules')


# ---------------------------------------------------------------------------
# Preferences
# ---------------------------------------------------------------------------

def _scoped_customers(user):
    from accounts.permission_utils import orgs_with_perm
    from core.models import Organization
    qs = Organization.objects.filter(is_active=True)
    from accounts.permission_utils import staff_client_org_ids
    allowed = orgs_with_perm(user, 'tickets_view')
    if allowed is not None:
        qs = qs.filter(pk__in=[getattr(o, 'pk', o) for o in allowed])
    # The technician's client scope bounds every list here, whatever the role says.
    scope = staff_client_org_ids(user)
    if scope is not None:
        qs = qs.filter(pk__in=scope)
    return qs.order_by('name')


@login_required
@require_psa_enabled
def preferences(request):
    _staff_only(request)
    q = (request.GET.get('q') or '').strip()
    customers = _scoped_customers(request.user)
    if q:
        customers = customers.filter(name__icontains=q)
    customers = list(customers[:300])
    prefs = {p.organization_id: p for p in CommunicationPreference.objects.filter(
        contact__isnull=True, organization__in=customers)}
    counts = {}
    for row in CommunicationPreference.objects.filter(contact__isnull=False, organization__in=customers) \
            .values('organization_id'):
        counts[row['organization_id']] = counts.get(row['organization_id'], 0) + 1
    rows = [{'org': c, 'pref': prefs.get(c.pk), 'contacts': counts.get(c.pk, 0)} for c in customers]
    return render(request, 'service_intelligence/communication/preferences.html', {'rows': rows, 'q': q})


@login_required
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def preference_edit(request, org_id):
    from assets.models import Contact
    from audit.models import AuditLog
    from core.models import Organization
    _staff_only(request)
    if not comm.can_view_preferences(request.user, org_id):
        raise Http404
    org = get_object_or_404(Organization, pk=org_id)
    can_edit = comm.can_edit_preferences(request.user, org_id)
    contact = None
    contact_raw = request.POST.get('contact') or request.GET.get('contact') or ''
    if contact_raw:
        if not contact_raw.isdigit():
            raise Http404
        contact = get_object_or_404(Contact, pk=int(contact_raw), organization=org)
    instance = CommunicationPreference.objects.filter(organization=org, contact=contact).first() \
        or CommunicationPreference(organization=org, contact=contact)
    form = PreferenceForm(request.POST or None, instance=instance)
    if request.method == 'POST':
        if not can_edit:
            raise Http404
        if form.is_valid():
            obj = form.save(commit=False)
            obj.updated_by = request.user
            obj.save()
            AuditLog.log(user=request.user, action='update', organization=org,
                         object_type='service_intelligence.CommunicationPreference', object_id=obj.pk,
                         object_repr=str(obj), path=request.path,
                         description=f'Communication preference for {org.name}'
                                     + (f' / {contact.first_name} {contact.last_name}' if contact else '')
                                     + ' saved',
                         extra_data={'contact': contact.pk if contact else None})
            messages.success(request, 'Communication preference saved.')
            url = reverse('service_intelligence:communication_preference_edit', args=[org.pk])
            return redirect(url + (f'?contact={contact.pk}' if contact else ''))
    contacts = list(Contact.objects.filter(organization=org).order_by('last_name', 'first_name')[:500])
    contact_prefs = {p.contact_id: p for p in CommunicationPreference.objects.filter(
        organization=org, contact__isnull=False)}
    for c in contacts:
        c.si_pref = contact_prefs.get(c.pk)
    customer_pref = None if contact is None else CommunicationPreference.objects.filter(
        organization=org, contact__isnull=True).first()
    return render(request, 'service_intelligence/communication/preference_form.html', {
        'org': org, 'contact': contact, 'form': form, 'can_edit': can_edit, 'contacts': contacts,
        'customer_pref': customer_pref,
    })


# ---------------------------------------------------------------------------
# Configuration preview
# ---------------------------------------------------------------------------

@login_required
@require_psa_enabled
def preview(request):
    """Which rules apply to a customer, contact, technician or ticket, at what
    level, and where each came from."""
    from assets.models import Contact
    from core.models import Organization
    from psa.visibility import msp_staff_q
    _staff_only(request)
    User = get_user_model()
    errors = []
    org = contact = tech = ticket = None
    ticket_number = (request.GET.get('ticket') or '').strip()
    if ticket_number:
        from psa.views import _scoped_ticket_qs
        ticket = _scoped_ticket_qs(request).filter(ticket_number=ticket_number).first()
        if ticket is None:
            errors.append('No ticket with that number that you can see.')
    org_raw = request.GET.get('customer') or ''
    if org_raw.isdigit():
        if comm.can_view_preferences(request.user, int(org_raw)):
            org = Organization.objects.filter(pk=int(org_raw)).first()
        if org is None:
            errors.append('That customer is outside your access.')
    contact_raw = request.GET.get('contact') or ''
    if contact_raw.isdigit():
        org_for_contact = org.pk if org else (ticket.organization_id if ticket else None)
        if org_for_contact:
            contact = Contact.objects.filter(pk=int(contact_raw), organization_id=org_for_contact).first()
        if contact is None:
            errors.append("That contact doesn't belong to the chosen customer.")
    tech_raw = request.GET.get('technician') or ''
    if tech_raw.isdigit():
        if int(tech_raw) == request.user.pk or request.user.is_superuser:
            tech = User.objects.filter(msp_staff_q(), pk=int(tech_raw)).first()
        if tech is None:
            errors.append('You can preview only your own rules, unless you are an administrator.')
    target = comm.target_for(ticket=ticket, user=tech,
                             organization=org if ticket is None else None,
                             contact=contact)
    if ticket is not None and org is not None and org.pk != ticket.organization_id:
        errors.append('The ticket belongs to another customer; the ticket wins.')
    ran = bool(ticket or org or contact or tech)
    explanation = comm.explain_rules(target) if ran else None
    prefs = None
    pref_org = ticket.organization_id if ticket else (org.pk if org else None)
    if pref_org:
        prefs = comm.merge_preferences(*comm.preference_rows(pref_org, target.contact_id))
    customers = list(_scoped_customers(request.user)[:500])
    contacts = list(Contact.objects.filter(organization=org).order_by('last_name', 'first_name')[:500]) \
        if org else []
    techs = (list(User.objects.filter(msp_staff_q(), is_active=True).order_by('username')[:500])
             if request.user.is_superuser else [request.user])
    return render(request, 'service_intelligence/communication/preview.html', {
        'errors': errors, 'explanation': explanation, 'ran': ran, 'prefs': prefs,
        'customers': customers, 'contacts': contacts, 'techs': techs,
        'sel': {'customer': org.pk if org else None, 'contact': contact.pk if contact else None,
                'technician': tech.pk if tech else None, 'ticket': ticket_number},
        'ticket': ticket, 'can_manage': comm.can_manage_rules(request.user),
    })


# ---------------------------------------------------------------------------
# Held replies
# ---------------------------------------------------------------------------

def _held_qs(request):
    from psa.views import _scoped_ticket_qs
    return HeldReply.objects.filter(ticket__in=_scoped_ticket_qs(request)).select_related(
        'ticket', 'ticket__organization', 'author', 'decided_by', 'check_record')


@login_required
@require_psa_enabled
def held_list(request):
    _staff_only(request)
    pending = [h for h in _held_qs(request).filter(status='pending').order_by('created_at')[:200]
               if comm.can_approve(request.user, h) or h.author_id == request.user.pk]
    mine = list(_held_qs(request).filter(author=request.user).exclude(status='pending')[:50])
    return render(request, 'service_intelligence/communication/held_list.html', {
        'pending': pending, 'mine': mine,
    })


def _held_for(request, pk):
    held = _held_qs(request).filter(pk=pk).first()
    if held is None:
        raise Http404
    if held.author_id != request.user.pk and not comm.can_approve(request.user, held):
        raise Http404
    return held


@login_required
@require_psa_enabled
def held_detail(request, pk):
    _staff_only(request)
    held = _held_for(request, pk)
    return render(request, 'service_intelligence/communication/held_detail.html', {
        'held': held, 'findings': held.check_record.findings,
        'can_decide': held.status == 'pending' and comm.can_approve(request.user, held),
        'is_author': held.author_id == request.user.pk,
    })


@login_required
@require_psa_enabled
@require_POST
def held_approve(request, pk):
    _staff_only(request)
    held = _held_for(request, pk)
    try:
        comment = comm.approve_held_reply(held, request.user, note=request.POST.get('note') or '',
                                          request=request)
    except comm.HeldReplyError as exc:
        messages.error(request, str(exc))
        return redirect('service_intelligence:communication_held_detail', pk=held.pk)
    from psa import views as psa_views
    ticket = held.ticket
    psa_views._notify_watchers(ticket, comment, request.user)
    psa_views._process_mentions(ticket, comment, held.author)
    messages.success(request, 'Reply approved and posted on the ticket.')
    if held.send_email and ticket.requester_email:
        psa_views._email_reply_to_requester(request, ticket, comment)
    return redirect('psa:ticket_detail', ticket_number=ticket.ticket_number)


@login_required
@require_psa_enabled
@require_POST
def held_reject(request, pk):
    _staff_only(request)
    held = _held_for(request, pk)
    try:
        comm.reject_held_reply(held, request.user, note=request.POST.get('note') or '', request=request)
    except comm.HeldReplyError as exc:
        messages.error(request, str(exc))
        return redirect('service_intelligence:communication_held_detail', pk=held.pk)
    messages.success(request, 'Reply rejected; the author can see your note.')
    return redirect('service_intelligence:communication_held')


@login_required
@require_psa_enabled
@require_POST
def held_withdraw(request, pk):
    _staff_only(request)
    held = _held_for(request, pk)
    try:
        comm.withdraw_held_reply(held, request.user, request=request)
    except comm.HeldReplyError as exc:
        messages.error(request, str(exc))
        return redirect('service_intelligence:communication_held_detail', pk=held.pk)
    messages.success(request, 'Reply withdrawn; it is back in your draft on the ticket.')
    return redirect('psa:ticket_detail', ticket_number=held.ticket.ticket_number)


__all__ = ['api_refusal', 'composer_context', 'refuse_reply_redirect']
