"""153.70: psa/views.py became the psa.views package without changing what it offers.

* every name the module bound (its views and helpers, and the names it imported) is still an attribute of
  psa.views, and each view or helper is the object its own view module defines;
* mock.patch('psa.views.<name>') still reaches every view module that uses the name, as it did when the
  views shared one module's globals, and the end of the patch restores the original everywhere. The repo's
  tests patch get_request_organization, _check_kb_perm, recompute_for_priority_change, _ticket_page,
  _scoped_ticket_qs and _org_perm this way.
"""
import sys
from unittest import mock

from django.test import SimpleTestCase

import psa.views

# Names psa/views.py defined (functions, constants), as of 69be7e26d.
DEFINED = """
    logger ATTACHMENT_MAX_BYTES _is_msp_staff _member_org_ids _staff_reach _customer_orgs _for_customer
    _quote_scope _quotes_viewable _scoped_ticket_qs _org_perm _django_staff_without_role _require_org_perm
    _require_ticket_perm _may_see_margin _usable_m365_connections _require_quote_writer _ticket_list_params
    _ticket_list_filter _order_ticket_list _ticket_page ticket_list _filter_ticket_list _ticket_list_clients
    _record_ai_draft_decision _can_edit_request_answers ticket_detail _ticket_charges_context
    STAFF_ONLY_TICKET_CONTEXT ticket_conversation _visible_project_or_none ticket_create ticket_client_assets
    psa_global_settings_view _RANKING_WEIGHT_FIELDS _ranking_weight_rows _save_ranking_weights
    _FOLLOWUP_INT_FIELDS _save_followup_policy ticket_followup_pause client_settings_view ticket_vault_context
    _ticket_asset_context _ticket_site_context _ticket_rmm_panel _asset_for_ticket _client_ip
    _scoped_ticket_for_write ticket_post_comment _ticket_post_comment _ticket_activity _email_reply_to_requester
    _withdraw_secure_note _MENTION_RE _extract_mentions _process_mentions _user_is_org_member _can_assign
    _eligible_assignees _send_mention_email ticket_merge ticket_attach _attach_return_url
    _attach_as_step_evidence _closeout_transition _closeout_refused_redirect ticket_quick_action
    _ticket_quick_action _notify_watchers ticket_watch_toggle ticket_cc_update _canned_reply_reach
    canned_reply_list canned_reply_create canned_reply_edit _time_form_billing _choose_time_agreement
    _wants_json _timer_done _timer_payload timer_state timer_start timer_stop time_entry_manual service_catalog
    _catalog_admin_or_404 _catalog_reach _catalog_item_or_404 service_catalog_form service_catalog_approvers
    project_list project_form project_detail recurring_list recurring_form _check_kb_perm _flatten_categories
    kb_browse kb_move_articles ticket_kb_link ticket_kb_unlink _require_approvals_staff approval_list
    approval_decide approval_history contract_list _CONTRACT_COMMERCIAL_KEYS _CONTRACT_FORM_PERMS
    _require_contract_writer contract_form contract_detail _plans_for email_config_list email_config_form
    email_graph_readiness email_graph_test_send quote_list _quote_apply_contract_terms quote_form quote_accept
    ticket_route_urls quote_send_for_approval ticket_expense_add project_task_add project_task_update
    project_task_delete workflow_rule_list workflow_template_list workflow_template_instantiate
    workflow_suggestion_list workflow_suggestion_decide _workflow_manager_or_403 _workflow_rule_for_edit
    workflow_rule_form _workflow_rule_form_render _may_set_charge_limit _workflow_limit_fields
    workflow_rule_flow RULE_RUNS_SHOWN _dry_run_tickets workflow_rule_dry_run workflow_rule_delete
    _dispatch_priority_key _dispatch_conflicts _dispatch_geo dispatch_travel dispatch_board dispatch_changes
    dispatch_prefs invoice_list _invoices_for_customer _require_invoice_view _require_invoice_flag
    invoice_detail _queue_accounting_change _INVOICE_LOCKED_STATUSES _parse_decimal _parse_line_decimal
    _sync_invoice_lines _invoice_form_locked_post invoice_form _ticket_billing_notes invoice_from_ticket
    payment_add invoice_approve _tc_queue _billing_review_contracts billing_review billing_review_decide
    invoice_request_approval invoice_credit_memo invoice_push_to_accounting quote_pdf invoice_pdf quote_email
    invoice_email quote_detail quote_signature_evidence client_account charge_add charge_invoice aging_report
    ticket_launch_workflow portal_invite dispatch_assign dispatch_heatmap _msp_staff_only
    _procurement_save_lines requisition_list requisition_detail requisition_form requisition_submit
    requisition_decide requisition_to_po po_list po_detail po_form po_pdf po_send _po_for_request
    _audit_distributor_order po_distributor_submit po_distributor_refresh po_distributor_cancel
    _recompute_po_status po_receive back_order_list back_order_cancel vendor_list vendor_detail vendor_form
    quote_to_po _itil_rows _itil_org_choices _scoped_change_request_qs _get_change_for_ticket
    change_request_list change_request_detail change_request_form change_request_submit change_request_vote
    change_request_implement change_request_verify change_request_fail _scoped_problem_qs _problem_org_choices
    problem_list problem_form problem_detail problem_link_ticket problem_unlink_ticket problem_add_note
    problem_advance_status _scoped_release_qs _release_org_choices release_list release_form release_detail
    release_add_change release_remove_change release_freeze release_complete release_rollback
    _CATALOG_GOVERNED_FIELDS _catalog_snapshot catalog_propose_change catalog_change_list catalog_change_decide
    _phase7_log _phase7_sign _phase7_post_to_partner ticket_share ticket_partner_webhook _ticket_partner_apply
    csat_respond _week_bounds my_timesheet timesheet_approval_queue timesheet_decide timesheet_bulk_decide
    _may_approve_timesheets _can_see_time_entry_history time_entry_history time_entry_correct
    timesheet_payroll_export _kit_ticket ticket_kit_add ticket_kit_remove ticket_kit_toggle_packed
    project_template_list project_template_detail project_template_create project_apply_template
    project_task_to_ticket _timeline_rows project_timeline project_task_reschedule project_task_dependency
    project_generate_invoice MY_WORK_LIMIT _my_work_approvals _my_work_appointments my_work _DRAFT_MAX_CHARS
    _display_name _ticket_workspace_context _checklist_progress _staff_or_403 ticket_draft ticket_presence
    ticket_checklist_add ticket_checklist_toggle ticket_checklist_delete ticket_sign_off _unique_document_slug
    _kb_draft_body ticket_kb_draft secure_reply_reveal secure_reply_submit doc_view_notices quote_invoice
    quote_contract
""".split()

# Names psa/views.py imported at module level (also reachable as psa.views.<name>).
IMPORTED = """
    csv_safe public_error logging messages login_required PermissionDenied limited throttled models Http404
    JsonResponse get_object_or_404 redirect render reverse timezone require_http_methods audited_export AuditLog
    WRITE_PERMS require_admin require_form_write require_write allow_browser_features redirect_to_current_path
    safe_post_next safe_referer get_request_organization get_scoped_object_or_404 scope_to_request Password
    InventoryItem Tool is_psa_enabled_for_client require_psa_enabled CannedReply ClientPSASettings Contract
    EmailIngestionConfig Project PSAApproval Queue Quote QuoteLineItem QuoteSignature RecurringTicketSchedule
    ServiceCatalogItem Ticket TicketAttachment TicketComment TicketExpense TicketKBLink TicketPriority
    TicketStatus TicketTimeEntry TicketType TicketWatcher DUE_DATE_FIELDS hygiene_flags
    recompute_for_priority_change status_chip attachment_problem can_see_internal is_msp_staff msp_technicians
    scope_staff_approvals visible_attachments visible_comments is_cross_tenant_user audited_settings_view _re
    _closeout_errors _closeout_requires_time require_perm user_has_perm _phase7_hashlib _phase7_hmac
    _phase7_json _phase7_logging _phase7_time HttpResponseForbidden csrf_exempt
""".split()

PATCHED_IN_TESTS = ('get_request_organization', '_check_kb_perm', 'recompute_for_priority_change', '_ticket_page',
                    '_scoped_ticket_qs', '_org_perm')


def _view_modules():
    return [sys.modules[f'psa.views.{name}'] for name in psa.views._VIEW_MODULES]


class ViewsPackageNamespaceTests(SimpleTestCase):
    def test_every_old_name_is_still_there(self):
        missing = [n for n in DEFINED + IMPORTED if not hasattr(psa.views, n)]
        self.assertEqual(missing, [])
        self.assertEqual(len(DEFINED), 302)
        self.assertEqual(len(IMPORTED), 82)

    def test_defined_names_are_their_modules_objects(self):
        for name in DEFINED:
            value = getattr(psa.views, name)
            owners = [m for m in _view_modules() if name in vars(m)] or [psa.views]
            with self.subTest(name=name):
                for module in owners:
                    self.assertIs(vars(module)[name], value)
                if callable(value) and hasattr(value, '__module__'):
                    self.assertTrue(value.__module__ == 'psa.views' or value.__module__.startswith('psa.views.'),
                                    value.__module__)


class PatchTargetTests(SimpleTestCase):
    def test_patching_the_package_reaches_the_view_modules(self):
        for name in PATCHED_IN_TESTS + ('_staff_or_403', 'logger', 'render'):
            original = getattr(psa.views, name)
            holders = [m for m in _view_modules() if vars(m).get(name) is original]
            with self.subTest(name=name):
                with mock.patch(f'psa.views.{name}') as fake:
                    self.assertIs(getattr(psa.views, name), fake)
                    for module in holders:
                        self.assertIs(vars(module)[name], fake, module.__name__)
                self.assertIs(getattr(psa.views, name), original)
                for module in holders:
                    self.assertIs(vars(module)[name], original, module.__name__)

    def test_patch_object_works_the_same_way(self):
        original = psa.views._scoped_ticket_qs
        holders = [m for m in _view_modules() if vars(m).get('_scoped_ticket_qs') is original]
        self.assertTrue(holders)
        with mock.patch.object(psa.views, '_scoped_ticket_qs') as fake:
            self.assertTrue(all(vars(m)['_scoped_ticket_qs'] is fake for m in holders))
        self.assertTrue(all(vars(m)['_scoped_ticket_qs'] is original for m in holders))

    def test_a_module_with_its_own_object_is_left_alone(self):
        module = _view_modules()[0]
        sentinel = object()
        with mock.patch.object(module, '_staff_or_403', sentinel):
            with mock.patch('psa.views._staff_or_403') as fake:
                self.assertIs(vars(module)['_staff_or_403'], sentinel)
                self.assertIs(psa.views._staff_or_403, fake)


class AuthorizationInventoryResolutionTests(SimpleTestCase):
    """The authorization inventory (core.authz_inventory) follows the helpers a view calls by resolving their
    names; inside psa.views it resolves through the package too, as it did when the views were one module."""

    def test_names_resolve_through_the_package(self):
        from accounts.permission_utils import user_has_perm
        from core.authz_inventory import detector, registry
        self.assertIn('psa.views', registry.SPLIT_MODULES)
        helper = psa.views._check_kb_perm
        self.assertNotIn('user_has_perm', helper.__globals__)   # imported inside the function
        self.assertIs(detector._resolution_namespace(helper)['user_has_perm'], user_has_perm)

    def test_other_modules_resolve_through_their_own_globals_only(self):
        from core.authz_inventory import detector
        from psa import dispatch
        fn = next(v for v in vars(dispatch).values()
                  if getattr(v, '__module__', '') == dispatch.__name__ and hasattr(v, '__globals__'))
        self.assertIs(detector._resolution_namespace(fn), fn.__globals__)
