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
from core import csv_safe  # noqa: F401
from core.error_responses import public_error  # noqa: F401
import logging  # noqa: F401
from django.contrib import messages  # noqa: F401
from django.contrib.auth.decorators import login_required  # noqa: F401
from django.core.exceptions import PermissionDenied  # noqa: F401
from core.public_throttle import limited, throttled  # noqa: F401
from django.db import models  # noqa: F401
from django.http import Http404, JsonResponse, HttpResponseForbidden  # noqa: F401
from django.shortcuts import get_object_or_404, redirect, render  # noqa: F401
from django.urls import reverse  # noqa: F401
from django.utils import timezone  # noqa: F401
from django.views.decorators.http import require_http_methods  # noqa: F401
from audit.guard import audited_export  # noqa: F401
from audit.models import AuditLog  # noqa: F401
from core.decorators import WRITE_PERMS, require_admin, require_form_write, require_write  # noqa: F401
from core.permissions_policy import allow_browser_features  # noqa: F401
from core.safe_redirect import redirect_to_current_path, safe_post_next, safe_referer  # noqa: F401
from core.middleware import get_request_organization  # noqa: F401
from core.tenancy import get_scoped_object_or_404, scope_to_request, is_cross_tenant_user  # noqa: F401
from vault.models import Password  # noqa: F401
from inventory.models import InventoryItem, Tool  # noqa: F401
from ..feature_flags import is_psa_enabled_for_client, require_psa_enabled  # noqa: F401
from ..models import (  # noqa: F401
    CannedReply, ClientPSASettings, Contract, EmailIngestionConfig, Project, PSAApproval, Queue, Quote,
    QuoteLineItem, QuoteSignature, RecurringTicketSchedule, ServiceCatalogItem, Ticket, TicketAttachment,
    TicketComment, TicketExpense, TicketKBLink, TicketPriority, TicketStatus, TicketTimeEntry,
    TicketType, TicketWatcher,
)
from ..sla import DUE_DATE_FIELDS, hygiene_flags, recompute_for_priority_change, status_chip  # noqa: F401
from ..attachment_rules import attachment_problem  # noqa: F401
from ..visibility import (  # noqa: F401
    can_see_internal, is_msp_staff, msp_technicians, scope_staff_approvals, visible_attachments,
    visible_comments,
)
from integrations.settings_audit import audited_settings_view  # noqa: F401
import re as _re  # noqa: F401
from ..closeout import closeout_errors as _closeout_errors, requires_time as _closeout_requires_time  # noqa: F401
from accounts.permission_utils import require_perm, user_has_perm  # noqa: F401
import hashlib as _phase7_hashlib  # noqa: F401
import hmac as _phase7_hmac  # noqa: F401
import json as _phase7_json  # noqa: F401
import logging as _phase7_logging  # noqa: F401
import time as _phase7_time  # noqa: F401
from django.views.decorators.csrf import csrf_exempt  # noqa: F401

from ._common import (  # noqa: F401
    ATTACHMENT_MAX_BYTES, _can_assign, _client_ip, _customer_orgs, _django_staff_without_role,
    _eligible_assignees, _for_customer, _is_msp_staff, _may_see_margin, _member_org_ids, _org_perm,
    _quote_scope, _quotes_viewable, _require_org_perm, _require_quote_writer, _require_ticket_perm,
    _new_targets, _require_perm_at, _require_write_at, _scoped_ticket_for_write, _scoped_ticket_qs, _staff_or_403,
    _staff_reach, _usable_m365_connections, _wants_json, logger,
)
from .tickets import (  # noqa: F401
    STAFF_ONLY_TICKET_CONTEXT, _asset_for_ticket, _can_edit_request_answers, _filter_ticket_list,
    _order_ticket_list, _record_ai_draft_decision, _ticket_activity, _ticket_asset_context,
    _ticket_charges_context, _ticket_list_clients, _ticket_list_filter, _ticket_list_params,
    _ticket_page, _ticket_rmm_panel, _ticket_site_context, _visible_project_or_none,
    ticket_client_assets, ticket_conversation, ticket_create, ticket_detail, ticket_list,
    ticket_route_urls, ticket_vault_context,
)
from .settings import (  # noqa: F401
    _FOLLOWUP_INT_FIELDS, _RANKING_WEIGHT_FIELDS, _ranking_weight_rows, _save_followup_policy,
    _save_ranking_weights, psa_global_settings_view,
)
from .ticket_actions import (  # noqa: F401
    _MENTION_RE, _attach_as_step_evidence, _attach_return_url, _email_reply_to_requester,
    _extract_mentions, _notify_watchers, _process_mentions, _send_mention_email, _ticket_post_comment,
    _user_is_org_member, _withdraw_secure_note, ticket_attach, ticket_cc_update, ticket_followup_pause,
    ticket_merge, ticket_post_comment, ticket_watch_toggle,
)
from .customers import client_settings_view, portal_invite  # noqa: F401
from .ticket_status import (  # noqa: F401
    _closeout_refused_redirect, _closeout_transition, _ticket_quick_action, ticket_quick_action,
)
from .canned_replies import (  # noqa: F401
    _canned_reply_reach, canned_reply_create, canned_reply_edit, canned_reply_list,
)
from .time_tracking import (  # noqa: F401
    _can_see_time_entry_history, _choose_time_agreement, _may_approve_timesheets, _time_form_billing,
    _timer_done, _timer_payload, _week_bounds, my_timesheet, ticket_expense_add, time_entry_correct,
    time_entry_history, time_entry_manual, timer_start, timer_state, timer_stop,
    timesheet_approval_queue, timesheet_bulk_decide, timesheet_decide, timesheet_payroll_export,
)
from .catalog import (  # noqa: F401
    _CATALOG_GOVERNED_FIELDS, _catalog_admin_or_404, _catalog_item_or_404, _catalog_reach,
    _catalog_snapshot, catalog_change_decide, catalog_change_list, catalog_propose_change,
    service_catalog, service_catalog_approvers, service_catalog_form,
)
from .projects import (  # noqa: F401
    _timeline_rows, project_apply_template, project_detail, project_form, project_generate_invoice,
    project_list, project_task_add, project_task_delete, project_task_dependency,
    project_task_reschedule, project_task_to_ticket, project_task_update, project_template_create,
    project_template_detail, project_template_list, project_timeline,
)
from .recurring import recurring_form, recurring_list  # noqa: F401
from .kb import (  # noqa: F401
    _check_kb_perm, _flatten_categories, kb_browse, kb_move_articles, ticket_kb_link, ticket_kb_unlink,
)
from .approvals import _require_approvals_staff, approval_decide, approval_history, approval_list  # noqa: F401
from .contracts import (  # noqa: F401
    _CONTRACT_COMMERCIAL_KEYS, _CONTRACT_FORM_PERMS, _plans_for, _require_contract_writer,
    contract_detail, contract_form, contract_list,
)
from .email_ingestion import (  # noqa: F401
    email_config_form, email_config_list, email_graph_readiness, email_graph_test_send,
)
from .quotes import (  # noqa: F401
    _quote_apply_contract_terms, quote_accept, quote_contract, quote_detail, quote_form, quote_invoice,
    quote_list, quote_send_for_approval,
)
from .workflows import (  # noqa: F401
    RULE_RUNS_SHOWN, _dry_run_tickets, _may_set_charge_limit, _workflow_limit_fields,
    _workflow_manager_or_403, _workflow_rule_for_edit, _workflow_rule_form_render,
    ticket_launch_workflow, workflow_rule_delete, workflow_rule_dry_run, workflow_rule_flow,
    workflow_rule_form, workflow_rule_list, workflow_suggestion_decide, workflow_suggestion_list,
    workflow_template_instantiate, workflow_template_list,
)
from .dispatch import (  # noqa: F401
    _dispatch_conflicts, _dispatch_geo, _dispatch_priority_key, dispatch_assign, dispatch_board,
    dispatch_changes, dispatch_heatmap, dispatch_prefs, dispatch_travel,
)
from .invoices import (  # noqa: F401
    _INVOICE_LOCKED_STATUSES, _billing_review_contracts, _invoice_form_locked_post,
    _invoices_for_customer, _parse_decimal, _parse_line_decimal, _queue_accounting_change,
    _require_invoice_flag, _require_invoice_view, _sync_invoice_lines, _tc_queue, _ticket_billing_notes,
    aging_report, billing_queue_totals, billing_review, billing_review_decide, charge_add, charge_invoice, client_account,
    invoice_approve, invoice_credit_memo, invoice_detail, invoice_form, invoice_from_ticket,
    invoice_list, invoice_push_to_accounting, invoice_request_approval, payment_add,
)
from .documents import (  # noqa: F401
    doc_view_notices, invoice_email, invoice_pdf, quote_email, quote_pdf, quote_signature_evidence,
)
from .procurement import (  # noqa: F401
    _audit_distributor_order, _msp_staff_only, _po_for_request, _procurement_save_lines,
    _recompute_po_status, back_order_cancel, back_order_list, po_detail, po_distributor_cancel,
    po_distributor_refresh, po_distributor_submit, po_form, po_list, po_pdf, po_receive, po_send,
    quote_to_po, requisition_decide, requisition_detail, requisition_form, requisition_list,
    requisition_submit, requisition_to_po, vendor_detail, vendor_form, vendor_list,
)
from .changes import (  # noqa: F401
    _get_change_for_ticket, _itil_org_choices, _itil_rows, _scoped_change_request_qs,
    change_request_detail, change_request_fail, change_request_form, change_request_implement,
    change_request_list, change_request_submit, change_request_verify, change_request_vote,
)
from .problems import (  # noqa: F401
    _problem_org_choices, _scoped_problem_qs, problem_add_note, problem_advance_status, problem_detail,
    problem_form, problem_link_ticket, problem_list, problem_unlink_ticket,
)
from .releases import (  # noqa: F401
    _release_org_choices, _scoped_release_qs, release_add_change, release_complete, release_detail,
    release_form, release_freeze, release_list, release_remove_change, release_rollback,
)
from .outsourcing import (  # noqa: F401
    _phase7_log, _phase7_post_to_partner, _phase7_sign, _ticket_partner_apply, ticket_partner_webhook,
    ticket_share,
)
from .customer_responses import csat_respond, secure_reply_reveal, secure_reply_submit  # noqa: F401
from .workspace import (  # noqa: F401
    _DRAFT_MAX_CHARS, _checklist_progress, _display_name, _kb_draft_body, _kit_ticket,
    _ticket_workspace_context, _unique_document_slug, ticket_checklist_add, ticket_checklist_delete,
    ticket_checklist_toggle, ticket_draft, ticket_kb_draft, ticket_kit_add, ticket_kit_remove,
    ticket_kit_toggle_packed, ticket_presence, ticket_sign_off,
)
from .technician import MY_WORK_LIMIT, _my_work_appointments, _my_work_approvals, my_work  # noqa: F401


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
    'settings',
    'ticket_actions',
    'customers',
    'ticket_status',
    'canned_replies',
    'time_tracking',
    'catalog',
    'projects',
    'recurring',
    'kb',
    'approvals',
    'contracts',
    'email_ingestion',
    'quotes',
    'workflows',
    'dispatch',
    'invoices',
    'documents',
    'procurement',
    'changes',
    'problems',
    'releases',
    'outsourcing',
    'customer_responses',
    'workspace',
    'technician',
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
