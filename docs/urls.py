"""
Docs URL configuration
"""
from django.urls import path
from . import agreement_views, views
from .views import sharing

app_name = 'docs'

urlpatterns = [
    path('', views.document_list, name='document_list'),
    path('create/', views.document_create, name='document_create'),
    path('upload/', views.document_upload, name='document_upload'),
    # Issue #140 — import DOCX/PDF/TXT/MD as editable docs + optional AI review.
    path('import/', views.document_import, name='document_import'),
    path('ai/review-import/', views.ai_review_import, name='ai_review_import'),
    # 117.65 OPTIONAL AI: the review result is a draft to compare and accept.
    path('ai/drafts/<int:pk>/', views.ai_draft_review, name='ai_draft_review'),
    path('ai/drafts/<int:pk>/accept/', views.ai_draft_accept, name='ai_draft_accept'),
    path('ai/drafts/<int:pk>/discard/', views.ai_draft_discard, name='ai_draft_discard'),
    # Issue #144 — export docs back out as Markdown / print-ready HTML / DOCX / PDF.
    # Bulk archive first: two literal segments, so it can never shadow a slug.
    path('export/<str:fmt>/', views.document_export_bulk, name='document_export_bulk'),
    # Phase 22 v1 (v3.17.245) — review queue + mark-reviewed.
    path('review-queue/', views.kb_review_queue, name='kb_review_queue'),
    path('<slug:slug>/mark-reviewed/', views.kb_mark_reviewed, name='kb_mark_reviewed'),
    # Phase 22 v2 (v3.17.250) — editorial approval queue.
    path('approval-queue/', views.kb_approval_queue, name='kb_approval_queue'),
    path('<slug:slug>/approve/', views.kb_approve, name='kb_approve'),
    path('<slug:slug>/reject/', views.kb_reject, name='kb_reject'),
    path('<slug:slug>/submit-for-review/', views.kb_submit_for_review, name='kb_submit_for_review'),
    # Document lifecycle: version history, archive, drafts, template lineage,
    # analytics. Multi-segment / id-prefixed paths so no existing document
    # slug (e.g. a doc titled "Archived") is shadowed.
    path('lifecycle/archived/', views.document_archived_list, name='document_archived_list'),
    path('lifecycle/drafts/', views.document_drafts_list, name='document_drafts_list'),
    path('lifecycle/analytics/', views.kb_analytics, name='kb_analytics'),
    # Version-specific agreements: MSAs, SOWs, policy acknowledgments.
    path('lifecycle/agreements/', agreement_views.agreement_list, name='agreement_list'),
    path('lifecycle/agreements/evidence/<int:pk>/', agreement_views.signature_evidence,
         name='agreement_evidence'),
    path('lifecycle/agreements/revisions/<int:pk>/', agreement_views.revision_view, name='agreement_revision'),
    path('lifecycle/agreements/revisions/<int:pk>/<str:fmt>/', agreement_views.revision_snapshot,
         name='agreement_revision_snapshot'),
    path('id/<int:pk>/agreement/', agreement_views.agreement_manage, name='agreement_manage'),
    path('id/<int:pk>/versions/', views.document_versions, name='document_versions'),
    path('id/<int:pk>/versions/<int:number>/', views.document_version_detail, name='document_version_detail'),
    path('id/<int:pk>/versions/<int:number>/diff/', views.document_version_diff, name='document_version_diff'),
    path('id/<int:pk>/versions/<int:number>/restore/', views.document_version_restore, name='document_version_restore'),
    # 107.2: share links and file attachments of a document.
    path('id/<int:pk>/share/', sharing.document_shares, name='document_shares'),
    path('id/<int:pk>/share/<int:link_id>/revoke/', sharing.document_share_revoke, name='document_share_revoke'),
    path('id/<int:pk>/attachments/upload/', sharing.document_attachment_upload, name='document_attachment_upload'),
    path('id/<int:pk>/attachments/<int:attachment_id>/delete/', sharing.document_attachment_delete,
         name='document_attachment_delete'),
    path('id/<int:pk>/unarchive/', views.document_unarchive, name='document_unarchive'),
    path('templates/<int:pk>/documents/', views.template_documents, name='template_documents'),
    path('templates/<int:pk>/documents/<int:doc_pk>/diff/', views.template_document_diff, name='template_document_diff'),
    path('templates/<int:pk>/documents/<int:doc_pk>/mark-reviewed/', views.template_document_mark_reviewed, name='template_document_mark_reviewed'),
    path('templates/', views.template_list, name='template_list'),
    path('templates/create/', views.template_create, name='template_create'),
    path('templates/<int:pk>/edit/', views.template_edit, name='template_edit'),
    path('templates/<int:pk>/delete/', views.template_delete, name='template_delete'),
    path('kb/', views.global_kb_list, name='global_kb_list'),
    path('kb/create/', views.global_kb_create, name='global_kb_create'),
    path('kb/portal-visibility/', views.global_kb_portal_bulk, name='global_kb_portal_bulk'),
    path('kb/audience/', views.global_kb_bulk_audience, name='global_kb_bulk_audience'),
    path('bulk/make-global/', views.document_bulk_make_global, name='document_bulk_make_global'),
    path('customer-groups/', views.customer_group_list, name='customer_group_list'),
    path('customer-groups/new/', views.customer_group_edit, name='customer_group_create'),
    path('customer-groups/<int:pk>/edit/', views.customer_group_edit, name='customer_group_edit'),
    path('customer-groups/<int:pk>/delete/', views.customer_group_delete, name='customer_group_delete'),
    path('kb/<slug:slug>/', views.global_kb_detail, name='global_kb_detail'),
    path('kb/<slug:slug>/edit/', views.global_kb_edit, name='global_kb_edit'),
    path('kb/<slug:slug>/delete/', views.global_kb_delete, name='global_kb_delete'),
    path('kb/<slug:slug>/export/<str:fmt>/', views.global_kb_export, name='global_kb_export'),

    # Categories
    path('categories/', views.category_list, name='category_list'),
    path('categories/create/', views.category_create, name='category_create'),
    path('categories/<int:pk>/edit/', views.category_edit, name='category_edit'),
    path('categories/<int:pk>/delete/', views.category_delete, name='category_delete'),

    # Diagrams
    path('diagrams/', views.diagram_list, name='diagram_list'),
    path('diagrams/create/', views.diagram_create, name='diagram_create'),
    path('diagrams/templates/', views.diagram_template_list, name='diagram_template_list'),
    path('diagrams/templates/create/', views.diagram_template_create, name='diagram_template_create'),
    path('diagrams/templates/<int:pk>/edit/', views.diagram_template_edit, name='diagram_template_edit'),
    path('diagrams/templates/<int:pk>/delete/', views.diagram_template_delete, name='diagram_template_delete'),
    path('diagrams/<slug:slug>/', views.diagram_detail, name='diagram_detail'),
    path('diagrams/<slug:slug>/edit/', views.diagram_edit, name='diagram_edit'),
    path('diagrams/<slug:slug>/delete/', views.diagram_delete, name='diagram_delete'),
    path('diagrams/<int:pk>/save/', views.diagram_save, name='diagram_save'),

    # API Endpoints
    path('api/template/<int:template_id>/', views.api_get_template, name='api_get_template'),

    # AI Documentation Features
    path('ai/assistant/', views.ai_assistant, name='ai_assistant'),
    path('ai/generate/', views.ai_generate, name='ai_generate'),
    path('ai/enhance/', views.ai_enhance, name='ai_enhance'),
    path('ai/validate/', views.ai_validate, name='ai_validate'),

    # Documents (must be last due to slug catch-all)
    path('<slug:slug>/', views.document_detail, name='document_detail'),
    path('<slug:slug>/edit/', views.document_edit, name='document_edit'),
    path('<slug:slug>/delete/', views.document_delete, name='document_delete'),
    path('<slug:slug>/export/<str:fmt>/', views.document_export, name='document_export'),
]

# Settings → Modules (core/feature_gates.py): the staff-only global knowledge
# base and the diagrams 404 while their module is off.
from core.feature_gates import gate_patterns  # noqa: E402

gate_patterns(urlpatterns, 'global_kb_enabled', only={
    'global_kb_list', 'global_kb_create', 'global_kb_portal_bulk', 'global_kb_bulk_audience',
    'document_bulk_make_global', 'global_kb_detail', 'global_kb_edit', 'global_kb_delete',
    'global_kb_export',
})
gate_patterns(urlpatterns, 'diagrams_enabled', only={
    'diagram_list', 'diagram_create', 'diagram_template_list', 'diagram_template_create',
    'diagram_template_edit', 'diagram_template_delete', 'diagram_detail', 'diagram_edit',
    'diagram_delete', 'diagram_save',
})
