import json
import logging

from django.contrib import messages
from audit.guard import audited_export
from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from accounts.permission_utils import require_perm_any_org, user_has_perm_any_org

from . import ingest as ingest_mod
from .access import MANAGE, VIEW, allowed_orgs, can_act_on, has_global_reach, visible
from .alerts import evaluate_connection
from .forms import (AssetCoverageForm, BackupAlertPolicyForm, BackupConnectionForm, GroupMappingForm,
                    ManualSystemForm, ProtectedSystemForm, RestoreTestForm)
from .health import BADGE, LABEL, age_text, connection_freshness, job_rows
from .models import (ALERT_ACK, ALERT_RESOLVED, BackupAlert, BackupAlertPolicy, BackupConnection, BackupJob,
                     ProtectedSystem, RestoreTest)
from .recording import poll_connection
from .summary import customer_summary, customers_with_data
from audit.guard import audited_change

logger = logging.getLogger('backup_monitoring')


def _can_manage_any(user):
    return user_has_perm_any_org(user, MANAGE)


def _ctx(request, **extra):
    extra.setdefault('can_manage', _can_manage_any(request.user))
    return extra


# --------------------------------------------------------------------------
# Dashboard / customer / job
# --------------------------------------------------------------------------


def _back(request, fallback='backup_monitoring:alert_list'):
    """The POSTed `next` if it is a page on this site, else `fallback`."""
    target = request.POST.get('next') or ''
    if target and '\\' not in target and url_has_allowed_host_and_scheme(
            target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return target
    return fallback


@login_required
@require_perm_any_org(VIEW)
def dashboard(request):
    orgs = allowed_orgs(request.user)
    wanted = request.GET.get('customer') or ''
    current = getattr(request, 'current_organization', None)
    if wanted.isdigit():
        orgs = orgs.filter(pk=int(wanted))
    elif wanted == 'all':
        pass
    elif current is not None:
        orgs = orgs.filter(pk=current.pk)
    summaries = [customer_summary(o) for o in customers_with_data(orgs)]
    if has_global_reach(request.user) and not wanted.isdigit() and (wanted == 'all' or current is None):
        unmapped = customer_summary(None)
        if unmapped['jobs_total'] or unmapped['repos'] or unmapped['open_alerts']:
            summaries.append(unmapped)
    summaries.sort(key=lambda s: -{'failed': 5, 'missed': 4, 'stale': 3, 'warning': 2, 'unknown': 1,
                                   'ok': 0}[s['state']])
    return render(request, 'backup_monitoring/dashboard.html', _ctx(
        request, summaries=summaries, filtered=bool(wanted.isdigit() or (current and wanted != 'all'))))


@login_required
@require_perm_any_org(VIEW)
def customer_detail(request, org_id):
    if org_id == 0:
        if not has_global_reach(request.user):
            raise Http404()
        org = None
    else:
        org = get_object_or_404(allowed_orgs(request.user), pk=org_id)
    s = customer_summary(org)
    alerts = BackupAlert.objects.filter(organization=org, status__in=['open', 'acknowledged']) \
        .select_related('connection', 'job')[:50]
    return render(request, 'backup_monitoring/customer_detail.html', _ctx(
        request, s=s, org=org, alerts=alerts, badge=BADGE[s['state']], label=LABEL[s['state']],
        can_manage_here=can_act_on(request.user, org.pk if org else None)))


@login_required
@require_perm_any_org(VIEW)
def job_detail(request, pk):
    job = get_object_or_404(
        BackupJob.objects.select_related('connection', 'organization', 'system').filter(visible(request.user)),
        pk=pk)
    row = job_rows([job])[0]
    runs = job.runs.order_by('-started_at')[:100]
    return render(request, 'backup_monitoring/job_detail.html', _ctx(
        request, job=job, row=row, runs=runs, alerts=job.alerts.filter(status__in=['open', 'acknowledged'])))


# --------------------------------------------------------------------------
# Alerts
# --------------------------------------------------------------------------

@login_required
@require_perm_any_org(VIEW)
def alert_list(request):
    qs = BackupAlert.objects.filter(visible(request.user)).select_related(
        'organization', 'connection', 'job', 'ticket')
    show = request.GET.get('show', 'live')
    if show == 'live':
        qs = qs.filter(status__in=['open', 'acknowledged'])
    manage_ids = set(allowed_orgs(request.user, MANAGE).values_list('pk', flat=True))
    global_manage = has_global_reach(request.user, MANAGE)
    alerts = list(qs.order_by('-last_seen_at')[:300])
    for a in alerts:
        a.can_act = global_manage if a.organization_id is None else a.organization_id in manage_ids
    return render(request, 'backup_monitoring/alert_list.html', _ctx(request, alerts=alerts, show=show))


@login_required
@require_perm_any_org(MANAGE)
@require_POST
def alert_decide(request, pk):
    alert = get_object_or_404(BackupAlert.objects.filter(visible(request.user, MANAGE)), pk=pk)
    decision = request.POST.get('decision')
    now = timezone.now()
    if decision == 'acknowledge' and alert.status == 'open':
        alert.status, alert.acknowledged_by, alert.acknowledged_at = ALERT_ACK, request.user, now
        alert.save(update_fields=['status', 'acknowledged_by', 'acknowledged_at'])
    elif decision == 'resolve' and alert.status != ALERT_RESOLVED:
        # A recorded technician decision (74.10): who, when, why.
        alert.status, alert.resolved_at = ALERT_RESOLVED, now
        alert.resolution, alert.resolved_by = 'technician', request.user
        alert.resolution_note = (request.POST.get('note') or '').strip()[:500]
        alert.save(update_fields=['status', 'resolved_at', 'resolution', 'resolved_by', 'resolution_note'])
        messages.info(request, 'Resolved. It reopens on the next check if the condition is still present.')
    elif decision == 'ticket':
        from .tickets import create_ticket_for_alert
        if alert.organization_id is None:
            messages.error(request, 'Map this to a customer first: a ticket needs a customer.')
            return redirect(_back(request))
        from .tickets import TicketSetupError
        try:
            ticket, created = create_ticket_for_alert(alert, request.user)
        except TicketSetupError as exc:
            messages.error(request, str(exc))
            return redirect(_back(request))
        messages.success(request, f"{'Created' if created else 'Already linked to'} ticket {ticket.ticket_number}.")
    return redirect(_back(request))


# --------------------------------------------------------------------------
# Restore tests (separate from backup success)
# --------------------------------------------------------------------------

@login_required
@require_perm_any_org(VIEW)
def restore_test_list(request):
    tests = list(RestoreTest.objects.filter(organization__in=allowed_orgs(request.user))
                 .select_related('organization', 'system', 'verified_by')[:300])
    from files.models import Attachment
    files = {}
    for att in Attachment.objects.filter(entity_type=RestoreTest.EVIDENCE_ENTITY,
                                         entity_id__in=[t.pk for t in tests]).only(
            'pk', 'entity_id', 'organization_id', 'original_filename'):
        files.setdefault((att.organization_id, att.entity_id), []).append(att)
    for t in tests:
        t.evidence_list = files.get((t.organization_id, t.pk), [])
    return render(request, 'backup_monitoring/restore_test_list.html', _ctx(request, tests=tests))


@login_required
@require_perm_any_org(MANAGE)
def restore_test_form(request):
    orgs = allowed_orgs(request.user, MANAGE)
    systems = ProtectedSystem.objects.filter(customer__in=orgs).select_related('customer')
    from .models import RestoreRequest
    wanted = request.GET.get('request') or request.POST.get('restore_request') or ''
    linked = RestoreRequest.objects.filter(organization__in=orgs, pk=int(wanted)).first() if wanted.isdigit() else None
    if request.method == 'POST':
        form = RestoreTestForm(request.POST, request.FILES, orgs=orgs, systems=systems)
        if form.is_valid():
            _save_restore_test(request, form, linked)
            messages.success(request, 'Restore test recorded.')
            return redirect('backup_monitoring:restore_test_list')
    else:
        form = RestoreTestForm(orgs=orgs, systems=systems, initial=_restore_test_initial(request, orgs, systems,
                                                                                          linked))
    return render(request, 'backup_monitoring/restore_test_form.html', _ctx(request, form=form, linked=linked))


def _restore_test_initial(request, orgs, systems, linked):
    initial = {}
    current = getattr(request, 'current_organization', None)
    if linked is not None:
        initial.update(organization=linked.organization, system=linked.system_id)
    elif current is not None and orgs.filter(pk=current.pk).exists():
        initial['organization'] = current
    wanted_system = request.GET.get('system') or ''
    system = systems.filter(pk=int(wanted_system)).first() if wanted_system.isdigit() else None
    if system is not None:
        initial.update(organization=system.customer, system=system.pk)
    return initial


def _save_restore_test(request, form, linked):
    """The test (by this person), its evidence file and the audit record."""
    from django.db import transaction

    from .views_recovery import store_evidence
    with transaction.atomic():
        obj = form.save(commit=False)
        obj.verified_by = request.user
        if not obj.verified_by_name:
            obj.verified_by_name = request.user.get_full_name() or request.user.get_username()
        if linked is not None and linked.organization_id == obj.organization_id:
            obj.restore_request = linked
        obj.save()
        if form.cleaned_data.get('evidence'):
            store_evidence(request.user, obj, form.cleaned_data['evidence'])
        _audit_restore_test(request.user, obj)
    return obj


def _audit_restore_test(user, test):
    from audit.models import AuditLog
    AuditLog.log(user=user, action='create', organization=test.organization,
                 object_type='backup_monitoring.RestoreTest', object_id=test.pk, object_repr=str(test)[:200],
                 description=f'Restore test recorded for {test.label}: {test.get_result_display()}',
                 extra_data={'event': 'backup_restore_test_recorded', 'result': test.result,
                             'restore_request': test.restore_request_id})


# --------------------------------------------------------------------------
# Connections
# --------------------------------------------------------------------------

@login_required
@require_perm_any_org(MANAGE)
def connection_list(request):
    conns = BackupConnection.objects.filter(visible(request.user, MANAGE)) \
        .select_related('organization', 'customer')
    rows = []
    for c in conns:
        f, contact = connection_freshness(c)
        rows.append({'c': c, 'freshness': f, 'age': age_text(contact)})
    from .provider_screens import BACKUP
    return render(request, 'backup_monitoring/connection_list.html', _ctx(
        request, rows=rows, category=BACKUP, provider_tiles=BACKUP.tiles([r['c'] for r in rows])))


@login_required
@require_perm_any_org(MANAGE)
@audited_change('integration_settings_change')
def connection_create(request):
    """The old generic "New connection" URL: GET opens the source picker (or,
    with ?provider=, that source's screen); a POST naming a provider is still
    handled as that source's screen."""
    from integrations.provider_screens import redirect_to_picker
    from .provider_screens import BACKUP
    if request.method != 'POST':
        return redirect_to_picker(request, BACKUP)
    spec = BACKUP.get(request.POST.get('provider') or '')
    if spec is None:
        messages.error(request, 'Choose a supported backup source.')
        return redirect('backup_monitoring:connection_list')
    return connection_form(request, spec=spec)


@login_required
@require_perm_any_org(MANAGE)
@audited_change('integration_settings_change')
def connection_provider_new(request, provider):
    """One backup source's own configuration screen (new connection)."""
    from .provider_screens import BACKUP
    spec = BACKUP.get(provider)
    if spec is None:
        raise Http404('Unknown backup source')
    return connection_form(request, spec=spec)


@login_required
@require_perm_any_org(MANAGE)
@audited_change('integration_settings_change')
def connection_form(request, pk=None, spec=None):
    from .provider_screens import BACKUP
    orgs = allowed_orgs(request.user, MANAGE)
    instance = get_object_or_404(BackupConnection.objects.filter(visible(request.user, MANAGE)), pk=pk) if pk else None
    if instance is not None:
        spec = BACKUP.for_connection(instance)
    if spec is None:   # reached without a source: pick one first
        return redirect('backup_monitoring:connection_list')
    screen = BACKUP.screen_context(spec, item=instance)
    if instance and request.method == 'POST' and request.POST.get('regenerate_secret') and instance.is_push:
        instance.issue_ingest_secret()
        instance.save(update_fields=['ingest_secret', 'updated_at'])
        messages.warning(request, 'New signing secret issued. The previous one no longer works.')
        return render(request, 'backup_monitoring/connection_form.html', _ctx(
            request, form=BackupConnectionForm(instance=instance, orgs=orgs, msp_wide=has_global_reach(request.user, MANAGE), can_allow_private=_can_allow_private(request.user), provider_spec=spec), instance=instance, **screen,
            issued_secret=instance.issued_ingest_secret,
            ingest_url=request.build_absolute_uri(_ingest_path(instance))))
    if request.method == 'POST':
        form = BackupConnectionForm(request.POST, instance=instance, orgs=orgs, msp_wide=has_global_reach(request.user, MANAGE), can_allow_private=_can_allow_private(request.user), provider_spec=spec)
        if form.is_valid():
            obj = form.save(commit=False)
            if not instance:
                obj.created_by = request.user
            obj.save()
            if 'allow_private_address' in form.changed_data or (not instance and obj.allow_private_address):
                _audit_private_address(request, obj)
            from core.credential_destination import audit_destination_change
            audit_destination_change(request, obj, getattr(form, 'destination_changes', None),
                                     'backup_monitoring.BackupConnection')
            secret = getattr(obj, 'issued_ingest_secret', None)
            if secret:
                messages.success(request, 'Connection saved. Copy the signing secret now; it is not shown again.')
                return render(request, 'backup_monitoring/connection_form.html', _ctx(
                    request, form=BackupConnectionForm(instance=obj, orgs=orgs, msp_wide=has_global_reach(request.user, MANAGE), can_allow_private=_can_allow_private(request.user), provider_spec=spec), instance=obj, **BACKUP.screen_context(spec, item=obj),
                    issued_secret=secret, ingest_url=request.build_absolute_uri(_ingest_path(obj))))
            messages.success(request, 'Connection saved.')
            return redirect('backup_monitoring:connection_list')
    else:
        initial = {}
        current = getattr(request, 'current_organization', None)
        if not instance and current is not None and orgs.filter(pk=current.pk).exists():
            initial['organization'] = current
        form = BackupConnectionForm(instance=instance, orgs=orgs, initial=initial,
                                  msp_wide=has_global_reach(request.user, MANAGE), can_allow_private=_can_allow_private(request.user), provider_spec=spec)
    return render(request, 'backup_monitoring/connection_form.html', _ctx(
        request, form=form, instance=instance, **screen,
        ingest_url=request.build_absolute_uri(_ingest_path(instance)) if instance and instance.is_push else ''))


def _can_allow_private(user):
    """SR-02: MSP staff who manage backups at every customer."""
    from accounts.permission_utils import is_msp_staff
    return bool(user.is_superuser or (is_msp_staff(user) and has_global_reach(user, MANAGE)))


def _audit_private_address(request, conn):
    from audit.models import AuditLog
    state = 'allowed' if conn.allow_private_address else 'not allowed'
    AuditLog.log(
        user=request.user, action='update', organization=conn.organization,
        object_type='backup_monitoring.BackupConnection', object_id=conn.pk, object_repr=conn.name[:200],
        description=f'Backup connection "{conn.name}": private network address {state} ({conn.base_url})',
        extra_data={'event': 'backup_connection_private_address', 'allowed': conn.allow_private_address},
    )


def _ingest_path(conn):
    from django.urls import reverse
    return reverse('backup_monitoring:ingest', args=[conn.ingest_id])


@login_required
@require_perm_any_org(MANAGE)
@require_POST
def connection_test(request, pk):
    from .providers import get_backup_provider
    conn = get_object_or_404(BackupConnection.objects.filter(visible(request.user, MANAGE)), pk=pk)
    try:
        result = get_backup_provider(conn).test_connection()
    except Exception as exc:
        result = {'ok': False, 'message': f'{exc.__class__.__name__}'}
    (messages.success if result['ok'] else messages.error)(request, f"{conn.name}: {result['message']}")
    return redirect('backup_monitoring:connection_list')


@login_required
@require_perm_any_org(MANAGE)
@require_POST
def connection_poll(request, pk):
    conn = get_object_or_404(BackupConnection.objects.filter(visible(request.user, MANAGE)), pk=pk)
    result = poll_connection(conn)
    stats = evaluate_connection(conn)
    if result['ok']:
        messages.success(request, f"{conn.name}: polled, {result['runs']} new run(s), "
                                  f"{stats['opened']} alert(s) opened.")
    else:
        messages.error(request, f"{conn.name}: {result['message']}")
    return redirect('backup_monitoring:connection_list')


@login_required
@require_perm_any_org(MANAGE)
@require_POST
@audited_change('integration_settings_change')
def connection_delete(request, pk):
    conn = get_object_or_404(BackupConnection.objects.filter(visible(request.user, MANAGE)), pk=pk)
    name = conn.name
    conn.delete()
    messages.success(request, f'Deleted connection {name} and the history it collected.')
    return redirect('backup_monitoring:connection_list')


# --------------------------------------------------------------------------
# Systems and policy
# --------------------------------------------------------------------------

@login_required
@require_perm_any_org(MANAGE)
def system_create(request):
    import uuid
    orgs = allowed_orgs(request.user, MANAGE)
    conns = BackupConnection.objects.filter(visible(request.user, MANAGE))
    form = ManualSystemForm(request.POST or None, orgs=orgs, connections=conns)
    if request.method == 'POST' and form.is_valid():
        obj = form.save(commit=False)
        obj.external_id = f'manual:{uuid.uuid4().hex[:12]}'
        obj.save()
        messages.success(request, 'Protected system added.')
        return redirect('backup_monitoring:customer_detail', org_id=obj.customer_id)
    return render(request, 'backup_monitoring/system_form.html', _ctx(request, form=form, instance=None))


@login_required
@require_perm_any_org(MANAGE)
def system_edit(request, pk):
    orgs = allowed_orgs(request.user, MANAGE)
    system = get_object_or_404(ProtectedSystem.objects.filter(visible(request.user, MANAGE, 'customer')), pk=pk)
    form = ProtectedSystemForm(request.POST or None, instance=system, orgs=orgs)
    if request.method == 'POST' and form.is_valid():
        obj = form.save(commit=False)
        if 'asset' in form.changed_data:
            # Picking the asset by hand is a confirmed match (74.9).
            from .models import MATCH_CONFIRMED, MATCH_UNMATCHED
            obj.match_state = MATCH_CONFIRMED if obj.asset_id else MATCH_UNMATCHED
            obj.suggested_asset = None
            obj.matched_by, obj.matched_at = request.user, timezone.now()
        obj.save()
        # Jobs follow their system's customer; so do repositories-less alerts.
        # Mapping a system moves its jobs and their alerts to that customer.
        obj.jobs.update(organization=obj.customer)
        obj.alerts.update(organization=obj.customer)
        obj.recovery_points.update(organization=obj.customer)
        messages.success(request, 'Saved.')
        return redirect('backup_monitoring:customer_detail', org_id=obj.customer_id)
    return render(request, 'backup_monitoring/system_form.html', _ctx(request, form=form, instance=system))


@login_required
@require_perm_any_org(MANAGE)
def policy_edit(request, org_id):
    org = get_object_or_404(allowed_orgs(request.user, MANAGE), pk=org_id)
    instance = BackupAlertPolicy.objects.filter(organization=org).first()
    base = instance or BackupAlertPolicy.for_org(org)
    form = BackupAlertPolicyForm(request.POST or None, instance=instance,
                                 initial={f: getattr(base, f) for f in BackupAlertPolicy.DEFAULTS})
    if request.method == 'POST' and form.is_valid():
        obj = form.save(commit=False)
        obj.organization = org
        obj.save()
        messages.success(request, f'Alert policy saved for {org.name}.')
        return redirect('backup_monitoring:customer_detail', org_id=org.pk)
    return render(request, 'backup_monitoring/policy_form.html', _ctx(request, form=form, org=org))


# --------------------------------------------------------------------------
# Signed ingest (no login: HMAC over the body)
# --------------------------------------------------------------------------

@csrf_exempt
@require_POST
def ingest(request, ingest_id):
    deny = JsonResponse({'error': 'unauthorized'}, status=401)
    try:
        declared = int(request.META.get('CONTENT_LENGTH') or 0)
    except ValueError:
        declared = 0
    if declared > ingest_mod.MAX_BODY_BYTES:
        return JsonResponse({'error': 'body too large'}, status=413)
    body = request.body
    if len(body) > ingest_mod.MAX_BODY_BYTES:
        return JsonResponse({'error': 'body too large'}, status=413)
    conn = BackupConnection.objects.filter(ingest_id=ingest_id, active=True).first()
    if conn is None or not conn.is_push:
        return deny
    try:
        ingest_mod.verify_request(conn, request.META.get('HTTP_X_BACKUP_TIMESTAMP', ''),
                                  request.META.get('HTTP_X_BACKUP_SIGNATURE', ''), body)
        try:
            payload = json.loads(body.decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            raise ingest_mod.IngestRejected(400, 'body is not valid JSON')
        result = ingest_mod.process_report(conn, payload)
    except ingest_mod.IngestRejected as exc:
        return JsonResponse({'error': exc.message}, status=exc.status)
    try:
        evaluate_connection(conn)
    except Exception:
        logger.exception('alert evaluation after ingest failed')
    return JsonResponse({'status': 'duplicate' if result['run'] == 'duplicate' else 'ok', **result})


# --------------------------------------------------------------------------
# Overview and protection coverage (74.9)
# --------------------------------------------------------------------------

def _filtered_orgs(request, perm=VIEW):
    orgs = allowed_orgs(request.user, perm)
    wanted = request.GET.get('customer') or ''
    if wanted.isdigit():
        orgs = orgs.filter(pk=int(wanted))
    return orgs, wanted


@login_required
@require_perm_any_org(VIEW)
def overview(request):
    from .coverage import BADGE as COV_BADGE, LABEL as COV_LABEL, STATES, counts, overview_rows, review_queue
    orgs, wanted = _filtered_orgs(request)
    unmapped = has_global_reach(request.user) and not wanted.isdigit()
    rows = overview_rows(orgs, include_unmapped=unmapped)
    totals = counts(rows)
    provider = request.GET.get('provider') or ''
    state = request.GET.get('state') or ''
    q = (request.GET.get('q') or '').strip().lower()
    if provider:
        rows = [r for r in rows if r['provider_key'] == provider]
    if state in STATES:
        rows = [r for r in rows if r['state'] == state]
    if q:
        rows = [r for r in rows if q in r['device'].lower() or q in (r['group'] or '').lower()
                or q in r['customer_name'].lower()]
    from .models import PROVIDER_CHOICES
    manage_ids = set(allowed_orgs(request.user, MANAGE).values_list('pk', flat=True))
    for r in rows:
        r['can_decide'] = r['kind'] == 'asset' and r['customer'].pk in manage_ids
    return render(request, 'backup_monitoring/overview.html', _ctx(
        request, rows=rows[:500], truncated=len(rows) > 500, totals=totals,
        states=[(k, COV_LABEL[k], COV_BADGE[k], totals[k]) for k in STATES],
        customers=allowed_orgs(request.user).order_by('name'), providers=PROVIDER_CHOICES,
        f_customer=wanted, f_provider=provider, f_state=state, f_q=request.GET.get('q') or '',
        review_count=review_queue(orgs, include_unmapped=unmapped).count()))


@login_required
@require_perm_any_org(MANAGE)
def coverage_review(request):
    """Suggested asset matches waiting for a technician."""
    from .coverage import confirm_match, reject_match, review_queue
    orgs = allowed_orgs(request.user, MANAGE)
    unmapped = has_global_reach(request.user, MANAGE)
    if request.method == 'POST':
        system = get_object_or_404(review_queue(orgs, include_unmapped=unmapped), pk=request.POST.get('system'))
        if request.POST.get('decision') == 'confirm' and system.suggested_asset_id:
            confirm_match(system, system.suggested_asset, request.user)
            system.jobs.update(organization=system.customer)
            messages.success(request, f'{system.name} linked to {system.asset}.')
        elif request.POST.get('decision') == 'reject':
            reject_match(system, request.user)
            messages.info(request, f'Suggestion for {system.name} rejected; it stays unknown until linked by hand.')
        return redirect('backup_monitoring:coverage_review')
    return render(request, 'backup_monitoring/coverage_review.html', _ctx(
        request, systems=review_queue(orgs, include_unmapped=unmapped)[:300]))


@login_required
@require_perm_any_org(MANAGE)
@require_POST
def asset_coverage(request, asset_id):
    """Record (or clear) the decision for an asset no provider reports."""
    from assets.models import Asset
    from .models import AssetBackupCoverage
    asset = get_object_or_404(Asset.objects.filter(organization__in=allowed_orgs(request.user, MANAGE)), pk=asset_id)
    form = AssetCoverageForm(request.POST)
    if not form.is_valid():
        messages.error(request, 'Choose a valid decision.')
        return redirect(_back(request, 'backup_monitoring:overview'))
    decision = form.cleaned_data['decision']
    if not decision:
        AssetBackupCoverage.objects.filter(asset=asset).delete()
        messages.info(request, f'{asset.name}: decision cleared (coverage unknown).')
    else:
        AssetBackupCoverage.objects.update_or_create(asset=asset, defaults={
            'organization_id': asset.organization_id, 'decision': decision, 'note': form.cleaned_data['note'],
            'decided_by': request.user, 'decided_at': timezone.now()})
        messages.success(request, f'{asset.name}: decision recorded.')
    from audit.models import AuditLog
    AuditLog.log(user=request.user, action='update', organization=asset.organization,
                 object_type='assets.Asset', object_id=asset.pk, object_repr=asset.name[:200],
                 description=f'Backup coverage decision for {asset.name}: {decision or "cleared"}',
                 extra_data={'event': 'backup_coverage_decision', 'decision': decision})
    return redirect(_back(request, 'backup_monitoring:overview'))


@login_required
@require_perm_any_org(MANAGE)
def connection_groups(request, pk):
    """Map provider accounts (Comet users / tenants) to customers."""
    from .models import BackupGroupMapping
    conn = get_object_or_404(BackupConnection.objects.filter(visible(request.user, MANAGE)), pk=pk)
    orgs = allowed_orgs(request.user, MANAGE)
    groups = sorted(set(conn.systems.exclude(group_name='').values_list('group_name', flat=True)))
    form = GroupMappingForm(request.POST or None, orgs=orgs, groups=groups)
    if request.method == 'POST' and request.POST.get('delete'):
        BackupGroupMapping.objects.filter(connection=conn, pk=request.POST.get('delete')).delete()
        messages.info(request, 'Mapping removed. Systems already mapped keep their customer.')
        return redirect('backup_monitoring:connection_groups', pk=conn.pk)
    if request.method == 'POST' and form.is_valid():
        group, customer = form.cleaned_data['group_name'], form.cleaned_data['customer']
        BackupGroupMapping.objects.update_or_create(connection=conn, group_name=group,
                                                    defaults={'customer': customer, 'created_by': request.user})
        systems = conn.systems.filter(group_name=group, customer__isnull=True)
        ids = list(systems.values_list('pk', flat=True))
        systems.update(customer=customer)
        BackupJob.objects.filter(system_id__in=ids).update(organization=customer)
        BackupAlert.objects.filter(system_id__in=ids).update(organization=customer)
        from .models import RecoveryPoint
        RecoveryPoint.objects.filter(system_id__in=ids).update(organization=customer)
        messages.success(request, f'{group} mapped to {customer.name}; {len(ids)} system(s) assigned.')
        return redirect('backup_monitoring:connection_groups', pk=conn.pk)
    mapped = {m.group_name: m for m in BackupGroupMapping.objects.filter(connection=conn).select_related('customer')}
    return render(request, 'backup_monitoring/connection_groups.html', _ctx(
        request, conn=conn, form=form, mappings=list(mapped.values()),
        unmapped_groups=[g for g in groups if g not in mapped]))


# --------------------------------------------------------------------------
# Reports (74.12)
# --------------------------------------------------------------------------

@login_required
@require_perm_any_org(VIEW)
@audited_export('backup_report_export')
def customer_report(request, org_id):
    from django.http import HttpResponse
    from .report import as_csv, as_pdf, protection_report
    org = get_object_or_404(allowed_orgs(request.user), pk=org_id)
    report = protection_report(org)
    fmt = request.GET.get('format') or ''
    slug = ''.join(ch if ch.isalnum() else '-' for ch in org.name)[:60].strip('-') or 'customer'
    stamp = report['generated_at'].strftime('%Y%m%d')
    if fmt == 'csv':
        resp = HttpResponse(as_csv(report), content_type='text/csv; charset=utf-8')
        resp['Content-Disposition'] = f'attachment; filename="backup-protection-{slug}-{stamp}.csv"'
        return resp
    if fmt == 'pdf':
        resp = HttpResponse(as_pdf(report), content_type='application/pdf')
        resp['Content-Disposition'] = f'attachment; filename="backup-protection-{slug}-{stamp}.pdf"'
        return resp
    from .coverage import BADGE as COV_BADGE
    for r in report['rows']:
        r['badge'] = COV_BADGE[r['state']]
    return render(request, 'backup_monitoring/report.html', _ctx(request, report=report, org=org))
