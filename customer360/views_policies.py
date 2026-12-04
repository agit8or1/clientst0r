"""Support policy pages (116.10), checklist rules (116.12) and the ticket
acknowledgment / new-ticket notice (116.11).

Customer pages follow customer360.access: customer users and customers
outside the user's reach get 404, changes need ``assets_edit`` at the
customer (403 otherwise). Ticket endpoints are MSP staff only (404 for
customer users) and look the ticket up within the user's ticket scope.
Every change writes an AuditLog entry.
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from . import access, policies
from .forms_policies import PolicyChecklistRuleForm, SupportPolicyForm
from .models import PolicyChecklistRule, SupportPolicy


def _detail_url(org):
    return reverse('customer360:policy_detail', args=[org.pk])


@login_required
@require_GET
def policy_detail(request, org_id):
    org = access.get_org_or_404(request, org_id)
    current = policies.current_policy(org)
    shown = current
    raw = (request.GET.get('version') or '').strip()
    if raw:
        if not raw.isdigit() or len(raw) > 6:
            raise Http404('No such version.')
        shown = get_object_or_404(SupportPolicy.objects.select_related('created_by'), organization=org,
                                  version=int(raw))
    can_edit = access.can_edit(request, org, policies.EDIT_PERM)
    ctx = policies.section_context(request, org)
    ctx.update({
        'organization': org,
        'shown': shown,
        'current': current,
        'history': policies.history(org),
        'rule_form': PolicyChecklistRuleForm(organization=org) if can_edit else None,
        'can_edit': can_edit,
    })
    return render(request, 'customer360/policy_detail.html', ctx)


@login_required
def policy_edit(request, org_id):
    org = access.get_org_or_404(request, org_id)
    access.require_edit(request, org, policies.EDIT_PERM)
    current = policies.current_policy(org)
    instance = current or SupportPolicy(organization=org)
    if request.method == 'POST':
        form = SupportPolicyForm(request.POST, instance=instance, organization=org)
        if form.is_valid():
            data = {f: form.cleaned_data.get(f) for f in SupportPolicy.POLICY_FIELDS}
            # ModelForm validation wrote the posted values onto `instance`;
            # the saved row is always a new version, built from `data`.
            policy, changed = policies.save_version(org, data, request.user,
                                                    change_note=form.cleaned_data.get('change_note'),
                                                    request=request)
            if changed:
                messages.success(request, f'Support policy saved as version {policy.version}.')
            else:
                messages.info(request, 'Nothing changed; no new version was saved.')
            return redirect(_detail_url(org))
    else:
        form = SupportPolicyForm(instance=instance, organization=org)
    return render(request, 'customer360/policy_form.html', {
        'organization': org, 'form': form, 'current': current,
    })


@login_required
@require_POST
def rule_add(request, org_id):
    org = access.get_org_or_404(request, org_id)
    access.require_edit(request, org, policies.EDIT_PERM)
    form = PolicyChecklistRuleForm(request.POST, organization=org)
    if not form.is_valid():
        errors = '; '.join(str(e) for errs in form.errors.values() for e in errs)
        messages.error(request, f'The checklist rule was not added: {errors}')
        return redirect(_detail_url(org))
    template = form.cleaned_data['template']
    rule = PolicyChecklistRule.objects.create(
        organization=org, ticket_type=form.cleaned_data.get('ticket_type'), queue=form.cleaned_data.get('queue'),
        template=template, template_family=template.family, template_name=template.name[:200],
        created_by=request.user)
    policies._audit(request.user, 'create', org, 'support_policy_rule', rule,
                    f'Policy checklist rule added: {rule}.', request=request, template=template.pk,
                    ticket_type=rule.ticket_type_id, queue=rule.queue_id)
    messages.success(request, 'Checklist rule added. It applies to new tickets from now on.')
    return redirect(_detail_url(org))


@login_required
@require_POST
def rule_delete(request, org_id, pk):
    org = access.get_org_or_404(request, org_id)
    access.require_edit(request, org, policies.EDIT_PERM)
    rule = get_object_or_404(PolicyChecklistRule, pk=pk, organization=org)
    label = str(rule)
    policies._audit(request.user, 'delete', org, 'support_policy_rule', rule,
                    f'Policy checklist rule removed: {label}.', request=request,
                    template_family=str(rule.template_family))
    rule.delete()
    messages.success(request, 'Checklist rule removed. Checklists already on tickets are unchanged.')
    return redirect(_detail_url(org))


# -- 116.11 tickets -------------------------------------------------------------------

def _staff_ticket_or_404(request, ticket_number):
    from psa.views import _scoped_ticket_qs
    if not access.is_staff(request.user):
        raise Http404('No such ticket.')
    return get_object_or_404(_scoped_ticket_qs(request), ticket_number=ticket_number)


@login_required
@require_POST
def policy_ack(request, ticket_number):
    """Record that the technician read the ticket's critical instructions."""
    ticket = _staff_ticket_or_404(request, ticket_number)
    ack = policies.acknowledge(ticket, request.user, request=request)
    if ack is None:
        messages.info(request, 'There are no critical instructions to acknowledge.')
    else:
        messages.success(request, 'Critical instructions acknowledged.')
    fallback = reverse('psa:ticket_detail', args=[ticket.ticket_number])
    target = request.POST.get('next') or ''
    if not (target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()},
                                                       require_https=request.is_secure())):
        target = fallback
    return redirect(target)


@login_required
@require_GET
def new_ticket_notice(request):
    """The new-ticket form's policy notice for the picked customer (HTML
    fragment). Staff only; customers the user may not file for are 404."""
    from psa.feature_flags import clients_eligible_for_native_psa
    if not access.is_staff(request.user):
        raise Http404
    raw = (request.GET.get('client') or '').strip()
    if not raw.isdigit() or len(raw) > 12:
        raise Http404
    org = clients_eligible_for_native_psa(request.user).filter(pk=int(raw)).first()
    if org is None or not access.can_view(request, org):
        raise Http404
    response = render(request, 'customer360/_policy_new_ticket_notice.html',
                      {'c360_new_ticket_notice': policies.org_notice(org)})
    response['Cache-Control'] = 'no-store'
    return response
