"""CRM assessment, findings, estimate and report views (roadmap 97 / 98 first slice).

Reads need crm_view, changes need crm_manage_pipeline (the same permissions as
the opportunity they hang off). Every object is reached through the scoped
Opportunity queryset, so another MSP's data is a 404. Internal cost shows only
with pricing_view_internal_cost_rates; the customer summary never carries it.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.permission_utils import require_perm, user_has_perm
from files import upload_rules
from pricing.models import PriceBookItem
from pricing.permissions import can_view_costs

from . import assessment_services as svc
from .assessment_pdf import render_summary_pdf
from .models import Opportunity
from .models_assessment import (
    Assessment,
    AssessmentAnswer,
    AssessmentEstimate,
    AssessmentServiceMap,
    AssessmentTemplate,
)
from .views import _audit, _current_org, _scope_qs, opportunity_to_quote


def _opp(request, pk):
    return get_object_or_404(_scope_qs(request, Opportunity.objects.select_related('client_org')), pk=pk)


def _assessment(request, pk):
    a = get_object_or_404(Assessment.objects.select_related(
        'opportunity__client_org', 'template'), pk=pk)
    _opp(request, a.opportunity_id)  # 404 unless the opportunity is in scope
    return a


def _show_cost(request, assessment):
    return can_view_costs(request.user, assessment.organization)


# ---- Templates and service map -------------------------------------------------

@login_required
@require_perm('crm_view')
def template_list(request):
    org = _current_org(request)
    tpls = AssessmentTemplate.objects.filter(organization=org).prefetch_related('rules') if org else []
    return render(request, 'crm/assessment_templates.html', {
        'templates': tpls, 'can_manage': user_has_perm(request.user, 'crm_manage_pipeline')})


@login_required
@require_perm('crm_manage_pipeline')
@require_POST
def template_install_starter(request):
    org = _current_org(request)
    if org is None:
        raise Http404
    tpl = svc.install_starter_template(org, request.user)
    _audit(request, action='create', obj=tpl, description=f'Installed assessment template {tpl}')
    messages.success(request, f'Template "{tpl}" is available.')
    return redirect('crm:assessment_templates')


@login_required
@require_perm('crm_manage_pipeline')
@require_POST
def template_new_version(request, pk):
    org = _current_org(request)
    tpl = get_object_or_404(AssessmentTemplate, pk=pk, organization=org)
    new = tpl.new_version(request.user)
    _audit(request, action='create', obj=new, description=f'Created {new} from {tpl}')
    messages.success(request, f'Created {new}. The earlier version is unchanged.')
    return redirect('crm:assessment_templates')


@login_required
@require_perm('crm_view')
def service_map(request):
    org = _current_org(request)
    if org is None:
        raise Http404
    can_manage = user_has_perm(request.user, 'crm_manage_pipeline')
    services = {}
    for r in AssessmentTemplate.objects.filter(organization=org).prefetch_related('rules'):
        for rule in r.rules.exclude(service_key=''):
            services.setdefault(rule.service_key, rule.service_label or rule.service_key)
    items = PriceBookItem.objects.filter(is_active=True, price_book__is_active=True,
                                         price_book__organization__isnull=True).order_by('name')
    if request.method == 'POST':
        if not can_manage:
            raise Http404
        _save_service_map(request, org, services, items)
        messages.success(request, 'Service mapping saved.')
        return redirect('crm:assessment_service_map')
    current = {m.service_key: m.price_book_item_id for m in AssessmentServiceMap.objects.filter(organization=org)}
    return render(request, 'crm/assessment_service_map.html', {
        'rows': [(k, label, current.get(k)) for k, label in sorted(services.items())],
        'items': items, 'can_manage': can_manage})


@transaction.atomic
def _save_service_map(request, org, services, items):
    allowed = {str(i.pk): i for i in items}
    for key in services:
        chosen = allowed.get(request.POST.get(f'map__{key}', ''))
        if chosen is None:
            AssessmentServiceMap.objects.filter(organization=org, service_key=key).delete()
        else:
            AssessmentServiceMap.objects.update_or_create(
                organization=org, service_key=key, defaults={'price_book_item': chosen})
    _audit(request, action='update', obj=org, description='Updated assessment service mapping')


# ---- Assessments ---------------------------------------------------------------

@login_required
@require_perm('crm_manage_pipeline')
@require_POST
def assessment_create(request, opp_pk):
    opp = _opp(request, opp_pk)
    tpl = get_object_or_404(AssessmentTemplate, pk=request.POST.get('template') or 0,
                            organization=opp.organization, is_active=True)
    a = Assessment.objects.create(
        organization=opp.organization, opportunity=opp, template=tpl,
        title=(request.POST.get('title') or f'{tpl.name} - {opp.client_org.name}')[:200],
        status='in_progress', created_by=request.user)
    _audit(request, action='create', obj=a, description=f'Started assessment "{a.title}" on "{opp.name}"',
           extra={'opportunity_id': opp.pk, 'template_id': tpl.pk})
    return redirect('crm:assessment_detail', pk=a.pk)


def _answer_context(a):
    answers = {x.question_key: x for x in a.answers.all()}
    sections = [{'title': s.get('title', ''), 'questions': [
        {'q': q, 'answer': answers.get(q['key'])} for q in s.get('questions', [])]}
        for s in a.template.sections]
    return sections


@login_required
@require_perm('crm_view')
def assessment_detail(request, pk):
    a = _assessment(request, pk)
    return render(request, 'crm/assessment_detail.html', {
        'a': a, 'sections': _answer_context(a), 'findings': svc.sorted_findings(a),
        'estimates': a.estimates.all()[:5], 'sources': AssessmentAnswer.SOURCES,
        'verifications': AssessmentAnswer.VERIFICATION,
        'can_manage': user_has_perm(request.user, 'crm_manage_pipeline')})


def _check_evidence(upload):
    if upload.size > upload_rules.MAX_FILE_SIZE:
        return 'file is too large'
    return upload_rules.check_name(upload.name) or upload_rules.check_magic(upload.name, upload.read(16))


def _choice(post, name, allowed, default):
    v = post.get(name)
    return v if v in dict(allowed) else default


def _read_answer(request, q):
    """(value, upload, error) for one question from the posted form."""
    key = q['key']
    value, err = svc.normalize_value(q, request.POST.get(f'a__{key}'))
    upload = request.FILES.get(f'ev__{key}')
    if upload is not None:
        err = err or _check_evidence(upload)
        upload.seek(0)
    return value, upload, err


def _apply_answer(request, a, q, existing):
    key, post = q['key'], request.POST
    value, upload, err = _read_answer(request, q)
    if err:
        return err
    if not value and existing is None and upload is None:
        return ''
    ans = existing or AssessmentAnswer(assessment=a, question_key=key)
    fields = (value, post.get(f'note__{key}', '')[:2000],
              _choice(post, f'src__{key}', AssessmentAnswer.SOURCES, 'interview'),
              _choice(post, f'ver__{key}', AssessmentAnswer.VERIFICATION, 'unverified'),
              post.get(f'by__{key}', '')[:200])
    if existing is not None and upload is None and fields == (
            ans.value, ans.notes, ans.source, ans.verification, ans.answered_by_name):
        return ''  # unchanged: keep who recorded it and when
    ans.value, ans.notes, ans.source, ans.verification, ans.answered_by_name = fields
    ans.recorded_by, ans.recorded_at = request.user, timezone.now()
    if upload is not None:
        ans.evidence, ans.evidence_name = upload, upload.name[:255]
    ans.save()
    return ''


@login_required
@require_perm('crm_manage_pipeline')
@require_POST
def assessment_save(request, pk):
    a = _assessment(request, pk)
    existing = {x.question_key: x for x in a.answers.all()}
    errors = []
    with transaction.atomic():
        for _s, q in a.template.questions():
            err = _apply_answer(request, a, q, existing.get(q['key']))
            if err:
                errors.append(f'{q["label"]}: {err}')
        a.save()  # touches updated_at
    _audit(request, action='update', obj=a, description=f'Saved answers on assessment "{a.title}"')
    for e in errors:
        messages.error(request, e)
    if not errors:
        messages.success(request, 'Answers saved.')
    return redirect('crm:assessment_detail', pk=a.pk)


@login_required
@require_perm('crm_manage_pipeline')
@require_POST
def assessment_evaluate(request, pk):
    a = _assessment(request, pk)
    found = svc.evaluate_findings(a)
    _audit(request, action='update', obj=a, description=f'Evaluated findings on "{a.title}": {len(found)}')
    messages.success(request, f'{len(found)} finding(s) from the answers.')
    return redirect('crm:assessment_detail', pk=a.pk)


@login_required
@require_perm('crm_manage_pipeline')
@require_POST
def assessment_findings_update(request, pk):
    a = _assessment(request, pk)
    chosen = set(request.POST.getlist('include'))
    for f in a.findings.all():
        f.included = str(f.pk) in chosen
        f.internal_notes = request.POST.get(f'inote__{f.pk}', f.internal_notes)[:2000]
        f.save(update_fields=['included', 'internal_notes'])
    _audit(request, action='update', obj=a, description=f'Updated finding selection on "{a.title}"')
    return redirect('crm:assessment_detail', pk=a.pk)


@login_required
@require_perm('crm_view')
def evidence_download(request, pk, key):
    a = _assessment(request, pk)
    ans = get_object_or_404(AssessmentAnswer, assessment=a, question_key=key)
    if not ans.evidence:
        raise Http404
    resp = FileResponse(ans.evidence.open('rb'), as_attachment=True, filename=ans.evidence_name or 'evidence')
    resp['X-Content-Type-Options'] = 'nosniff'
    return resp


# ---- Estimates -----------------------------------------------------------------

@login_required
@require_perm('crm_manage_pipeline')
@require_POST
def estimate_create(request, pk):
    a = _assessment(request, pk)
    est = svc.build_estimate(a, request.user)
    _audit(request, action='create', obj=est, description=f'Built estimate for "{a.title}" ({est.total})')
    return redirect('crm:assessment_estimate', pk=est.pk)


def _estimate(request, pk):
    est = get_object_or_404(AssessmentEstimate.objects.select_related('assessment'), pk=pk)
    _assessment(request, est.assessment_id)
    return est


@login_required
@require_perm('crm_view')
def estimate_detail(request, pk):
    est = _estimate(request, pk)
    a = _assessment(request, est.assessment_id)
    return render(request, 'crm/assessment_estimate.html', {
        'est': est, 'a': a, 'lines': est.lines.select_related('price_book_item'),
        'show_cost': _show_cost(request, a),
        'can_manage': user_has_perm(request.user, 'crm_manage_pipeline')})


@login_required
@require_perm('crm_manage_pipeline')
@require_POST
def estimate_to_quote(request, pk):
    """Draft quote through the existing opportunity_to_quote path, selected priced lines only."""
    est = _estimate(request, pk)
    opp = _opp(request, est.assessment.opportunity_id)
    if opp.quote_id or est.quote_id:
        messages.error(request, 'This opportunity already has a quote; change it there.')
        return redirect('crm:assessment_estimate', pk=est.pk)
    chosen = set(request.POST.getlist('line'))
    est.lines.update(is_selected=False)
    est.lines.filter(pk__in=[int(c) for c in chosen if c.isdigit()]).update(is_selected=True)
    with transaction.atomic():
        opportunity_to_quote(request, opp.pk)
        opp.refresh_from_db()
        if opp.quote_id is None:
            raise Http404
        n = svc.add_estimate_lines_to_quote(est, opp.quote)
        est.quote = opp.quote
        est.save(update_fields=['quote'])
    _audit(request, action='update', obj=est, description=f'Estimate lines added to draft quote ({n})',
           extra={'quote_id': opp.quote_id, 'lines': n})
    messages.success(request, f'{n} line(s) added to the draft quote. Nothing was sent.')
    return redirect('crm:opportunity_detail', pk=opp.pk)


# ---- Reports -------------------------------------------------------------------

@login_required
@require_perm('crm_view')
def assessment_report(request, pk):
    a = _assessment(request, pk)
    est = a.estimates.first()
    return render(request, 'crm/assessment_report.html', {
        'a': a, 'sections': _answer_context(a), 'findings': svc.sorted_findings(a), 'est': est,
        'lines': est.lines.all() if est else [], 'show_cost': _show_cost(request, a)})


@login_required
@require_perm('crm_view')
def assessment_summary(request, pk):
    a = _assessment(request, pk)
    return render(request, 'crm/assessment_summary.html', {'a': a, 's': svc.customer_summary(a)})


@login_required
@require_perm('crm_view')
def assessment_summary_pdf(request, pk):
    a = _assessment(request, pk)
    resp = HttpResponse(render_summary_pdf(svc.customer_summary(a)), content_type='application/pdf')
    resp['Content-Disposition'] = f'attachment; filename="assessment-{a.pk}-summary.pdf"'
    return resp
