from django.urls import path

from . import billing_integrity_views, billing_queue_views, billing_usage_views, quote_cash_views, dispatch_views, workflow_charge_views, workflow_pending_views, ledger_views, reminders, requester_site_views, ticket_charges_views, views
from . import request_builder_views as _rb
from . import field_views
from .views import vendor_bills as _vb
from . import attention_views as _attention_views
from . import bulk_tickets as _bulk
from . import desk_views as _desk
from . import queues as _queues
from . import sla_calendar_views as _slacal

app_name = 'psa'

urlpatterns = [
    path('', views.ticket_list, name='ticket_list'),
    path('new/', views.ticket_create, name='ticket_create'),
    path('new/assets/', views.ticket_client_assets, name='ticket_client_assets'),
    path('settings/', views.psa_global_settings_view, name='settings'),
    # Roadmap 93.1 / 93.2: SLA working-hours calendars and the explicit recompute.
    path('settings/sla-calendars/', _slacal.calendar_list, name='sla_calendars'),
    path('settings/sla-calendars/new/', _slacal.calendar_new, name='sla_calendar_new'),
    path('settings/sla-calendars/<int:pk>/', _slacal.calendar_edit, name='sla_calendar_edit'),
    path('settings/sla-calendars/recompute/', _slacal.recompute, name='sla_recompute'),
    # Per-customer settings: native PSA opt-out and the customer portal.
    path('settings/client/', views.client_settings_view, name='client_settings'),
    # Phase 60.6: requesters' default ticket sites for the selected customer.
    path('requester-sites/', requester_site_views.requester_sites, name='requester_sites'),
    # Canned replies (Phase 2b)
    path('canned/', views.canned_reply_list, name='canned_reply_list'),
    path('canned/new/', views.canned_reply_create, name='canned_reply_create'),
    path('canned/<int:pk>/edit/', views.canned_reply_edit, name='canned_reply_edit'),
    # Service catalog (Phase 2c)
    path('catalog/', views.service_catalog, name='service_catalog'),
    path('catalog/new/', views.service_catalog_form, name='service_catalog_create'),
    path('catalog/<int:pk>/edit/', views.service_catalog_form, name='service_catalog_edit'),
    path('catalog/<int:pk>/approvers/', views.service_catalog_approvers, name='service_catalog_approvers'),
    # Portal request types + form builder (Phase 54.7).
    path('request-types/', _rb.request_type_list, name='request_type_list'),
    path('request-types/new/', _rb.request_type_new, name='request_type_new'),
    path('request-types/starters/', _rb.request_type_starters, name='request_type_starters'),
    path('request-types/report/', _rb.request_type_report, name='request_type_report'),
    path('request-types/<int:pk>/', _rb.request_type_builder, name='request_type_builder'),
    path('request-types/<int:pk>/preview/', _rb.request_type_preview, name='request_type_preview'),
    path('request-types/<int:pk>/routing-preview/', _rb.request_type_routing_preview,
         name='request_type_routing_preview'),
    path('request-types/<int:pk>/action/', _rb.request_type_action, name='request_type_action'),
    path('request-types/<int:pk>/move/', _rb.request_type_move, name='request_type_move'),
    path('t/<str:ticket_number>/request-answers/', _rb.ticket_request_answers_edit,
         name='ticket_request_answers_edit'),
    # Time entries
    # Phase 12: two-way secure messages.
    path('t/<str:ticket_number>/secure-replies/<int:pk>/reveal/', views.secure_reply_reveal,
         name='secure_reply_reveal'),
    path('secure-reply/<str:token>/', views.secure_reply_submit, name='secure_reply_submit'),
    path('t/<str:ticket_number>/timer/start/', views.timer_start, name='timer_start'),
    path('t/<str:ticket_number>/timer/stop/', views.timer_stop, name='timer_stop'),
    path('t/<str:ticket_number>/timer/state/', views.timer_state, name='timer_state'),
    path('t/<str:ticket_number>/time/manual/', views.time_entry_manual, name='time_entry_manual'),
    # Phase 101.5-101.7: Time & Charges, Add Item and the ticket billing summary.
    path('t/<str:ticket_number>/time/<int:entry_id>/update/', ticket_charges_views.time_entry_update,
         name='ticket_time_update'),
    path('t/<str:ticket_number>/time/<int:entry_id>/agreement/', ticket_charges_views.time_entry_agreement,
         name='ticket_time_agreement'),
    path('t/<str:ticket_number>/items/add/', ticket_charges_views.item_add, name='ticket_item_add'),
    path('t/<str:ticket_number>/items/<int:pk>/used/', ticket_charges_views.item_used, name='ticket_item_used'),
    path('t/<str:ticket_number>/items/<int:pk>/remove/', ticket_charges_views.item_remove,
         name='ticket_item_remove'),
    # Phase 102.9: customer approval of extra work.
    path('t/<str:ticket_number>/extra-work/request/', ticket_charges_views.extra_work_request,
         name='ticket_extra_work_request'),
    path('t/<str:ticket_number>/extra-work/<int:pk>/lines/', ticket_charges_views.extra_work_lines,
         name='ticket_extra_work_lines'),
    path('t/<str:ticket_number>/extra-work/<int:pk>/withdraw/', ticket_charges_views.extra_work_withdraw,
         name='ticket_extra_work_withdraw'),
    path('t/<str:ticket_number>/extra-work/<int:pk>/record/', ticket_charges_views.extra_work_record,
         name='ticket_extra_work_record'),
    path('t/<str:ticket_number>/billing/send/', ticket_charges_views.send_to_billing,
         name='ticket_send_to_billing'),
    path('t/<str:ticket_number>/charges/', ticket_charges_views.charges_review, name='ticket_charges_review'),
    path('t/<str:ticket_number>/charges.json', ticket_charges_views.charges_json, name='ticket_charges_json'),
    path('t/<str:ticket_number>/catalog.json', ticket_charges_views.catalog_json, name='ticket_catalog_json'),
    # Per-ticket
    path('t/<str:ticket_number>/context/', views.ticket_vault_context, name='ticket_vault_context'),
    path('t/<str:ticket_number>/comment/', views.ticket_post_comment, name='ticket_post_comment'),
    # Phase 21 v11 (v3.17.317): mobile dispatch routing — JSON helper
    path('t/<str:ticket_number>/route-urls/', views.ticket_route_urls,
         name='ticket_route_urls'),
    path('t/<str:ticket_number>/attach/', views.ticket_attach, name='ticket_attach'),
    path('t/<str:ticket_number>/action/', views.ticket_quick_action, name='ticket_quick_action'),
    path('t/<str:ticket_number>/watch/', views.ticket_watch_toggle, name='ticket_watch_toggle'),
    path('t/<str:ticket_number>/cc/', views.ticket_cc_update, name='ticket_cc_update'),
    path('t/<str:ticket_number>/reminders/add/', reminders.reminder_create, name='reminder_create'),
    path('t/<str:ticket_number>/followup/pause/', views.ticket_followup_pause, name='followup_pause'),
    path('reminders/<int:pk>/complete/', reminders.reminder_complete, name='reminder_complete'),
    path('reminders/<int:pk>/delete/', reminders.reminder_delete, name='reminder_delete'),
    path('t/<str:ticket_number>/merge/', views.ticket_merge, name='ticket_merge'),
    path('t/<str:ticket_number>/kb-link/', views.ticket_kb_link, name='ticket_kb_link'),
    path('t/<str:ticket_number>/kb-unlink/<int:link_pk>/', views.ticket_kb_unlink, name='ticket_kb_unlink'),
    path('t/<str:ticket_number>/workflow/launch/', views.ticket_launch_workflow, name='ticket_launch_workflow'),
    path('t/<str:ticket_number>/vendor-follow-up/', workflow_pending_views.ticket_vendor_follow_up,
         name='ticket_vendor_follow_up'),
    # Phase 7: outsourcing
    path('t/<str:ticket_number>/share/', views.ticket_share, name='ticket_share'),
    path('partners/webhook/<int:share_pk>/', views.ticket_partner_webhook, name='ticket_partner_webhook'),
    path('t/<str:ticket_number>/', views.ticket_detail, name='ticket_detail'),
    # Batch 2: read-only preview for the dashboard's Needs attention panel.
    path('t/<str:ticket_number>/preview/', _attention_views.ticket_preview, name='ticket_preview'),
    # Batch 3 (113.19-113.24): queues with counts, split workspace pane, bulk actions.
    path('queues/', _queues.ticket_queues, name='ticket_queues'),
    path('t/<str:ticket_number>/pane/', _desk.ticket_pane, name='ticket_pane'),
    path('t/<str:ticket_number>/changes/', _desk.ticket_changes, name='ticket_changes'),
    path('tickets/bulk/', _bulk.ticket_bulk, name='ticket_bulk'),
    # Phase 10.4: per-ticket email conversation panel.
    path('t/<str:ticket_number>/conversation/', views.ticket_conversation,
         name='ticket_conversation'),
    # Projects (Workstream 3)
    path('projects/', views.project_list, name='project_list'),
    path('projects/new/', views.project_form, name='project_create'),
    path('projects/<int:pk>/', views.project_detail, name='project_detail'),
    path('projects/<int:pk>/edit/', views.project_form, name='project_edit'),
    path('projects/<int:pk>/task/add/', views.project_task_add, name='project_task_add'),
    # Phase 35.1 (v3.17.548) — project templates.
    path('project-templates/', views.project_template_list, name='project_template_list'),
    path('project-templates/new/', views.project_template_create, name='project_template_create'),
    path('project-templates/<int:pk>/', views.project_template_detail, name='project_template_detail'),
    path('projects/<int:pk>/apply-template/', views.project_apply_template, name='project_apply_template'),
    path('project-task/<int:task_pk>/update/', views.project_task_update, name='project_task_update'),
    path('project-task/<int:task_pk>/delete/', views.project_task_delete, name='project_task_delete'),
    # Phase 35.6 (v3.17.555) — raise a draft invoice from a project.
    path('projects/<int:pk>/invoice/', views.project_generate_invoice, name='project_generate_invoice'),
    # Phase 35.5 (v3.17.554) — timeline / Gantt.
    path('projects/<int:pk>/timeline/', views.project_timeline, name='project_timeline'),
    path('project-task/<int:task_pk>/reschedule/', views.project_task_reschedule, name='project_task_reschedule'),
    path('project-task/<int:task_pk>/dependency/', views.project_task_dependency, name='project_task_dependency'),
    # Phase 35.4 (v3.17.550) — spawn a ticket from a task.
    path('project-task/<int:task_pk>/to-ticket/', views.project_task_to_ticket, name='project_task_to_ticket'),
    # Recurring tickets (preventive maintenance)
    path('recurring/', views.recurring_list, name='recurring_list'),
    path('recurring/new/', views.recurring_form, name='recurring_create'),
    path('recurring/<int:pk>/edit/', views.recurring_form, name='recurring_edit'),
    # Knowledge Base browser
    path('kb/', views.kb_browse, name='kb_browse'),
    path('kb/move/', views.kb_move_articles, name='kb_move_articles'),
    # Approvals
    path('approvals/', views.approval_list, name='approval_list'),
    path('approvals/<int:pk>/decide/', views.approval_decide, name='approval_decide'),
    # Phase 20 v6 (v3.17.274): approval audit trail
    path('approvals/<int:pk>/history/', views.approval_history,
         name='approval_history'),
    # Contracts (Workstream 5)
    path('contracts/', views.contract_list, name='contract_list'),
    path('contracts/new/', views.contract_form, name='contract_create'),
    path('contracts/<int:pk>/', views.contract_detail, name='contract_detail'),
    path('contracts/<int:pk>/edit/', views.contract_form, name='contract_edit'),
    path('contracts/<int:pk>/meters/new/', billing_usage_views.contract_meter_form, name='contract_meter_create'),
    path('contracts/<int:pk>/meters/<int:meter_id>/edit/', billing_usage_views.contract_meter_form,
         name='contract_meter_edit'),
    path('contracts/<int:pk>/ledger/', ledger_views.contract_ledger, name='contract_ledger'),
    path('contracts/<int:pk>/ledger/adjust/', ledger_views.contract_ledger_adjust, name='contract_ledger_adjust'),
    path('contracts/<int:pk>/ledger/block/', ledger_views.contract_ledger_block, name='contract_ledger_block'),
    path('time/<int:entry_id>/agreement/', ledger_views.time_entry_choose_agreement,
         name='time_entry_choose_agreement'),
    # Email ingestion
    path('email-configs/', views.email_config_list, name='email_config_list'),
    path('email-configs/new/', views.email_config_form, name='email_config_create'),
    path('email-configs/<int:pk>/edit/', views.email_config_form, name='email_config_edit'),
    # Issue #142 outbound — Graph readiness check + labeled test send.
    path('email-configs/<int:pk>/graph-readiness/', views.email_graph_readiness, name='email_graph_readiness'),
    path('email-configs/<int:pk>/graph-test-send/', views.email_graph_test_send, name='email_graph_test_send'),
    # Quotes / Estimates
    path('quotes/', views.quote_list, name='quote_list'),
    path('quotes/new/', views.quote_form, name='quote_create'),
    path('quotes/<int:pk>/', views.quote_detail, name='quote_detail'),
    path('quotes/<int:pk>/invoice/', views.quote_invoice, name='quote_invoice'),
    path('quotes/<int:pk>/contract/', views.quote_contract, name='quote_contract'),
    path('quotes/<int:pk>/edit/', views.quote_form, name='quote_edit'),
    path('quotes/<int:pk>/accept/', views.quote_accept, name='quote_accept'),
    path('quotes/<int:pk>/to-po/', views.quote_to_po, name='quote_to_po'),
    # Roadmap 103.2-103.7: options, approval gate, revisions, templates, signing, quote to cash.
    path('quotes/<int:pk>/options/', quote_cash_views.quote_options, name='quote_options'),
    path('quotes/<int:pk>/selection/', quote_cash_views.quote_selection, name='quote_selection'),
    path('quotes/<int:pk>/send-approval/', quote_cash_views.quote_request_send_approval,
         name='quote_request_send_approval'),
    path('quotes/<int:pk>/revise/', quote_cash_views.quote_revise, name='quote_revise'),
    path('quotes/<int:pk>/save-template/', quote_cash_views.quote_save_template, name='quote_save_template'),
    path('quotes/<int:pk>/signing-document/', quote_cash_views.quote_signing_document,
         name='quote_signing_document'),
    path('quotes/templates/', quote_cash_views.quote_templates, name='quote_templates'),
    path('quotes/to-cash/', quote_cash_views.quote_to_cash, name='quote_to_cash'),
    # Roadmap 104.2 / 104.3: payment schedules, deposits and change orders.
    path('billing/schedule/<str:kind>/<int:pk>/add/', quote_cash_views.schedule_add, name='schedule_add'),
    path('billing/schedule/item/<int:pk>/<str:action>/', quote_cash_views.schedule_action, name='schedule_action'),
    path('projects/<int:pk>/billing/', quote_cash_views.project_billing, name='project_billing'),
    path('change-orders/new/<str:kind>/<int:pk>/', quote_cash_views.change_order_create,
         name='change_order_create'),
    path('change-orders/<int:pk>/<str:action>/', quote_cash_views.change_order_action, name='change_order_action'),
    # Phase 20 v4 (v3.17.270): quote approval routing.
    path('quotes/<int:pk>/send-for-approval/', views.quote_send_for_approval,
         name='quote_send_for_approval'),
    # Expenses (per-ticket)
    path('t/<str:ticket_number>/expense/add/', views.ticket_expense_add, name='ticket_expense_add'),
    # Workflow rules (Workstream 9)
    path('rules/', views.workflow_rule_list, name='workflow_rule_list'),
    path('rules/new/', views.workflow_rule_form, name='workflow_rule_create'),
    path('rules/<int:pk>/edit/', views.workflow_rule_form, name='workflow_rule_edit'),
    path('rules/<int:pk>/delete/', views.workflow_rule_delete, name='workflow_rule_delete'),
    # Phase 14: visual flow of one rule / of every rule with its chains
    path('rules/<int:pk>/flow/', views.workflow_rule_flow, name='workflow_rule_flow'),
    path('rules/<int:pk>/dry-run/', views.workflow_rule_dry_run, name='workflow_rule_dry_run'),
    path('rules/flow/', views.workflow_rule_flow, name='workflow_rule_map'),
    # Roadmap 91.2 / 91.6–91.8: versions, per-customer overrides, waiting steps
    path('rules/<int:pk>/versions/', workflow_pending_views.workflow_rule_versions,
         name='workflow_rule_versions'),
    path('rules/<int:pk>/overrides/', workflow_pending_views.workflow_rule_overrides,
         name='workflow_rule_overrides'),
    path('rules/pending/<int:pk>/', workflow_pending_views.workflow_pending_action,
         name='workflow_pending_action'),
    # Roadmap 91.4: workflow charges above a rule's automatic limit
    path('rules/charge-approvals/', workflow_charge_views.workflow_charge_approvals,
         name='workflow_charge_approvals'),
    path('rules/charge-approvals/<int:pk>/decide/', workflow_charge_views.workflow_charge_decide,
         name='workflow_charge_decide'),
    # Phase 14 v9 (v3.17.288): workflow rule templates
    path('rules/templates/', views.workflow_template_list,
         name='workflow_template_list'),
    path('rules/templates/<int:pk>/instantiate/',
         views.workflow_template_instantiate,
         name='workflow_template_instantiate'),
    # Phase 14 v13 (v3.17.290): AI-assisted workflow suggestions
    path('rules/suggestions/', views.workflow_suggestion_list,
         name='workflow_suggestion_list'),
    path('rules/suggestions/<int:pk>/decide/',
         views.workflow_suggestion_decide,
         name='workflow_suggestion_decide'),
    # Dispatch board
    path('dispatch/', views.dispatch_board, name='dispatch_board'),
    path('dispatch/assign/', views.dispatch_assign, name='dispatch_assign'),
    path('dispatch/appointments/', dispatch_views.appointment_create, name='dispatch_appointment_create'),
    path('dispatch/appointments/<int:pk>/', dispatch_views.appointment_update, name='dispatch_appointment_update'),
    path('dispatch/appointments/<int:pk>/unschedule/', dispatch_views.appointment_unschedule,
         name='dispatch_appointment_unschedule'),
    path('dispatch/appointments/<int:pk>/undo/', dispatch_views.appointment_undo,
         name='dispatch_appointment_undo'),
    path('dispatch/changes/', views.dispatch_changes, name='dispatch_changes'),
    path('dispatch/prefs/', views.dispatch_prefs, name='dispatch_prefs'),
    path('dispatch/heatmap/', views.dispatch_heatmap, name='dispatch_heatmap'),
    path('dispatch/travel/<str:ticket_number>/', views.dispatch_travel, name='dispatch_travel'),
    # Invoices + payments (Workstream 5 billing)
    # Phase 36: per-cycle agreement billing review (approve / hold).
    path('billing-review/', views.billing_review, name='billing_review'),
    # Phase 102.6: recurring billing dry run, issues and the automatic billing switch.
    path('billing/recurring/', billing_queue_views.recurring_billing, name='recurring_billing'),
    # Phase 102.12-102.16: the before-posting review, stale counts, sync failures and reconciliation.
    path('billing/integrity/', billing_integrity_views.billing_integrity, name='billing_integrity'),
    # 92.2-92.4: usage counted independently of the invoice, and reviewed adjustments.
    path('billing/usage/', billing_usage_views.billing_usage, name='billing_usage'),
    path('billing/usage/snapshot/<int:pk>/', billing_usage_views.billing_usage_snapshot,
         name='billing_usage_snapshot'),
    path('billing/usage/count/<int:meter_id>/', billing_usage_views.billing_usage_count, name='billing_usage_count'),
    path('billing/usage/requests/<int:pk>/decide/', billing_usage_views.billing_usage_decide,
         name='billing_usage_decide'),
    path('billing/recurring/action/', billing_queue_views.recurring_billing_action,
         name='recurring_billing_action'),
    path('billing-review/invoices/<int:pk>/decide/', views.billing_review_decide,
         name='billing_review_decide'),
    # Phase 102.3: Ready for Billing queue actions (the queue is on the billing review page).
    path('billing-review/queue/totals/', views.billing_queue_totals, name='billing_queue_totals'),
    path('billing-review/queue/<int:org_id>/decide/', billing_queue_views.queue_decide,
         name='billing_queue_decide'),
    path('billing-review/queue/<int:org_id>/adjust/', billing_queue_views.queue_adjust,
         name='billing_queue_adjust'),
    path('billing-review/queue/<int:org_id>/draft/', billing_queue_views.queue_draft,
         name='billing_queue_draft'),
    # 113.9: Create draft (preview with every line and total) -> Confirm.
    path('billing-review/queue/<int:org_id>/draft/preview/', billing_queue_views.queue_draft_preview,
         name='billing_queue_draft_preview'),
    path('billing-review/queue/<int:org_id>/draft/confirm/', billing_queue_views.queue_draft_confirm,
         name='billing_queue_draft_confirm'),
    path('invoices/', views.invoice_list, name='invoice_list'),
    path('invoices/new/', views.invoice_form, name='invoice_create'),
    path('invoices/<int:pk>/', views.invoice_detail, name='invoice_detail'),
    path('invoices/<int:pk>/edit/', views.invoice_form, name='invoice_edit'),
    path('invoices/<int:pk>/payment/', views.payment_add, name='payment_add'),
    path('invoices/<int:pk>/push/', views.invoice_push_to_accounting, name='invoice_push_to_accounting'),
    # Phase 46 (v3.17.533) — job kit list on a ticket.
    path('t/<str:ticket_number>/kit/add/', views.ticket_kit_add,
         name='ticket_kit_add'),
    path('t/<str:ticket_number>/kit/<int:pk>/remove/', views.ticket_kit_remove,
         name='ticket_kit_remove'),
    path('t/<str:ticket_number>/kit/<int:pk>/packed/',
         views.ticket_kit_toggle_packed, name='ticket_kit_toggle_packed'),
    # Phase 36 v2: pre-invoice approval gate.
    path('invoices/<int:pk>/approve/', views.invoice_approve, name='invoice_approve'),
    path('invoices/<int:pk>/request-approval/', views.invoice_request_approval, name='invoice_request_approval'),
    # Phase 27 v3 (v3.17.264): credit-memo workflow.
    path('invoices/<int:pk>/credit-memo/', views.invoice_credit_memo,
         name='invoice_credit_memo'),
    path('invoices/<int:pk>/pdf/', views.invoice_pdf, name='invoice_pdf'),
    path('invoices/<int:pk>/email/', views.invoice_email, name='invoice_email'),
    path('invoices/from-ticket/<str:ticket_number>/', views.invoice_from_ticket, name='invoice_from_ticket'),
    # Quote PDF + email
    path('quotes/<int:pk>/pdf/', views.quote_pdf, name='quote_pdf'),
    path('quotes/<int:pk>/email/', views.quote_email, name='quote_email'),
    path('quotes/<int:pk>/signature/evidence/', views.quote_signature_evidence,
         name='quote_signature_evidence'),
    # Client account + charges + aging
    path('clients/<int:org_id>/account/', views.client_account, name='client_account'),
    path('clients/<int:org_id>/charge/', views.charge_add, name='charge_add'),
    path('clients/<int:org_id>/charge/invoice/', views.charge_invoice, name='charge_invoice'),
    path('clients/<int:org_id>/invite-portal/', views.portal_invite, name='portal_invite'),
    path('aging/', views.aging_report, name='aging_report'),
    # Phase 12 v1 — public CSAT response (token-authenticated, no login).
    path('csat/<str:token>/', views.csat_respond, name='csat_respond'),
    # Phase 25 v1 (v3.17.242) — Timesheet approval workflow.
    path('timesheet/', views.my_timesheet, name='my_timesheet'),
    path('timesheet/<int:year>/<int:week>/', views.my_timesheet, name='my_timesheet_iso'),
    path('timesheet-approvals/', views.timesheet_approval_queue, name='timesheet_approval_queue'),
    path('timesheet-approvals/<int:pk>/decide/', views.timesheet_decide, name='timesheet_decide'),
    # Phase 25 v2 (v3.17.249) — bulk decide + payroll CSV export.
    path('timesheet-approvals/bulk/', views.timesheet_bulk_decide, name='timesheet_bulk_decide'),
    path('timesheet-approvals/payroll-export/', views.timesheet_payroll_export, name='timesheet_payroll_export'),
    path('time-entries/<int:pk>/history/', views.time_entry_history, name='time_entry_history'),
    path('time-entries/<int:pk>/correct/', views.time_entry_correct, name='time_entry_correct'),

    # Procurement (Phase 4.1) — Purchase Requisitions
    path('requisitions/', views.requisition_list, name='requisition_list'),
    path('requisitions/new/', views.requisition_form, name='requisition_create'),
    path('requisitions/<int:pk>/', views.requisition_detail, name='requisition_detail'),
    path('requisitions/<int:pk>/edit/', views.requisition_form, name='requisition_edit'),
    path('requisitions/<int:pk>/submit/', views.requisition_submit, name='requisition_submit'),
    path('requisitions/<int:pk>/decide/', views.requisition_decide, name='requisition_decide'),
    path('requisitions/<int:pk>/convert/', views.requisition_to_po, name='requisition_to_po'),

    # Procurement (Phase 4.1) — Purchase Orders
    path('purchase-orders/', views.po_list, name='po_list'),
    path('purchase-orders/new/', views.po_form, name='po_create'),
    path('purchase-orders/<int:pk>/', views.po_detail, name='po_detail'),
    path('purchase-orders/<int:pk>/edit/', views.po_form, name='po_edit'),
    path('purchase-orders/<int:pk>/pdf/', views.po_pdf, name='po_pdf'),
    path('purchase-orders/<int:pk>/send/', views.po_send, name='po_send'),
    path('purchase-orders/<int:pk>/distributor/submit/', views.po_distributor_submit, name='po_distributor_submit'),
    path('purchase-orders/<int:pk>/distributor/<int:order_id>/refresh/', views.po_distributor_refresh,
         name='po_distributor_refresh'),
    path('purchase-orders/<int:pk>/distributor/<int:order_id>/cancel/', views.po_distributor_cancel,
         name='po_distributor_cancel'),

    # Procurement (Phase 4.2) — Receiving + back-orders
    path('purchase-orders/<int:pk>/receive/', views.po_receive, name='po_receive'),
    path('back-orders/', views.back_order_list, name='back_order_list'),
    path('back-orders/<int:pk>/cancel/', views.back_order_cancel, name='back_order_cancel'),

    # 73.7 — Vendor bills, three-way match, returns (RMA), received goods billed to the customer
    path('vendor-bills/', _vb.vendor_bill_list, name='vendor_bill_list'),
    path('vendor-bills/<int:pk>/', _vb.vendor_bill_detail, name='vendor_bill_detail'),
    path('vendor-bills/<int:pk>/edit/', _vb.vendor_bill_edit, name='vendor_bill_edit'),
    path('vendor-bills/<int:pk>/approve/', _vb.vendor_bill_approve, name='vendor_bill_approve'),
    path('vendor-bills/<int:pk>/void/', _vb.vendor_bill_void, name='vendor_bill_void'),
    path('vendor-bills/<int:pk>/push/', _vb.vendor_bill_push, name='vendor_bill_push'),
    path('vendor-bills/<int:pk>/apply-credit/', _vb.vendor_bill_apply_credit, name='vendor_bill_apply_credit'),
    path('purchase-orders/<int:po_pk>/bills/new/', _vb.vendor_bill_new, name='vendor_bill_new'),
    path('purchase-orders/<int:po_pk>/bills/import/', _vb.vendor_bill_import, name='vendor_bill_import'),
    path('purchase-orders/<int:po_pk>/returns/new/', _vb.vendor_rma_new, name='vendor_rma_new'),
    path('purchase-orders/<int:po_pk>/bill-customer/', _vb.po_bill_customer, name='po_bill_customer'),
    path('vendor-returns/<int:pk>/', _vb.vendor_rma_detail, name='vendor_rma_detail'),
    path('vendor-returns/<int:pk>/status/', _vb.vendor_rma_status, name='vendor_rma_status'),

    # Procurement (Phase 4.3) — Vendors
    path('vendors/', views.vendor_list, name='vendor_list'),
    path('vendors/new/', views.vendor_form, name='vendor_create'),
    path('vendors/<int:pk>/', views.vendor_detail, name='vendor_detail'),
    path('vendors/<int:pk>/edit/', views.vendor_form, name='vendor_edit'),

    # Change management (Phase 6.1) — CAB approval workflow
    path('changes/', views.change_request_list, name='change_request_list'),
    path('t/<str:ticket_number>/change/', views.change_request_detail, name='change_request_detail'),
    path('t/<str:ticket_number>/change/edit/', views.change_request_form, name='change_request_form'),
    path('t/<str:ticket_number>/change/submit/', views.change_request_submit, name='change_request_submit'),
    path('t/<str:ticket_number>/change/vote/', views.change_request_vote, name='change_request_vote'),
    path('t/<str:ticket_number>/change/implement/', views.change_request_implement, name='change_request_implement'),
    path('t/<str:ticket_number>/change/verify/', views.change_request_verify, name='change_request_verify'),
    path('t/<str:ticket_number>/change/fail/', views.change_request_fail, name='change_request_fail'),

    # Problem management (Phase 6.2) — RCA + recurring incidents
    path('problems/', views.problem_list, name='problem_list'),
    path('problems/new/', views.problem_form, name='problem_create'),
    path('problems/<int:pk>/', views.problem_detail, name='problem_detail'),
    path('problems/<int:pk>/edit/', views.problem_form, name='problem_edit'),
    path('problems/<int:pk>/link-ticket/', views.problem_link_ticket, name='problem_link_ticket'),
    path('problems/<int:pk>/unlink-ticket/<int:ticket_pk>/', views.problem_unlink_ticket, name='problem_unlink_ticket'),
    path('problems/<int:pk>/notes/', views.problem_add_note, name='problem_add_note'),
    path('problems/<int:pk>/advance/', views.problem_advance_status, name='problem_advance_status'),

    # Release management (Phase 6.3)
    path('releases/', views.release_list, name='release_list'),
    path('releases/new/', views.release_form, name='release_create'),
    path('releases/<int:pk>/', views.release_detail, name='release_detail'),
    path('releases/<int:pk>/edit/', views.release_form, name='release_edit'),
    path('releases/<int:pk>/add-change/', views.release_add_change, name='release_add_change'),
    path('releases/<int:pk>/remove-change/<int:change_pk>/', views.release_remove_change, name='release_remove_change'),
    path('releases/<int:pk>/freeze/', views.release_freeze, name='release_freeze'),
    path('releases/<int:pk>/complete/', views.release_complete, name='release_complete'),
    path('releases/<int:pk>/rollback/', views.release_rollback, name='release_rollback'),

    # Service catalog governance (Phase 6.3)
    path('catalog/<int:pk>/propose/', views.catalog_propose_change, name='catalog_propose_change'),
    path('catalog-changes/', views.catalog_change_list, name='catalog_change_list'),
    path('catalog-changes/<int:pk>/decide/', views.catalog_change_decide, name='catalog_change_decide'),
    # Technician workspace: my tickets, timers, waiting queues, approvals.
    path('my-work/', views.my_work, name='my_work'),
    path('opened-documents/', views.doc_view_notices, name='doc_view_notices'),

    # Ticket workspace — reply drafts, presence, closeout checklist, KB draft.
    path('t/<str:ticket_number>/draft/', views.ticket_draft, name='ticket_draft'),
    path('t/<str:ticket_number>/presence/', views.ticket_presence, name='ticket_presence'),
    path('t/<str:ticket_number>/checklist/add/', views.ticket_checklist_add, name='ticket_checklist_add'),
    path('t/<str:ticket_number>/checklist/<int:item_pk>/toggle/', views.ticket_checklist_toggle,
         name='ticket_checklist_toggle'),
    path('t/<str:ticket_number>/checklist/<int:item_pk>/delete/', views.ticket_checklist_delete,
         name='ticket_checklist_delete'),
    path('t/<str:ticket_number>/sign-off/', views.ticket_sign_off, name='ticket_sign_off'),
    # Phase 21.7: on-site completion signature (psa/field_views.py).
    path('t/<str:ticket_number>/signature/', field_views.ticket_signature_capture,
         name='ticket_signature_capture'),
    path('t/<str:ticket_number>/signature/remove/', field_views.ticket_signature_remove,
         name='ticket_signature_remove'),
    path('t/<str:ticket_number>/kb-draft/', views.ticket_kb_draft, name='ticket_kb_draft'),
]

# Settings → Modules: PSA parts that can be turned off on their own
# (core/feature_gates.py). Their routes 404 while off; PSA itself is checked
# in each view (psa.feature_flags).
from core.feature_gates import gate_patterns  # noqa: E402

gate_patterns(urlpatterns, 'projects_enabled', only={
    'project_list', 'project_create', 'project_detail', 'project_edit', 'project_task_add',
    'project_template_list', 'project_template_create', 'project_template_detail',
    'project_apply_template', 'project_task_update', 'project_task_delete',
    'project_generate_invoice', 'project_timeline', 'project_task_reschedule',
    'project_task_dependency', 'project_task_to_ticket', 'project_billing',
})
gate_patterns(urlpatterns, 'quotes_enabled', only={
    'quote_list', 'quote_create', 'quote_detail', 'quote_invoice', 'quote_contract', 'quote_edit', 'quote_accept', 'quote_to_po',
    'quote_send_for_approval', 'quote_pdf', 'quote_email', 'quote_signature_evidence',
    'quote_options', 'quote_selection', 'quote_request_send_approval', 'quote_revise', 'quote_save_template',
    'quote_signing_document', 'quote_templates', 'quote_to_cash',
})
gate_patterns(urlpatterns, 'change_management_enabled', only={
    'change_request_list', 'change_request_detail', 'change_request_form', 'change_request_submit',
    'change_request_vote', 'change_request_implement', 'change_request_verify', 'change_request_fail',
    'problem_list', 'problem_create', 'problem_detail', 'problem_edit', 'problem_link_ticket',
    'problem_unlink_ticket', 'problem_add_note', 'problem_advance_status',
    'release_list', 'release_create', 'release_detail', 'release_edit', 'release_add_change',
    'release_remove_change', 'release_freeze', 'release_complete', 'release_rollback',
})
gate_patterns(urlpatterns, 'procurement_enabled', only={
    'requisition_list', 'requisition_create', 'requisition_detail', 'requisition_edit',
    'requisition_submit', 'requisition_decide', 'requisition_to_po',
    'po_list', 'po_create', 'po_detail', 'po_edit', 'po_pdf', 'po_send', 'po_receive',
    'po_distributor_submit', 'po_distributor_refresh', 'po_distributor_cancel',
    'back_order_list', 'back_order_cancel', 'quote_to_po',
    'vendor_list', 'vendor_create', 'vendor_detail', 'vendor_edit',
})
# The staff-only global knowledge base (Knowledge Base browser).
gate_patterns(urlpatterns, 'global_kb_enabled', only={'kb_browse', 'kb_move_articles'})

# Field Mode (roadmap 21.1, 21.6, 21.9, 21.13, 21.14): site check-in / out,
# mileage, location consent, browser push (psa/field_mode.py).
from . import field_mode as _field_mode  # noqa: E402

urlpatterns += _field_mode.urlpatterns

# 21.1: ticket replies and internal notes queued offline (psa/offline_sync.py).
from . import offline_sync as _offline_sync  # noqa: E402

urlpatterns += _offline_sync.urlpatterns
