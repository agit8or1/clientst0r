"""Threat & Exposure Assessment pages of the foundation (118.2): the
install-wide settings page and the industry templates. Customer pages come
with 118.16. Every view goes through threat_exposure.access; every change is
audited with its before and after values."""
from __future__ import annotations

from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render

from . import access, audit, vocab
from .forms import OverrideRuleFormSet, SettingsForm, TemplateForm, WeightsForm
from .models import CriticalOverrideRule, IndustryTemplate, ScoringConfig, ThreatExposureSettings

SCORING_PERM = 'threat_manage_scoring'
TEMPLATES_PERM = 'threat_manage_templates'


def _settings_snapshot(obj):
    return {f: getattr(obj, f) for f in SettingsForm.Meta.fields}


def _page(request, settings_form=None, weights_form=None, overrides=None):
    st = ThreatExposureSettings.get()
    cfg = ScoringConfig.get()
    if settings_form is None:
        settings_form = SettingsForm(instance=st, prefix='s')
    if weights_form is None:
        weights_form = WeightsForm(weights=cfg.category_weights, bands=cfg.band_thresholds, prefix='w')
    if overrides is None:
        overrides = OverrideRuleFormSet(queryset=CriticalOverrideRule.objects.all(), prefix='o')
    return render(request, 'threat_exposure/settings.html', {
        'settings_form': settings_form, 'weights_form': weights_form, 'overrides': overrides, 'config': cfg,
        'ai_available': access.ai_available(),
        'can_manage_templates': access.can_manage_install(request.user, TEMPLATES_PERM),
        'weight_total': sum(int(v) for v in (cfg.category_weights or {}).values()),
    })


@access.require_install_perm(SCORING_PERM)
def settings_view(request):
    """Settings → Modules → Threat & Exposure."""
    if request.method != 'POST':
        return _page(request)
    section = request.POST.get('section')
    if section == 'settings':
        st = ThreatExposureSettings.get()
        before = _settings_snapshot(st)
        form = SettingsForm(request.POST, instance=st, prefix='s')
        if not form.is_valid():
            return _page(request, settings_form=form)
        with transaction.atomic():
            obj = form.save(commit=False)
            obj.updated_by = request.user
            obj.save()
            changes = audit.diff(before, _settings_snapshot(obj))
            if changes:
                audit.record(request.user, 'update', obj, 'Threat & Exposure settings changed',
                             event='threat_settings_changed', request=request, changes=changes)
        messages.success(request, 'Settings saved.' if changes else 'Nothing changed.')
        return redirect('threat_exposure:settings')
    if section == 'weights':
        form = WeightsForm(request.POST, prefix='w')
        if not form.is_valid():
            return _page(request, weights_form=form)
        with transaction.atomic():
            cfg = ScoringConfig.objects.select_for_update().filter(pk=1).first() or ScoringConfig.get()
            before = {'category_weights': dict(cfg.category_weights or {}),
                      'band_thresholds': dict(cfg.band_thresholds or {})}
            after = {'category_weights': form.cleaned_data['weights'],
                     'band_thresholds': form.cleaned_data['bands']}
            changes = audit.diff(before, after)
            if changes:
                cfg.category_weights = after['category_weights']
                cfg.band_thresholds = after['band_thresholds']
                cfg.revision = (cfg.revision or 0) + 1
                cfg.updated_by = request.user
                cfg.save()
                audit.record(request.user, 'update', cfg, f'Scoring weights and bands changed (revision '
                             f'{cfg.revision})', event='threat_weights_changed', request=request,
                             changes=changes, extra={'revision': cfg.revision})
        messages.success(request, 'Weights saved. Scores are recalculated in the background.' if changes
                         else 'Nothing changed.')
        return redirect('threat_exposure:settings')
    if section == 'overrides':
        formset = OverrideRuleFormSet(request.POST, queryset=CriticalOverrideRule.objects.all(), prefix='o')
        if not formset.is_valid():
            return _page(request, overrides=formset)
        changed = []
        with transaction.atomic():
            for form in formset.forms:
                if not form.has_changed():
                    continue
                rule = CriticalOverrideRule.objects.select_for_update().get(pk=form.instance.pk)
                before = {'floor': rule.floor, 'enabled': rule.enabled}
                obj = form.save(commit=False)
                obj.updated_by = request.user
                obj.save()
                changes = audit.diff(before, {'floor': obj.floor, 'enabled': obj.enabled})
                if changes:
                    changed.append(obj)
                    audit.record(request.user, 'update', obj, f'Critical override "{obj.condition}" changed',
                                 event='threat_override_changed', request=request, changes=changes)
            if changed:
                cfg = ScoringConfig.objects.select_for_update().filter(pk=1).first() or ScoringConfig.get()
                cfg.revision = (cfg.revision or 0) + 1
                cfg.updated_by = request.user
                cfg.save()
        messages.success(request, f'{len(changed)} override rule(s) saved.' if changed else 'Nothing changed.')
        return redirect('threat_exposure:settings')
    messages.error(request, 'Unknown settings section.')
    return redirect('threat_exposure:settings')


@access.require_install_perm(TEMPLATES_PERM)
def template_list(request):
    templates = list(IndustryTemplate.objects.all())
    cfg = ScoringConfig.get()
    return render(request, 'threat_exposure/template_list.html', {
        'templates': templates, 'config': cfg, 'category_labels': vocab.CATEGORY_LABELS,
    })


def _template_snapshot(t):
    return {'name': t.name, 'description': t.description, 'review_interval_days': t.review_interval_days,
            'regulatory_notes': t.regulatory_notes, 'is_active': t.is_active,
            'category_weights': dict(t.category_weights or {}), 'band_thresholds': dict(t.band_thresholds or {})}


@access.require_install_perm(TEMPLATES_PERM)
def template_edit(request, pk):
    template = get_object_or_404(IndustryTemplate, pk=pk)
    if request.method == 'POST':
        form = TemplateForm(request.POST, instance=template, prefix='t')
        weights = WeightsForm(request.POST, prefix='w', required=False)
        if form.is_valid() and weights.is_valid():
            with transaction.atomic():
                before = _template_snapshot(IndustryTemplate.objects.select_for_update().get(pk=pk))
                obj = form.save(commit=False)
                obj.category_weights = weights.cleaned_data['weights']
                obj.band_thresholds = weights.cleaned_data['bands']
                obj.updated_by = request.user
                obj.full_clean()
                obj.save()
                changes = audit.diff(before, _template_snapshot(obj))
                if changes:
                    audit.record(request.user, 'update', obj, f'Industry template "{obj.name}" changed',
                                 event='threat_template_changed', request=request, changes=changes)
            messages.success(request, 'Template saved.' if changes else 'Nothing changed.')
            return redirect('threat_exposure:template_list')
    else:
        form = TemplateForm(instance=template, prefix='t')
        weights = WeightsForm(weights=template.category_weights, bands=template.band_thresholds, prefix='w',
                              required=False)
    return render(request, 'threat_exposure/template_edit.html', {
        'template_obj': template, 'form': form, 'weights_form': weights,
        'control_overrides': sorted((template.control_overrides or {}).items()),
    })
