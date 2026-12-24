"""Docs views

The views live in submodules by area (roadmap 153.71); every name importable from docs.views before the split is
re-exported here, so `from docs import views` and `docs.views.<name>` keep working. Patch a name in the submodule that
looks it up (for example docs.views.documents._docs_ai_ready), not on this package.
"""
# Every name below was importable from docs.views before the split and stays importable.
# ruff: noqa: F401
from core.error_responses import public_error
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.utils.text import slugify
from django.http import Http404, JsonResponse
from accounts.permission_utils import can_view_row, filter_by_org_perm
from django.views.decorators.http import require_http_methods
from core.middleware import get_request_organization
from core.decorators import require_write, require_admin, require_organization_context
from core.org_handoff import org_handoff
from core.ai_gate import require_ai_enabled_json
from core.tenancy import get_org_object_or_404
from ..models import Document, DocumentCategory, SearchQueryLog
from ..forms import DocumentForm
from ..permissions import (
    apply_publish_rules, body_html_for, can_create_in_org, can_delete, can_edit,
    can_act_on_diagram, can_edit_in_org, can_edit_in_org_capability, can_publish, can_publish_in_org,
    customer_may_see, diagrams_in_reach,
    may_see_full_source, visible_documents,
)
import os  # noqa: E402
import mimetypes  # noqa: E402
from core.tenancy import is_cross_tenant_user
from audit.guard import audited_export

from .common import (
    _require_customer_visible, _require_full_source, _docs_flag, _RESERVED_DOC_SLUGS,
    _RESERVED_DIAGRAM_SLUGS, _unique_slug, _uploaded_file_type, AmbiguousDocument, _any_org_document,
    _document_chooser, _require_live_or_editor, _count_staff_view, _lifecycle_context, _template_reach_q,
    _resolve_template, _link_source_template, require_staff_user, _can_make_global, _apply_make_global,
    _make_doc_global, _kb_scope_orgs, _apply_kb_scope, _finish_kb_audience, _finish_kb_scope,
    _finish_make_global, require_kb_perm, _is_staff_request, _audit_document, _detail_redirect,
    _document_for_action, _staff_docs_in_reach, _get_accessible_document,
)
from .documents import (
    document_list, document_detail, _pending_ai_draft, _pending_proposals, _prefill_from_query,
    document_create, document_edit, document_delete, document_upload, _docs_ai_ready, _looks_like_html,
    document_import, ai_review_import, _audit_ai_draft, _ai_draft_for, ai_draft_review, ai_draft_accept,
    ai_draft_discard, _attachment_context,
)
from .global_kb import (
    global_kb_list, global_kb_portal_bulk, global_kb_detail, global_kb_create, global_kb_edit,
    global_kb_delete,
)
from .doc_templates import (
    template_list, template_create, _editable_templates, template_edit, template_delete, _viewable_templates,
    _derived_documents, template_documents, template_document_diff, template_document_mark_reviewed,
)
from .diagrams import (
    diagram_list, diagram_detail, diagram_create, diagram_edit, diagram_save, diagram_delete,
    diagram_template_list, diagram_template_create, diagram_template_edit, diagram_template_delete,
)
from .categories import (
    _resolve_category_scope, category_list, category_create, category_edit, category_delete,
)
from .ai import (
    ai_assistant, ai_generate, ai_enhance, ai_validate, api_get_template,
)
from .review import (
    kb_review_queue, kb_mark_reviewed, kb_approval_queue, kb_approve, kb_reject, kb_submit_for_review,
    _diff_lines, _rendered, document_versions, document_version_detail, document_version_diff,
    document_version_restore, _state_list_queryset, document_archived_list, document_drafts_list,
    document_unarchive, kb_analytics,
)
from .export import (
    BULK_EXPORT_LIMIT, _export_response, _resolve_document_for_export, document_export, _wants_customer_copy,
    _customer_copy_or_404, global_kb_export, document_export_bulk, global_kb_bulk_audience,
    _require_group_admin, customer_group_list, customer_group_edit, customer_group_delete,
    document_bulk_make_global,
)
from .sharing import (  # noqa: E402  (107.2, 107.3)
    EXPIRY_CHOICES, MAX_VIEWS_CAP, _shareable_document, _parse_max_views, _parse_version, _parse_form, _create,
    document_shares, document_share_revoke, _attachment_perm, attachments_for, _audit_attachment, _store_upload,
    document_attachment_upload, document_attachment_delete,
)
