"""116.42 Suggested security checklist pages.

* MSP baseline (install-wide): readable by MSP staff, changeable by superusers
  and holders of ``org_manage_settings``; anyone else gets 404 (not staff) or
  403 (no permission). Every change and every reset to the shipped default is
  written to the AuditLog.
* "Apply suggestions" on a customer's Security tab follows the Security tab's
  rule (customer360.secbak_access): 404 outside the user's reach or without
  the read flags, 403 without ``assets_edit``. Audited.
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from . import secbak_access as sa
from . import security_baseline as sb
from .models import SecurityBaselineSuggestion
from .models.security import AREA_HELP, AREA_LABELS
from .secbak_forms import SecurityBaselineForm

FIELDS = ('suggested', 'level', 'guidance')


def _staff_or_404(request):
    if not sb.is_staff(request.user):
        raise Http404


def _require_baseline_edit(request):
    _staff_or_404(request)
    if not sb.can_edit_baseline(request.user):
        raise PermissionDenied('Your role may not change the suggested security checklist.')


def _area_or_404(area):
    if area not in AREA_LABELS:
        raise Http404('No such control area.')
    return area


def _audit(request, action, obj_id, area, description, **extra):
    from audit.models import AuditLog
    from core.client_ip import get_client_ip
    AuditLog.log(user=request.user, action=action, organization=None, object_type='security_baseline',
                 object_id=obj_id, object_repr=AREA_LABELS.get(area, area)[:255], description=description,
                 ip_address=get_client_ip(request) or None,
                 user_agent=(request.META.get('HTTP_USER_AGENT') or '')[:500], path=request.path[:500],
                 extra_data={'event': f'customer360_security_baseline_{action}', 'area': area, **extra})


def _values(s):
    return {'suggested': s.suggested, 'level': s.level, 'guidance': s.guidance}


@login_required
@require_GET
def baseline_list(request):
    _staff_or_404(request)
    baseline = sb.effective_baseline()
    return render(request, 'customer360/security_baseline.html', {
        'baseline': baseline,
        'suggested_count': sum(1 for s in baseline if s.suggested),
        'can_edit': sb.can_edit_baseline(request.user),
    })


@login_required
def baseline_edit(request, area):
    _require_baseline_edit(request)
    _area_or_404(area)
    current = next(s for s in sb.effective_baseline() if s.area == area)
    row = current.row or SecurityBaselineSuggestion(area=area, suggested=current.suggested, level=current.level,
                                                    guidance=current.guidance)
    is_new = row.pk is None
    before = _values(current)
    form = SecurityBaselineForm(request.POST or None, instance=row)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            row = form.save(commit=False)
            row.updated_by = request.user
            row.save()
            after = _values(row)
            changed = sorted(k for k in after if after[k] != before[k])
            _audit(request, 'create' if is_new else 'update', row.pk, area,
                   f'Suggested security checklist {"added" if is_new else "changed"}: {row.area_label}',
                   changed=changed, before={k: before[k] for k in changed}, after={k: after[k] for k in changed})
        messages.success(request, f'{row.area_label}: suggestion saved.')
        return redirect('customer360:security_baseline')
    cancel = reverse('customer360:security_baseline')
    return render(request, 'customer360/security_baseline_form.html', {
        'form': form, 'title': f'{AREA_LABELS[area]}: suggestion', 'intro': AREA_HELP[area], 'cancel_url': cancel,
        'suggestion': current,
    })


@login_required
@require_POST
def baseline_reset(request, area):
    _require_baseline_edit(request)
    _area_or_404(area)
    row = SecurityBaselineSuggestion.objects.filter(area=area).first()
    if row is not None:
        before = _values(row)
        with transaction.atomic():
            pk = row.pk
            row.delete()
            _audit(request, 'delete', pk, area,
                   f'Suggested security checklist reset to the shipped default: {AREA_LABELS[area]}',
                   before=before, after=dict(zip(FIELDS, sb.default_for(area))))
        messages.success(request, f'{AREA_LABELS[area]}: back to the shipped default.')
    return redirect('customer360:security_baseline')


@login_required
@require_POST
def checklist_apply(request, org_id):
    org = sa.security_org_or_404(request, org_id)
    sa.require_security_edit(request, org)
    result = sb.apply_suggestions(org, request.user)
    n = len(result['created']) + len(result['updated'])
    sa.audit(request, 'update', org, 'security_checklist', org,
             f'Suggested security checklist applied: {n} requirement{"s" if n != 1 else ""} recorded as MSP '
             f'standard', **result)
    if n:
        messages.success(request, f'{n} suggested requirement{"s" if n != 1 else ""} recorded as MSP standard. '
                                  'Requirements already set were left alone; nothing was marked configured or '
                                  'verified.')
    else:
        messages.info(request, 'Every suggested control already has a requirement; nothing was changed.')
    if result['refused']:
        messages.warning(request, f'{len(result["refused"])} suggestion(s) were not applied: this customer\'s '
                                  'change rules protect its security records from your role.')
    return redirect(reverse('accounts:organization_detail', args=[org.pk]) + '?tab=security')
