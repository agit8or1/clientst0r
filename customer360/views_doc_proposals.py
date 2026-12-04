"""116.24 documentation update proposals: propose from a ticket, read,
review, withdraw, and the customer's list.

MSP staff only: customer users, customers outside the user's Customer 360
reach and tickets outside the user's ticket scope all answer 404. Reviewing
needs the target record's own edit permission (403 otherwise); see
customer360.doc_proposals.
"""
from __future__ import annotations

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from . import access, doc_proposals
from .models import DocumentationProposal

LIST_LIMIT = 200


class ProposalForm(forms.Form):
    target = forms.ChoiceField(label='Record to update')
    summary = forms.CharField(label='What should change', max_length=200)
    proposed_change = forms.CharField(label='Proposed update', max_length=10000,
                                      widget=forms.Textarea(attrs={'rows': 6}))
    reason = forms.CharField(label='Why (from the ticket)', max_length=4000, required=False,
                             widget=forms.Textarea(attrs={'rows': 3}))

    def __init__(self, *args, targets=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['target'].choices = list(targets)
        for f in self.fields.values():
            f.widget.attrs.setdefault('class', 'form-select' if isinstance(f, forms.ChoiceField) else 'form-control')


def _staff_ticket_or_404(request, ticket_number):
    from psa.views import _scoped_ticket_qs
    if not access.is_staff(request.user):
        raise Http404('No such ticket.')
    ticket = get_object_or_404(_scoped_ticket_qs(request).select_related('organization'),
                               ticket_number=ticket_number)
    if not access.can_view(request, ticket.organization):
        raise Http404('No such ticket.')
    return ticket


def _proposal_or_404(request, pk):
    if not access.is_staff(request.user):
        raise Http404('No such proposal.')
    proposal = get_object_or_404(DocumentationProposal.objects.select_related(
        'organization', 'ticket', 'created_by', 'reviewed_by', 'approval'), pk=pk)
    if not access.can_view(request, proposal.organization):
        raise Http404('No such proposal.')
    return proposal


def _detail_url(proposal):
    return reverse('customer360:doc_proposal_detail', args=[proposal.pk])


@login_required
def doc_proposal_create(request, ticket_number):
    ticket = _staff_ticket_or_404(request, ticket_number)
    targets = doc_proposals.targets_for(request, ticket)
    if request.method == 'POST':
        form = ProposalForm(request.POST, targets=targets)
        if form.is_valid():
            data = form.cleaned_data
            try:
                key, pk = doc_proposals.parse_target(data['target'])
                proposal = doc_proposals.create(request, ticket, target_key=key, target_id=pk,
                                                summary=data['summary'], proposed_change=data['proposed_change'],
                                                reason=data['reason'])
            except ValueError as exc:
                form.add_error('target', str(exc))
            else:
                messages.success(request, 'Documentation update proposed. A reviewer approves or rejects it.')
                return redirect(_detail_url(proposal))
    else:
        initial = {'reason': ticket.resolution_summary or ''}
        raw = (request.GET.get('target') or '').strip()
        if raw in dict(targets):
            initial['target'] = raw
        form = ProposalForm(initial=initial, targets=targets)
    return render(request, 'customer360/doc_proposal_form.html', {
        'ticket': ticket, 'organization': ticket.organization, 'form': form,
        'ticket_url': reverse('psa:ticket_detail', args=[ticket.ticket_number]),
    })


@login_required
@require_GET
def doc_proposal_detail(request, pk):
    proposal = _proposal_or_404(request, pk)
    target = doc_proposals.target_of(proposal)
    can_review = (proposal.is_pending and doc_proposals.may_review(request, proposal)
                  and (proposal.created_by_id != request.user.pk or request.user.is_superuser))
    ticket_url = ''
    if proposal.ticket_id:
        from psa.views import _scoped_ticket_qs
        if _scoped_ticket_qs(request).filter(pk=proposal.ticket_id).exists():
            ticket_url = reverse('psa:ticket_detail', args=[proposal.ticket.ticket_number])
    return render(request, 'customer360/doc_proposal_detail.html', {
        'proposal': proposal, 'organization': proposal.organization,
        'target': target, 'target_url': doc_proposals.target_url(proposal, target) if target else '',
        'target_missing': bool(proposal.target_key) and target is None,
        'ticket_url': ticket_url,
        'can_review': can_review,
        'can_withdraw': proposal.is_pending and proposal.created_by_id == request.user.pk,
        'review_perm': doc_proposals.review_perm(proposal),
        'list_url': reverse('customer360:doc_proposal_list', args=[proposal.organization_id]),
    })


@login_required
@require_POST
def doc_proposal_review(request, pk):
    proposal = _proposal_or_404(request, pk)
    decision = request.POST.get('decision')
    if decision not in ('approve', 'reject'):
        messages.error(request, 'Choose approve or reject.')
        return redirect(_detail_url(proposal))
    try:
        doc_proposals.decide(request, proposal, decision == 'approve', request.POST.get('note') or '')
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(_detail_url(proposal))
    messages.success(request, 'Proposal approved. Update the record from its own page.' if decision == 'approve'
                     else 'Proposal rejected.')
    return redirect(_detail_url(proposal))


@login_required
@require_POST
def doc_proposal_withdraw(request, pk):
    proposal = _proposal_or_404(request, pk)
    try:
        doc_proposals.withdraw(request, proposal)
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, 'Proposal withdrawn.')
    return redirect(_detail_url(proposal))


@login_required
@require_GET
def doc_proposal_list(request, org_id):
    org = access.get_org_or_404(request, org_id)
    status = (request.GET.get('status') or 'pending').strip()
    qs = DocumentationProposal.objects.filter(organization=org).select_related('created_by', 'reviewed_by')
    if status in dict(DocumentationProposal.STATUS_CHOICES):
        qs = qs.filter(status=status)
    else:
        status = 'all'
    key = (request.GET.get('target') or '').strip()
    raw_id = (request.GET.get('target_id') or '').strip()
    if key and raw_id.isdigit() and len(raw_id) <= 18:
        qs = qs.filter(target_key=key, target_id=int(raw_id))
    rows = list(qs.order_by('-created_at', '-pk')[:LIST_LIMIT])
    return render(request, 'customer360/doc_proposal_list.html', {
        'organization': org, 'proposals': rows, 'status_filter': status,
        'statuses': DocumentationProposal.STATUS_CHOICES, 'target_filter': key,
    })

