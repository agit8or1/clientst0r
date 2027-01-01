"""PSA settings (install-wide): ranking weights and the follow-up policy."""
# Moved verbatim from psa/views.py (roadmap 153.70); every name stays importable from psa.views.
from django.contrib.auth.decorators import login_required
from ..feature_flags import require_psa_enabled
from django.shortcuts import render, redirect
from django.http import Http404
from audit.models import AuditLog
from django.contrib import messages
from ..models import ClientPSASettings
from ._common import _client_ip


@login_required
@require_psa_enabled
def psa_global_settings_view(request):
    """
    Global PSA settings page. Replaces the previous per-client settings —
    per-surface flags now live on `core.SystemSetting` and apply to every
    client. Per-client manual opt-outs (rare; used to override the
    auto-detect that already excludes external-PSA clients) are listed
    here too with un-opt-out buttons.

    v3.17.244: tightened to superuser-only. Previously allowed
    `is_staff_user` too, which meant any MSP staff (not just admins)
    could mutate `SystemSetting` feature toggles. Now matches the
    pattern in `core/settings_views.py` where every settings_* view is
    `@user_passes_test(is_superuser)`.
    """
    if not request.user.is_superuser:
        raise Http404()

    from core.models import SystemSetting
    settings = SystemSetting.get_settings()

    # All explicit ClientPSASettings rows that are opt-OUTs (the only useful
    # use of the row in the global model — admin-disabled native PSA for
    # a specific client even though they have no external PSA).
    opt_outs = ClientPSASettings.objects.filter(enabled=False).select_related('organization')

    if request.method == 'POST':
        action = request.POST.get('action') or 'save_globals'

        if action == 'save_followup':
            _save_followup_policy(request)
            return redirect('psa:settings')

        if action == 'save_push_contact':
            _save_push_contact(request)
            return redirect('psa:settings')

        if action in ('save_ranking_weights', 'reset_ranking_weights'):
            _save_ranking_weights(request, reset=action == 'reset_ranking_weights')
            return redirect('psa:settings')

        if action == 'remove_opt_out':
            org_id = request.POST.get('organization_id') or ''
            cps = ClientPSASettings.objects.filter(organization_id=org_id, enabled=False).first()
            if cps is not None:
                cps_pk = cps.pk
                org_repr = str(cps.organization)
                # enabled=True is the auto-detect default. The row is kept,
                # not deleted: it also holds the customer's portal switch.
                cps.enabled = True
                cps.save(update_fields=['enabled', 'updated_at'])
                AuditLog.log(
                    user=request.user, action='update',
                    organization=cps.organization,
                    object_type='psa.ClientPSASettings', object_id=cps_pk,
                    object_repr=f'PSA opt-out removed for {org_repr}',
                    description='Removed PSA opt-out — client returns to auto-detect',
                    ip_address=_client_ip(request), path=request.path,
                )
                messages.success(request, f'Removed opt-out for {org_repr}.')
            return redirect('psa:settings')

        # Default: save the close-out rule + AI behavior knobs
        previous = {
            'psa_closeout_require_time': settings.psa_closeout_require_time,
            'psa_ai_enabled': settings.psa_ai_enabled,
            'psa_ai_voice': settings.psa_ai_voice,
            'psa_ai_min_confidence': str(settings.psa_ai_min_confidence),
            'psa_ai_blocked_subject_keywords': settings.psa_ai_blocked_subject_keywords,
        }
        settings.psa_closeout_require_time = request.POST.get('psa_closeout_require_time') == 'on'

        settings.psa_ai_enabled = request.POST.get('psa_ai_enabled') == 'on'
        settings.psa_ai_voice = (request.POST.get('psa_ai_voice') or '').strip()[:1000]
        try:
            from decimal import Decimal as _D
            v = _D(request.POST.get('psa_ai_min_confidence') or '0.75')
            if v < 0:
                v = _D('0')
            if v > 1:
                v = _D('1')
            settings.psa_ai_min_confidence = v
        except Exception:
            pass
        settings.psa_ai_blocked_subject_keywords = (
            request.POST.get('psa_ai_blocked_subject_keywords') or ''
        ).strip()[:5000]

        settings.updated_by = request.user
        settings.save()

        # Build the current snapshot with the SAME normalisation as `previous`
        # so the diff is like-for-like. `psa_ai_min_confidence` is a Decimal,
        # which (a) never compares equal to the stringified `previous` value —
        # so it always showed as "changed" — and (b) is not JSON-serialisable,
        # which crashed the AuditLog JSONField write with
        # "Object of type Decimal is not JSON serializable" (issue #141).
        # Stringifying both sides fixes the false diff and the crash.
        current = {k: getattr(settings, k) for k in previous}
        current['psa_ai_min_confidence'] = str(settings.psa_ai_min_confidence)
        changed = {k: (previous[k], current[k]) for k in previous if previous[k] != current[k]}
        AuditLog.log(
            user=request.user, action='update',
            object_type='core.SystemSetting',
            object_id=settings.pk, object_repr='Global PSA settings',
            description=f'Updated global PSA settings ({len(changed)} change(s))',
            ip_address=_client_ip(request), path=request.path,
            extra_data={'changed_fields': {k: {'from': v[0], 'to': v[1]} for k, v in changed.items()}},
        )
        messages.success(request, 'PSA global settings saved.')
        return redirect('psa:settings')

    from ..models import FollowUpPolicy, TicketStatus
    return render(request, 'psa/global_settings.html', {
        'settings': settings,
        'followup': FollowUpPolicy.get(),
        'ranking_weights': _ranking_weight_rows(),
        'terminal_statuses': TicketStatus.objects.filter(is_terminal=True),
        'opt_outs': opt_outs,
    })


# 114.9: points for the advisory technician suggestions. (field, label, sign, max)
_RANKING_WEIGHT_FIELDS = [
    ('skill_match', 'Each matching skill', '+', 200),
    ('customer_member', "Member of the ticket's customer", '+', 200),
    ('working_now', 'Working now', '+', 200),
    ('on_leave', 'On leave today', '−', 500),
    ('busy', 'Busy (at the open-ticket limit)', '−', 500),
    ('busy_threshold', 'Open tickets that count as busy', '', 100),
    ('preferred', "Customer's preferred technician", '+', 500),
    ('avoided', 'Customer asked for someone else', '−', 1000),
    ('sla_working', 'SLA urgent: working now (+) or not (−)', '±', 200),
    ('sla_busy', 'SLA urgent and busy', '−', 200),
    ('nearby', 'Travel time: points at the site', '+', 200),
    ('nearby_minutes', 'Travel minutes at which those points reach zero', '', 600),
]


def _ranking_weight_rows():
    from resourcing.models import RankingWeights
    w = RankingWeights.load()
    default = RankingWeights()
    return [{'name': f, 'label': lbl, 'sign': sign, 'max': hi, 'value': getattr(w, f),
             'default': getattr(default, f)} for f, lbl, sign, hi in _RANKING_WEIGHT_FIELDS]


def _save_ranking_weights(request, reset=False):
    """Superuser POST from the global settings page (action=save_ranking_weights)."""
    from resourcing.models import RankingWeights
    w = RankingWeights.load()
    before = w.as_dict()
    if reset:
        for f in RankingWeights.FIELDS:
            setattr(w, f, getattr(RankingWeights(), f))
    else:
        for f, _lbl, _sign, hi in _RANKING_WEIGHT_FIELDS:
            try:
                val = int(request.POST.get(f'rank_{f}', getattr(w, f)))
            except (TypeError, ValueError):
                continue
            setattr(w, f, max(1 if f in ('busy_threshold', 'nearby_minutes') else 0, min(hi, val)))
    w.updated_by = request.user
    w.save()
    after = w.as_dict()
    changed = {k: {'from': before[k], 'to': after[k]} for k in before if before[k] != after[k]}
    AuditLog.log(
        user=request.user, action='update', object_type='resourcing.RankingWeights',
        object_id=w.pk, object_repr='Technician suggestion weights',
        description=f'Updated technician suggestion weights ({len(changed)} change(s))',
        ip_address=_client_ip(request), path=request.path,
        extra_data={'changed_fields': changed})
    messages.success(request, 'Technician suggestion weights saved.')


def _valid_push_contact(value):
    """RFC 8292 `sub`: a mailto: address or an https: URL."""
    from django.core.exceptions import ValidationError
    from django.core.validators import URLValidator, validate_email
    try:
        if value.startswith('mailto:'):
            validate_email(value[len('mailto:'):])
        else:
            URLValidator(schemes=['https'])(value)
    except ValidationError:
        return False
    return len(value) <= 255


def _save_push_contact(request):
    """Superuser POST from the global settings page (action=save_push_contact, 59.26)."""
    from core.models import SystemSetting
    value = (request.POST.get('webpush_vapid_subject') or '').strip()
    if value and not _valid_push_contact(value):
        messages.error(request, 'The push contact must be a mailto: address or an https:// address. Nothing was saved.')
        return
    settings = SystemSetting.get_settings()
    before = settings.webpush_vapid_subject
    if before == value:
        messages.info(request, 'Nothing changed.')
        return
    settings.webpush_vapid_subject = value
    settings.updated_by = request.user
    settings.save(update_fields=['webpush_vapid_subject', 'updated_by', 'updated_at'])
    AuditLog.log(
        user=request.user, action='update', object_type='core.SystemSetting',
        object_id=settings.pk, object_repr='Browser push contact',
        description='Updated the browser push contact',
        ip_address=_client_ip(request), path=request.path,
        extra_data={'changed_fields': {'webpush_vapid_subject': {'from': before, 'to': value}}})
    messages.success(request, 'Push contact saved.')


_FOLLOWUP_INT_FIELDS = {'first_after_days': (1, 90), 'second_after_days': (0, 90),
                        'close_after_days': (0, 365)}


def _save_followup_policy(request):
    """Superuser POST from the global settings page (action=save_followup)."""
    from ..models import FollowUpPolicy, TicketStatus
    policy = FollowUpPolicy.get()
    before = {f: getattr(policy, f) for f in (
        'enabled', 'business_days', 'first_after_days', 'second_after_days',
        'close_after_days', 'closing_status_id')}
    policy.enabled = request.POST.get('followup_enabled') == 'on'
    policy.business_days = request.POST.get('followup_business_days') == 'on'
    for name, (lo, hi) in _FOLLOWUP_INT_FIELDS.items():
        try:
            val = int(request.POST.get(f'followup_{name}', getattr(policy, name)))
        except (TypeError, ValueError):
            continue
        setattr(policy, name, max(lo, min(hi, val)))
    policy.followup_message = (request.POST.get('followup_message') or '').strip()[:5000] \
        or FollowUpPolicy.DEFAULT_FOLLOWUP
    policy.closure_message = (request.POST.get('closure_message') or '').strip()[:5000] \
        or FollowUpPolicy.DEFAULT_CLOSURE
    status = TicketStatus.objects.filter(
        pk=request.POST.get('followup_closing_status') or 0, is_terminal=True).first()
    policy.closing_status = status
    policy.save()
    after = {f: getattr(policy, f) for f in before}
    changed = {k: {'from': before[k], 'to': after[k]} for k in before if before[k] != after[k]}
    AuditLog.log(
        user=request.user, action='update', object_type='psa.FollowUpPolicy',
        object_id=policy.pk, object_repr='Customer follow-up policy',
        description=f'Updated customer follow-up settings ({len(changed)} change(s))',
        ip_address=_client_ip(request), path=request.path,
        extra_data={'changed_fields': changed})
    messages.success(request, 'Customer follow-up settings saved.')
