"""Customer portal URLs — kept off the main staff /psa/ path for clarity."""
from django.urls import path

from . import views

app_name = 'portal'

# Phase 40.5 (v3.17.543) — the client-facing status page. The view lives in
# `statuspage` with the models it reads; `portal_required` is applied here so
# it inherits the portal's rules rather than reimplementing them.
from statuspage.views import portal_status as _status_view  # noqa: E402
from health_score.portal_views import portal_health as _health_view  # noqa: E402
from . import request_views as _request_views  # noqa: E402
from . import agreement_views as _agreement_views  # noqa: E402
# Pulse checks (service-feedback surveys). Each view 404s while they are off.
from pulse import portal_views as _pulse_views  # noqa: E402
# Billing: invoices, online payment, receipts, autopay (billing contacts only).
from payments import portal_views as _billing_views  # noqa: E402
from pricing.portal_views import services as _services_view  # noqa: E402
# Office editor for ticket attachments (62.6); off unless the customer's Office policy allows it.
from . import office_views as _office_views  # noqa: E402
# Customer 360 profile sections in the portal (116.26).
from customer360 import portal_exposure as _c360_portal  # noqa: E402
# Threat & Exposure in the portal: the customer risk summary (118.16; 404 unless customer-facing
# visibility is on) and customer questionnaires (118.15; 404 unless switched on).
from threat_exposure import portal_views as _te_portal  # noqa: E402
from crypto_security import portal as _crypto_portal  # noqa: E402
from threat_exposure import views_reports as _te_reports  # noqa: E402
from threat_exposure import views_ti_workflows as _te_wf  # noqa: E402  (119.28)
# Co-managed IT pages (77.10): 404 unless co-managed access is on for the customer.
from . import comanaged_views as _cm_views  # noqa: E402
# 89.2: published consolidated business reviews; 77.1: the portal dashboard.
from reports import business_review_views as _br_views  # noqa: E402
from . import dashboard as _dashboard  # noqa: E402
from backup_monitoring import portal_views as _bm_portal

urlpatterns = [
    path('files/<int:pk>/open/', _office_views.office_open, name='office_open'),
    path('files/edit/<uuid:session_id>/', _office_views.office_editor, name='office_editor'),
    path('files/edit/<uuid:session_id>/close/', _office_views.office_close, name='office_close'),
    path('', views.ticket_list, name='ticket_list'),
    path('home/', views.portal_required(_dashboard.home), name='home'),
    path('business-reviews/', views.portal_required(_br_views.portal_reviews), name='business_reviews'),
    path('business-reviews/<int:pk>/', views.portal_required(_br_views.portal_review), name='business_review'),
    path('business-reviews/<int:pk>/pdf/', views.portal_required(_br_views.portal_review_pdf),
         name='business_review_pdf'),
    path('status/', views.portal_required(_status_view), name='status'),
    # Roadmap 78.6: the customer's own health summary (404 unless switched on).
    path('health/', views.portal_required(_health_view), name='health'),
    # v3.17.232 — Phase 12 portal announcements (per-session dismissal).
    path('announcement/<int:pk>/dismiss/',
         views.announcement_dismiss, name='announcement_dismiss'),
    path('new/', views.ticket_create, name='ticket_create'),
    path('t/<str:ticket_number>/', views.ticket_detail, name='ticket_detail'),
    path('t/<str:ticket_number>/reply/', views.post_reply, name='post_reply'),
    # Phase 12: secure (encrypted, never e-mailed) reply.
    path('t/<str:ticket_number>/secure-reply/', views.secure_reply, name='secure_reply'),
    # v3.17.235 — Phase 12: portal user "I care about this too" vote.
    path('t/<str:ticket_number>/vote/', views.ticket_vote, name='ticket_vote'),
    # v3.17.236 — Phase 12: portal user escalation.
    path('t/<str:ticket_number>/escalate/', views.ticket_escalate, name='ticket_escalate'),
    # Customer-facing quote signing — public, opaque token, no login required.
    path('quote/<str:token>/sign/', views.quote_sign, name='quote_sign'),
    path('quote/<str:token>/seen/', views.quote_seen, name='quote_seen'),
    # 104.3: change orders (approve on the Approvals page, dispute here).
    path('change-orders/', views.change_orders, name='change_orders'),
    path('invoice/<str:token>/', views.invoice_public, name='invoice_public'),
    path('invoice/<str:token>/pdf/', views.invoice_public_pdf, name='invoice_public_pdf'),
    path('invoice/<str:token>/seen/', views.invoice_public_seen, name='invoice_public_seen'),
    # Knowledge base for portal users
    path('kb/', views.kb_list, name='kb_list'),
    path('kb/<slug:slug>/', views.kb_detail, name='kb_detail'),
    path('kb/<slug:slug>/download/', views.kb_download, name='kb_download'),
    # Vault access for portal users
    path('vault/', views.vault_list, name='vault_list'),
    path('vault/<int:pk>/reveal/', views.vault_reveal, name='vault_reveal'),
    # Org admin — manage which users in this org see which org-admin-managed items
    path('vault/admin/', views.org_admin_vault, name='org_admin_vault'),
    path('vault/admin/<int:pk>/', views.org_admin_vault_item, name='org_admin_vault_item'),
    # v3.17.233 — portal user notification preferences.
    path('preferences/', views.preferences, name='preferences'),
    # v3.17.239 — Phase 12 customer approval workflows.
    path('approvals/', views.approvals_list, name='approvals_list'),
    path('approvals/<int:pk>/decide/', views.approval_decide, name='approval_decide'),
    # Guided service requests ("Request a service").
    path('requests/', _request_views.request_catalog, name='request_catalog'),
    path('requests/<slug:slug>/', _request_views.request_form, name='request_form'),
    path('requests/<slug:slug>/kb/', _request_views.request_kb_suggest,
         name='request_kb_suggest'),
    path('requests/<slug:slug>/lookup/<str:key>/', _request_views.request_lookup,
         name='request_lookup'),
    # Version-specific agreements: MSAs, SOWs, policy acknowledgments.
    path('agreements/', _agreement_views.agreement_list, name='agreement_list'),
    path('agreements/<int:pk>/', _agreement_views.agreement_detail, name='agreement_detail'),
    path('agreements/evidence/<int:pk>/', _agreement_views.agreement_evidence, name='agreement_evidence'),
    path('agreements/revisions/<int:pk>/file/', _agreement_views.agreement_file, name='agreement_file'),
    # Signed, no-login link in reminder e-mails: stop reminders for one agreement.
    path('agreements/reminders/unsubscribe/<str:token>/', _agreement_views.agreement_reminder_unsubscribe,
         name='agreement_reminder_unsubscribe'),
    # Pulse checks: the portal user's own feedback requests, and the
    # no-login e-mailed link (one response, single use) and opt-out link.
    path('feedback/', _pulse_views.feedback, name='pulse_feedback'),
    path('feedback/<int:pk>/', _pulse_views.answer, name='pulse_answer'),
    path('feedback/r/<str:token>/', _pulse_views.respond, name='pulse_respond'),
    path('feedback/opt-out/<str:token>/', _pulse_views.opt_out, name='pulse_opt_out'),
    # Billing (portal_billing_contact): invoices, Pay now, receipts, autopay.
    path('billing/', _billing_views.billing_home, name='billing_home'),
    # Roadmap 75.2: plans, agreements and backup status (billing contacts only).
    path('billing/services/', _services_view, name='billing_services'),
    path('billing/invoices/<int:pk>/', _billing_views.invoice_detail, name='billing_invoice'),
    path('billing/invoices/<int:pk>/pay/', _billing_views.invoice_pay, name='billing_invoice_pay'),
    path('billing/invoices/<int:pk>/seen/', _billing_views.invoice_seen, name='billing_invoice_seen'),
    path('billing/payments/<int:pk>/return/', _billing_views.pay_return, name='billing_pay_return'),
    path('billing/payments/<int:pk>/cancel/', _billing_views.pay_cancel, name='billing_pay_cancel'),
    path('billing/receipts/<int:pk>/', _billing_views.receipt, name='billing_receipt'),
    path('billing/methods/', _billing_views.methods, name='billing_methods'),
    path('billing/methods/add/', _billing_views.method_add, name='billing_method_add'),
    path('billing/methods/<int:pk>/', _billing_views.method_action, name='billing_method_action'),
    path('billing/setup/<int:pk>/return/', _billing_views.setup_return, name='billing_setup_return'),
    # Customer 360 profile sections the customer may see (116.26; 404 unless
    # switched on for the customer).
    path('profile/', views.portal_required(_c360_portal.portal_profile), name='c360_profile'),
    path('security-risk/', views.portal_required(_te_portal.portal_risk), name='te_risk'),
    # 118.23: released customer-facing Threat & Exposure reports.
    path('security-risk/reports/', views.portal_required(_te_reports.portal_reports), name='te_reports'),
    path('security-risk/advisories/', views.portal_required(_te_wf.portal_intel), name='te_intel'),  # 119.28
    path('security-risk/reports/<int:pk>/', views.portal_required(_te_reports.portal_report), name='te_report'),
    path('security-risk/reports/<int:pk>/pdf/', views.portal_required(_te_reports.portal_report_pdf),
         name='te_report_pdf'),
    # 158: Cryptographic Security, 404 unless customer visibility is on.
    path('encryption/', views.portal_required(_crypto_portal.home), name='crypto_home'),
    path('encryption/reports/<int:pk>/', views.portal_required(_crypto_portal.report), name='crypto_report'),
    path('encryption/reports/<int:pk>/pdf/', views.portal_required(_crypto_portal.report_pdf), name='crypto_report_pdf'),
    path('encryption/questions/<int:pk>/', views.portal_required(_crypto_portal.question), name='crypto_question'),
    path('encryption/questions/<int:pk>/answer/', views.portal_required(_crypto_portal.question_answer),
         name='crypto_question_answer'),
    path('profile/contacts/<int:contact_id>/confirm/', views.portal_required(_c360_portal.portal_contact_confirm),
         name='c360_contact_confirm'),
    path('profile/send/', views.portal_required(_c360_portal.portal_submit), name='c360_submit'),
    path('security-questionnaires/', views.portal_required(_te_portal.portal_questionnaires),
         name='threat_questionnaires'),
    path('security-questionnaires/<int:pk>/', views.portal_required(_te_portal.portal_questionnaire),
         name='threat_questionnaire'),
    # 118.22: risk decisions addressed to the portal user for acknowledgement.
    path('risk-decisions/', views.portal_required(_te_portal.portal_decisions), name='threat_decisions'),
    path('risk-decisions/<int:pk>/', views.portal_required(_te_portal.portal_decision), name='threat_decision'),
    # 77.10: co-managed IT — the customer's assets and documentation.
    path('co-managed/assets/', _cm_views.asset_list, name='comanaged_asset_list'),
    path('co-managed/assets/new/', _cm_views.asset_create, name='comanaged_asset_create'),
    path('co-managed/assets/<int:pk>/', _cm_views.asset_detail, name='comanaged_asset_detail'),
    path('co-managed/assets/<int:pk>/edit/', _cm_views.asset_edit, name='comanaged_asset_edit'),
    path('co-managed/docs/', _cm_views.doc_list, name='comanaged_doc_list'),
    path('co-managed/docs/new/', _cm_views.doc_create, name='comanaged_doc_create'),
    path('co-managed/docs/<int:pk>/', _cm_views.doc_detail, name='comanaged_doc_detail'),
    path('co-managed/docs/<int:pk>/edit/', _cm_views.doc_edit, name='comanaged_doc_edit'),
    # 74.11 / 77.8: recovery report and restore requests (off unless switched on per customer).
    path('backups/', views.portal_required(_bm_portal.portal_recovery_report), name='backup_recovery'),
    path('backups/restore/', views.portal_required(_bm_portal.portal_restore_request),
         name='backup_restore_request'),
    # Customer switcher for users who belong to several customers.
    path('switch/', views.switch_customer, name='switch_customer'),
]

# Settings → Modules (core/feature_gates.py): the customer status page 404s
# while Status pages is off.
from core.feature_gates import gate_patterns  # noqa: E402

gate_patterns(urlpatterns, 'status_pages_enabled', only={'status'})
gate_patterns(urlpatterns, 'client_health_enabled', only={'health'})
