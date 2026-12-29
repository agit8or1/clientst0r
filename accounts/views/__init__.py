"""Accounts views

The views live in submodules by area (roadmap 153.71); every name importable from accounts.views before the split
is re-exported here, so `from accounts import views` and `accounts.views.<name>` keep working. Patch a name in the
submodule that looks it up (for example accounts.views.profile.<name>), not on this package.
"""
# Every name below was importable from accounts.views before the split and stays importable.
# ruff: noqa: F401
import logging
import re
from django.db import transaction
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib import messages
from django.contrib.auth.models import User
from django.contrib.auth import update_session_auth_hash
from django.core.paginator import Paginator
from django.views.decorators.http import require_POST
from django.conf import settings as django_settings
from django.db.models import Count, Q
from core.models import Organization, SupportRating
from core.decorators import require_owner
from audit.models import AuditLog
from ..models import Membership, UserProfile
from ..context_processors import background_is_locked
from ..forms import OrganizationForm, MembershipForm, UserProfileForm, PasswordChangeForm, UserCreateForm, UserEditForm, UserPasswordResetForm
from core.client_ip import get_client_ip
from audit.guard import audited_change
from django import forms as _forms  # noqa: E402
from django.contrib.auth.forms import AuthenticationForm as _AuthenticationForm  # noqa: E402
from two_factor.forms import (  # noqa: E402
    AuthenticationTokenForm as _AuthenticationTokenForm,
    BackupTokenForm as _BackupTokenForm,
)
from two_factor.views.core import LoginView as _TwoFactorLoginView  # noqa: E402

from .common import (
    logger,
)
from .switching import (
    switch_organization, switch_to_global_view, access_management,
)
from .profile import (
    profile, _azure_link_context, _active_mobile_sessions, mobile_sessions_revoke, _wants_mobile_revoke,
    sessions_sign_out, user_sessions_sign_out, profile_edit, email_change_confirm, workspace_layout_set, _has_otp_device,
    quick_actions_edit, toggle_theme, password_change, _TOTP_ENROL_AAD, _pending_totp_secret,
    two_factor_setup, _confirms_identity, _audit_two_factor,
)
from .organizations import (
    organization_list, organization_create, organization_detail, organization_edit,
    organization_sla_overrides, organization_delete, organization_support_rating, organization_service_info,
)
from .members import (
    member_list, member_suspend, member_reactivate, send_member_welcome_email, _member_admin_or_redirect,
    member_add, member_edit, member_remove, ownership_transfer,
)
from .users import (
    user_list, _TIER_ROLE_PENDING, _SUPERUSER_PENDING, user_create, user_detail, user_edit,
    user_password_reset, user_add_membership, user_delete, organization_merge,
)
from .sign_in import (
    lockout, portal_set_password, StaffAuthenticationForm, StaffLoginView,
)
