"""115.13: the Service Intelligence administration page."""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.views.decorators.http import require_GET
from django.shortcuts import redirect, render

from audit.models import AuditLog
from core.ai_gate import ai_features_enabled
from core.client_ip import get_client_ip
from core.models import Organization

from . import branding
from .models import ServiceIntelligenceSettings


def _admin(user):
    return user.is_authenticated and user.is_active and user.is_superuser


def _field(name):
    return ServiceIntelligenceSettings._meta.get_field(name)


def _save(request, si):
    before = si.as_dict()
    ai_on = ai_features_enabled()
    # With the master AI switch off the switches are shown disabled and not
    # posted; keep what was set instead of clearing it.
    if ai_on:
        for name in ServiceIntelligenceSettings.AVAILABLE_AI_SWITCHES:
            setattr(si, name, request.POST.get(name) == 'on')
    for name in ServiceIntelligenceSettings.LIMITS:
        lo, hi = ServiceIntelligenceSettings.LIMIT_RANGES[name]
        try:
            value = int(request.POST.get(name, getattr(si, name)))
        except (TypeError, ValueError):
            continue
        setattr(si, name, max(lo, min(hi, value)))
    si.updated_by = request.user
    si.save()
    wanted = set()
    for raw in request.POST.getlist('excluded_customers'):
        if str(raw).isdigit():
            wanted.add(int(raw))
    si.excluded_customers.set(Organization.objects.filter(pk__in=wanted))
    after = si.as_dict()
    changed = {k: {'from': before[k], 'to': after[k]} for k in before if before[k] != after[k]}
    AuditLog.log(
        user=request.user, action='update', object_type='service_intelligence.ServiceIntelligenceSettings',
        object_id=si.pk, object_repr=f'{branding.NAME} settings',
        description=f'Updated {branding.NAME} settings ({len(changed)} change(s))',
        ip_address=get_client_ip(request), path=request.path,
        extra_data={'changed_fields': changed})
    messages.success(request, f'{branding.NAME} settings saved.')


@login_required
@user_passes_test(_admin)
def settings_view(request):
    si = ServiceIntelligenceSettings.load()
    if request.method == 'POST':
        _save(request, si)
        return redirect('service_intelligence:settings')
    excluded = si.excluded_customer_ids()
    customers = list(Organization.objects.order_by('name').values('pk', 'name'))
    return render(request, 'service_intelligence/settings.html', {
        'si': si,
        'si_name': branding.NAME, 'si_tagline': branding.TAGLINE, 'si_icon': branding.ICON,
        'capabilities': branding.CAPABILITIES,
        'ai_on': ai_features_enabled(),
        'switches': [{'name': n, 'label': _SWITCH_LABELS[n], 'help': _field(n).help_text, 'value': getattr(si, n),
                      'available': n in ServiceIntelligenceSettings.AVAILABLE_AI_SWITCHES}
                     for n in ServiceIntelligenceSettings.AI_SWITCHES],
        'limits': [{'name': n, 'label': _LIMIT_LABELS[n], 'help': _field(n).help_text, 'value': getattr(si, n),
                    'min': ServiceIntelligenceSettings.LIMIT_RANGES[n][0],
                    'max': ServiceIntelligenceSettings.LIMIT_RANGES[n][1]}
                   for n in ServiceIntelligenceSettings.LIMITS],
        'customers': [dict(c, excluded=c['pk'] in excluded) for c in customers],
    })


_SWITCH_LABELS = {
    'response_analysis': 'Response analysis',
    'quality_scoring': 'Quality scoring',
    'response_rewriting': 'Response rewriting',
    'troubleshooting_suggestions': 'Troubleshooting suggestions',
    'automatic_internal_notes': 'Automatic internal notes',
    'checklist_generation': 'Checklist generation',
    'process_flow_generation': 'Process flow generation',
    'onsite_preparation_ai': 'Onsite preparation',
    'closure_review_ai': 'Closure review',
    'kb_recommendations_ai': 'Knowledge base recommendations',
    'management_reporting_ai': 'Management reporting',
}

_LIMIT_LABELS = {
    'max_ai_requests_per_user_per_hour': 'AI requests per user per hour',
    'max_ai_requests_per_day': 'AI requests per day (installation)',
    'monthly_token_limit': 'Monthly token limit',
    'retention_days': 'Keep AI outputs for (days)',
}


@login_required
@require_GET
def ticket_panel(request, ticket_number):
    """The Service Intelligence panel body for one ticket (115.15), loaded
    when the panel is opened. MSP staff only; the ticket is looked up within
    the user's customer scope, so other customers' tickets are 404."""
    from django.http import Http404
    from django.shortcuts import get_object_or_404
    from psa.views import _scoped_ticket_qs
    from psa.visibility import is_msp_staff
    from service_intelligence.panel import build_context
    if not is_msp_staff(request.user):
        raise Http404
    ticket = get_object_or_404(_scoped_ticket_qs(request), ticket_number=ticket_number)
    page = {'is_msp_staff': True,
            'checklist_items': list(ticket.checklist_items.select_related('completed_by', 'depends_on'))}
    response = render(request, 'service_intelligence/_ticket_panel_sections.html',
                      build_context(request, ticket, page))
    response['Cache-Control'] = 'no-store'
    return response


@login_required
@require_GET
def ticket_policies(request, ticket_number):
    """115.19 / 115.20: the "Applies to this ticket" strip — reply rules and
    holds, checklists and process flows, closure requirements and SLA
    targets, each with where it came from. Loaded after the ticket page;
    MSP staff only; the ticket is looked up within the user's scope."""
    from django.http import Http404
    from django.shortcuts import get_object_or_404
    from psa.views import _scoped_ticket_qs
    from psa.visibility import is_msp_staff
    from service_intelligence import ticket_policies
    if not is_msp_staff(request.user):
        raise Http404
    ticket = get_object_or_404(_scoped_ticket_qs(request).select_related('organization', 'priority'),
                               ticket_number=ticket_number)
    response = render(request, 'service_intelligence/_ticket_policies.html',
                      ticket_policies.summary(request, ticket))
    response['Cache-Control'] = 'no-store'
    return response
