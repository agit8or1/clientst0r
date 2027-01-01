"""Admin Settings Views
Superuser-only views for managing system configuration.

The views live in submodules by settings area (roadmap 153.71); every name importable from core.settings_views
before the split is re-exported here, so `from core import settings_views` and `core.settings_views.<name>` keep
working. Patch a name in the submodule that looks it up (for example core.settings_views.snyk.<name>), not on this
package.
"""
# Every name below was importable from core.settings_views before the split and stays importable.
# ruff: noqa: F401
from core.error_responses import public_error
from core.ai_models import (
    CLAUDE_MODEL_IDS, CURRENT_CLAUDE_MODELS, PREVIOUS_CLAUDE_MODELS, is_valid_claude_model,
)
from django.shortcuts import render, redirect
from audit.guard import audited_export
from django.contrib.auth.decorators import login_required, user_passes_test
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_POST
from django.contrib import messages
from django.db import connection
from django.conf import settings as django_settings
from django.utils import timezone
from ..models import SystemSetting, ScheduledTask, Organization
import platform
import sys
import os
import shutil
import psutil
import django
import logging
import re
from datetime import timedelta
from core.client_ip import get_client_ip

from .common import (
    _HEX_COLOR_RE, _is_hex_color, logger, get_project_home, get_user_home, is_superuser, _every_minutes,
)
from .security import (
    security_dashboard, vault_import, security_features, vault_visibility_changes, vault_visibility_report,
)
from .general import (
    settings_general, apply_identity_post, apply_security_post, SMTP_FIELDS, SMTP_SECRET_FIELDS,
    NOTIFICATION_FLAGS, NOTIFICATION_DAYS, apply_smtp_post, apply_notification_post, settings_security,
    settings_features, _feature_toggle_rows, settings_smtp, test_smtp_email, settings_scheduler,
    toggle_security_scan,
)
from .directory import (
    settings_directory, _LDAP_TEXT_FIELDS, _ldap_server_set, _ldap_destination_refusal, _apply_ldap_post,
    settings_directory_ldap_test,
)
from .system import (
    _database_tls, system_status, AUDIT_PURGE_MIN_DAYS, AUDIT_PURGE_MAX_DAYS, maintenance,
)
from .ai import (
    AI_SECRET_FIELDS, _LLM_PROVIDER_KEY_ENV, _read_ai_env, _saved_ai_key, _env_line_value,
    _submitted_ai_secret, _ai_updates, _write_ai_env, save_breach_check_key, _ai_page_context, settings_ai,
    settings_ai_provider, test_llm_connection,
)
from .snyk import (
    _save_snyk_settings,
    settings_snyk, check_snyk_version, upgrade_snyk_cli, install_nodejs_npm, test_snyk_connection,
    snyk_scans, snyk_scan_detail, run_snyk_scan, snyk_scan_status, run_full_scan, full_scan_status,
    _pip_upgrade_refusal, _remediation_input_error, _reported_requirement,
    snyk_fix_index, apply_snyk_remediation, fix_all_snyk_vulnerabilities,
    cancel_snyk_scan, restart_application, cleanup_old_snyk_scans,
)
from .data import (
    settings_kb_import, import_kb_articles, delete_global_kb_articles, settings_data_export, export_data,
    _serialize_asset, _serialize_contact, _serialize_document, _exportable_passwords, _serialize_password,
    _format_for_hudu, _format_for_itglue, import_demo_data,
)
from .sms import (
    SMS_SENDING_PROVIDERS, _E164, _sms_set_token, _sms_page_context, settings_sms, settings_sms_provider,
)
from .api_keys import (
    validate_anthropic_key, validate_google_maps_key, validate_twilio_credentials,
    validate_vonage_credentials,
)
