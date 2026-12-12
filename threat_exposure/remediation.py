"""Finding actions (118.17, section 19).

Every action locks the finding row, checks the permission again (the views
check it first), writes an audit entry and, where the score may move, queues
a recalculation (threat_exposure.recalc.request).

* create_ticket / create_project / create_quote: through the PSA records the
  way their own pages create them (the customer360.roadmap_conversions
  pattern). One of each per finding: a second request returns the linked
  record, never a new one. Skipped (ActionUnavailable) while the native PSA is
  off for the customer, which includes customers with an external PSA.
* assign, schedule_review, set_status, request_customer_approval.
* document_exception / accept_risk create the foundation RiskException
  (pending approval / accepted risk). The full decision workflow is 118.22.
  Accepting a risk never lowers the technical score: the finding keeps
  counting and a linked control keeps its technical state (flagged accepted).
* attach_evidence: a private files.Attachment (upload rules checked) and an
  observation linked to the finding.
* verify: the only way to "Remediated". Needs ``threat_resolve_findings`` and
  resolution evidence. A finding that mirrors a control gap, override or
  detection can be verified only once the source no longer shows the
  condition. Closing a ticket never does this.
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from . import access, audit
from .models.findings import MIRROR_ORIGINS

MANAGE_PERM = 'threat_manage_findings'
RESOLVE_PERM = 'threat_resolve_findings'
ACCEPT_PERM = 'threat_accept_risk'
VIEW_PERM = 'threat_view_details'
# severity -> psa.TicketPriority code
PRIORITY_CODES = {'critical': 'P1', 'high': 'P2', 'medium': 'P3', 'low': 'P4', 'info': 'P4'}
# Statuses a person may set directly. Remediated only through verify(),
# accepted risk only through accept_risk().
MANUAL_STATUSES = ('new', 'under_review', 'confirmed', 'assigned', 'scheduled', 'in_progress', 'awaiting_customer',
                   'awaiting_vendor', 'pending_verification', 'false_positive', 'reopened')
TERMINAL = ('remediated', 'false_positive')


class ActionUnavailable(Exception):
    """The target module is off or not set up for this customer."""


def _require(user, finding, perm):
    if user is None:
        return  # background job
    if not access.has_perm(user, finding.organization_id, perm):
        raise PermissionDenied(f'This needs the {perm} permission for this customer.')


def _locked(finding):
    from .models import Finding
    return Finding.objects.select_for_update().select_related('organization').get(pk=finding.pk)


def finding_url(finding):
    return reverse('threat_exposure:finding_detail', args=[finding.organization_id, finding.pk])


def _description(finding):
    parts = [finding.description.strip()] if finding.description.strip() else []
    if finding.recommended_remediation.strip():
        parts.append('Recommended remediation:\n' + finding.recommended_remediation.strip())
    parts.append(f'From Threat & Exposure finding "{finding.title}" ({finding_url(finding)}). Closing this record '
                 'does not mark the finding remediated: a technician verifies the remediation there.')
    return '\n\n'.join(parts)


def _psa_on(org):
    try:
        from psa.feature_flags import is_psa_enabled_for_client
        return bool(is_psa_enabled_for_client(org))
    except Exception:  # noqa: BLE001 - fail closed
        return False


def _psa_perm(user, org, flag):
    if user is None:
        return True
    from accounts.permission_utils import has_perm_for_org
    return user.is_superuser or has_perm_for_org(user, org, flag)


def can_create(user, org, kind):
    """May `user` create a `kind` record (ticket / project / quote) for `org`
    from a finding? The finding rule plus the target page's own rule."""
    if not access.has_perm(user, org, MANAGE_PERM) or not _psa_on(org):
        return False
    if kind == 'ticket':
        return _psa_perm(user, org, 'tickets_create')
    if kind == 'project':
        from core.feature_gates import feature_on
        return feature_on('projects_enabled')
    if kind == 'quote':
        return _psa_perm(user, org, 'crm_manage_pipeline')
    return False


def _audit_target(user, org, object_type, obj, label, description, finding):
    from audit.models import AuditLog
    AuditLog.log(user=user, action='create', organization=org, object_type=object_type, object_id=obj.pk,
                 object_repr=str(label)[:255], description=description[:1000],
                 extra_data={'event': 'threat_finding_conversion', 'finding_id': finding.pk})


def create_ticket(finding, user=None, *, automated=False):
    """(ticket, created)."""
    _require(user, finding, MANAGE_PERM)
    org = finding.organization
    if not _psa_on(org):
        raise ActionUnavailable('The service desk is off for this customer (or it uses an external PSA).')
    if user is not None and not _psa_perm(user, org, 'tickets_create'):
        raise PermissionDenied("Your role does not include 'tickets_create' for this customer.")
    from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType
    with transaction.atomic():
        locked = _locked(finding)
        if locked.ticket_id:
            return locked.ticket, False
        queue = Queue.objects.filter(is_active=True).first() or Queue.objects.first()
        status = TicketStatus.objects.filter(slug='new').first() or TicketStatus.objects.first()
        priority = (TicketPriority.objects.filter(code=PRIORITY_CODES.get(locked.severity, 'P3')).first()
                    or TicketPriority.objects.first())
        ticket_type = TicketType.objects.filter(is_active=True).first() or TicketType.objects.first()
        if not all([queue, status, priority, ticket_type]):
            raise ActionUnavailable('The service desk has no queue, status, priority or ticket type configured.')
        asset = locked.affected_assets.filter(organization=org).first()
        ticket = Ticket.objects.create(
            organization=org, subject=f'[Security] {locked.title}'[:300], description=_description(locked),
            queue=queue, status=status, priority=priority, ticket_type=ticket_type,
            source='monitoring' if automated else 'manual', created_by=user, updated_by=user,
            related_asset=asset, visibility='staff', client_can_view=False)
        locked.ticket = ticket
        locked.updated_by = user
        locked.save(update_fields=['ticket', 'updated_by', 'updated_at'])
        _audit_target(user, org, 'psa.Ticket', ticket, ticket.ticket_number,
                      f'Created PSA ticket {ticket.ticket_number} from finding "{locked}"', locked)
        audit.record(user, 'update', locked, f'Ticket {ticket.ticket_number} created for the finding'
                     + (' (automated)' if automated else ''), event='threat_finding_ticket_created',
                     extra={'ticket_id': ticket.pk, 'automated': automated})
    finding.ticket = ticket
    return ticket, True


def create_project(finding, user):
    _require(user, finding, MANAGE_PERM)
    org = finding.organization
    if not can_create(user, org, 'project'):
        raise ActionUnavailable('Projects are off, or the service desk is off for this customer.')
    from psa.models import Project
    with transaction.atomic():
        locked = _locked(finding)
        if locked.project_id:
            return locked.project, False
        project = Project.objects.create(
            organization=org, client_org=org, name=locked.title[:200], description=_description(locked),
            status='planning', owner=user, due_date=locked.target_date, budget_amount=locked.estimated_one_time_cost)
        locked.project = project
        locked.updated_by = user
        locked.save(update_fields=['project', 'updated_by', 'updated_at'])
        _audit_target(user, org, 'psa.Project', project, project.name,
                      f'Created PSA project "{project.name}" from finding "{locked}"', locked)
        audit.record(user, 'update', locked, f'Project "{project.name}" created for the finding',
                     event='threat_finding_project_created', extra={'project_id': project.pk})
    return project, True


def create_quote(finding, user):
    _require(user, finding, MANAGE_PERM)
    org = finding.organization
    if not can_create(user, org, 'quote'):
        raise ActionUnavailable('Quotes need the service desk on for this customer and crm_manage_pipeline.')
    from psa.models import Quote, QuoteLineItem
    from tax.document_hooks import default_tax_rate
    with transaction.atomic():
        locked = _locked(finding)
        if locked.quote_id:
            return locked.quote, False
        desc = _description(locked)
        if locked.estimated_monthly_cost is not None:
            desc += f'\n\nEstimated recurring cost: {locked.estimated_monthly_cost} per month.'
        quote = Quote.objects.create(
            organization=org, client_org=org, title=locked.title[:300], description=desc, status='draft',
            created_by=user, tax_rate=default_tax_rate(org), valid_until=timezone.localdate() + timedelta(days=30))
        QuoteLineItem.objects.create(
            quote=quote, description=locked.title[:300], quantity=Decimal('1'),
            unit_price=locked.estimated_one_time_cost if locked.estimated_one_time_cost is not None else Decimal('0'),
            sort_order=0)
        quote.recompute_totals()
        locked.quote = quote
        locked.updated_by = user
        locked.save(update_fields=['quote', 'updated_by', 'updated_at'])
        _audit_target(user, org, 'psa.Quote', quote, quote.quote_number,
                      f'Draft quote {quote.quote_number} created from finding "{locked}"', locked)
        audit.record(user, 'update', locked, f'Draft quote {quote.quote_number} created for the finding',
                     event='threat_finding_quote_created', extra={'quote_id': quote.pk})
    return quote, True


def assignable_technicians(org):
    """MSP staff for the assignment picker (one query: superusers and User
    Type Staff). assign() checks that the chosen technician may work
    findings at this customer."""
    from django.contrib.auth import get_user_model
    from psa.visibility import msp_staff_q
    return list(get_user_model().objects.filter(msp_staff_q(), is_active=True).order_by('username')[:500])


def assign(finding, user, technician):
    _require(user, finding, MANAGE_PERM)
    if technician is not None and not (access.has_perm(technician, finding.organization_id, MANAGE_PERM)
                                       and (technician.is_superuser or access.is_msp_staff(technician))):
        raise ValidationError('Pick a technician who may work findings for this customer.')
    with transaction.atomic():
        locked = _locked(finding)
        before = locked.responsible_technician_id
        locked.responsible_technician = technician
        fields = ['responsible_technician', 'updated_by', 'updated_at']
        if technician is not None and locked.status in ('new', 'under_review', 'confirmed', 'reopened'):
            locked.status = 'assigned'
            fields.append('status')
        locked.updated_by = user
        locked.save(update_fields=fields)
        audit.record(user, 'update', locked, f'Finding assigned to {technician.get_username() if technician else "nobody"}',
                     event='threat_finding_assigned',
                     changes=audit.diff({'technician': before}, {'technician': technician.pk if technician else None}))
    return locked


def schedule_review(finding, user, review_on, note=''):
    _require(user, finding, MANAGE_PERM)
    with transaction.atomic():
        locked = _locked(finding)
        before = locked.review_on
        locked.review_on = review_on
        fields = ['review_on', 'updated_by', 'updated_at']
        if locked.status == 'new':
            locked.status = 'under_review'
            fields.append('status')
        locked.updated_by = user
        locked.save(update_fields=fields)
        audit.record(user, 'update', locked, f'Review scheduled for {review_on:%Y-%m-%d}' + (f': {note}' if note else ''),
                     event='threat_finding_review_scheduled',
                     changes=audit.diff({'review_on': str(before) if before else None}, {'review_on': str(review_on)}))
    return locked


def set_status(finding, user, status, note=''):
    """A person's status change. Remediated needs verify(); accepted risk
    needs accept_risk(); false positive stops the finding counting, so it
    needs threat_resolve_findings and a reason."""
    if status not in MANUAL_STATUSES:
        raise ValidationError('Use "Verify remediation" or "Accept risk" for that status.')
    _require(user, finding, RESOLVE_PERM if status == 'false_positive' else MANAGE_PERM)
    if status == 'false_positive' and not note.strip():
        raise ValidationError('Record why the finding is a false positive.')
    with transaction.atomic():
        locked = _locked(finding)
        before = locked.status
        if before == status:
            return locked
        locked.status = status
        fields = ['status', 'updated_by', 'updated_at']
        if status == 'false_positive':
            locked.resolved_at = timezone.now()
            locked.resolution_evidence = note.strip()
            fields += ['resolved_at', 'resolution_evidence']
        elif before in TERMINAL:
            locked.resolved_at = None
            fields.append('resolved_at')
        locked.updated_by = user
        locked.save(update_fields=fields)
        audit.record(user, 'update', locked, f'Finding status {before} -> {status}' + (f': {note}' if note else ''),
                     event='threat_finding_status_changed', changes=audit.diff({'status': before}, {'status': status}))
    if status == 'false_positive' or before in TERMINAL:
        _queue_recalc(locked, user, 'finding status changed')
    return locked


def request_customer_approval(finding, user, note):
    """Record that the customer's approval was requested (the decision
    workflow itself is 118.22)."""
    _require(user, finding, MANAGE_PERM)
    if not (note or '').strip():
        raise ValidationError('Describe what the customer is asked to approve.')
    with transaction.atomic():
        locked = _locked(finding)
        before = locked.status
        locked.customer_approval_requested_at = timezone.now()
        locked.customer_approval_requested_by = user
        locked.customer_approval_note = note.strip()
        fields = ['customer_approval_requested_at', 'customer_approval_requested_by', 'customer_approval_note',
                  'updated_by', 'updated_at']
        if locked.status not in TERMINAL and locked.status != 'accepted_risk':
            locked.status = 'awaiting_customer'
            fields.append('status')
        locked.updated_by = user
        locked.save(update_fields=fields)
        audit.record(user, 'update', locked, 'Customer approval requested: ' + note.strip()[:500],
                     event='threat_finding_approval_requested', extra={'from': before})
    return locked


def _exception_for(locked, user, decision, data):
    from .models import RiskException
    exc = RiskException(
        organization=locked.organization, finding=locked, identified_risk=locked.title[:255],
        business_impact=data.get('business_impact') or locked.business_impact,
        recommended_remediation=locked.recommended_remediation, estimated_cost=locked.estimated_one_time_cost,
        decision=decision, compensating_controls=data.get('compensating_controls', ''),
        customer_representative_name=data.get('customer_representative_name', ''),
        technician=user, expires_on=data.get('expires_on'), next_review_on=data.get('next_review_on'),
        correspondence=data.get('note', ''), created_by=user, updated_by=user)
    if decision == 'accepted_risk':
        exc.accepted_on = timezone.localdate()
    exc.full_clean()
    exc.save()
    assets = list(locked.affected_assets.all())
    if assets:
        exc.affected_assets.add(*assets)
    return exc


def document_exception(finding, user, data):
    """A RiskException awaiting approval (118.22 decides it)."""
    _require(user, finding, MANAGE_PERM)
    if not (data.get('note') or data.get('compensating_controls') or '').strip():
        raise ValidationError('Describe the exception (reason or compensating controls).')
    with transaction.atomic():
        locked = _locked(finding)
        exc = _exception_for(locked, user, 'pending_approval', data)
        audit.record(user, 'create', exc, f'Exception documented for finding "{locked.title}" (awaiting approval)',
                     organization=locked.organization, event='threat_finding_exception_documented',
                     extra={'finding_id': locked.pk})
    return exc


def accept_risk(finding, user, data):
    """Formally accept the risk: a RiskException with decision accepted risk
    and an expiry. The technical contribution is kept (scenario 3): the
    finding keeps counting in the engine, a linked control keeps its state."""
    _require(user, finding, ACCEPT_PERM)
    if not access.feature_enabled('risk_acceptance_enabled'):
        raise ActionUnavailable('Risk acceptance is turned off in the module settings.')
    if not data.get('expires_on'):
        raise ValidationError('Every accepted risk expires: set an expiry date.')
    if not (data.get('note') or '').strip():
        raise ValidationError('Record why the risk is accepted.')
    with transaction.atomic():
        locked = _locked(finding)
        if locked.status in TERMINAL:
            raise ValidationError('This finding is closed.')
        exc = _exception_for(locked, user, 'accepted_risk', data)
        before = locked.status
        locked.status = 'accepted_risk'
        locked.updated_by = user
        locked.save(update_fields=['status', 'updated_by', 'updated_at'])
        if locked.control_assessment_id:
            from .models import ControlAssessment
            ControlAssessment.objects.filter(pk=locked.control_assessment_id, organization=locked.organization).update(
                accepted_risk=True, exception=exc, updated_at=timezone.now())
        audit.record(user, 'create', exc, f'Risk accepted for finding "{locked.title}" until {exc.expires_on}',
                     organization=locked.organization, event='threat_finding_risk_accepted',
                     extra={'finding_id': locked.pk, 'from': before})
    _queue_recalc(locked, user, 'risk accepted')
    return exc


def attach_evidence(finding, user, *, note='', upload=None):
    """An observation linked to the finding, with an optional private file
    (files.Attachment, entity type ``threat_finding``)."""
    _require(user, finding, 'threat_manage_evidence')
    if upload is None and not (note or '').strip():
        raise ValidationError('Add a note or a file.')
    from .models import Observation
    attachment = None
    if upload is not None:
        from files.models import Attachment
        from files.upload_rules import check_file
        content = upload.read()
        problem = check_file(upload.name, content, getattr(upload, 'content_type', '') or '')
        if problem:
            raise ValidationError(f'File refused: {problem}.')
        upload.seek(0)
        attachment = Attachment(organization=finding.organization, entity_type='threat_finding', entity_id=finding.pk,
                                file=upload, original_filename=upload.name[:255], file_size=len(content),
                                content_type=(getattr(upload, 'content_type', '') or 'application/octet-stream')[:100],
                                uploaded_by=user, description=(note or '')[:2000])
        attachment.save()
    with transaction.atomic():
        locked = _locked(finding)
        obs = Observation.objects.create(
            organization=locked.organization, control=locked.control, control_assessment=locked.control_assessment,
            external_service=locked.external_service, source='manual', raw_status='Evidence attached to a finding',
            normalized_status='unknown', confidence=50, attachment=attachment, note=(note or '')[:2000],
            evidence_reference=finding_url(locked), created_by=user, updated_by=user)
        locked.observations.add(obs)
        audit.record(user, 'update', locked, 'Evidence attached to the finding'
                     + (f': {attachment.original_filename}' if attachment else ''),
                     event='threat_finding_evidence_attached', extra={'observation_id': obs.pk,
                                                                     'attachment_id': attachment.pk if attachment else None})
    return obs


def condition_present(finding):
    """True when the source still shows the condition of a generated finding
    (control gap, override, candidate, detection); None for manual findings."""
    if finding.origin == 'manual':
        return None
    from . import findings_generate
    present, _cleared = findings_generate.conditions(finding.organization)
    return finding.dedup_key in present


def verify(finding, user, evidence):
    """Mark the remediation verified (status Remediated). Needs
    threat_resolve_findings and resolution evidence; a mirrored or generated
    finding only once its source no longer shows the condition."""
    if user is None:
        raise PermissionDenied('Verification is a technician decision.')
    _require(user, finding, RESOLVE_PERM)
    if not (evidence or '').strip():
        raise ValidationError('Record the evidence that the remediation works.')
    if finding.status in TERMINAL:
        raise ValidationError('This finding is already closed.')
    if finding.origin in MIRROR_ORIGINS or finding.origin == 'candidate':
        from . import recalc
        recalc.recalculate(finding.organization)  # the latest stored answers, not an old result
        if condition_present(finding):
            raise ValidationError('The source still shows this condition. Fix it and update the assessment '
                                  '(or refresh the synced data) first, then verify.')
    now = timezone.now()
    with transaction.atomic():
        locked = _locked(finding)
        before = locked.status
        locked.status = 'remediated'
        locked.verified_at = now
        locked.verified_by = user
        locked.resolved_at = now
        locked.resolution_evidence = evidence.strip()
        locked.updated_by = user
        locked.clean()
        locked.save(update_fields=['status', 'verified_at', 'verified_by', 'resolved_at', 'resolution_evidence',
                                   'updated_by', 'updated_at'])
        audit.record(user, 'update', locked, f'Remediation verified: {locked.title}', event='threat_finding_verified',
                     extra={'from': before, 'evidence': evidence.strip()[:500]})
    _queue_recalc(locked, user, 'finding remediation verified')
    return locked


def _queue_recalc(finding, user, reason):
    from . import recalc
    recalc.request(finding.organization, reason=reason, user=user)
