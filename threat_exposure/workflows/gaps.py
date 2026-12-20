"""119.16 Documentation gaps and the verification queue (spec section 19).

Detection (`detect(org)`) finds the missing information that keeps a threat
assessment from being accurate, from stored rows only (no outside call), with
a fixed number of queries per customer whatever its size:

    firmware_without_version     network device documented without a firmware version
    os_without_build             computer or server with an OS but no version / build
    server_without_patch_info    server with no patch information from any source
    application_without_version  installed software / service observed without a version
    unknown_endpoint_protection  computer or server with no endpoint protection record
    missing_rmm_association      computer or server not linked to an RMM device (customer has RMM devices)
    missing_provider_mapping     an RMM is connected but no device of it belongs to the customer
    stale_inventory              current inventory past its freshness, per source
    unverified_exposure          internet-facing service never verified, or not for 180 days
    conflicting_controls         an open control evidence conflict (118.24)
    unknown_backup_version       backup system without a product, or whose product has no observed version
    missing_technician           affected item, or internet-facing service, with no responsible technician

Each finding is one open `DocumentationGap` (upserted; resolved automatically
when the condition clears; a dismissed gap is not re-raised for the same
target). Gaps never make a customer look safer: `coverage(org_id)` states the
effect (coverage / confidence / provisional) and the MSP-wide page ranks
customers with unknowns as "Incomplete", never as clean.

Actions (each audited, permission-checked, row-locked):
    resolve(gap, user, note, value='')   value fills the documented field inline (firmware / OS version)
    dismiss(gap, user, reason)
    create_task(gap, user, assignee=None, due_on=None)   a documentation task in the verification queue
    create_ticket(gap, user)              a PSA ticket (through remediation.new_ticket)
    task_action(task, user, action, result='')   start / complete / dismiss a verification task
"""
from __future__ import annotations

from datetime import timedelta

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .. import access, audit
from . import impact

VIEW_PERM = access.INTEL_IMPACT_PERM          # threat_view_details
EDIT_PERM = 'threat_manage_evidence'          # resolve inline, tasks
TICKET_PERM = 'threat_manage_findings'
SWITCH = 'intel_impact_enabled'

NETWORK_TYPES = ('firewall', 'gateway', 'router', 'switch', 'wireless_ap', 'wireless_controller', 'load_balancer',
                 'modem', 'bridge', 'vpn', 'voip_gateway', 'nas', 'nvr')
COMPUTER_TYPES = ('server', 'workstation', 'desktop', 'laptop')
VERIFY_AFTER_DAYS = 180
PER_RULE_LIMIT = 500

# rule key -> (label, severity, coverage effect)
RULES = {
    'firmware_without_version': ('Network device without a firmware version', 'high', 'coverage'),
    'os_without_build': ('Operating system without a version or build', 'medium', 'confidence'),
    'server_without_patch_info': ('Server without patch information', 'medium', 'provisional'),
    'application_without_version': ('Application without a version', 'medium', 'confidence'),
    'unknown_endpoint_protection': ('Endpoint protection unknown', 'medium', 'coverage'),
    'missing_rmm_association': ('Not linked to an RMM device', 'low', 'coverage'),
    'missing_provider_mapping': ('No RMM devices mapped to this customer', 'medium', 'coverage'),
    'stale_inventory': ('Stale inventory', 'medium', 'provisional'),
    'unverified_exposure': ('Internet-facing service not verified', 'medium', 'confidence'),
    'conflicting_controls': ('Conflicting security control information', 'high', 'confidence'),
    'unknown_backup_version': ('Backup software or version unknown', 'low', 'confidence'),
    'missing_technician': ('No responsible technician', 'medium', 'none'),
}
INLINE_FIELDS = {'firmware_without_version': 'firmware_version', 'os_without_build': 'os_version'}
EFFECT_LABELS = {'coverage': 'Lowers intelligence coverage', 'confidence': 'Lowers evidence confidence',
                 'provisional': 'Keeps results provisional', 'none': 'Informational'}


def enabled():
    return access.intel_feature_enabled(SWITCH)


def _require(user, org_id, perm):
    if user is not None and not access.has_perm(user, org_id, perm):
        raise PermissionDenied(f'This needs the {perm} permission for this customer.')


# --- detection ---------------------------------------------------------------------------------------------------

def _ct(model):
    return ContentType.objects.get_for_model(model).pk


def _found(rule, obj=None, label='', detail='', ct=None):
    return {'rule_key': rule, 'ct': ct if ct is not None else (_ct(type(obj)) if obj is not None else None),
            'obj_id': getattr(obj, 'pk', None), 'label': (label or str(obj or ''))[:200], 'detail': detail[:2000]}


def _asset_rules(org_id, now):
    from assets.models import Asset
    from integrations.models import RMMDevice

    from ..models import EndpointProtectionState, InventoryObservation as IO
    out = []
    live = Asset.objects.filter(organization_id=org_id, replaced_by__isnull=True)
    cur = IO.objects.filter(organization_id=org_id, is_current=True, asset__isnull=False)
    fw_known = set(cur.filter(kind='firmware').exclude(normalized_version='', version_reported='')
                   .values_list('asset_id', flat=True))
    for a in live.filter(asset_type__in=NETWORK_TYPES, firmware_version='').only('pk', 'name')[:PER_RULE_LIMIT]:
        if a.pk not in fw_known:
            out.append(_found('firmware_without_version', a, a.name,
                              'Firmware advisories cannot be matched to this device until its firmware version '
                              'is documented or synced.'))
    os_known = set(cur.filter(kind='os').exclude(normalized_version='', version_reported='', build='')
                   .values_list('asset_id', flat=True))
    for a in (live.filter(asset_type__in=COMPUTER_TYPES, os_version='').exclude(os_name='')
              .only('pk', 'name', 'os_name')[:PER_RULE_LIMIT]):
        if a.pk not in os_known:
            out.append(_found('os_without_build', a, a.name,
                              f'{a.os_name} is documented without a version or build, so operating system '
                              'advisories stay unconfirmed.'))
    patched = set(IO.objects.filter(organization_id=org_id, is_current=True,
                                    kind__in=('patch_installed', 'patch_missing'))
                  .filter(Q(asset__isnull=False) | Q(asset_identity__primary_asset__isnull=False))
                  .values_list('asset_id', 'asset_identity__primary_asset_id'))
    patched_ids = {x for pair in patched for x in pair if x}
    for a in live.filter(asset_type='server').only('pk', 'name')[:PER_RULE_LIMIT]:
        if a.pk not in patched_ids:
            out.append(_found('server_without_patch_info', a, a.name,
                              'No source reports installed or missing security updates for this server '
                              '(e.g. its web server or operating system patch level).'))
    protected = set(EndpointProtectionState.objects.filter(organization_id=org_id, asset__isnull=False)
                    .values_list('asset_id', flat=True))
    computers = list(live.filter(asset_type__in=COMPUTER_TYPES).only('pk', 'name')[:PER_RULE_LIMIT * 2])
    for a in computers:
        if a.pk not in protected:
            out.append(_found('unknown_endpoint_protection', a, a.name,
                              'No antivirus or EDR record exists for this endpoint.'))
    devices = RMMDevice.objects.filter(organization_id=org_id)
    if devices.exists():
        linked = set(devices.filter(linked_asset__isnull=False).values_list('linked_asset_id', flat=True))
        for a in computers[:PER_RULE_LIMIT]:
            if a.pk not in linked:
                out.append(_found('missing_rmm_association', a, a.name,
                                  'Synced software and patch facts cannot reach this asset until it is linked to '
                                  'its RMM device.'))
    else:
        from integrations.models import RMMConnection
        if RMMConnection.objects.filter(sync_enabled=True).exists() and computers:
            from core.models import Organization
            org = Organization.objects.only('pk', 'name').get(pk=org_id)
            out.append(_found('missing_provider_mapping', org, org.name,
                              'An RMM is connected, but none of its devices belongs to this customer: map the '
                              'customer in the RMM integration.'))
    return out


def _inventory_rules(org_id, now):
    from django.db.models import Count

    from ..models import InventoryObservation as IO
    out = []
    cur = IO.objects.filter(organization_id=org_id, is_current=True)
    ct = _ct(IO)
    for o in (cur.filter(kind__in=('software', 'service'), version_reported='', normalized_version='')
              .only('pk', 'product_reported', 'subject_label', 'asset_id')[:PER_RULE_LIMIT]):
        out.append(_found('application_without_version', o, f'{o.product_reported or "Application"}'
                          + (f' on {o.subject_label}' if o.subject_label else ''),
                          'Version-specific advisories cannot be confirmed or ruled out for this application.',
                          ct=ct))
    stale = (cur.filter(fresh_until__isnull=False, fresh_until__lte=now).order_by()
             .values('adapter_key', 'source_label').annotate(n=Count('pk')))
    for row in stale:
        src = row['source_label'] or row['adapter_key'] or 'Manual documentation'
        out.append({'rule_key': 'stale_inventory', 'ct': None, 'obj_id': None, 'label': src[:200],
                    'detail': f'{row["n"]} observation(s) from {src} are past their freshness: refresh the source '
                              'or confirm the facts. Stale facts are never read as current.'})
    return out


def _service_rules(org_id, now):
    from ..models import ExternalService
    out = []
    svcs = ExternalService.objects.filter(organization_id=org_id, is_archived=False, exposure='internet_facing')
    cutoff = now - timedelta(days=VERIFY_AFTER_DAYS)
    for s in svcs.filter(Q(last_verified_at__isnull=True) | Q(last_verified_at__lt=cutoff)) \
            .only('pk', 'name', 'last_verified_at')[:PER_RULE_LIMIT]:
        out.append(_found('unverified_exposure', s, s.name,
                          'Never verified.' if s.last_verified_at is None else
                          f'Last verified {s.last_verified_at:%Y-%m-%d}.'))
    for s in svcs.filter(responsible_technician__isnull=True).only('pk', 'name')[:PER_RULE_LIMIT]:
        out.append(_found('missing_technician', s, s.name, 'Internet-facing service with no responsible '
                                                           'technician.'))
    return out


def _other_rules(org_id, now):
    from ..models import BackupSystemRecord, InventoryObservation as IO, ObservationConflict
    out = []
    for c in (ObservationConflict.objects.filter(organization_id=org_id, status='open')
              .select_related('control').only('pk', 'summary', 'control__title')[:PER_RULE_LIMIT]):
        out.append(_found('conflicting_controls', c, f'{c.control.title}'[:200], c.summary or
                          'Sources disagree about this control.'))
    versioned = [p.lower() for p in IO.objects.filter(organization_id=org_id, is_current=True,
                                                      kind__in=('software', 'service'))
                 .exclude(version_reported='', normalized_version='')
                 .values_list('product_reported', flat=True).distinct()[:5000] if p]
    for b in BackupSystemRecord.objects.filter(organization_id=org_id).only('pk', 'name', 'backup_product',
                                                                             'asset_id')[:PER_RULE_LIMIT]:
        product = (b.backup_product or '').strip()
        if not product:
            out.append(_found('unknown_backup_version', b, b.name or str(b), 'No backup product is documented.'))
        elif not any(product.lower() in v or v in product.lower() for v in versioned):
            out.append(_found('unknown_backup_version', b, b.name or product,
                              f'{product}: no version is documented or synced.'))
    # Affected items nobody owns (spec 17.07 / 19.13).
    rows = (impact.affected([org_id]).filter(Q(finding__isnull=True) | Q(finding__responsible_technician__isnull=True))
            .filter(Q(external_service__isnull=True) | Q(external_service__responsible_technician__isnull=True))
            .select_related('threat').only('pk', 'inventory_label', 'threat__canonical_key')[:PER_RULE_LIMIT])
    from ..models import AdvisoryMatch
    ct = _ct(AdvisoryMatch)
    for m in rows:
        out.append(_found('missing_technician', m, f'{m.threat.canonical_key} on {m.inventory_label}'[:200],
                          'An affected item has no responsible technician.', ct=ct))
    return out


def detect(org, now=None, user=None):
    """Upsert the customer's open gaps; resolve the cleared ones. Returns
    {'opened', 'kept', 'resolved'}."""
    from ..models import DocumentationGap
    now = now or timezone.now()
    org_id = getattr(org, 'pk', org)
    found = _asset_rules(org_id, now) + _inventory_rules(org_id, now) + _service_rules(org_id, now) \
        + _other_rules(org_id, now)
    key = lambda d: (d['rule_key'], d['ct'], d['obj_id'], d['label'] if d['obj_id'] is None else '')  # noqa: E731
    wanted = {key(d): d for d in found}
    existing = list(DocumentationGap.objects.filter(organization_id=org_id, status__in=('open', 'dismissed'))
                    .only('pk', 'rule_key', 'target_content_type_id', 'target_object_id', 'target_label', 'status'))
    have = {}
    dismissed = set()
    for g in existing:
        k = (g.rule_key, g.target_content_type_id, g.target_object_id, g.target_label if g.target_object_id is None
             else '')
        (dismissed.add(k) if g.status == 'dismissed' else have.setdefault(k, g))
    opened = kept = resolved = 0
    with transaction.atomic():
        new = []
        for k, d in wanted.items():
            if k in dismissed:
                continue
            g = have.get(k)
            label, sev, effect = RULES[d['rule_key']]
            if g is not None:
                kept += 1
                continue
            new.append(DocumentationGap(
                organization_id=org_id, rule_key=d['rule_key'], target_content_type_id=d['ct'],
                target_object_id=d['obj_id'], target_label=d['label'], severity=sev, coverage_effect=effect,
                detail=d['detail'], last_detected_at=now))
        DocumentationGap.objects.bulk_create(new, batch_size=200)
        opened = len(new)
        keep_ids = [g.pk for k, g in have.items() if k in wanted]
        DocumentationGap.objects.filter(pk__in=keep_ids).update(last_detected_at=now)
        gone = [g.pk for k, g in have.items() if k not in wanted]
        if gone:
            resolved = DocumentationGap.objects.filter(pk__in=gone).update(status='resolved', resolved_at=now,
                                                                            resolved_by=None)
    return {'opened': opened, 'kept': kept, 'resolved': resolved}


def detect_all(write=lambda m: None, org_ids=None):
    """Every customer with inventory, documentation or matches (the scheduled pass)."""
    from core.models import Organization
    qs = Organization.objects.filter(is_active=True) if hasattr(Organization, 'is_active') else \
        Organization.objects.all()
    if org_ids is not None:
        qs = qs.filter(pk__in=org_ids)
    totals = {'opened': 0, 'kept': 0, 'resolved': 0, 'customers': 0}
    for org_id in qs.values_list('pk', flat=True).order_by('pk'):
        r = detect(org_id)
        totals['customers'] += 1
        for k in ('opened', 'kept', 'resolved'):
            totals[k] += r[k]
    msg = (f'documentation gaps: {totals["customers"]} customer(s), {totals["opened"]} new, {totals["kept"]} still '
           f'open, {totals["resolved"]} resolved')
    write(msg)
    return msg


# --- effect on coverage and confidence ---------------------------------------------------------------------------

def coverage(org_ids):
    """{org_id: {'open', 'high', 'coverage', 'confidence', 'provisional', 'state'}} for the given customers.
    state: 'complete' (no open gap), 'incomplete' (gaps lower coverage or keep results provisional) or
    'reduced_confidence'. Never 'complete' while a coverage gap is open (spec 19.17)."""
    from django.db.models import Count

    from ..models import DocumentationGap
    qs = DocumentationGap.objects.filter(status='open')
    if org_ids is not None:
        qs = qs.filter(organization_id__in=org_ids)
    out = {}
    for row in (qs.order_by().values('organization_id')
                .annotate(open=Count('pk'), high=Count('pk', filter=Q(severity='high')),
                          coverage=Count('pk', filter=Q(coverage_effect='coverage')),
                          confidence=Count('pk', filter=Q(coverage_effect='confidence')),
                          provisional=Count('pk', filter=Q(coverage_effect='provisional')))):
        org_id = row.pop('organization_id')
        row['state'] = ('incomplete' if row['coverage'] or row['provisional'] else
                        'reduced_confidence' if row['confidence'] else 'complete')
        out[org_id] = row
    return out


def coverage_for(org_id):
    return coverage([org_id]).get(org_id, {'open': 0, 'high': 0, 'coverage': 0, 'confidence': 0, 'provisional': 0,
                                           'state': 'complete'})


# --- actions ------------------------------------------------------------------------------------------------------

def _locked(gap):
    from ..models import DocumentationGap
    return DocumentationGap.objects.select_for_update().select_related('organization').get(pk=gap.pk)


def resolve(gap, user, note='', value=''):
    """Mark resolved; `value` fills the documented field (firmware / OS version)
    of the target asset inline. Detection re-raises it if the information is
    still missing."""
    _require(user, gap.organization_id, EDIT_PERM)
    value = (value or '').strip()[:100]
    if not value and not (note or '').strip():
        raise ValidationError('Enter the missing value or a note on how it was resolved.')
    with transaction.atomic():
        g = _locked(gap)
        if g.status != 'open':
            raise ValidationError('This gap is not open.')
        changes = {}
        if value:
            field = INLINE_FIELDS.get(g.rule_key)
            if not field:
                raise ValidationError('This gap cannot be filled inline; resolve it with a note.')
            from assets.models import Asset
            asset = Asset.objects.select_for_update().filter(pk=g.target_object_id,
                                                             organization_id=g.organization_id).first()
            if asset is None:
                raise ValidationError('The asset no longer exists.')
            changes = audit.diff({field: getattr(asset, field)}, {field: value})
            setattr(asset, field, value)
            asset.save(update_fields=[field, 'updated_at'])
        g.status = 'resolved'
        g.resolved_by = user
        g.resolved_at = timezone.now()
        g.detail = (g.detail + ('\n\nResolved: ' + note.strip() if (note or '').strip() else ''))[:4000]
        g.updated_by = user
        g.save(update_fields=['status', 'resolved_by', 'resolved_at', 'detail', 'updated_by', 'updated_at'])
        audit.record(user, 'update', g, f'Documentation gap resolved: {g}', event='threat_intel_gap_resolved',
                     changes=changes, extra={'note': (note or '')[:500]})
    return g


def dismiss(gap, user, reason):
    _require(user, gap.organization_id, EDIT_PERM)
    if not (reason or '').strip():
        raise ValidationError('A dismissal needs a reason.')
    with transaction.atomic():
        g = _locked(gap)
        if g.status != 'open':
            raise ValidationError('This gap is not open.')
        g.status = 'dismissed'
        g.resolved_by = user
        g.resolved_at = timezone.now()
        g.detail = (g.detail + '\n\nDismissed: ' + reason.strip())[:4000]
        g.updated_by = user
        g.save(update_fields=['status', 'resolved_by', 'resolved_at', 'detail', 'updated_by', 'updated_at'])
        audit.record(user, 'update', g, f'Documentation gap dismissed: {g}', event='threat_intel_gap_dismissed',
                     extra={'reason': reason.strip()[:500]})
    return g


def create_task(gap, user, assignee=None, due_on=None):
    """A documentation task in the verification queue (one per gap)."""
    from ..models import VerificationTask
    _require(user, gap.organization_id, EDIT_PERM)
    if assignee is not None and not (access.has_perm(assignee, gap.organization_id, EDIT_PERM)
                                     and (assignee.is_superuser or access.is_msp_staff(assignee))):
        raise ValidationError('Pick a technician who may work this customer.')
    with transaction.atomic():
        g = _locked(gap)
        if g.verification_task_id:
            return g.verification_task, False
        label = RULES.get(g.rule_key, (g.rule_key,))[0]
        task = VerificationTask.objects.create(
            organization_id=g.organization_id, rule_key=f'gap:{g.rule_key}'[:60],
            title=f'{label}: {g.target_label}'[:200], detail=g.detail,
            target_content_type_id=g.target_content_type_id, target_object_id=g.target_object_id,
            assigned_to=assignee, due_on=due_on, created_by=user, updated_by=user)
        g.verification_task = task
        g.save(update_fields=['verification_task', 'updated_at'])
        audit.record(user, 'create', task, f'Documentation task created for gap "{g}"',
                     event='threat_intel_gap_task', extra={'gap_id': g.pk})
    return task, True


def create_ticket(gap, user):
    from .. import remediation
    _require(user, gap.organization_id, TICKET_PERM)
    org = gap.organization
    if not remediation._psa_on(org):
        raise remediation.ActionUnavailable('The service desk is off for this customer (or it uses an external '
                                            'PSA).')
    if user is not None and not remediation._psa_perm(user, org, 'tickets_create'):
        raise PermissionDenied("Your role does not include 'tickets_create' for this customer.")
    with transaction.atomic():
        g = _locked(gap)
        if g.ticket_id:
            return g.ticket, False
        label = RULES.get(g.rule_key, (g.rule_key,))[0]
        asset = None
        if g.target_content_type_id and g.target_object_id:
            from assets.models import Asset
            if g.target_content_type_id == _ct(Asset):
                asset = Asset.objects.filter(pk=g.target_object_id, organization=org).first()
        ticket = remediation.new_ticket(
            org, subject=f'[Documentation] {label}: {g.target_label}',
            description=f'{g.detail}\n\nThreat & Exposure documentation gap ({EFFECT_LABELS.get(g.coverage_effect)}). '
                        'Record the missing information; the gap closes at the next detection run.',
            severity=g.severity, user=user, asset=asset)
        g.ticket = ticket
        g.save(update_fields=['ticket', 'updated_at'])
        audit.record(user, 'update', g, f'Ticket {ticket.ticket_number} created for documentation gap "{g}"',
                     event='threat_intel_gap_ticket', extra={'ticket_id': ticket.pk})
    return ticket, True


TASK_ACTIONS = ('start', 'complete', 'dismiss')


def task_action(task, user, action, result=''):
    from ..models import VerificationTask
    _require(user, task.organization_id, EDIT_PERM)
    if action not in TASK_ACTIONS:
        raise ValidationError('Unknown action.')
    if action in ('complete', 'dismiss') and not (result or '').strip():
        raise ValidationError('Record what was verified or why the task is dismissed.')
    with transaction.atomic():
        t = VerificationTask.objects.select_for_update().get(pk=task.pk)
        if t.status in ('done', 'dismissed'):
            raise ValidationError('This task is closed.')
        before = t.status
        t.status = {'start': 'in_progress', 'complete': 'done', 'dismiss': 'dismissed'}[action]
        fields = ['status', 'updated_by', 'updated_at']
        if action == 'start' and t.assigned_to_id is None:
            t.assigned_to = user
            fields.append('assigned_to')
        if action != 'start':
            t.resolved_by, t.resolved_at, t.result = user, timezone.now(), result.strip()[:4000]
            fields += ['resolved_by', 'resolved_at', 'result']
        t.updated_by = user
        t.save(update_fields=fields)
        audit.record(user, 'update', t, f'Verification task {action}: {t.title}', event='threat_intel_task',
                     changes=audit.diff({'status': before}, {'status': t.status}))
    return t


def run_with_inventory(write=print, **options):
    """The ti_inventory task (jobs.TI_RUNNERS): the opt-in Microsoft 365
    security refresh (119.24), the 119.5 inventory refresh,
    then gap detection for every customer (119.16), so gaps follow the
    inventory they are derived from."""
    from ..inventory import m365_refresh, runner
    try:
        m365_refresh.refresh_due(write)       # 119.24: opt-in, off by default
    except Exception as exc:  # noqa: BLE001 - the inventory run never depends on Microsoft answering
        import logging
        logging.getLogger(__name__).warning('Microsoft 365 security refresh failed: %s', type(exc).__name__)
    first = runner.run(write, **options)
    try:
        second = detect_all(write, org_ids=options.get('org_ids'))
    except Exception as exc:  # noqa: BLE001 - the inventory result stands; the next run retries
        import logging
        logging.getLogger(__name__).exception('documentation gap detection failed')
        second = f'documentation gaps: failed ({type(exc).__name__})'
        write(second)
    return f'{first}; {second}'
