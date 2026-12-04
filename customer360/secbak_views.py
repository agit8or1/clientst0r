"""Pages that change Security (116.17) and Backup & DR (116.18) records.

Reading happens in the customer page sections (?tab=security, ?tab=backup).
Every view answers 404 to customer users, for customers outside the user's
reach and to users without the section's read flags
(customer360.secbak_access), 403 without the edit flag, and writes an
AuditLog entry for every change.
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

from . import secbak_access as sa
from . import security_observed
from .models import (BackupPlan, DisasterRecoveryPlan, RecoveryObjective, RestoreTestDetail, SecurityControl,
                     SecurityException)
from .models.security import AREA_HELP, AREA_LABELS
from .secbak_forms import (BackupPlanForm, ComplianceVerificationForm, DisasterRecoveryPlanForm,
                           RecoveryObjectiveForm, RestoreTestForm, SecurityAssessmentForm, SecurityControlForm,
                           SecurityExceptionForm)


def _tab(org, tab):
    return reverse('accounts:organization_detail', args=[org.pk]) + f'?tab={tab}'


def _fieldsets(form, groups):
    return [(legend, [form[n] for n in names if n in form.fields]) for legend, names in groups]


def _render(request, org, form, title, groups, tab, intro='', **extra):
    return render(request, 'customer360/secbak_form.html', {
        'organization': org, 'form': form, 'title': title, 'intro': intro,
        'fieldsets': _fieldsets(form, groups), 'cancel_url': _tab(org, tab),
        'section_label': 'Security' if tab == 'security' else 'Backup & DR', **extra,
    })


def _snapshot(obj, fields):
    out = {}
    for f in fields:
        v = getattr(obj, f, None)
        out[f] = None if v is None else str(v)
    return out


def _diff(before, after):
    changed = sorted(k for k in after if after[k] != before.get(k))
    return {'changed': changed, 'before': {k: before.get(k) for k in changed},
            'after': {k: after[k] for k in changed}}


def _area_or_404(area):
    if area not in AREA_LABELS:
        raise Http404('No such control area.')
    return area


# -- 116.17 security ---------------------------------------------------------------------

CONTROL_FIELDS = ('requirement', 'required_level', 'requirement_source', 'policy_text', 'configured_state',
                  'configured_source', 'configured_detail', 'notes')
CONFIG_FIELDS = ('configured_state', 'configured_source', 'configured_detail')
VERIFY_FIELDS = ('verification_result', 'verification_evidence', 'evidence_document_id', 'verification_valid_days',
                 'verified_at', 'verified_by_id')


def _control(org, area):
    return (SecurityControl.objects.filter(organization=org, area=area).first()
            or SecurityControl(organization=org, area=area))


@login_required
def control_edit(request, org_id, area):
    org = sa.security_org_or_404(request, org_id)
    _area_or_404(area)
    sa.require_security_edit(request, org)
    control = _control(org, area)
    is_new = control.pk is None
    before = _snapshot(control, CONTROL_FIELDS)
    form = SecurityControlForm(request.POST or None, instance=control, organization=org)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            control = form.save(commit=False)
            if any(before[f] != _snapshot(control, CONFIG_FIELDS)[f] for f in CONFIG_FIELDS):
                control.configured_at = timezone.now()
                control.configured_by = request.user
            if is_new:
                control.created_by = request.user
            control.updated_by = request.user
            control.save()
            sa.audit(request, 'create' if is_new else 'update', org, 'security_control', control,
                     f'Security control {"recorded" if is_new else "updated"}: {control.area_label}',
                     area=area, **_diff(before, _snapshot(control, CONTROL_FIELDS)))
        messages.success(request, f'{control.area_label} saved.')
        return redirect(_tab(org, 'security'))
    return _render(request, org, form, f'{AREA_LABELS[area]}: policy and configuration',
                   [('Required policy', ['requirement', 'required_level', 'requirement_source', 'policy_text']),
                    ('Documented / configured state', ['configured_state', 'configured_source',
                                                       'configured_detail']),
                    ('Notes', ['notes'])], 'security', intro=AREA_HELP[area],
                   note='Verified compliance is recorded separately, with evidence. Observed state comes '
                        'only from integration data and cannot be typed in.')


@login_required
def control_verify(request, org_id, area):
    org = sa.security_org_or_404(request, org_id)
    _area_or_404(area)
    sa.require_security_edit(request, org)
    control = _control(org, area)
    is_new = control.pk is None
    before = _snapshot(control, VERIFY_FIELDS)
    form = ComplianceVerificationForm(request.POST or None, instance=control, organization=org)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            control = form.save(commit=False)
            if control.verification_result == SecurityControl.VER_UNVERIFIED:
                control.verified_at = None
                control.verified_by = None
            else:
                control.verified_at = timezone.now()
                control.verified_by = request.user
            if is_new:
                control.created_by = request.user
            control.updated_by = request.user
            control.save()
            sa.audit(request, 'update', org, 'security_control', control,
                     f'Security control compliance {control.get_verification_result_display().lower()}: '
                     f'{control.area_label}', area=area, **_diff(before, _snapshot(control, VERIFY_FIELDS)))
        messages.success(request, f'{control.area_label}: {control.get_verification_result_display()}.')
        return redirect(_tab(org, 'security'))
    observations = security_observed.observations_for(org).get(area, [])
    return _render(request, org, form, f'{AREA_LABELS[area]}: verify compliance',
                   [('Verified compliance', ['verification_result', 'verification_evidence', 'evidence_document',
                                             'verification_valid_days'])], 'security', intro=AREA_HELP[area],
                   note='Recording a result stamps you and the current time as the verifier. Choose '
                        '"Not verified" to withdraw a verification.',
                   control=control if not is_new else None, observations=observations, show_observed=True)


@login_required
def exception_create(request, org_id):
    org = sa.security_org_or_404(request, org_id)
    sa.require_security_edit(request, org)
    initial = {'approved_on': timezone.localdate()}
    if request.GET.get('area') in AREA_LABELS:
        initial['area'] = request.GET['area']
    form = SecurityExceptionForm(request.POST or None, organization=org, initial=initial)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            exc = form.save(commit=False)
            exc.organization = org
            exc.created_by = request.user
            exc.save()
            sa.audit(request, 'create', org, 'security_exception', exc,
                     f'Security exception approved: {exc.title} ({exc.area_label}) until {exc.expires_on}',
                     area=exc.area, expires_on=str(exc.expires_on), approver=exc.approver)
        messages.success(request, 'Exception recorded.')
        return redirect(_tab(org, 'security'))
    return _render(request, org, form, 'Record an approved security exception',
                   [('Exception', ['area', 'title', 'reason', 'scope', 'compensating_controls']),
                    ('Approval', ['approver_contact', 'approver_name', 'approved_on', 'expires_on'])], 'security',
                   intro='An exception never makes a control compliant; it records an approved deviation '
                         'until it expires.')


@login_required
@require_POST
def exception_revoke(request, org_id, pk):
    org = sa.security_org_or_404(request, org_id)
    exc = get_object_or_404(SecurityException, pk=pk, organization=org)
    sa.require_security_edit(request, org)
    if exc.revoked_at is None:
        exc.revoked_at = timezone.now()
        exc.revoked_by = request.user
        exc.revoke_reason = (request.POST.get('reason') or '').strip()[:255]
        exc.save(update_fields=['revoked_at', 'revoked_by', 'revoke_reason', 'updated_at'])
        sa.audit(request, 'update', org, 'security_exception', exc, f'Security exception revoked: {exc.title}',
                 area=exc.area, reason=exc.revoke_reason)
        messages.success(request, 'Exception revoked.')
    return redirect(_tab(org, 'security'))


@login_required
def assessment_create(request, org_id):
    org = sa.security_org_or_404(request, org_id)
    sa.require_security_edit(request, org)
    form = SecurityAssessmentForm(request.POST or None, organization=org,
                                  initial={'assessed_on': timezone.localdate()})
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            a = form.save(commit=False)
            a.organization = org
            a.created_by = request.user
            a.save()
            sa.audit(request, 'create', org, 'security_assessment', a,
                     f'Security assessment recorded: {a}', assessor=a.assessor)
        messages.success(request, 'Assessment recorded.')
        return redirect(_tab(org, 'security'))
    return _render(request, org, form, 'Record a security assessment',
                   [('Assessment', ['assessed_on', 'kind', 'assessor', 'result', 'summary', 'document',
                                    'next_due'])], 'security',
                   intro='Assessments are kept as history; they are not edited or deleted afterwards.')


# -- 116.18 backup and DR -------------------------------------------------------------------

PLAN_FIELDS = ('name', 'vendor_account_id', 'backup_connection_id', 'provider_name', 'schedule',
               'expected_frequency_hours', 'retention', 'offsite', 'immutable', 'encrypted', 'replication',
               'is_active')
DR_FIELDS = ('name', 'dr_location', 'dr_site_id', 'procedure_document_id', 'bcp_document_id', 'is_active')

PLAN_GROUPS = [
    ('Provider', ['name', 'vendor_account', 'backup_connection', 'provider_name']),
    ('What and when', ['protected_assets', 'schedule', 'expected_frequency_hours', 'retention']),
    ('Protection', ['offsite', 'offsite_location', 'immutable', 'encrypted', 'replication', 'replication_target']),
    ('Notes', ['notes', 'is_active']),
]
DR_GROUPS = [
    ('Plan', ['name', 'dr_location', 'dr_site', 'activation_criteria']),
    ('Documents and people', ['procedure_document', 'bcp_document', 'emergency_contacts']),
    ('Notes', ['notes', 'is_active']),
]


def _m2m_ids(obj, name):
    return sorted(getattr(obj, name).values_list('pk', flat=True)) if obj.pk else []


def _before(instance, fields, m2m):
    """Snapshot taken before the form is bound: ModelForm validation writes
    the submitted values onto the instance."""
    before = _snapshot(instance, fields)
    before[m2m] = str(_m2m_ids(instance, m2m))
    return before


def _save_with_audit(request, org, form, obj_type, fields, m2m, label, before):
    is_new = form.instance.pk is None
    with transaction.atomic():
        obj = form.save(commit=False)
        obj.organization = org
        if is_new:
            obj.created_by = request.user
        obj.updated_by = request.user
        obj.save()
        form.save_m2m()
        after = _snapshot(obj, fields)
        after[m2m] = str(_m2m_ids(obj, m2m))
        sa.audit(request, 'create' if is_new else 'update', org, obj_type, obj,
                 f'{label} {"added" if is_new else "updated"}: {obj}', **_diff(before, after))
    return obj


@login_required
def plan_edit(request, org_id, pk=None):
    org = sa.backup_org_or_404(request, org_id)
    plan = get_object_or_404(BackupPlan, pk=pk, organization=org) if pk else BackupPlan(organization=org)
    sa.require_backup_edit(request, org)
    before = _before(plan, PLAN_FIELDS, 'protected_assets')
    form = BackupPlanForm(request.POST or None, instance=plan, organization=org)
    if request.method == 'POST' and form.is_valid():
        plan = _save_with_audit(request, org, form, 'backup_plan', PLAN_FIELDS, 'protected_assets', 'Backup plan',
                                before)
        messages.success(request, f'Backup plan "{plan}" saved.')
        return redirect(_tab(org, 'backup'))
    return _render(request, org, form, 'Edit backup plan' if pk else 'Add backup plan', PLAN_GROUPS, 'backup',
                   intro='Backup health comes from backup monitoring when a source reports these systems; '
                         'the plan documents what the backup should be.')


@login_required
def dr_plan_edit(request, org_id, pk=None):
    org = sa.backup_org_or_404(request, org_id)
    plan = (get_object_or_404(DisasterRecoveryPlan, pk=pk, organization=org) if pk
            else DisasterRecoveryPlan(organization=org))
    sa.require_backup_edit(request, org)
    before = _before(plan, DR_FIELDS, 'emergency_contacts')
    form = DisasterRecoveryPlanForm(request.POST or None, instance=plan, organization=org)
    if request.method == 'POST' and form.is_valid():
        plan = _save_with_audit(request, org, form, 'dr_plan', DR_FIELDS, 'emergency_contacts', 'DR plan',
                                before)
        messages.success(request, f'"{plan}" saved.')
        return redirect(_tab(org, 'backup'))
    return _render(request, org, form, 'Edit DR plan' if pk else 'Add DR plan', DR_GROUPS, 'backup',
                   intro='Add the critical systems with their RTO, RPO and recovery order from the Backup & DR '
                         'section after saving.')


@login_required
def objective_add(request, org_id, plan_pk):
    org = sa.backup_org_or_404(request, org_id)
    plan = get_object_or_404(DisasterRecoveryPlan, pk=plan_pk, organization=org)
    sa.require_backup_edit(request, org)
    form = RecoveryObjectiveForm(request.POST or None, plan=plan)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            obj = form.save(commit=False)
            obj.plan = plan
            obj.save()
            sa.audit(request, 'create', org, 'recovery_objective', obj, f'Recovery objective added: {obj}',
                     plan=plan.pk, rto_minutes=obj.rto_minutes, rpo_minutes=obj.rpo_minutes,
                     recovery_order=obj.recovery_order)
        messages.success(request, f'{obj.asset} added to "{plan}".')
        return redirect(_tab(org, 'backup'))
    return _render(request, org, form, f'Add a critical system to "{plan}"',
                   [('System', ['asset', 'recovery_order', 'rto_minutes', 'rpo_minutes', 'procedure_document',
                                'notes'])], 'backup')


@login_required
@require_POST
def objective_delete(request, org_id, pk):
    org = sa.backup_org_or_404(request, org_id)
    obj = get_object_or_404(RecoveryObjective.objects.select_related('plan', 'asset'), pk=pk, plan__organization=org)
    sa.require_backup_edit(request, org)
    with transaction.atomic():
        sa.audit(request, 'delete', org, 'recovery_objective', obj, f'Recovery objective removed: {obj}',
                 plan=obj.plan_id, asset=obj.asset_id, rto_minutes=obj.rto_minutes, rpo_minutes=obj.rpo_minutes)
        obj.delete()
    messages.success(request, 'System removed from the DR plan.')
    return redirect(_tab(org, 'backup'))


@login_required
def restore_test_add(request, org_id):
    """Record a restore test. It is stored as a backup_monitoring.RestoreTest
    (so backup monitoring's history and overdue alerts see it) plus the
    details only Customer 360 keeps."""
    org = sa.backup_org_or_404(request, org_id)
    sa.require_backup_edit(request, org)
    form = RestoreTestForm(request.POST or None, organization=org, initial={'tested_on': timezone.localdate()})
    if request.method == 'POST' and form.is_valid():
        from backup_monitoring.models import ProtectedSystem, RestoreTest
        data = form.cleaned_data
        asset = data['asset']
        system = (ProtectedSystem.objects.filter(customer=org, asset=asset).order_by('pk').first())
        name = (data['tester_name'] or '').strip() or request.user.get_full_name() or request.user.get_username()
        with transaction.atomic():
            test = RestoreTest.objects.create(
                organization=org, system=system, system_name=asset.name[:255], tested_on=data['tested_on'],
                result=data['result'], verified_by=request.user, verified_by_name=name[:150],
                notes=data['notes'] or '', source='manual')
            RestoreTestDetail.objects.create(restore_test=test, asset=asset, backup_plan=data['backup_plan'],
                                             duration_minutes=data['duration_minutes'],
                                             evidence_document=data['evidence_document'])
            sa.audit(request, 'create', org, 'restore_test', test,
                     f'Restore test recorded: {asset.name} {data["tested_on"]} {data["result"]}',
                     asset=asset.pk, result=data['result'], tested_on=str(data['tested_on']),
                     duration_minutes=data['duration_minutes'], tester=name)
        messages.success(request, 'Restore test recorded.')
        return redirect(_tab(org, 'backup'))
    return _render(request, org, form, 'Record a restore test',
                   [('Test', ['asset', 'backup_plan', 'tested_on', 'result', 'duration_minutes', 'tester_name']),
                    ('Evidence', ['notes', 'evidence_document'])], 'backup',
                   intro='A backup that ran proves nothing about whether it restores. Record each restore you '
                         'actually performed.')
