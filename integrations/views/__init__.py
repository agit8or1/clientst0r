"""Integrations views

The views live in submodules by integration (roadmap 153.71); every name importable from integrations.views
before the split is re-exported here, so `from integrations import views` and `integrations.views.<name>` keep
working. Patch a name in the submodule that looks it up (for example integrations.views.rmm.get_rmm_provider), not
on this package.
"""
# Every name below was importable from integrations.views before the split and stays importable.
# ruff: noqa: F401
from core.error_responses import public_error
from django.urls import reverse
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required, user_passes_test
from django.views.decorators.http import require_POST, require_http_methods
from django.views.decorators.csrf import csrf_exempt
from django.contrib import messages
from django.http import Http404, JsonResponse, HttpResponse
from django.db import IntegrityError
from core.middleware import get_request_organization
from django.core.exceptions import PermissionDenied
from ..models import PSAConnection, PSACompany, PSAContact, PSATicket, RMMConnection, RMMDevice, RMMAlert, RMMSoftware, UnifiConnection, M365Connection, OmadaConnection, GrandstreamConnection, DistributorConnection, AccountingConnection
from ..forms import PSAConnectionForm, RMMConnectionForm, UnifiConnectionForm, M365ConnectionForm, OmadaConnectionForm, GrandstreamConnectionForm
from ..status import connection_status
from ..sync import PSASync
from ..providers import get_provider
from ..providers.rmm import get_rmm_provider
from vault.encryption import EncryptionError
from django.conf import settings
from core.safe_redirect import redirect_to_current_path
from core.tenancy import get_org_object_or_404
from ..ownership import (OwnershipError, can_manage_platform, can_sync_platform, can_view_platform,
                        connection_queryset, get_connection_or_404, integration_access, make_platform_owned,
                        owner_choices)
import logging
from core.client_ip import get_client_ip
from core.credential_destination import (audit_destination_change, destination_changes,
                                     secrets_to_reenter, REENTER_MESSAGE)
from audit.guard import audited_change
import secrets as _secrets

from .common import (
    logger, _rem0te_summary, psa_staff_only, rmm_staff_only, _platform_suppliers, __reverse_safe,
    _encryption_error_message, _owner_choices_for, _provider_picker,
)
from .overview import (
    integration_list,
)
from .psa import (
    integration_create, psa_new, psa_provider_new, _psa_create, integration_detail, integration_edit,
    integration_delete, integration_test, integration_sync, psa_companies, psa_tickets, psa_company_detail,
    psa_contacts, psa_contact_detail, psa_ticket_detail, psa_organization_mapping,
)
from .rmm import (
    rmm_create, rmm_new, rmm_provider_new, _rmm_create, rmm_detail, _propose_pairing, rmm_pairing_check,
    rmm_rem0te_identity, rmm_edit, _audit_rmm, rmm_set_active, rmm_delete, rmm_devices, rmm_alerts,
    rmm_software, rmm_device_detail, rmm_trigger_sync, rmm_import_clients, rmm_organization_mapping,
)
from .rmm_review import (
    _refuse_blocked_device, _can_decide, _candidate_assets, _customer_assets, _review_queryset, rmm_review,
    rmm_device_decide, rmm_device_open, rmm_device_delete, rmm_device_map_data, global_rmm_device_map_data,
)
from .network import (
    _NetworkKind, _omada_provider, _grandstream_provider, _UNIFI, _OMADA, _GRANDSTREAM, _network_create,
    _network_edit, _network_delete, _flat_detail, _flat_test, _flat_sync, _flat_import_assets,
    _site_org_targets, _clean_site_org_map, _save_site_org_map, _site_mapping_rows, _site_mapping_context,
    _network_site_org, omada_site_org, grandstream_site_org, _import_devices_to_assets, omada_create,
    omada_detail, omada_edit, omada_delete, omada_test, omada_sync, omada_import_assets, grandstream_create,
    grandstream_detail, grandstream_edit, grandstream_delete, grandstream_test, grandstream_sync,
    grandstream_import_assets,
)
from .unifi import (
    unifi_create, unifi_detail, unifi_edit, unifi_delete, unifi_site_org, make_platform_owned_view,
    _get_unifi_connection, _get_unifi_provider, _is_staff_admin, unifi_test, unifi_sync, unifi_import_assets,
    _staff_admin_or_403, unifi_placement_report, unifi_placement_correct,
)
from .m365 import (
    m365_create, m365_detail, m365_edit, m365_delete, m365_test, m365_sync,
)
from .distributors import (
    distributor_list, distributor_create, distributor_provider_new, distributor_edit, _distributor_form,
    distributor_delete, distributor_test, distributor_pricing, distributor_stock_check, distributor_webhook,
)
from .accounting import (
    accounting_list, accounting_create, accounting_provider_new, accounting_edit, _parse_item_mappings,
    _save_item_mappings, _accounting_form, accounting_delete, accounting_sync_now, accounting_customers,
    accounting_pull_customers, accounting_push_customer, accounting_audit_log, accounting_removed_history,
    accounting_test, accounting_connect, accounting_oauth_callback, accounting_webhook,
    _require_accounting_staff, _QUEUE_FILTERS, accounting_queue, _queue_redirect, accounting_queue_process,
    accounting_job_action,
)
from .warranty import (
    _warranty_staff, WARRANTY_FIELDS, _audit_warranty, warranty_list, warranty_provider_new, warranty_edit,
    _warranty_save, warranty_delete, warranty_test, warranty_check_asset,
)
