"""Assets views

The views live in submodules by area (roadmap 153.71); every name importable from assets.views before the split
is re-exported here, so `from assets import views` and `assets.views.<name>` keep working. Patch a name in the
submodule that looks it up (for example assets.views.network_scan.<name>), not on this package.
"""
# Every name below was importable from assets.views before the split and stays importable.
# ruff: noqa: F401
from core.error_responses import public_error
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.views.decorators.http import require_POST
from django.http import Http404, JsonResponse
from accounts.permission_utils import can_view_row, filter_by_org_perm
from core.middleware import get_request_organization
from core.decorators import require_write, require_organization_context
from core.org_handoff import org_handoff
from core.tenancy import get_org_object_or_404
from ..models import Asset, Contact, Relationship, ContactRating, ContactNote
from ..forms import AssetForm, ContactForm
from ..views_custom import can_manage_asset_catalog, require_catalog_manager
from monitoring.access import org_flag_required, owner
from core.tenancy import is_cross_tenant_user

from .asset_pages import (
    _field_filters, _custom_field_choices, asset_list, asset_detail, asset_create, asset_edit, asset_delete,
    asset_api_detail, equipment_model_api, equipment_models_by_vendor_api, _connect_subjects,
)
from .contacts import (
    contact_list, contact_detail, contact_add_rating, contact_add_note, contact_delete_note, contact_create,
    contact_edit, contact_delete,
)
from .ai_profile import (
    asset_generate_profile, asset_ai_doc, _asset_ai_doc_inner,
)
from .catalog import (
    _catalog_staff_only, vendor_list, vendor_detail, vendor_create, vendor_edit, equipment_model_list,
    equipment_model_detail, equipment_model_create, equipment_model_edit,
)
from .network_scan import (
    network_scan_import, network_scanner_download, _scan_org_in_scope, _pending_scan_for,
    network_scan_upload, network_scan_preview, network_scan_apply, match_device_to_asset,
    create_asset_from_scan, update_asset_from_scan,
)
from .rma import (
    rma_list, rma_create, rma_detail, rma_transition, serial_search, asset_serial_event_add,
)
from .history_pages import (  # noqa: E402  (107.3)
    _viewable_asset, _parse_moment, asset_history, asset_compare, _is_staff, asset_bulk_edit, _bulk_values,
    _bulk_step,
)
