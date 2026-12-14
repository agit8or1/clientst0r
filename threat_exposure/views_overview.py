"""118.16 Customer 360 risk section: the Executive overview (visuals), the
"Why this score?" view, the per-customer AI score adjustment override and
the Customer 360 section registration helpers.

Every page reads stored ScoreResult rows only (threat_exposure.overview); the
engine never runs while a page renders. Staff views show the engine score,
the AI adjustment line and the final score; customer-facing views (the portal,
threat_exposure.portal_views) show the final score only."""
from __future__ import annotations

from django import forms
from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from . import access, audit, overview, recalc, vocab
from .scoring import constants as C
from .models import ScoringConfig

VIEW = 'threat_view_scores'
DETAILS = 'threat_view_details'
EDIT = 'threat_edit_assessments'
SCORING = 'threat_manage_scoring'
SECTION_KEY = 'threat'


def is_staff(user):
    return bool(getattr(user, 'is_superuser', False) or access.is_msp_staff(user))


def workspace_url(org, sub=''):
    url = reverse('accounts:organization_detail', args=[org.pk]) + f'?tab={SECTION_KEY}'
    return url + (f'&te={sub}' if sub else '')


def _perms(user, org):
    return {
        'can_details': access.has_perm(user, org, DETAILS),
        'can_edit': access.has_perm(user, org, EDIT),
        'can_scoring': access.has_perm(user, org, SCORING),
        'can_history': access.has_perm(user, org, 'threat_view_history'),
    }


def _require_staff(request):
    if not is_staff(request.user):
        raise Http404('Not available.')


# --- Customer 360 section -------------------------------------------------------------------------

def section_visible(request, org):
    """Cheap: switch reads (memoized settings rows) and one permission check."""
    user = getattr(request, 'user', None)
    if user is None or not is_staff(user):
        return False
    if not access.feature_enabled('customer_dashboard_enabled'):
        return False
    return access.has_perm(user, org, VIEW)


def section_context(request, org):
    user = request.user
    sub = (request.GET.get('te') or 'overview').strip()
    base = workspace_url(org)
    ctx = {'org': org, 'nav': overview.section_nav(org, sub, base), 'te_sub': sub, 'te_base': base,
           'standalone': False}
    ctx.update(_perms(user, org))
    later = overview.later_section(sub)
    if later is not None:
        ctx['later'] = later
        return ctx
    if sub in ('scenarios', 'roadmap'):  # 118.20 scenarios / 118.21 remediation roadmap, drawn in place
        ctx['te_section'] = sub
        if sub == 'scenarios':
            from .views_scenarios import scenario_context
            ctx['scen'] = scenario_context(org) if ctx['can_details'] else None
        else:
            ctx['roadmap'] = _roadmap_context(user, org)
        return ctx
    ctx['te_sub'] = 'overview'
    ctx['nav'] = overview.section_nav(org, 'overview', base)
    ctx['d'] = overview.dashboard(org, staff=True)
    ctx['queued'] = _queued(org)
    return ctx


def _roadmap_context(user, org):
    """118.21: saved remediation plans (projected) and the planner link."""
    from . import planner
    from .models import RemediationPlan
    on = planner.enabled()
    can_plan = on and access.has_perm(user, org, planner.VIEW_PERM)
    plans = list(RemediationPlan.objects.filter(organization=org, status='active').order_by('-created_at', '-pk')
                 .only('pk', 'name', 'created_at', 'current_score', 'projected_score', 'projected_band',
                       'projected_insufficient', 'reduction', 'organization_id')[:10]) if can_plan else []
    return {'enabled': on, 'can_plan': can_plan, 'plans': plans,
            'planner_url': reverse('threat_exposure:planner', args=[org.pk]) if can_plan else ''}


def _queued(org):
    from .models import RecalculationRequest
    return RecalculationRequest.objects.filter(organization=org).only('requested_at', 'last_error').first()


def register():
    """Called from ThreatExposureConfig.ready(): the Customer 360 section."""
    from customer360.sections import register_section
    register_section(SECTION_KEY, 'Threat & Exposure', 'fa-shield-virus',
                     'threat_exposure/overview/section.html', order=95, visible=section_visible,
                     context=section_context, group='operations')


# --- standalone pages -----------------------------------------------------------------------------

@access.require_org_perm(VIEW)
def overview_page(request, org_id):
    """The Executive overview as its own page (print-friendly, linkable)."""
    _require_staff(request)
    org = request.threat_org
    if not access.feature_enabled('customer_dashboard_enabled'):
        raise Http404('The customer risk dashboard is turned off.')
    ctx = {'org': org, 'd': overview.dashboard(org, staff=True), 'standalone': True,
           'te_nav': overview.section_nav(org, 'overview', workspace_url(org)), 'te_sub': 'overview',
           'te_base': workspace_url(org), 'queued': _queued(org)}
    ctx.update(_perms(request.user, org))
    return render(request, 'threat_exposure/overview/page.html', ctx)


def _why_rows(org, breakdown, thresholds=None):
    cats = []
    for cat in breakdown.get('categories') or ():
        controls = sorted(cat.get('controls') or (),
                          key=lambda n: (-(n.get('overall_reduction') or 0), n.get('name') or ''))
        cats.append({
            'key': cat.get('category'), 'label': cat.get('label'), 'weight': cat.get('weight'),
            'normalized_weight': round(100 * float(cat.get('normalized_weight') or 0), 1),
            'applicable': cat.get('applicable', True), 'na': cat.get('not_applicable_justification') or '',
            'residual': cat.get('residual'), 'inherent': cat.get('inherent'),
            'band': overview.band_info(overview.category_band(cat, thresholds)),
            'completeness': cat.get('completeness'), 'confidence': cat.get('confidence'),
            'controls': [dict(n, url=overview.record_url(org, cat.get('category'), n.get('control_id'),
                                                         n.get('scope_id'))) for n in controls],
            'effective': cat.get('effective_safeguards') or [], 'missing': cat.get('missing_safeguards') or [],
            'unknown': cat.get('unknown_controls') or [], 'scopes': cat.get('affected_scopes') or [],
            'findings': cat.get('findings') or [], 'url': overview.category_url(org, cat.get('category')),
        })
    return cats


@access.require_org_perm(DETAILS)
def why_score(request, org_id):
    """"Why this score?" from the stored explanation of the latest result."""
    _require_staff(request)
    org = request.threat_org
    result = overview.latest_result(org)
    breakdown = (result.breakdown or {}) if result else {}
    can_sensitive = access.has_perm(request.user, org, 'threat_view_sensitive')
    adj = breakdown.get('adjustment') or {}
    ctx = {
        'org': org, 'result': result, 'b': breakdown,
        'band': overview.band_info(result.band if result else C.BAND_INSUFFICIENT),
        'categories': _why_rows(org, breakdown, ScoringConfig.get().band_thresholds or None), 'adj': adj,
        'adjustment': result.adjustment if result else None,
        'overrides': breakdown.get('overrides') or [],
        'recommendations': overview.top_contributors(org, breakdown, 15),
        'governance': breakdown.get('governance') or {},
        'can_sensitive': can_sensitive, 'back_url': workspace_url(org),
    }
    ctx.update(_perms(request.user, org))
    return render(request, 'threat_exposure/overview/why.html', ctx)


@require_POST
@access.require_org_perm(EDIT)
def recalculate(request, org_id):
    _require_staff(request)
    org = request.threat_org
    row = recalc.recalculate(org, force=True, user=request.user)
    if row is None:
        raise Http404('Threat & Exposure Assessment is turned off.')
    audit.record(request.user, 'update', row, 'Threat score recalculated', event='threat_recalculated',
                 request=request, extra={'final_score': row.final_score, 'insufficient': row.insufficient_data})
    if row.insufficient_data:
        messages.info(request, 'Recalculated: insufficient data for a score yet.')
    else:
        messages.success(request, f'Recalculated: risk {row.final_score}/100.')
    return redirect(workspace_url(org))


# --- per-customer AI score adjustment override (OPTIONAL AI, left over from 118.2) ------------------

class AIAdjustmentOverrideForm(forms.Form):
    ai_adjustment_mode = forms.ChoiceField(
        label='AI score adjustment for this customer', required=False,
        choices=[('', 'Inherit the install setting')] + list(vocab.AI_ADJUSTMENT_MODES))
    ai_adjustment_max_points = forms.IntegerField(
        label='Maximum adjustment (points)', required=False, min_value=0, max_value=vocab.MAX_ADJUSTMENT_POINTS,
        help_text=f'0 to {vocab.MAX_ADJUSTMENT_POINTS}. Leave empty to inherit the install maximum.')


@access.require_org_perm(SCORING)
def ai_adjustment(request, org_id):
    _require_staff(request)
    org = request.threat_org
    from .adjustments import effective_ai_adjustment
    from .models import CustomerThreatSettings
    row = CustomerThreatSettings.objects.filter(organization=org).first()
    initial = {'ai_adjustment_mode': row.ai_adjustment_mode if row else '',
               'ai_adjustment_max_points': row.ai_adjustment_max_points if row else None}
    form = AIAdjustmentOverrideForm(request.POST or None, initial=initial)
    if request.method == 'POST' and form.is_valid():
        new = {'ai_adjustment_mode': form.cleaned_data['ai_adjustment_mode'] or '',
               'ai_adjustment_max_points': form.cleaned_data['ai_adjustment_max_points']}
        changes = audit.diff(initial, new)
        if changes:
            if row is None:
                row = CustomerThreatSettings(organization=org, created_by=request.user)
            row.ai_adjustment_mode = new['ai_adjustment_mode']
            row.ai_adjustment_max_points = new['ai_adjustment_max_points']
            row.updated_by = request.user
            row.full_clean()
            row.save()
            audit.record(request.user, 'update', row, 'Customer AI score adjustment override changed',
                         event='threat_ai_adjustment_override_changed', request=request, changes=changes)
            # A change of the AI adjustment mode is a methodology change; the score is recalculated
            # in the background (never while a page renders).
            recalc.request(org, 'AI score adjustment override changed', user=request.user, inline=False)
            messages.success(request, 'AI score adjustment override saved.')
        else:
            messages.info(request, 'Nothing changed.')
        return redirect('threat_exposure:overview_ai_adjustment', org_id=org.pk)
    st = access.module_settings()
    mode, max_points = effective_ai_adjustment(org)
    ctx = {'org': org, 'form': form, 'row': row, 'install_mode': dict(vocab.AI_ADJUSTMENT_MODES).get(
        st.ai_adjustment_mode, st.ai_adjustment_mode), 'install_max': st.ai_adjustment_max_points,
        'effective_mode': dict(vocab.AI_ADJUSTMENT_MODES).get(mode, mode), 'effective_max': max_points,
        'ai_on': access.feature_enabled('ai_assistance_enabled'), 'back_url': workspace_url(org)}
    return render(request, 'threat_exposure/overview/ai_adjustment.html', ctx)
