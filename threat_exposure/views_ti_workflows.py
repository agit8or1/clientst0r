"""Phase 119 workflow pages: documentation gaps and the verification queue
(119.16), intelligence alerts and rules (119.17), remediation campaigns
(119.18), MSP-wide intelligence reports and exports (119.28).

Every page is 404 while the module, "Threat intelligence" or its own switch is
off, checks permissions server-side through threat_exposure.access, limits
every list, count and export to the viewer's customers, and reads stored rows
only (no outside call during a request; alert delivery runs in the scheduler).
Changes are POST with CSRF and audited by the workflow services.

    /threat-exposure/intel/gaps/                         gaps dashboard (all customers)       threat_view_details
    /threat-exposure/<org>/intel/gaps/                   one customer's gaps, Detect now       threat_view_details
    /threat-exposure/<org>/intel/gaps/<pk>/<action>/      resolve / dismiss / task / ticket     per action
    /threat-exposure/intel/verification/                 verification queue                    threat_view_details
    /threat-exposure/intel/verification/<pk>/<action>/    start / complete / dismiss            threat_manage_evidence
    /threat-exposure/intel/alerts/                       alert history; acknowledge            threat_view_details
    /threat-exposure/intel/alerts/rules/[new/|<pk>/]     rules (install-wide)                  threat_manage_notifications
    /threat-exposure/intel/alerts/channels/[new/|<pk>/]  Teams / Slack / webhook channels      threat_manage_notifications
    /threat-exposure/intel/campaigns/[new/|<pk>/]        campaigns and customer targets        threat_manage_campaigns
    /threat-exposure/intel/reports/[export/]             MSP-wide report; CSV / XLSX           threat_view_details / threat_export
    /threat-exposure/<org>/intel/export/                 one customer's data; CSV / XLSX       threat_export
"""
from __future__ import annotations

import io

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from audit.guard import audited_export

from . import access, audit
from .models import (CampaignTarget, DocumentationGap, IntelAlertChannel, IntelAlertEvent, IntelAlertRule,
                     RemediationCampaign, VerificationTask)
from .models.campaigns import CAMPAIGN_STATUSES
from .workflows import alerting, campaigns as camp, gaps, impact, reports
from .workflows.forms import AlertRuleForm, CampaignForm, ChannelForm, SuppressionForm

PAGE_SIZE = 50
VIEW = access.INTEL_IMPACT_PERM            # threat_view_details
EXPORT = 'threat_export'


def _errors(request, exc):
    for m in getattr(exc, 'messages', None) or [str(exc)]:
        messages.error(request, m)


def _form_errors(request, form):
    for field, errs in form.errors.items():
        for e in errs:
            messages.error(request, e if field == '__all__' else f'{form.fields[field].label or field}: {e}')


def _org_switch(switch):
    if not access.intel_feature_enabled(switch):
        raise Http404('This threat intelligence area is turned off.')


def _qs_params(request):
    p = request.GET.copy()
    p.pop('page', None)
    return p.urlencode()


def _nav(tab):
    return {'wf_tab': tab, 'wf_on': {
        'gaps': access.intel_feature_enabled(gaps.SWITCH), 'alerts': access.intel_feature_enabled(alerting.SWITCH),
        'campaigns': access.intel_feature_enabled(camp.SWITCH), 'reports': access.intel_feature_enabled()}}


_NO_LINKS = {'campaigns': False, 'alerts': False, 'gaps': False, 'reports': False}
_UNSET = object()


def workflow_links(user, view_allowed=_UNSET):
    """Which workflow buttons another page may show (switch on and a permission
    somewhere). Reads the settings once; `view_allowed` is the caller's
    already computed org_ids(user, threat_view_details)."""
    from .models.config import INTEL_SWITCH_REQUIRES
    if not access.intel_feature_enabled():
        return dict(_NO_LINKS)
    st = access.module_settings()

    def on(switch):
        return bool(getattr(st, switch, False)) and all(getattr(st, r, False)
                                                         for r in INTEL_SWITCH_REQUIRES.get(switch, ()))
    if view_allowed is _UNSET:
        view_allowed = access.org_ids(user, VIEW)
    sees = view_allowed is None or bool(view_allowed)
    return {'campaigns': on(camp.SWITCH) and access.holds_anywhere(user, camp.PERM),
            'alerts': sees and on(alerting.SWITCH), 'gaps': sees and on(gaps.SWITCH), 'reports': sees}


# --- 119.16 documentation gaps ---------------------------------------------------------------------------------------

@access.require_intel_perm(VIEW, gaps.SWITCH)
def gaps_overview(request):
    allowed = request.threat_org_ids
    cov = gaps.coverage(allowed)
    from core.models import Organization
    names = dict(Organization.objects.filter(pk__in=cov).values_list('pk', 'name'))
    rows = sorted(({'org_id': k, 'name': names.get(k, k), **v} for k, v in cov.items()),
                  key=lambda r: (-r['high'], -r['open'], str(r['name']).lower()))
    by_rule = DocumentationGap.objects.filter(status='open')
    if allowed is not None:
        by_rule = by_rule.filter(organization_id__in=allowed)
    by_rule = dict(by_rule.order_by().values_list('rule_key').annotate(n=Count('pk')))
    page = Paginator(rows, PAGE_SIZE).get_page(request.GET.get('page'))
    return render(request, 'threat_exposure/workflows/gaps_overview.html', {
        'page': page, 'rows': page.object_list, 'query': _qs_params(request),
        'rules': [(k, v[0], v[1], gaps.EFFECT_LABELS[v[2]], by_rule.get(k, 0)) for k, v in gaps.RULES.items()],
        **_nav('gaps')})


@access.require_org_perm(VIEW)
def gaps_customer(request, org_id):
    _org_switch(gaps.SWITCH)
    org = request.threat_org
    status = request.GET.get('status') or 'open'
    rule = request.GET.get('rule') or ''
    qs = DocumentationGap.objects.filter(organization=org).select_related('verification_task', 'ticket')
    if status in ('open', 'resolved', 'dismissed'):
        qs = qs.filter(status=status)
    if rule in gaps.RULES:
        qs = qs.filter(rule_key=rule)
    page = Paginator(qs.order_by('severity', 'rule_key', 'target_label'), PAGE_SIZE).get_page(request.GET.get('page'))
    for g in page.object_list:
        g.rule_label = gaps.RULES.get(g.rule_key, (g.rule_key,))[0]
        g.inline_field = gaps.INLINE_FIELDS.get(g.rule_key)
        g.effect_label = gaps.EFFECT_LABELS.get(g.coverage_effect, '')
    from .remediation import assignable_technicians
    can_edit = access.has_perm(request.user, org, gaps.EDIT_PERM)
    return render(request, 'threat_exposure/workflows/gaps_customer.html', {
        'org': org, 'page': page, 'rows': page.object_list, 'status': status, 'rule': rule, 'query': _qs_params(request),
        'rules': [(k, v[0]) for k, v in gaps.RULES.items()], 'coverage': gaps.coverage_for(org.pk),
        'can_edit': can_edit, 'can_ticket': access.has_perm(request.user, org, gaps.TICKET_PERM),
        'technicians': assignable_technicians(org) if can_edit else [], **_nav('gaps')})


@require_POST
@access.require_org_perm(gaps.EDIT_PERM)
def gaps_detect(request, org_id):
    _org_switch(gaps.SWITCH)
    org = request.threat_org
    r = gaps.detect(org, user=request.user)
    audit.record(request.user, 'update', org, 'Documentation gaps detected', event='threat_intel_gaps_detect',
                 organization=org, request=request, extra=r)
    messages.success(request, f"Detection finished: {r['opened']} new, {r['kept']} still open, {r['resolved']} "
                              'resolved.')
    return redirect('threat_exposure:ti_gaps_customer', org_id=org.pk)


@require_POST
@access.require_org_perm(VIEW)
def gap_action(request, org_id, pk, action):
    _org_switch(gaps.SWITCH)
    org = request.threat_org
    gap = get_object_or_404(DocumentationGap.objects.select_related('organization'), organization=org, pk=pk)
    p = request.POST
    try:
        if action == 'resolve':
            gaps.resolve(gap, request.user, p.get('note', ''), p.get('value', ''))
            messages.success(request, 'Gap resolved.')
        elif action == 'dismiss':
            gaps.dismiss(gap, request.user, p.get('reason', ''))
            messages.success(request, 'Gap dismissed.')
        elif action == 'task':
            assignee = None
            if (p.get('assignee') or '').isdigit():
                from django.contrib.auth import get_user_model
                assignee = get_user_model().objects.filter(pk=int(p['assignee']), is_active=True).first()
            due = None
            if p.get('due_on'):
                from datetime import date
                try:
                    due = date.fromisoformat(p['due_on'])
                except ValueError:
                    raise ValidationError('Enter the due date as YYYY-MM-DD.')
            _task, created = gaps.create_task(gap, request.user, assignee, due)
            messages.success(request, 'Documentation task created.' if created else 'A task already exists.')
        elif action == 'ticket':
            ticket, created = gaps.create_ticket(gap, request.user)
            messages.success(request, f'Ticket {ticket.ticket_number} {"created" if created else "already linked"}.')
        else:
            raise Http404()
    except (ValidationError, PermissionDenied) as exc:
        _errors(request, exc)
    except Exception as exc:  # noqa: BLE001 - ActionUnavailable and friends become a message
        from .remediation import ActionUnavailable
        if not isinstance(exc, ActionUnavailable):
            raise
        messages.error(request, str(exc))
    return redirect('threat_exposure:ti_gaps_customer', org_id=org.pk)


# --- 119.16 verification queue ---------------------------------------------------------------------------------------

@access.require_intel_perm(VIEW, gaps.SWITCH)
def verification_queue(request):
    allowed = request.threat_org_ids
    qs = VerificationTask.objects.select_related('organization', 'assigned_to')
    if allowed is not None:
        qs = qs.filter(organization_id__in=allowed)
    status = request.GET.get('status') or 'open'
    if status == 'open':
        qs = qs.filter(status__in=('open', 'in_progress'))
    elif status in ('done', 'dismissed'):
        qs = qs.filter(status=status)
    if request.GET.get('mine') == '1':
        qs = qs.filter(assigned_to=request.user)
    kind = request.GET.get('kind') or ''
    if kind == 'gaps':
        qs = qs.filter(rule_key__startswith='gap:')
    elif kind == 'conflicts':
        qs = qs.exclude(rule_key__startswith='gap:')
    page = Paginator(qs.order_by('status', 'due_on', '-created_at'), PAGE_SIZE).get_page(request.GET.get('page'))
    unverified = impact.current_matches(allowed, statuses=impact.VERIFY_STATUSES).order_by().values(
        'organization_id', 'organization__name').annotate(n=Count('pk')).order_by('-n')[:25]
    from .models import OwnershipReview, UnmatchedProduct
    can_install = access.can_manage_install(request.user, 'threat_manage_integrations')
    can_catalog = access.can_manage_install(request.user, access.INTEL_MANAGE_CATALOG_PERM)
    return render(request, 'threat_exposure/workflows/verification.html', {
        'page': page, 'rows': page.object_list, 'status': status, 'mine': request.GET.get('mine') == '1',
        'kind': kind, 'query': _qs_params(request), 'unverified': unverified,
        'ownership_open': OwnershipReview.objects.filter(status='open').count() if can_install else None,
        'product_review_open': (UnmatchedProduct.objects.filter(status='open').count()
                                if can_catalog and hasattr(UnmatchedProduct, 'status') else None),
        **_nav('verification')})


@require_POST
@access.require_intel_perm(VIEW, gaps.SWITCH)
def verification_action(request, pk, action):
    allowed = request.threat_org_ids
    qs = VerificationTask.objects.all()
    if allowed is not None:
        qs = qs.filter(organization_id__in=allowed)
    task = get_object_or_404(qs, pk=pk)
    try:
        gaps.task_action(task, request.user, action, request.POST.get('result', ''))
        messages.success(request, 'Task updated.')
    except (ValidationError, PermissionDenied) as exc:
        _errors(request, exc)
    return redirect('threat_exposure:ti_verification')


# --- 119.17 alerts ---------------------------------------------------------------------------------------------------

@access.require_intel_perm(VIEW, alerting.SWITCH)
def alert_list(request):
    qs = alerting.visible_events(request.user).select_related('rule', 'organization', 'threat', 'acknowledged_by')
    state = request.GET.get('state') or 'open'
    if state == 'open':
        qs = qs.filter(state__in=alerting.OPEN_STATES)
    elif state in dict(IntelAlertEvent._meta.get_field('state').choices):
        qs = qs.filter(state=state)
    page = Paginator(qs.order_by('-created_at', '-pk'), PAGE_SIZE).get_page(request.GET.get('page'))
    can_manage = access.can_manage_install(request.user, alerting.MANAGE_PERM)
    failing = IntelAlertChannel.objects.filter(consecutive_failures__gt=0) if can_manage else []
    return render(request, 'threat_exposure/workflows/alerts.html', {
        'page': page, 'rows': page.object_list, 'state': state, 'query': _qs_params(request),
        'states': IntelAlertEvent._meta.get_field('state').choices, 'can_manage': can_manage,
        'failing_channels': failing, **_nav('alerts')})


@require_POST
@access.require_intel_perm(VIEW, alerting.SWITCH)
def alert_ack(request, pk):
    ev = get_object_or_404(alerting.visible_events(request.user), pk=pk)
    try:
        alerting.acknowledge(ev, request.user, request.POST.get('note', ''))
        messages.success(request, 'Alert acknowledged.')
    except (ValidationError, PermissionDenied) as exc:
        _errors(request, exc)
    return redirect('threat_exposure:ti_alerts')


rules_perm = access.require_install_perm(alerting.MANAGE_PERM)


def _alerts_on():
    _org_switch(alerting.SWITCH)


@rules_perm
def alert_rules(request):
    _alerts_on()
    rules = IntelAlertRule.objects.select_related('organization').annotate(
        open_events=Count('events', filter=Q(events__state__in=alerting.OPEN_STATES)))
    return render(request, 'threat_exposure/workflows/alert_rules.html', {
        'rules': rules, 'conditions': alerting.CONDITIONS,
        'channels': IntelAlertChannel.objects.all(), **_nav('rules')})


@rules_perm
def alert_rule_edit(request, pk=None):
    _alerts_on()
    obj = get_object_or_404(IntelAlertRule, pk=pk) if pk else None
    form = AlertRuleForm(request.POST or None, instance=obj)
    if request.method == 'POST':
        if form.is_valid():
            before = {} if obj is None else {f: str(getattr(IntelAlertRule.objects.get(pk=obj.pk), f))
                                             for f in form.changed_data if hasattr(obj, f)}
            rule = form.save(commit=False)
            if rule.pk is None:
                rule.owner = request.user
            rule.save()
            audit.record(request.user, 'update' if obj else 'create', rule,
                         f'Intelligence alert rule {"updated" if obj else "created"}: {rule.name}',
                         event='threat_intel_alert_rule', organization=rule.organization, request=request,
                         changes={f: {'from': before.get(f), 'to': str(getattr(rule, f, ''))}
                                  for f in form.changed_data if hasattr(rule, f)})
            messages.success(request, 'Rule saved. It is evaluated at the next alert run.')
            return redirect('threat_exposure:ti_alert_rules')
        _form_errors(request, form)
    return render(request, 'threat_exposure/workflows/alert_rule_form.html', {
        'form': form, 'obj': obj, 'conditions': alerting.CONDITIONS, **_nav('rules')})


@rules_perm
def alert_channels(request):
    _alerts_on()
    return render(request, 'threat_exposure/workflows/alert_channels.html', {
        'channels': IntelAlertChannel.objects.all(), **_nav('rules')})


@rules_perm
def alert_channel_edit(request, pk=None):
    _alerts_on()
    obj = get_object_or_404(IntelAlertChannel, pk=pk) if pk else None
    form = ChannelForm(request.POST or None, instance=obj)
    if request.method == 'POST':
        if form.is_valid():
            ch = form.save(commit=False)
            if ch.pk is None:
                ch.created_by = request.user
            ch.save()
            audit.record(request.user, 'update' if obj else 'create', ch,
                         f'Intelligence alert channel {"updated" if obj else "added"}: {ch.name}',
                         event='threat_intel_alert_channel', organization=None, request=request,
                         extra={'kind': ch.kind, 'enabled': ch.enabled,
                                'url_changed': bool(form.cleaned_data.get('url')),
                                'secret_changed': bool(form.cleaned_data.get('signing_secret'))})
            messages.success(request, 'Channel saved.')
            return redirect('threat_exposure:ti_alert_channels')
        _form_errors(request, form)
    return render(request, 'threat_exposure/workflows/alert_channel_form.html', {
        'form': form, 'obj': obj, **_nav('rules')})


@rules_perm
def alert_suppressions(request):
    """119.17: the suppression-rule list (in force, then ended or expired)."""
    _alerts_on()
    from .models import IntelAlertSuppression
    now = timezone.now()
    qs = IntelAlertSuppression.objects.select_related('rule', 'organization', 'threat', 'created_by', 'ended_by')
    active = list(qs.filter(ended_at__isnull=True, expires_at__gt=now))
    past = Paginator(qs.filter(Q(ended_at__isnull=False) | Q(expires_at__lte=now)).order_by('-created_at', '-pk'),
                     PAGE_SIZE).get_page(request.GET.get('page'))
    return render(request, 'threat_exposure/workflows/alert_suppressions.html', {
        'active': active, 'past': past, 'conditions': alerting.CONDITIONS, 'now': now, **_nav('rules')})


@rules_perm
def alert_suppression_new(request):
    _alerts_on()
    form = SuppressionForm(request.POST or None)
    if request.method == 'POST':
        if form.is_valid():
            d = form.cleaned_data
            try:
                alerting.create_suppression(request.user, name=d['name'], reason=d['reason'],
                                            expires_at=d['expires_at'], rule=d.get('rule'),
                                            condition_key=d.get('condition_key') or '',
                                            organization=d.get('organization'), threat=d.get('threat_key'),
                                            request=request)
                messages.success(request, 'Suppression saved. Matching alerts are recorded as suppressed until it '
                                          'ends.')
                return redirect('threat_exposure:ti_alert_suppressions')
            except ValidationError as exc:
                _errors(request, exc)
        else:
            _form_errors(request, form)
    return render(request, 'threat_exposure/workflows/alert_suppression_form.html', {'form': form, **_nav('rules')})


@require_POST
@rules_perm
def alert_suppression_end(request, pk):
    _alerts_on()
    from .models import IntelAlertSuppression
    s = get_object_or_404(IntelAlertSuppression, pk=pk)
    alerting.end_suppression(s, request.user, request=request)
    messages.success(request, f'Suppression "{s.name}" ended.')
    return redirect('threat_exposure:ti_alert_suppressions')


# --- 119.18 campaigns ------------------------------------------------------------------------------------------------

def _visible_campaigns(user, allowed):
    qs = RemediationCampaign.objects.select_related('threat', 'owner')
    if allowed is None:
        return qs
    return qs.filter(Q(targets__organization_id__in=allowed) | Q(created_by=user)).distinct()


@access.require_intel_perm(camp.PERM, camp.SWITCH)
def campaign_list(request):
    allowed = request.threat_org_ids
    status = request.GET.get('status') or ''
    qs = _visible_campaigns(request.user, allowed)
    if status in dict(CAMPAIGN_STATUSES):
        qs = qs.filter(status=status)
    page = Paginator(qs.order_by('-created_at'), PAGE_SIZE).get_page(request.GET.get('page'))
    now = timezone.now()
    for c in page.object_list:
        c.progress = camp.progress(c, allowed, now)
        c.threat_url = impact.threat_link(c.threat) if c.threat_id else ''
    suggestions = reports.threat_rows(allowed, limit=10)
    return render(request, 'threat_exposure/workflows/campaigns.html', {
        'page': page, 'rows': page.object_list, 'status': status, 'statuses': CAMPAIGN_STATUSES,
        'query': _qs_params(request), 'suggestions': suggestions, **_nav('campaigns')})


@access.require_intel_perm(camp.PERM, camp.SWITCH)
def campaign_new(request):
    initial = {'threat_key': (request.GET.get('threat') or '')[:80]}
    form = CampaignForm(request.POST or None, initial=initial)
    if request.method == 'POST':
        if form.is_valid():
            d = form.cleaned_data
            c = camp.create(request.user, form.threat, title=d.get('title') or '', priority=d['priority'],
                            deadline=d.get('deadline'), instructions=d.get('instructions') or '',
                            checklist=form.checklist, communication_draft=d.get('communication_draft') or '')
            messages.success(request, f'Campaign created with {c.targets.count()} customer target(s). Activate it '
                                      'when ready.')
            return redirect('threat_exposure:ti_campaign', pk=c.pk)
        _form_errors(request, form)
    return render(request, 'threat_exposure/workflows/campaign_form.html', {'form': form, **_nav('campaigns')})


def _ti_ai_on():
    """119.27 OPTIONAL AI: the customer notification draft link shows only while the switch is on."""
    from .ai import intel_assists
    return access.intel_feature_enabled(intel_assists.CUSTOMER_SWITCH)


@access.require_intel_perm(camp.PERM, camp.SWITCH)
def campaign_detail(request, pk):
    allowed = request.threat_org_ids
    c = get_object_or_404(_visible_campaigns(request.user, allowed), pk=pk)
    c.projects_on = camp.projects_available()   # 119.18 PSA projects
    targets = c.targets.select_related('organization', 'technician', 'ticket__status', 'verified_by', 'project') \
        .annotate(asset_count=Count('assets'))
    if allowed is not None:
        targets = targets.filter(organization_id__in=allowed)
    now = timezone.now()
    targets = list(targets.order_by('organization__name'))
    for t in targets:
        t.metrics = camp.target_metrics(t, c.deadline, now)
        t.can_verify = access.has_perm(request.user, t.organization_id, camp.VERIFY_PERM)
        t.can_exception = access.has_perm(request.user, t.organization_id, camp.EXCEPTION_PERM)
    from .remediation import assignable_technicians
    return render(request, 'threat_exposure/workflows/campaign_detail.html', {
        'c': c, 'targets': targets, 'progress': camp.progress(c, allowed, now),
        'threat_url': impact.threat_link(c.threat) if c.threat_id else '', 'statuses': CAMPAIGN_STATUSES,
        'technicians': assignable_technicians(None), 'actions': camp.TARGET_ACTIONS, **_nav('campaigns'),
        'ti_ai_on': _ti_ai_on()})


@require_POST
@access.require_intel_perm(camp.PERM, camp.SWITCH)
def campaign_action(request, pk, action):
    c = get_object_or_404(_visible_campaigns(request.user, request.threat_org_ids), pk=pk)
    try:
        if action == 'status':
            camp.set_status(c, request.user, request.POST.get('status') or '')
            messages.success(request, 'Campaign status changed.')
        elif action == 'sync':
            n = camp.sync_targets(c, request.user)
            messages.success(request, f'{n} customer target(s) added.')
        elif action == 'tickets':
            if c.status != 'active':
                raise ValidationError('Activate the campaign before creating tickets.')
            r = camp.create_tickets(c, request.user)
            messages.success(request, f"Tickets: {r['created']} created, {r['linked']} linked to an existing open "
                                      f"ticket, {r['skipped']} skipped (service desk off or no permission).")
        elif action == 'projects':
            if c.status in ('cancelled', 'completed'):
                raise ValidationError('This campaign is closed.')
            if not camp.projects_available():
                raise ValidationError('PSA projects are off.')
            r = camp.create_projects(c, request.user)
            messages.success(request, f"PSA projects: {r['created']} created, {r['linked']} linked to an existing "
                                      f"open project, {r['skipped']} skipped (service desk off or no permission).")
        else:
            raise Http404()
    except (ValidationError, PermissionDenied) as exc:
        _errors(request, exc)
    return redirect('threat_exposure:ti_campaign', pk=c.pk)


@require_POST
@access.require_intel_perm(camp.PERM, camp.SWITCH)
def campaign_target_action(request, pk, tid, action):
    allowed = request.threat_org_ids
    qs = CampaignTarget.objects.select_related('campaign', 'organization').filter(campaign_id=pk)
    if allowed is not None:
        qs = qs.filter(organization_id__in=allowed)
    t = get_object_or_404(qs, pk=tid)
    p = request.POST
    try:
        if action == 'ticket':
            if t.campaign.status != 'active':
                raise ValidationError('Activate the campaign before creating tickets.')
            ticket, created = camp.create_ticket(t, request.user)
            messages.success(request, f'Ticket {ticket.ticket_number} {"created" if created else "linked"}.')
        elif action == 'project':
            if t.campaign.status in ('cancelled', 'completed'):
                raise ValidationError('This campaign is closed.')
            project, created = camp.create_project(t, request.user)
            messages.success(request, f'PSA project "{project.name}" {"created" if created else "linked"}.')
        else:
            until = None
            if p.get('until'):
                from datetime import date
                try:
                    until = date.fromisoformat(p['until'])
                except ValueError:
                    raise ValidationError('Enter the end date as YYYY-MM-DD.')
            tech = None
            if action == 'assign' and (p.get('technician') or '').isdigit():
                from django.contrib.auth import get_user_model
                tech = get_user_model().objects.filter(pk=int(p['technician']), is_active=True).first()
            camp.target_action(t, request.user, action, note=p.get('note', ''), evidence=p.get('evidence', ''),
                               until=until, technician=tech)
            messages.success(request, f'{t.organization.name}: {action} recorded.')
    except (ValidationError, PermissionDenied) as exc:
        _errors(request, exc)
    except Exception as exc:  # noqa: BLE001
        from .remediation import ActionUnavailable
        if not isinstance(exc, ActionUnavailable):
            raise
        messages.error(request, str(exc))
    return redirect('threat_exposure:ti_campaign', pk=pk)


# --- 119.28 reports and exports --------------------------------------------------------------------------------------

@access.require_intel_perm(VIEW)
def intel_reports(request):
    allowed = request.threat_org_ids
    rows = reports.msp_summary(allowed)
    threats = reports.threat_rows(allowed, limit=25)
    ages = {}
    now = timezone.now()
    for m in impact.affected(allowed).values_list('first_seen_at', flat=True)[:20000]:
        label = reports._bucket(reports._age(m, now))
        ages[label] = ages.get(label, 0) + 1
    total = sum(ages.values()) or 1
    aging = [(label, ages.get(label, 0), round(100 * ages.get(label, 0) / total)) for _l, label in reports.AGE_BUCKETS]
    totals = {k: sum(r[k] for r in rows) for k in ('affected', 'kev', 'critical', 'campaigns_open', 'sla_met',
                                                   'sla_missed', 'gaps')}
    export_ids = access.org_ids(request.user, EXPORT)
    return render(request, 'threat_exposure/workflows/reports.html', {
        'rows': rows, 'threats': threats, 'aging': aging, 'totals': totals,
        'incomplete': sum(1 for r in rows if r['coverage'] != 'complete'),
        'can_export': export_ids is None or bool(export_ids), **_nav('reports')})


def _file(name, fmt, sheets):
    stamp = timezone.localdate().strftime('%Y%m%d')
    if fmt == 'xlsx':
        from core.xlsx_safe import CONTENT_TYPE, workbook_bytes
        resp = HttpResponse(workbook_bytes(sheets), content_type=CONTENT_TYPE)
        resp['Content-Disposition'] = f'attachment; filename="{name}-{stamp}.xlsx"'
    else:
        from core import csv_safe
        buf = io.StringIO()
        w = csv_safe.writer(buf)
        for i, (title, header, rows) in enumerate(sheets):
            if i:
                w.writerow([])
            if len(sheets) > 1:
                w.writerow([title])
            w.writerow(header)
            w.writerows(rows)
        resp = HttpResponse(buf.getvalue(), content_type='text/csv; charset=utf-8')
        resp['Content-Disposition'] = f'attachment; filename="{name}-{stamp}.csv"'
    resp['Cache-Control'] = 'no-store, private'
    return resp


@audited_export('threat_intel_report_export', object_type='threat_exposure.intel_report')
@access.require_intel_perm(EXPORT)
def intel_reports_export(request):
    allowed = access.org_ids(request.user, EXPORT)
    view = access.org_ids(request.user, VIEW)
    if allowed is None:
        allowed = view
    elif view is not None:
        allowed = allowed & view
    fmt = 'xlsx' if request.GET.get('format') == 'xlsx' else 'csv'
    s_header, s_rows = reports.summary_table(reports.msp_summary(allowed))
    t_header, t_rows = reports.threats_table(reports.threat_rows(allowed, limit=1000))
    return _file('threat-intelligence', fmt, [('Customers', s_header, s_rows), ('Threats', t_header, t_rows)])


@audited_export('threat_intel_customer_export', object_type='threat_exposure.intel_report')
@access.require_org_perm(EXPORT)
def intel_customer_export(request, org_id):
    if not access.intel_feature_enabled():
        raise Http404('Threat intelligence is turned off.')
    org = request.threat_org
    if not access.has_perm(request.user, org, VIEW):
        raise Http404('No such customer.')
    audience = reports.CUSTOMER if request.GET.get('audience') == 'customer' else reports.INTERNAL
    fmt = 'xlsx' if request.GET.get('format') == 'xlsx' else 'csv'
    sheets = reports.customer_tables(org, audience)
    return _file(f'threat-intelligence-{org.pk}-{audience}', fmt, sheets)


# --- 119.28 portal visibility ----------------------------------------------------------------------------------------

PORTAL_SWITCH = 'intel_portal_visibility_enabled'
PORTAL_PERM = 'threat_view_scores'


def portal_intel_visible(request):
    m = getattr(request, 'portal_membership', None)
    return bool(m is not None and access.intel_feature_enabled(PORTAL_SWITCH)
                and access.has_perm(request.user, m.organization, PORTAL_PERM))


def portal_intel(request):
    """The customer's own current threats: threat names, severity, status and
    remediation progress only (no inventory labels, versions, evidence or
    other customers). Off by default (Customer portal visibility switch)."""
    if not portal_intel_visible(request):
        raise Http404('Not available')
    org = request.portal_membership.organization
    rows = reports._threat_rows(org, statuses=impact.AFFECTED_STATUSES)
    now = timezone.now()
    items = [{'title': (d['threat'].title or d['threat'].canonical_key)[:200],
              'key': '' if d['threat'].canonical_key.startswith('TI-') else d['threat'].canonical_key,
              'severity': d['threat'].get_severity_display(), 'exploited': d['exploited'],
              'days': reports._age(d['first'], now)} for d in rows[:100]]
    targets = (CampaignTarget.objects.filter(organization=org).exclude(campaign__status__in=('draft', 'cancelled'))
               .select_related('campaign').order_by('-campaign__created_at')[:50])
    response = render(request, 'threat_exposure/workflows/portal_intel.html', {
        'organization': org, 'current': 'te_risk', 'items': items, 'targets': targets})
    response['Cache-Control'] = 'no-store, private'
    return response
