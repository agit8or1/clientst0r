"""118.17 Findings pages: the customer's findings (the Customer 360 Findings
section page, /threat-exposure/<org>/findings/), the findings of every
customer the user may see, the finding page with its actions, and the
create / edit form.

Reading needs threat_view_details; working findings threat_manage_findings;
verifying (and false positive) threat_resolve_findings; accepting a risk
threat_manage_findings (approval by a holder of threat_accept_risk, 118.22); evidence threat_manage_evidence; costs are shown only with
threat_view_costs. Lists read stored rows only (no engine run).
"""
from __future__ import annotations

import uuid

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Case, Count, IntegerField, Q, Value, When
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST

from . import access, audit, findings_generate, remediation, vocab
from .forms_findings import AcceptRiskForm, ExceptionForm, FindingForm
from .models import Finding
from .models.findings import FINDING_ORIGINS

VIEW_PERM = remediation.VIEW_PERM
MANAGE_PERM = remediation.MANAGE_PERM
PAGE_SIZE = 50
SEVERITY_ORDER = Case(*[When(severity=k, then=Value(i)) for i, (k, _l) in enumerate(vocab.SEVERITIES)],
                      default=Value(9), output_field=IntegerField())
SORTS = {
    'severity': ('Severity', [SEVERITY_ORDER.asc(), '-first_identified_at']),
    'risk': ('Risk contribution', ['-risk_contribution', SEVERITY_ORDER.asc()]),
    'newest': ('First identified (newest)', ['-first_identified_at']),
    'observed': ('Last observed', ['-last_observed_at']),
    'target': ('Target date', ['target_date', SEVERITY_ORDER.asc()]),
    'status': ('Status', ['status', SEVERITY_ORDER.asc()]),
}
STATUS_FILTERS = (('open', 'Open'), ('all', 'All')) + tuple(vocab.FINDING_STATUSES)


def _filtered(request, qs):
    g = request.GET
    status = g.get('status') or 'open'
    if status == 'open':
        qs = qs.filter(status__in=vocab.OPEN_FINDING_STATUSES)
    elif status in dict(vocab.FINDING_STATUSES):
        qs = qs.filter(status=status)
    if g.get('severity') in dict(vocab.SEVERITIES):
        qs = qs.filter(severity=g['severity'])
    if g.get('category') in dict(vocab.CATEGORY_CHOICES):
        qs = qs.filter(category=g['category'])
    if g.get('origin') in dict(FINDING_ORIGINS):
        qs = qs.filter(origin=g['origin'])
    if g.get('mine') == '1':
        qs = qs.filter(responsible_technician=request.user)
    q = (g.get('q') or '').strip()
    if q:
        qs = qs.filter(Q(title__icontains=q) | Q(description__icontains=q))
    sort = g.get('sort') if g.get('sort') in SORTS else 'severity'
    qs = qs.order_by(*SORTS[sort][1], '-pk')
    filters = {'status': status, 'severity': g.get('severity', ''), 'category': g.get('category', ''),
               'origin': g.get('origin', ''), 'mine': g.get('mine') == '1', 'q': q, 'sort': sort}
    return qs, filters


def _query_without_page(request):
    params = request.GET.copy()
    params.pop('page', None)
    return params.urlencode()


def _list_context(request, qs, org=None):
    qs = qs.select_related('responsible_technician', 'organization', 'ticket')
    qs, filters = _filtered(request, qs)
    page = Paginator(qs, PAGE_SIZE).get_page(request.GET.get('page'))
    return {
        'page': page, 'findings': page.object_list, 'filters': filters, 'org': org,
        'status_filters': STATUS_FILTERS, 'severities': vocab.SEVERITIES, 'categories': vocab.CATEGORY_CHOICES,
        'origins': FINDING_ORIGINS, 'sorts': [(k, v[0]) for k, v in SORTS.items()],
        'query': _query_without_page(request),
    }


def _severity_counts(qs):
    agg = qs.filter(status__in=vocab.OPEN_FINDING_STATUSES).aggregate(
        **{k: Count('pk', filter=Q(severity=k)) for k, _l in vocab.SEVERITIES},
        accepted=Count('pk', filter=Q(status='accepted_risk')),
        verify=Count('pk', filter=Q(status='pending_verification')))
    return agg


@access.require_org_perm(VIEW_PERM)
def findings_home(request, org_id):
    org = request.threat_org
    base = Finding.objects.filter(organization=org)
    ctx = _list_context(request, base, org)
    ctx.update({
        'counts': _severity_counts(base),
        'can_manage': access.has_perm(request.user, org, MANAGE_PERM),
        'generation_on': access.feature_enabled(findings_generate.SWITCH),
        'auto_tickets_on': access.feature_enabled(findings_generate.TICKET_SWITCH),
        'area': 'findings',
    })
    return render(request, 'threat_exposure/findings/list.html', ctx)


@access.require_module
def finding_list_all(request):
    if not request.user.is_authenticated:
        from django.contrib.auth.views import redirect_to_login
        return redirect_to_login(request.get_full_path())
    allowed = access.org_ids(request.user, VIEW_PERM)
    if allowed is not None and not allowed:
        raise Http404('No customer to show.')
    base = access.scope_queryset(Finding.objects.all(), request.user, VIEW_PERM)
    ctx = _list_context(request, base)
    ctx.update({'counts': _severity_counts(base), 'all_customers': True})
    return render(request, 'threat_exposure/findings/list.html', ctx)


def _finding(request, org, pk, perm=VIEW_PERM):
    return access.get_object_or_404(
        Finding.objects.filter(organization=org).select_related(
            'control', 'control_assessment', 'external_service', 'override_rule', 'responsible_technician',
            'verified_by', 'ticket', 'project', 'quote', 'customer_approval_requested_by'),
        request.user, perm, pk=pk)


@access.require_org_perm(VIEW_PERM)
def finding_detail(request, org_id, pk):
    org = request.threat_org
    f = _finding(request, org, pk)
    user = request.user
    perms = {p: access.has_perm(user, org, p) for p in (
        MANAGE_PERM, remediation.RESOLVE_PERM, remediation.ACCEPT_PERM, 'threat_manage_evidence',
        'threat_view_costs', 'threat_view_sensitive')}
    from audit.models import AuditLog
    history = (AuditLog.objects.filter(object_type='threat_exposure.Finding', object_id=f.pk)
               .select_related('user').order_by('-timestamp')[:30])
    ctx = {
        'org': org, 'f': f, 'area': 'findings',
        'can_manage': perms[MANAGE_PERM], 'can_resolve': perms[remediation.RESOLVE_PERM],
        # 118.22: technicians request acceptance; a holder of threat_accept_risk approves it.
        'can_accept': perms[MANAGE_PERM] and access.feature_enabled('risk_acceptance_enabled'),
        'can_evidence': perms['threat_manage_evidence'], 'show_costs': perms['threat_view_costs'],
        'can_ticket': remediation.can_create(user, org, 'ticket'),
        'can_project': remediation.can_create(user, org, 'project'),
        'can_quote': remediation.can_create(user, org, 'quote'),
        'assets': list(f.affected_assets.all()[:50]), 'locations': list(f.affected_locations.all()[:50]),
        'observations': list(f.observations.select_related('attachment').order_by('-observed_at')[:30]),
        'exceptions': list(f.exceptions.order_by('-created_at')),
        'history': history,
        'technicians': remediation.assignable_technicians(org) if perms[MANAGE_PERM] else [],
        'manual_statuses': [(k, l) for k, l in vocab.FINDING_STATUSES if k in remediation.MANUAL_STATUSES
                            and (k != 'false_positive' or perms[remediation.RESOLVE_PERM])],
        'accept_form': AcceptRiskForm(), 'exception_form': ExceptionForm(),
        'origin_label': dict(FINDING_ORIGINS).get(f.origin, f.origin),
        'counts_in_score': not f.is_mirror,
    }
    return render(request, 'threat_exposure/findings/detail.html', ctx)


@access.require_org_perm(MANAGE_PERM)
def finding_edit(request, org_id, pk=None):
    org = request.threat_org
    f = _finding(request, org, pk, MANAGE_PERM) if pk is not None else None
    show_costs = access.has_perm(request.user, org, 'threat_view_costs')
    if request.method == 'POST':
        form = FindingForm(request.POST, instance=f, organization=org, show_costs=show_costs)
        if form.is_valid():
            before = {} if f is None else {k: str(getattr(Finding.objects.get(pk=f.pk), k))
                                           for k in form.changed_data if k != 'affected_assets'}
            obj = form.save(commit=False)
            obj.organization = org
            if f is None:
                obj.dedup_key = f'manual:{uuid.uuid4().hex}'
                obj.origin = 'manual'
                obj.detection_source = 'manual'
                obj.created_by = request.user
            obj.updated_by = request.user
            obj.save()
            form.save_m2m()
            after = {k: str(getattr(obj, k)) for k in form.changed_data if k != 'affected_assets'}
            audit.record(request.user, 'create' if f is None else 'update', obj,
                         ('Finding recorded: ' if f is None else 'Finding edited: ') + obj.title,
                         event='threat_finding_created' if f is None else 'threat_finding_updated',
                         request=request, changes=audit.diff(before, after))
            from . import recalc
            recalc.request(org, reason='finding edited', user=request.user)
            messages.success(request, 'Finding saved.')
            return redirect('threat_exposure:finding_detail', org.pk, obj.pk)
    else:
        form = FindingForm(instance=f, organization=org, show_costs=show_costs)
    return render(request, 'threat_exposure/findings/form.html', {'org': org, 'f': f, 'form': form,
                                                                  'area': 'findings',
                                                                  'heading': 'Edit finding' if f else 'Record a finding'})


ACTIONS = ('ticket', 'project', 'quote', 'assign', 'review', 'status', 'approval', 'exception', 'accept',
           'evidence', 'verify', 'recalculate')


@require_POST
@access.require_org_perm(VIEW_PERM)
def finding_action(request, org_id, pk, action):
    org = request.threat_org
    if action not in ACTIONS:
        raise Http404('Unknown action.')
    f = _finding(request, org, pk)
    user = request.user
    p = request.POST
    try:
        if action in ('ticket', 'project', 'quote'):
            creator = {'ticket': remediation.create_ticket, 'project': remediation.create_project,
                       'quote': remediation.create_quote}[action]
            obj, created = creator(f, user)
            label = getattr(obj, 'ticket_number', None) or getattr(obj, 'quote_number', None) or str(obj)
            messages.success(request, f'{action.capitalize()} {label} created.' if created
                             else f'This finding already has {action} {label}; nothing new was created.')
        elif action == 'assign':
            tech = None
            if (p.get('technician') or '').isdigit():
                tech = get_user_model().objects.filter(pk=int(p['technician']), is_active=True).first()
                if tech is None:
                    raise ValidationError('Pick a technician.')
            remediation.assign(f, user, tech)
            messages.success(request, 'Responsible technician updated.')
        elif action == 'review':
            when = parse_date(p.get('review_on') or '')
            if when is None:
                raise ValidationError('Pick a review date.')
            remediation.schedule_review(f, user, when, p.get('note', ''))
            messages.success(request, f'Review scheduled for {when:%Y-%m-%d}.')
        elif action == 'status':
            remediation.set_status(f, user, p.get('status', ''), p.get('note', ''))
            messages.success(request, 'Status updated.')
        elif action == 'approval':
            remediation.request_customer_approval(f, user, p.get('note', ''))
            messages.success(request, 'Customer approval request recorded.')
        elif action == 'exception':
            form = ExceptionForm(p)
            if not form.is_valid():
                raise ValidationError('; '.join(e for errs in form.errors.values() for e in errs))
            remediation.document_exception(f, user, form.cleaned_data)
            messages.success(request, 'Exception documented; it awaits approval by another approver.')
        elif action == 'accept':
            form = AcceptRiskForm(p)
            if not form.is_valid():
                raise ValidationError('; '.join(e for errs in form.errors.values() for e in errs))
            remediation.accept_risk(f, user, form.cleaned_data)
            messages.success(request, 'Risk acceptance requested; it awaits approval by another approver. The '
                                      'technical risk score is unchanged.')
        elif action == 'evidence':
            remediation.attach_evidence(f, user, note=p.get('note', ''), upload=request.FILES.get('file'))
            messages.success(request, 'Evidence attached.')
        elif action == 'verify':
            remediation.verify(f, user, p.get('evidence', ''))
            messages.success(request, 'Remediation verified.')
            from . import snapshots
            if p.get('snapshot') == '1':
                snapshots.take(org, 'after_remediation', user=user, reason=f'After remediation of "{f.title}"')
        elif action == 'recalculate':
            if not access.has_perm(user, org, MANAGE_PERM):
                raise PermissionDenied('This needs threat_manage_findings.')
            from . import recalc
            recalc.request(org, reason='recalculation requested from a finding', user=user)
            messages.success(request, 'Recalculation requested.')
    except remediation.ActionUnavailable as exc:
        messages.warning(request, str(exc))
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
    return redirect('threat_exposure:finding_detail', org.pk, f.pk)


@require_POST
@access.require_org_perm(MANAGE_PERM)
def findings_generate_now(request, org_id):
    org = request.threat_org
    if not access.feature_enabled(findings_generate.SWITCH):
        messages.warning(request, 'Automated findings are turned off in the module settings.')
        return redirect('threat_exposure:findings_home', org.pk)
    summary = findings_generate.sync(org, user=request.user)
    messages.success(request, '{created} new, {updated} updated, {reopened} reopened, {cleared} awaiting '
                              'verification.'.format(**summary))
    return redirect('threat_exposure:findings_home', org.pk)
