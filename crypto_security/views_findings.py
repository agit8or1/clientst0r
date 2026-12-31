"""Finding, exception and business fact pages of Cryptographic Security (158)."""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Case, Count, IntegerField, Max, Q, When
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from assets.models import Asset
from tech_access.protected import confirm_identity

from . import (
    access,
    assist,
    audit,
    capability,
    exceptions,
    findings,
    peers,
    policies,
    readiness,
    remediation,
    snapshots,
)
from .engine import risk
from .forms import ContextForm, ExceptionForm, WeightsForm
from .models import BusinessContext, CryptoException, Finding, ScoringConfig

VIEW, WORK = 'crypto_view_findings', 'crypto_create_tickets'
ASK, DECIDE = 'crypto_manage_exceptions', 'crypto_approve_exceptions'


def _say(request, error):
    messages.error(request, error.messages[0] if isinstance(error, ValidationError) else str(error))


def _finding(request, number):
    return get_object_or_404(Finding.objects.select_related('assignee'), organization=request.crypto_org, number=number)


def _named(key):
    """The policy a finding was judged by, or None when it was withdrawn since."""
    try:
        return policies.active(key)
    except ValidationError:
        return None


# --- list and detail ---------------------------------------------------------------

@access.require_org_perm(VIEW)
def finding_list(request, org_id):
    rows = Finding.objects.filter(organization=request.crypto_org).select_related('assignee').annotate(
        affected=Count('impacts', filter=Q(impacts__cleared_at=None)))
    level, state = request.GET.get('level', ''), request.GET.get('state', 'open')
    if state != 'all':
        rows = rows.exclude(status__in=Finding.CLOSED) if state == 'open' else rows.filter(status__in=Finding.CLOSED)
    if level in risk.RANK:
        rows = rows.filter(level=level)
    query = request.GET.get('q', '').strip()[:100]
    if query:
        rows = rows.filter(Q(title__icontains=query) | Q(algorithm_name__icontains=query))
    # Counting drops the model's own order: sort by class, then priority.
    rows = rows.order_by(Case(*(When(level=key, then=-rank) for key, rank in risk.RANK.items()), default=0,
                              output_field=IntegerField()), '-points', 'number')
    can_work = access.has_perm(request.user, request.crypto_org, WORK)
    return render(request, 'crypto_security/finding_list.html', {
        'org': request.crypto_org, 'page': Paginator(rows, 50).get_page(request.GET.get('page')), 'query': query,
        'level': level, 'state': state, 'levels': risk.CLASSES,
        'can_run': access.has_perm(request.user, request.crypto_org, 'crypto_run_assessments'),
        'can_ticket': remediation.can_create(request.user, request.crypto_org, 'ticket'), 'can_work': can_work,
        'people': _people(request.crypto_org, can_work), 'statuses': findings.BY_HAND})


@access.require_org_perm('crypto_run_assessments')
@require_POST
def assess_now(request, org_id):
    try:
        out = snapshots.assess(request.crypto_org, user=request.user)
    except findings.NotAllowed as exc:
        _say(request, exc)
    else:
        audit.record(request, 'update', request.crypto_org, 'Cryptographic assessment run', event='crypto_assessed',
                     organization=request.crypto_org)
        messages.success(request, f'Assessed. New: {out.created}, back again: {out.reopened}, '
                                  f'resolved: {out.resolved}, open: {out.open}.')
    return redirect('crypto_security:finding_list', org_id=org_id)


def _people(organization, needed=True):
    """Staff who can see findings of this customer."""
    if not needed:
        return []
    from accounts.permission_utils import has_perm_for_org
    from psa.visibility import is_msp_staff
    rows = User.objects.filter(is_active=True).order_by('first_name', 'username')
    return [u for u in rows if is_msp_staff(u) and (u.is_superuser or has_perm_for_org(u, organization, VIEW))]


def _shown(request, rows, allowed):
    return Paginator(rows, 50).get_page(request.GET.get('page')) if allowed else None


@access.require_org_perm(VIEW)
def finding_detail(request, org_id, number):
    row, org = _finding(request, number), request.crypto_org
    may = {name: access.has_perm(request.user, org, perm) for name, perm in
           (('work', WORK), ('ask', ASK), ('decide', DECIDE), ('inventory', 'crypto_view_inventory'),
            ('approve', 'crypto_approve_remediation'))}
    impacts = row.impacts.select_related('record', 'record__current', 'record__asset')
    return render(request, 'crypto_security/finding_detail.html', {
        'org': org, 'finding': row, 'why': row.explanation, 'may': may, 'profile': _named(row.profile_key),
        'page': _shown(request, impacts, may['inventory']),
        'affected': impacts.filter(cleared_at=None).count(),
        'exceptions': row.exceptions.select_related('requested_by', 'decided_by'),
        'helpers': peers.helpers(row) if may['approve'] else [], 'asked': row.peer_requests.select_related('peer__connection'),
        'events': row.events.select_related('actor')[:100], 'statuses': findings.BY_HAND,
        'people': _people(org, may['work']),
        'tickets': row.tickets.select_related('ticket__status'),
        'can_ticket': row.is_open and remediation.can_create(request.user, org, 'ticket')
        and remediation.open_ticket(row) is None,
        'ai_about': f'finding={row.number}', 'ai_kinds': assist.menu(request.user, org, assist.FOR_FINDING),
        'can_ask': may['ask'] and row.is_open and row.status != 'accepted_risk'})


BULK = 200


def _may_set(request, status):
    if status == 'approved' and not access.has_perm(request.user, request.crypto_org, 'crypto_approve_remediation'):
        raise PermissionDenied('Approving needs its own permission.')


def _change(request, rows, status, chosen):
    """The same state and person for every chosen finding, or nothing at all."""
    person = get_object_or_404(User, pk=chosen) if chosen.isdigit() else None
    for row in rows:
        try:
            if status:
                row = findings.set_status(row, status, request.user, request.POST.get('note', ''))
            if chosen:
                findings.assign(row, person, request.user)
        except ValidationError as exc:
            raise ValidationError(f'Nothing was changed. CS-{row.number}: {exc.messages[0]}') from None
        audit.record(request, 'update', row, 'Cryptographic finding changed', event='crypto_finding_changed')


@access.require_org_perm(WORK)
@require_POST
def finding_bulk(request, org_id):
    status, chosen = request.POST.get('status', ''), request.POST.get('assignee', '')
    numbers = {int(n) for n in request.POST.getlist('finding')[:BULK] if n.isdigit()}
    _may_set(request, status)
    rows = list(Finding.objects.filter(organization=request.crypto_org, number__in=numbers).select_related('assignee', 'organization'))
    if not rows or not (status or chosen):
        messages.error(request, 'Choose findings, and what to change.')
        return redirect('crypto_security:finding_list', org_id=org_id)
    try:
        with transaction.atomic():
            _change(request, rows, status, chosen)
    except ValidationError as exc:
        _say(request, exc)
    else:
        messages.success(request, f'Changed: {len(rows)}.')
    return redirect('crypto_security:finding_list', org_id=org_id)


@access.require_org_perm(WORK)
@require_POST
def finding_status(request, org_id, number):
    row = _finding(request, number)
    status = request.POST.get('status', '')
    _may_set(request, status)
    chosen = request.POST.get('assignee', '')
    try:
        with transaction.atomic():
            if status and status != row.status:
                row = findings.set_status(row, status, request.user, request.POST.get('note', ''))
            person = User.objects.filter(pk=chosen).first() if chosen.isdigit() else None
            findings.assign(row, person, request.user)
            audit.record(request, 'update', row, 'Cryptographic finding changed', event='crypto_finding_changed')
    except ValidationError as exc:
        _say(request, exc)
    else:
        messages.success(request, 'Saved.')
    return redirect('crypto_security:finding_detail', org_id=org_id, number=number)


@access.require_org_perm(VIEW)
def readiness_page(request, org_id):
    found = readiness.report(request.crypto_org)
    named = access.has_perm(request.user, request.crypto_org, 'crypto_view_inventory')
    return render(request, 'crypto_security/readiness.html', {
        'org': request.crypto_org, 'r': found, 'page': _shown(request, found['places'], named),
        'capable': capability.ALL, 'read_on': capability.READ_ON})


# --- exceptions --------------------------------------------------------------------

@access.require_org_perm(ASK)
def exception_new(request, org_id, number):
    row, form = _finding(request, number), ExceptionForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        try:
            with transaction.atomic():
                made = exceptions.ask(row, request.user, **form.cleaned_data)
                audit.record(request, 'create', made, 'Exception requested', event='crypto_exception_requested')
        except ValidationError as exc:
            for field, errors in getattr(exc, 'message_dict', {None: exc.messages}).items():
                form.add_error(field if field in form.fields else None, errors)
        else:
            messages.info(request, 'Asked. Someone else has to approve it.')
            return redirect('crypto_security:finding_detail', org_id=org_id, number=number)
    return render(request, 'crypto_security/exception_form.html', {'org': request.crypto_org, 'finding': row, 'form': form})


@access.require_org_perm(VIEW)
@require_POST
def exception_decide(request, org_id, pk):
    """Approve (with the password), reject or revoke."""
    row = get_object_or_404(CryptoException.objects.select_related('finding'), organization=request.crypto_org, pk=pk)
    back = redirect('crypto_security:finding_detail', org_id=org_id, number=row.finding.number)
    action, note = request.POST.get('action'), request.POST.get('note', '').strip()
    if not access.has_perm(request.user, request.crypto_org, DECIDE):
        raise PermissionDenied('This needs the permission to approve exceptions.')
    error = confirm_identity(request) if action == 'approve' else ''
    if error:
        messages.error(request, error)
        return back
    try:
        with transaction.atomic():
            if action == 'revoke':
                row = exceptions.revoke(row, request.user, note)
            else:
                row = exceptions.decide(row, request.user, action == 'approve', note)
            audit.record(request, 'update', row, f'Exception {row.status}', event=f'crypto_exception_{row.status}')
    except (ValidationError, PermissionDenied) as exc:
        _say(request, exc)
    return back


# --- business facts and weights ----------------------------------------------------

@access.require_org_perm(VIEW)
def context_list(request, org_id):
    org = request.crypto_org
    query = request.GET.get('q', '').strip()[:100]
    assets = Asset.objects.filter(organization=org).order_by('name', 'pk')
    if query:
        assets = assets.filter(name__icontains=query)
    page = Paginator(assets, 50).get_page(request.GET.get('page'))
    stated = {row.asset_key: row for row in BusinessContext.objects.filter(
        organization=org, asset_key__in=[0, *(a.pk for a in page)])}
    return render(request, 'crypto_security/context_list.html', {
        'org': org, 'page': page, 'query': query, 'default': stated.get(0),
        'rows': [{'asset': a, 'facts': stated.get(a.pk)} for a in page],
        'can_edit': access.has_perm(request.user, org, WORK)})


@access.require_org_perm(WORK)
def context_edit(request, org_id, asset_id):
    """Facts about one asset; asset 0 holds the customer's default."""
    org = request.crypto_org
    asset = get_object_or_404(Asset, organization=org, pk=asset_id) if asset_id else None
    row = BusinessContext.objects.filter(organization=org, asset_key=asset_id).first() or BusinessContext(
        organization=org, asset=asset)
    before = {name: getattr(row, name) for name in ContextForm.Meta.fields}
    form = ContextForm(request.POST or None, instance=row)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            row = form.save(commit=False)
            row.updated_by = request.user
            row.save()
            audit.record(request, 'update', row, 'Business facts changed', event='crypto_context_changed',
                         changes=audit.diff(before, {name: getattr(row, name) for name in before}))
        messages.success(request, 'Saved. The next assessment uses it.')
        return redirect('crypto_security:context_list', org_id=org_id)
    return render(request, 'crypto_security/context_form.html', {'org': org, 'asset': asset, 'form': form})


@access.require_install_perm('crypto_manage_policies')
def weights(request):
    version, current = ScoringConfig.current()
    form = WeightsForm(request.POST or None, weights=current)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            newest = ScoringConfig.objects.aggregate(n=Max('version'))['n'] or 0
            row = ScoringConfig.objects.create(version=newest + 1, weights=risk.check_weights(form.weights()),
                                               note=form.cleaned_data['note'], created_by=request.user)
            audit.record(request, 'update', row, 'Risk weights changed', event='crypto_weights_changed',
                         changes=audit.diff(current, row.weights))
        messages.success(request, f'Version {row.version} applies from the next assessment.')
        return redirect('crypto_security:weights')
    return render(request, 'crypto_security/weights.html', {
        'form': form, 'version': version, 'history': ScoringConfig.objects.select_related('created_by')[:20],
        'now': timezone.now()})
