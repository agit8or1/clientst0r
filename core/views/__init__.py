"""Core views - Documentation and About pages

The views live in submodules by area (roadmap 153.71); every name importable from core.views before the split is
re-exported here, so `from core import views` and `core.views.<name>` keep working. Patch a name in the submodule that
looks it up (for example core.views.updates.UpdateService), not on this package.
"""
# Every name below was importable from core.views before the split and stays importable.
# ruff: noqa: F401
from core.error_responses import public_error
import logging
from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required, user_passes_test
from django.http import JsonResponse
from django.contrib import messages
from django.views.decorators.http import require_http_methods
from django.conf import settings
from django.templatetags.static import static
from django.core.cache import cache
from django.utils import timezone
from django_ratelimit.decorators import ratelimit
from config.version import get_version, get_full_version
from ..updater import UpdateService
from .. import root_helper
from ..models import ConsultRequest
from audit.models import AuditLog
from django.views.decorators.csrf import csrf_exempt as _csrf_exempt

from .common import (
    BOOTSTRAP_CSS, logger, is_superuser, _json_superuser_required, _superuser_test,
)
from .pages import (
    documentation, _ROADMAP_TAGS, escape_raw_html, roadmap, _dev_status_view, roadmap_status_json, about,
    free_consult, health, _database_answers, health_ready, privacy_policy, beta_onboarding, consult_requests, install_app,
)
from .updates import (
    _parse_iso, _update_status_line, _describe_target, system_updates, _auto_rehearse_setting,
    _rehearsal_for_page, set_update_channel, upgrade_backup_settings, upgrade_rehearse,
    upgrade_rehearsal_settings, upgrade_backups_prune, upgrade_backup_delete, upgrade_preflight_api,
    _reviewed_target, upgrade_review_api, root_helper_install, check_updates_now, _upgrade_running,
    _repair_candidate, repair_update, apply_update, update_status_api, update_refresh_api, update_progress_api,
    version_diagnostic,
)
from .operations import (
    force_restart_services, _emergency_restart_rate_key, emergency_restart_webhook, report_bug,
)
from .mobile import (
    mobile_app_build_progress, mobile_apps_admin, download_mobile_app, download_browser_extension,
)
