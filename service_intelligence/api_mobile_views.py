"""115.7: ticket checklist endpoints for the mobile API (`/api/mobile/v1/`,
token authentication, registered in api_mobile/urls.py).

  GET  tickets/<id>/checklist/                      steps, subtasks, progress, recommended templates
  POST tickets/<id>/checklist/steps/<item_id>/      {"action": done|fail|skip|na|reopen|approve|evidence|assign,
                                                     "outcome", "reason", "evidence_note", "actual_minutes",
                                                     "customer_acknowledged", "assigned_to"}
  POST tickets/<id>/checklist/subtasks/<sub_id>/    {"done": true|false}
  POST tickets/<id>/checklist/apply/                {"template_id": n}

The ticket is resolved through the same scope as the mobile ticket detail
(customer users see only their visible tickets and get no checklist); every
change goes through the same rules as the web page
(service_intelligence.workflows and workflows_views.perform_step_action):
dependencies, branches, evidence, approvals, subtasks and the audit log.
"""
from __future__ import annotations

from types import SimpleNamespace

from django.http import QueryDict
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from api_mobile.authentication import MobileTokenAuthentication

from . import workflows as wf


def _ticket(request, pk):
    from accounts.permission_utils import user_has_perm
    from api_mobile.scoping import accessible_org_ids
    from psa.models import Ticket
    from psa.visibility import customer_visible_tickets, is_msp_staff
    if not is_msp_staff(request.user):
        return None
    qs = Ticket.objects.select_related('status', 'organization', 'ticket_type', 'queue', 'priority')
    if not user_has_perm(request.user, 'tickets_view_all'):
        qs = qs.filter(organization_id__in=accessible_org_ids(request.user))
    qs = customer_visible_tickets(qs, request.user)
    return qs.filter(pk=pk).first()


def _iso(dt):
    return dt.isoformat() if dt else None


def _step(item, subtasks):
    return {
        'id': item.pk, 'label': item.label, 'status': item.status, 'outcome': item.outcome,
        'required': item.is_required, 'description': item.description, 'instructions': item.instructions,
        'rollback_instructions': item.rollback_instructions, 'procedure_reference': item.procedure_reference,
        'assigned_to_id': item.assigned_to_id, 'estimated_minutes': item.estimated_minutes,
        'actual_minutes': item.actual_minutes, 'requires_evidence': item.requires_evidence,
        'evidence_note': item.evidence_note, 'requires_customer_ack': item.requires_customer_ack,
        'customer_acknowledged': item.customer_acknowledged, 'requires_approval': item.requires_approval,
        'approved': bool(item.approved_at), 'depends_on_id': item.depends_on_id, 'branch_on': item.branch_on,
        'branch_state': item.branch_state, 'phase': item.phase, 'skip_reason': item.skip_reason,
        'failure_reason': item.failure_reason, 'completed_at': _iso(item.completed_at),
        'kb_article_id': item.kb_article_id, 'asset_id': item.asset_id,
        'template_id': item.source_template_id, 'template_version': item.source_template_version,
        'subtasks': [{'id': s.pk, 'title': s.title, 'required': s.required, 'done': s.is_done,
                      'done_at': _iso(s.done_at)} for s in subtasks],
    }


def _payload(request, ticket):
    items = list(ticket.checklist_items.select_related('depends_on').prefetch_related('si_subtasks'))
    can_work = wf.can_work_ticket(request.user, ticket)
    return {
        'ticket_id': ticket.pk, 'ticket_number': ticket.ticket_number,
        'progress': wf.progress(items),
        'can_work': can_work,
        'can_approve': wf.can_approve_step(request.user, ticket),
        'steps': [_step(i, list(i.si_subtasks.all())) for i in wf.ordered_for_display(items)],
        'recommended_templates': [
            {'id': r['template'].pk, 'name': r['template'].name, 'version': r['template'].version,
             'reasons': r['reasons']} for r in (wf.recommended_templates(ticket) if can_work else [])],
    }


@api_view(['GET'])
@authentication_classes([MobileTokenAuthentication])
@permission_classes([IsAuthenticated])
def checklist_view(request, pk: int):
    ticket = _ticket(request, pk)
    if ticket is None:
        return Response({'detail': 'Not found'}, status=404)
    return Response(_payload(request, ticket))


def _work(request, pk):
    ticket = _ticket(request, pk)
    if ticket is None:
        return None, Response({'detail': 'Not found'}, status=404)
    if not wf.can_work_ticket(request.user, ticket):
        return None, Response({'detail': "Your role does not include 'tickets_edit' for this customer."},
                              status=403)
    return ticket, None


def _form_request(request):
    """The web step-action helper reads request.POST: give it the JSON body
    as a QueryDict, with the real user, path and headers (for the audit)."""
    q = QueryDict('', mutable=True)
    for k, v in (request.data or {}).items():
        if isinstance(v, bool):
            v = '1' if v else ''
        q[k] = '' if v is None else str(v)
    raw = request._request
    return SimpleNamespace(POST=q, user=request.user, path=raw.path, META=raw.META, headers=raw.headers)


@api_view(['POST'])
@authentication_classes([MobileTokenAuthentication])
@permission_classes([IsAuthenticated])
def step_view(request, pk: int, item_id: int):
    from .workflows_views import perform_step_action
    ticket, err = _work(request, pk)
    if err:
        return err
    item = ticket.checklist_items.select_related('ticket', 'depends_on').filter(pk=item_id).first()
    if item is None:
        return Response({'detail': 'Not found'}, status=404)
    action = (request.data or {}).get('action')
    if action == 'approve' and not wf.can_approve_step(request.user, ticket):
        return Response({'detail': 'You may not approve steps on this ticket.'}, status=403)
    try:
        changed = perform_step_action(_form_request(request), ticket, item)
    except wf.WorkflowRuleError as e:
        return Response({'detail': str(e)}, status=400)
    payload = _payload(request, ticket)
    payload['changed_step_ids'] = [c.pk for c in changed or []]
    return Response(payload)


@api_view(['POST'])
@authentication_classes([MobileTokenAuthentication])
@permission_classes([IsAuthenticated])
def subtask_view(request, pk: int, sub_id: int):
    from .models import ChecklistSubtask
    ticket, err = _work(request, pk)
    if err:
        return err
    sub = ChecklistSubtask.objects.select_related('item', 'item__ticket').filter(
        pk=sub_id, item__ticket=ticket).first()
    if sub is None:
        return Response({'detail': 'Not found'}, status=404)
    try:
        wf.set_subtask_done(sub, bool((request.data or {}).get('done')), user=request.user)
    except wf.WorkflowRuleError as e:
        return Response({'detail': str(e)}, status=400)
    return Response(_payload(request, ticket))


@api_view(['POST'])
@authentication_classes([MobileTokenAuthentication])
@permission_classes([IsAuthenticated])
def apply_view(request, pk: int):
    ticket, err = _work(request, pk)
    if err:
        return err
    raw = (request.data or {}).get('template_id')
    try:
        tid = int(raw)
    except (TypeError, ValueError):
        return Response({'detail': 'template_id is required.'}, status=400)
    template = wf.applicable_templates().filter(pk=tid).first()
    if template is None:
        return Response({'detail': 'Not found'}, status=404)
    if ticket.status and ticket.status.is_terminal:
        return Response({'detail': 'The ticket is closed.'}, status=409)
    try:
        wf.apply_template(ticket, template, user=request.user)
    except wf.WorkflowRuleError as e:
        return Response({'detail': str(e)}, status=400)
    return Response(_payload(request, ticket), status=201)
