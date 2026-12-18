"""
PSA staff-side views.

Phase 1: list + detail + minimal create — enough to exercise the feature
flag gating, RBAC integration, audit logging, and tenant scoping. Phase 2
will flesh out merge/split, macros, canned replies, etc.

Roadmap 153.70: the former psa/views.py is this package, one module per
responsibility (see docs/optimization/DECOMPOSITION.md). Every name the
module had stays importable from psa.views (urls.py, `from psa.views import
X`, `psa.views.X`), and mock.patch('psa.views.X') still reaches the code that
uses X (_ViewsPackage below).
"""
from core import csv_safe  # noqa: F401,F811
from core.error_responses import public_error  # noqa: F401,F811
import logging  # noqa: F401,F811
from django.contrib import messages  # noqa: F401,F811
from django.contrib.auth.decorators import login_required  # noqa: F401,F811
from django.core.exceptions import PermissionDenied  # noqa: F401,F811
from core.public_throttle import limited, throttled  # noqa: F401,F811
from django.db import models  # noqa: F401,F811
from django.http import Http404, JsonResponse, HttpResponseForbidden  # noqa: F401,F811
from django.shortcuts import get_object_or_404, redirect, render  # noqa: F401,F811
from django.urls import reverse  # noqa: F401,F811
from django.utils import timezone  # noqa: F401,F811
from django.views.decorators.http import require_http_methods  # noqa: F401,F811
from audit.guard import audited_export  # noqa: F401,F811
from audit.models import AuditLog  # noqa: F401,F811
from core.decorators import WRITE_PERMS, require_admin, require_form_write, require_write  # noqa: F401,F811
from core.permissions_policy import allow_browser_features  # noqa: F401,F811
from core.safe_redirect import redirect_to_current_path, safe_post_next, safe_referer  # noqa: F401,F811
from core.middleware import get_request_organization  # noqa: F401,F811
from core.tenancy import get_scoped_object_or_404, scope_to_request, is_cross_tenant_user  # noqa: F401,F811
from vault.models import Password  # noqa: F401,F811
from inventory.models import InventoryItem, Tool  # noqa: F401,F811
from ..feature_flags import is_psa_enabled_for_client, require_psa_enabled  # noqa: F401,F811
from ..models import (  # noqa: F401,F811
    CannedReply, ClientPSASettings, Contract, EmailIngestionConfig, Project, PSAApproval, Queue, Quote, QuoteLineItem,
    QuoteSignature, RecurringTicketSchedule, ServiceCatalogItem, Ticket, TicketAttachment, TicketComment,
    TicketExpense, TicketKBLink, TicketPriority, TicketStatus, TicketTimeEntry, TicketType, TicketWatcher,
)
from ..sla import DUE_DATE_FIELDS, hygiene_flags, recompute_for_priority_change, status_chip  # noqa: F401,F811
from ..attachment_rules import attachment_problem  # noqa: F401,F811
from ..visibility import (  # noqa: F401,F811
    can_see_internal, is_msp_staff, msp_technicians, scope_staff_approvals, visible_attachments, visible_comments,
)
from integrations.settings_audit import audited_settings_view  # noqa: F401,F811
import re as _re  # noqa: F401,F811
from ..closeout import closeout_errors as _closeout_errors, requires_time as _closeout_requires_time  # noqa: F401,F811
from accounts.permission_utils import require_perm, user_has_perm  # noqa: F401,F811
import hashlib as _phase7_hashlib  # noqa: F401,F811
import hmac as _phase7_hmac  # noqa: F401,F811
import json as _phase7_json  # noqa: F401,F811
import logging as _phase7_logging  # noqa: F401,F811
import time as _phase7_time  # noqa: F401,F811
from django.views.decorators.csrf import csrf_exempt  # noqa: F401,F811

from ._common import (  # noqa: F401
    ATTACHMENT_MAX_BYTES, _can_assign, _client_ip, _customer_orgs, _django_staff_without_role, _eligible_assignees,
    _for_customer, _is_msp_staff, _may_see_margin, _member_org_ids, _org_perm, _quote_scope, _quotes_viewable,
    _require_org_perm, _require_quote_writer, _require_ticket_perm, _scoped_ticket_for_write, _scoped_ticket_qs,
    _staff_or_403, _staff_reach, _usable_m365_connections, _wants_json, logger,
)
from .tickets import (  # noqa: F401
    STAFF_ONLY_TICKET_CONTEXT, _asset_for_ticket, _can_edit_request_answers, _filter_ticket_list, _order_ticket_list,
    _record_ai_draft_decision, _ticket_activity, _ticket_asset_context, _ticket_charges_context, _ticket_list_clients,
    _ticket_list_filter, _ticket_list_params, _ticket_page, _ticket_rmm_panel, _ticket_site_context,
    _visible_project_or_none, ticket_client_assets, ticket_conversation, ticket_create, ticket_detail, ticket_list,
    ticket_route_urls, ticket_vault_context,
)
from .ticket_actions import (  # noqa: F401
    _MENTION_RE, _attach_as_step_evidence, _attach_return_url, _email_reply_to_requester, _extract_mentions,
    _notify_watchers, _process_mentions, _send_mention_email, _ticket_post_comment, _user_is_org_member,
    _withdraw_secure_note, ticket_attach, ticket_cc_update, ticket_followup_pause, ticket_merge, ticket_post_comment,
    ticket_watch_toggle,
)
from .ticket_status import _closeout_refused_redirect, _closeout_transition, _ticket_quick_action, ticket_quick_action  # noqa: F401
from .canned_replies import _canned_reply_reach, canned_reply_create, canned_reply_edit, canned_reply_list  # noqa: F401
from .time_tracking import (  # noqa: F401
    _can_see_time_entry_history, _choose_time_agreement, _may_approve_timesheets, _time_form_billing, _timer_done,
    _timer_payload, _week_bounds, my_timesheet, ticket_expense_add, time_entry_correct, time_entry_history,
    time_entry_manual, timer_start, timer_state, timer_stop, timesheet_approval_queue, timesheet_bulk_decide,
    timesheet_decide, timesheet_payroll_export,
)
from .kb import _check_kb_perm, _flatten_categories, kb_browse, kb_move_articles, ticket_kb_link, ticket_kb_unlink  # noqa: F401
from .approvals import _require_approvals_staff, approval_decide, approval_history, approval_list  # noqa: F401
from .email_ingestion import email_config_form, email_config_list, email_graph_readiness, email_graph_test_send  # noqa: F401
from .dispatch import (  # noqa: F401
    _dispatch_conflicts, _dispatch_geo, _dispatch_priority_key, dispatch_assign, dispatch_board, dispatch_changes,
    dispatch_heatmap, dispatch_prefs, dispatch_travel,
)
from .outsourcing import (  # noqa: F401
    _phase7_log, _phase7_post_to_partner, _phase7_sign, _ticket_partner_apply, ticket_partner_webhook, ticket_share,
)
from .customer_responses import csat_respond, secure_reply_reveal, secure_reply_submit  # noqa: F401
from .workspace import (  # noqa: F401
    _DRAFT_MAX_CHARS, _checklist_progress, _display_name, _kb_draft_body, _kit_ticket, _ticket_workspace_context,
    _unique_document_slug, ticket_checklist_add, ticket_checklist_delete, ticket_checklist_toggle, ticket_draft,
    ticket_kb_draft, ticket_kit_add, ticket_kit_remove, ticket_kit_toggle_packed, ticket_presence, ticket_sign_off,
)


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


@login_required
@require_psa_enabled
def client_settings_view(request):
    """Per-customer PSA settings for the selected customer: the native PSA
    opt-out and the customer portal switch.

    Those are the only two per-customer switches anything reads
    (`is_psa_enabled_for_client` and the portal's membership query). The
    five other per-customer switches this page used to show (anonymous
    form, email-to-ticket, SMS, desktop alerts, external ingest) were never
    read and were removed in psa 0083, as the global ones were in core 0087.
    Superuser-only, like the global PSA settings page. Audited.
    """
    if not request.user.is_superuser:
        raise Http404()
    from psa.feature_flags import client_has_external_psa, get_external_psa_summary
    org = get_request_organization(request)
    if org is None:
        messages.info(request, 'Select a customer to change its PSA settings.')
        return redirect('psa:settings')
    has_external = client_has_external_psa(org)
    cps = ClientPSASettings.objects.filter(organization=org).first()

    from psa.models import CustomerTechnicianPreference as _Pref
    from psa.visibility import msp_technicians
    technician_choices = list(msp_technicians().order_by('username'))
    if request.method == 'POST' and request.POST.get('section') == 'technicians':
        # 114.9: preferred / avoided technicians for the dispatch suggestions.
        allowed = {u.pk for u in technician_choices}

        def _ids(key):
            return {int(v) for v in request.POST.getlist(key) if str(v).isdigit() and int(v) in allowed}
        preferred, avoid = _ids('preferred'), _ids('avoid')
        if preferred & avoid:
            messages.error(request, 'A technician can be preferred or avoided, not both.')
            return redirect(reverse('psa:client_settings') + '#technician-preferences')
        current = dict(_Pref.objects.filter(organization=org).values_list('technician_id', 'kind'))
        wanted = {**{uid: _Pref.KIND_PREFERRED for uid in preferred}, **{uid: _Pref.KIND_AVOID for uid in avoid}}
        if current != wanted:
            from django.db import transaction
            with transaction.atomic():
                _Pref.objects.filter(organization=org).exclude(technician_id__in=list(wanted)).delete()
                for uid, kind in wanted.items():
                    _Pref.objects.update_or_create(organization=org, technician_id=uid,
                                                   defaults={'kind': kind, 'created_by': request.user})
            names = {u.pk: u.username for u in technician_choices}
            fmt = lambda ids: ', '.join(sorted(names.get(i, f'#{i}') for i in ids)) or 'none'  # noqa: E731
            AuditLog.log(
                user=request.user, action='update', organization=org,
                object_type='psa.CustomerTechnicianPreference', object_id=org.pk,
                object_repr=f'Technician preferences for {org.name}'[:255],
                description=f'Technician preferences for {org.name}: preferred {fmt(preferred)}; avoid {fmt(avoid)}',
                ip_address=_client_ip(request), path=request.path,
                extra_data={'from': {str(k): v for k, v in current.items()},
                            'to': {str(k): v for k, v in wanted.items()}},
            )
        messages.success(request, f'Technician preferences for {org.name} saved.')
        return redirect(reverse('psa:client_settings') + '#technician-preferences')

    if request.method == 'POST':
        row = cps or ClientPSASettings(organization=org)
        before = ({'enabled': row.enabled, 'portal_enabled': row.portal_enabled,
                   'followup_override': row.followup_override} if cps else {})
        choices = dict(ClientPSASettings.FOLLOWUP_CHOICES)
        posted = request.POST.get('followup_override')
        if posted in choices:
            row.followup_override = posted
        if request.POST.get('reset_to_auto'):
            row.enabled = True  # a row with enabled=True is the auto-detect default
        else:
            row.enabled = (request.POST.get('enabled') == 'on') if not has_external else row.enabled
            row.portal_enabled = request.POST.get('portal_enabled') == 'on'
        row.save()
        after = {'enabled': row.enabled, 'portal_enabled': row.portal_enabled,
                 'followup_override': row.followup_override}
        changed = {k: {'from': before.get(k), 'to': v} for k, v in after.items() if before.get(k) != v}
        if changed:
            AuditLog.log(
                user=request.user, action='update' if cps else 'create', organization=org,
                object_type='psa.ClientPSASettings', object_id=row.pk,
                object_repr=f'PSA settings for {org.name}'[:255],
                description=f'Updated PSA settings for {org.name}: ' + ', '.join(
                    f'{k} {v["from"]} -> {v["to"]}' for k, v in changed.items()),
                ip_address=_client_ip(request), path=request.path,
                extra_data={'changed_fields': changed},
            )
        messages.success(request, f'PSA settings for {org.name} saved.')
        return redirect('psa:client_settings')

    saved_prefs = list(_Pref.objects.filter(organization=org).values_list('technician_id', 'kind'))
    return render(request, 'psa/client_settings.html', {
        'cps': cps or ClientPSASettings(organization=org),
        'current_organization': org,
        'effective_enabled': is_psa_enabled_for_client(org),
        'using_auto_detect': cps is None or cps.enabled,
        'has_external_psa': has_external,
        'external_psa_summary': get_external_psa_summary(org) if has_external else '',
        'technician_choices': technician_choices,
        'preferred_ids': {uid for uid, k in saved_prefs if k == _Pref.KIND_PREFERRED},
        'avoid_ids': {uid for uid, k in saved_prefs if k == _Pref.KIND_AVOID},
    })


# Service catalog ---------------------------------------------------------

@login_required
@require_psa_enabled
def service_catalog(request):
    """Browse-the-catalog grid. Click a tile → /psa/new/?from_catalog=<slug>."""
    is_admin = request.user.is_superuser or getattr(request, 'is_staff_user', False)
    qs = ServiceCatalogItem.objects.select_related(
        'default_priority', 'default_queue', 'default_type',
    ).order_by('sort_order', 'name')
    if not is_admin:
        qs = qs.filter(is_active=True)
    reach = _catalog_reach(request) if is_admin else None
    if reach is not None:
        # 117.4: customers' own copies only for customers in reach.
        qs = qs.filter(models.Q(organization__isnull=True) | models.Q(organization_id__in=reach))
    qs = qs.exclude(lifecycle=ServiceCatalogItem.LIFECYCLE_ARCHIVED)
    view_mode = request.GET.get('view', 'tile')
    if view_mode not in ('tile', 'list'):
        view_mode = 'tile'
    return render(request, 'psa/service_catalog.html', {
        'items': qs,
        'is_catalog_admin': is_admin,
        'view_mode': view_mode,
    })


def _catalog_admin_or_404(request):
    if not (request.user.is_superuser or getattr(request, 'is_staff_user', False)):
        raise Http404()


def _catalog_reach(request):
    """117.4: the catalog itself (MSP-wide request types) is install-wide MSP
    configuration every technician shares by design; a customer's own copy,
    and a customer's approvers, are that customer's. MSP staff reach those of
    the customers they may select (accounts.permission_utils.
    navigable_org_ids; None = every customer)."""
    if request.user.is_superuser:
        return None
    from accounts.permission_utils import navigable_org_ids
    return navigable_org_ids(request.user)


def _catalog_item_or_404(request, pk):
    """A catalog item the catalog list shows this user (117.4)."""
    item = get_object_or_404(ServiceCatalogItem, pk=pk)
    reach = _catalog_reach(request)
    if item.organization_id is not None and reach is not None and item.organization_id not in reach:
        raise Http404()
    return item


@login_required
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def service_catalog_form(request, pk=None):
    """Create or edit a ServiceCatalogItem. Staff/superuser only.

    Phase 6.3 governance: when editing an item flagged
    `requires_approval=True`, route the editor through the propose-change
    form unless they also have `catalog_approve_change` (in which case
    they can publish straight away).
    """
    _catalog_admin_or_404(request)
    item = _catalog_item_or_404(request, pk) if pk else None

    if item is not None and item.requires_approval:
        from accounts.permission_utils import user_has_perm
        if not user_has_perm(request.user, 'catalog_approve_change'):
            return redirect('psa:catalog_propose_change', pk=item.pk)

    queues = Queue.objects.filter(is_active=True).order_by('name')
    priorities = TicketPriority.objects.all().order_by('sort_order', 'code')
    types = TicketType.objects.filter(is_active=True).order_by('name')

    if request.method == 'POST':
        if request.POST.get('delete') == '1' and item is not None:
            name = item.name
            pk_ = item.pk
            item.delete()
            AuditLog.log(
                user=request.user, action='delete',
                object_type='psa.ServiceCatalogItem', object_id=pk_,
                object_repr=name,
                description=f'Deleted service catalog item "{name}"',
                ip_address=_client_ip(request), path=request.path,
            )
            messages.success(request, f'Deleted "{name}".')
            return redirect('psa:service_catalog')

        from django.utils.text import slugify
        import json as _json

        name = (request.POST.get('name') or '').strip()
        description = (request.POST.get('description') or '').strip()
        subject_tpl = (request.POST.get('default_subject') or '').strip()
        body_tpl = (request.POST.get('default_body') or '').strip()
        icon = (request.POST.get('icon') or '').strip()[:80]
        is_active = request.POST.get('is_active') == 'on'
        sort_order = int(request.POST.get('sort_order') or 0)
        fields_raw = (request.POST.get('fields_json') or '[]').strip()

        if not name:
            messages.error(request, 'Name is required.')
            return redirect_to_current_path(request)
        from ..request_forms import name_taken
        if name_taken(name, getattr(item, 'organization', None),
                      exclude_pk=getattr(item, 'pk', None)):
            messages.error(request, f'Another catalog item is already called "{name}".')
            return redirect_to_current_path(request)

        # Guided service requests: the editor posts the form builder's
        # schema + portal/routing settings. Older posts (no marker) keep
        # the legacy fields_json path below.
        from .. import catalog_editor
        guided, guided_error = catalog_editor.parse_guided_post(request.POST, item)
        if guided_error:
            messages.error(request, guided_error)
            return redirect_to_current_path(request)

        if guided:
            fields = guided['fields_json']
        else:
            try:
                fields = _json.loads(fields_raw) if fields_raw else []
            except Exception as e:
                messages.error(request, f'Fields JSON is not valid: {e}')
                return redirect_to_current_path(request)
            if not isinstance(fields, list) or any(
                not isinstance(f, dict) or 'key' not in f or 'label' not in f for f in fields
            ):
                messages.error(request, 'Fields JSON must be a list of objects with at least "key" and "label".')
                return redirect_to_current_path(request)
            for f in fields:
                allowed_types = {'text', 'email', 'date', 'number', 'textarea', 'select', 'checkbox'}
                if f.get('type', 'text') not in allowed_types:
                    messages.error(request, f'Invalid field type: {f.get("type")!r}. Allowed: {sorted(allowed_types)}')
                    return redirect_to_current_path(request)

        try:
            queue = queues.filter(pk=request.POST.get('default_queue') or 0).first()
            priority = priorities.filter(pk=request.POST.get('default_priority') or 0).first()
            ttype = types.filter(pk=request.POST.get('default_type') or 0).first()
        except Exception:
            queue = priority = ttype = None

        if item is None:
            slug = slugify(name)
            # ensure unique
            base = slug
            n = 1
            while ServiceCatalogItem.objects.filter(slug=slug).exists():
                n += 1
                slug = f'{base}-{n}'
            item = ServiceCatalogItem(slug=slug)
        item.name = name
        item.description = description
        item.default_subject = subject_tpl
        item.default_body = body_tpl
        item.icon = icon
        item.is_active = is_active
        item.sort_order = sort_order
        item.fields_json = fields
        item.default_queue = queue
        item.default_priority = priority
        item.default_type = ttype
        if guided:
            catalog_editor.apply_values(item, guided)
        else:
            from ..service_requests import schema_from_legacy
            item.form_schema = schema_from_legacy(fields)
        # Governance toggle (Phase 6.3 — v3.17.165)
        item.requires_approval = request.POST.get('requires_approval') == 'on'
        # Direct save by an admin counts as a publish.
        item.last_published_at = timezone.now()
        item.last_published_by = request.user
        item.save()
        if guided:
            catalog_editor.apply_m2m(item, guided)

        AuditLog.log(
            user=request.user, action='update' if pk else 'create',
            object_type='psa.ServiceCatalogItem', object_id=item.pk,
            object_repr=item.name,
            description=f'{"Updated" if pk else "Created"} service catalog item "{item.name}"',
            ip_address=_client_ip(request), path=request.path,
            extra_data={'field_count': len(fields)},
        )
        messages.success(request, f'Saved "{item.name}".')
        return redirect('psa:service_catalog')

    import json as _json
    from .. import catalog_editor
    return render(request, 'psa/service_catalog_form.html', {
        'item': item,
        'queues': queues,
        'priorities': priorities,
        'types': types,
        'fields_json_pretty': _json.dumps(item.fields_json if item else [], indent=2),
        **catalog_editor.editor_context(item),
    })


@login_required
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def service_catalog_approvers(request, pk):
    """Named approvers for one request type, per customer. Staff only.

    For each customer the item is offered to, staff pick which of that
    customer's people approve the request in the portal (any one of them).
    No names = the customer's org admins approve, as before. Only active
    customer members of that customer can be named; people who have since
    left are listed as ignored and dropped on the next save.
    """
    from .. import catalog_editor
    from ..models import ServiceRequestApprover
    from ..service_requests import eligible_approver_memberships, named_approver_rows

    _catalog_admin_or_404(request)
    item = _catalog_item_or_404(request, pk)
    reach = _catalog_reach(request)
    # 117.4: approvers only at customers in the technician's reach.
    orgs = [o for o in catalog_editor.organization_choices() if item.is_available_to(o)
            and (reach is None or o.pk in reach)]
    org_by_id = {o.pk: o for o in orgs}

    def _int(v):
        try:
            return int(v)
        except (TypeError, ValueError):
            return None

    if request.method == 'POST':
        if item.requires_approval:
            from accounts.permission_utils import user_has_perm
            if not user_has_perm(request.user, 'catalog_approve_change'):
                messages.error(request, 'This item has change governance on; only people '
                                        'who can approve catalog changes can set its approvers.')
                return redirect('psa:service_catalog_approvers', pk=item.pk)
        org = org_by_id.get(_int(request.POST.get('organization_id')))
        if org is None:
            messages.error(request, 'Pick a customer this item is offered to.')
            return redirect('psa:service_catalog_approvers', pk=item.pk)
        eligible = set(eligible_approver_memberships(org).values_list('user_id', flat=True))
        posted = {_int(v) for v in request.POST.getlist('approver_user_ids')}
        if None in posted or not posted <= eligible:
            messages.error(request, f'Approvers must be active people at {org.name}. '
                                    f'Nothing was changed.')
            return redirect(f"{reverse('psa:service_catalog_approvers', args=[item.pk])}?org={org.pk}")
        before = set(ServiceRequestApprover.objects.filter(
            catalog_item=item, organization=org).values_list('user_id', flat=True))
        ServiceRequestApprover.objects.filter(
            catalog_item=item, organization=org).exclude(user_id__in=posted).delete()
        for uid in sorted(posted - before):
            ServiceRequestApprover.objects.create(
                catalog_item=item, organization=org, user_id=uid, added_by=request.user)
        added, removed = sorted(posted - before), sorted(before - posted)
        if added or removed:
            AuditLog.log(
                user=request.user, action='update', organization=org,
                object_type='psa.ServiceCatalogItem', object_id=item.pk,
                object_repr=item.name,
                description=(f'Named approvers for "{item.name}" at {org.name}: '
                             f'{len(posted)} now (added {len(added)}, removed {len(removed)})'),
                ip_address=_client_ip(request), path=request.path,
                extra_data={'approver_user_ids': sorted(posted),
                            'added_user_ids': added, 'removed_user_ids': removed},
            )
        if posted:
            messages.success(request, f'Saved {len(posted)} approver(s) for {org.name}.')
        else:
            messages.success(request, f'{org.name} now uses its org admins as approvers.')
        return redirect(f"{reverse('psa:service_catalog_approvers', args=[item.pk])}?org={org.pk}")

    summary = []
    for o in orgs:
        current, departed = named_approver_rows(item, o)
        summary.append({'org': o, 'current': current, 'departed': departed})
    selected = org_by_id.get(_int(request.GET.get('org')))
    members, departed, chosen_ids = [], [], set()
    if selected is not None:
        members = list(eligible_approver_memberships(selected))
        current, departed = named_approver_rows(item, selected)
        chosen_ids = {u.pk for u in current}
    return render(request, 'psa/service_catalog_approvers.html', {
        'item': item,
        'summary': summary,
        'selected': selected,
        'members': members,
        'departed': departed,
        'chosen_ids': chosen_ids,
    })


# ---------------------------------------------------------------------------
# Phase 3 — Projects, Recurring Tickets, KB linking, Approvals
# ---------------------------------------------------------------------------


@login_required
@require_psa_enabled
def project_list(request):
    """Tenant-scoped list of PSA projects with status filter."""
    org = get_request_organization(request)
    qs = Project.objects.select_related('client_org', 'owner')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # Global View: every-customer reach only
        qs = qs.none()
    status = request.GET.get('status')
    if status in {'planning', 'active', 'on_hold', 'completed', 'cancelled'}:
        qs = qs.filter(status=status)
    return render(request, 'psa/project_list.html', {
        'projects': qs.order_by('-created_at')[:200],
        'status_filter': status or '',
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def project_form(request, pk=None):
    from core.models import Organization
    if pk:
        item = get_object_or_404(_for_customer(request, Project.objects.all()), pk=pk)
        org = item.organization
    else:
        item = None
        org = get_request_organization(request)

    client_orgs = _customer_orgs(request).filter(is_active=True).order_by('name')

    def _render(selected_org_id=None):
        # v3.17.129 — admin-only Owner picker. Show eligible techs for
        # whichever org is currently picked (falls back to current org or
        # the project's saved org).
        scope_org_id = (selected_org_id if selected_org_id is not None
                        else (item.organization_id if item else (org.pk if org else None)))
        scope_org = None
        if scope_org_id:
            scope_org = _customer_orgs(request).filter(pk=scope_org_id).first()
        can_assign = _can_assign(request, scope_org) if scope_org else (
            request.user.is_superuser or getattr(request, 'is_staff_user', False)
        )
        eligible_assignees = _eligible_assignees(scope_org).select_related('profile') if can_assign else []
        return render(request, 'psa/project_form.html', {
            'item': item,
            'client_orgs': client_orgs,
            'status_choices': Project.STATUS_CHOICES,
            'selected_client_org_id': scope_org_id,
            'can_assign': can_assign,
            'eligible_assignees': eligible_assignees,
        })

    if request.method == 'POST':
        posted_org_id = (request.POST.get('client_org_id') or '').strip()
        if posted_org_id:
            try:
                item_org = _customer_orgs(request).get(pk=int(posted_org_id), is_active=True)
            except (Organization.DoesNotExist, ValueError, TypeError):
                messages.error(request, 'Invalid client.')
                return _render()
        else:
            item_org = org

        if item_org is None:
            messages.error(request, 'Please choose a client for this project.')
            return _render()

        name = (request.POST.get('name') or '').strip()
        if not name:
            messages.error(request, 'Name is required.')
            return _render(selected_org_id=item_org.pk)
        if item is None:
            item = Project(organization=item_org, name=name)
        else:
            item.organization = item_org
            item.name = name
        item.description = (request.POST.get('description') or '').strip()
        item.status = request.POST.get('status') or 'planning'
        item.start_date = request.POST.get('start_date') or None
        item.due_date = request.POST.get('due_date') or None
        item.is_billable = request.POST.get('is_billable') == 'on'
        try:
            item.estimated_hours = request.POST.get('estimated_hours') or None
        except (TypeError, ValueError):
            item.estimated_hours = None
        # Phase 35.2 (v3.17.549) — budget. Blank clears the budget; 0 is a
        # real (if unusual) budget and is kept, so `.strip()` decides rather
        # than falsiness.
        for field in ('budget_hours', 'budget_amount'):
            raw = (request.POST.get(field) or '').strip()
            try:
                setattr(item, field, raw if raw else None)
            except (TypeError, ValueError):
                setattr(item, field, None)
        # Phase 35.6 (v3.17.555) — billing type and fixed fee.
        billing_type = request.POST.get('billing_type')
        if billing_type in dict(Project.BILLING_TYPES):
            item.billing_type = billing_type
        fee_raw = (request.POST.get('fixed_fee_amount') or '').strip()
        try:
            item.fixed_fee_amount = fee_raw if fee_raw else None
        except (TypeError, ValueError):
            item.fixed_fee_amount = None
        warn_raw = (request.POST.get('budget_warn_at_percent') or '').strip()
        try:
            item.budget_warn_at_percent = max(1, min(int(warn_raw), 100)) if warn_raw else 80
        except (TypeError, ValueError):
            item.budget_warn_at_percent = 80
        client_org_id = request.POST.get('client_org') or ''
        if client_org_id:
            item.client_org = _customer_orgs(request).filter(pk=client_org_id).first()
        else:
            item.client_org = None
        # v3.17.129 — admins can choose an owner; otherwise default to creator.
        owner_id = (request.POST.get('owner_id') or '').strip()
        if owner_id and _can_assign(request, item_org):
            from django.contrib.auth.models import User
            try:
                cand = User.objects.get(pk=int(owner_id), is_active=True)
                eligible_ids = set(_eligible_assignees(item_org).values_list('id', flat=True))
                if cand.id in eligible_ids:
                    item.owner = cand
            except (User.DoesNotExist, ValueError, TypeError):
                pass
        if not item.owner_id:
            item.owner = request.user
        item.save()

        AuditLog.log(
            user=request.user, action='update' if pk else 'create',
            organization=item_org,
            object_type='psa.Project', object_id=item.pk,
            object_repr=item.name,
            description=f'{"Updated" if pk else "Created"} PSA project "{item.name}"',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Saved "{item.name}".')
        return redirect('psa:project_detail', pk=item.pk)

    return _render()


@login_required
@require_psa_enabled
def project_detail(request, pk):
    org = get_request_organization(request)
    qs = Project.objects.select_related('client_org', 'owner')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    item = get_object_or_404(qs, pk=pk)
    tickets = item.tickets.select_related('status', 'priority').order_by('-created_at')[:100]
    tasks = item.tasks.select_related('assigned_to').order_by('sort_order', 'created_at')
    from ..models import ProjectTask
    # v3.17.129 — surface assignee picker on tasks for admins of the
    # project's org.
    can_assign = _can_assign(request, item.organization)
    eligible_assignees = _eligible_assignees(item.organization).select_related('profile') if can_assign else []
    # Phase 35.1 (v3.17.548) — templates available to apply to this project.
    from ..models import ProjectTemplate
    templates = ProjectTemplate.objects.filter(
        organization=item.organization, is_active=True).order_by('name')
    return render(request, 'psa/project_detail.html', {
        'item': item,
        'tickets': tickets,
        'tasks': tasks,
        'task_status_choices': ProjectTask.STATUS_CHOICES,
        'can_assign': can_assign,
        'eligible_assignees': eligible_assignees,
        'project_templates': templates,
        # Phase 35.2 (v3.17.549) — budget vs actuals.
        'budget': item.budget_summary(),
        # Phase 35.3 (v3.17.553) — revenue, cost and margin: provider cost
        # data, so MSP staff whose role includes view_profitability for
        # this customer only — never a customer user.
        'profit': item.profitability() if _may_see_margin(request, item.organization_id) else None,
        # Phase 35.6 (v3.17.555) — what is waiting to be billed.
        'billable': item.billable_summary(),
        'billing_types': Project.BILLING_TYPES,
    })


@login_required
@require_psa_enabled
def recurring_list(request):
    """Tenant-scoped list of recurring ticket schedules."""
    org = get_request_organization(request)
    qs = RecurringTicketSchedule.objects.select_related('queue', 'priority', 'ticket_type', 'assigned_to')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # Global View: every-customer reach only
        qs = qs.none()
    return render(request, 'psa/recurring_list.html', {
        'schedules': qs.order_by('next_run_at')[:200],
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def recurring_form(request, pk=None):
    from core.models import Organization
    if pk:
        item = get_object_or_404(_for_customer(request, RecurringTicketSchedule.objects.all()), pk=pk)
        org = item.organization
    else:
        item = None
        org = get_request_organization(request)

    queues = Queue.objects.filter(is_active=True)
    priorities = TicketPriority.objects.all()
    types = TicketType.objects.all()
    client_orgs = _customer_orgs(request).filter(is_active=True).order_by('name')

    def _render(selected_org_id=None):
        # v3.17.129 — admins can pre-pick a default assignee for the schedule.
        scope_org_id = (selected_org_id if selected_org_id is not None
                        else (item.organization_id if item else (org.pk if org else None)))
        scope_org = None
        if scope_org_id:
            scope_org = _customer_orgs(request).filter(pk=scope_org_id).first()
        can_assign = _can_assign(request, scope_org) if scope_org else (
            request.user.is_superuser or getattr(request, 'is_staff_user', False)
        )
        eligible_assignees = _eligible_assignees(scope_org).select_related('profile') if can_assign else []
        return render(request, 'psa/recurring_form.html', {
            'item': item,
            'queues': queues, 'priorities': priorities, 'types': types,
            'frequency_choices': RecurringTicketSchedule.FREQUENCY_CHOICES,
            'client_orgs': client_orgs,
            'selected_client_org_id': scope_org_id,
            'can_assign': can_assign,
            'eligible_assignees': eligible_assignees,
        })

    if request.method == 'POST':
        posted_org_id = (request.POST.get('client_org_id') or '').strip()
        if posted_org_id:
            try:
                item_org = _customer_orgs(request).get(pk=int(posted_org_id), is_active=True)
            except (Organization.DoesNotExist, ValueError, TypeError):
                messages.error(request, 'Invalid client.')
                return _render()
        else:
            item_org = org

        if item_org is None:
            messages.error(request, 'Please choose a client for this schedule.')
            return _render()

        name = (request.POST.get('name') or '').strip()
        subject = (request.POST.get('template_subject') or '').strip()
        if not name or not subject:
            messages.error(request, 'Name and template subject are required.')
            return _render(selected_org_id=item_org.pk)
        try:
            queue = queues.get(pk=request.POST.get('queue'))
            priority = priorities.get(pk=request.POST.get('priority'))
            ticket_type = types.get(pk=request.POST.get('ticket_type'))
        except (Queue.DoesNotExist, TicketPriority.DoesNotExist,
                TicketType.DoesNotExist, ValueError):
            messages.error(request, 'Pick a valid queue / priority / type.')
            return _render(selected_org_id=item_org.pk)

        if item is None:
            item = RecurringTicketSchedule(
                organization=item_org,
                queue=queue, priority=priority, ticket_type=ticket_type,
                next_run_at=timezone.now(),
                created_by=request.user,
            )
        else:
            item.organization = item_org
            item.queue = queue
            item.priority = priority
            item.ticket_type = ticket_type
        item.name = name
        item.template_subject = subject
        item.template_body = (request.POST.get('template_body') or '').strip()
        item.frequency = request.POST.get('frequency') or 'monthly'
        try:
            item.interval = max(1, int(request.POST.get('interval') or 1))
        except ValueError:
            item.interval = 1
        item.is_active = request.POST.get('is_active') == 'on'

        first_run = request.POST.get('next_run_at')
        if first_run:
            try:
                from django.utils.dateparse import parse_datetime
                parsed = parse_datetime(first_run)
                if parsed:
                    item.next_run_at = parsed
            except (TypeError, ValueError):
                pass

        client_org_id = request.POST.get('client_org') or ''
        if client_org_id:
            item.client_org = _customer_orgs(request).filter(pk=client_org_id).first()
        else:
            item.client_org = None

        # v3.17.129 — admins can set the default assignee for generated tickets.
        if 'assigned_to' in request.POST and _can_assign(request, item_org):
            from django.contrib.auth.models import User
            posted = (request.POST.get('assigned_to') or '').strip()
            if posted in ('', '0', 'unassigned'):
                item.assigned_to = None
            else:
                try:
                    cand = User.objects.get(pk=int(posted), is_active=True)
                    eligible_ids = set(
                        _eligible_assignees(item_org).values_list('id', flat=True)
                    )
                    if cand.id in eligible_ids:
                        item.assigned_to = cand
                except (User.DoesNotExist, ValueError, TypeError):
                    pass

        item.save()
        messages.success(request, f'Saved schedule "{item.name}".')
        return redirect('psa:recurring_list')

    return _render()


# ---------------------------------------------------------------------------
# Phase 4 — Contracts + Email Ingestion
# ---------------------------------------------------------------------------


@login_required
@require_psa_enabled
def contract_list(request):
    """Tenant-scoped contract list."""
    org = get_request_organization(request)
    qs = Contract.objects.select_related('client_org')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # Global View: every-customer reach only
        qs = qs.none()
    return render(request, 'psa/contract_list.html', {
        'contracts': qs.order_by('-start_date')[:200],
    })


# 75.5: contract form fields only MSP staff change.
_CONTRACT_COMMERCIAL_KEYS = ('total_hours', 'hourly_rate', 'overage_rate', 'payment_terms_days',
                             'bill_bundle_items', 'bundle_items_json')


# 117.42: MSP staff change a billing contract with billing_send_invoices (the
# permission a contract created from a quote needs, quote_contract) or, as
# before, one of the generic create permissions - at the contract's customer,
# not only at the customer selected when the form opened.
_CONTRACT_FORM_PERMS = ('billing_send_invoices', *WRITE_PERMS)


def _require_contract_writer(request, *orgs):
    """403 unless MSP staff hold one of _CONTRACT_FORM_PERMS at every
    customer in `orgs`. Customer users keep their rule (a writing membership,
    customers limited to their own by _customer_orgs)."""
    if request.user.is_superuser or not _is_msp_staff(request):
        return
    for org in orgs:
        if org is not None and not any(_org_perm(request, org, p) for p in _CONTRACT_FORM_PERMS):
            raise PermissionDenied("Your role does not include 'billing_send_invoices' for this customer.")


@login_required
@require_form_write(*_CONTRACT_FORM_PERMS)  # 117.42
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def contract_form(request, pk=None):
    from core.models import Organization
    from ..contract_terms import TERM_TYPES
    if pk:
        item = get_object_or_404(_for_customer(request, Contract.objects.all()), pk=pk)
        _require_contract_writer(request, item.organization_id, item.client_org_id)
        org = item.organization
    else:
        item = None
        org = get_request_organization(request)

    client_orgs = _customer_orgs(request).filter(is_active=True).order_by('name')

    def _render(selected_org_id=None):
        # SLA overrides are rendered into the inputs server-side: filling them
        # from a script meant a save with that script not run cleared them.
        matrix = (item.sla_matrix if item else None) or {}
        priorities = list(TicketPriority.objects.all().order_by('sort_order'))
        # 93.1 / 93.5: the contract's calendar and per-priority coverage.
        from ..models import ContractSLACoverage, SLACalendar
        coverage = ({c.priority_id: c.calendar_id for c in ContractSLACoverage.objects.filter(contract=item)}
                    if item and item.pk else {})
        for p in priorities:
            entry = matrix.get(p.code) if isinstance(matrix.get(p.code), dict) else {}
            p.override_response = entry.get('response_minutes')
            p.override_resolution = entry.get('resolution_minutes')
            p.coverage_calendar_id = coverage.get(p.pk)
        return render(request, 'psa/contract_form.html', {
            'sla_calendars': list(SLACalendar.objects.order_by('name')),
            'item': item,
            'is_msp_staff': _is_msp_staff(request),
            'client_orgs': client_orgs,
            'contract_types': Contract.CONTRACT_TYPES,
            'status_choices': Contract.STATUS_CHOICES,
            'term_types': TERM_TYPES,
            'esign': item.esign_status() if item and item.pk else None,
            'priorities': priorities,
            'selected_client_org_id': selected_org_id if selected_org_id is not None
                                       else (item.organization_id if item else (org.pk if org else None)),
        })

    if request.method == 'POST':
        posted_org_id = (request.POST.get('client_org_id') or '').strip()
        if posted_org_id:
            try:
                item_org = _customer_orgs(request).get(pk=int(posted_org_id), is_active=True)
            except (Organization.DoesNotExist, ValueError, TypeError):
                messages.error(request, 'Invalid client.')
                return _render()
        else:
            item_org = org

        if item_org is None:
            messages.error(request, 'Please choose a client for this contract.')
            return _render()

        # On an edit, a POST that does not carry the name or client keeps
        # the saved ones; posting either blank is still refused.
        name = (request.POST.get('name', item.name if item else '') or '').strip()
        client_org_id = request.POST.get('client_org', str(item.client_org_id) if item else '')
        if not name or not client_org_id:
            messages.error(request, 'Name and client are required.')
            return _render(selected_org_id=item_org.pk)
        try:
            client_org = _customer_orgs(request).get(pk=client_org_id)
        except (Organization.DoesNotExist, ValueError, TypeError):
            messages.error(request, 'Client not found.')
            return _render(selected_org_id=item_org.pk)
        _require_contract_writer(request, item_org.pk, client_org.pk)

        if item is None:
            item = Contract(organization=item_org, client_org=client_org, name=name,
                            created_by=request.user, start_date=timezone.localdate())
        else:
            item.organization = item_org
            item.client_org = client_org
            item.name = name
        # A field the POST does not carry keeps the saved value; only a
        # field posted blank is a clear (see psa/form_fields.py).
        from decimal import Decimal
        from ..form_fields import PostedFields
        f = PostedFields(request.POST)
        item.contract_type = f.choice('contract_type', item.contract_type or 'block_hours',
                                      dict(Contract.CONTRACT_TYPES))
        item.status = f.choice('status', item.status or 'draft', dict(Contract.STATUS_CHOICES))
        item.start_date = f.date('start_date', item.start_date, blank=item.start_date)
        item.end_date = f.date('end_date', item.end_date, blank=None)
        # Term (psa.contract_terms). Anything but month-to-month is activated
        # and billed only after the customer's e-signature.
        from ..contract_terms import normalize as _norm_term, term_errors as _term_errors
        term = f.choice('term_type', item.term_type or 'month_to_month', dict(TERM_TYPES))
        months = f.integer('term_months', item.term_months, blank=None, minimum=1)
        bad_term = _term_errors(term, months)
        if bad_term:
            for e in bad_term:
                messages.error(request, e)
            return _render(selected_org_id=item_org.pk)
        item.term_type, item.term_months = _norm_term(term, months)
        item.notice_period_days = f.integer('notice_period_days', item.notice_period_days, blank=None, minimum=0)
        if item.status == 'active' and (not item.pk or not Contract.objects.filter(pk=item.pk, status='active').exists()):
            esign = item.esign_status()
            if not esign['satisfied']:
                messages.error(request, f'Not activated: {esign["message"]}')
                item.status = (Contract.objects.filter(pk=item.pk).values_list('status', flat=True).first()
                               if item.pk else 'draft') or 'draft'
        elif item.status == 'active':
            esign = item.esign_status(for_billing=True)
            if not esign['satisfied']:
                messages.warning(request, f'Recurring billing of this contract is held: {esign["message"]}')
        # 75.5: hours, rates, payment terms and bundle billing are the MSP's
        # commercial terms; a customer user's edit keeps the saved values.
        is_staff = _is_msp_staff(request)
        if is_staff:
            item.total_hours = f.decimal('total_hours', item.total_hours, minimum=Decimal('0'))
            item.hourly_rate = f.decimal('hourly_rate', item.hourly_rate, minimum=Decimal('0'))
            item.overage_rate = f.decimal('overage_rate', item.overage_rate, minimum=Decimal('0'))
            item.payment_terms_days = f.integer('payment_terms_days', item.payment_terms_days, blank=None,
                                                minimum=0)
            item.bill_bundle_items = f.flag('bill_bundle_items', item.bill_bundle_items, 'contract_flags')
        elif any((request.POST.get(k) or '').strip() for k in _CONTRACT_COMMERCIAL_KEYS):
            messages.warning(request, 'Hours, rates, payment terms and bundled services are set by your '
                                      'service provider; those fields were not changed.')
        item.inclusions = f.text('inclusions', item.inclusions or '')
        item.exclusions = f.text('exclusions', item.exclusions or '')
        item.notes = f.text('notes', item.notes or '')

        # Phase 1 contract-engine fields (rollover, auto-renew, role gates).
        # rolled_over_minutes / rollover_expires_at / parent_contract are
        # intentionally NOT exposed here — they're set by the renewal cron.
        item.rollover_percent = f.decimal('rollover_percent', item.rollover_percent, minimum=Decimal('0'))
        item.rollover_expiry_days = f.integer('rollover_expiry_days', item.rollover_expiry_days, minimum=0)
        # Unticked checkboxes post nothing; `contract_flags` marks that the
        # form rendered them, so their absence means "off" only then.
        item.auto_renew = f.flag('auto_renew', item.auto_renew, 'contract_flags')
        item.proration_enabled = f.flag('proration_enabled', item.proration_enabled, 'contract_flags')
        item.bill_in_arrears = f.flag('bill_in_arrears', item.bill_in_arrears, 'contract_flags')
        item.auto_renew_period_months = f.integer('auto_renew_period_months', item.auto_renew_period_months,
                                                  blank=12, minimum=1) or 12
        # Phase 101: agreement precedence and prepaid-balance policy.
        item.billing_priority = f.integer('billing_priority', item.billing_priority, blank=0, minimum=0)
        item.allow_negative_balance = f.flag('allow_negative_balance', item.allow_negative_balance,
                                             'contract_flags')
        item.low_balance_threshold_hours = f.decimal('low_balance_threshold_hours',
                                                     item.low_balance_threshold_hours, blank=None,
                                                     minimum=Decimal('0'))
        item.billable_role_codes = f.csv_list('billable_role_codes', item.billable_role_codes or [])
        item.excluded_role_codes = f.csv_list('excluded_role_codes', item.excluded_role_codes or [])

        # SLA matrix — POST keys are sla_<code>_response and sla_<code>_resolution.
        # Blank = "use priority default" (drop the override); a key the POST
        # does not carry, or a value that is not a number, keeps the saved one.
        matrix = {code: dict(entry) for code, entry in (item.sla_matrix or {}).items()
                  if isinstance(entry, dict)}
        for p in TicketPriority.objects.all():
            entry = matrix.get(p.code, {})
            for kind in ('response', 'resolution'):
                key = f'{kind}_minutes'
                value = f.integer(f'sla_{p.code}_{kind}', entry.get(key), blank=None, minimum=0)
                if value is None:
                    entry.pop(key, None)
                else:
                    entry[key] = value
            if entry:
                matrix[p.code] = entry
            else:
                matrix.pop(p.code, None)
        item.sla_matrix = matrix
        # 93.1: the contract's working-hours calendar (MSP staff only; the
        # calendars are the MSP's set-up). A key the POST does not carry keeps
        # the saved value; blank clears it.
        coverage_posted = {}
        if is_staff:
            from ..models import SLACalendar
            cal_ids = set(SLACalendar.objects.values_list('pk', flat=True))

            def _cal(raw):
                raw = (raw or '').strip()
                return int(raw) if raw.isdigit() and int(raw) in cal_ids else None
            if 'sla_calendar' in request.POST:
                item.sla_calendar_id = _cal(request.POST.get('sla_calendar'))
            for p in TicketPriority.objects.all():
                key = f'sla_{p.code}_calendar'
                if key in request.POST:
                    coverage_posted[p.pk] = _cal(request.POST.get(key))
        item.save()
        if coverage_posted:
            # 93.5: priority-specific coverage schedules.
            from ..models import ContractSLACoverage
            for prio_id, cal_id in coverage_posted.items():
                if cal_id is None:
                    ContractSLACoverage.objects.filter(contract=item, priority_id=prio_id).delete()
                else:
                    ContractSLACoverage.objects.update_or_create(
                        contract=item, priority_id=prio_id, defaults={'calendar_id': cal_id})
        # Window, client and role gates all decide which time entries count
        # against the allowance, and any of them may have just changed.
        item.recompute_hours_used()

        # Bundle items — JSON payload from the dynamic editor on the form.
        # Reconcile by pk: update existing rows, create new ones, delete
        # those no longer in the submitted list.
        import json

        # A submission that carries no `bundle_items_json` at all is not the
        # same as one carrying an empty list. The empty list means the user
        # cleared every row and the reconciliation below should delete them;
        # a missing field means the editor never ran — which is exactly what
        # issue #147 was, and it made saving a contract for any other reason
        # silently delete a bundle the form had never even shown as removed.
        # Auto-renewal copies bundle items onto the renewal contract, so rows
        # can exist without this form ever having created them.
        #
        # An empty string is the editor's untouched state too: the hidden
        # field renders blank and is only filled once the editor serializes,
        # so a blank value means "no bundle submitted", never "clear it". The
        # editor posts `[]` when the user removes every row.
        bundle_json = (request.POST.get('bundle_items_json') or '').strip()
        bundle_rows = None
        if bundle_json:
            try:
                bundle_rows = json.loads(bundle_json)
            except (ValueError, TypeError):
                f.malformed.append('bundled services')

        if isinstance(bundle_rows, list) and is_staff:
            from psa.models import ContractBundleItem
            from pricing import catalog as _catalog
            from decimal import Decimal, InvalidOperation

            def _row_decimal(row, key, current):
                raw = row.get(key)
                if raw is None or str(raw).strip() == '':
                    return current
                try:
                    value = Decimal(str(raw).strip())
                except (InvalidOperation, ValueError):
                    f.malformed.append(f'bundled service {key.replace("_", " ")}')
                    return current
                if not value.is_finite() or value < 0:
                    f.malformed.append(f'bundled service {key.replace("_", " ")}')
                    return current
                return value

            periods = ('one_time', 'monthly', 'quarterly', 'yearly')
            seen_pks = set()
            for i, row in enumerate(bundle_rows):
                if not isinstance(row, dict):
                    continue
                row_pk = row.get('pk') or ''
                existing = None
                if row_pk:
                    try:
                        existing = ContractBundleItem.objects.filter(
                            pk=int(row_pk), contract=item
                        ).first()
                    except (ValueError, TypeError):
                        existing = None
                row_name = str(row.get('name') or '').strip()
                if not row_name:
                    # A row that still names an existing line but carries no
                    # name is malformed, not a removal — removing a line drops
                    # it from the list. Keep it as saved.
                    if existing:
                        seen_pks.add(existing.pk)
                    continue
                qty = _row_decimal(row, 'quantity', existing.quantity if existing else Decimal('1'))
                price = _row_decimal(row, 'unit_price', existing.unit_price if existing else Decimal('0'))
                period = row.get('recurring_period')
                if period not in periods:
                    period = existing.recurring_period if existing else 'monthly'
                unit_label = row.get('unit_label')
                if unit_label is None:
                    unit_label = existing.unit_label if existing else ''

                target = existing or ContractBundleItem(contract=item)
                target.name = row_name[:200]
                target.quantity = qty
                target.unit_label = str(unit_label)[:40]
                target.unit_price = price
                target.recurring_period = period
                target.sort_order = i
                # 68.3: the price book item picked for the row ('price_book_item'
                # in the row; absent = unchanged). An unchanged link keeps its
                # snapshot; nothing re-prices a line.
                if 'price_book_item' in row:
                    ref = str(row.get('price_book_item') or '').strip()
                    if not ref:
                        if target.price_book_item_id:
                            _catalog.clear_link(target)
                    elif str(target.price_book_item_id or '') != ref:
                        pbi = _catalog.item_for_client(ref, client_org)
                        if pbi is None:
                            f.malformed.append('bundled service price book item')
                        else:
                            _catalog.link_line(target, pbi, client_org, contract=item)
                target.save()
                seen_pks.add(target.pk)

            # Delete rows the user removed (pks in DB but not in submitted JSON)
            item.bundle_items.exclude(pk__in=seen_pks).delete()

        AuditLog.log(
            user=request.user, action='update' if pk else 'create',
            organization=item_org,
            object_type='psa.Contract', object_id=item.pk,
            object_repr=str(item),
            description=f'{"Updated" if pk else "Created"} contract "{item.name}"',
            ip_address=_client_ip(request), path=request.path,
        )
        f.warn(request, f'Saved "{item.name}"')
        messages.success(request, f'Saved "{item.name}".')
        return redirect('psa:contract_detail', pk=item.pk)

    return _render()


@login_required
@require_psa_enabled
def contract_detail(request, pk):
    """Read-only contract detail with bundle items + profitability snapshot.

    v3.17.130 — Phase 1.2 of the contract engine.
    """
    org = get_request_organization(request)
    qs = Contract.objects.select_related('client_org', 'organization', 'parent_contract')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # Global View: every-customer reach only
        qs = qs.none()
    item = get_object_or_404(qs, pk=pk)

    bundle_items = item.bundle_items.all()
    # Revenue / cost / margin are the MSP's numbers (see _may_see_margin).
    snapshot = item.profitability_snapshot() if _may_see_margin(request, item.organization_id) else None

    # Pull priority list so we can render the SLA-matrix preview with
    # human labels alongside any per-priority overrides.
    priorities = list(TicketPriority.objects.all().order_by('sort_order'))

    from core import workflow_links
    return render(request, 'psa/contract_detail.html', {
        'item': item,
        'client_url': workflow_links.client_url(request, item.client_org_id),
        'contract_doc_links': workflow_links.contract_doc_links(request, item),
        'bundle_items': bundle_items,
        'snapshot': snapshot,
        'priorities': priorities,
        'effective_hours_remaining': item.effective_hours_remaining(),
        'renewal_history': item.renewals.all().order_by('-start_date') if hasattr(item, 'renewals') else [],
        'esign': item.esign_status(for_billing=item.status == 'active'),
        # 68.2: plans this contract may reference (MSP staff only).
        'apply_plans': (_plans_for(item.client_org) if _is_msp_staff(request) else []),
    })


def _plans_for(client):
    from pricing.catalog import plans_for_client
    return list(plans_for_client(client).order_by('name'))


# ---------------------------------------------------------------------------
# Phase 5 — Quotes + Expenses
# ---------------------------------------------------------------------------


@login_required
@require_psa_enabled
def quote_list(request):
    org = get_request_organization(request)
    qs = Quote.objects.select_related('client_org', 'created_by', 'signature')
    if org is not None:
        qs = _quote_scope(request, qs)
    elif not (request.user.is_superuser or getattr(request, 'is_staff_user', False)):  # else branch scopes staff
        qs = qs.none()
    else:
        qs = _quotes_viewable(request, qs)
    status = request.GET.get('status')
    if status in {'draft', 'sent', 'accepted', 'rejected', 'expired'}:
        qs = qs.filter(status=status)
    return render(request, 'psa/quote_list.html', {
        'quotes': qs.order_by('-created_at')[:200],
        'status_filter': status or '',
    })


def _quote_apply_contract_terms(item, post, client_org):
    """68.2 / 70.1: the quote's service plan and contract terms from the form
    (fields ct_*). Blank included hours and SLA are filled from the plan.
    Returns an error message, or '' when applied."""
    from decimal import Decimal, InvalidOperation
    from pricing.catalog import plans_for_client
    plan_id = (post.get('ct_service_plan') or '').strip()
    plan = None
    if plan_id:
        plan = plans_for_client(client_org).filter(pk=plan_id if plan_id.isdigit() else 0).first()
        if plan is None:
            return 'That service plan is inactive or another customer\'s own plan.'
    terms = {}
    for key in ('included_hours', 'hourly_rate', 'overage_rate'):
        raw = (post.get(f'ct_{key}') or '').strip()
        if not raw:
            continue
        try:
            v = Decimal(raw)
        except InvalidOperation:
            return f'{key.replace("_", " ").capitalize()} is not a number.'
        if not v.is_finite() or v < 0:
            return f'{key.replace("_", " ").capitalize()} must be zero or more.'
        terms[key] = f'{v.quantize(Decimal("0.01"))}'
    raw = (post.get('ct_payment_terms_days') or '').strip()
    if raw:
        if not raw.isdigit() or int(raw) > 365:
            return 'Payment terms are a number of days from 0 to 365.'
        terms['payment_terms_days'] = int(raw)
    for key in ('inclusions', 'exclusions'):
        v = (post.get(f'ct_{key}') or '').strip()
        if v:
            terms[key] = v[:4000]
    prior = item.contract_terms if isinstance(item.contract_terms, dict) else {}
    if plan is not None:
        if 'included_hours' not in terms and plan.included_support_hours is not None:
            terms['included_hours'] = f'{plan.included_support_hours:.2f}'
        sla = prior.get('sla_matrix') if (item.service_plan_id == plan.pk) else None
        if sla or plan.sla_matrix:
            terms['sla_matrix'] = dict(sla or plan.sla_matrix)
    item.service_plan = plan
    item.contract_terms = terms
    return ''


@login_required
@require_form_write('quotes_edit')  # 117.42
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def quote_form(request, pk=None):
    from core.models import Organization, SystemSetting
    _require_quote_writer(request)
    if pk:
        item = get_object_or_404(_for_customer(request, Quote.objects.all()), pk=pk)
        org = item.organization
        _require_org_perm(request, item.organization_id, 'crm_manage_pipeline')
        _require_org_perm(request, item.organization_id, 'quotes_edit')  # 64.8
        if item.is_signature_locked:
            # The signature is bound to this exact content (lines, totals,
            # terms): changing it would make the signature describe a quote
            # the customer never saw.
            messages.error(request, f'Quote {item.quote_number} was signed by the customer, so it can no '
                                    'longer be edited. Create a new quote for any change.')
            return redirect('psa:quote_detail', pk=item.pk)
    else:
        item = None
        org = get_request_organization(request)

    client_orgs = _customer_orgs(request).filter(is_active=True).order_by('name')

    from pricing.models import ServicePlan as _ServicePlan

    def _render(selected_org_id=None):
        settings = SystemSetting.get_settings()
        default_tax_rate = settings.psa_default_tax_rate if not item else item.tax_rate
        from customer360.standards import document_context as _standards_context
        return render(request, 'psa/quote_form.html', {
            # 116.7: standards warnings for the saved lines (edit only).
            **(_standards_context(request, 'quote', item) if item and item.pk else {}),
            'item': item,
            'client_orgs': client_orgs,
            'status_choices': Quote.STATUS_CHOICES,
            'line_items': item.line_items.select_related('price_book_item') if item else [],
            'default_tax_rate': default_tax_rate,
            # 68.2 / 70.1: plan and contract terms signed with the quote.
            'service_plans': _ServicePlan.objects.filter(is_active=True).select_related('organization')
                                             .order_by('organization_id', 'name'),
            'contract_terms': item.normalized_contract_terms() if item else {},
            'selected_client_org_id': selected_org_id if selected_org_id is not None
                                       else (item.organization_id if item else (org.pk if org else None)),
        })

    if request.method == 'POST':
        posted_org_id = (request.POST.get('client_org_id') or '').strip()
        if posted_org_id:
            try:
                item_org = _customer_orgs(request).get(pk=int(posted_org_id), is_active=True)
            except (Organization.DoesNotExist, ValueError, TypeError):
                messages.error(request, 'Invalid client.')
                return _render()
        else:
            item_org = org

        if item_org is None:
            messages.error(request, 'Please choose a client for this quote.')
            return _render()
        _require_org_perm(request, item_org, 'crm_manage_pipeline')
        _require_org_perm(request, item_org, 'quotes_edit')  # 64.8

        # On an edit, a POST that does not carry the title or client keeps
        # the saved ones; posting either blank is still refused.
        title = (request.POST.get('title', item.title if item else '') or '').strip()
        client_org_id = request.POST.get('client_org', str(item.client_org_id) if item else '')
        if not title or not client_org_id:
            messages.error(request, 'Title and client are required.')
            return _render(selected_org_id=item_org.pk)
        try:
            client_org = _customer_orgs(request).get(pk=client_org_id)
        except (Organization.DoesNotExist, ValueError, TypeError):
            messages.error(request, 'Client not found.')
            return _render(selected_org_id=item_org.pk)

        if item is None:
            item = Quote(organization=item_org, client_org=client_org, title=title,
                         created_by=request.user)
        else:
            item.organization = item_org
            item.client_org = client_org
            item.title = title
        # Missing fields keep the saved value, malformed ones too (reported);
        # only a field posted blank clears (see psa/form_fields.py).
        from decimal import Decimal
        from ..form_fields import PostedFields
        f = PostedFields(request.POST)
        item.description = f.text('description', item.description or '')
        status_before = item.status if pk else 'draft'
        item.status = f.choice('status', item.status or 'draft', dict(Quote.STATUS_CHOICES))
        # Sending is gated on tax (tax.document_hooks.gate_send, below): the
        # quote stays a draft until its tax is determined.
        requested_sent = item.status == 'sent' and status_before == 'draft'
        if requested_sent:
            item.status = 'draft'
        if item.status == 'accepted' and status_before != 'accepted':
            # Accepted only by the customer's e-signature (Quote.save refuses
            # it too); keep the previous status and say why.
            esign = item.esign_status() if item.pk else {'satisfied': False}
            if not esign['satisfied']:
                item.status = status_before if status_before != 'accepted' else 'draft'
                messages.warning(request, 'A quote is accepted only when the customer e-signs it on the sign '
                                          'page; the status was left unchanged.')
        item.valid_until = f.date('valid_until', item.valid_until, blank=None)
        if not pk:
            # Explicit, never a silent zero: tax.document_hooks reports
            # "tax not configured" when no rate or tax mode applies.
            from tax.document_hooks import default_tax_rate
            default_tax = default_tax_rate(item_org)
        else:
            default_tax = item.tax_rate
        item.tax_rate = f.decimal('tax_rate', default_tax, minimum=Decimal('0'), maximum=Decimal('1'))
        if request.POST.get('ct_present'):
            problem = _quote_apply_contract_terms(item, request.POST, client_org)
            if problem:
                messages.error(request, problem)
                return _render(selected_org_id=item_org.pk)
        item.save()

        # Replace line items if posted. No `li_description` at all leaves
        # the lines alone; so does a submission whose columns do not line up
        # or that carries a quantity or price that is not a number — the
        # lines are replaced wholesale, so a partly-readable set would lose
        # rows. Removing the last row in the editor blanks it, which clears.
        line_descs = request.POST.getlist('li_description')
        line_qtys = request.POST.getlist('li_quantity')
        line_prices = request.POST.getlist('li_unit_price')
        # 68.3: optional price book item and line id per row (the item picker).
        line_items_ref = request.POST.getlist('li_item')
        line_ids = request.POST.getlist('li_id')
        rows = None
        if line_descs:
            if (len(line_qtys) != len(line_descs) or len(line_prices) != len(line_descs)
                    or (line_items_ref and len(line_items_ref) != len(line_descs))
                    or (line_ids and len(line_ids) != len(line_descs))):
                f.malformed.append('line items')
            else:
                rows = []
                n = len(line_descs)
                refs = line_items_ref or [''] * n
                ids = line_ids or [''] * n
                for d, q, p, ref, lid in zip(line_descs, line_qtys, line_prices, refs, ids):
                    if not (d or '').strip():
                        continue
                    bad = []
                    qd = _parse_line_decimal(q, Decimal('1'), bad, 'line quantity')
                    pd = _parse_line_decimal(p, Decimal('0'), bad, 'line unit price')
                    if bad:
                        f.malformed.extend(bad)
                        rows = None
                        break
                    rows.append((d.strip()[:300], qd, pd, (ref or '').strip(), (lid or '').strip()))
        if rows is not None:
            from pricing import catalog as _catalog
            old_lines = {str(li.pk): li for li in item.line_items.all()}
            new_lines = []
            for i, (d, qd, pd, ref, lid) in enumerate(rows):
                li = QuoteLineItem(quote=item, sort_order=i, description=d, quantity=qd, unit_price=pd)
                if ref:
                    pbi = _catalog.item_for_client(ref, client_org)
                    prior = old_lines.get(lid)
                    if pbi is None:
                        f.malformed.append('price book item')
                    elif prior is not None and prior.price_book_item_id == pbi.pk:
                        _catalog.copy_snapshot(prior, li)   # never re-priced
                    else:
                        res = _catalog.link_line(li, pbi, client_org)
                        if res.below_minimum or (res.minimum_price is not None and pd < res.minimum_price):
                            messages.warning(request, f'{pbi.sku}: the price {pd} is below the item minimum '
                                                      f'{res.minimum_price}; it needs discount approval.')
                new_lines.append(li)
            item.line_items.all().delete()
            for li in new_lines:
                li.save()
        item.recompute_totals()
        from tax.document_hooks import gate_send, on_document_saved
        on_document_saved(item, request)
        if requested_sent:
            # 116.7: a category whose standard needs approval holds the quote
            # as a draft until the conflict is accepted (saving is not blocked).
            from customer360.standards import blocking_findings, blocking_message
            _blocking = blocking_findings('quote', item)
            if _blocking:
                messages.warning(request, blocking_message(_blocking))
                messages.warning(request, f'"{item.quote_number}" was saved as a draft.')
            elif gate_send(item, request):
                item.status = 'sent'
                item.sent_at = item.sent_at or timezone.now()
                item.save(update_fields=['status', 'sent_at', 'updated_at'])
            else:
                messages.warning(request, f'"{item.quote_number}" was saved as a draft.')

        f.warn(request, f'Saved "{item.quote_number}"')
        messages.success(request, f'Saved "{item.quote_number}".')
        return redirect('psa:quote_list')

    return _render()


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def quote_accept(request, pk):
    _require_quote_writer(request)
    org = get_request_organization(request)
    qs = Quote.objects.all()
    qs = _quote_scope(request, qs)
    item = get_object_or_404(qs, pk=pk)
    _require_org_perm(request, item.organization_id, 'crm_manage_pipeline')
    _require_org_perm(request, item.organization_id, 'quotes_edit')  # 64.8
    # Phase 20 v7 (v3.17.275): block acceptance while approvals are open.
    if item.has_open_approvals:
        messages.error(
            request,
            f'Quote {item.quote_number} has open approvals — resolve the '
            f'chain at /psa/approvals/ before accepting.',
        )
        return redirect('psa:quote_detail', pk=item.pk)
    create = request.POST.get('create_ticket') == 'on'
    create_proj = request.POST.get('create_project') == 'on'
    queue = Queue.objects.filter(is_active=True).first()
    priority = TicketPriority.objects.first()
    ttype = TicketType.objects.first()
    status = TicketStatus.objects.filter(slug='new').first()
    try:
        item.mark_accepted(user=request.user, create_ticket=create,
                           queue=queue, priority=priority,
                           ticket_type=ttype, status=status,
                           create_project=create_proj)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect('psa:quote_detail', pk=item.pk)
    AuditLog.log(
        user=request.user, action='update',
        organization=org or item.organization,
        object_type='psa.Quote', object_id=item.pk,
        object_repr=item.quote_number,
        description=(
            f'Accepted quote {item.quote_number}; '
            f'ticket={item.converted_ticket_id or "—"}; '
            f'project={item.converted_project_id or "—"}'
        ),
        ip_address=_client_ip(request), path=request.path,
    )
    if item.converted_project:
        messages.success(
            request,
            f'Accepted. Project "{item.converted_project.name}" created'
            + (f' (ticket {item.converted_ticket.ticket_number}).' if item.converted_ticket else '.'),
        )
        return redirect('psa:project_detail', pk=item.converted_project.pk)
    if item.converted_ticket:
        messages.success(request, f'Accepted. Ticket {item.converted_ticket.ticket_number} created.')
        return redirect('psa:ticket_detail', ticket_number=item.converted_ticket.ticket_number)
    messages.success(request, 'Quote accepted.')
    return redirect('psa:quote_list')


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def quote_send_for_approval(request, pk):
    """Phase 20 v4 (v3.17.270): route a quote through a PSAApproval chain.

    POST fields:
      - threshold: optional; quotes at or above this dollar total get a
                   2-stage manager → director chain. Below, single stage.
                   Empty / 0 means single stage regardless of total.
    """
    from core.models import SystemSetting
    _require_quote_writer(request)
    org = get_request_organization(request)
    qs = Quote.objects.all()
    qs = _quote_scope(request, qs)
    item = get_object_or_404(qs, pk=pk)
    _require_org_perm(request, item.organization_id, 'crm_manage_pipeline')
    _require_org_perm(request, item.organization_id, 'quotes_edit')  # 64.8

    threshold_raw = (request.POST.get('threshold') or '').strip()
    threshold = None
    if threshold_raw:
        try:
            threshold = float(threshold_raw)
        except (TypeError, ValueError):
            threshold = None
    if threshold is None or threshold <= 0:
        # Fall back to SystemSetting.invoice_approval_threshold_total
        # which the org already configured for invoice gating.
        try:
            ss = SystemSetting.get_settings()
            threshold = float(ss.invoice_approval_threshold_total or 0) or None
        except Exception:
            threshold = None

    chain = item.send_for_approval(user=request.user,
                                    default_threshold_total=threshold)
    n = len(chain)
    AuditLog.log(
        user=request.user, action='create',
        organization=org or item.organization,
        object_type='psa.Quote', object_id=item.pk,
        object_repr=item.quote_number,
        description=f'Routed quote {item.quote_number} through {n}-stage approval chain',
        ip_address=_client_ip(request), path=request.path,
    )
    if n == 1 and chain[0].status == 'pending':
        messages.success(request, f'Sent {item.quote_number} for single-stage approval.')
    else:
        messages.success(request,
                         f'Sent {item.quote_number} for {n}-stage approval routing.')
    return redirect('psa:quote_detail', pk=item.pk)


# ---------------------------------------------------------------------------
# Project tasks (Workstream 3 expansion)
# ---------------------------------------------------------------------------


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def project_task_add(request, pk):
    org = get_request_organization(request)
    qs = Project.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    project = get_object_or_404(qs, pk=pk)

    title = (request.POST.get('title') or '').strip()
    if not title:
        messages.error(request, 'Task title is required.')
        return redirect('psa:project_detail', pk=project.pk)

    # v3.17.129 — admins can pick the task's assignee from any eligible tech
    # in the project's org (falls back to creator-assignment if not allowed).
    initial_assignee = None
    posted_assignee = (request.POST.get('assigned_to') or '').strip()
    if posted_assignee and _can_assign(request, project.organization):
        from django.contrib.auth.models import User
        try:
            cand = User.objects.get(pk=int(posted_assignee), is_active=True)
            eligible_ids = set(
                _eligible_assignees(project.organization).values_list('id', flat=True)
            )
            if cand.id in eligible_ids:
                initial_assignee = cand
        except (User.DoesNotExist, ValueError, TypeError):
            pass

    from ..models import ProjectTask
    ProjectTask.objects.create(
        project=project,
        title=title[:300],
        description=(request.POST.get('description') or '').strip()[:5000],
        is_milestone=request.POST.get('is_milestone') == 'on',
        due_date=request.POST.get('due_date') or None,
        created_by=request.user,
        assigned_to=initial_assignee,
        sort_order=project.tasks.count(),
    )
    messages.success(request, f'Added task "{title}".')
    return redirect('psa:project_detail', pk=project.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def project_task_update(request, task_pk):
    from ..models import ProjectTask
    org = get_request_organization(request)
    qs = ProjectTask.objects.select_related('project')
    if org is not None:
        qs = qs.filter(project__organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    task = get_object_or_404(qs, pk=task_pk)

    new_status = request.POST.get('status')
    changed = False
    if new_status in {'todo', 'in_progress', 'blocked', 'done', 'cancelled'}:
        task.status = new_status
        changed = True
    # v3.17.129 — admins can reassign a project task. Posting `assigned_to`
    # with empty value clears the assignee.
    if 'assigned_to' in request.POST and _can_assign(request, task.project.organization):
        from django.contrib.auth.models import User
        posted = (request.POST.get('assigned_to') or '').strip()
        if posted in ('', '0', 'unassigned'):
            task.assigned_to = None
            changed = True
        else:
            try:
                cand = User.objects.get(pk=int(posted), is_active=True)
                eligible_ids = set(
                    _eligible_assignees(task.project.organization).values_list('id', flat=True)
                )
                if cand.id in eligible_ids:
                    task.assigned_to = cand
                    changed = True
            except (User.DoesNotExist, ValueError, TypeError):
                pass
    if changed:
        task.save()
        messages.success(request, f'Updated "{task.title}".')
    return redirect('psa:project_detail', pk=task.project.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def project_task_delete(request, task_pk):
    from ..models import ProjectTask
    org = get_request_organization(request)
    qs = ProjectTask.objects.select_related('project')
    if org is not None:
        qs = qs.filter(project__organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    task = get_object_or_404(qs, pk=task_pk)
    project_pk = task.project_id
    title = task.title
    task.delete()
    messages.success(request, f'Deleted "{title}".')
    return redirect('psa:project_detail', pk=project_pk)


# ---------------------------------------------------------------------------
# Workflow Rules (Workstream 9)
# ---------------------------------------------------------------------------


@login_required
@require_psa_enabled
def workflow_rule_list(request):
    """Workflow rules are MSP-level config — they apply to ANY ticket, so the
    list ignores the client switcher. A technician with a narrowed client
    scope sees the rules of their customers plus the MSP-wide ones
    (read-only); see psa.workflow_access."""
    _staff_or_403(request)  # MSP-wide automation: technicians only
    from ..models import WorkflowRule
    from .. import workflow_access
    qs = workflow_access.visible_rules(
        WorkflowRule.objects.select_related('organization').order_by('sort_order', 'name'), request.user)
    rules = list(qs[:200])
    return render(request, 'psa/workflow_rule_list.html', {
        'rules': rules,
        'editable_ids': workflow_access.editable_rule_ids(request.user, rules),
        'can_manage': workflow_access.can_manage(request.user),
    })


@login_required
@require_psa_enabled
def workflow_template_list(request):
    """Phase 14 v9 (v3.17.288): list workflow rule templates and offer
    one-click instantiation against the active org."""
    # Offers only the customers the caller may write rules for.
    _staff_or_403(request)
    from ..models import WorkflowRuleTemplate
    from .. import workflow_access
    qs = WorkflowRuleTemplate.objects.order_by('category', 'name')
    return render(request, 'psa/workflow_template_list.html', {
        'templates': qs,
        'organizations': workflow_access.editable_organizations(request.user)[:500],
        'can_manage': workflow_access.can_manage(request.user),
        'can_msp_wide': workflow_access.can_edit_org(request.user, None),
    })


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def workflow_template_instantiate(request, pk):
    """Phase 14 v9 (v3.17.288): clone a template into a new
    WorkflowRule. Optional `organization` POST field scopes it to a
    specific client; blank = MSP-wide."""
    from ..models import WorkflowRuleTemplate
    from core.models import Organization
    from .. import workflow_access
    # Customer users never qualify (a customer Owner/Admin once could create
    # a rule for every customer's tickets).
    _staff_or_403(request)
    _workflow_manager_or_403(request)
    template = get_object_or_404(WorkflowRuleTemplate, pk=pk)

    org = None
    org_id = (request.POST.get('organization') or '').strip()
    if org_id:
        try:
            org = Organization.objects.get(pk=int(org_id), is_active=True)
        except (Organization.DoesNotExist, ValueError):
            raise Http404()
    if not workflow_access.can_edit_org(request.user, org.pk if org else None):
        scope = workflow_access.client_scope(request.user)
        if org is not None and scope is not None and org.pk not in scope:
            raise Http404()
        raise PermissionDenied("You don't have the 'psa_manage_workflow_rules' permission for this scope.")

    name_override = (request.POST.get('name') or '').strip() or None
    rule = template.instantiate(
        organization=org, name_override=name_override,
        created_by=request.user,
    )
    AuditLog.log(
        user=request.user, action='create',
        organization=org or rule.organization,
        object_type='psa.WorkflowRule', object_id=rule.pk,
        object_repr=rule.name,
        description=f'Instantiated rule from template "{template.name}"',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Created rule "{rule.name}" from template.')
    return redirect('psa:workflow_rule_edit', pk=rule.pk)


@login_required
@require_psa_enabled
def workflow_suggestion_list(request):
    """Phase 14 v13 (v3.17.290): list pending workflow suggestions
    generated by the OPTIONAL AI engine. Shows summary + suggested
    payload + accept/dismiss buttons. The list is empty when
    `psa_ai_enabled=False` so admins on AI-disabled installs see
    nothing."""
    from ..models import WorkflowSuggestion
    from core.models import SystemSetting
    from psa.visibility import is_msp_staff
    ss = SystemSetting.get_settings()
    # AI-derived suggestions are technician material (v3.17.646).
    ai_enabled = bool(getattr(ss, 'psa_ai_enabled', False)) and is_msp_staff(request.user)
    # Scoped to the caller's organizations: these carry AI-derived summaries
    # and rationales about a client's ticket patterns, and the list was
    # previously rendering every tenant's to any signed-in user.
    qs = scope_to_request(
        WorkflowSuggestion.objects.order_by('-generated_at'), request,
    )
    if ai_enabled:
        qs = qs.filter(status='pending')
    else:
        qs = qs.none()
    return render(request, 'psa/workflow_suggestion_list.html', {
        'suggestions': qs[:100],
        'ai_enabled': ai_enabled,
    })


@login_required
@require_admin
@require_psa_enabled
@require_http_methods(['POST'])
def workflow_suggestion_decide(request, pk):
    """Accept or dismiss a workflow suggestion. POST `action=accept|dismiss`."""
    from ..models import WorkflowSuggestion
    from core.models import SystemSetting
    ss = SystemSetting.get_settings()
    if not getattr(ss, 'psa_ai_enabled', False):
        messages.error(request, 'AI features are disabled in System Settings.')
        return redirect('psa:workflow_suggestion_list')
    _staff_or_403(request)
    s = get_scoped_object_or_404(WorkflowSuggestion, request, pk=pk)
    from psa_ai.permissions import has_capability
    if not has_capability(request.user, s.organization, 'create_workflow'):
        raise Http404()
    action = (request.POST.get('action') or '').strip()
    if action == 'accept':
        rule = s.accept(user=request.user)
        AuditLog.log(
            user=request.user, action='create',
            organization=rule.organization,
            object_type='psa.WorkflowRule', object_id=rule.pk,
            object_repr=rule.name,
            description=f'Accepted suggestion #{s.pk}: {s.summary[:200]}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Accepted suggestion → rule "{rule.name}".')
        return redirect('psa:workflow_rule_edit', pk=rule.pk)
    elif action == 'dismiss':
        s.dismiss(user=request.user)
        messages.info(request, 'Suggestion dismissed.')
    else:
        messages.error(request, 'Pick accept or dismiss.')
    return redirect('psa:workflow_suggestion_list')


def _workflow_manager_or_403(request):
    """Roles registry permission psa_manage_workflow_rules (Phase 64.8),
    replacing @require_admin on the workflow rule pages."""
    from .. import workflow_access
    if not workflow_access.can_manage(request.user):
        from accounts.role_audit import record_denied
        record_denied(request, workflow_access.PERM)
        raise PermissionDenied("You don't have the 'psa_manage_workflow_rules' permission.")


def _workflow_rule_for_edit(request, pk):
    """The rule `pk` if the caller may change it: 404 when it is another
    customer's (outside the client scope), 403 when visible but read-only
    (MSP-wide rules for a restricted technician)."""
    from ..models import WorkflowRule
    from .. import workflow_access
    item = get_object_or_404(workflow_access.visible_rules(WorkflowRule.objects.all(), request.user), pk=pk)
    if not workflow_access.can_edit_rule(request.user, item):
        raise PermissionDenied('You may not change this workflow rule.')
    return item


@login_required
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def workflow_rule_form(request, pk=None):
    """Create/edit an MSP-level workflow rule. The rule's organization is
    optional — leave blank to apply to every client's tickets, or pick a
    specific client to scope it. No 'pick a client first' requirement.

    Phase 14: the builder edits both branches (then / otherwise), chained
    rules (fire_rule) and the once-per-ticket guard. The definition is
    validated (action types, required settings, fire_rule targets, loops)
    before it is saved; on an error the form comes back with what was
    entered."""
    from ..models import WorkflowRule
    from core.models import Organization
    from .. import workflow_graph
    import json as _json
    from .. import workflow_access
    # Rules run on customers' tickets; customer users never write them.
    _staff_or_403(request)
    _workflow_manager_or_403(request)
    item = _workflow_rule_for_edit(request, pk) if pk else None

    if request.method == 'POST':
        errors = []
        name = (request.POST.get('name') or '').strip()
        trigger = request.POST.get('trigger') or ''
        if not name or trigger not in {c[0] for c in WorkflowRule.TRIGGER_CHOICES}:
            errors.append('Name and a valid trigger are required.')
        parsed = {}
        for field, default, label in (('conditions', '{}', 'Conditions'), ('actions', '[]', 'Actions'),
                                      ('else_actions', '[]', 'Otherwise actions')):
            try:
                parsed[field] = _json.loads(request.POST.get(field) or default)
            except _json.JSONDecodeError:
                errors.append(f'{label} must be valid JSON.')
                parsed[field] = None
        # Optional client scope
        scoped_org = None
        org_id = (request.POST.get('organization') or '').strip()
        if org_id:
            try:
                scoped_org = Organization.objects.get(pk=int(org_id))
            except (Organization.DoesNotExist, ValueError):
                scoped_org = None
                errors.append('Pick a customer from the list.')
        # Server-side scope check (the dropdown only offers allowed ones):
        # a restricted technician cannot pick another customer, nor MSP-wide.
        if not errors and not workflow_access.can_edit_org(request.user, scoped_org.pk if scoped_org else None):
            errors.append('You may not create rules for every customer; pick one of your customers.'
                          if scoped_org is None else 'Pick a customer from the list.')
            scoped_org = None
        if not errors:
            errors = workflow_graph.validate(name, parsed['conditions'], parsed['actions'],
                                             parsed['else_actions'], rule=item, organization=scoped_org)
        if not errors:
            errors = workflow_access.reference_problems(request.user, scoped_org, parsed['actions'],
                                                        parsed['else_actions'])
        limits, limit_errors = _workflow_limit_fields(request, item, scoped_org)
        errors = list(errors) + limit_errors
        if errors:
            for e in errors:
                messages.error(request, e)
            return _workflow_rule_form_render(request, item, posted={
                'name': name, 'trigger': trigger, 'description': request.POST.get('description') or '',
                'organization_id': scoped_org.pk if scoped_org else None,
                'is_active': request.POST.get('is_active') == 'on',
                'fire_once_per_ticket': request.POST.get('fire_once_per_ticket') == 'on',
                'sort_order': request.POST.get('sort_order') or 0,
                'conditions': request.POST.get('conditions') or '{}',
                'actions': request.POST.get('actions') or '[]',
                'else_actions': request.POST.get('else_actions') or '[]',
                'max_fires_per_hour': request.POST.get('max_fires_per_hour') or None,
                'max_fires_per_ticket_per_hour': request.POST.get('max_fires_per_ticket_per_hour') or None,
                'charge_auto_limit': (request.POST.get('charge_auto_limit') or None) if 'charge_auto_limit' in request.POST
                else (item.charge_auto_limit if item else None),
            })

        if item is None:
            item = WorkflowRule(name=name, trigger=trigger, created_by=request.user,
                                organization=scoped_org)
        else:
            item.name = name
            item.trigger = trigger
            item.organization = scoped_org
        item.description = (request.POST.get('description') or '').strip()
        item.conditions = parsed['conditions']
        item.actions = parsed['actions']
        item.else_actions = parsed['else_actions']
        item.is_active = request.POST.get('is_active') == 'on'
        item.fire_once_per_ticket = request.POST.get('fire_once_per_ticket') == 'on'
        for field, value in limits.items():
            setattr(item, field, value)
        try:
            item.sort_order = max(0, int(request.POST.get('sort_order') or 0))
        except ValueError:
            item.sort_order = 0
        item.save()
        messages.success(request, f'Saved rule "{item.name}".')
        return redirect('psa:workflow_rule_list')

    return _workflow_rule_form_render(request, item)


def _workflow_rule_form_render(request, item, posted=None):
    from django.contrib.auth.models import Group
    from ..workflow_engine import LIMIT_CEILING, default_limits
    from ..models import WorkflowRule
    from .. import workflow_access
    import json as _json

    def pretty(raw, fallback):
        try:
            return _json.dumps(_json.loads(raw), indent=2)
        except (TypeError, ValueError):
            return raw if isinstance(raw, str) else _json.dumps(fallback)

    if posted is not None:
        state = dict(posted)
        conditions_pretty = pretty(posted['conditions'], {})
        actions_pretty = pretty(posted['actions'], [])
        else_pretty = pretty(posted['else_actions'], [])
    else:
        state = {
            'name': item.name if item else '', 'trigger': item.trigger if item else '',
            'description': item.description if item else '',
            'organization_id': item.organization_id if item else None,
            'is_active': item.is_active if item else True,
            'fire_once_per_ticket': item.fire_once_per_ticket if item else False,
            'sort_order': item.sort_order if item else 0,
            'max_fires_per_hour': item.max_fires_per_hour if item else None,
            'max_fires_per_ticket_per_hour': item.max_fires_per_ticket_per_hour if item else None,
            'charge_auto_limit': item.charge_auto_limit if item else None,
        }
        conditions_pretty = _json.dumps(item.conditions if item else {}, indent=2)
        actions_pretty = _json.dumps(item.actions if item else [], indent=2)
        else_pretty = _json.dumps(item.else_actions if item else [], indent=2)
    return render(request, 'psa/workflow_rule_form.html', {
        'item': item,
        'state': state,
        'trigger_choices': WorkflowRule.TRIGGER_CHOICES,
        'conditions_pretty': conditions_pretty,
        'actions_pretty': actions_pretty,
        'else_actions_pretty': else_pretty,
        'client_orgs': workflow_access.editable_organizations(request.user),
        'can_msp_wide': workflow_access.can_edit_org(request.user, None),
        'priorities': TicketPriority.objects.all().order_by('sort_order'),
        'queues': Queue.objects.filter(is_active=True).order_by('name'),
        'statuses': TicketStatus.objects.all().order_by('sort_order'),
        # Group names offered to the round-robin / skill / least-loaded actions.
        'groups': list(Group.objects.order_by('name').values_list('name', flat=True)),
        # Rules a "Run another rule" step can chain to.
        'rule_names': workflow_access.rule_names_for(request.user, state.get('organization_id'),
                                                     exclude_pk=item.pk if item else None),
        'default_limits': default_limits(), 'limit_ceiling': LIMIT_CEILING,
        'can_set_charge_limit': _may_set_charge_limit(request.user, state.get('organization_id')),
    }, status=400 if posted is not None else 200)


def _may_set_charge_limit(user, organization_id):
    """Roadmap 91.4: the automatic charge limit decides what a rule may bill
    without a person, so only someone who may add charges there sets it: at
    the rule's customer, or at every customer for an MSP-wide rule."""
    from accounts.permission_utils import has_perm_for_org
    return has_perm_for_org(user, organization_id, 'billing_manage_charges')


def _workflow_limit_fields(request, item, scoped_org):
    """({field: value}, errors) for the firing limits (91.9) and the automatic
    charge limit (91.4) from the rule form. The charge limit is kept as it was
    unless the user may set it; a change attempted without that permission is
    refused."""
    from decimal import Decimal, InvalidOperation
    from ..workflow_engine import LIMIT_CEILING as _ceiling
    out, errors = {}, []
    for field, label in (('max_fires_per_hour', 'Most runs per hour'),
                         ('max_fires_per_ticket_per_hour', 'Most runs per ticket per hour')):
        raw = (request.POST.get(field) or '').strip()
        if not raw:
            out[field] = None
            continue
        if not raw.isdigit() or not (1 <= int(raw) <= _ceiling):
            errors.append(f'{label} must be a whole number from 1 to {_ceiling}.')
            continue
        out[field] = int(raw)
    current = item.charge_auto_limit if item is not None else None
    if 'charge_auto_limit' in request.POST:
        raw = (request.POST.get('charge_auto_limit') or '').strip()
        new = None
        if raw:
            try:
                new = Decimal(raw).quantize(Decimal('0.01'))
            except (InvalidOperation, ValueError):
                errors.append('Automatic charge limit must be an amount.')
                return out, errors
            if new < 0 or new >= Decimal('10000000000'):
                errors.append('Automatic charge limit must be zero or more.')
                return out, errors
        if new != current:
            if not _may_set_charge_limit(request.user, scoped_org.pk if scoped_org else None):
                errors.append("Changing the automatic charge limit needs the 'billing_manage_charges' "
                              'permission for this customer.')
                return out, errors
            out['charge_auto_limit'] = new
    elif (item is not None and current is not None
          and item.organization_id != (scoped_org.pk if scoped_org else None)
          and not _may_set_charge_limit(request.user, scoped_org.pk if scoped_org else None)):
        # Moving a rule to a customer where the editor may not bill does not
        # carry an automatic limit along.
        out['charge_auto_limit'] = None
    return out, errors


@login_required
@require_psa_enabled
def workflow_rule_flow(request, pk=None):
    """Phase 14: the visual flow of one rule (pk) or of every rule, with
    the rules each one chains to drawn inline and problems (missing
    targets, loops) flagged."""
    _staff_or_403(request)
    _workflow_manager_or_403(request)
    from ..models import WorkflowRule
    from .. import workflow_access, workflow_graph
    visible = workflow_access.visible_rules(WorkflowRule.objects.select_related('organization'), request.user)
    if pk:
        rules = [get_object_or_404(visible, pk=pk)]
    else:
        rules = list(visible.order_by('trigger', 'sort_order', 'name'))
    chained = workflow_graph.chained_into(rules) if not pk else set()
    flows = []
    for rule in rules:
        flow = workflow_graph.build_flow(rule)
        # An MSP-wide rule can chain into any customer's rule: cut those
        # branches before listing problems, so neither names them.
        workflow_access.redact_flow(flow, request.user)
        problems = workflow_graph.problems(flow)
        flows.append({'flow': flow, 'problems': problems,
                      'only_chained': rule.name in chained,
                      'can_edit': workflow_access.can_edit_rule(request.user, rule)})
    runs, current_fp, rule_limits = [], '', None
    if pk:
        from ..workflow_engine import effective_limits
        rule_limits = effective_limits(rules[0])
        # Roadmap 91.2: the rule's recent runs, limited to tickets of
        # customers the viewer can reach (an MSP-wide rule's runs on other
        # customers' tickets are left out).
        from .. import workflow_runs
        runs = list(workflow_runs.visible_runs(rules[0].runs.select_related('ticket', 'actor'), request.user)
                    .order_by('-started_at', '-id')[:RULE_RUNS_SHOWN])
        current_fp = workflow_runs.fingerprint(rules[0])
        labels = dict(WorkflowRule.TRIGGER_CHOICES)
        for run in runs:
            run.trigger_label = labels.get(run.trigger, run.trigger)
    return render(request, 'psa/workflow_rule_flow.html', {
        'flows': flows, 'single': bool(pk), 'trigger_labels': dict(WorkflowRule.TRIGGER_CHOICES),
        'runs': runs, 'current_fingerprint': current_fp, 'runs_shown': RULE_RUNS_SHOWN,
        'rule_limits': rule_limits,
    })


RULE_RUNS_SHOWN = 25


def _dry_run_tickets(request, rule):
    """Tickets the caller may dry-run `rule` on: visible to them (the ticket
    pages' rule), inside their client scope, at a customer where they hold
    psa_manage_workflow_rules, and the rule's own customer when it has one."""
    from .. import workflow_access
    qs = _scoped_ticket_qs(request)
    scope = workflow_access.client_scope(request.user)
    if scope is not None:
        qs = qs.filter(organization_id__in=scope)
    if rule.organization_id is not None:
        qs = qs.filter(organization_id=rule.organization_id)
    return qs


@login_required
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def workflow_rule_dry_run(request, pk):
    """Roadmap 91.3: what a rule would do to a chosen ticket, with no side
    effects (psa.workflow_dry_run). GET shows the form and finds tickets by
    number or subject; POST runs the preview.

    Access: the flow page's checks (MSP staff, psa_manage_workflow_rules, the
    rule visible to the caller - other customers' rules are a 404), plus
    psa_manage_workflow_rules held at the ticket's customer: a dry run shows
    what the rule would do there, which is a rule manager's question for
    that customer. A ticket outside the caller's reach is a 404."""
    _staff_or_403(request)
    _workflow_manager_or_403(request)
    from ..models import WorkflowRule
    from .. import workflow_access, workflow_dry_run
    from django.db.models import Q
    rule = get_object_or_404(
        workflow_access.visible_rules(WorkflowRule.objects.select_related('organization'), request.user), pk=pk)
    triggers = workflow_dry_run.triggers_for(rule)
    labels = dict(WorkflowRule.TRIGGER_CHOICES)
    tickets = _dry_run_tickets(request, rule)
    ctx = {'rule': rule, 'trigger_options': [(t, labels.get(t, t)) for t in triggers],
           'query': '', 'matches': [], 'result': None, 'ticket_number': '', 'chosen_trigger': rule.trigger}

    if request.method == 'GET':
        q = (request.GET.get('q') or '').strip()[:100]
        ctx['query'] = q
        if q:
            ctx['matches'] = list(tickets.filter(Q(ticket_number__icontains=q) | Q(subject__icontains=q))
                                  .order_by('-created_at')[:10])
        ctx['ticket_number'] = (request.GET.get('ticket') or '').strip()[:32]
        return render(request, 'psa/workflow_rule_dry_run.html', ctx)

    number = (request.POST.get('ticket') or '').strip()[:32]
    trigger = (request.POST.get('trigger') or rule.trigger or '').strip()
    ctx['ticket_number'], ctx['chosen_trigger'] = number, trigger
    if trigger not in triggers:
        messages.error(request, 'Choose an event this rule listens to.')
        return render(request, 'psa/workflow_rule_dry_run.html', ctx, status=400)
    ticket = get_object_or_404(tickets, ticket_number=number)
    if not workflow_access.can_edit_org(request.user, ticket.organization_id):
        raise PermissionDenied("You don't have the 'psa_manage_workflow_rules' permission for this customer.")
    ctx['result'] = workflow_dry_run.dry_run(rule, ticket, trigger, user=request.user)
    AuditLog.log(
        user=request.user, action='read', organization=ticket.organization,
        object_type='psa.WorkflowRule', object_id=rule.pk, object_repr=rule.name[:255],
        description=f'Workflow rule dry run on ticket {ticket.ticket_number} ({trigger}); nothing was changed',
        ip_address=_client_ip(request), path=request.path,
        extra_data={'dry_run': True, 'ticket': ticket.ticket_number, 'trigger': trigger},
    )
    return render(request, 'psa/workflow_rule_dry_run.html', ctx)


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def workflow_rule_delete(request, pk):
    _staff_or_403(request)
    _workflow_manager_or_403(request)
    item = _workflow_rule_for_edit(request, pk)
    name = item.name
    item.delete()
    messages.success(request, f'Deleted "{name}".')
    return redirect('psa:workflow_rule_list')


# ---------------------------------------------------------------------------
# Phase 8 — Invoices + Payments + Accounting integration handoff
# ---------------------------------------------------------------------------


@login_required
@require_psa_enabled
def invoice_list(request):
    from ..models import Invoice
    org = get_request_organization(request)
    qs = Invoice.objects.select_related('client_org', 'created_by')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # Global View: every-customer reach only
        qs = qs.none()
    # Same rule as the invoice page: only invoices whose billed customer (or
    # booking customer) the user holds billing_view_invoices for, and for a
    # customer user only their own customers.
    from accounts.permission_utils import orgs_with_perm
    allowed = orgs_with_perm(request.user, 'billing_view_invoices')
    if allowed is not None:
        qs = qs.filter(models.Q(client_org_id__in=allowed) | models.Q(organization_id__in=allowed))
    qs = _invoices_for_customer(request, qs)
    status = request.GET.get('status')
    if status in {'draft', 'sent', 'partial', 'paid', 'overdue', 'void'}:
        qs = qs.filter(status=status)
    # Billed-customer filter and search (saved views:
    # core.workspace SAVED_VIEW_LISTS['invoices']). Choices come from the
    # already-scoped list, so a filter can only hide rows.
    client_ids = set(qs.values_list('client_org_id', flat=True).distinct()) - {None}
    client = request.GET.get('client') or ''
    if client.isdigit() and int(client) in client_ids:
        qs = qs.filter(client_org_id=int(client))
    else:
        client = ''
    q = (request.GET.get('q') or '').strip()[:100]
    if q:
        from django.db.models import Q
        qs = qs.filter(Q(invoice_number__icontains=q) | Q(title__icontains=q))
    clients = []
    if len(client_ids) > 1:
        from core.models import Organization
        clients = list(Organization.objects.filter(pk__in=client_ids).order_by('name').values('pk', 'name'))
    return render(request, 'psa/invoice_list.html', {
        'invoices': qs.order_by('-invoice_date', '-created_at')[:200],
        'status_filter': status or '',
        'client_filter': client,
        'clients': clients,
        'q': q,
        'has_filters': bool(status or client or q),
    })


def _invoices_for_customer(request, qs):
    """Customer users reach only invoices billed to their own customers,
    whatever customer (or Global View) the session is on. MSP staff
    are bounded by their reach (117.1)."""
    if _is_msp_staff(request):
        reach = _staff_reach(request)
        if reach is None:
            return qs
        from django.db.models import Q
        return qs.filter(Q(client_org_id__in=reach) | Q(organization_id__in=reach))
    return qs.filter(client_org_id__in=_member_org_ids(request))


def _require_invoice_view(request, invoice):
    """403 unless the user holds `billing_view_invoices` for the customer
    billed (or the customer the invoice is booked under). Superusers, and
    MSP staff without a global role, keep the access they always had
    (accounts.permission_utils.orgs_with_perm)."""
    from accounts.permission_utils import has_perm_for_org
    if not (has_perm_for_org(request.user, invoice.client_org_id, 'billing_view_invoices')
            or has_perm_for_org(request.user, invoice.organization_id, 'billing_view_invoices')):
        raise PermissionDenied("You don't have the 'billing_view_invoices' permission for this customer.")


def _require_invoice_flag(request, invoice, flag):
    """403 unless the user holds `flag` for the customer billed (or the
    customer the invoice is booked under); `_require_invoice_view`'s rule
    for the other billing flags."""
    from accounts.permission_utils import has_perm_for_org
    if not (has_perm_for_org(request.user, invoice.client_org_id, flag)
            or has_perm_for_org(request.user, invoice.organization_id, flag)):
        raise PermissionDenied(f"You don't have the '{flag}' permission for this customer.")


@login_required
@require_psa_enabled
def invoice_detail(request, pk):
    from ..models import Invoice
    org = get_request_organization(request)
    qs = Invoice.objects.select_related('client_org', 'source_quote', 'source_ticket', 'source_contract')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    item = get_object_or_404(_invoices_for_customer(request, qs), pk=pk)
    _require_invoice_view(request, item)
    from .. import doc_views
    from ..billing import integrity, presentation
    from ..visibility import is_msp_staff
    staff = is_msp_staff(request.user) or request.user.is_superuser
    return render(request, 'psa/invoice_detail.html', {
        'item': item,
        'line_items': item.line_items.all(),
        'present': presentation.build(item, detail=True),
        'brand': presentation.branding(item),
        'payments': item.payments.all(),
        'doc_progress': doc_views.progress(item, 'invoice') if is_msp_staff(request.user) else None,
        # Phase 102.10-102.16: line provenance, changes since the last
        # invoice, review flags and approval history (MSP staff only).
        'integrity': integrity.invoice_panel(item) if staff else None,
    })


def _queue_accounting_change(request, invoice):
    """Phase 71.4: a pushed invoice that changed (edited while draft, or
    voided) is queued for the accounting system. Best effort: queuing never
    blocks the save; the sync queue page shows what is waiting."""
    if not invoice.accounting_external_id:
        return
    try:
        from integrations.services.accounting_queue import on_invoice_changed
        job = on_invoice_changed(invoice, user=request.user)
    except Exception:
        logger.exception('could not queue accounting change for invoice %s', invoice.pk)
        return
    if job is not None:
        messages.info(request, f'{job.get_kind_display()} of {invoice.invoice_number} queued for the '
                               f'accounting system.')


# Statuses in which an invoice has left draft: its amounts are fixed and
# change only through a credit memo or a payment.
_INVOICE_LOCKED_STATUSES = ('sent', 'partial', 'paid', 'overdue', 'void')


def _parse_decimal(raw, default):
    from decimal import Decimal, InvalidOperation
    try:
        return Decimal(str(raw).strip()) if str(raw or '').strip() else Decimal(default)
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(default)


def _parse_line_decimal(raw, current, malformed, label):
    """A line's quantity or price: blank → `current`, malformed → `current`
    (noted in `malformed`), otherwise the posted value."""
    from decimal import Decimal, InvalidOperation
    text = str(raw or '').strip()
    if not text:
        return current
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError):
        value = None
    if value is None or not value.is_finite():
        if malformed is not None:
            malformed.append(label)
        return current
    return value


def _sync_invoice_lines(invoice, descs, qtys, prices, ids, malformed=None, item_refs=None, actor=None):
    """Apply the invoice form's line rows to `invoice` by line id.

    A row carrying the id of one of this invoice's lines updates that line in
    place (source, source_id, is_taxable and gl_account_code untouched). A row
    with no id — or an id that is not this invoice's — becomes a new manual
    line. Lines whose id no row carries, or whose row was blanked, are
    deleted. A quantity or price that is blank or not a number keeps the
    line's saved value (1 and 0 for a new line).
    """
    from decimal import Decimal
    from ..models import InvoiceLineItem
    from pricing import catalog as _catalog
    existing = {li.pk: li for li in invoice.line_items.all()}
    kept = set()
    n = len(descs)
    qtys = list(qtys) + [''] * (n - len(qtys))
    prices = list(prices) + [''] * (n - len(prices))
    ids = list(ids) + [''] * (n - len(ids))
    # 68.3: the item picker posts li_item per row. Not posted: links untouched.
    refs_posted = bool(item_refs)
    refs = list(item_refs or []) + [''] * (n - len(item_refs or []))

    def _link(line, ref):
        """Set / change / clear the line's price book item; an unchanged
        link keeps its snapshot (nothing re-prices a line)."""
        if not refs_posted:
            return
        ref = (ref or '').strip()
        if not ref:
            if line.price_book_item_id:
                _catalog.clear_link(line)
            return
        if line.price_book_item_id and str(line.price_book_item_id) == ref:
            return
        pbi = _catalog.item_for_client(ref, invoice.client_org)
        if pbi is None:
            if malformed is not None:
                malformed.append('price book item')
            return
        _catalog.link_line(line, pbi, invoice.client_org)

    for i, (d, q, p, raw_id, ref) in enumerate(zip(descs, qtys, prices, ids, refs)):
        d = (d or '').strip()
        if not d:
            continue
        try:
            line_id = int(raw_id)
        except (TypeError, ValueError):
            line_id = None
        line = existing.get(line_id)
        qty = _parse_line_decimal(q, line.quantity if line is not None else Decimal('1'),
                                  malformed, 'line quantity')
        price = _parse_line_decimal(p, line.unit_price if line is not None else Decimal('0'),
                                    malformed, 'line unit price')
        if line is not None and line_id not in kept:
            if actor is not None and (line.quantity != qty or line.unit_price != price):
                # Phase 102.10: a hand change to a line's quantity or price
                # stays visible on the line's provenance.
                from ..billing.integrity import record_line_edit
                record_line_edit(line, actor, line.quantity, line.unit_price, qty, price)
            line.sort_order = i
            line.description = d[:300]
            line.quantity = qty
            line.unit_price = price
            _link(line, ref)
            line.save(update_fields=['sort_order', 'description',
                                     'quantity', 'unit_price', 'price_book_item', 'unit_cost',
                                     'list_price_snapshot', 'price_source', 'price_resolved_at',
                                     'provenance'])
            kept.add(line_id)
        else:
            new_line = InvoiceLineItem(
                invoice=invoice, sort_order=i, description=d[:300],
                quantity=qty, unit_price=price, source='manual')
            if actor is not None:
                from ..billing.integrity import manual_snapshot
                new_line.provenance = manual_snapshot(actor)
            _link(new_line, ref)
            new_line.save()
    stale = [pk for pk in existing if pk not in kept]
    if stale:
        InvoiceLineItem.objects.filter(invoice=invoice, pk__in=stale).delete()


def _invoice_form_locked_post(request, item, render_form):
    """POST to the invoice form for an invoice no longer in draft.

    Accepts a status change and internal notes; refuses everything else
    (client, title, dates, currency, tax, line items) so a sent or paid
    invoice cannot be rewritten after the customer has it. Fields the form
    renders read-only are simply not posted; a field that *is* posted with a
    different value is an attempted change and the whole save is refused.
    Every accepted change is audit-logged with before and after values.
    """
    from decimal import Decimal
    post = request.POST
    attempted = []

    def _differs(name, current):
        if name not in post:
            return False
        return (post.get(name) or '').strip() != (current or '').strip()

    checks = [
        ('client_org_id', str(item.organization_id)),
        ('client_org', str(item.client_org_id)),
        ('title', item.title),
        ('description', item.description),
        ('invoice_date', item.invoice_date.isoformat() if item.invoice_date else ''),
        ('due_date', item.due_date.isoformat() if item.due_date else ''),
        ('currency', item.currency),
    ]
    attempted += [name for name, cur in checks if _differs(name, cur)]
    if 'tax_rate' in post and _parse_decimal(post.get('tax_rate'), '0') != Decimal(str(item.tax_rate or 0)):
        attempted.append('tax_rate')
    if 'li_description' in post:
        posted = [
            ((d or '').strip()[:300], _parse_decimal(q, '1'), _parse_decimal(p, '0'))
            for d, q, p in zip(post.getlist('li_description'),
                               post.getlist('li_quantity'),
                               post.getlist('li_unit_price'))
            if (d or '').strip()
        ]
        current = [(li.description, Decimal(str(li.quantity)), Decimal(str(li.unit_price)))
                   for li in item.line_items.all()]
        if posted != current:
            attempted.append('line items')

    if attempted:
        messages.error(
            request,
            f'{item.invoice_number} is {item.get_status_display().lower()}; '
            f'{", ".join(attempted)} can no longer be changed. Issue a credit '
            f'memo or record a payment instead.')
        return render_form()

    new_status = post.get('status') or item.status
    if new_status not in dict(item.STATUS_CHOICES):
        new_status = item.status
    if new_status != item.status:
        if new_status == 'draft':
            messages.error(request, f'{item.invoice_number} has left draft and cannot be moved back to it.')
            return render_form()
        if item.status == 'void':
            messages.error(request, f'{item.invoice_number} is void; its status cannot be changed.')
            return render_form()

    new_notes = (post.get('notes') or '').strip() if 'notes' in post else item.notes
    changes = []
    if new_status != item.status:
        changes.append(f'status {item.status} → {new_status}')
    if new_notes != (item.notes or ''):
        changes.append(f'notes {item.notes!r} → {new_notes!r}')
    if changes:
        before = {'status': item.status, 'notes': item.notes}
        status_changed = item.status != new_status
        item.status = new_status
        item.notes = new_notes
        item.save(update_fields=['status', 'notes', 'updated_at'])
        if status_changed and new_status == 'void':
            _queue_accounting_change(request, item)
        AuditLog.log(
            user=request.user, action='update',
            organization=item.organization,
            object_type='psa.Invoice', object_id=item.pk,
            object_repr=item.invoice_number,
            description=f'Updated invoice {item.invoice_number}: ' + '; '.join(changes),
            ip_address=_client_ip(request), path=request.path,
            extra_data={'before': before,
                        'after': {'status': item.status, 'notes': item.notes}},
        )
    messages.success(request, f'Saved {item.invoice_number}.')
    return redirect('psa:invoice_detail', pk=item.pk)


@login_required
@require_form_write('billing_send_invoices')  # 117.42
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def invoice_form(request, pk=None):
    from ..models import Invoice
    from core.models import Organization, SystemSetting
    from datetime import date as _date
    from ..billing.presentation import LAYOUTS
    # Creating or editing an invoice needs `billing_send_invoices` (there is
    # no separate invoice-edit flag) for its customer; customer users reach
    # only their own customers' invoices.
    from accounts.permission_utils import has_perm_for_org, orgs_with_perm
    may_bill = orgs_with_perm(request.user, 'billing_send_invoices')
    if pk:
        item = get_object_or_404(
            _invoices_for_customer(request, _for_customer(request, Invoice.objects.all())), pk=pk)
        _require_invoice_flag(request, item, 'billing_send_invoices')
        org = item.organization
    else:
        if may_bill is not None and not may_bill:
            raise PermissionDenied("You don't have the 'billing_send_invoices' permission.")
        item = None
        org = get_request_organization(request)

    client_orgs = _customer_orgs(request).filter(is_active=True).order_by('name')
    if may_bill is not None:
        client_orgs = client_orgs.filter(pk__in=may_bill)

    # An invoice that has gone to the customer (or been voided) is a record,
    # not a draft: its amounts and details change only through a credit memo
    # or a payment. The form still accepts a status change (marking it paid
    # by hand, voiding it) and internal notes, each audit-logged.
    locked = item is not None and item.status in _INVOICE_LOCKED_STATUSES

    def _render(selected_org_id=None):
        settings = SystemSetting.get_settings()
        default_tax_rate = settings.psa_default_tax_rate if not item else item.tax_rate
        default_currency = settings.psa_default_currency if not item else item.currency
        return render(request, 'psa/invoice_form.html', {
            'item': item,
            'locked': locked,
            'client_orgs': client_orgs,
            'status_choices': Invoice.STATUS_CHOICES,
            'line_items': item.line_items.select_related('price_book_item') if item else [],
            'default_tax_rate': default_tax_rate,
            'default_currency': default_currency,
            'presentation_choices': LAYOUTS,
            'selected_client_org_id': selected_org_id if selected_org_id is not None
                                       else (item.organization_id if item else (org.pk if org else None)),
        })

    if request.method == 'POST' and locked:
        return _invoice_form_locked_post(request, item, _render)

    if request.method == 'POST':
        posted_org_id = (request.POST.get('client_org_id') or '').strip()
        if posted_org_id:
            try:
                item_org = _customer_orgs(request).get(pk=int(posted_org_id), is_active=True)
            except (Organization.DoesNotExist, ValueError, TypeError):
                messages.error(request, 'Invalid client.')
                return _render()
        else:
            item_org = org

        if item_org is None:
            messages.error(request, 'Please choose a client for this invoice.')
            return _render()

        # On an edit, a POST that does not carry the title or client keeps
        # the saved ones; posting either blank is still refused.
        title = (request.POST.get('title', item.title if item else '') or '').strip()
        client_org_id = request.POST.get('client_org', str(item.client_org_id) if item else '')
        if not title or not client_org_id:
            messages.error(request, 'Title and client are required.')
            return _render(selected_org_id=item_org.pk)
        try:
            client_org = _customer_orgs(request).get(pk=client_org_id)
        except (Organization.DoesNotExist, ValueError, TypeError):
            messages.error(request, 'Client not found.')
            return _render(selected_org_id=item_org.pk)
        if not (has_perm_for_org(request.user, client_org, 'billing_send_invoices')
                or has_perm_for_org(request.user, item_org, 'billing_send_invoices')):
            raise PermissionDenied("You don't have the 'billing_send_invoices' permission for this customer.")

        if item is None:
            item = Invoice(organization=item_org, client_org=client_org, title=title,
                           invoice_date=_date.today(), created_by=request.user)
        else:
            item.organization = item_org
            item.client_org = client_org
            item.title = title
        # A field the POST does not carry keeps the saved value; a malformed
        # one keeps it too and is reported. Only a field posted blank clears
        # (see psa/form_fields.py).
        from decimal import Decimal
        from ..form_fields import PostedFields
        f = PostedFields(request.POST)
        item.description = f.text('description', item.description or '')
        # Only drafts reach this path (see `locked` above). The invoice is
        # saved as a draft first and moved to the requested status only after
        # its totals — and so the approval gate — have been re-evaluated.
        requested_status = f.choice('status', 'draft', dict(Invoice.STATUS_CHOICES))
        item.status = 'draft'
        item.invoice_date = f.date('invoice_date', item.invoice_date, blank=item.invoice_date)
        item.due_date = f.date('due_date', item.due_date, blank=None)
        if pk:
            default_currency = item.currency or 'USD'
            default_tax = item.tax_rate
        else:
            _settings = SystemSetting.get_settings()
            default_currency = getattr(_settings, 'psa_default_currency', None) or 'USD'
            from tax.document_hooks import default_tax_rate
            default_tax = default_tax_rate(item_org)
        item.currency = (f.text('currency', default_currency) or default_currency)[:8]
        item.tax_rate = f.decimal('tax_rate', default_tax, minimum=Decimal('0'), maximum=Decimal('1'))
        item.notes = f.text('notes', item.notes or '')
        from ..billing.presentation import LAYOUT_KEYS
        item.presentation = f.choice('presentation', item.presentation or '', ('',) + LAYOUT_KEYS)
        total_before = item.total if pk else None
        item.save()

        # Sync line items by id. Lines the form carries back keep their
        # source/source_id (time entry, expense, contract period...), so an
        # edit does not make billed work look unbilled; new rows are manual;
        # rows removed from the form are deleted.
        #
        # No `li_description` at all means the line editor was not submitted:
        # the lines stay as they are. The editor always posts at least one row
        # (removing the last one blanks it), so clearing every line is a
        # single blank row. Columns of different lengths cannot be matched
        # row by row, so such a submission leaves the lines untouched too.
        descs = request.POST.getlist('li_description')
        if descs:
            qtys = request.POST.getlist('li_quantity')
            prices = request.POST.getlist('li_unit_price')
            ids = request.POST.getlist('li_id')
            item_refs = request.POST.getlist('li_item')
            if (len(qtys) != len(descs) or len(prices) != len(descs) or (ids and len(ids) != len(descs))
                    or (item_refs and len(item_refs) != len(descs))):
                f.malformed.append('line items')
            else:
                _sync_invoice_lines(item, descs, qtys, prices, ids, actor=request.user, malformed=f.malformed,
                                    item_refs=item_refs)
        item.recompute_totals()
        from tax.document_hooks import on_document_saved
        on_document_saved(item, request)

        # An approval covers the amount that was approved. If the total moves
        # afterwards, the invoice goes back on hold.
        if (pk and item.approved_at and total_before is not None
                and item.total != total_before):
            item.requires_approval = True
            item.approval_reason = (
                f'Edited after approval (total {total_before} → {item.total})')[:200]
            item.approved_at = None
            item.approved_by = None
            item.save(update_fields=['requires_approval', 'approval_reason',
                                     'approved_at', 'approved_by', 'updated_at'])

        status_note = ''
        if requested_status != 'draft':
            # Voiding never needs approval; anything that bills does.
            from tax.document_hooks import gate_send
            if item.requires_approval and requested_status != 'void':
                messages.error(
                    request,
                    f'{item.invoice_number} requires approval before it can be '
                    f'marked {requested_status} '
                    f'({item.approval_reason or "no reason given"}); saved as draft.')
                status_note = f'; status change to {requested_status} refused (approval pending)'
            elif requested_status != 'void' and not gate_send(item, request):
                # Tax could not be determined (tax.services.finalize_document):
                # never billed at a silent zero.
                status_note = f'; status change to {requested_status} refused (tax not determined)'
            else:
                item.status = requested_status
                fields = ['status', 'updated_at']
                if requested_status == 'sent' and not item.sent_at:
                    item.sent_at = timezone.now()
                    fields.append('sent_at')
                item.save(update_fields=fields)
                status_note = f'; status draft → {requested_status}'
        AuditLog.log(
            user=request.user, action='update' if pk else 'create',
            organization=item_org,
            object_type='psa.Invoice', object_id=item.pk,
            object_repr=item.invoice_number,
            description=f'{"Updated" if pk else "Created"} invoice {item.invoice_number}{status_note}',
            ip_address=_client_ip(request), path=request.path,
        )
        f.warn(request, f'Saved {item.invoice_number}')
        messages.success(request, f'Saved {item.invoice_number}.')
        if pk:
            _queue_accounting_change(request, item)
        return redirect('psa:invoice_detail', pk=item.pk)

    return _render()


def _ticket_billing_notes(request, info):
    """Tell the person invoicing what was left off and why (Phase 101.4)."""
    if info.get('awaiting_approval'):
        n = len(info['awaiting_approval'])
        messages.warning(request, f'{n} time entr{"y is" if n == 1 else "ies are"} under prepaid hours and '
                                  f'not approved yet; approve the timesheet to invoice '
                                  f'{"it" if n == 1 else "them"}.')
    if info.get('needs_choice'):
        n = len(info['needs_choice'])
        messages.warning(request, f'{n} time entr{"y needs" if n == 1 else "ies need"} an agreement choice '
                                  f'(several agreements cover the date) before invoicing.')
    if info.get('no_rate'):
        n = len(info['no_rate'])
        messages.warning(request, f'{n} time entr{"y has" if n == 1 else "ies have"} no labor rate (no rate '
                                  f'card line and no agreement rate) and {"was" if n == 1 else "were"} left off; '
                                  f'add a rate card line to bill {"it" if n == 1 else "them"}.')
    if info.get('needs_classification'):
        n = len(info['needs_classification'])
        messages.warning(request, f'{n} time entr{"y needs" if n == 1 else "ies need"} classification '
                                  f'(awaiting classification, or "covered" with no agreement) and '
                                  f'{"was" if n == 1 else "were"} left off.')
    if info.get('unused_stock'):
        n = len(info['unused_stock'])
        messages.warning(request, f'{n} reserved stock item{"" if n == 1 else "s"} not marked used '
                                  f'{"was" if n == 1 else "were"} left off; mark {"it" if n == 1 else "them"} '
                                  f'used to bill.')
    if info.get('before_cutoff'):
        n = len(info['before_cutoff'])
        messages.info(request, f'{n} time entr{"y" if n == 1 else "ies"} worked before the billing upgrade '
                               f'{"was" if n == 1 else "were"} invoiced the old way (no agreement: no charge). '
                               f'Tick "include earlier unbilled time" to price them from the rate cards.')


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def invoice_from_ticket(request, ticket_number):
    """Generate a draft invoice from a ticket's billable time + expenses.

    Bills only work not already on a live invoice, and under a contract with
    an hours allowance bills only the overage — see
    `Ticket.uninvoiced_billing_lines` for the rules.
    """
    org = get_request_organization(request)
    qs = Ticket.objects.select_related('organization')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    ticket = get_object_or_404(qs, ticket_number=ticket_number)
    # Same flag as creating an invoice by hand (invoice_form); this path
    # checked none, so any write role could raise invoices.
    _require_org_perm(request, ticket.organization_id, 'billing_send_invoices')
    if org is not None and org.pk != ticket.organization_id:
        _require_org_perm(request, org, 'billing_send_invoices')

    # Phase 102.1: one transaction under the customer's billing lock (and the
    # ticket row), re-reading what is unbilled after taking it; a concurrent
    # writer that billed a line first rolls this one back.
    from ..billing.billed import DoubleBilling, draft_ticket_invoice
    include_earlier = request.POST.get('include_before_cutoff') in ('1', 'on', 'true')
    try:
        invoice, info, contract = draft_ticket_invoice(
            ticket, actor=request.user, msp_org=org, include_before_cutoff=include_earlier)
    except DoubleBilling:
        messages.error(request, f'{ticket.ticket_number} was being invoiced at the same time; nothing was added. '
                                'Check its invoices.')
        return redirect('psa:ticket_detail', ticket_number=ticket.ticket_number)
    _ticket_billing_notes(request, info)
    if invoice is None:
        messages.info(
            request,
            f'Nothing to invoice on {ticket.ticket_number}: all billable '
            f'time and expenses are already on an invoice or waiting (see above).')
        return redirect('psa:ticket_detail', ticket_number=ticket.ticket_number)
    if info['covered_minutes']:
        messages.info(
            request,
            f'{info["covered_minutes"] / 60:.2f}h covered'
            + (f' by {contract.name}' if contract else '') + ' (shown at no charge); '
            f'{info["overage_minutes"] / 60:.2f}h billed as overage.')
    messages.success(request, f'Draft invoice {invoice.invoice_number} created from {ticket.ticket_number}. '
                              f'Review it before sending.')
    return redirect('psa:invoice_detail', pk=invoice.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def payment_add(request, pk):
    """Record a payment. Needs `billing_record_payments` for the invoice's
    customer; customer users reach only their own customers' invoices."""
    from ..models import Invoice, Payment
    from datetime import date as _date
    org = get_request_organization(request)
    qs = _invoices_for_customer(request, _for_customer(request, Invoice.objects.all()))
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    invoice = get_object_or_404(qs, pk=pk)
    _require_invoice_flag(request, invoice, 'billing_record_payments')
    from core.money import parse_amount
    amount = parse_amount(request.POST.get('amount')) or 0  # FIN-06: Decimal, never float
    if amount <= 0:
        messages.error(request, 'Amount must be positive.')
        return redirect('psa:invoice_detail', pk=invoice.pk)
    Payment.objects.create(
        invoice=invoice, amount=amount,
        paid_on=request.POST.get('paid_on') or _date.today(),
        method=request.POST.get('method') or 'ach',
        reference=(request.POST.get('reference') or '')[:120],
        notes=(request.POST.get('notes') or '').strip(),
        created_by=request.user,
    )
    messages.success(request, f'Payment of {amount:.2f} recorded.')
    return redirect('psa:invoice_detail', pk=invoice.pk)


@login_required
@require_admin
@require_psa_enabled
@require_http_methods(['POST'])
def invoice_approve(request, pk):
    """
    Phase 36 v2 (v3.17.228): clear the pre-invoice approval gate. Sets
    `approved_by` + `approved_at`, clears `requires_approval`. Logs the
    action to AuditLog. Restricted to admin/owner roles.
    """
    from ..models import Invoice
    org = get_request_organization(request)
    qs = Invoice.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    item = get_object_or_404(_invoices_for_customer(request, qs), pk=pk)
    # SR-04: only MSP staff clear the approval gate, never a customer user
    # (even a customer administrator holding the billing flag for their own
    # organization), and not the person who created the invoice while
    # another staff member could approve it instead.
    if not is_msp_staff(request.user):
        raise PermissionDenied('Only MSP staff can approve invoices.')
    _require_invoice_flag(request, item, 'billing_send_invoices')
    _require_invoice_flag(request, item, 'billing_approve_invoices')  # 64.8
    if not item.requires_approval:
        messages.info(request, f'Invoice {item.invoice_number} does not require approval.')
        return redirect('psa:invoice_detail', pk=item.pk)
    self_approval = bool(item.created_by_id and item.created_by_id == request.user.pk)
    if self_approval:
        from django.contrib.auth import get_user_model
        from ..visibility import msp_staff_q
        others = (get_user_model().objects.filter(msp_staff_q(), is_active=True)
                  .exclude(pk=request.user.pk).exists())
        if others:
            AuditLog.log(
                user=request.user, action='update',
                organization=org or item.organization,
                object_type='psa.Invoice', object_id=item.pk,
                object_repr=item.invoice_number,
                description=f'Refused: {request.user} tried to approve invoice {item.invoice_number} they created',
                ip_address=_client_ip(request), path=request.path,
            )
            raise PermissionDenied('You created this invoice, so another staff member has to approve it.')
    item.approve(user=request.user)
    AuditLog.log(
        user=request.user, action='update',
        organization=org or item.organization,
        object_type='psa.Invoice', object_id=item.pk,
        object_repr=item.invoice_number,
        description=(f'Approved invoice {item.invoice_number} (was: {item.approval_reason or "manual hold"})'
                     + (' — approved by its creator, the only active staff member' if self_approval else '')),
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Approved invoice {item.invoice_number}.')
    return redirect('psa:invoice_detail', pk=item.pk)


def _tc_queue(user):
    from ..billing.ticket_charges import billing_queue
    return billing_queue(user)


def _billing_review_contracts(request):
    from ..models import Contract
    org = get_request_organization(request)
    qs = Contract.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not request.user.is_superuser:
        qs = qs.none()
    return qs


@login_required
@require_admin
@require_psa_enabled
def billing_review(request):
    """Phase 36: per-cycle agreement billing review — included hours
    consumed, overage and the draft invoice for every agreement, with
    approve / hold feeding the pre-invoice approval gate."""
    from dateutil.relativedelta import relativedelta
    from .. import billing_review as br
    if not (request.user.is_superuser or is_msp_staff(request.user)):
        raise Http404
    _require_org_perm(request, get_request_organization(request), 'billing_view_invoices')
    start, end = br.parse_cycle(request.GET.get('period'))
    rows = br.build_rows(br.contracts_for_cycle(_billing_review_contracts(request), start, end), start, end)
    from ..billing import queue as bq
    customer = request.GET.get('customer') or ''
    customer = int(customer) if customer.isdigit() else None
    ready_queue = bq.build_queue(request.user, customer=customer)
    state = request.GET.get('state') or ''
    shown = [r for r in rows if not state or r.state == state
             or (state == 'overage' and r.overage_minutes)
             or (state == 'none' and r.invoice is None)]
    return render(request, 'psa/billing_review.html', {
        'rows': shown, 'summary': br.summary(rows), 'cycle_start': start,
        'cycle_end': end - relativedelta(days=1), 'period': f'{start:%Y-%m}',
        'prev_period': f'{start - relativedelta(months=1):%Y-%m}',
        'next_period': f'{end:%Y-%m}', 'state': state,
        # Phase 101.7: tickets sent to billing / flagged on close (per-customer billing_view_invoices).
        'ticket_queue': list(_tc_queue(request.user)[:200]),
        # Phase 102.3: Ready for Billing — the lines of those tickets, account
        # charges and milestones per customer, with approve / hold / exclude / adjust.
        'ready_queue': ready_queue, 'ready_summary': bq.summary(ready_queue),
        'customer_filter': customer,
    })


@login_required
@require_admin
@require_psa_enabled
@require_http_methods(['POST'])
def billing_review_decide(request, pk):
    """Approve or hold one agreement's draft invoice from the billing review."""
    from .. import billing_review as br
    from ..models import Invoice
    if not (request.user.is_superuser or is_msp_staff(request.user)):
        raise Http404
    period = (request.POST.get('period') or '')[:7]
    back = redirect(reverse('psa:billing_review') + (f'?period={period}' if period else ''))
    contract_ids = _billing_review_contracts(request).values_list('pk', flat=True)
    invoice = get_object_or_404(Invoice.objects.filter(source_contract_id__in=contract_ids,
                                                       is_credit_memo=False), pk=pk)
    _require_invoice_flag(request, invoice, 'billing_send_invoices')
    decision = request.POST.get('decision') or ''
    note = (request.POST.get('note') or '').strip()[:150]
    if invoice.status != 'draft':
        messages.error(request, f'{invoice.invoice_number} is already {invoice.get_status_display().lower()}; '
                                'only draft invoices are reviewed here.')
        return back
    if decision == 'approve':
        _require_invoice_flag(request, invoice, 'billing_approve_invoices')  # 64.8
        was = invoice.approval_reason if invoice.requires_approval else ''
        br.approve(invoice, user=request.user)
        description = (f'Approved invoice {invoice.invoice_number} at billing review'
                       + (f' (was: {was})' if was else '') + (f' — {note}' if note else ''))
        messages.success(request, f'Approved {invoice.invoice_number}.')
    elif decision == 'hold':
        reason = br.hold(invoice, user=request.user, note=note)
        description = f'Held invoice {invoice.invoice_number}: {reason}'
        messages.success(request, f'{invoice.invoice_number} is on hold; it cannot be sent until approved.')
    else:
        messages.error(request, 'Pick approve or hold.')
        return back
    AuditLog.log(
        user=request.user, action='update', organization=invoice.organization,
        object_type='psa.Invoice', object_id=invoice.pk, object_repr=invoice.invoice_number,
        description=description, ip_address=_client_ip(request), path=request.path,
        extra_data={'event': 'billing_review', 'decision': decision, 'period': period},
    )
    return back


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def invoice_request_approval(request, pk):
    """
    Phase 36 v2 (v3.17.228): manually flag an invoice as requiring
    approval before it can be sent. Used when the threshold-based auto
    flag missed an edge case (e.g. unusual customer, billing dispute).
    """
    from ..models import Invoice
    org = get_request_organization(request)
    qs = Invoice.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    item = get_object_or_404(_invoices_for_customer(request, qs), pk=pk)
    _require_invoice_flag(request, item, 'billing_send_invoices')
    reason = (request.POST.get('reason') or 'Manual hold').strip()[:200]
    item.requires_approval = True
    item.approval_reason = reason
    item.approved_by = None
    item.approved_at = None
    item.save(update_fields=['requires_approval', 'approval_reason',
                             'approved_by', 'approved_at', 'updated_at'])
    AuditLog.log(
        user=request.user, action='update',
        organization=org or item.organization,
        object_type='psa.Invoice', object_id=item.pk,
        object_repr=item.invoice_number,
        description=f'Flagged invoice {item.invoice_number} for approval: {reason}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Invoice {item.invoice_number} flagged for approval.')
    return redirect('psa:invoice_detail', pk=item.pk)


@login_required
@require_admin
@require_psa_enabled
@require_http_methods(['POST'])
def invoice_credit_memo(request, pk):
    """Phase 27 v3 (v3.17.264): issue a credit memo against this invoice.

    POST fields:
      - reason: optional, captured on the new memo's description
      - amount: optional decimal; when set, creates a single-line lump-sum
                credit. When blank, copies all source line items with
                negated unit_price (full credit).

    Forbidden against credit memos themselves (model raises ValueError).
    """
    from ..models import Invoice
    org = get_request_organization(request)
    qs = Invoice.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    invoice = get_object_or_404(_invoices_for_customer(request, qs), pk=pk)
    _require_invoice_flag(request, invoice, 'billing_send_invoices')
    _require_invoice_flag(request, invoice, 'billing_issue_credit')  # 64.8

    reason = (request.POST.get('reason') or '').strip()[:500]
    amount_raw = (request.POST.get('amount') or '').strip()
    amount = None
    if amount_raw:
        try:
            from decimal import Decimal as _D
            amount = _D(amount_raw)
            if amount <= 0:
                raise ValueError('Amount must be positive')
        except Exception as e:
            messages.error(request, f'Invalid credit amount: {e}')
            return redirect('psa:invoice_detail', pk=invoice.pk)

    try:
        memo = invoice.create_credit_memo(user=request.user, reason=reason, amount=amount)
    except ValueError as e:
        messages.error(request, str(e))
        return redirect('psa:invoice_detail', pk=invoice.pk)

    AuditLog.log(
        user=request.user, action='create',
        organization=org or invoice.organization,
        object_type='psa.Invoice', object_id=memo.pk,
        object_repr=memo.invoice_number,
        description=f'Issued credit memo {memo.invoice_number} against {invoice.invoice_number} (total {memo.total})',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Credit memo {memo.invoice_number} created.')
    try:
        from integrations.services.accounting_queue import on_credit_memo_issued
        if on_credit_memo_issued(memo, user=request.user) is not None:
            messages.info(request, f'{memo.invoice_number} queued for the accounting system '
                                   f'(credited against {invoice.invoice_number}).')
    except Exception:
        logger.exception('could not queue credit memo %s for accounting', memo.pk)
    return redirect('psa:invoice_detail', pk=memo.pk)


@login_required
@require_admin
@require_psa_enabled
@require_http_methods(['POST'])
def invoice_push_to_accounting(request, pk):
    """Push the invoice to the configured accounting provider for this org."""
    from ..models import Invoice
    from integrations.providers.accounting import get_accounting_provider
    org = get_request_organization(request)
    qs = Invoice.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    invoice = get_object_or_404(_invoices_for_customer(request, qs), pk=pk)
    _require_invoice_flag(request, invoice, 'billing_send_invoices')

    # Phase 36 v2: block pushes when the approval gate is set.
    if invoice.requires_approval:
        messages.error(
            request,
            f'Invoice {invoice.invoice_number} requires approval before push '
            f'({invoice.approval_reason or "no reason given"}).',
        )
        return redirect('psa:invoice_detail', pk=invoice.pk)

    # v3.17.526: refuse to push an invoice that already carries a provider id.
    # The push is not idempotent — the provider creates a new invoice on every
    # call — so a double-click, a browser resend or an impatient second click
    # put duplicate invoices in front of the client's accounts payable. The
    # reconciliation report at /reports/accounting-reconciliation/ has only ever
    # caught these *after* they existed in the accounting system.
    #
    # A re-push is still possible (the invoice was deleted provider-side, say)
    # but it now has to be asked for explicitly rather than being one stray
    # click away.
    # v3.17.6xx: `force` is a deliberate, permissioned act. It no longer skips
    # anything else: the push service still checks the recorded provider copy
    # is gone and searches for one carrying our push key before creating.
    force = bool(request.POST.get('force'))
    if force and invoice.accounting_external_id:
        from ..visibility import is_msp_staff
        if not (is_msp_staff(request.user)
                and request.user.has_perm('psa.force_repush_invoice')):
            messages.error(
                request,
                'Re-pushing an invoice that already has an accounting id needs '
                'MSP staff with the "Can force re-push of an invoice to '
                'accounting" permission.')
            return redirect('psa:invoice_detail', pk=invoice.pk)
    if invoice.accounting_external_id and not force:
        pushed = invoice.pushed_to_accounting_at
        # `accounting_provider` is a plain CharField with no choices, so there
        # is no get_..._display() to call — format the stored slug instead.
        where = (invoice.accounting_provider or '').replace('_', ' ').title() \
            or 'an accounting provider'
        messages.warning(
            request,
            f'Invoice {invoice.invoice_number} was already pushed to {where} '
            f'as id {invoice.accounting_external_id}'
            + (f' on {pushed:%Y-%m-%d %H:%M}' if pushed else '')
            + '. Pushing again would create a second invoice there. Use '
              '"Re-push" if that is genuinely what you want.',
        )
        return redirect('psa:invoice_detail', pk=invoice.pk)

    # Phase 27 v7 (v3.17.279): when the invoice is pinned to a specific
    # connection (multi-entity / multi-book), use that. Otherwise fall
    # back to the first sync-enabled connection on the org.
    conn = invoice.target_connection
    if conn is not None and not (conn.is_active and conn.sync_enabled):
        messages.error(
            request,
            f'Pinned connection "{conn.name}" is inactive or sync-disabled. '
            f'Edit it in Integrations or unpin the invoice.',
        )
        return redirect('psa:invoice_detail', pk=invoice.pk)
    if conn is None:
        # The customer's own connection, else the platform's — the platform
        # books only for MSP staff, never a customer's own admins.
        from integrations.ownership import accounting_connection_for
        from ..visibility import is_msp_staff
        conn = accounting_connection_for(invoice.organization,
                                         platform_fallback=is_msp_staff(request.user))
    if conn is None:
        messages.error(request, 'No active accounting connection with sync enabled. Configure one in Integrations.')
        return redirect('psa:invoice_detail', pk=invoice.pk)

    provider = get_accounting_provider(conn)
    if provider is None:
        messages.error(request, 'Provider class not registered.')
        return redirect('psa:invoice_detail', pk=invoice.pk)

    if invoice.is_credit_memo:
        # 71.4: a credit memo goes to the provider as a credit memo / credit
        # note (positive amounts, applied to the invoice it credits), never as
        # a negative invoice. Through the queue, so a failure stays visible
        # and retries without duplicating.
        from integrations.services.accounting_queue import enqueue_credit_memo, run_job
        job = enqueue_credit_memo(invoice, conn, user=request.user)
        ran = run_job(job, force=True)
        job.refresh_from_db()
        if job.state == 'succeeded':
            messages.success(request, f'Credit memo pushed to {conn.get_provider_type_display()} '
                                      f'(id {job.external_id or invoice.accounting_external_id}). '
                                      f'{job.resolution_note}')
        elif ran is None and job.is_open:
            messages.info(request, 'This credit memo is already queued; see the accounting sync queue.')
        else:
            messages.warning(request, f'Credit memo not pushed yet ({job.get_state_display().lower()}): '
                                      f'{job.last_error[:300]}')
        AuditLog.log(
            user=request.user, action='update', organization=invoice.organization,
            object_type='psa.Invoice', object_id=invoice.pk, object_repr=invoice.invoice_number,
            description=f'Accounting push of credit memo {invoice.invoice_number} to {conn.name}: {job.state}',
            ip_address=_client_ip(request), path=request.path,
        )
        return redirect('psa:invoice_detail', pk=invoice.pk)

    from integrations.services.invoice_push import push_invoice_safely
    try:
        result = push_invoice_safely(invoice, conn, provider,
                                     user=request.user, force=force)
    except Exception as exc:
        messages.error(request, f'Push failed: {exc}')
        return redirect('psa:invoice_detail', pk=invoice.pk)

    outcome = result.get('outcome')
    where = conn.get_provider_type_display()
    if outcome == 'created':
        messages.success(request, f'Pushed to {where} (id {result.get("invoice_id")}).')
    elif outcome == 'adopted':
        messages.success(
            request,
            f'Found this invoice already in {where} (id {result.get("invoice_id")}) '
            f'from an earlier push and linked it. No new invoice was created.')
    elif outcome in ('in_flight', 'unknown', 'already_pushed', 'exists'):
        messages.warning(request, result.get('error') or 'Not pushed.')
    else:
        messages.error(request, f'Push failed: {result.get("error") or "unknown"}')
    AuditLog.log(
        user=request.user, action='update',
        organization=invoice.organization,
        object_type='psa.Invoice', object_id=invoice.pk,
        object_repr=invoice.invoice_number,
        description=(f'Accounting push of {invoice.invoice_number} to {conn.name}'
                     f'{" (forced)" if force else ""}: {outcome}'
                     + (f' id {result.get("invoice_id")}' if result.get('invoice_id') else '')),
        ip_address=_client_ip(request), path=request.path,
    )
    return redirect('psa:invoice_detail', pk=invoice.pk)


# ---------------------------------------------------------------------------
# Phase 9 — PDF downloads + customer email for quotes and invoices
# ---------------------------------------------------------------------------


@login_required
@require_psa_enabled
def quote_pdf(request, pk):
    from django.http import HttpResponse
    from ..pdf import render_quote_pdf
    qs = Quote.objects.all()
    qs = _quote_scope(request, qs)
    quote = get_object_or_404(qs.select_related('client_org', 'organization'), pk=pk)
    from core.portal_surface import portal_absolute_url
    sign_url = portal_absolute_url(
        f'/portal/quote/{quote.customer_token}/sign/', request
    ) if quote.customer_token and quote.status not in ('accepted', 'rejected') else ''
    pdf_bytes = render_quote_pdf(quote, sign_url=sign_url)
    resp = HttpResponse(pdf_bytes, content_type='application/pdf')
    disposition = 'attachment' if request.GET.get('download') else 'inline'
    resp['Content-Disposition'] = f'{disposition}; filename="{quote.quote_number}.pdf"'
    return resp


@login_required
@require_psa_enabled
def invoice_pdf(request, pk):
    from django.http import HttpResponse
    # `Invoice` is not in the module-level imports; without this the PDF
    # view raised NameError on every call.
    from ..models import Invoice
    from ..pdf import render_invoice_pdf
    org = get_request_organization(request)
    qs = Invoice.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    invoice = get_object_or_404(_invoices_for_customer(request, qs.select_related('client_org', 'organization')),
                                pk=pk)
    _require_invoice_view(request, invoice)
    pdf_bytes = render_invoice_pdf(invoice, detail=request.GET.get('detail') == '1')
    resp = HttpResponse(pdf_bytes, content_type='application/pdf')
    disposition = 'attachment' if request.GET.get('download') else 'inline'
    resp['Content-Disposition'] = f'{disposition}; filename="{invoice.invoice_number}.pdf"'
    return resp


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def quote_email(request, pk):
    from ..pdf import email_quote
    _require_quote_writer(request)
    qs = Quote.objects.all()
    qs = _quote_scope(request, qs)
    quote = get_object_or_404(qs.select_related('client_org', 'organization'), pk=pk)
    _require_org_perm(request, quote.organization_id, 'crm_manage_pipeline')
    _require_org_perm(request, quote.organization_id, 'quotes_send')  # 64.8
    recipient = (request.POST.get('recipient') or '').strip()
    subject = (request.POST.get('subject') or '').strip()
    body = (request.POST.get('body') or '').strip()
    if not recipient or '@' not in recipient:
        messages.error(request, 'Provide a valid recipient email.')
        return redirect('psa:quote_list')
    if quote.status == 'draft':
        from customer360.standards import blocking_findings, blocking_message
        _blocking = blocking_findings('quote', quote)
        if _blocking:
            messages.error(request, blocking_message(_blocking))
            return redirect('psa:quote_detail', pk=quote.pk)
        from tax.document_hooks import gate_send
        if not gate_send(quote, request):
            return redirect('psa:quote_detail', pk=quote.pk)
        quote.refresh_from_db()
    try:
        ok = email_quote(quote, recipient=recipient, subject=subject, body=body, request=request)
    except Exception as exc:
        messages.error(request, f'Email failed: {exc}')
        return redirect('psa:quote_list')
    if ok:
        # Mark sent if it was draft
        if quote.status == 'draft':
            quote.status = 'sent'
            quote.sent_at = timezone.now()
            quote.save(update_fields=['status', 'sent_at', 'updated_at'])
        AuditLog.log(
            user=request.user, action='update',
            organization=quote.organization,
            object_type='psa.Quote', object_id=quote.pk,
            object_repr=quote.quote_number,
            description=f'Emailed quote {quote.quote_number} to {recipient}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Sent quote {quote.quote_number} to {recipient}.')
    else:
        messages.error(request, 'Email send returned 0 recipients.')
    return redirect('psa:quote_list')


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def invoice_email(request, pk):
    # `Invoice` is not in the module-level import list; without this the view
    # raised NameError on every call.
    from ..models import Invoice
    from ..pdf import email_invoice
    org = get_request_organization(request)
    qs = Invoice.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    # Bounded to a customer user's own customers even when no customer is
    # selected, and sending needs billing_send_invoices for the customer.
    invoice = get_object_or_404(_invoices_for_customer(request, qs.select_related('client_org', 'organization')),
                                pk=pk)
    from accounts.permission_utils import has_perm_for_org
    if not (has_perm_for_org(request.user, invoice.client_org_id, 'billing_send_invoices')
            or has_perm_for_org(request.user, invoice.organization_id, 'billing_send_invoices')):
        raise PermissionDenied("You don't have the 'billing_send_invoices' permission for this customer.")
    recipient = (request.POST.get('recipient') or '').strip()
    subject = (request.POST.get('subject') or '').strip()
    body = (request.POST.get('body') or '').strip()
    if not recipient or '@' not in recipient:
        messages.error(request, 'Provide a valid recipient email.')
        return redirect('psa:invoice_detail', pk=invoice.pk)
    # The approval gate covers sending, not only the accounting push: an
    # invoice held for approval must not reach the customer by email either.
    if invoice.requires_approval:
        messages.error(
            request,
            f'Invoice {invoice.invoice_number} requires approval before it can '
            f'be sent ({invoice.approval_reason or "no reason given"}).')
        return redirect('psa:invoice_detail', pk=invoice.pk)
    if invoice.status == 'draft':
        from tax.document_hooks import gate_send
        if not gate_send(invoice, request):
            return redirect('psa:invoice_detail', pk=invoice.pk)
        invoice.refresh_from_db()
    try:
        ok = email_invoice(invoice, recipient=recipient, subject=subject, body=body, request=request,
                           public_link=request.POST.get('public_link') == 'on')
    except Exception as exc:
        messages.error(request, f'Email failed: {exc}')
        return redirect('psa:invoice_detail', pk=invoice.pk)
    if ok:
        if invoice.status == 'draft':
            invoice.status = 'sent'
            invoice.sent_at = timezone.now()
            invoice.save(update_fields=['status', 'sent_at', 'updated_at'])
        AuditLog.log(
            user=request.user, action='update',
            organization=invoice.organization,
            object_type='psa.Invoice', object_id=invoice.pk,
            object_repr=invoice.invoice_number,
            description=f'Emailed invoice {invoice.invoice_number} to {recipient}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Sent invoice {invoice.invoice_number} to {recipient}.')
    else:
        messages.error(request, 'Email send returned 0 recipients.')
    return redirect('psa:invoice_detail', pk=invoice.pk)


@login_required
@require_psa_enabled
def quote_detail(request, pk):
    from accounts.permission_utils import user_has_perm
    from .. import doc_views
    qs = Quote.objects.select_related('client_org', 'organization', 'created_by')
    qs = _quote_scope(request, qs)
    item = get_object_or_404(qs, pk=pk)
    sig = QuoteSignature.objects.filter(quote=item).first()
    from core import workflow_links
    from customer360.standards import document_context as _standards_context
    from ..quote_invoicing import existing_invoice
    from ..quote_contracting import existing_contract
    line_items = list(item.line_items.select_related('price_book_item'))
    return render(request, 'psa/quote_detail.html', {
        # 116.7: technology standards warnings for the quote's customer.
        **_standards_context(request, 'quote', item, line_items),
        'item': item,
        'quote_invoice': existing_invoice(item) if item.status == 'accepted' else None,
        'quote_contract': existing_contract(item) if item.status == 'accepted' else None,
        'client_url': workflow_links.client_url(request, item.client_org_id),
        'opportunity_links': workflow_links.opportunity_links(request, item),
        'line_items': line_items,
        'can_create_po': user_has_perm(request.user, 'procurement_create_po'),
        'linked_pos': item.purchase_orders.all().order_by('-created_at'),
        'signature_checks': sig.verify() if sig else {},
        'doc_progress': doc_views.progress(item, 'quote'),
        'esign': item.esign_status(),
    })


@login_required
@require_psa_enabled
@audited_export('quote_signature_evidence', object_type='psa.Quote')
def quote_signature_evidence(request, pk):
    """ZIP of what the customer signed: content.json (the quote exactly as
    signed), quote.pdf, signature.png, evidence.json and SHA256SUMS. MSP
    staff only, same customer scoping as the quote page."""
    import base64
    import hashlib
    import io
    import zipfile
    from django.http import HttpResponse
    _staff_or_403(request)
    qs = Quote.objects.all()
    qs = _quote_scope(request, qs)
    item = get_object_or_404(qs, pk=pk)
    sig = get_object_or_404(QuoteSignature, quote=item)
    if not sig.is_bound:
        raise Http404('This signature was recorded before signatures were bound to a quote revision.')
    files = {'content.json': sig.content_json.encode('utf-8'), 'evidence.json': sig.evidence_json()}
    if sig.pdf:
        files['quote.pdf'] = bytes(sig.pdf)
    if sig.signature_data.startswith('data:image/png;base64,'):
        try:
            files['signature.png'] = base64.b64decode(sig.signature_data.split(',', 1)[1])
        except Exception:  # noqa: BLE001
            pass
    sums = ''.join(f'{hashlib.sha256(data).hexdigest()}  {name}\n' for name, data in sorted(files.items()))
    sums += f'# content.json sha256 = content_hash {sig.content_hash}\n'
    sums += f'# evidence.json sha256 = evidence_hash {sig.evidence_hash}\n'
    if sig.pdf_hash:
        sums += f'# quote.pdf sha256 = pdf_hash {sig.pdf_hash}\n'
    files['SHA256SUMS'] = sums.encode('utf-8')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    AuditLog.log(user=request.user, action='export', organization=item.organization,
                 object_type='psa.QuoteSignature', object_id=sig.pk, object_repr=item.quote_number,
                 description=f'Downloaded signature evidence for quote {item.quote_number}',
                 ip_address=_client_ip(request), path=request.path)
    response = HttpResponse(buf.getvalue(), content_type='application/zip')
    response['Content-Disposition'] = f'attachment; filename="{item.quote_number}-signature-evidence.zip"'
    response['Cache-Control'] = 'private, no-store'
    return response


# ---------------------------------------------------------------------------
# Phase 10 — Client account view + Charges + Aging report
# ---------------------------------------------------------------------------


@login_required
@require_psa_enabled
def client_account(request, org_id):
    """Per-client account summary: balance, aging, invoices, charges,
    payments, unbilled time + expenses ready to invoice."""
    from ..models import Charge, Invoice, Payment, get_psa_balance
    client = get_object_or_404(_customer_orgs(request), pk=org_id)
    from accounts.permission_utils import has_perm_for_org
    if not has_perm_for_org(request.user, client, 'billing_view_invoices'):
        raise PermissionDenied("You don't have the 'billing_view_invoices' permission for this customer.")

    org = get_request_organization(request)
    summary = get_psa_balance(client, msp_org=org)
    invoices = Invoice.objects.filter(client_org=client)
    charges = Charge.objects.filter(client_org=client)
    if org is not None:
        invoices = invoices.filter(organization=org)
        charges = charges.filter(organization=org)

    payments = Payment.objects.filter(invoice__client_org=client)
    if org is not None:
        payments = payments.filter(invoice__organization=org)

    # Unbilled work — billable time and items on this client's tickets that
    # are not on a live invoice. Phase 102.2: the same rule invoicing uses
    # (psa.billing.billed); this list used to show invoiced time too.
    from ..billing.billed import unbilled_expenses as _unbilled_exp, unbilled_time as _unbilled_time
    unbilled_time = (_unbilled_time(TicketTimeEntry.objects.filter(ticket__organization=client))
                     .select_related('ticket', 'user').order_by('-started_at')[:50])
    unbilled_expenses = (_unbilled_exp(TicketExpense.objects.filter(ticket__organization=client))
                         .select_related('ticket', 'user').order_by('-incurred_on')[:50])

    return render(request, 'psa/client_account.html', {
        'client': client,
        'summary': summary,
        'invoices': invoices.select_related('client_org').order_by('-invoice_date')[:100],
        'charges': charges.order_by('-charge_date')[:100],
        'payments': payments.select_related('invoice').order_by('-paid_on')[:50],
        'unbilled_time': unbilled_time,
        'unbilled_expenses': unbilled_expenses,
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def charge_add(request, org_id):
    """Quick-add a one-off charge against a client's account."""
    from ..models import Charge
    from datetime import date as _date
    org = get_request_organization(request)
    client = get_object_or_404(_customer_orgs(request), pk=org_id)
    # Charges become invoice lines: the invoice-writing flag, which this
    # path never checked.
    _require_org_perm(request, client, 'billing_send_invoices')
    _require_org_perm(request, client, 'billing_manage_charges')  # 64.8

    description = (request.POST.get('description') or '').strip()
    if not description:
        messages.error(request, 'Description is required.')
        return redirect('psa:client_account', org_id=org_id)
    from core.money import parse_amount
    amount = parse_amount(request.POST.get('amount')) or 0  # FIN-06: Decimal, never float
    if amount <= 0:
        messages.error(request, 'Amount must be positive.')
        return redirect('psa:client_account', org_id=org_id)

    Charge.objects.create(
        organization=org or client,
        client_org=client,
        description=description[:300],
        amount=amount,
        currency=(request.POST.get('currency') or 'USD')[:8],
        charge_date=request.POST.get('charge_date') or _date.today(),
        is_credit=request.POST.get('is_credit') == 'on',
        is_recurring=request.POST.get('is_recurring') == 'on',
        recurrence=request.POST.get('recurrence') or 'once',
        notes=(request.POST.get('notes') or '').strip(),
        created_by=request.user,
    )
    AuditLog.log(
        user=request.user, action='create',
        organization=org or client,
        object_type='psa.Charge', object_id=0,
        object_repr=description,
        description=f'{"Credit" if request.POST.get("is_credit") == "on" else "Charge"} {amount:.2f} on {client.name}: {description}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Recorded {"credit" if request.POST.get("is_credit") == "on" else "charge"} of {amount:.2f}.')
    return redirect('psa:client_account', org_id=org_id)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def charge_invoice(request, org_id):
    """Roll all uninvoiced charges + credits for this client into a new
    draft invoice. Marks each charge invoiced=True with invoice FK set."""
    org = get_request_organization(request)
    client = get_object_or_404(_customer_orgs(request), pk=org_id)
    _require_org_perm(request, client, 'billing_send_invoices')
    # Phase 102.1: one transaction under the customer's billing lock; each
    # charge is claimed only while still unbilled, so a double click or retry
    # bills nothing twice (psa.billing.billed.bundle_charges).
    from ..billing.billed import DoubleBilling, bundle_charges
    try:
        invoice, bundled = bundle_charges(client, actor=request.user, msp_org=org)
    except DoubleBilling:
        messages.error(request, 'These charges were being invoiced at the same time; nothing was added.')
        return redirect('psa:client_account', org_id=org_id)
    if invoice is None:
        messages.info(request, 'No uninvoiced charges or credits to bill.')
        return redirect('psa:client_account', org_id=org_id)
    messages.success(request, f'Bundled {bundled} item(s) into invoice {invoice.invoice_number}.')
    return redirect('psa:invoice_detail', pk=invoice.pk)


@login_required
@require_psa_enabled
def aging_report(request):
    """Cross-client aging report. Sums each client's outstanding balance
    bucketed by 0-30 / 31-60 / 61-90 / 90+ days past due_date."""
    from ..models import Invoice, get_psa_balance
    from core.models import Organization
    from accounts.permission_utils import orgs_with_perm
    org = get_request_organization(request)
    # AR aging had no permission check: any signed-in user (a customer user
    # included) read it. It needs billing_view_aging, and lists only the
    # customers the user holds it for (customer users: their own).
    allowed = orgs_with_perm(request.user, 'billing_view_aging')
    if allowed is not None and not allowed:
        raise PermissionDenied("You don't have the 'billing_view_aging' permission.")

    # Find every client that has at least one non-void invoice
    client_ids = Invoice.objects.exclude(status='void').values_list('client_org', flat=True)
    if org is not None:
        client_ids = Invoice.objects.filter(organization=org).exclude(status='void').values_list('client_org', flat=True)
    client_ids = set(client_ids)
    if allowed is not None:
        client_ids &= allowed
    if not _is_msp_staff(request):
        client_ids &= set(_member_org_ids(request))
    client_ids = list(client_ids)
    rows = []
    totals = {'outstanding': 0, '0_30': 0, '31_60': 0, '61_90': 0, '90_plus': 0,
              'credit_total': 0, 'invoice_credits': 0, 'net_balance': 0}
    for client in Organization.objects.filter(pk__in=client_ids).order_by('name'):
        s = get_psa_balance(client, msp_org=org)
        # A client whose only balance is a credit memo has nothing
        # outstanding and no account credit, and would drop off the report
        # entirely — hiding the very thing that needs actioning.
        if (s['outstanding'] == 0 and s['credit_total'] == 0
                and s['invoice_credits'] == 0):
            continue
        rows.append({'client': client, 'summary': s})
        totals['outstanding'] += float(s['outstanding'])
        totals['credit_total'] += float(s['credit_total'])
        totals['invoice_credits'] += float(s['invoice_credits'])
        totals['net_balance'] += float(s['net_balance'])
        for k in ('0_30', '31_60', '61_90', '90_plus'):
            totals[k] += float(s['aging'][k])

    return render(request, 'psa/aging_report.html', {
        'rows': rows,
        'totals': totals,
    })


# ---------------------------------------------------------------------------
# Apply a Process workflow to a native PSA ticket
# ---------------------------------------------------------------------------


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def ticket_launch_workflow(request, ticket_number):
    """
    Pick a process from the catalog (organization-scoped + global) and
    launch a ProcessExecution against this ticket. The execution gets
    `native_psa_ticket=ticket` so the relationship is queryable from
    either side.
    """
    _staff_or_403(request)  # technician operation; customers use the portal
    from processes.models import Process, ProcessExecution
    from django.db.models import Q

    org = get_request_organization(request)
    qs = Ticket.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    ticket = get_object_or_404(qs, ticket_number=ticket_number)

    # Available processes — global + same-org as the ticket's client
    processes = Process.objects.filter(
        Q(is_global=True) | Q(organization=ticket.organization),
        is_active=True,
    ).order_by('name')

    if request.method == 'POST':
        try:
            process = processes.get(pk=request.POST.get('process') or 0)
        except (Process.DoesNotExist, ValueError):
            messages.error(request, 'Pick a valid workflow.')
            return redirect('psa:ticket_detail', ticket_number=ticket_number)

        execution = ProcessExecution.objects.create(
            process=process,
            organization=ticket.organization,
            assigned_to=request.user,
            started_by=request.user,
            started_at=timezone.now(),
            status='in_progress',
            native_psa_ticket=ticket,
            notes=(request.POST.get('notes') or '').strip()[:5000],
        )

        # Drop a system note on the ticket so timeline shows the launch
        TicketComment.objects.create(
            ticket=ticket, body=f'Launched workflow: **{process.name}** (execution #{execution.pk})',
            is_internal=True, is_system=True,
            source='workflow',
        )
        AuditLog.log(
            user=request.user, action='create',
            organization=ticket.organization,
            object_type='processes.ProcessExecution', object_id=execution.pk,
            object_repr=f'{process.name} on {ticket.ticket_number}',
            description=f'Launched workflow "{process.name}" against {ticket.ticket_number}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Launched "{process.name}".')
        try:
            return redirect('processes:execution_detail', pk=execution.pk)
        except Exception:
            return redirect('psa:ticket_detail', ticket_number=ticket_number)

    return render(request, 'psa/ticket_launch_workflow.html', {
        'ticket': ticket,
        'processes': processes,
    })


# ---------------------------------------------------------------------------
# Invite a client portal user — creates User + Membership + emails a set-password link
# ---------------------------------------------------------------------------


@login_required
@require_admin
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def portal_invite(request, org_id):
    """
    Send a portal invite to a client user. Creates a Django User (with
    an unusable password), a Membership in the client org, and emails
    a one-time tokenized set-password link.
    """
    from django.contrib.auth.models import User
    from django.contrib.auth.tokens import default_token_generator
    from django.utils.encoding import force_bytes
    from django.utils.http import urlsafe_base64_encode
    from django.urls import reverse
    from django.core.mail import EmailMultiAlternatives
    from accounts.models import Membership, Role
    from psa.models import ClientPSASettings

    org = get_object_or_404(_customer_orgs(request), pk=org_id)

    if request.method == 'POST':
        email = (request.POST.get('email') or '').strip().lower()
        full_name = (request.POST.get('full_name') or '').strip()
        if not email or '@' not in email:
            messages.error(request, 'A valid email is required.')
            return redirect_to_current_path(request)

        # Ensure the org has portal_enabled — invite is meaningless otherwise.
        settings_row, _ = ClientPSASettings.objects.get_or_create(organization=org)
        if not settings_row.portal_enabled:
            settings_row.portal_enabled = True
            settings_row.save(update_fields=['portal_enabled', 'updated_at'])
            messages.info(request, f'Enabled the customer portal for {org.name}.')

        first, _, last = full_name.partition(' ')
        existing = User.objects.filter(email__iexact=email).order_by('pk').first()
        if existing is not None and (
                existing.is_superuser or existing.is_staff or is_msp_staff(existing)):
            # A portal invite would mint a set-password link for this account
            # (shown on screen when mail fails) and attach it to a customer:
            # never for an MSP account.
            messages.error(request, f'{email} belongs to an MSP staff account and cannot be '
                                    f'invited to a customer portal.')
            return redirect_to_current_path(request)
        if existing is None:
            user = User.objects.create(
                username=email[:150], email=email, first_name=first[:30],
                last_name=last[:150], is_active=True)
            user.set_unusable_password()
            user.save()
        else:
            user = existing
        # An account that already has a password, or belongs to another
        # customer, is added without a set-password link: the link resets the
        # password, and handing it to whoever sent the invite would let them
        # take over somebody else's account.
        fresh_account = (not user.has_usable_password() and not Membership.objects.filter(
            user=user).exclude(organization=org).exists())

        is_org_admin = request.POST.get('is_org_admin') == 'on'
        # Delegation (accounts.delegation): a new member needs invite rights
        # here and gets Read-Only; re-inviting an existing member (which
        # reactivates a suspended one) is managing that member, so the
        # inviter may not exceed or undo what they could not change
        # directly; nobody re-invites themselves.
        from accounts.delegation import can_assign_role, can_manage_member
        existing_m = Membership.objects.filter(user=user, organization=org).first()
        # A new portal user sees only their own tickets and may file and
        # reply to them: Read-Only plus the Ticket Contributor add-on
        # (accounts.portal_access). Organization-wide tickets, approvals and
        # agreement evidence are separate, explicit grants.
        from accounts.portal_access import CONTRIBUTOR, addon_templates
        from accounts.models import RoleTemplate
        contributor = addon_templates(RoleTemplate).get(CONTRIBUTOR)
        contributor_denied = ''
        if existing_m is None:
            verdict = can_assign_role(request.user, org, None, simple_role=Role.READONLY, target_user=user)
            if verdict and contributor is not None:
                with_addon = can_assign_role(request.user, org, None, simple_role=Role.READONLY,
                                             target_user=user, additional_roles=[contributor])
                if not with_addon:
                    contributor_denied = with_addon.reason
                    contributor = None
        else:
            verdict = can_manage_member(request.user, org, existing_m)
        if verdict and is_org_admin and not request.user.is_superuser:
            from accounts.permission_utils import user_has_org_perm
            if not user_has_org_perm(request.user, org, 'org_manage_members'):
                from accounts.delegation import Verdict
                verdict = Verdict(False, "Making someone a portal administrator needs 'org_manage_members'.")
        if not verdict:
            from accounts.role_audit import record_delegation_denied
            record_delegation_denied(request, 'portal invite', verdict.reason, organization=org, target=user)
            if existing is None:
                user.delete()
            messages.error(request, verdict.reason)
            return redirect_to_current_path(request)
        membership, m_created = Membership.objects.get_or_create(
            user=user, organization=org,
            defaults={'role': Role.READONLY, 'is_active': True,
                      'is_org_admin': is_org_admin,
                      'invited_by': request.user},
        )
        if m_created:
            if contributor is not None:
                membership.additional_roles.add(contributor)
            else:
                messages.warning(request, f'{email} can sign in but cannot file or reply to tickets until '
                                          'someone adds the Ticket Contributor role'
                                          + (f' ({contributor_denied})' if contributor_denied else '') + '.')
        if not m_created:
            # Re-inviting someone reactivates them; it never changes the
            # role they already hold (it used to reset it to Read-Only).
            membership.is_active = True
            membership.is_org_admin = membership.is_org_admin or is_org_admin
            membership.save(update_fields=['is_active', 'is_org_admin', 'updated_at'])

        if not fresh_account:
            AuditLog.log(
                user=request.user, action='update', organization=org,
                object_type='auth.User', object_id=user.pk,
                object_repr=f'portal user {email}',
                description=f'Added existing account {email} to {org.name} portal (no password link)',
                ip_address=_client_ip(request), path=request.path,
            )
            messages.success(request, f'{email} already has an account; they can sign in at '
                                      f'{request.build_absolute_uri("/portal/")} to reach {org.name}.')
            return redirect('psa:client_account', org_id=org.pk)

        # Build one-time password-set link
        uid = urlsafe_base64_encode(force_bytes(user.pk))
        token = default_token_generator.make_token(user)
        # Both links are on the customer portal (its own host name when one
        # is configured), never on the staff sign-in.
        from core.portal_surface import portal_absolute_url, portal_login_path
        path = reverse('portal_auth:set_password',
                       kwargs={'uidb64': uid, 'token': token})
        link = portal_absolute_url(path, request)

        portal_url = portal_absolute_url(portal_login_path(), request)
        subject = f'Your support portal account for {org.name}'
        text = (
            f'Hello{(" " + first) if first else ""},\n\n'
            f'You have been invited to access the support portal for {org.name}.\n\n'
            f'1. Click the link below to set your password:\n   {link}\n\n'
            f'2. After setting your password, sign in at:\n   {portal_url}\n\n'
            f'From there you can submit tickets, see updates from our support '
            f'team, and read knowledge-base articles we make available.\n\n'
            f'If you did not expect this invitation, you can safely ignore this email.\n'
        )
        try:
            msg = EmailMultiAlternatives(subject, text, to=[email])
            msg.send(fail_silently=False)
        except Exception as exc:
            messages.warning(request, f'User created but email send failed: {exc}. Invite link: {link}')
        else:
            messages.success(request, f'Invited {email} to the {org.name} portal.')

        AuditLog.log(
            user=request.user, action='create',
            organization=org,
            object_type='auth.User', object_id=user.pk,
            object_repr=f'portal user {email}',
            description=f'Invited {email} to {org.name} portal (membership=readonly)',
            ip_address=_client_ip(request), path=request.path,
        )
        return redirect('psa:client_account', org_id=org.pk)

    # GET — show the invite form
    return render(request, 'psa/portal_invite.html', {
        'org': org,
    })


# ---------------------------------------------------------------------------
# Procurement (Phase 4.1) — Purchase Requisitions + Purchase Orders
# ---------------------------------------------------------------------------



def _msp_staff_only(view_fn):
    """Procurement is the MSP's purchasing: requisitions, purchase orders,
    vendors and receiving carry vendor costs (the MSP's cost of what it sells
    on). Customer users never reach it, whatever their role's procurement_*
    flags say; customer roles granted procurement_view and
    procurement_create_pr by default, so until this a customer user could
    read their purchase orders' unit costs."""
    from functools import wraps

    @wraps(view_fn)
    def _wrapped(request, *args, **kwargs):
        _staff_or_403(request)
        return view_fn(request, *args, **kwargs)
    return _wrapped



def _procurement_save_lines(item, line_model, request):
    """Replace line_items on a PR/PO from POSTed lists.

    No line fields posted → lines untouched. Columns of different lengths or
    a malformed quantity/price → lines untouched and the problem returned, so
    the caller can warn; rows carry no ids, so a bad row can't be matched to
    the saved line it would replace. Every row blank → lines cleared.
    Returns a list of problem descriptions (empty when saved).
    """
    from decimal import Decimal, InvalidOperation
    descs = request.POST.getlist('li_description')
    if not descs:
        return []
    skus = request.POST.getlist('li_sku')
    providers = request.POST.getlist('li_provider')
    qtys = request.POST.getlist('li_quantity')
    prices = request.POST.getlist('li_unit_price')
    if any(len(col) != len(descs) for col in (qtys, prices)) or \
            any(col and len(col) != len(descs) for col in (skus, providers)):
        return ['the line columns did not line up']
    rows = []
    for i, d in enumerate(descs):
        if not (d or '').strip():
            continue
        try:
            qf = Decimal(qtys[i].strip() or '1')
            pf = Decimal(prices[i].strip() or '0')
        except (InvalidOperation, ValueError):
            return [f'line {i + 1} has a quantity or price that is not a number']
        if not (qf.is_finite() and pf.is_finite()) or qf < 0 or pf < 0:
            return [f'line {i + 1} has a quantity or price that is not a number']
        kwargs = dict(
            sort_order=i,
            description=d.strip()[:300],
            sku=(skus[i] if i < len(skus) else '')[:80],
            distributor_provider=(providers[i] if i < len(providers) else '')[:40],
            quantity=qf, unit_price=pf,
        )
        if line_model.__name__ == 'PurchaseOrderLineItem':
            kwargs['po'] = item
        else:
            kwargs['requisition'] = item
        rows.append(kwargs)
    item.line_items.all().delete()
    for kwargs in rows:
        line_model.objects.create(**kwargs)
    return []


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
def requisition_list(request):
    from ..models import PurchaseRequisition
    org = get_request_organization(request)
    qs = PurchaseRequisition.objects.select_related('client_org', 'requested_by', 'approver')
    if org is not None:
        qs = _quote_scope(request, qs)
    elif not is_cross_tenant_user(request):  # Global View: every-customer reach only
        qs = qs.none()
    status = request.GET.get('status')
    if status in {c[0] for c in PurchaseRequisition.STATUS_CHOICES}:
        qs = qs.filter(status=status)

    # Mine vs. everyone — non-approvers see only their own PRs by default.
    can_approve = user_has_perm(request.user, 'procurement_approve_pr')
    mine_param = request.GET.get('mine')
    if can_approve:
        # Approvers see all by default; ?mine=1 narrows to their own.
        view_mine = mine_param == '1'
    else:
        # Techs without approve perm see only their PRs (always).
        view_mine = True
    if view_mine:
        qs = qs.filter(requested_by=request.user)

    return render(request, 'psa/requisition_list.html', {
        'requisitions': qs.order_by('-requested_at')[:200],
        'status_filter': status or '',
        'view_mine': view_mine,
        'can_approve': can_approve,
    })


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
def requisition_detail(request, pk):
    from ..models import PurchaseRequisition
    from accounts.permission_utils import user_has_perm
    qs = PurchaseRequisition.objects.select_related(
        'client_org', 'organization', 'requested_by', 'approver',
        'source_ticket', 'source_project',
    )
    qs = _quote_scope(request, qs)
    item = get_object_or_404(qs, pk=pk)
    from customer360.standards import document_context as _standards_context
    line_items = list(item.line_items.all())
    return render(request, 'psa/requisition_detail.html', {
        # 116.7: technology standards warnings for the requisition's customer.
        **_standards_context(request, 'requisition', item, line_items),
        'item': item,
        'line_items': line_items,
        'can_approve': user_has_perm(request.user, 'procurement_approve_pr'),
        'can_create_po': user_has_perm(request.user, 'procurement_create_po'),
    })


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_create_pr')
@require_http_methods(['GET', 'POST'])
def requisition_form(request, pk=None):
    from decimal import Decimal
    from ..models import PurchaseRequisition, PurchaseRequisitionLineItem
    from core.models import Organization
    if pk:
        item = get_object_or_404(_for_customer(request, PurchaseRequisition.objects.all()), pk=pk)
        org = item.organization
    else:
        item = None
        org = get_request_organization(request)

    client_orgs = _customer_orgs(request).filter(is_active=True).order_by('name')

    def _render():
        from customer360.standards import document_context as _standards_context
        return render(request, 'psa/requisition_form.html', {
            **(_standards_context(request, 'requisition', item) if item and item.pk else {}),
            'item': item,
            'client_orgs': client_orgs,
            'status_choices': PurchaseRequisition.STATUS_CHOICES,
            'line_items': item.line_items.all() if item else [],
            'selected_org_id': item.organization_id if item else (org.pk if org else None),
        })

    if request.method == 'POST':
        posted_org_id = (request.POST.get('organization_id') or '').strip()
        if posted_org_id:
            try:
                item_org = _customer_orgs(request).get(pk=int(posted_org_id), is_active=True)
            except (Organization.DoesNotExist, ValueError, TypeError):
                messages.error(request, 'Invalid organization.')
                return _render()
        else:
            item_org = org

        if item_org is None:
            messages.error(request, 'Please choose an MSP organization for this requisition.')
            return _render()

        title = (request.POST.get('title') or '').strip()
        if not title:
            messages.error(request, 'Title is required.')
            return _render()

        from ..form_fields import PostedFields
        f = PostedFields(request.POST)
        # Absent keeps the saved client; blank clears it; unknown keeps it.
        client_org = item.client_org if item else None
        if f.has('client_org'):
            client_org_id = (request.POST.get('client_org') or '').strip()
            client_org = None
            if client_org_id:
                try:
                    client_org = _customer_orgs(request).get(pk=int(client_org_id))
                except (Organization.DoesNotExist, ValueError, TypeError):
                    f.malformed.append('client_org')
                    client_org = item.client_org if item else None

        if item is None:
            item = PurchaseRequisition(
                organization=item_org,
                title=title,
                requested_by=request.user,
            )
        item.organization = item_org
        item.client_org = client_org
        item.title = title
        item.description = f.text('description', item.description)
        item.notes = f.text('notes', item.notes)
        # status only changeable if approve/reject — drafts stay draft from form
        if not pk:
            item.status = 'draft'
        # A percentage (8.75 = 8.75%).
        item.tax_rate = f.decimal('tax_rate', item.tax_rate, minimum=Decimal('0'), maximum=Decimal('100'))
        item.currency = (f.text('currency', item.currency or 'USD') or 'USD')[:8]
        item.save()
        f.warn(request, 'Requisition saved')

        line_problems = _procurement_save_lines(item, PurchaseRequisitionLineItem, request)
        if line_problems:
            messages.warning(request, 'Line items were not changed: ' + '; '.join(line_problems) + '.')
        item.recompute_totals()
        item.save(update_fields=['subtotal', 'tax_amount', 'total', 'updated_at'])

        AuditLog.log(
            user=request.user, action='update' if pk else 'create',
            organization=item_org,
            object_type='psa.PurchaseRequisition', object_id=item.pk,
            object_repr=item.pr_number,
            description=f'{"Updated" if pk else "Created"} requisition {item.pr_number}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Saved {item.pr_number}.')
        return redirect('psa:requisition_detail', pk=item.pk)

    return _render()


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_create_pr')
@require_http_methods(['POST'])
def requisition_submit(request, pk):
    from ..models import PurchaseRequisition
    qs = PurchaseRequisition.objects.all()
    qs = _quote_scope(request, qs)
    item = get_object_or_404(qs, pk=pk)
    if item.status != 'draft':
        messages.error(request, f'Cannot submit — already {item.get_status_display()}.')
        return redirect('psa:requisition_detail', pk=item.pk)
    # 116.7: conflicts in a category whose standard needs approval are
    # accepted (recorded) before the requisition goes for approval.
    from customer360.standards import blocking_findings, blocking_message
    _blocking = blocking_findings('requisition', item)
    if _blocking:
        messages.error(request, blocking_message(_blocking))
        return redirect('psa:requisition_detail', pk=item.pk)
    item.status = 'submitted'
    item.save(update_fields=['status', 'updated_at'])
    AuditLog.log(
        user=request.user, action='update',
        organization=item.organization,
        object_type='psa.PurchaseRequisition', object_id=item.pk,
        object_repr=item.pr_number,
        description=f'Submitted requisition {item.pr_number} for approval',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Requisition {item.pr_number} submitted for approval.')
    return redirect('psa:requisition_detail', pk=item.pk)


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_approve_pr')
@require_http_methods(['POST'])
def requisition_decide(request, pk):
    from ..models import PurchaseRequisition
    qs = PurchaseRequisition.objects.all()
    qs = _quote_scope(request, qs)
    item = get_object_or_404(qs, pk=pk)
    if item.status != 'submitted':
        messages.error(request, f'Cannot decide — requisition is {item.get_status_display()}.')
        return redirect('psa:requisition_detail', pk=item.pk)

    decision = (request.POST.get('decision') or '').strip()
    note = (request.POST.get('decision_note') or '').strip()
    if decision == 'approve':
        item.status = 'approved'
    elif decision == 'reject':
        item.status = 'rejected'
    else:
        messages.error(request, 'Decision must be approve or reject.')
        return redirect('psa:requisition_detail', pk=item.pk)

    item.approver = request.user
    item.decided_at = timezone.now()
    item.decision_note = note
    item.save(update_fields=['status', 'approver', 'decided_at',
                             'decision_note', 'updated_at'])
    AuditLog.log(
        user=request.user, action='update',
        organization=item.organization,
        object_type='psa.PurchaseRequisition', object_id=item.pk,
        object_repr=item.pr_number,
        description=f'{decision.capitalize()}d requisition {item.pr_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Requisition {item.pr_number} {item.get_status_display().lower()}.')
    return redirect('psa:requisition_detail', pk=item.pk)


@login_required
@require_psa_enabled
@_msp_staff_only
@require_http_methods(['POST'])
def requisition_to_po(request, pk):
    """Convert an approved PR into a draft PO with the same line items.

    Either approve-PR or create-PO permission is sufficient — managers who
    approve the PR are usually the same people kicking off the PO step.
    """
    if not (
        user_has_perm(request.user, 'procurement_approve_pr')
        or user_has_perm(request.user, 'procurement_create_po')
    ):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied(
            "You don't have the 'procurement_approve_pr' or 'procurement_create_po' permission."
        )
    from ..models import (
        PurchaseRequisition, PurchaseOrder, PurchaseOrderLineItem,
    )
    qs = PurchaseRequisition.objects.all()
    qs = _quote_scope(request, qs)
    pr = get_object_or_404(qs, pk=pk)
    if pr.status != 'approved':
        messages.error(request, f'Cannot convert — requisition is {pr.get_status_display()}.')
        return redirect('psa:requisition_detail', pk=pr.pk)

    vendor_name = (request.POST.get('vendor_name') or '').strip() or 'Vendor TBD'
    vendor_email = (request.POST.get('vendor_email') or '').strip()

    po = PurchaseOrder.objects.create(
        organization=pr.organization,
        client_org=pr.client_org,
        requisition=pr,
        vendor_name=vendor_name[:200],
        vendor_email=vendor_email[:254],
        title=pr.title[:200],
        notes=pr.notes,
        tax_rate=pr.tax_rate,
        currency=pr.currency,
        created_by=request.user,
    )
    for li in pr.line_items.all():
        PurchaseOrderLineItem.objects.create(
            po=po,
            description=li.description,
            sku=li.sku,
            distributor_provider=li.distributor_provider,
            quantity=li.quantity,
            unit_price=li.unit_price,
            sort_order=li.sort_order,
        )
    po.recompute_totals()
    po.save(update_fields=['subtotal', 'tax_amount', 'total', 'updated_at'])

    pr.status = 'converted'
    pr.save(update_fields=['status', 'updated_at'])

    AuditLog.log(
        user=request.user, action='create',
        organization=po.organization,
        object_type='psa.PurchaseOrder', object_id=po.pk,
        object_repr=po.po_number,
        description=f'Converted {pr.pr_number} to PO {po.po_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Created {po.po_number} from {pr.pr_number}.')
    return redirect('psa:po_detail', pk=po.pk)


# --- Purchase Orders ---


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
def po_list(request):
    from ..models import PurchaseOrder
    org = get_request_organization(request)
    qs = PurchaseOrder.objects.select_related('client_org', 'created_by')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # Global View: every-customer reach only
        qs = qs.none()
    status = request.GET.get('status')
    if status in {c[0] for c in PurchaseOrder.STATUS_CHOICES}:
        qs = qs.filter(status=status)
    return render(request, 'psa/po_list.html', {
        'pos': qs.order_by('-created_at')[:200],
        'status_filter': status or '',
    })


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
def po_detail(request, pk):
    from ..distributor_orders import available_connections as _distributor_connections
    from ..models import PurchaseOrder
    from accounts.permission_utils import user_has_perm
    org = get_request_organization(request)
    qs = PurchaseOrder.objects.select_related(
        'client_org', 'organization', 'requisition', 'created_by',
    )
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    item = get_object_or_404(qs, pk=pk)
    from customer360.standards import document_context as _standards_context
    line_items = list(item.line_items.all())
    return render(request, 'psa/po_detail.html', {
        # 116.7: technology standards warnings for the order's customer.
        **_standards_context(request, 'purchase_order', item, line_items),
        'item': item,
        'line_items': line_items,
        'receipts': item.receipts.all().select_related('received_by').prefetch_related('lines__po_line'),
        'open_back_orders': item.back_orders.filter(status='open').select_related('po_line'),
        'can_edit_po': user_has_perm(request.user, 'procurement_create_po'),
        'can_send_po': user_has_perm(request.user, 'procurement_send_po'),
        'can_receive': user_has_perm(request.user, 'procurement_view'),
        # 73.2: distributor submissions and the connections an order can go to.
        'distributor_orders': list(item.distributor_orders.all()),
        'distributor_connections': (list(_distributor_connections(item))
                                    if user_has_perm(request.user, 'procurement_send_po') else []),
    })


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_create_po')
@require_http_methods(['GET', 'POST'])
def po_form(request, pk=None):
    from decimal import Decimal
    from ..models import PurchaseOrder, PurchaseOrderLineItem
    from core.models import Organization
    if pk:
        item = get_object_or_404(_for_customer(request, PurchaseOrder.objects.all()), pk=pk)
        org = item.organization
    else:
        item = None
        org = get_request_organization(request)

    client_orgs = _customer_orgs(request).filter(is_active=True).order_by('name')

    # Phase 4.3: list of selectable vendors for the FK dropdown
    from assets.models import Vendor as ProcurementVendor
    vendor_choices = ProcurementVendor.objects.filter(is_active=True).order_by('name')

    def _render():
        from customer360.standards import document_context as _standards_context
        return render(request, 'psa/po_form.html', {
            **(_standards_context(request, 'purchase_order', item) if item and item.pk else {}),
            'item': item,
            'client_orgs': client_orgs,
            'status_choices': PurchaseOrder.STATUS_CHOICES,
            'line_items': item.line_items.all() if item else [],
            'selected_org_id': item.organization_id if item else (org.pk if org else None),
            'vendor_choices': vendor_choices,
        })

    if request.method == 'POST':
        posted_org_id = (request.POST.get('organization_id') or '').strip()
        if posted_org_id:
            try:
                item_org = _customer_orgs(request).get(pk=int(posted_org_id), is_active=True)
            except (Organization.DoesNotExist, ValueError, TypeError):
                messages.error(request, 'Invalid organization.')
                return _render()
        else:
            item_org = org
        if item_org is None:
            messages.error(request, 'Please choose an MSP organization for this PO.')
            return _render()

        # Phase 4.3 — vendor FK lookup (optional). If set, snapshot fields
        # auto-fill from the vendor row when the corresponding form field
        # is blank.
        vendor_obj = None
        vendor_id = (request.POST.get('vendor') or '').strip()
        if vendor_id:
            try:
                vendor_obj = ProcurementVendor.objects.get(pk=int(vendor_id))
            except (ProcurementVendor.DoesNotExist, ValueError, TypeError):
                vendor_obj = None

        title = (request.POST.get('title') or '').strip()
        vendor_name = (request.POST.get('vendor_name') or '').strip()
        # If user picked a vendor and didn't type a name, fall back to vendor.name
        if not vendor_name and vendor_obj:
            vendor_name = vendor_obj.name
        if not title or not vendor_name:
            messages.error(request, 'Title and vendor name are required.')
            return _render()

        from ..form_fields import PostedFields
        f = PostedFields(request.POST)
        client_org = item.client_org if item else None
        if f.has('client_org'):
            client_org_id = (request.POST.get('client_org') or '').strip()
            client_org = None
            if client_org_id:
                try:
                    client_org = _customer_orgs(request).get(pk=int(client_org_id))
                except (Organization.DoesNotExist, ValueError, TypeError):
                    f.malformed.append('client_org')
                    client_org = item.client_org if item else None

        if item is None:
            item = PurchaseOrder(
                organization=item_org,
                created_by=request.user,
            )
        item.organization = item_org
        item.client_org = client_org
        item.vendor = vendor_obj
        item.title = title[:200]
        item.vendor_name = vendor_name[:200]
        # Auto-fill snapshot fields from the vendor when the form field is blank
        posted_vendor_email = f.text('vendor_email', item.vendor_email or '')
        posted_vendor_phone = f.text('vendor_phone', item.vendor_phone or '')
        posted_vendor_address = f.text('vendor_address', item.vendor_address or '')
        if vendor_obj:
            posted_vendor_email = posted_vendor_email or (vendor_obj.contact_email or '')
            posted_vendor_phone = posted_vendor_phone or (vendor_obj.contact_phone or '')
            posted_vendor_address = posted_vendor_address or (vendor_obj.billing_address or '')
        item.vendor_email = posted_vendor_email[:254]
        item.vendor_phone = posted_vendor_phone[:40]
        item.vendor_address = posted_vendor_address
        item.notes = f.text('notes', item.notes)
        item.status = f.choice('status', item.status or 'draft',
                               {c[0] for c in PurchaseOrder.STATUS_CHOICES})
        item.issue_date = f.date('issue_date', item.issue_date)
        # Auto-fill expected delivery from issue_date + vendor lead time when
        # blank and a vendor is set.
        expected = f.date('expected_delivery_date', item.expected_delivery_date)
        if not expected and vendor_obj and item.issue_date:
            from datetime import timedelta as _td
            try:
                expected = (item.issue_date + _td(days=vendor_obj.default_lead_time_days)).isoformat() \
                    if hasattr(item.issue_date, 'isoformat') else None
            except Exception:
                expected = None
        elif not expected and vendor_obj:
            from datetime import date as _d, timedelta as _td
            expected = (_d.today() + _td(days=vendor_obj.default_lead_time_days)).isoformat()
        item.expected_delivery_date = expected or None
        # `po_flags` marks that the drop-ship checkbox was rendered.
        item.is_drop_ship = f.flag('is_drop_ship', item.is_drop_ship, 'po_flags')
        item.ship_to_name = f.text('ship_to_name', item.ship_to_name or '')[:200]
        item.ship_to_address = f.text('ship_to_address', item.ship_to_address or '')
        item.tax_rate = f.decimal('tax_rate', item.tax_rate, minimum=Decimal('0'), maximum=Decimal('100'))
        item.shipping_cost = f.decimal('shipping_cost', item.shipping_cost, minimum=Decimal('0'))
        item.currency = (f.text('currency', item.currency or 'USD') or 'USD')[:8]
        item.save()
        f.warn(request, 'Purchase order saved')

        line_problems = _procurement_save_lines(item, PurchaseOrderLineItem, request)
        if line_problems:
            messages.warning(request, 'Line items were not changed: ' + '; '.join(line_problems) + '.')
        item.recompute_totals()
        item.save(update_fields=['subtotal', 'tax_amount', 'total', 'updated_at'])

        AuditLog.log(
            user=request.user, action='update' if pk else 'create',
            organization=item_org,
            object_type='psa.PurchaseOrder', object_id=item.pk,
            object_repr=item.po_number,
            description=f'{"Updated" if pk else "Created"} purchase order {item.po_number}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Saved {item.po_number}.')
        return redirect('psa:po_detail', pk=item.pk)

    return _render()


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
def po_pdf(request, pk):
    from django.http import HttpResponse
    from ..po_pdf import render_po_pdf
    from ..models import PurchaseOrder
    org = get_request_organization(request)
    qs = PurchaseOrder.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    po = get_object_or_404(
        qs.select_related('client_org', 'organization'), pk=pk,
    )
    pdf_bytes = render_po_pdf(po)
    resp = HttpResponse(pdf_bytes, content_type='application/pdf')
    disposition = 'attachment' if request.GET.get('download') else 'inline'
    resp['Content-Disposition'] = f'{disposition}; filename="{po.po_number}.pdf"'
    return resp


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_send_po')
@require_http_methods(['POST'])
def po_send(request, pk):
    from ..po_pdf import email_po
    from ..models import PurchaseOrder
    org = get_request_organization(request)
    qs = PurchaseOrder.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    po = get_object_or_404(qs.select_related('client_org', 'organization'), pk=pk)
    recipient = (request.POST.get('recipient') or po.vendor_email or '').strip()
    subject = (request.POST.get('subject') or '').strip()
    body = (request.POST.get('body') or '').strip()
    if not recipient or '@' not in recipient:
        messages.error(request, 'Provide a valid vendor recipient email.')
        return redirect('psa:po_detail', pk=po.pk)
    try:
        ok = email_po(po, recipient=recipient, subject=subject, body=body)
    except Exception as exc:
        messages.error(request, f'Email failed: {exc}')
        return redirect('psa:po_detail', pk=po.pk)
    if ok:
        if po.status == 'draft':
            po.status = 'sent'
            po.sent_at = timezone.now()
            po.save(update_fields=['status', 'sent_at', 'updated_at'])
        AuditLog.log(
            user=request.user, action='update',
            organization=po.organization,
            object_type='psa.PurchaseOrder', object_id=po.pk,
            object_repr=po.po_number,
            description=f'Emailed PO {po.po_number} to {recipient}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Sent PO {po.po_number} to {recipient}.')
    else:
        messages.error(request, 'Email send returned 0 recipients.')
    return redirect('psa:po_detail', pk=po.pk)


# ---------------------------------------------------------------------------
# 73.2 — Distributor ordering (submit a PO through a distributor's API)
# ---------------------------------------------------------------------------

def _po_for_request(request, pk):
    from ..models import PurchaseOrder
    org = get_request_organization(request)
    qs = PurchaseOrder.objects.select_related('client_org', 'organization')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    return get_object_or_404(qs, pk=pk)


def _audit_distributor_order(request, po, description, order):
    AuditLog.log(
        user=request.user, action='update', organization=po.organization,
        object_type='psa.PurchaseOrder', object_id=po.pk, object_repr=po.po_number,
        description=description, ip_address=_client_ip(request), path=request.path,
        extra_data={'event': 'distributor_order', 'distributor_order': order.pk if order else None,
                    'connection': order.connection_name if order else ''},
    )


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_send_po')
@require_http_methods(['POST'])
def po_distributor_submit(request, pk):
    from ..distributor_orders import OrderError, available_connections, submit_po
    po = _po_for_request(request, pk)
    conn_id = (request.POST.get('connection') or '').strip()
    conn = available_connections(po).filter(pk=conn_id).first() if conn_id.isdigit() else None
    if conn is None:
        messages.error(request, 'Choose an active distributor connection.')
        return redirect('psa:po_detail', pk=po.pk)
    if request.POST.get('confirm') != 'yes':
        messages.error(request, 'Confirm that the order should be placed with the distributor.')
        return redirect('psa:po_detail', pk=po.pk)
    try:
        order = submit_po(po, conn, request.user)
    except OrderError as exc:
        messages.error(request, str(exc))
        return redirect('psa:po_detail', pk=po.pk)
    if order.state == 'failed':
        _audit_distributor_order(request, po, f'Distributor order for {po.po_number} to {conn.name} failed', order)
        messages.error(request, f'{conn.name} did not accept the order: {order.error}')
    else:
        _audit_distributor_order(
            request, po, f'Submitted {po.po_number} to {conn.name} (order {order.external_order_id})', order)
        messages.success(request, f'Submitted to {conn.name}: order {order.external_order_id}'
                                  + (f' ({order.distributor_status})' if order.distributor_status else '') + '.')
    return redirect('psa:po_detail', pk=po.pk)


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_send_po')
@require_http_methods(['POST'])
def po_distributor_refresh(request, pk, order_id):
    from ..distributor_orders import refresh_order
    po = _po_for_request(request, pk)
    order = get_object_or_404(po.distributor_orders.select_related('connection'), pk=order_id)
    ok, msg = refresh_order(order)
    (messages.success if ok else messages.error)(request, f'{order.connection_name}: {msg}')
    return redirect('psa:po_detail', pk=po.pk)


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_send_po')
@require_http_methods(['POST'])
def po_distributor_cancel(request, pk, order_id):
    """Stop tracking a submission here (e.g. cancelled by phone). It does not
    cancel anything at the distributor, and says so."""
    po = _po_for_request(request, pk)
    order = get_object_or_404(po.distributor_orders, pk=order_id, state='submitted')
    order.state = 'cancelled'
    order.save(update_fields=['state'])
    _audit_distributor_order(request, po, f'Marked distributor order {order.external_order_id or order.pk} for '
                                          f'{po.po_number} as cancelled in Clientst0r', order)
    messages.info(request, 'Marked as cancelled here. This does not cancel the order at the distributor.')
    return redirect('psa:po_detail', pk=po.pk)


# ---------------------------------------------------------------------------
# Procurement (Phase 4.2) — Receiving + back-orders + serial-number capture
# ---------------------------------------------------------------------------

def _recompute_po_status(po):
    """Set PO status to draft / partial / received based on line aggregates."""
    if po.status in ('cancelled', 'void', 'draft'):
        return
    total_qty = sum((l.quantity or 0) for l in po.line_items.all())
    received_qty = sum((l.received_quantity or 0) for l in po.line_items.all())
    if total_qty == 0:
        return
    if received_qty == 0:
        # Don't downgrade from sent/acknowledged
        return
    if received_qty < total_qty:
        po.status = 'partial'
    else:
        po.status = 'received'
        # Close any open back-orders
        po.back_orders.filter(status='open').update(
            status='filled', closed_at=timezone.now(),
        )
    po.save(update_fields=['status'])


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
@require_http_methods(['GET', 'POST'])
def po_receive(request, pk):
    """
    GET: render receiving form for an open PO (one row per line item with
    a 'qty received' input, optional serial-numbers comma-separated
    textarea, carrier + tracking inputs).
    POST: create POReceipt + POReceiptLine rows, roll up
    PurchaseOrderLineItem.received_quantity, recompute PO status,
    create POBackOrder rows for shorted lines, optionally create
    assets.Asset rows from captured serial numbers, audit-log.
    """
    from ..models import (
        PurchaseOrder,
    )
    org = get_request_organization(request)
    qs = PurchaseOrder.objects.select_related('client_org', 'organization')
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    po = get_object_or_404(qs, pk=pk)

    # Recording a delivery changes the order (quantities, status, back-orders)
    # and creates assets, so it needs the right to edit purchase orders.
    if request.method == 'POST':
        from accounts.permission_utils import user_has_perm
        if not user_has_perm(request.user, 'procurement_create_po'):
            raise PermissionDenied

    # Nothing arrives against an order that was never sent or has been closed
    # out; the PO page only offers Receive Items for sent / acknowledged /
    # partial orders, and the URL now holds to the same rule.
    if po.status in ('draft', 'cancelled', 'void'):
        messages.error(request, f'{po.po_number} is {po.get_status_display().lower()}; items cannot be received against it.')
        return redirect('psa:po_detail', pk=po.pk)

    if request.method == 'POST':
        from ..receiving import ReceivingError, parse_receipt, record_receipt

        plan = parse_receipt(po, request.POST)
        if plan.errors:
            for err in plan.errors:
                messages.error(request, err)
            return redirect('psa:po_receive', pk=po.pk)
        try:
            receipt, summary = record_receipt(
                po, plan, request.user,
                carrier=(request.POST.get('carrier') or '').strip()[:80],
                tracking=(request.POST.get('tracking_number') or '').strip()[:120],
                notes=(request.POST.get('notes') or '').strip(),
                drop_ship_confirmed=(request.POST.get('is_drop_ship_confirmed') == 'on'),
            )
        except ReceivingError as exc:
            messages.error(request, f'Nothing was recorded: {exc}')
            return redirect('psa:po_receive', pk=po.pk)
        _recompute_po_status(po)
        AuditLog.log(
            user=request.user, action='update',
            organization=po.organization,
            object_type='psa.PurchaseOrder', object_id=po.pk, object_repr=po.po_number,
            description=(f'Received against {po.po_number} (receipt #{receipt.pk}): {summary["lines"]} line(s), '
                         f'{summary["stock_units"]} unit(s) into stock, {summary["assets"]} asset(s)'),
            ip_address=_client_ip(request), path=request.path,
        )
        for note in plan.notices:
            messages.warning(request, note)
        messages.success(request, f'Receipt #{receipt.pk} recorded: {summary["stock_units"]} unit(s) into stock, '
                                  f'{summary["assets"]} asset(s).')
        return redirect('psa:po_detail', pk=po.pk)

    return render(request, 'psa/po_receive_form.html', {
        'po': po,
        'line_items': po.line_items.all(),
        'prior_receipts': po.receipts.all().select_related('received_by').prefetch_related('lines__po_line'),
    })


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
def back_order_list(request):
    from ..models import POBackOrder
    org = get_request_organization(request)
    status = (request.GET.get('status') or 'open').strip()
    qs = POBackOrder.objects.select_related('po', 'po_line', 'po__client_org', 'po__organization')
    if org is not None:
        qs = qs.filter(po__organization=org)
    elif not is_cross_tenant_user(request):  # Global View: every-customer reach only
        qs = qs.none()
    if status != 'all':
        qs = qs.filter(status=status)
    from accounts.permission_utils import user_has_perm
    return render(request, 'psa/back_order_list.html', {
        'back_orders': qs.order_by('-created_at')[:300],
        'status_filter': status,
        'can_cancel': user_has_perm(request.user, 'procurement_create_po'),
    })


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_create_po')
@require_http_methods(['POST'])
def back_order_cancel(request, pk):
    from ..models import POBackOrder
    org = get_request_organization(request)
    qs = POBackOrder.objects.select_related('po')
    if org is not None:
        qs = qs.filter(po__organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    bo = get_object_or_404(qs, pk=pk)
    if bo.status == 'open':
        bo.status = 'cancelled'
        bo.closed_at = timezone.now()
        bo.save(update_fields=['status', 'closed_at'])
        try:
            AuditLog.log(
                user=request.user, action='update',
                organization=bo.po.organization,
                object_type='psa.POBackOrder', object_id=bo.pk,
                object_repr=str(bo),
                description=f'Cancelled back-order on {bo.po.po_number}',
                ip_address=_client_ip(request), path=request.path,
            )
        except Exception:
            pass
        messages.success(request, 'Back-order cancelled.')
    else:
        messages.info(request, 'Back-order is not open; nothing changed.')
    return redirect('psa:back_order_list')


# ---------------------------------------------------------------------------
# Phase 4.3 — Vendor CRUD (procurement metadata on assets.Vendor)
# ---------------------------------------------------------------------------

@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
def vendor_list(request):
    """List all procurement vendors with key metadata + open POs counts."""
    from assets.models import Vendor
    from datetime import timedelta as _td
    from django.db.models import Count, Sum, Q
    from accounts.permission_utils import user_has_perm

    cutoff = timezone.now() - _td(days=30)
    open_statuses = ['draft', 'sent', 'acknowledged', 'partial']
    vendors = Vendor.objects.annotate(
        open_pos_count=Count(
            'purchase_orders',
            filter=Q(purchase_orders__status__in=open_statuses),
        ),
        spend_30d=Sum(
            'purchase_orders__total',
            filter=Q(purchase_orders__created_at__gte=cutoff),
        ),
    ).order_by('name')

    show_inactive = (request.GET.get('show_inactive') or '0') == '1'
    if not show_inactive:
        vendors = vendors.filter(is_active=True)

    return render(request, 'psa/vendor_list.html', {
        'vendors': vendors,
        'show_inactive': show_inactive,
        'can_edit': user_has_perm(request.user, 'procurement_create_po'),
    })


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_view')
def vendor_detail(request, pk):
    """Vendor detail: metadata header, open POs, recent POs, 90d spend."""
    from assets.models import Vendor
    from ..models import PurchaseOrder
    from datetime import timedelta as _td
    from decimal import Decimal as _Dec
    from django.db.models import Sum
    from accounts.permission_utils import user_has_perm

    vendor = get_object_or_404(Vendor, pk=pk)

    pos = PurchaseOrder.objects.filter(vendor=vendor)
    open_statuses = ['draft', 'sent', 'acknowledged', 'partial']
    closed_statuses = ['received', 'cancelled', 'void']

    open_pos = pos.filter(status__in=open_statuses).select_related(
        'client_org', 'organization').order_by('-created_at')
    recent_pos = pos.filter(status__in=closed_statuses).select_related(
        'client_org', 'organization').order_by('-created_at')[:10]

    cutoff = timezone.now() - _td(days=90)
    spend_90d = pos.filter(created_at__gte=cutoff).aggregate(
        total=Sum('total'))['total'] or _Dec('0')

    return render(request, 'psa/vendor_detail.html', {
        'vendor': vendor,
        'open_pos': open_pos,
        'recent_pos': recent_pos,
        'spend_90d': spend_90d,
        'can_edit': user_has_perm(request.user, 'procurement_create_po'),
    })


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_create_po')
@require_http_methods(['GET', 'POST'])
def vendor_form(request, pk=None):
    """Create or edit a procurement vendor."""
    from assets.models import Vendor
    from django.utils.text import slugify

    vendor = get_object_or_404(Vendor, pk=pk) if pk else None

    if request.method == 'POST':
        name = (request.POST.get('name') or '').strip()
        if not name:
            messages.error(request, 'Vendor name is required.')
            return render(request, 'psa/vendor_form.html', {
                'vendor': vendor,
                'payment_terms_choices': Vendor.PAYMENT_TERMS_CHOICES,
                'contact_method_choices': Vendor.CONTACT_METHOD_CHOICES,
            })

        if vendor is None:
            base = slugify(name) or 'vendor'
            slug = base
            i = 2
            while Vendor.objects.filter(slug=slug).exists():
                slug = f'{base}-{i}'
                i += 1
            vendor = Vendor(name=name, slug=slug)
        else:
            vendor.name = name[:200]

        # Basic fields
        vendor.website = (request.POST.get('website') or '').strip()[:200]
        vendor.support_url = (request.POST.get('support_url') or '').strip()[:200]
        vendor.support_phone = (request.POST.get('support_phone') or '').strip()[:50]
        vendor.description = (request.POST.get('description') or '').strip()
        vendor.is_active = (request.POST.get('is_active') == 'on')

        # Procurement metadata
        try:
            lt = int(request.POST.get('default_lead_time_days') or 7)
            vendor.default_lead_time_days = max(0, min(lt, 365))
        except (TypeError, ValueError):
            vendor.default_lead_time_days = 7
        valid_terms = {c[0] for c in Vendor.PAYMENT_TERMS_CHOICES}
        terms = (request.POST.get('payment_terms') or '').strip()
        vendor.payment_terms = terms if terms in valid_terms else ''
        valid_methods = {c[0] for c in Vendor.CONTACT_METHOD_CHOICES}
        method = (request.POST.get('preferred_contact_method') or '').strip()
        vendor.preferred_contact_method = method if method in valid_methods else ''
        vendor.contact_email = (request.POST.get('contact_email') or '').strip()[:254]
        vendor.contact_phone = (request.POST.get('contact_phone') or '').strip()[:40]
        vendor.billing_address = (request.POST.get('billing_address') or '').strip()
        vendor.account_number = (request.POST.get('account_number') or '').strip()[:80]
        vendor.notes = (request.POST.get('notes') or '').strip()
        vendor.distributor_provider = (request.POST.get('distributor_provider') or '').strip()[:40]

        vendor.save()

        AuditLog.log(
            user=request.user, action='update' if pk else 'create',
            organization=None,
            object_type='assets.Vendor', object_id=vendor.pk,
            object_repr=vendor.name,
            description=f'{"Updated" if pk else "Created"} vendor {vendor.name}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Saved vendor "{vendor.name}".')
        return redirect('psa:vendor_detail', pk=vendor.pk)

    return render(request, 'psa/vendor_form.html', {
        'vendor': vendor,
        'payment_terms_choices': Vendor.PAYMENT_TERMS_CHOICES,
        'contact_method_choices': Vendor.CONTACT_METHOD_CHOICES,
    })


# ---------------------------------------------------------------------------
# Phase 4.4 — One-click PO from accepted quote
# ---------------------------------------------------------------------------


@login_required
@require_psa_enabled
@_msp_staff_only
@require_perm('procurement_create_po')
def quote_to_po(request, pk):
    """
    POST: create a draft PurchaseOrder from an accepted Quote.
    Copies line items, sets status='draft', links via po.source_quote
    (and an audit-crumb in po.notes back to the source quote).

    Optional vendor preselection via POST/GET ``vendor_id`` / ``vendor``.
    """
    from ..models import Quote, PurchaseOrder, PurchaseOrderLineItem

    qs = Quote.objects.select_related('client_org', 'organization')
    qs = _quote_scope(request, qs)
    quote = get_object_or_404(qs, pk=pk)

    if quote.status != 'accepted':
        messages.error(request, 'Only accepted quotes can be converted to a PO.')
        return redirect('psa:quote_detail', pk=quote.pk)

    if request.method != 'POST':
        # Optional GET-style preview / confirm; redirect for safety.
        return redirect('psa:quote_detail', pk=quote.pk)

    # Optional vendor pre-fill
    vendor = None
    vendor_id = request.POST.get('vendor_id') or request.GET.get('vendor') or ''
    if vendor_id:
        try:
            from assets.models import Vendor
            vendor = Vendor.objects.filter(pk=int(vendor_id)).first()
        except (ValueError, TypeError):
            vendor = None

    po = PurchaseOrder(
        organization=quote.organization,
        client_org=quote.client_org,
        source_quote=quote,
        title=f'PO from quote {quote.quote_number}'[:200],
        status='draft',
        vendor=vendor,
        vendor_name=(vendor.name if vendor else '')[:200] or 'Vendor TBD',
        vendor_email=(getattr(vendor, 'contact_email', '') or '')[:254],
        vendor_phone=(getattr(vendor, 'contact_phone', '') or '')[:40],
        vendor_address=getattr(vendor, 'billing_address', '') or '',
        currency=getattr(quote, 'currency', 'USD') or 'USD',
        tax_rate=getattr(quote, 'tax_rate', 0) or 0,
        notes=f'Auto-created from accepted quote {quote.quote_number}.',
        created_by=request.user,
    )
    if vendor and getattr(vendor, 'default_lead_time_days', 0):
        from datetime import timedelta, date as _date
        po.expected_delivery_date = _date.today() + timedelta(days=vendor.default_lead_time_days)
    po.save()  # PO number auto-assigned via save() override

    # Copy line items — QuoteLineItem has description / quantity /
    # unit_price / sort_order (no sku / distributor on quote lines).
    for i, ql in enumerate(quote.line_items.all()):
        PurchaseOrderLineItem.objects.create(
            po=po,
            description=ql.description or '',
            sku=getattr(ql, 'sku', '') or '',
            distributor_provider=getattr(ql, 'distributor_provider', '') or '',
            quantity=ql.quantity or 0,
            unit_price=ql.unit_price or 0,
            sort_order=i,
        )

    po.recompute_totals()
    po.save(update_fields=['subtotal', 'tax_amount', 'total', 'updated_at'])

    # Audit-log the conversion
    try:
        AuditLog.log(
            user=request.user, action='create',
            organization=po.organization,
            object_type='psa.PurchaseOrder',
            object_id=po.pk,
            object_repr=po.po_number,
            description=f'Created PO {po.po_number} from quote {quote.quote_number}',
            ip_address=_client_ip(request), path=request.path,
        )
    except Exception:
        pass

    messages.success(
        request,
        f'PO {po.po_number} drafted from quote {quote.quote_number}. '
        f'Pick a vendor and review before sending.',
    )
    return redirect('psa:po_edit', pk=po.pk)


# ---------------------------------------------------------------------------
# Phase 6.1 — Change requests with CAB approval workflow
# ---------------------------------------------------------------------------


def _itil_rows(request, qs, perm):
    """117.4: change requests, problems and releases a user may see: the
    customers where one grant holds `perm` (accounts.permission_utils.
    filter_by_org_perm, with own / assigned records for a limited grant),
    the rule their detail pages check (_require_org_perm). Before, every MSP
    staff member - client-scoped technicians included - listed every
    customer's rows, and customer users every row of their memberships
    without the permission there."""
    from accounts.permission_utils import filter_by_org_perm
    return filter_by_org_perm(qs, request.user, perm)


def _itil_org_choices(request, perm):
    """Customers a new problem / release may be filed against: those where
    the user holds `perm` for every record (accounts.permission_utils.
    orgs_with_perm; every customer only with every-customer reach, 117.4)."""
    from core.models import Organization
    from accounts.permission_utils import orgs_with_perm
    allowed = orgs_with_perm(request.user, perm)
    qs = Organization.objects.all().order_by('name')
    return qs if allowed is None else qs.filter(id__in=allowed)


def _scoped_change_request_qs(request):
    """Tenant-scoped ChangeRequest queryset following the same staff/org
    pattern as `_scoped_ticket_qs`."""
    from ..models import ChangeRequest
    qs = ChangeRequest.objects.select_related(
        'organization', 'ticket', 'ticket__ticket_type', 'ticket__status',
        'submitted_by', 'decided_by',
    )
    return _itil_rows(request, qs, 'change_view')


def _get_change_for_ticket(request, ticket_number):
    """Resolve a ChangeRequest by ticket number with tenant scoping. Auto-
    creates the CR if the ticket is type='change' but no CR exists yet
    (covers tickets created before the signal was wired up)."""
    from ..models import ChangeRequest
    qs = _scoped_ticket_qs(request).filter(ticket_number=ticket_number)
    ticket = get_object_or_404(qs)
    if not ticket.ticket_type or ticket.ticket_type.slug != 'change':
        raise Http404('Ticket is not a change request')
    cr, _ = ChangeRequest.objects.get_or_create(
        ticket=ticket,
        defaults={'organization': ticket.organization},
    )
    return ticket, cr


@login_required
@require_psa_enabled
def change_request_list(request):
    """Staff queue of change requests, filterable by risk + status."""
    from accounts.permission_utils import user_has_perm
    if not user_has_perm(request.user, 'change_view'):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("You don't have the 'change_view' permission.")
    from ..models import ChangeRequest
    qs = _scoped_change_request_qs(request)
    risk = request.GET.get('risk') or ''
    status = request.GET.get('status') or ''
    if risk in {'low', 'medium', 'high', 'emergency'}:
        qs = qs.filter(risk=risk)
    valid_status = {s for s, _ in ChangeRequest.IMPLEMENTATION_STATUS}
    if status in valid_status:
        qs = qs.filter(implementation_status=status)
    return render(request, 'psa/change_request_list.html', {
        'change_requests': qs.order_by('-created_at')[:200],
        'risk_filter': risk,
        'status_filter': status,
    })


@login_required
@require_psa_enabled
def change_request_detail(request, ticket_number):
    """View a CR — plans, schedule, votes, gate state."""
    from accounts.permission_utils import user_has_perm
    if not user_has_perm(request.user, 'change_view'):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("You don't have the 'change_view' permission.")
    ticket, cr = _get_change_for_ticket(request, ticket_number)
    _require_org_perm(request, cr.organization_id, 'change_view')
    user_is_required_approver = cr.required_approvers.filter(pk=request.user.pk).exists()
    user_vote = cr.cab_votes.filter(user=request.user).first()
    single_approval = not cr.required_approvers.exists()
    user_is_submitter = (
        cr.submitted_by_id is not None
        and cr.submitted_by_id == request.user.pk
        and not request.user.is_superuser
    )
    return render(request, 'psa/change_request_detail.html', {
        'ticket': ticket,
        'cr': cr,
        'votes': cr.cab_votes.select_related('user').all(),
        'required_approvers': cr.required_approvers.all(),
        'user_is_required_approver': user_is_required_approver,
        'user_vote': user_vote,
        'can_create': user_has_perm(request.user, 'change_create'),
        'single_approval': single_approval,
        'user_is_submitter': user_is_submitter,
        # With required approvers only they vote; with none (single
        # approval) anyone holding change_approve_cab can.
        'can_vote': (
            user_has_perm(request.user, 'change_approve_cab')
            and (user_is_required_approver or single_approval)
        ),
        'can_implement': user_has_perm(request.user, 'change_implement') and cr.can_implement(),
        'can_edit': (
            user_has_perm(request.user, 'change_create')
            and cr.implementation_status in {'draft', 'rejected'}
        ),
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def change_request_form(request, ticket_number):
    """Edit plans / risk / schedule / required approvers."""
    from accounts.permission_utils import user_has_perm, require_perm  # noqa: F401
    if not user_has_perm(request.user, 'change_create'):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("You don't have the 'change_create' permission.")
    ticket, cr = _get_change_for_ticket(request, ticket_number)
    _require_org_perm(request, cr.organization_id, 'change_create')
    if cr.implementation_status not in {'draft', 'rejected'}:
        messages.error(request, f'Cannot edit — change is {cr.get_implementation_status_display()}.')
        return redirect('psa:change_request_detail', ticket_number=ticket_number)

    if request.method == 'POST':
        cr.risk = request.POST.get('risk') or cr.risk
        cr.implementation_plan = (request.POST.get('implementation_plan') or '').strip()
        cr.rollback_plan = (request.POST.get('rollback_plan') or '').strip()
        cr.impact_assessment = (request.POST.get('impact_assessment') or '').strip()
        backout = (request.POST.get('backout_window_minutes') or '').strip()
        cr.backout_window_minutes = int(backout) if backout.isdigit() else None
        for fname in ('scheduled_start', 'scheduled_end'):
            val = (request.POST.get(fname) or '').strip()
            if val:
                from django.utils.dateparse import parse_datetime
                parsed = parse_datetime(val)
                setattr(cr, fname, parsed)
            else:
                setattr(cr, fname, None)
        cr.save()
        # Required approvers (m2m)
        approver_ids = request.POST.getlist('required_approvers')
        if approver_ids is not None:
            from django.contrib.auth.models import User as _User
            ids = [int(x) for x in approver_ids if x.isdigit()]
            users = list(_User.objects.filter(id__in=ids))
            cr.required_approvers.set(users)
        AuditLog.log(
            user=request.user, action='update',
            organization=cr.organization,
            object_type='psa.ChangeRequest', object_id=cr.pk,
            object_repr=str(cr),
            description=f'Edited change request for {ticket.ticket_number}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, 'Change request saved.')
        return redirect('psa:change_request_detail', ticket_number=ticket_number)

    from django.contrib.auth.models import User as _User
    candidate_users = _User.objects.filter(is_active=True).order_by('username')[:500]
    return render(request, 'psa/change_request_form.html', {
        'ticket': ticket,
        'cr': cr,
        'candidate_users': candidate_users,
        'selected_approver_ids': set(cr.required_approvers.values_list('id', flat=True)),
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def change_request_submit(request, ticket_number):
    """Submit a draft change for CAB review."""
    from accounts.permission_utils import user_has_perm
    if not user_has_perm(request.user, 'change_create'):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("You don't have the 'change_create' permission.")
    ticket, cr = _get_change_for_ticket(request, ticket_number)
    _require_org_perm(request, cr.organization_id, 'change_create')
    if cr.implementation_status not in {'draft', 'rejected'}:
        messages.error(request, f'Cannot submit — change is {cr.get_implementation_status_display()}.')
        return redirect('psa:change_request_detail', ticket_number=ticket_number)
    # Require plans
    if not cr.implementation_plan.strip():
        messages.error(request, 'Implementation plan is required before submitting.')
        return redirect('psa:change_request_detail', ticket_number=ticket_number)
    if cr.risk in {'high', 'emergency'} and not cr.rollback_plan.strip():
        messages.error(request, 'Rollback plan is required for high or emergency risk changes.')
        return redirect('psa:change_request_detail', ticket_number=ticket_number)
    cr.implementation_status = 'pending_cab'
    cr.submitted_at = timezone.now()
    cr.submitted_by = request.user
    cr.save(update_fields=['implementation_status', 'submitted_at', 'submitted_by', 'updated_at'])
    AuditLog.log(
        user=request.user, action='update',
        organization=cr.organization,
        object_type='psa.ChangeRequest', object_id=cr.pk,
        object_repr=str(cr),
        description=f'Submitted change request for {ticket.ticket_number} to CAB',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, 'Submitted to CAB.')
    return redirect('psa:change_request_detail', ticket_number=ticket_number)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def change_request_vote(request, ticket_number):
    """A CAB member casts (or updates) their vote on a change request."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    from ..models import CABVote
    if not user_has_perm(request.user, 'change_approve_cab'):
        raise PermissionDenied("You don't have the 'change_approve_cab' permission.")
    ticket, cr = _get_change_for_ticket(request, ticket_number)
    _require_org_perm(request, cr.organization_id, 'change_approve_cab')
    single_approval = not cr.required_approvers.exists()
    if not single_approval and not cr.required_approvers.filter(pk=request.user.pk).exists():
        raise PermissionDenied('You are not a required approver for this change.')
    if cr.implementation_status not in {'pending_cab', 'approved', 'rejected'}:
        messages.error(
            request,
            f'Cannot vote — change is {cr.get_implementation_status_display()}.',
        )
        return redirect('psa:change_request_detail', ticket_number=ticket_number)
    decision = (request.POST.get('decision') or '').strip()
    note = (request.POST.get('note') or '').strip()
    if decision not in {'approved', 'rejected', 'abstained'}:
        messages.error(request, 'Pick Approve, Reject, or Abstain.')
        return redirect('psa:change_request_detail', ticket_number=ticket_number)
    if (single_approval and decision == 'approved'
            and cr.submitted_by_id == request.user.pk
            and not request.user.is_superuser):
        # Single approval is a second person's sign-off, same rule as
        # PSAApproval: the submitter can't approve their own change.
        messages.error(request, 'You submitted this change, so someone else has to approve it.')
        return redirect('psa:change_request_detail', ticket_number=ticket_number)
    vote, _ = CABVote.objects.update_or_create(
        change_request=cr, user=request.user,
        defaults={'decision': decision, 'note': note},
    )
    # Recompute aggregate state
    if cr.has_cab_rejection:
        cr.implementation_status = 'rejected'
        cr.decided_at = timezone.now()
        cr.decided_by = request.user
        cr.save(update_fields=['implementation_status', 'decided_at', 'decided_by', 'updated_at'])
    elif cr.is_cab_satisfied:
        cr.implementation_status = 'approved'
        cr.decided_at = timezone.now()
        cr.decided_by = request.user
        cr.save(update_fields=['implementation_status', 'decided_at', 'decided_by', 'updated_at'])
    AuditLog.log(
        user=request.user, action='update',
        organization=cr.organization,
        object_type='psa.ChangeRequest', object_id=cr.pk,
        object_repr=str(cr),
        description=f'CAB vote {decision} on change for {ticket.ticket_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Vote recorded: {decision}.')
    return redirect('psa:change_request_detail', ticket_number=ticket_number)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def change_request_implement(request, ticket_number):
    """Begin implementation of an approved change."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'change_implement'):
        raise PermissionDenied("You don't have the 'change_implement' permission.")
    ticket, cr = _get_change_for_ticket(request, ticket_number)
    _require_org_perm(request, cr.organization_id, 'change_implement')
    if not cr.can_implement():
        messages.error(request, 'Change is not yet approved by all CAB members.')
        return redirect('psa:change_request_detail', ticket_number=ticket_number)
    cr.implementation_status = 'implementing'
    cr.actual_start = timezone.now()
    cr.save(update_fields=['implementation_status', 'actual_start', 'updated_at'])
    # Best-effort flip ticket status to In Progress (not all installs have an
    # 'Implementing' status; the CR's own status is the canonical state).
    in_progress_status = (
        TicketStatus.objects.filter(slug='in-progress').first()
        or TicketStatus.objects.filter(is_terminal=False).order_by('sort_order').first()
    )
    if in_progress_status and ticket.status_id != in_progress_status.pk:
        ticket.status = in_progress_status
        ticket.updated_by = request.user
        ticket.save(update_fields=['status', 'updated_by', 'updated_at'])
    AuditLog.log(
        user=request.user, action='update',
        organization=cr.organization,
        object_type='psa.ChangeRequest', object_id=cr.pk,
        object_repr=str(cr),
        description=f'Started implementing change for {ticket.ticket_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, 'Change is now implementing.')
    return redirect('psa:change_request_detail', ticket_number=ticket_number)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def change_request_verify(request, ticket_number):
    """Mark change as verified (successful) and close the ticket."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'change_implement'):
        raise PermissionDenied("You don't have the 'change_implement' permission.")
    ticket, cr = _get_change_for_ticket(request, ticket_number)
    _require_org_perm(request, cr.organization_id, 'change_implement')
    if cr.implementation_status != 'implementing':
        messages.error(request, 'Change must be in Implementing state to verify.')
        return redirect('psa:change_request_detail', ticket_number=ticket_number)
    summary = (request.POST.get('outcome_summary') or '').strip()
    closed_status = (
        TicketStatus.objects.filter(slug='closed').first()
        or TicketStatus.objects.filter(is_terminal=True).order_by('sort_order').first()
    )
    # Verifying closes the ticket, so the same closeout rules apply as for
    # the Close button. The outcome becomes the resolution unless the
    # ticket already carries one. Nothing changes when a rule fails.
    resolution = (ticket.resolution_summary or '').strip() or summary
    category = ticket.closure_category or 'fixed'
    if closed_status:
        errors = _closeout_errors(ticket, closed_status, resolution, category)
        if errors:
            for msg in errors:
                messages.error(request, msg)
            return redirect('psa:change_request_detail', ticket_number=ticket_number)
    now = timezone.now()
    cr.outcome_summary = summary
    cr.implementation_status = 'verified'
    cr.actual_end = now
    cr.save(update_fields=['outcome_summary', 'implementation_status', 'actual_end', 'updated_at'])
    if closed_status:
        ticket.status = closed_status
        ticket.closed_at = now
        ticket.resolved_at = ticket.resolved_at or now
        ticket.resolution_summary = resolution
        ticket.closure_category = category
        ticket.updated_by = request.user
        ticket.save(update_fields=['status', 'closed_at', 'resolved_at', 'resolution_summary',
                                   'closure_category', 'updated_by', 'updated_at'])
        TicketComment.objects.create(
            ticket=ticket, author=request.user,
            body=(f'Closed ({dict(Ticket.CLOSURE_CATEGORIES).get(category, category)}) '
                  f'after the change was verified. Resolution: {resolution}'),
            is_internal=False, is_system=True,
        )
    AuditLog.log(
        user=request.user, action='update',
        organization=cr.organization,
        object_type='psa.ChangeRequest', object_id=cr.pk,
        object_repr=str(cr),
        description=f'Verified change for {ticket.ticket_number}: {summary[:120]}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, 'Change verified and ticket closed.')
    return redirect('psa:change_request_detail', ticket_number=ticket_number)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def change_request_fail(request, ticket_number):
    """Mark change as failed/rolled back."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'change_implement'):
        raise PermissionDenied("You don't have the 'change_implement' permission.")
    ticket, cr = _get_change_for_ticket(request, ticket_number)
    _require_org_perm(request, cr.organization_id, 'change_implement')
    if cr.implementation_status != 'implementing':
        messages.error(request, 'Change must be in Implementing state to fail.')
        return redirect('psa:change_request_detail', ticket_number=ticket_number)
    summary = (request.POST.get('outcome_summary') or '').strip()
    cr.outcome_summary = summary
    cr.implementation_status = 'failed'
    cr.actual_end = timezone.now()
    cr.save(update_fields=['outcome_summary', 'implementation_status', 'actual_end', 'updated_at'])
    AuditLog.log(
        user=request.user, action='update',
        organization=cr.organization,
        object_type='psa.ChangeRequest', object_id=cr.pk,
        object_repr=str(cr),
        description=f'Failed change for {ticket.ticket_number}: {summary[:120]}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.warning(request, 'Change marked as failed / rolled back.')
    return redirect('psa:change_request_detail', ticket_number=ticket_number)


# ---------------------------------------------------------------------------
# Phase 6.2 — Problem records + root-cause analysis
# ---------------------------------------------------------------------------


def _scoped_problem_qs(request):
    """Tenant-scoped Problem queryset following the same staff/org pattern
    as `_scoped_change_request_qs`."""
    from ..models import Problem
    qs = Problem.objects.select_related(
        'organization', 'assigned_to', 'investigated_by', 'created_by',
        'duplicate_of', 'fix_change_request',
    )
    return _itil_rows(request, qs, 'problem_view')


def _problem_org_choices(request):
    """Orgs the requester is allowed to file a Problem against."""
    return _itil_org_choices(request, 'problem_create')


@login_required
@require_psa_enabled
def problem_list(request):
    """Filterable Problem queue. Open problems first, then by priority desc,
    then created_at desc."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'problem_view'):
        raise PermissionDenied("You don't have the 'problem_view' permission.")
    from ..models import Problem

    qs = _scoped_problem_qs(request)

    status = (request.GET.get('status') or '').strip()
    priority = (request.GET.get('priority') or '').strip()
    assigned = (request.GET.get('assigned') or '').strip()

    valid_statuses = {s for s, _ in Problem.STATUS_CHOICES}
    valid_priorities = {p for p, _ in Problem.PRIORITY_CHOICES}
    if status in valid_statuses:
        qs = qs.filter(status=status)
    if priority in valid_priorities:
        qs = qs.filter(priority=priority)
    if assigned == 'me':
        qs = qs.filter(assigned_to=request.user)
    elif assigned == 'unassigned':
        qs = qs.filter(assigned_to__isnull=True)
    elif assigned.isdigit():
        qs = qs.filter(assigned_to_id=int(assigned))

    # Default sort: open (investigating, known_error) first, then by priority,
    # then created_at desc. Use Case for the open ranking.
    from django.db.models import Case, When, IntegerField, Value
    qs = qs.annotate(
        is_open_rank=Case(
            When(status='investigating', then=Value(0)),
            When(status='known_error', then=Value(1)),
            When(status='resolved', then=Value(2)),
            When(status='closed', then=Value(3)),
            When(status='duplicate', then=Value(4)),
            default=Value(5),
            output_field=IntegerField(),
        ),
        priority_rank=Case(
            When(priority='critical', then=Value(0)),
            When(priority='high', then=Value(1)),
            When(priority='medium', then=Value(2)),
            When(priority='low', then=Value(3)),
            default=Value(4),
            output_field=IntegerField(),
        ),
    ).order_by('is_open_rank', 'priority_rank', '-created_at')

    return render(request, 'psa/problem_list.html', {
        'problems': qs[:300],
        'status_filter': status,
        'priority_filter': priority,
        'assigned_filter': assigned,
        'status_choices': Problem.STATUS_CHOICES,
        'priority_choices': Problem.PRIORITY_CHOICES,
        'can_create': user_has_perm(request.user, 'problem_create'),
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def problem_form(request, pk=None):
    """Create or edit a Problem. Editing allows changing status (gated via
    `can_advance_to`)."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    from django.contrib.auth.models import User as _User
    from ..models import Problem, ChangeRequest

    if not user_has_perm(request.user, 'problem_create'):
        raise PermissionDenied("You don't have the 'problem_create' permission.")

    is_edit = pk is not None
    problem = None
    if is_edit:
        problem = get_object_or_404(_scoped_problem_qs(request), pk=pk)
        _require_org_perm(request, problem.organization_id, 'problem_create')

    if request.method == 'POST':
        title = (request.POST.get('title') or '').strip()
        description = (request.POST.get('description') or '').strip()
        priority = (request.POST.get('priority') or 'medium').strip()
        symptoms = (request.POST.get('symptoms') or '').strip()
        root_cause = (request.POST.get('root_cause') or '').strip()
        workaround = (request.POST.get('workaround') or '').strip()
        permanent_fix = (request.POST.get('permanent_fix') or '').strip()
        org_id = (request.POST.get('organization') or '').strip()
        assigned_to_id = (request.POST.get('assigned_to') or '').strip()
        fix_cr_id = (request.POST.get('fix_change_request') or '').strip()
        duplicate_of_id = (request.POST.get('duplicate_of') or '').strip()

        # 5-whys list — accept a textarea with one why per line
        five_whys_raw = (request.POST.get('five_whys') or '').strip()
        five_whys = [line.strip() for line in five_whys_raw.split('\n') if line.strip()] if five_whys_raw else []

        valid_priorities = {p for p, _ in Problem.PRIORITY_CHOICES}
        if priority not in valid_priorities:
            priority = 'medium'

        if not title:
            messages.error(request, 'Title is required.')
            return redirect_to_current_path(request)

        if is_edit:
            problem.title = title
            problem.description = description
            problem.priority = priority
            problem.symptoms = symptoms
            problem.root_cause = root_cause
            problem.workaround = workaround
            problem.permanent_fix = permanent_fix
            problem.five_whys = five_whys

            # Status change is gated through can_advance_to.
            new_status = (request.POST.get('status') or problem.status).strip()
            valid_statuses = {s for s, _ in Problem.STATUS_CHOICES}
            if new_status in valid_statuses and new_status != problem.status:
                # Snapshot RCA fields BEFORE the gate so the saved values
                # (set above) are what feeds the validator.
                if not problem.can_advance_to(new_status):
                    messages.error(
                        request,
                        f'Cannot move to "{new_status}" without the required RCA fields '
                        '(known_error needs root_cause + workaround; '
                        'resolved needs root_cause + permanent_fix).',
                    )
                    return redirect_to_current_path(request)
                problem.status = new_status
                if new_status == 'resolved' and not problem.resolved_at:
                    problem.resolved_at = timezone.now()
                if new_status == 'closed' and not problem.closed_at:
                    problem.closed_at = timezone.now()

            # Assignment (optional) — only if the user has problem_assign.
            if user_has_perm(request.user, 'problem_assign'):
                if assigned_to_id.isdigit():
                    cand = msp_technicians().filter(pk=int(assigned_to_id)).first()
                    if cand is not None:
                        problem.assigned_to = cand
                elif assigned_to_id == '':
                    problem.assigned_to = None

            # Optional fix_change_request linkage.
            if fix_cr_id.isdigit():
                cr = ChangeRequest.objects.filter(
                    pk=int(fix_cr_id), organization=problem.organization
                ).first()
                problem.fix_change_request = cr
            elif fix_cr_id == '':
                problem.fix_change_request = None

            # Optional duplicate_of linkage.
            if duplicate_of_id.isdigit():
                dup = Problem.objects.filter(pk=int(duplicate_of_id)).exclude(pk=problem.pk).first()
                problem.duplicate_of = dup
            elif duplicate_of_id == '':
                problem.duplicate_of = None

            problem.save()
            AuditLog.log(
                user=request.user, action='update',
                organization=problem.organization,
                object_type='psa.Problem', object_id=problem.pk,
                object_repr=str(problem),
                description=f'Edited problem {problem.problem_number}',
                ip_address=_client_ip(request), path=request.path,
            )
            messages.success(request, 'Problem saved.')
            return redirect('psa:problem_detail', pk=problem.pk)

        # CREATE branch
        org_choices = _problem_org_choices(request)
        try:
            org = org_choices.get(pk=int(org_id)) if org_id.isdigit() else None
        except Exception:
            org = None
        if org is None:
            messages.error(request, 'Pick a client / organization for this problem.')
            return redirect_to_current_path(request)

        problem = Problem.objects.create(
            organization=org,
            title=title,
            description=description,
            priority=priority,
            symptoms=symptoms,
            root_cause=root_cause,
            workaround=workaround,
            permanent_fix=permanent_fix,
            five_whys=five_whys,
            created_by=request.user,
        )
        AuditLog.log(
            user=request.user, action='create',
            organization=org,
            object_type='psa.Problem', object_id=problem.pk,
            object_repr=str(problem),
            description=f'Created problem {problem.problem_number}: {title[:120]}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Problem {problem.problem_number} created.')
        return redirect('psa:problem_detail', pk=problem.pk)

    # GET
    org_choices = _problem_org_choices(request)
    candidate_users = _User.objects.filter(is_active=True).order_by('username')[:500]

    fix_cr_choices = []
    if is_edit:
        from ..models import ChangeRequest
        fix_cr_choices = ChangeRequest.objects.filter(
            organization=problem.organization,
        ).select_related('ticket').order_by('-created_at')[:200]

    five_whys_text = '\n'.join(problem.five_whys) if (is_edit and problem.five_whys) else ''

    return render(request, 'psa/problem_form.html', {
        'problem': problem,
        'is_edit': is_edit,
        'org_choices': org_choices,
        'candidate_users': candidate_users,
        'fix_cr_choices': fix_cr_choices,
        'five_whys_text': five_whys_text,
        'can_assign': user_has_perm(request.user, 'problem_assign'),
        'can_resolve': user_has_perm(request.user, 'problem_resolve'),
        # Choices for dropdowns
        'priority_choices': [
            ('critical', 'Critical'), ('high', 'High'),
            ('medium', 'Medium'), ('low', 'Low'),
        ],
        'status_choices': [
            ('investigating', 'Investigating'),
            ('known_error', 'Known Error - Workaround Available'),
            ('resolved', 'Resolved - Permanent Fix Deployed'),
            ('closed', 'Closed'),
            ('duplicate', 'Duplicate of Another Problem'),
        ],
    })


@login_required
@require_psa_enabled
def problem_detail(request, pk):
    """Full Problem view: header, RCA, 5-whys, related tickets, notes timeline."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'problem_view'):
        raise PermissionDenied("You don't have the 'problem_view' permission.")
    problem = get_object_or_404(_scoped_problem_qs(request), pk=pk)
    _require_org_perm(request, problem.organization_id, 'problem_view')
    notes = problem.notes.select_related('user').order_by('-created_at')[:100]
    related_tickets = problem.related_tickets.select_related(
        'organization', 'status', 'priority', 'assigned_to'
    ).order_by('-created_at')

    return render(request, 'psa/problem_detail.html', {
        'problem': problem,
        'notes': notes,
        'related_tickets': related_tickets,
        'can_create': user_has_perm(request.user, 'problem_create'),
        'can_assign': user_has_perm(request.user, 'problem_assign'),
        'can_resolve': user_has_perm(request.user, 'problem_resolve'),
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def problem_link_ticket(request, pk):
    """Link a Ticket to this Problem by ticket_number."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'problem_create'):
        raise PermissionDenied("You don't have the 'problem_create' permission.")
    problem = get_object_or_404(_scoped_problem_qs(request), pk=pk)
    _require_org_perm(request, problem.organization_id, 'problem_create')
    ticket_number = (request.POST.get('ticket_number') or '').strip()
    if not ticket_number:
        messages.error(request, 'Ticket number is required.')
        return redirect('psa:problem_detail', pk=problem.pk)
    ticket_qs = _scoped_ticket_qs(request).filter(ticket_number=ticket_number)
    ticket = ticket_qs.first()
    if not ticket:
        messages.error(request, f'Ticket {ticket_number} not found (or outside your scope).')
        return redirect('psa:problem_detail', pk=problem.pk)
    if problem.related_tickets.filter(pk=ticket.pk).exists():
        messages.info(request, f'{ticket.ticket_number} is already linked.')
        return redirect('psa:problem_detail', pk=problem.pk)
    problem.related_tickets.add(ticket)
    AuditLog.log(
        user=request.user, action='update',
        organization=problem.organization,
        object_type='psa.Problem', object_id=problem.pk,
        object_repr=str(problem),
        description=f'Linked ticket {ticket.ticket_number} to problem {problem.problem_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Linked {ticket.ticket_number}.')
    # If POST came from a ticket page, redirect back there.
    redirect_to = (request.POST.get('redirect_to') or '').strip()
    if redirect_to == 'ticket':
        return redirect('psa:ticket_detail', ticket_number=ticket.ticket_number)
    return redirect('psa:problem_detail', pk=problem.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def problem_unlink_ticket(request, pk, ticket_pk):
    """Remove a ticket from a Problem's related_tickets M2M."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'problem_create'):
        raise PermissionDenied("You don't have the 'problem_create' permission.")
    problem = get_object_or_404(_scoped_problem_qs(request), pk=pk)
    _require_org_perm(request, problem.organization_id, 'problem_create')
    ticket = problem.related_tickets.filter(pk=ticket_pk).first()
    if not ticket:
        messages.info(request, 'That ticket is not linked.')
        return redirect('psa:problem_detail', pk=problem.pk)
    problem.related_tickets.remove(ticket)
    AuditLog.log(
        user=request.user, action='update',
        organization=problem.organization,
        object_type='psa.Problem', object_id=problem.pk,
        object_repr=str(problem),
        description=f'Unlinked ticket {ticket.ticket_number} from problem {problem.problem_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Unlinked {ticket.ticket_number}.')
    return redirect('psa:problem_detail', pk=problem.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def problem_add_note(request, pk):
    """Add an investigation note to a Problem."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    from ..models import ProblemNote
    if not user_has_perm(request.user, 'problem_create'):
        raise PermissionDenied("You don't have the 'problem_create' permission.")
    problem = get_object_or_404(_scoped_problem_qs(request), pk=pk)
    _require_org_perm(request, problem.organization_id, 'problem_create')
    body = (request.POST.get('body') or '').strip()
    is_breakthrough = (request.POST.get('is_breakthrough') or '').lower() in ('on', '1', 'true', 'yes')
    if not body:
        messages.error(request, 'Note body is required.')
        return redirect('psa:problem_detail', pk=problem.pk)
    ProblemNote.objects.create(
        problem=problem, user=request.user, body=body,
        is_breakthrough=is_breakthrough,
    )
    AuditLog.log(
        user=request.user, action='create',
        organization=problem.organization,
        object_type='psa.ProblemNote', object_id=problem.pk,
        object_repr=str(problem),
        description=f'Added investigation note to problem {problem.problem_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, 'Note added.')
    return redirect('psa:problem_detail', pk=problem.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def problem_advance_status(request, pk):
    """Advance a Problem's status. Validates RCA gates via `can_advance_to`."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    from ..models import Problem
    if not user_has_perm(request.user, 'problem_resolve'):
        raise PermissionDenied("You don't have the 'problem_resolve' permission.")
    problem = get_object_or_404(_scoped_problem_qs(request), pk=pk)
    _require_org_perm(request, problem.organization_id, 'problem_resolve')
    new_status = (request.POST.get('status') or '').strip()
    valid = {s for s, _ in Problem.STATUS_CHOICES}
    if new_status not in valid:
        messages.error(request, 'Invalid status.')
        return redirect('psa:problem_detail', pk=problem.pk)
    if not problem.can_advance_to(new_status):
        messages.error(
            request,
            f'Cannot advance to "{new_status}" — RCA fields incomplete '
            '(known_error needs root_cause + workaround; '
            'resolved needs root_cause + permanent_fix).',
        )
        return redirect('psa:problem_detail', pk=problem.pk)
    problem.status = new_status
    if new_status == 'resolved' and not problem.resolved_at:
        problem.resolved_at = timezone.now()
    if new_status == 'closed' and not problem.closed_at:
        problem.closed_at = timezone.now()
    problem.save(update_fields=['status', 'resolved_at', 'closed_at', 'updated_at'])
    AuditLog.log(
        user=request.user, action='update',
        organization=problem.organization,
        object_type='psa.Problem', object_id=problem.pk,
        object_repr=str(problem),
        description=f'Advanced problem {problem.problem_number} to {new_status}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Problem moved to {problem.get_status_display()}.')
    return redirect('psa:problem_detail', pk=problem.pk)


# ---------------------------------------------------------------------------
# Phase 6.3 — Release management + Service-catalog governance
# ---------------------------------------------------------------------------


def _scoped_release_qs(request):
    """Tenant-scoped ReleaseWindow queryset."""
    from ..models import ReleaseWindow
    qs = ReleaseWindow.objects.select_related(
        'organization', 'release_manager', 'created_by',
    ).prefetch_related('changes')
    return _itil_rows(request, qs, 'release_view')


def _release_org_choices(request):
    """Orgs the requester is allowed to file a Release against."""
    return _itil_org_choices(request, 'release_manage')


@login_required
@require_psa_enabled
def release_list(request):
    """Staff queue of release windows, filterable by status."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'release_view'):
        raise PermissionDenied("You don't have the 'release_view' permission.")
    from ..models import ReleaseWindow
    qs = _scoped_release_qs(request)
    status = (request.GET.get('status') or '').strip()
    valid_statuses = {s for s, _ in ReleaseWindow.STATUS_CHOICES}
    if status in valid_statuses:
        qs = qs.filter(status=status)
    return render(request, 'psa/release_list.html', {
        'releases': qs[:300],
        'status_filter': status,
        'status_choices': ReleaseWindow.STATUS_CHOICES,
        'can_manage': user_has_perm(request.user, 'release_manage'),
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def release_form(request, pk=None):
    """Create or edit a ReleaseWindow."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    from django.contrib.auth.models import User as _User
    from django.utils.dateparse import parse_datetime
    from ..models import ReleaseWindow

    if not user_has_perm(request.user, 'release_manage'):
        raise PermissionDenied("You don't have the 'release_manage' permission.")

    is_edit = pk is not None
    release = None
    if is_edit:
        release = get_object_or_404(_scoped_release_qs(request), pk=pk)
        _require_org_perm(request, release.organization_id, 'release_manage')
        if release.is_frozen or release.status in {'completed', 'rolled_back', 'cancelled'}:
            messages.error(request, f'Cannot edit — release is {release.get_status_display()}.')
            return redirect('psa:release_detail', pk=release.pk)

    if request.method == 'POST':
        title = (request.POST.get('title') or '').strip()
        description = (request.POST.get('description') or '').strip()
        rollback_plan = (request.POST.get('rollback_plan') or '').strip()
        scheduled_start = (request.POST.get('scheduled_start') or '').strip()
        scheduled_end = (request.POST.get('scheduled_end') or '').strip()
        org_id = (request.POST.get('organization') or '').strip()
        manager_id = (request.POST.get('release_manager') or '').strip()

        if not title:
            messages.error(request, 'Title is required.')
            return redirect_to_current_path(request)

        start_dt = parse_datetime(scheduled_start) if scheduled_start else None
        end_dt = parse_datetime(scheduled_end) if scheduled_end else None
        if not start_dt or not end_dt:
            messages.error(request, 'Both scheduled start and scheduled end are required.')
            return redirect_to_current_path(request)

        if is_edit:
            release.title = title
            release.description = description
            release.rollback_plan = rollback_plan
            release.scheduled_start = start_dt
            release.scheduled_end = end_dt
            if manager_id.isdigit():
                try:
                    release.release_manager = _User.objects.get(pk=int(manager_id), is_active=True)
                except _User.DoesNotExist:
                    pass
            elif manager_id == '':
                release.release_manager = None
            release.save()
            AuditLog.log(
                user=request.user, action='update',
                organization=release.organization,
                object_type='psa.ReleaseWindow', object_id=release.pk,
                object_repr=str(release),
                description=f'Edited release window {release.release_number}',
                ip_address=_client_ip(request), path=request.path,
            )
            messages.success(request, 'Release saved.')
            return redirect('psa:release_detail', pk=release.pk)

        # CREATE branch
        org_choices = _release_org_choices(request)
        try:
            org = org_choices.get(pk=int(org_id)) if org_id.isdigit() else None
        except Exception:
            org = None
        if org is None:
            messages.error(request, 'Pick a client / organization for this release.')
            return redirect_to_current_path(request)

        manager = None
        if manager_id.isdigit():
            try:
                manager = _User.objects.get(pk=int(manager_id), is_active=True)
            except _User.DoesNotExist:
                manager = None

        release = ReleaseWindow.objects.create(
            organization=org,
            title=title,
            description=description,
            rollback_plan=rollback_plan,
            scheduled_start=start_dt,
            scheduled_end=end_dt,
            release_manager=manager,
            created_by=request.user,
        )
        AuditLog.log(
            user=request.user, action='create',
            organization=org,
            object_type='psa.ReleaseWindow', object_id=release.pk,
            object_repr=str(release),
            description=f'Created release window {release.release_number}: {title[:120]}',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Release {release.release_number} created.')
        return redirect('psa:release_detail', pk=release.pk)

    # GET
    org_choices = _release_org_choices(request)
    candidate_users = _User.objects.filter(is_active=True).order_by('username')[:500]
    return render(request, 'psa/release_form.html', {
        'release': release,
        'is_edit': is_edit,
        'org_choices': org_choices,
        'candidate_users': candidate_users,
    })


@login_required
@require_psa_enabled
def release_detail(request, pk):
    """Full release view with bundled changes + actions."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    from ..models import ChangeRequest
    if not user_has_perm(request.user, 'release_view'):
        raise PermissionDenied("You don't have the 'release_view' permission.")
    release = get_object_or_404(_scoped_release_qs(request), pk=pk)
    _require_org_perm(request, release.organization_id, 'release_view')
    bundled_changes = release.changes.select_related(
        'organization', 'ticket', 'ticket__ticket_type', 'ticket__status',
    ).order_by('-created_at')
    # Candidate changes the user might add: same org, not already in this release.
    candidate_changes = ChangeRequest.objects.filter(
        organization=release.organization,
    ).exclude(release_windows=release).select_related('ticket')[:200]
    return render(request, 'psa/release_detail.html', {
        'release': release,
        'bundled_changes': bundled_changes,
        'candidate_changes': candidate_changes,
        'can_manage': user_has_perm(request.user, 'release_manage'),
        'can_freeze': user_has_perm(request.user, 'release_freeze'),
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def release_add_change(request, pk):
    """Add a ChangeRequest to this release."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    from ..models import ChangeRequest
    if not user_has_perm(request.user, 'release_manage'):
        raise PermissionDenied("You don't have the 'release_manage' permission.")
    release = get_object_or_404(_scoped_release_qs(request), pk=pk)
    _require_org_perm(request, release.organization_id, 'release_manage')
    if release.is_frozen or release.status in {'completed', 'rolled_back', 'cancelled'}:
        messages.error(request, f'Cannot add changes — release is {release.get_status_display()}.')
        return redirect('psa:release_detail', pk=release.pk)
    change_id = (request.POST.get('change_id') or '').strip()
    if not change_id.isdigit():
        messages.error(request, 'Pick a change to bundle.')
        return redirect('psa:release_detail', pk=release.pk)
    cr = ChangeRequest.objects.filter(
        pk=int(change_id), organization=release.organization,
    ).first()
    if not cr:
        messages.error(request, 'Change not found in this organization.')
        return redirect('psa:release_detail', pk=release.pk)
    # Validate: not already in another active (planned/frozen) release.
    other_active = cr.release_windows.exclude(pk=release.pk).filter(
        status__in=['planned', 'frozen']
    ).first()
    if other_active:
        messages.error(
            request,
            f'That change is already bundled into {other_active.release_number} '
            f'({other_active.get_status_display()}).',
        )
        return redirect('psa:release_detail', pk=release.pk)
    if release.changes.filter(pk=cr.pk).exists():
        messages.info(request, 'That change is already in this release.')
        return redirect('psa:release_detail', pk=release.pk)
    release.changes.add(cr)
    AuditLog.log(
        user=request.user, action='update',
        organization=release.organization,
        object_type='psa.ReleaseWindow', object_id=release.pk,
        object_repr=str(release),
        description=f'Bundled change {cr.ticket.ticket_number} into release {release.release_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Bundled {cr.ticket.ticket_number} into {release.release_number}.')
    return redirect('psa:release_detail', pk=release.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def release_remove_change(request, pk, change_pk):
    """Remove a change from this release."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'release_manage'):
        raise PermissionDenied("You don't have the 'release_manage' permission.")
    release = get_object_or_404(_scoped_release_qs(request), pk=pk)
    _require_org_perm(request, release.organization_id, 'release_manage')
    if release.is_frozen or release.status in {'completed', 'rolled_back', 'cancelled'}:
        messages.error(request, f'Cannot remove changes — release is {release.get_status_display()}.')
        return redirect('psa:release_detail', pk=release.pk)
    cr = release.changes.filter(pk=change_pk).first()
    if not cr:
        messages.info(request, 'That change is not in this release.')
        return redirect('psa:release_detail', pk=release.pk)
    release.changes.remove(cr)
    AuditLog.log(
        user=request.user, action='update',
        organization=release.organization,
        object_type='psa.ReleaseWindow', object_id=release.pk,
        object_repr=str(release),
        description=f'Removed change {cr.ticket.ticket_number} from release {release.release_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'Removed {cr.ticket.ticket_number} from {release.release_number}.')
    return redirect('psa:release_detail', pk=release.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def release_freeze(request, pk):
    """Flip a release to frozen."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'release_freeze'):
        raise PermissionDenied("You don't have the 'release_freeze' permission.")
    release = get_object_or_404(_scoped_release_qs(request), pk=pk)
    _require_org_perm(request, release.organization_id, 'release_freeze')
    if not release.can_advance_to('frozen'):
        messages.error(
            request,
            'Cannot freeze: release needs at least one bundled change AND a rollback plan.',
        )
        return redirect('psa:release_detail', pk=release.pk)
    release.status = 'frozen'
    release.is_frozen = True
    if not release.actual_start:
        release.actual_start = timezone.now()
    release.save(update_fields=['status', 'is_frozen', 'actual_start', 'updated_at'])
    AuditLog.log(
        user=request.user, action='update',
        organization=release.organization,
        object_type='psa.ReleaseWindow', object_id=release.pk,
        object_repr=str(release),
        description=f'Froze release {release.release_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'{release.release_number} frozen.')
    return redirect('psa:release_detail', pk=release.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def release_complete(request, pk):
    """Mark a release completed."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'release_freeze'):
        raise PermissionDenied("You don't have the 'release_freeze' permission.")
    release = get_object_or_404(_scoped_release_qs(request), pk=pk)
    _require_org_perm(request, release.organization_id, 'release_freeze')
    if not release.can_advance_to('completed'):
        messages.error(
            request,
            f'Cannot complete: release is {release.get_status_display()}.',
        )
        return redirect('psa:release_detail', pk=release.pk)
    release.status = 'completed'
    release.actual_end = timezone.now()
    release.save(update_fields=['status', 'actual_end', 'updated_at'])
    AuditLog.log(
        user=request.user, action='update',
        organization=release.organization,
        object_type='psa.ReleaseWindow', object_id=release.pk,
        object_repr=str(release),
        description=f'Completed release {release.release_number}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'{release.release_number} marked completed.')
    return redirect('psa:release_detail', pk=release.pk)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def release_rollback(request, pk):
    """Mark a release rolled-back with a reason."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    if not user_has_perm(request.user, 'release_freeze'):
        raise PermissionDenied("You don't have the 'release_freeze' permission.")
    release = get_object_or_404(_scoped_release_qs(request), pk=pk)
    _require_org_perm(request, release.organization_id, 'release_freeze')
    if release.status in {'completed', 'rolled_back', 'cancelled'}:
        messages.error(
            request,
            f'Cannot roll back: release is already {release.get_status_display()}.',
        )
        return redirect('psa:release_detail', pk=release.pk)
    reason = (request.POST.get('rolled_back_reason') or '').strip()
    if not reason:
        messages.error(request, 'Rollback reason is required.')
        return redirect('psa:release_detail', pk=release.pk)
    release.status = 'rolled_back'
    release.rolled_back_at = timezone.now()
    release.rolled_back_reason = reason
    release.actual_end = release.actual_end or timezone.now()
    release.save(update_fields=[
        'status', 'rolled_back_at', 'rolled_back_reason', 'actual_end', 'updated_at',
    ])
    AuditLog.log(
        user=request.user, action='update',
        organization=release.organization,
        object_type='psa.ReleaseWindow', object_id=release.pk,
        object_repr=str(release),
        description=f'Rolled back release {release.release_number}: {reason[:120]}',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'{release.release_number} marked rolled back.')
    return redirect('psa:release_detail', pk=release.pk)


# ---------------------------------------------------------------------------
# Service Catalog governance — propose / approve / reject ServiceCatalogChange
# ---------------------------------------------------------------------------


# The set of ServiceCatalogItem fields a propose-change form is allowed to
# modify. JSON-serializable so we can store before/after snapshots.
_CATALOG_GOVERNED_FIELDS = (
    'name', 'description', 'default_subject', 'default_body',
    'icon', 'is_active', 'sort_order',
)


def _catalog_snapshot(item):
    """Snapshot the governed fields of a ServiceCatalogItem to a dict.
    Includes the guided-request fields (form schema, portal settings,
    routing, availability) so proposals can change them too."""
    from .. import catalog_editor
    snap = {f: getattr(item, f) for f in _CATALOG_GOVERNED_FIELDS}
    snap.update(catalog_editor.snapshot(item))
    return snap


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def catalog_propose_change(request, pk):
    """Propose a change to a ServiceCatalogItem.

    On GET: render a form pre-filled with the live item.
    On POST: create a ServiceCatalogChange row in `pending` state with
    before_snapshot=live values + after_snapshot=submitted values.
    """
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    from ..models import ServiceCatalogChange
    # The catalog is MSP-wide configuration (its editor is staff-only); a
    # customer role's catalog_* flags never reach it.
    _catalog_admin_or_404(request)
    if not user_has_perm(request.user, 'catalog_propose_change'):
        raise PermissionDenied("You don't have the 'catalog_propose_change' permission.")
    item = _catalog_item_or_404(request, pk)

    if request.method == 'POST':
        before = _catalog_snapshot(item)
        after = dict(before)
        after['name'] = (request.POST.get('name') or item.name).strip()[:120]
        after['description'] = (request.POST.get('description') or '').strip()
        after['default_subject'] = (request.POST.get('default_subject') or '').strip()[:300]
        after['default_body'] = (request.POST.get('default_body') or '').strip()
        after['icon'] = (request.POST.get('icon') or '').strip()[:80]
        after['is_active'] = request.POST.get('is_active') == 'on'
        try:
            after['sort_order'] = int(request.POST.get('sort_order') or 0)
        except ValueError:
            after['sort_order'] = item.sort_order
        from .. import catalog_editor
        guided, guided_error = catalog_editor.parse_guided_post(request.POST, item)
        if guided_error:
            messages.error(request, guided_error)
            return redirect_to_current_path(request)
        after.update(guided)
        reason = (request.POST.get('reason') or '').strip()

        # Discard fields with no diff to keep the snapshot tight.
        after_diff = {k: v for k, v in after.items() if before.get(k) != v}
        if not after_diff:
            messages.info(request, 'No changes detected — nothing to propose.')
            return redirect('psa:service_catalog')

        change = ServiceCatalogChange.objects.create(
            catalog_item=item,
            proposed_by=request.user,
            before_snapshot={k: before[k] for k in after_diff.keys()},
            after_snapshot=after_diff,
            reason=reason,
        )
        AuditLog.log(
            user=request.user, action='create',
            object_type='psa.ServiceCatalogChange', object_id=change.pk,
            object_repr=str(change),
            description=f'Proposed change to catalog item "{item.name}" '
                        f'(fields: {", ".join(after_diff.keys())})',
            ip_address=_client_ip(request), path=request.path,
        )
        # Lightweight notification: email the proposer their proposal is in
        # the pending queue. (More robust notification flows live in
        # psa/notifications.py.)
        try:
            from psa.notifications import _send_email
            _send_email(
                request.user,
                f'Catalog change proposal pending: {item.name}',
                f'Your proposed change to "{item.name}" is awaiting approval.',
            )
        except Exception:
            # notifications are best-effort; never block the response.
            pass
        messages.success(
            request,
            f'Proposal submitted for "{item.name}" — pending approval.',
        )
        return redirect('psa:catalog_change_list')

    from .. import catalog_editor
    return render(request, 'psa/catalog_propose_change.html', {
        'item': item,
        'queues': Queue.objects.filter(is_active=True).order_by('name'),
        'priorities': TicketPriority.objects.all().order_by('sort_order', 'code'),
        'types': TicketType.objects.filter(is_active=True).order_by('name'),
        **catalog_editor.editor_context(item),
    })


@login_required
@require_psa_enabled
def catalog_change_list(request):
    """Queue of pending ServiceCatalogChange proposals (and recent decisions)."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    from ..models import ServiceCatalogChange
    _catalog_admin_or_404(request)
    if not user_has_perm(request.user, 'catalog_propose_change') \
            and not user_has_perm(request.user, 'catalog_approve_change'):
        raise PermissionDenied("You need catalog_propose_change or catalog_approve_change.")
    status = (request.GET.get('status') or 'pending').strip()
    qs = ServiceCatalogChange.objects.select_related(
        'catalog_item', 'proposed_by', 'decided_by',
    )
    valid = {s for s, _ in ServiceCatalogChange.STATUS_CHOICES}
    if status in valid:
        qs = qs.filter(status=status)
    return render(request, 'psa/catalog_change_list.html', {
        'changes': qs[:300],
        'status_filter': status,
        'status_choices': ServiceCatalogChange.STATUS_CHOICES,
        'can_approve': user_has_perm(request.user, 'catalog_approve_change'),
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def catalog_change_decide(request, pk):
    """Approve or reject a pending ServiceCatalogChange."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    from ..models import ServiceCatalogChange
    # A customer Owner/Admin role grants catalog_approve_change, and this
    # publishes into the catalog every customer sees: MSP staff only.
    _catalog_admin_or_404(request)
    if not user_has_perm(request.user, 'catalog_approve_change'):
        raise PermissionDenied("You don't have the 'catalog_approve_change' permission.")
    change = get_object_or_404(
        ServiceCatalogChange.objects.select_related('catalog_item', 'proposed_by'),
        pk=pk,
    )
    if request.method == 'POST':
        if change.status != 'pending':
            messages.error(request, f'Already decided ({change.get_status_display()}).')
            return redirect('psa:catalog_change_list')
        action = (request.POST.get('action') or '').strip().lower()
        note = (request.POST.get('note') or '').strip()
        if (action == 'approve' and change.proposed_by_id == request.user.pk
                and not request.user.is_superuser):
            messages.error(request, 'You proposed this change, so someone else has to approve it.')
            return redirect('psa:catalog_change_list')
        if action == 'approve':
            change.decision_note = note
            change.apply(decided_by=request.user)
            AuditLog.log(
                user=request.user, action='update',
                object_type='psa.ServiceCatalogChange', object_id=change.pk,
                object_repr=str(change),
                description=f'Approved + applied catalog change to "{change.catalog_item.name}"',
                ip_address=_client_ip(request), path=request.path,
            )
            messages.success(request, f'Approved + applied change to "{change.catalog_item.name}".')
        elif action == 'reject':
            change.status = 'rejected'
            change.decided_by = request.user
            change.decided_at = timezone.now()
            change.decision_note = note
            change.save(update_fields=['status', 'decided_by', 'decided_at', 'decision_note'])
            AuditLog.log(
                user=request.user, action='update',
                object_type='psa.ServiceCatalogChange', object_id=change.pk,
                object_repr=str(change),
                description=f'Rejected catalog change to "{change.catalog_item.name}"',
                ip_address=_client_ip(request), path=request.path,
            )
            messages.success(request, f'Rejected change to "{change.catalog_item.name}".')
        else:
            messages.error(request, 'Pick approve or reject.')
            return redirect('psa:catalog_change_decide', pk=change.pk)
        return redirect('psa:catalog_change_list')

    # GET: render diff view.
    diff_rows = []
    for field in (change.after_snapshot or {}):
        diff_rows.append({
            'field': field,
            'before': (change.before_snapshot or {}).get(field, ''),
            'after': (change.after_snapshot or {}).get(field, ''),
        })
    return render(request, 'psa/catalog_change_decide.html', {
        'change': change,
        'diff_rows': diff_rows,
    })


# ---------------------------------------------------------------------------
# Phase 35.1 (v3.17.548) — project templates
# ---------------------------------------------------------------------------

@login_required
@require_psa_enabled
def project_template_list(request):
    from ..models import ProjectTemplate
    org = get_request_organization(request)
    qs = ProjectTemplate.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    return render(request, 'psa/project_template_list.html', {
        'templates': qs.prefetch_related('template_tasks').order_by('name'),
    })


@login_required
@require_psa_enabled
def project_template_detail(request, pk):
    from ..models import ProjectTemplate, ProjectTemplateTask

    org = get_request_organization(request)
    qs = ProjectTemplate.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    template = get_object_or_404(qs, pk=pk)

    if request.method == 'POST':
        action = request.POST.get('action') or 'save'

        if action == 'add_task':
            title = (request.POST.get('title') or '').strip()[:300]
            if not title:
                messages.error(request, 'A task needs a title.')
                return redirect('psa:project_template_detail', pk=template.pk)
            hours = request.POST.get('estimated_hours') or None
            offset = request.POST.get('due_offset_days')
            ProjectTemplateTask.objects.create(
                template=template,
                title=title,
                description=(request.POST.get('description') or '').strip(),
                is_milestone=request.POST.get('is_milestone') == 'on',
                estimated_hours=hours or None,
                # Written out rather than `or None`, which would read a
                # submitted 0 — "due on the start date" — as "no date".
                due_offset_days=(int(offset) if (offset or '').strip() else None),
                sort_order=template.template_tasks.count(),
            )
            messages.success(request, 'Task added to the template.')
            return redirect('psa:project_template_detail', pk=template.pk)

        if action == 'delete_task':
            task = template.template_tasks.filter(
                pk=request.POST.get('task_id')).first()
            if task:
                task.delete()
                messages.success(request, 'Task removed from the template.')
            return redirect('psa:project_template_detail', pk=template.pk)

        if action == 'delete':
            template.delete()
            messages.success(
                request,
                'Template deleted. Projects already built from it keep their '
                'tasks — they were copied, not linked.')
            return redirect('psa:project_template_list')

        template.name = (request.POST.get('name') or template.name).strip()[:200]
        template.description = (request.POST.get('description') or '').strip()
        template.is_active = request.POST.get('is_active') == 'on'
        template.save()
        messages.success(request, 'Template saved.')
        return redirect('psa:project_template_detail', pk=template.pk)

    return render(request, 'psa/project_template_detail.html', {
        'template': template,
        'tasks': template.template_tasks.order_by('sort_order', 'id'),
    })


@login_required
@require_psa_enabled
def project_template_create(request):
    from ..models import ProjectTemplate

    org = get_request_organization(request)
    if request.method == 'POST':
        name = (request.POST.get('name') or '').strip()[:200]
        if not name:
            messages.error(request, 'A template needs a name.')
            return redirect('psa:project_template_list')
        if org is None:
            messages.error(
                request,
                'Pick an organization before creating a template — a template '
                'belongs to the MSP that owns it.')
            return redirect('psa:project_template_list')
        if ProjectTemplate.objects.filter(organization=org, name=name).exists():
            messages.error(request, 'A template with that name already exists.')
            return redirect('psa:project_template_list')
        template = ProjectTemplate.objects.create(
            organization=org, name=name,
            description=(request.POST.get('description') or '').strip(),
            created_by=request.user,
        )
        messages.success(request, 'Template created. Add its tasks below.')
        return redirect('psa:project_template_detail', pk=template.pk)
    return redirect('psa:project_template_list')


@login_required
@require_psa_enabled
def project_apply_template(request, pk):
    """Copy a template's tasks onto an existing project."""
    from ..models import Project, ProjectTemplate

    org = get_request_organization(request)
    qs = Project.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    project = get_object_or_404(qs, pk=pk)

    if request.method != 'POST':
        return redirect('psa:project_detail', pk=project.pk)

    template = ProjectTemplate.objects.filter(
        pk=request.POST.get('template'),
        organization=project.organization).first()
    if template is None:
        messages.error(request, 'That template is not available for this project.')
        return redirect('psa:project_detail', pk=project.pk)

    created = template.apply_to(project, created_by=request.user)
    messages.success(
        request,
        f'Added {len(created)} task(s) from "{template.name}". They are copies — '
        f'editing the template later will not change this project.')
    return redirect('psa:project_detail', pk=project.pk)


# ---------------------------------------------------------------------------
# Phase 35.4 (v3.17.550) — spawn a ticket from a project task
# ---------------------------------------------------------------------------

@login_required
@require_psa_enabled
def project_task_to_ticket(request, task_pk):
    """Create a ticket for a project task, and link the two.

    A task and a ticket are not the same thing and this does not try to merge
    them: the task stays the unit of project planning, the ticket becomes the
    unit of work with time, SLA and comments hanging off it. The link is the
    task's existing `related_ticket`.
    """
    from ..models import ProjectTask, Queue, Ticket, TicketPriority, TicketStatus, TicketType

    org = get_request_organization(request)
    qs = ProjectTask.objects.select_related('project', 'assigned_to')
    if org is not None:
        qs = qs.filter(project__organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    task = get_object_or_404(qs, pk=task_pk)

    if request.method != 'POST':
        return redirect('psa:project_detail', pk=task.project_id)
    _require_org_perm(request, task.project.organization_id, 'tickets_create')

    # One ticket per task. A second would split the time entries across two
    # records and quietly break the project's actual-hours figure.
    if task.related_ticket_id:
        messages.info(
            request,
            f'This task already has ticket {task.related_ticket.ticket_number}.')
        return redirect('psa:project_detail', pk=task.project_id)

    project = task.project
    status = (TicketStatus.objects.filter(slug='new').first()
              or TicketStatus.objects.first())
    queue = Queue.objects.first()
    priority = TicketPriority.objects.first()
    ticket_type = TicketType.objects.first()
    if not all([status, queue, priority, ticket_type]):
        messages.error(
            request,
            'Ticket defaults are missing — seed the PSA reference data first.')
        return redirect('psa:project_detail', pk=project.pk)

    ticket = Ticket.objects.create(
        organization=project.organization,
        subject=task.title[:300],
        description=task.description,
        project=project,
        status=status,
        queue=queue,
        priority=priority,
        ticket_type=ticket_type,
        assigned_to=task.assigned_to,
        source='manual',
    )
    # The ticket inherits the task's due date as its resolution target: a task
    # due Friday whose ticket has no date would drop off every SLA view.
    if task.due_date:
        from datetime import datetime, time as _time
        ticket.resolution_due_at = timezone.make_aware(
            datetime.combine(task.due_date, _time(17, 0)))
        ticket.save(update_fields=['resolution_due_at'])

    task.related_ticket = ticket
    task.save(update_fields=['related_ticket', 'updated_at'])

    AuditLog.log(
        user=request.user, action='create',
        organization=project.organization,
        object_type='psa.Ticket', object_id=ticket.pk,
        object_repr=ticket.ticket_number,
        description=f'Created from project task "{task.title}"',
        ip_address=_client_ip(request), path=request.path,
    )

    messages.success(
        request,
        f'Created {ticket.ticket_number} from "{task.title}". Time logged on it '
        f'counts towards this project\'s actuals.')
    return redirect('psa:ticket_detail', ticket_number=ticket.ticket_number)


# ---------------------------------------------------------------------------
# Phase 35.5 (v3.17.554) — timeline / Gantt view
# ---------------------------------------------------------------------------

def _timeline_rows(project):
    """Task bars positioned as percentages across the project's date span.

    Percentages rather than pixels so the chart is responsive without
    JavaScript having to lay it out — the browser already knows how wide the
    container is and CSS can do the rest.
    """
    from datetime import timedelta

    tasks = list(
        project.tasks.select_related('assigned_to')
        .prefetch_related('depends_on')
        .order_by('sort_order', 'id')
    )
    scheduled = [t for t in tasks if t.is_scheduled]
    if not scheduled:
        return {'rows': [], 'unscheduled': tasks, 'start': None, 'end': None,
                'days': 0, 'months': []}

    start = min(t.bar_start for t in scheduled)
    end = max(t.bar_end for t in scheduled)
    # A project whose tasks all fall on one day would divide by zero; give it
    # a day of width so the bar has somewhere to sit.
    span_days = max((end - start).days + 1, 1)

    rows = []
    index_by_id = {}
    for position, task in enumerate(scheduled):
        offset = (task.bar_start - start).days
        width = max((task.bar_end - task.bar_start).days + 1, 1)
        index_by_id[task.pk] = position
        rows.append({
            'task': task,
            'left_percent': round(offset * 100.0 / span_days, 4),
            'width_percent': round(width * 100.0 / span_days, 4),
            'position': position,
            'is_blocked': task.is_blocked,
            'depends_on_ids': [d.pk for d in task.depends_on.all()],
        })

    # Dependency arrows, as (from_row, to_row) pairs the template can draw
    # between. Edges pointing at an unscheduled task are dropped rather than
    # drawn to nowhere.
    edges = []
    for row in rows:
        for dep_id in row['depends_on_ids']:
            if dep_id in index_by_id:
                edges.append({'from': index_by_id[dep_id], 'to': row['position']})

    # Month labels across the top.
    months = []
    cursor = start.replace(day=1)
    while cursor <= end:
        offset = max((cursor - start).days, 0)
        months.append({
            'label': cursor.strftime('%b %Y'),
            'left_percent': round(offset * 100.0 / span_days, 4),
        })
        cursor = (cursor + timedelta(days=32)).replace(day=1)

    return {
        'rows': rows,
        'edges': edges,
        'unscheduled': [t for t in tasks if not t.is_scheduled],
        'start': start,
        'end': end,
        'days': span_days,
        'months': months,
    }


@login_required
@require_psa_enabled
def project_timeline(request, pk):
    """Gantt-style plan for one project."""
    org = get_request_organization(request)
    qs = Project.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    project = get_object_or_404(qs, pk=pk)

    context = _timeline_rows(project)
    context['item'] = project
    return render(request, 'psa/project_timeline.html', context)


@login_required
@require_psa_enabled
def project_task_reschedule(request, task_pk):
    """Move a task's bar. Backs the drag handler and the date inputs alike."""
    from datetime import date as _date

    from ..models import ProjectTask

    org = get_request_organization(request)
    qs = ProjectTask.objects.select_related('project')
    if org is not None:
        qs = qs.filter(project__organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    task = get_object_or_404(qs, pk=task_pk)

    if request.method != 'POST':
        return redirect('psa:project_timeline', pk=task.project_id)

    def _parse(name):
        raw = (request.POST.get(name) or '').strip()
        if not raw:
            return None, False
        try:
            return _date.fromisoformat(raw), True
        except ValueError:
            return None, False

    start, start_ok = _parse('start_date')
    due, due_ok = _parse('due_date')

    if not start_ok and not due_ok:
        messages.error(request, 'Give the task a start date, a due date, or both.')
        return redirect('psa:project_timeline', pk=task.project_id)

    if start and due and due < start:
        messages.error(request, 'A task cannot be due before it starts.')
        return redirect('psa:project_timeline', pk=task.project_id)

    task.start_date = start
    task.due_date = due
    task.save(update_fields=['start_date', 'due_date', 'updated_at'])

    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        from django.http import JsonResponse
        return JsonResponse({
            'ok': True,
            'start_date': start.isoformat() if start else None,
            'due_date': due.isoformat() if due else None,
        })

    messages.success(request, f'Rescheduled "{task.title}".')
    return redirect('psa:project_timeline', pk=task.project_id)


@login_required
@require_psa_enabled
def project_task_dependency(request, task_pk):
    """Add or remove a "must finish first" edge between two tasks."""
    from ..models import ProjectTask

    org = get_request_organization(request)
    qs = ProjectTask.objects.select_related('project')
    if org is not None:
        qs = qs.filter(project__organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    task = get_object_or_404(qs, pk=task_pk)

    if request.method != 'POST':
        return redirect('psa:project_timeline', pk=task.project_id)

    other = ProjectTask.objects.filter(
        pk=request.POST.get('depends_on'), project=task.project).first()
    if other is None:
        messages.error(request, 'That task is not part of this project.')
        return redirect('psa:project_timeline', pk=task.project_id)

    if request.POST.get('action') == 'remove':
        task.depends_on.remove(other)
        messages.success(request, 'Dependency removed.')
        return redirect('psa:project_timeline', pk=task.project_id)

    if task.add_dependency(other):
        messages.success(
            request, f'"{task.title}" now waits for "{other.title}".')
    else:
        messages.error(
            request,
            'That would create a circular dependency — the two tasks would '
            'each be waiting for the other.')
    return redirect('psa:project_timeline', pk=task.project_id)


@login_required
@require_psa_enabled
def project_generate_invoice(request, pk):
    """Phase 35.6 (v3.17.555): raise a draft invoice from a project."""
    org = get_request_organization(request)
    qs = Project.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    project = get_object_or_404(_for_customer(request, qs), pk=pk)
    _require_org_perm(request, project.client_org_id or project.organization_id, 'billing_send_invoices')

    if request.method != 'POST':
        return redirect('psa:project_detail', pk=project.pk)

    invoice, message = project.generate_invoice(created_by=request.user)
    if invoice is None:
        messages.error(request, message)
        return redirect('psa:project_detail', pk=project.pk)

    AuditLog.log(
        user=request.user, action='create',
        organization=project.organization,
        object_type='psa.Invoice', object_id=invoice.pk,
        object_repr=invoice.invoice_number,
        description=f'Generated from project "{project.name}"',
        ip_address=_client_ip(request), path=request.path,
    )
    messages.success(request, f'{message} It is a draft — nothing has been sent.')
    return redirect('psa:invoice_detail', pk=invoice.pk)


# ---------------------------------------------------------------------------
# My Work — technician workspace (/psa/my-work/)
# ---------------------------------------------------------------------------

MY_WORK_LIMIT = 25


def _my_work_approvals(request):
    """Pending approval queues this user can act on. MSP staff only.

    Each entry reuses the scoping of the page its link opens, so a count here
    matches what that page lists:
      * PSA approvals — approval_list (current customer if one is selected,
        else every customer for MSP staff), status pending.
      * Timesheets   — timesheet_approval_queue (superuser / Staff profile).
      * Change CAB   — pending_cab changes where this user is a required
        approver and has not voted yet (needs change_approve_cab). The linked
        list shows every pending_cab change, not only the ones awaiting you.
      * Invoices     — invoice_list scoping, requires_approval set; shown to
        whoever invoice_approve admits (require_admin: a superuser, MSP staff
        whose grants hold an admin permission, or an admin membership; 117.44:
        not the Django admin-site flag).
    """
    from accounts.permission_utils import user_has_perm
    from ..models import Invoice, TimesheetSubmission

    org = get_request_organization(request)
    staff_flag = request.user.is_superuser or getattr(request, 'is_staff_user', False)
    queues = []

    approvals = PSAApproval.objects.select_related('related_ticket', 'requested_by')
    if org is not None:
        approvals = approvals.filter(organization=org)
    elif not staff_flag:
        approvals = approvals.none()
    else:
        approvals = scope_staff_approvals(approvals, request.user)
    approvals = approvals.filter(status='pending').order_by('-requested_at')
    approvals_url = reverse('psa:approval_list') + '?status=pending'

    def _approval_rows(qs):
        return [{
            'title': a.object_repr or f'{a.get_kind_display()} #{a.pk}',
            'context': (a.get_kind_display()
                        + (' · customer sign-off' if a.is_client_approval else '')),
            'when': a.requested_at,
            'url': approvals_url,
        } for a in qs]
    queues.append({
        'key': 'psa', 'label': 'Approvals', 'icon': 'fa-circle-check',
        'count': approvals.count(),
        'url': approvals_url,
        'items': _approval_rows(approvals[:5]),
        # Phase 110.4: every record the count counts (the dashboard figure's
        # records page and CSV); evaluated only when asked for.
        'records': (lambda qs=approvals: _approval_rows(qs)),
    })

    if staff_flag:
        sheets = (TimesheetSubmission.objects.filter(status='pending')
                  .select_related('user').order_by('-submitted_at'))
        sheets_url = reverse('psa:timesheet_approval_queue')

        def _sheet_rows(qs):
            return [{
                'title': (f'{s.user.get_full_name() or s.user.username} '
                          f'— week of {s.period_start}'),
                'context': '', 'when': s.submitted_at, 'url': sheets_url,
            } for s in qs]
        queues.append({
            'key': 'timesheets', 'label': 'Timesheets', 'icon': 'fa-clock',
            'count': sheets.count(),
            'url': sheets_url,
            'items': _sheet_rows(sheets[:5]),
            'records': (lambda qs=sheets: _sheet_rows(qs)),
        })

    if user_has_perm(request.user, 'change_approve_cab'):
        changes = (_scoped_change_request_qs(request)
                   .filter(implementation_status='pending_cab',
                           required_approvers=request.user)
                   .exclude(cab_votes__user=request.user)
                   .distinct().order_by('-created_at'))
        def _change_rows(qs):
            return [{
                'title': f'{c.ticket.ticket_number} {c.ticket.subject}',
                'context': f'{c.get_risk_display()} risk', 'when': c.created_at,
                'url': reverse('psa:change_request_detail',
                               args=[c.ticket.ticket_number]),
            } for c in qs]
        queues.append({
            'key': 'cab', 'label': 'Change votes', 'icon': 'fa-code-branch',
            'count': changes.count(),
            'url': reverse('psa:change_request_list') + '?status=pending_cab',
            'items': _change_rows(changes[:5]),
            'records': (lambda qs=changes: _change_rows(qs)),
        })

    from core.decorators import passes_require_admin
    if passes_require_admin(request):
        invoices = Invoice.objects.select_related('client_org')
        if org is not None:
            invoices = invoices.filter(organization=org)
        elif not staff_flag:
            invoices = invoices.none()
        invoices = invoices.filter(requires_approval=True).order_by('-created_at')
        def _invoice_rows(qs):
            return [{
                'title': i.invoice_number,
                'context': (i.approval_reason
                            or (i.client_org.name if i.client_org_id else '')),
                'when': i.created_at,
                'url': reverse('psa:invoice_detail', args=[i.pk]),
            } for i in qs]
        queues.append({
            'key': 'invoices', 'label': 'Invoices on hold', 'icon': 'fa-file-invoice',
            'count': invoices.count(),
            'url': reverse('psa:invoice_list'),
            'items': _invoice_rows(invoices[:5]),
            'records': (lambda qs=invoices: _invoice_rows(qs)),
        })

    # RMM approvals (rmm_permissions.approvals): other technicians' requests
    # this user qualifies to approve now. Only the customer, the kind of
    # action and the requester are shown; the details stay on the page.
    try:
        from rmm_permissions import approvals as rmm_approvals
        from rmm_permissions import catalog as rmm_catalog
        from rmm_permissions.decision import is_technician
        if request.user.is_superuser or is_technician(request.user):
            waiting = [a for a in rmm_approvals.open_for(request.user).exclude(requester=request.user)[:50]
                       if not rmm_approvals.refusal(a, request.user)]
            if waiting:
                rmm_url = reverse('rmm_permissions:approvals')
                rmm_rows = [{
                    'title': (rmm_catalog.ACTIONS[a.action].label if a.action in rmm_catalog.ACTIONS
                              else a.action),
                    'context': f'{a.organization.name} · asked by {a.requester.get_username()}',
                    'when': a.created_at, 'url': rmm_url,
                } for a in waiting]
                queues.append({
                    'key': 'rmm', 'label': 'RMM approvals', 'icon': 'fa-user-shield',
                    'count': len(waiting), 'url': rmm_url,
                    'items': rmm_rows[:5],
                    'records': (lambda rows=rmm_rows: rows),
                })
    except Exception:  # noqa: BLE001 — a broken queue must not take My Work down
        logger.debug('My Work: RMM approvals unavailable', exc_info=True)
    return queues


def _my_work_appointments(user):
    """Scheduled tasks assigned to this user — the TaskAssignment rows the
    mobile dispatch board and calendar read. Still-open overdue tasks plus
    today and the next 7 days, soonest first."""
    from datetime import datetime, time, timedelta
    from scheduling.models import TaskAssignment
    now = timezone.now()
    today = timezone.localdate()
    today_start = timezone.make_aware(datetime.combine(today, time.min))
    window_end = today_start + timedelta(days=8)
    qs = (TaskAssignment.objects
          .filter(user=user,
                  task__status__in=['pending', 'in_progress', 'overdue'],
                  task__due_date__isnull=False,
                  task__due_date__lt=window_end)
          .select_related('task', 'task__organization')
          .order_by('task__due_date'))
    rows = []
    for a in qs[:50]:
        due = a.task.due_date
        local_day = timezone.localtime(due).date()
        if due < now:
            bucket = 'overdue'
        elif local_day == today:
            bucket = 'today'
        else:
            bucket = 'upcoming'
        rows.append({'assignment': a, 'task': a.task, 'due': due,
                     'bucket': bucket, 'is_today': local_day == today})
    return rows


@login_required
@require_psa_enabled
def my_work(request):
    """Technician workspace: everything waiting on the signed-in user.

    Queue definitions live in psa/my_work.py and are shared with the ticket
    list's ?queue= filters, so each count here equals the list it links to.
    Tickets come from `_scoped_ticket_qs`, so a customer user sees only
    `client_can_view` tickets, and the queues read public comments only.
    ?scope=all (MSP staff only) widens the two waiting queues to every ticket.
    """
    from ..my_work import apply_work_queue, order_by_sla
    from ..visibility import is_msp_staff

    staff = is_msp_staff(request.user)
    scope_all = staff and request.GET.get('scope') == 'all'
    tab = request.GET.get('tab')
    if tab not in ('waiting_us', 'waiting_customer'):
        tab = 'waiting_us'

    base = _scoped_ticket_qs(request)
    mine = base.filter(assigned_to=request.user)
    list_url = reverse('psa:ticket_list')

    def section(qs, queue, assigned_me=True):
        qs = order_by_sla(apply_work_queue(qs, queue))
        prefix = 'assigned=me&' if assigned_me else ''
        return {
            'count': qs.count(),
            'tickets': list(qs[:MY_WORK_LIMIT]),
            'url': f'{list_url}?{prefix}queue={queue}',
        }

    open_sec = section(mine, 'open')
    replied_sec = section(mine, 'customer_replied')
    wait_src = base if scope_all else mine
    waiting_us = section(wait_src, 'waiting_us', assigned_me=not scope_all)
    waiting_customer = section(wait_src, 'waiting_customer', assigned_me=not scope_all)

    now = timezone.now()
    timers = []
    for te in (TicketTimeEntry.objects
               .filter(user=request.user, ended_at__isnull=True,
                       ticket__in=base.values('pk'))
               .select_related('ticket', 'ticket__organization')
               .order_by('started_at')):
        secs = max(0, int((now - te.started_at).total_seconds()))
        timers.append({'entry': te, 'elapsed_seconds': secs,
                       'elapsed': f'{secs // 3600}:{(secs % 3600) // 60:02d}'})

    approvals = _my_work_approvals(request) if staff else []
    reminders = []
    if staff:
        from ..reminders import reminders_for
        reminders = list(reminders_for(request.user, base).order_by('remind_at')[:MY_WORK_LIMIT])
    appointments = _my_work_appointments(request.user)
    # SLA risk, alerts, device health, maintenance, recent devices, remote
    # sessions, jobs to review and (OPTIONAL AI) suggestions — MSP staff
    # only, scoped to the technician's customers (core/workspace.py).
    from core.workspace import my_work_panels
    panels = my_work_panels(request, base, scope_all=scope_all)

    return render(request, 'psa/my_work.html', {
        'panels': panels,
        'is_staff_view': staff,
        'scope_all': scope_all,
        'tab': tab,
        'open_sec': open_sec,
        'replied_sec': replied_sec,
        'waiting_us': waiting_us,
        'waiting_customer': waiting_customer,
        'timers': timers,
        'approvals': approvals,
        'approvals_total': sum(q['count'] for q in approvals),
        'appointments': appointments,
        'reminders': reminders,
        'reminders_due': sum(1 for r in reminders if r.remind_at <= now),
        'appointments_today': sum(1 for a in appointments if a['is_today']),
        'limit': MY_WORK_LIMIT,
        'now': now,
    })


@login_required
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def doc_view_notices(request):
    """Quotes and invoices the signed-in user created that a customer has
    opened (psa.DocumentViewNotice, written by psa.doc_views.notify_owner).
    The bell counts the unread ones (cached for up to a minute); POST marks
    them all read. Each row links
    to the document's own page, which applies its usual access checks."""
    if not _is_msp_staff(request):
        raise PermissionDenied
    from ..models import DocumentViewNotice
    mine = DocumentViewNotice.objects.filter(user=request.user)
    if request.method == 'POST':
        mine.filter(read_at__isnull=True).update(read_at=timezone.now())
        return redirect('psa:doc_view_notices')
    rows = list(mine.order_by('-created_at')[:100])
    for n in rows:
        n.url_name = 'psa:quote_detail' if n.doc_type == 'quote' else 'psa:invoice_detail'
    return render(request, 'psa/doc_view_notices.html', {
        'rows': rows, 'unread': sum(1 for n in rows if n.read_at is None)})


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def quote_invoice(request, pk):
    """Roadmap 70.2: review and create a draft invoice from an accepted,
    signed quote's one-off lines (psa.quote_invoicing). MSP staff with
    billing_send_invoices for the customer; one invoice per quote."""
    from accounts.permission_utils import has_perm_for_org
    from .. import quote_invoicing as qi
    if not _is_msp_staff(request):
        raise PermissionDenied
    qs = Quote.objects.select_related('client_org', 'organization')
    qs = _quote_scope(request, qs)
    quote = get_object_or_404(qs, pk=pk)
    if not has_perm_for_org(request.user, quote.client_org_id, 'billing_send_invoices'):
        raise PermissionDenied("You don't have the 'billing_send_invoices' permission for this customer.")
    prior = qi.existing_invoice(quote)
    if prior is not None:
        messages.info(request, f'Invoice {prior.invoice_number} was already created from this quote.')
        return redirect('psa:invoice_detail', pk=prior.pk)
    if request.method == 'POST':
        try:
            inv, created = qi.create_invoice(quote, request.user, request.POST.getlist('line'))
        except qi.QuoteInvoiceError as exc:
            messages.error(request, str(exc))
            return redirect('psa:quote_invoice', pk=quote.pk)
        if created:
            messages.success(request, f'Draft invoice {inv.invoice_number} created from quote {quote.quote_number}. '
                                      'Review it before sending.')
        return redirect('psa:invoice_detail', pk=inv.pk)
    return render(request, 'psa/quote_invoice.html', {
        'quote': quote, 'rows': qi.line_rows(quote), 'refusal': qi.refusal(quote),
        'page_title': f'Create an invoice from quote {quote.quote_number}'})


@login_required
@require_form_write('billing_send_invoices')  # 117.42
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def quote_contract(request, pk):
    """Roadmap 70.1: review and create a draft billing contract from an
    accepted, signed quote's recurring lines (psa.quote_contracting). MSP
    staff with billing_send_invoices for the customer; one per quote."""
    from datetime import date as _date
    from accounts.permission_utils import has_perm_for_org
    from ..contract_terms import TERM_TYPES
    from .. import quote_contracting as qc
    if not _is_msp_staff(request):
        raise PermissionDenied
    qs = Quote.objects.select_related('client_org', 'organization')
    qs = _quote_scope(request, qs)
    quote = get_object_or_404(qs, pk=pk)
    if not has_perm_for_org(request.user, quote.client_org_id, 'billing_send_invoices'):
        raise PermissionDenied("You don't have the 'billing_send_invoices' permission for this customer.")
    prior = qc.existing_contract(quote)
    if prior is not None:
        messages.info(request, f'Billing contract "{prior.name}" was already created from this quote.')
        return redirect('psa:contract_detail', pk=prior.pk)
    if request.method == 'POST':
        try:
            start = _date.fromisoformat(request.POST.get('start_date') or '')
        except ValueError:
            messages.error(request, 'Enter a start date.')
            return redirect('psa:quote_contract', pk=quote.pk)
        try:
            bc, created = qc.create_contract(
                quote, request.user, request.POST.getlist('line'), start_date=start,
                term_type=request.POST.get('term_type', ''), term_months=request.POST.get('term_months'),
                auto_renew=request.POST.get('auto_renew') == 'on', name=request.POST.get('name', ''))
        except qc.QuoteContractError as exc:
            messages.error(request, str(exc))
            return redirect('psa:quote_contract', pk=quote.pk)
        if created:
            messages.success(request, f'Draft billing contract "{bc.name}" created from quote {quote.quote_number}. '
                                      'Review it; activating it needs the signed contract document.')
        return redirect('psa:contract_detail', pk=bc.pk)
    return render(request, 'psa/quote_contract.html', {
        'quote': quote, 'rows': qc.line_rows(quote), 'refusal': qc.refusal(quote), 'term_types': TERM_TYPES,
        'today': timezone.localdate(), 'page_title': f'Create a billing contract from quote {quote.quote_number}'})


# ---------------------------------------------------------------------------
# mock.patch('psa.views.<name>') compatibility (153.70)
# ---------------------------------------------------------------------------
# The views were one module, so patching psa.views.<name> replaced the name
# every view looked up. Each view module now looks names up in its own
# globals; rebinding a name on the package rebinds it in every view module
# that holds the same object, and restoring it (the end of the patch) puts
# the original back the same way. Plain imports and attribute reads are
# unaffected.
import sys as _sys  # noqa: E402
import types as _types  # noqa: E402

_VIEW_MODULES = (
    '_common',
    'tickets',
    'ticket_actions',
    'ticket_status',
    'canned_replies',
    'time_tracking',
    'kb',
    'approvals',
    'email_ingestion',
    'dispatch',
    'outsourcing',
    'customer_responses',
    'workspace',
)
_UNSET = object()


class _ViewsPackage(_types.ModuleType):
    def __setattr__(self, name, value):
        old = self.__dict__.get(name, _UNSET)
        super().__setattr__(name, value)
        if old is _UNSET or name.startswith('__'):
            return
        for module_name in _VIEW_MODULES:
            module = _sys.modules.get(f'{self.__name__}.{module_name}')
            if module is not None and module.__dict__.get(name, _UNSET) is old:
                setattr(module, name, value)


_sys.modules[__name__].__class__ = _ViewsPackage
