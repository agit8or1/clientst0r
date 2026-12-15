"""118.22 Risk acceptance and customer decisions: the customer decisions
register (the Customer 360 "Risk acceptance and exceptions" section page,
/threat-exposure/<org>/acceptance/), the request form, the decision page and
its actions. The workflow lives in threat_exposure.acceptance.

Reading needs threat_view_details; requesting threat_manage_findings or
threat_edit_assessments; approving, reviewing, revoking and asking the
customer to acknowledge threat_accept_risk (and not being the requester).
Costs only with threat_view_costs. Lists read stored rows only.
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import acceptance, access
from .forms_acceptance import ApproveForm, DecisionRequestForm, ReviewForm
from .models import ControlAssessment, Finding, RiskException

VIEW_PERM = acceptance.VIEW_PERM
PAGE_SIZE = 50
SORTS = {
    'expires': ('Expiry date', ['expires_on', '-pk']),
    'newest': ('Newest', ['-created_at', '-pk']),
    'review': ('Next review', ['next_review_on', '-pk']),
    'risk': ('Risk', ['identified_risk', '-pk']),
}
ACK_FILTERS = (('', 'Any'), ('requested', 'Awaiting the customer'), ('acknowledged', 'Acknowledged'),
               ('declined', 'Declined by the customer'), ('none', 'Not requested'))


def _register_qs(org):
    return RiskException.objects.filter(organization=org)


def _filtered(request, qs, today):
    g = request.GET
    group = g.get('group') if g.get('group') in dict(acceptance.GROUPS) else 'all'
    qs = acceptance.filter_group(qs, group, today)
    ack = g.get('ack') if g.get('ack') in dict(ACK_FILTERS) else ''
    if ack == 'none':
        qs = qs.filter(ack_status__in=('', 'withdrawn'))
    elif ack:
        qs = qs.filter(ack_status=ack)
    src = g.get('source') or ''
    if src == 'finding':
        qs = qs.filter(finding__isnull=False)
    elif src == 'control':
        qs = qs.filter(finding__isnull=True, control_assessment__isnull=False)
    elif src == 'manual':
        qs = qs.filter(finding__isnull=True, control_assessment__isnull=True)
    service = None
    if (g.get('service') or '').isdigit():
        from .models import ExternalService
        service = ExternalService.objects.filter(organization_id=request.threat_org.pk,
                                                 pk=int(g['service'])).first()
        if service is not None:
            qs = qs.filter(acceptance.q_for_service(service)).distinct()
    q = (g.get('q') or '').strip()
    if q:
        qs = qs.filter(Q(identified_risk__icontains=q) | Q(justification__icontains=q)
                       | Q(business_owner__icontains=q) | Q(transferred_to__icontains=q))
    sort = g.get('sort') if g.get('sort') in SORTS else 'expires'
    qs = qs.order_by(*SORTS[sort][1])
    return qs, {'group': group, 'ack': ack, 'source': src, 'q': q, 'sort': sort, 'service': service}


@access.require_org_perm(VIEW_PERM)
def register(request, org_id):
    org = request.threat_org
    today = timezone.localdate()
    base = _register_qs(org)
    qs, filters = _filtered(request, base.select_related('finding', 'created_by', 'approved_by', 'ack_recipient',
                                                         'control_assessment__control'), today)
    page = Paginator(qs, PAGE_SIZE).get_page(request.GET.get('page'))
    params = request.GET.copy()
    params.pop('page', None)
    return render(request, 'threat_exposure/acceptance/register.html', {
        'org': org, 'area': 'acceptance', 'page': page, 'rows': page.object_list, 'filters': filters,
        'counts': acceptance.register_counts(base, today), 'groups': acceptance.GROUPS, 'ack_filters': ACK_FILTERS,
        'sorts': [(k, v[0]) for k, v in SORTS.items()], 'query': params.urlencode(), 'today': today,
        'can_request': acceptance.can_request(request.user, org) and acceptance.enabled(),
        'acceptance_on': acceptance.enabled(),
    })


def _source(request, org):
    finding = control = None
    src = request.POST if request.method == 'POST' else request.GET
    if (src.get('finding') or '').isdigit():
        finding = access.get_object_or_404(Finding.objects.filter(organization=org), request.user, VIEW_PERM,
                                           pk=int(src['finding']))
    elif (src.get('control') or '').isdigit():
        control = access.get_object_or_404(ControlAssessment.objects.filter(organization=org).select_related(
            'control'), request.user, VIEW_PERM, pk=int(src['control']))
    return finding, control


@access.require_org_perm(VIEW_PERM)
def request_new(request, org_id):
    org = request.threat_org
    if not acceptance.enabled():
        messages.warning(request, 'Risk acceptance is turned off in the module settings.')
        return redirect('threat_exposure:acceptance_register', org.pk)
    if not acceptance.can_request(request.user, org):
        raise PermissionDenied('Requesting a decision needs threat_manage_findings or threat_edit_assessments.')
    finding, control = _source(request, org)
    show_costs = access.has_perm(request.user, org, acceptance.COST_PERM)
    if request.method == 'POST':
        form = DecisionRequestForm(request.POST, organization=org, show_costs=show_costs)
        if form.is_valid():
            try:
                exc = acceptance.request(request.user, org, form.cleaned_data, finding=finding,
                                         control_assessment=control, http_request=request)
            except (ValidationError, PermissionDenied) as e:
                form.add_error(None, ' '.join(getattr(e, 'messages', None) or [str(e)]))
            else:
                messages.success(request, 'Decision requested. It awaits approval by another approver; the '
                                          'technical risk score is unchanged.')
                return redirect('threat_exposure:acceptance_detail', org.pk, exc.pk)
    else:
        initial = {}
        if finding is not None:
            initial = {'identified_risk': finding.title, 'business_impact': finding.business_impact,
                       'recommended_remediation': finding.recommended_remediation}
        elif control is not None:
            initial = {'identified_risk': f'{control.control.title} ({control.scope_key})'}
        if request.GET.get('decision') in acceptance.REQUESTABLE_KEYS:
            initial['requested_decision'] = request.GET['decision']
        if (request.GET.get('service') or '').isdigit():
            from .models import ExternalService
            svc = ExternalService.objects.filter(organization=org, pk=int(request.GET['service'])).first()
            if svc is not None:
                initial['external_service'] = svc.pk
        form = DecisionRequestForm(initial=initial, organization=org, show_costs=show_costs)
    return render(request, 'threat_exposure/acceptance/form.html', {
        'org': org, 'area': 'acceptance', 'form': form, 'finding': finding, 'control': control})


def _exception(request, org, pk):
    return access.get_object_or_404(
        RiskException.objects.filter(organization=org).select_related(
            'finding', 'control_assessment__control', 'created_by', 'technician', 'approved_by', 'revoked_by',
            'last_reviewed_by', 'ack_recipient', 'ack_requested_by', 'acknowledged_by', 'customer_representative',
            'renewed_from'),
        request.user, VIEW_PERM, pk=pk)


@access.require_org_perm(VIEW_PERM)
def detail(request, org_id, pk):
    org = request.threat_org
    exc = _exception(request, org, pk)
    user = request.user
    from audit.models import AuditLog
    history = (AuditLog.objects.filter(object_type='threat_exposure.RiskException', object_id=exc.pk)
               .select_related('user').order_by('-timestamp')[:50])
    may_decide = access.has_perm(user, org, acceptance.APPROVE_PERM) and access.is_msp_staff(user)
    is_requester = exc.created_by_id == user.pk
    ack_on = acceptance.ack_enabled()
    ctx = {
        'org': org, 'area': 'acceptance', 'e': exc, 'history': history,
        'show_costs': access.has_perm(user, org, acceptance.COST_PERM),
        'can_approve': may_decide and not is_requester and exc.decision == 'pending_approval',
        'approver_is_requester': may_decide and is_requester and exc.decision == 'pending_approval',
        'can_review': may_decide and not is_requester and exc.in_force,
        'can_revoke': exc.decision not in acceptance.CLOSED and exc.revoked_at is None and (
            may_decide or (is_requester and exc.decision == 'pending_approval')),
        'can_renew': exc.effective_decision in acceptance.CLOSED and acceptance.can_request(user, org)
        and acceptance.enabled() and not exc.renewals.filter(decision='pending_approval').exists(),
        'can_ack': ack_on and may_decide and exc.in_force and exc.ack_status != 'acknowledged',
        'ack_on': ack_on,
        'portal_users': acceptance.portal_users(org) if ack_on and may_decide and exc.in_force else [],
        'ack_default': exc.ack_text if exc.ack_status == 'requested' else acceptance.default_ack_text(exc),
        'disclaimer': acceptance.DISCLAIMER,
        'approve_form': ApproveForm(initial={'expires_on': exc.expires_on, 'next_review_on': exc.next_review_on}),
        'review_form': ReviewForm(initial={'next_review_on': exc.next_review_on}),
        'assets': list(exc.affected_assets.all()[:50]), 'documents': list(exc.supporting_documents.all()[:50]),
        'finding_status': acceptance.finding_status_label(exc.finding.status) if exc.finding_id else '',
        'renewals': list(exc.renewals.order_by('-created_at')[:10]),
    }
    return render(request, 'threat_exposure/acceptance/detail.html', ctx)


ACTIONS = ('approve', 'reject', 'revoke', 'review', 'renew', 'ack', 'unack')


@require_POST
@access.require_org_perm(VIEW_PERM)
def action(request, org_id, pk, action):
    org = request.threat_org
    if action not in ACTIONS:
        raise Http404('Unknown action.')
    exc = _exception(request, org, pk)
    user = request.user
    p = request.POST
    try:
        if action == 'approve':
            form = ApproveForm(p)
            if not form.is_valid():
                raise ValidationError('; '.join(e for errs in form.errors.values() for e in errs))
            d = form.cleaned_data
            acceptance.approve(user, exc, expires_on=d.get('expires_on'), next_review_on=d.get('next_review_on'),
                               note=d.get('note', ''), http_request=request)
            messages.success(request, 'Decision approved. The technical risk score is unchanged.')
        elif action == 'reject':
            acceptance.reject(user, exc, p.get('reason', ''), http_request=request)
            messages.success(request, 'Request rejected.')
        elif action == 'revoke':
            acceptance.revoke(user, exc, p.get('reason', ''), http_request=request)
            messages.success(request, 'Decision revoked.')
        elif action == 'review':
            form = ReviewForm(p)
            if not form.is_valid():
                raise ValidationError('; '.join(e for errs in form.errors.values() for e in errs))
            d = form.cleaned_data
            acceptance.review(user, exc, expires_on=d['expires_on'], next_review_on=d.get('next_review_on'),
                              note=d['note'], http_request=request)
            messages.success(request, 'Review recorded.')
        elif action == 'renew':
            new = acceptance.renew(user, exc, http_request=request)
            messages.success(request, 'Renewal requested; check the expiry date. It awaits approval.')
            return redirect('threat_exposure:acceptance_detail', org.pk, new.pk)
        elif action == 'ack':
            recipient = None
            if (p.get('recipient') or '').isdigit():
                recipient = get_user_model().objects.filter(pk=int(p['recipient']), is_active=True).first()
            acceptance.request_acknowledgement(user, exc, recipient, p.get('text', ''),
                                               reviewed=p.get('reviewed') == '1', http_request=request)
            messages.success(request, 'Sent to the customer portal for acknowledgement.')
        elif action == 'unack':
            acceptance.withdraw_acknowledgement(user, exc, http_request=request)
            messages.success(request, 'Acknowledgement request withdrawn.')
    except acceptance.AcceptanceUnavailable as e:
        messages.warning(request, str(e))
    except PermissionDenied as e:
        messages.error(request, str(e) or 'You may not do this.')
    except ValidationError as e:
        messages.error(request, ' '.join(e.messages))
    return redirect('threat_exposure:acceptance_detail', org.pk, exc.pk)
