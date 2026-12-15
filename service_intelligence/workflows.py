"""Workflow Intelligence (roadmap 115.7 / 115.8) — the rules. No AI.

The per-ticket step is ``psa.TicketChecklistItem``; templates are
``service_intelligence.ChecklistTemplate`` / ``ChecklistTemplateStep``. Every
change to a step or a template goes through this module, which enforces the
rules on the server and writes the audit log:

* a step can't be settled while the step it depends on is still pending;
* a branch step (``branch_on`` pass/fail) applies only when the step it
  depends on ended with that outcome; when that step settles with another
  outcome the branch becomes ``not_applicable`` (and does not block closing),
  and reopening that step puts the branch back to pending;
* evidence (a note or a ticket attachment) is needed for ``requires_evidence``
  steps, the customer's acknowledgment for ``requires_customer_ack`` steps,
  an approval for ``requires_approval`` steps;
* skipping, failing or marking not applicable needs a reason.

Permissions (``can_*`` below) follow the PSA's own rules: working a ticket's
checklist needs MSP staff with ``tickets_edit`` at the ticket's customer (and
the ticket must come from the caller's ticket scope); approving a step needs
``psa_manage_workflow_rules`` at that customer; templates are installation
wide — any technician who may edit tickets can start a draft, drafts are
edited by their author or a workflow manager, and approving or retiring needs
an administrator (superuser, Django staff, or ``psa_manage_workflow_rules``
with an unrestricted client scope — the rule ``psa.workflow_access`` uses for
MSP-wide workflow rules).
"""
from __future__ import annotations

import html as _html
import re
from html.parser import HTMLParser
from typing import Iterable, List

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

MAX_STEPS = 200           # per apply / copy / KB build
MAX_KB_STEPS = 100
TITLE_MAX = 300


class WorkflowRuleError(ValueError):
    """A step or template change the rules refuse; the message is for the user."""


# --- permissions ------------------------------------------------------------------

def _active(user) -> bool:
    return bool(user is not None and getattr(user, 'is_authenticated', False)
                and getattr(user, 'is_active', False))


def _is_staff(user) -> bool:
    from psa.visibility import is_msp_staff
    return _active(user) and is_msp_staff(user)


def _django_staff_without_role(user) -> bool:
    """Retired (117.3, v3.17.890): a Django `is_staff` account that is not
    User Type Staff no longer reaches every customer by default; it holds
    what its explicit grants (superuser, memberships) give. Always False;
    kept so callers need no change."""
    return False


def _org_perm(user, org_id, perm) -> bool:
    if not _active(user):
        return False
    if user.is_superuser or _django_staff_without_role(user):
        return True
    from accounts.permission_utils import user_has_org_perm
    return user_has_org_perm(user, org_id, perm)


def can_work_ticket(user, ticket) -> bool:
    """Change the checklist of `ticket` (which the caller already resolved
    through the user's ticket scope)."""
    return _is_staff(user) and _org_perm(user, ticket.organization_id, 'tickets_edit')


def can_approve_step(user, ticket) -> bool:
    return _is_staff(user) and _org_perm(user, ticket.organization_id, 'psa_manage_workflow_rules')


def _unrestricted(user) -> bool:
    from accounts.permission_utils import staff_client_org_ids
    return staff_client_org_ids(user) is None


def can_create_templates(user) -> bool:
    if not _is_staff(user):
        return False
    if user.is_superuser or _django_staff_without_role(user):
        return True
    from accounts.permission_utils import user_has_perm
    return user_has_perm(user, 'tickets_edit')


def can_manage_templates(user) -> bool:
    """Edit any draft, approve, retire, restore (installation-wide)."""
    if not _is_staff(user):
        return False
    if user.is_superuser:
        return True
    # 117.44: the Django admin-site flag is no grant here.
    from accounts.permission_utils import user_has_perm
    return user_has_perm(user, 'psa_manage_workflow_rules') and _unrestricted(user)


can_approve_templates = can_manage_templates


def can_edit_template(user, template) -> bool:
    if can_manage_templates(user):
        return True
    return can_create_templates(user) and template.created_by_id == user.pk


# --- audit ---------------------------------------------------------------------------

def _audit(user, action, *, obj_type, obj_id, obj_repr, description, organization=None,
           request=None, extra=None):
    from audit.models import AuditLog
    ip = path = ''
    if request is not None:
        from core.client_ip import get_client_ip
        ip, path = get_client_ip(request), request.path
    AuditLog.log(user=user, action=action, organization=organization, object_type=obj_type,
                 object_id=obj_id, object_repr=(obj_repr or '')[:100], description=description,
                 ip_address=ip or None, path=path, extra_data=extra or {})


def _audit_step(user, item, description, *, request=None, action='update', extra=None):
    _audit(user, action, obj_type='psa.TicketChecklistItem', obj_id=item.pk, obj_repr=item.label,
           organization=item.ticket.organization if item.ticket_id else None,
           description=f'{description} on {item.ticket.ticket_number}', request=request,
           extra=extra)


def _audit_template(user, template, description, *, request=None, action='update', extra=None):
    _audit(user, action, obj_type='service_intelligence.ChecklistTemplate', obj_id=template.pk,
           obj_repr=str(template), description=description, request=request, extra=extra)


# --- steps -----------------------------------------------------------------------------

def _item_model():
    from psa.models import TicketChecklistItem
    return TicketChecklistItem


SETTLED = ('done', 'skipped', 'failed', 'not_applicable')


def _settle(item, status, user, now):
    item.status = status
    item.is_completed = status != 'pending'
    if item.is_completed:
        item.completed_at = now
        item.completed_by = user
    else:
        item.completed_at = None
        item.completed_by = None


def _child_state(parent, child):
    """(awaiting_branch, not_applicable) that `child` should have under `parent`."""
    if parent.na_by_branch:
        return False, True
    if child.branch_on:
        if parent.status == 'pending':
            return True, False
        return parent.awaiting_branch, parent.outcome != child.branch_on
    return parent.awaiting_branch, False


def _refresh_branches(parent, user, now, changed: list):
    """Re-evaluate the steps below `parent` (recursively): branch steps whose
    branch was not taken — and everything below them — become not
    applicable; steps on a branch still waiting for its outcome are marked
    awaiting; reopening undoes both."""
    for child in parent.dependents.all():
        awaiting, na = _child_state(parent, child)
        dirty = False
        if child.awaiting_branch != awaiting:
            child.awaiting_branch = awaiting
            dirty = True
        if na and child.status == 'pending':
            _settle(child, 'not_applicable', None, now)
            child.na_by_branch = True
            child.outcome = ''
            dirty = True
        elif not na and child.na_by_branch:
            _settle(child, 'pending', None, now)
            child.na_by_branch = False
            dirty = True
        if dirty:
            child.save()
            changed.append(child)
            _refresh_branches(child, user, now, changed)


def _check_ready(item):
    """The dependency / branch rule for settling `item` as done or failed."""
    parent = item.depends_on
    if item.na_by_branch:
        raise WorkflowRuleError('This step is on a branch that was not taken.')
    if item.awaiting_branch:
        raise WorkflowRuleError('This step waits for the outcome of an earlier step.')
    if parent is None:
        return
    if parent.status == 'pending':
        raise WorkflowRuleError(f'Finish "{parent.label}" first: this step depends on it.')
    if item.branch_on and parent.outcome != item.branch_on:
        raise WorkflowRuleError(
            f'This step only applies when "{parent.label}" '
            f'{"passed" if item.branch_on == "pass" else "failed"}.')


@transaction.atomic
def set_step_status(item, status, *, user, outcome='', reason='', evidence_note=None,
                    evidence_attachment=None, customer_acknowledged=None, actual_minutes=None,
                    request=None):
    """Move one step to `status` under the rules. Returns the list of other
    steps whose state changed (branches). Raises WorkflowRuleError."""
    Item = _item_model()
    item = Item.objects.select_for_update().select_related('ticket', 'ticket__organization',
                                                           'depends_on').get(pk=item.pk)
    valid = dict(Item.STATUS_CHOICES)
    if status not in valid:
        raise WorkflowRuleError('Unknown step status.')
    outcome = outcome if outcome in ('pass', 'fail') else ''
    reason = (reason or '').strip()[:5000]
    now = timezone.now()

    if evidence_note is not None:
        item.evidence_note = evidence_note.strip()[:20000]
    if evidence_attachment is not None:
        if evidence_attachment.ticket_id != item.ticket_id:
            raise WorkflowRuleError('That attachment belongs to another ticket.')
        item.evidence_attachment = evidence_attachment
    if customer_acknowledged is not None and customer_acknowledged != item.customer_acknowledged:
        item.customer_acknowledged = bool(customer_acknowledged)
        item.customer_acknowledged_at = now if customer_acknowledged else None
    if actual_minutes is not None:
        if actual_minutes < 0 or actual_minutes > 100000:
            raise WorkflowRuleError('Actual time must be between 0 and 100000 minutes.')
        item.actual_minutes = actual_minutes

    if status == 'pending':
        if item.na_by_branch:
            raise WorkflowRuleError('This step is on a branch that was not taken; reopen the step it depends on.')
        item.outcome = ''
        _settle(item, 'pending', None, now)
    else:
        if status in ('done', 'failed'):
            _check_ready(item)
            if status == 'failed':
                if not reason:
                    raise WorkflowRuleError('Say why the step failed.')
                item.failure_reason = reason
                outcome = 'fail'
            if item.requires_evidence and not (item.evidence_note.strip() or item.evidence_attachment_id):
                raise WorkflowRuleError('This step needs evidence: a note or an attachment.')
            if item.requires_customer_ack and not item.customer_acknowledged:
                raise WorkflowRuleError("This step needs the customer's acknowledgment first.")
            if item.requires_approval and not item.approved_at:
                raise WorkflowRuleError('This step needs an approval before it can be completed.')
            if status == 'done':
                open_subtasks = item.si_subtasks.filter(required=True, is_done=False).count()
                if open_subtasks:
                    raise WorkflowRuleError(f'Finish its {open_subtasks} open subtask'
                                            f'{"s" if open_subtasks != 1 else ""} first.')
        elif status == 'skipped':
            if not reason:
                raise WorkflowRuleError('Say why the step is skipped.')
            item.skip_reason = reason
            outcome = ''
        elif status == 'not_applicable':
            if not reason:
                raise WorkflowRuleError('Say why the step does not apply.')
            item.skip_reason = reason
            outcome = ''
        if item.na_by_branch:
            raise WorkflowRuleError('This step is on a branch that was not taken.')
        if item.awaiting_branch and status in ('skipped', 'not_applicable'):
            raise WorkflowRuleError('This step waits for the outcome of an earlier step.')
        item.outcome = outcome
        _settle(item, status, user, now)
    item.save()
    changed: list = []
    _refresh_branches(item, user, now, changed)
    _audit_step(user, item, f'Checklist step set to {valid[status].lower()}', request=request,
                extra={'status': status, 'outcome': item.outcome, 'reason': reason[:500],
                       'branch_changes': [{'id': c.pk, 'status': c.status} for c in changed]})
    return changed


@transaction.atomic
def record_details(item, *, user, evidence_note=None, evidence_attachment=None, customer_acknowledged=None,
                   actual_minutes=None, request=None):
    """Evidence, the customer's acknowledgment and actual time, without
    changing the step's status."""
    now = timezone.now()
    fields = []
    if evidence_note is not None:
        item.evidence_note = evidence_note.strip()[:20000]
        fields.append('evidence_note')
    if evidence_attachment is not None:
        if evidence_attachment.ticket_id != item.ticket_id:
            raise WorkflowRuleError('That attachment belongs to another ticket.')
        item.evidence_attachment = evidence_attachment
        fields.append('evidence_attachment')
    if customer_acknowledged is not None and customer_acknowledged != item.customer_acknowledged:
        item.customer_acknowledged = bool(customer_acknowledged)
        item.customer_acknowledged_at = now if customer_acknowledged else None
        fields += ['customer_acknowledged', 'customer_acknowledged_at']
    if actual_minutes is not None:
        if actual_minutes < 0 or actual_minutes > 100000:
            raise WorkflowRuleError('Actual time must be between 0 and 100000 minutes.')
        item.actual_minutes = actual_minutes
        fields.append('actual_minutes')
    if not fields:
        return False
    item.save(update_fields=fields + ['updated_at'])
    _audit_step(user, item, 'Recorded checklist step details', request=request,
                extra={'fields': fields})
    return True


@transaction.atomic
def approve_step(item, *, user, request=None):
    if not can_approve_step(user, item.ticket):
        raise WorkflowRuleError('You may not approve steps on this ticket.')
    if not item.requires_approval:
        raise WorkflowRuleError('This step does not need an approval.')
    if item.approved_at:
        return False
    item.approved_by = user
    item.approved_at = timezone.now()
    item.save(update_fields=['approved_by', 'approved_at', 'updated_at'])
    _audit_step(user, item, 'Approved checklist step', request=request)
    return True


def assign_step(item, assignee, *, user, request=None):
    """Assign the step to an MSP technician who can work this ticket."""
    if assignee is not None and not can_work_ticket(assignee, item.ticket):
        raise WorkflowRuleError('That person cannot work on this customer\'s tickets.')
    item.assigned_to = assignee
    item.save(update_fields=['assigned_to', 'updated_at'])
    _audit_step(user, item, 'Assigned checklist step', request=request,
                extra={'assigned_to': getattr(assignee, 'username', '')})


@transaction.atomic
def delete_step(item, *, user, request=None):
    """Remove a step. Its dependents lose the dependency; branch steps that
    were not applicable only because of it go back to pending."""
    now = timezone.now()
    for child in item.dependents.all():
        if child.na_by_branch:
            _settle(child, 'pending', None, now)
            child.na_by_branch = False
        child.depends_on = None
        child.branch_on = ''
        child.awaiting_branch = False
        child.save()
        _refresh_branches(child, user, now, [])
    _audit_step(user, item, 'Removed checklist step', request=request, action='delete')
    item.delete()


def _next_order(ticket):
    return (ticket.checklist_items.aggregate(m=Max('sort_order'))['m'] or 0) + 1


def _valid_parent(ticket, parent, branch_on):
    if parent is not None and parent.ticket_id != ticket.pk:
        raise WorkflowRuleError('A step can only depend on a step of the same ticket.')
    if branch_on not in ('', 'pass', 'fail'):
        raise WorkflowRuleError('Unknown branch condition.')
    if branch_on and parent is None:
        raise WorkflowRuleError('A branch needs the step whose outcome it follows.')


@transaction.atomic
def add_step(ticket, *, user, label, request=None, depends_on=None, branch_on='', **fields):
    """One new step on `ticket` (fields: description, instructions, …)."""
    label = (label or '').strip()[:TITLE_MAX]
    if not label:
        raise WorkflowRuleError('A step needs a title.')
    _valid_parent(ticket, depends_on, branch_on)
    if fields.get('kb_article') is not None and not kb_article_usable(fields['kb_article'], ticket):
        raise WorkflowRuleError('That knowledge base article is not available for this ticket.')
    if fields.get('asset') is not None and fields['asset'].organization_id != ticket.organization_id:
        raise WorkflowRuleError("That asset belongs to a different customer.")
    if fields.get('phase', '') not in dict(_item_model().PHASE_CHOICES):
        raise WorkflowRuleError('Unknown visit phase.')
    if fields.get('assigned_to') is not None and not can_work_ticket(fields['assigned_to'], ticket):
        raise WorkflowRuleError('That person cannot work on this customer\'s tickets.')
    allowed = {'description', 'instructions', 'rollback_instructions', 'procedure_reference', 'is_required',
               'estimated_minutes', 'requires_evidence', 'requires_customer_ack', 'requires_approval',
               'assigned_to', 'kb_article', 'asset', 'phase'}
    extra = {k: v for k, v in fields.items() if k in allowed}
    item = _item_model().objects.create(ticket=ticket, label=label, sort_order=_next_order(ticket),
                                        depends_on=depends_on, branch_on=branch_on, **extra)
    if depends_on is not None:
        _refresh_branches(depends_on, user, timezone.now(), [])
        item.refresh_from_db()
    _audit_step(user, item, 'Added checklist step', request=request, action='create',
                extra={'is_required': item.is_required, 'branch_on': branch_on})
    return item


_STEP_COPY_FIELDS = ('description', 'instructions', 'rollback_instructions', 'procedure_reference',
                     'estimated_minutes', 'requires_evidence', 'requires_customer_ack', 'requires_approval',
                     'kb_article_id', 'phase')


def _copy_items(ticket, rows, *, user, origin, request=None, template=None):
    """Create `rows` (dicts with key, parent_key, branch_on and fields) on
    `ticket` in order, mapping dependencies. Returns the new items."""
    Item = _item_model()
    rows = list(rows)
    if not rows:
        raise WorkflowRuleError('There are no steps to add.')
    if len(rows) > MAX_STEPS:
        raise WorkflowRuleError(f'At most {MAX_STEPS} steps can be added at once.')
    order = _next_order(ticket)
    made, by_key = [], {}
    for n, row in enumerate(rows):
        parent = by_key.get(row.get('parent_key'))
        item = Item.objects.create(
            ticket=ticket, label=row['label'][:TITLE_MAX], is_required=row.get('is_required', True),
            sort_order=order + n, depends_on=parent, branch_on=(row.get('branch_on') or '') if parent else '',
            awaiting_branch=bool(parent and (parent.awaiting_branch or row.get('branch_on'))),
            source_template_id=template.pk if template is not None else row.get('template_id'),
            source_template_version=row.get('version'),
            **{f: row.get(f) for f in _STEP_COPY_FIELDS if row.get(f) is not None},
        )
        by_key[row['key']] = item
        made.append(item)
        _create_subtasks(item, row.get('subtasks') or [])
    _audit(user, 'update', obj_type='psa.Ticket', obj_id=ticket.pk, obj_repr=ticket.ticket_number,
           organization=ticket.organization, request=request,
           description=f'Added {len(made)} checklist step(s) to {ticket.ticket_number} from {origin}',
           extra={'items': [i.pk for i in made]})
    return made


@transaction.atomic
def apply_template(ticket, template, *, user, request=None, allow_example=False):
    """Copy an approved, active template's steps onto `ticket`. The steps
    remember the template version, so later edits never change this ticket.
    `allow_example`: also accept a built-in example draft (callers pass it
    only for template administrators, who review examples by trying them)."""
    example_ok = (allow_example and template.is_example and template.is_draft
                  and can_manage_templates(user))
    if not (template.is_applicable or example_ok):
        raise WorkflowRuleError('Only an approved, active template can be applied.')
    if ticket.checklist_items.filter(source_template=template).exists():
        raise WorkflowRuleError(f'"{template.name}" v{template.version} is already on this ticket.')
    rows = []
    for step in template.steps.all():
        rows.append({
            'key': step.pk, 'parent_key': step.depends_on_id, 'branch_on': step.branch_on,
            'label': step.title, 'is_required': step.required, 'version': template.version,
            'subtasks': list(step.subtasks or []),
            **{f: getattr(step, f) for f in _STEP_COPY_FIELDS},
        })
    rows = _parents_first(rows)
    return _copy_items(ticket, rows, user=user, request=request, template=template,
                       origin=f'template "{template.name}" v{template.version}')


def _parents_first(rows):
    """Order rows so every parent precedes its dependents (stable otherwise);
    a dependency that can't be placed (cycle, missing) is dropped."""
    keys = {r['key'] for r in rows}
    placed, out, pending = set(), [], list(rows)
    while pending:
        progressed = False
        rest = []
        for r in pending:
            pk = r.get('parent_key')
            if pk is None or pk not in keys or pk in placed:
                if pk is not None and pk not in keys:
                    r = {**r, 'parent_key': None, 'branch_on': ''}
                out.append(r)
                placed.add(r['key'])
                progressed = True
            else:
                rest.append(r)
        if not progressed:  # cycle: break it
            r = {**rest[0], 'parent_key': None, 'branch_on': ''}
            out.append(r)
            placed.add(r['key'])
            rest = rest[1:]
        pending = rest
    return out


def _rows_from_items(items):
    return _parents_first([{
        'key': i.pk, 'parent_key': i.depends_on_id, 'branch_on': i.branch_on, 'label': i.label,
        'is_required': i.is_required, 'version': i.source_template_version,
        'template_id': i.source_template_id,
        'subtasks': [t.title for t in i.si_subtasks.all()],
        **{f: getattr(i, f) for f in _STEP_COPY_FIELDS},
    } for i in items])


@transaction.atomic
def copy_from_ticket(target, source, *, user, request=None):
    """Copy the step definitions (not their progress) of `source` onto
    `target`. Both tickets must belong to the same customer and the user must
    be allowed to work both; callers resolve both through the ticket scope."""
    if source.pk == target.pk:
        raise WorkflowRuleError('Pick a different ticket to copy from.')
    if source.organization_id != target.organization_id:
        raise WorkflowRuleError('Checklists can only be copied between tickets of the same customer.')
    if not (can_work_ticket(user, source) and can_work_ticket(user, target)):
        raise WorkflowRuleError('You may not copy this checklist.')
    items = list(source.checklist_items.all())
    return _copy_items(target, _rows_from_items(items), user=user, request=request,
                       origin=f'ticket {source.ticket_number}')


# --- knowledge base ---------------------------------------------------------------------

def kb_article_usable(article, ticket) -> bool:
    """A published article that applies to this ticket's customer: the global
    KB, or the customer's own documentation."""
    if article is None:
        return False
    if not (article.is_published and not getattr(article, 'is_draft', False) and not article.is_archived):
        return False
    return bool(article.is_global or article.organization_id == ticket.organization_id)


def kb_articles_for(ticket):
    from django.db.models import Q
    from docs.models import Document
    return (Document.objects.published().exclude(content_type='file')
            .filter(Q(is_global=True) | Q(organization_id=ticket.organization_id))
            .order_by('title'))


class _ListItems(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items: List[str] = []
        self._depth = 0
        self._buf: List[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self._skip += 1
        elif tag == 'li':
            if self._depth:
                self._flush()
            self._depth += 1

    def handle_endtag(self, tag):
        if tag in ('script', 'style') and self._skip:
            self._skip -= 1
        elif tag == 'li' and self._depth:
            self._flush()
            self._depth -= 1

    def handle_data(self, data):
        if self._depth and not self._skip:
            self._buf.append(data)

    def _flush(self):
        text = ' '.join(''.join(self._buf).split())
        if text:
            self.items.append(text)
        self._buf = []


# The item text is stripped by the caller; `(.*\S)\s*$` backtracked polynomially.
_LINE_MARKER = re.compile(r'^\s*(?:\d{1,3}[.)]|[-*+•]|\[[ xX]?\])\s+(\S.*)$')


def kb_steps(article) -> List[str]:
    """One proposed step per numbered or bulleted line of the article body
    (list items for HTML articles). Text only; the user reviews the list."""
    body = article.body or ''
    steps: List[str] = []
    if article.content_type == 'html':
        parser = _ListItems()
        try:
            parser.feed(body)
            parser.close()
        except Exception:  # noqa: BLE001 — malformed HTML falls back to lines
            parser.items = []
        steps = parser.items
        if not steps:
            text = re.sub(r'<\s*br\s*/?>|</p>|</div>', '\n', body, flags=re.I)
            body = _html.unescape(re.sub(r'<[^<>]*>', '', text))
    if not steps:
        for line in body.splitlines():
            m = _LINE_MARKER.match(line)
            if m and m.group(1).strip():
                steps.append(re.sub(r'[*_`]{1,2}', '', m.group(1)).strip())
    return [s[:TITLE_MAX] for s in steps if s][:MAX_KB_STEPS]


@transaction.atomic
def add_steps_from_kb(ticket, article, titles: Iterable[str], *, user, required=True, request=None):
    if not kb_article_usable(article, ticket):
        raise WorkflowRuleError('That knowledge base article is not available for this ticket.')
    titles = [t.strip()[:TITLE_MAX] for t in titles if t and t.strip()]
    rows = [{'key': n, 'label': t, 'is_required': required, 'kb_article_id': article.pk}
            for n, t in enumerate(titles)]
    return _copy_items(ticket, rows, user=user, request=request, origin=f'KB article "{article.title}"')


# --- templates -------------------------------------------------------------------------------

def _copy_template_steps(src_steps, template):
    from .models import ChecklistTemplateStep
    rows = _parents_first([{'key': s.pk, 'parent_key': s.depends_on_id, 'branch_on': s.branch_on, 'obj': s}
                           for s in src_steps])
    by_key = {}
    for n, r in enumerate(rows, 1):
        s = r['obj']
        by_key[r['key']] = ChecklistTemplateStep.objects.create(
            template=template, order=n, title=s.title, description=s.description,
            instructions=s.instructions, rollback_instructions=s.rollback_instructions,
            procedure_reference=s.procedure_reference, required=s.required,
            estimated_minutes=s.estimated_minutes, requires_evidence=s.requires_evidence,
            requires_customer_ack=s.requires_customer_ack, requires_approval=s.requires_approval,
            depends_on=by_key.get(r['parent_key']), branch_on=r['branch_on'] if r['parent_key'] else '',
            kb_article_id=s.kb_article_id, phase=s.phase, subtasks=list(s.subtasks or []),
        )


@transaction.atomic
def template_from_ticket(ticket, *, user, name, category='other', description='', request=None):
    """A new draft template from the ticket's checklist (definitions only)."""
    from .models import ChecklistTemplate, ChecklistTemplateStep
    if not can_create_templates(user):
        raise WorkflowRuleError('You may not create templates.')
    name = (name or '').strip()[:200]
    if not name:
        raise WorkflowRuleError('The template needs a name.')
    if category not in dict(ChecklistTemplate.CATEGORY_CHOICES):
        category = 'other'
    items = list(ticket.checklist_items.all())
    if not items:
        raise WorkflowRuleError('This ticket has no checklist to save.')
    template = ChecklistTemplate.objects.create(name=name, category=category,
                                                description=(description or '')[:5000], created_by=user)
    rows = _rows_from_items(items)
    # Templates belong to no customer: keep only global KB links (a step on
    # this ticket may point at the customer's own article; the template step
    # form offers global articles only). 117.49.
    from docs.models import Document
    global_kb = set(Document.objects.filter(
        pk__in=[i.kb_article_id for i in items if i.kb_article_id], is_global=True).values_list('pk', flat=True))
    by_key = {}
    for n, r in enumerate(rows, 1):
        src = next(i for i in items if i.pk == r['key'])
        by_key[r['key']] = ChecklistTemplateStep.objects.create(
            template=template, order=n, title=src.label, description=src.description,
            instructions=src.instructions, rollback_instructions=src.rollback_instructions,
            procedure_reference=src.procedure_reference, required=src.is_required,
            estimated_minutes=src.estimated_minutes, requires_evidence=src.requires_evidence,
            requires_customer_ack=src.requires_customer_ack, requires_approval=src.requires_approval,
            depends_on=by_key.get(r['parent_key']), branch_on=r['branch_on'] if r['parent_key'] else '',
            kb_article_id=src.kb_article_id if src.kb_article_id in global_kb else None,
            phase=src.phase, subtasks=r.get('subtasks') or [],
        )
    _audit_template(user, template, f'Created template draft from ticket {ticket.ticket_number}',
                    request=request, action='create', extra={'ticket': ticket.ticket_number})
    return template


@transaction.atomic
def editable_version(template, *, user, request=None):
    """The draft to edit for `template`: itself when it is a draft, the
    family's existing draft, or a new version copied from it."""
    from .models import ChecklistTemplate
    if not can_edit_template(user, template):
        raise WorkflowRuleError('You may not edit this template.')
    if template.is_draft:
        return template
    family = ChecklistTemplate.objects.select_for_update().filter(family=template.family)
    draft = family.filter(status=ChecklistTemplate.STATUS_DRAFT).first()
    if draft is not None:
        return draft
    version = (family.aggregate(m=Max('version'))['m'] or 0) + 1
    draft = ChecklistTemplate.objects.create(
        family=template.family, version=version, based_on=template, name=template.name,
        description=template.description, category=template.category, is_example=template.is_example,
        is_active=False, created_by=user,
    )
    draft.recommend_keywords = template.recommend_keywords
    draft.save(update_fields=['recommend_keywords'])
    draft.recommend_ticket_types.set(template.recommend_ticket_types.all())
    draft.recommend_queues.set(template.recommend_queues.all())
    draft.recommend_priorities.set(template.recommend_priorities.all())
    _copy_template_steps(template.steps.all(), draft)
    _audit_template(user, draft, f'Started version {version} of "{template.name}" from v{template.version}',
                    request=request, action='create')
    return draft


@transaction.atomic
def approve_template(template, *, user, request=None):
    """Approve a draft. The family's approved version it supersedes is
    retired; the new version keeps that version's active switch."""
    from .models import ChecklistTemplate
    if not can_approve_templates(user):
        raise WorkflowRuleError('Only an administrator can approve templates.')
    if not template.is_draft:
        raise WorkflowRuleError('Only a draft can be approved.')
    if not template.steps.exists():
        raise WorkflowRuleError('A template needs at least one step.')
    now = timezone.now()
    previous = list(ChecklistTemplate.objects.select_for_update()
                    .filter(family=template.family, status=ChecklistTemplate.STATUS_APPROVED))
    was_active = any(p.is_active for p in previous)
    for p in previous:
        p.status, p.is_active, p.retired_at = ChecklistTemplate.STATUS_RETIRED, False, now
        p.save(update_fields=['status', 'is_active', 'retired_at', 'updated_at'])
    template.status = ChecklistTemplate.STATUS_APPROVED
    template.approved_by, template.approved_at = user, now
    template.is_active = template.is_active or was_active
    template.save(update_fields=['status', 'approved_by', 'approved_at', 'is_active', 'updated_at'])
    _audit_template(user, template, f'Approved "{template.name}" v{template.version}', request=request,
                    extra={'retired': [p.pk for p in previous]})
    return template


@transaction.atomic
def retire_template(template, *, user, request=None):
    from .models import ChecklistTemplate
    if not can_approve_templates(user):
        raise WorkflowRuleError('Only an administrator can retire templates.')
    if template.status == ChecklistTemplate.STATUS_RETIRED:
        return template
    template.status, template.is_active, template.retired_at = ChecklistTemplate.STATUS_RETIRED, False, \
        timezone.now()
    template.save(update_fields=['status', 'is_active', 'retired_at', 'updated_at'])
    _audit_template(user, template, f'Retired "{template.name}" v{template.version}', request=request)
    return template


def set_template_active(template, active, *, user, request=None):
    if not can_approve_templates(user):
        raise WorkflowRuleError('Only an administrator can switch templates on or off.')
    if active and template.status != template.STATUS_APPROVED:
        raise WorkflowRuleError('Approve the template before switching it on.')
    template.is_active = bool(active)
    template.save(update_fields=['is_active', 'updated_at'])
    _audit_template(user, template, f'{"Activated" if active else "Deactivated"} "{template.name}" '
                                    f'v{template.version}', request=request)


def applicable_templates():
    from .models import ChecklistTemplate
    return ChecklistTemplate.objects.filter(status=ChecklistTemplate.STATUS_APPROVED, is_active=True)


def validate_template_step(template, step, depends_on, branch_on):
    """Errors for a template step's dependency (same template, no cycle)."""
    if branch_on not in ('', 'pass', 'fail'):
        raise WorkflowRuleError('Unknown branch condition.')
    if depends_on is None:
        if branch_on:
            raise WorkflowRuleError('A branch needs the step whose outcome it follows.')
        return
    if depends_on.template_id != template.pk:
        raise WorkflowRuleError('A step can only depend on a step of the same template.')
    node, seen = depends_on, set()
    while node is not None and node.pk not in seen:
        if step is not None and node.pk == step.pk:
            raise WorkflowRuleError('That dependency would make a loop.')
        seen.add(node.pk)
        node = node.depends_on


# --- presentation helpers --------------------------------------------------------------------

def progress(items) -> dict:
    """x of y for the applicable steps (not-applicable ones don't count)."""
    applicable = [i for i in items if i.status != 'not_applicable' and not i.awaiting_branch]
    done = sum(1 for i in applicable if i.is_completed)
    total = len(applicable)
    return {
        'done': done, 'total': total, 'percent': int(round(100 * done / total)) if total else 0,
        'blocking': sum(1 for i in items if i.blocks_close),
        'not_applicable': len(items) - total,
    }


def flow_tree(items) -> list:
    """Nested [{'item', 'then': [...], 'if_pass': [...], 'if_fail': [...]}]
    for the read-only process-flow view."""
    by_parent: dict = {}
    ids = {i.pk for i in items}
    for i in items:
        parent = i.depends_on_id if i.depends_on_id in ids else None
        by_parent.setdefault(parent, []).append(i)

    def build(parent_id, seen):
        nodes = []
        for i in by_parent.get(parent_id, []):
            if i.pk in seen:
                continue
            kids = build(i.pk, seen | {i.pk})
            i.has_dependents = bool(kids)
            nodes.append({
                'item': i,
                'then': [k for k in kids if not k['item'].branch_on],
                'if_pass': [k for k in kids if k['item'].branch_on == 'pass'],
                'if_fail': [k for k in kids if k['item'].branch_on == 'fail'],
            })
        return nodes
    return build(None, frozenset())


def ordered_for_display(items) -> list:
    """Steps in flow order (each parent before its dependents), for the
    checklist view, with a nesting depth for indentation."""
    out = []

    def walk(nodes, depth):
        for n in nodes:
            n['item'].depth = depth
            out.append(n['item'])
            walk(n['then'] + n['if_pass'] + n['if_fail'], depth + 1)
    walk(flow_tree(items), 0)
    return out


# --- 115.7 subtasks -----------------------------------------------------------------------

MAX_SUBTASKS = 50


def clean_subtask_titles(titles) -> list:
    out = []
    for t in titles or []:
        t = str(t or '').strip()[:TITLE_MAX]
        if t:
            out.append(t)
    return out[:MAX_SUBTASKS]


def _create_subtasks(item, titles):
    from .models import ChecklistSubtask
    for n, title in enumerate(clean_subtask_titles(titles), 1):
        ChecklistSubtask.objects.create(item=item, title=title, order=n)


@transaction.atomic
def add_subtask(item, *, user, title, required=True, request=None):
    from django.db.models import Max as _Max
    from .models import ChecklistSubtask
    title = (title or '').strip()[:TITLE_MAX]
    if not title:
        raise WorkflowRuleError('A subtask needs a title.')
    if item.status != 'pending':
        raise WorkflowRuleError('Reopen the step before adding subtasks.')
    if item.si_subtasks.count() >= MAX_SUBTASKS:
        raise WorkflowRuleError(f'A step can have at most {MAX_SUBTASKS} subtasks.')
    order = (item.si_subtasks.aggregate(m=_Max('order'))['m'] or 0) + 1
    sub = ChecklistSubtask.objects.create(item=item, title=title, order=order, required=bool(required))
    _audit_step(user, item, f'Added subtask "{title[:80]}"', request=request, extra={'subtask': sub.pk})
    return sub


@transaction.atomic
def set_subtask_done(sub, done, *, user, request=None):
    item = sub.item
    if item.status != 'pending':
        raise WorkflowRuleError('The step is already settled; reopen it to change its subtasks.')
    sub.is_done = bool(done)
    sub.done_by = user if done else None
    sub.done_at = timezone.now() if done else None
    sub.save(update_fields=['is_done', 'done_by', 'done_at'])
    _audit_step(user, item, f'Subtask "{sub.title[:80]}" {"done" if done else "reopened"}', request=request,
                extra={'subtask': sub.pk, 'done': bool(done)})
    return sub


@transaction.atomic
def delete_subtask(sub, *, user, request=None):
    item = sub.item
    if item.status != 'pending':
        raise WorkflowRuleError('The step is already settled; reopen it to change its subtasks.')
    title = sub.title
    sub.delete()
    _audit_step(user, item, f'Removed subtask "{title[:80]}"', request=request, action='delete')


# --- 115.7 template recommendation by classification -----------------------------------------

def recommended_templates(ticket, limit=3) -> list:
    """[{'template', 'reasons': [str], 'score'}] — approved, active templates
    whose classification matches the ticket (type, queue, priority, subject
    keywords), or that were used on resolved tickets of the same type and
    customer. Templates already on the ticket are left out. A few queries,
    whatever the number of templates (prefetched)."""
    from django.db.models import Count
    used = set(ticket.checklist_items.exclude(source_template__isnull=True)
               .values_list('source_template__family', flat=True))
    subject = (ticket.subject or '').lower()
    history = dict(
        _item_model().objects.filter(
            ticket__organization_id=ticket.organization_id, ticket__ticket_type_id=ticket.ticket_type_id,
            ticket__resolved_at__isnull=False, source_template__isnull=False)
        .exclude(ticket_id=ticket.pk).values('source_template__family')
        .annotate(n=Count('ticket', distinct=True)).values_list('source_template__family', 'n'))
    out = []
    for t in applicable_templates().prefetch_related('recommend_ticket_types', 'recommend_queues',
                                                     'recommend_priorities'):
        if t.family in used:
            continue
        score, reasons = 0, []
        if any(x.pk == ticket.ticket_type_id for x in t.recommend_ticket_types.all()):
            score += 3
            reasons.append(f'ticket type {ticket.ticket_type}')
        if any(x.pk == ticket.queue_id for x in t.recommend_queues.all()):
            score += 2
            reasons.append(f'queue {ticket.queue}')
        if any(x.pk == ticket.priority_id for x in t.recommend_priorities.all()):
            score += 1
            reasons.append(f'priority {ticket.priority}')
        words = [w.strip().lower() for w in (t.recommend_keywords or '').split(',') if w.strip()]
        hit = next((w for w in words if w in subject), None)
        if hit:
            score += 2
            reasons.append(f'subject mentions "{hit}"')
        n = history.get(t.family, 0)
        if n:
            score += min(3, n)
            reasons.append(f'used on {n} resolved ticket{"s" if n != 1 else ""} of this type for this customer')
        if score:
            out.append({'template': t, 'reasons': reasons, 'score': score})
    out.sort(key=lambda r: (-r['score'], r['template'].name))
    return out[:limit]
