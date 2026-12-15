"""
2FA enforcement middleware and language middleware
"""
import time
from django.contrib.auth import logout
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import translation
from django_otp import user_has_device
from core.client_ip import get_client_ip


class SessionIdleTimeoutMiddleware:
    """
    Expire authenticated sessions after a period of inactivity, and after a
    maximum total length counted from the first authenticated request.

    Both limits resolve per request through core.security_policy:
    SESSION_IDLE_TIMEOUT / SESSION_COOKIE_AGE in the environment when set,
    else Settings → Security (idle timeout / maximum session length), else
    60 min / 8 h. On expiry the user is logged out and sent to the login page.
    """

    ACTIVITY_WRITE_INTERVAL = 60  # seconds

    EXEMPT_PATHS = ['/account/login/', '/account/logout/', '/static/', '/media/', '/csp-report/',
                    '/portal/login/', '/portal/logout/']

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated and not any(
            request.path.startswith(p) for p in self.EXEMPT_PATHS
        ):
            from core import security_policy
            now = time.time()
            last_activity = request.session.get('_last_activity')
            started = request.session.get('_auth_started')

            expired = bool(last_activity) and (now - last_activity) > security_policy.idle_timeout_seconds()
            if not expired and started:
                expired = (now - started) > security_policy.session_max_age_seconds()
            if expired:
                logout(request)
                from django.contrib.auth.views import redirect_to_login
                return redirect_to_login(request.path)

            # Refresh the activity stamp at most once a minute: every change
            # marks the session modified and costs a database write per page.
            # The idle limit can therefore end a session up to a minute early,
            # never late.
            if not last_activity or (now - last_activity) >= self.ACTIVITY_WRITE_INTERVAL:
                request.session['_last_activity'] = now
            if not started:
                request.session['_auth_started'] = now

        return self.get_response(request)


class SessionEpochMiddleware:
    """
    Sign out everywhere (accounts.session_epoch): end a web session issued
    before the user's UserProfile.sessions_valid_after, or one whose account
    has been deactivated (some backends' get_user, e.g. LDAP, do not check
    is_active themselves).

    Sits right after AuthenticationMiddleware. Sessions from before the
    upgrade have no issue stamp: they get one now (from `_auth_started` when
    present), so upgrading does not sign anybody out.
    """

    PASS_THROUGH = ('/static/', '/media/', '/account/login/', '/portal/login/',
                    '/account/logout/', '/portal/logout/')

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, 'user', None)
        session = getattr(request, 'session', None)
        if session is not None and user is not None and user.is_authenticated:
            from . import session_epoch
            if not user.is_active or session_epoch.is_revoked(session, user):
                portal = (session.get('_auth_surface') == 'portal'
                          or request.path.startswith('/portal/'))
                logout(request)
                if not any(request.path.startswith(p) for p in self.PASS_THROUGH):
                    from django.contrib.auth.views import redirect_to_login
                    login_url = reverse('portal_auth:login') if portal else None
                    return redirect_to_login(request.get_full_path(), login_url)
            elif session.get(session_epoch.ISSUED_AT_KEY) is None:
                session_epoch.stamp(request, session_epoch.issued_at(session))
        return self.get_response(request)


class UserLanguageMiddleware:
    """
    Activate the UI language saved in the user's profile.

    Runs after Enforce2FAMiddleware (and after LocaleMiddleware) so the
    authenticated user's preference always wins over the Accept-Language header.
    Language is deactivated at the end of each request so it doesn't leak
    across requests on the same thread.
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            try:
                lang = request.user.profile.locale  # e.g. 'fr', 'pt-br'
                translation.activate(lang)
                request.LANGUAGE_CODE = lang
            except Exception:
                pass
        response = self.get_response(request)
        translation.deactivate()
        return response


class Enforce2FAMiddleware:
    """
    Enforce or encourage 2FA enrollment for users.

    When 2FA is required: Forces 2FA enrollment (cannot be skipped)
    Otherwise: Prompts for 2FA enrollment once per session (can be dismissed)

    "Required" resolves per request via core.security_policy.require_2fa():
    the REQUIRE_2FA environment variable when set, else Settings → Security.
    """
    ALLOWED_PATHS = [
        '/account/login/',
        '/account/logout/',
        '/account/two_factor/',
        '/admin/login/',
        '/static/',
        '/csp-report/',
        # Customer portal sign-in, sign-out, password reset and its own 2FA
        # enrolment pages (portal/auth_urls.py).
        '/portal/login/',
        '/portal/logout/',
        '/portal/password-reset/',
        '/portal/reset/',
        '/portal/locked/',
        '/portal/account/two-factor/',
    ]
    # What an authenticated-but-unverified session (user has a device, the
    # session never passed OTP) may still reach. Deliberately excludes
    # /account/two_factor/ (device management) and /admin/.
    UNVERIFIED_ALLOWED_PATHS = [
        '/account/login/',
        '/account/logout/',
        '/static/',
        '/csp-report/',
        '/portal/login/',
        '/portal/logout/',
    ]

    PASSKEY_VERIFY_PATHS = (
        '/accounts/passkey/verify/',
        '/accounts/passkey/verify/options/',
        '/accounts/passkey/verify/finish/',
    )

    def __init__(self, get_response):
        self.get_response = get_response

    @staticmethod
    def _is_verified(request):
        is_verified = getattr(request.user, 'is_verified', None)
        return bool(is_verified()) if callable(is_verified) else False

    def __call__(self, request):
        # Skip for unauthenticated users
        if not request.user.is_authenticated:
            return self.get_response(request)

        # A Microsoft sign-in stands in for 2FA only when Microsoft confirmed
        # MFA (or AZURE_SSO_TRUSTED_AS_2FA); before v3.17.660 any Microsoft
        # sign-in skipped 2FA (accounts.azure_auth.azure_sso_counts_as_2fa).
        # An OIDC sign-in only when its provider accepts the IdP's MFA and
        # the token's acr / amr met it (accounts.sso_mfa).
        from .sso_mfa import sso_counts_as_2fa, sso_kind, sso_verify_url
        sso_2fa = sso_counts_as_2fa(request)

        # A user with a 2FA device must have passed it in *this* session.
        # Password-only logins (e.g. the stock /admin/login/ form) leave the
        # session unverified: end it and send them through the 2FA login.
        # A Microsoft sign-in without MFA is asked for the code instead — the
        # user may have no local password to restart with.
        if not sso_2fa and user_has_device(request.user) and not self._is_verified(request):
            if any(request.path.startswith(path) for path in self.UNVERIFIED_ALLOWED_PATHS):
                return self.get_response(request)
            # A passkey is a second factor (accounts.passkeys): the session
            # may reach only the passkey verification page and its two JSON
            # endpoints, which mark the session verified on success.
            from .passkeys import has_passkey
            user_has_passkey = has_passkey(request.user)
            if user_has_passkey and request.path in self.PASSKEY_VERIFY_PATHS:
                return self.get_response(request)
            verify_url = sso_verify_url(request)
            if verify_url:
                if request.path in (verify_url, '/logout/'):
                    return self.get_response(request)
                from urllib.parse import urlencode
                return redirect(f'{verify_url}?{urlencode({"next": request.get_full_path()})}')
            if user_has_passkey:
                from urllib.parse import urlencode
                return redirect(f'{reverse("accounts:passkey_verify")}?'
                                f'{urlencode({"next": request.get_full_path()})}')
            from django.contrib.auth.views import redirect_to_login
            from core.portal_surface import is_portal_user
            login_url = (reverse('portal_auth:login') if is_portal_user(request.user)
                         else reverse('two_factor:login'))
            next_url = request.get_full_path()
            logout(request)
            return redirect_to_login(next_url, login_url)

        # Skip for allowed paths
        if any(request.path.startswith(path) for path in self.ALLOWED_PATHS):
            return self.get_response(request)

        # Skip 2FA for Microsoft sign-ins Microsoft confirmed with MFA.
        if sso_2fa:
            # Log Azure AD 2FA bypass (once per session to avoid spam)
            if not request.session.get('azure_2fa_bypass_logged', False):
                from audit.models import AuditLog
                try:
                    AuditLog.objects.create(
                        user=request.user,
                        username=request.user.username,
                        action=('oidc_sso_2fa_accepted' if sso_kind(request) == 'oidc'
                                else 'azure_ad_2fa_bypass'),
                        description=('Single sign-on accepted as 2FA: the identity provider confirmed MFA'
                                     if sso_kind(request) == 'oidc' else
                                     'Microsoft sign-in accepted as 2FA: '
                                     + ('Microsoft confirmed MFA' if request.session.get('azure_ad_mfa')
                                        else 'AZURE_SSO_TRUSTED_AS_2FA is set')),
                        ip_address=get_client_ip(request),
                        user_agent=request.META.get('HTTP_USER_AGENT', '')[:255]
                    )
                    request.session['azure_2fa_bypass_logged'] = True
                except Exception:
                    pass  # Don't break authentication flow if logging fails

            return self.get_response(request)

        # Check if user has 2FA device configured
        if not user_has_device(request.user):
            # Customer portal users enrol on the portal's own 2FA pages.
            from core.portal_surface import is_portal_user
            setup_url = (reverse('portal_auth:two_factor_setup') if is_portal_user(request.user)
                         else reverse('two_factor:setup'))

            from core.security_policy import require_2fa
            if require_2fa():
                # REQUIRED: Force redirect to 2FA setup (cannot skip)
                if request.path != setup_url:
                    return redirect(setup_url)
            else:
                # OPTIONAL: Prompt once per session, can be dismissed
                # Check if we've already prompted in this session
                if not request.session.get('2fa_prompted', False):
                    # Mark as prompted so we don't keep redirecting
                    request.session['2fa_prompted'] = True

                    # Only redirect if not already on setup page
                    if request.path != setup_url:
                        # Add a flag to indicate this is optional
                        request.session['2fa_optional'] = True
                        return redirect(setup_url)

        response = self.get_response(request)
        return response


class SectionPermissionMiddleware:
    """
    Enforce the role flags `vault_view`, `docs_view`, `assets_view`,
    `files_view`, `monitoring_view` and `integrations_view` on the staff UI,
    by URL prefix. (The last three since the release after v3.17.659; before
    that the role editor labelled them "not enforced yet".)

    Those flags were stored and editable on every role template but nothing
    read them. Gating the whole section here covers every list, detail, edit
    and JSON view under the prefix at once, instead of trusting each of the
    ~150 views to remember a decorator.

    The rule, with `allowed = orgs_with_perm(user, flag)`:
      * None (every customer: superusers, MSP staff whose global role grants
        the flag for every client, an access group covering every customer)
        — pass;
      * empty — the user holds the flag nowhere: 403. Since 117.3 that
        includes accounts with no role, membership or access group at all
        (deny by default; they used to be left to the views' own scoping);
      * a customer is selected and isn't in `allowed` — 403;
      * otherwise pass. With no customer selected the views already scope to
        nothing / the selected org, so there is nothing more to gate.

    Runs after CurrentOrganizationMiddleware (needs request.current_organization).
    Raises PermissionDenied so Django renders the normal 403 response.
    """

    SECTIONS = (
        ('/vault/', 'vault_view'),
        ('/docs/', 'docs_view'),
        ('/assets/', 'assets_view'),
        ('/hardware/', 'assets_view'),
        ('/files/', 'files_view'),
        # Website/WAN monitors, expirations, racks, IPAM, VLANs, closets and
        # patch panels all live under /monitoring/.
        ('/monitoring/', 'monitoring_view'),
        # PSA/RMM/UniFi/M365/Omada/Grandstream/distributor/accounting
        # connections and the RMM device, alert and software pages.
        ('/integrations/', 'integrations_view'),
    )

    EXEMPT_PREFIXES = (
        # Wallboard displays (reports/displays.py): authorised by the display
        # cookie only; a signed-in browser on the TV must not change that.
        '/reports/wallboards/display/',
        '/vault/personal/',        # the user's own personal vault
        '/vault/api/extension/',   # token-authenticated browser extension
        '/vault/api/generate/',    # password generator utility
        '/vault/api/strength/',    # password strength utility
        # Token-authenticated distributor callbacks: no signed-in user is
        # involved, and a signed-in browser must not change that.
        '/integrations/distributors/webhooks/',
        # OAuth return leg from the accounting provider: the view's own
        # superuser/staff check and session state token decide it.
        '/integrations/accounting/oauth/callback/',
        # Signature-verified QuickBooks Online / Xero webhooks (71.7): no
        # signed-in user is involved.
        '/integrations/accounting/webhooks/',
        # Edit in Microsoft 365 session actions: gated per file by the views
        # (office edit permission, docs_view, office_edit_in_m365 for
        # customer users), not by the integrations section.
        '/integrations/m365/documents/edit/',
    )

    def __init__(self, get_response):
        self.get_response = get_response

    # Sections only MSP technicians may open. Most of /reports/ (wallboards,
    # profitability, AR aging, ticket and SLA reports, the executive
    # scorecard) aggregates every customer, and a customer's Owner role
    # grants reports_view_financial, so until v3.17.618 a customer user could
    # read other customers' figures and recent ticket subjects there.
    #
    # CRM (/crm/) is the MSP's own sales pipeline, and Security Alerts
    # (/security/) holds the MSP's vendor connections, rules and alerts for
    # every customer. Customer roles grant crm_view and security_alerts_view
    # by default, so until v3.17.619 a customer user could open both, and
    # their forms listed every customer by name.
    #
    # RMM (/integrations/rmm/) is the MSP's device inventory, software,
    # alerts, console links and connections. Until v3.17.661 a customer user
    # could open their organization's RMM pages, and a customer Owner could
    # edit, sync or delete a connection owned by their organization.
    #
    # Contract documents (/contracts/) are written and sent by the MSP; the
    # people who sign them use the account-less pages under /sign/ instead.
    STAFF_ONLY_PREFIXES = ('/reports/', '/crm/', '/security/', '/integrations/rmm/', '/contracts/', '/onboarding/',
                           '/pulse/', '/client-health/', '/payments/', '/backup-monitoring/', '/licensing/',
                           '/threat-exposure/')

    # Token- or key-authenticated receivers under those prefixes. They don't
    # rely on a signed-in user, and a signed-in browser must not change that.
    STAFF_ONLY_EXEMPT = (
        '/crm/leads/capture/',
        '/crm/api/leads/capture/',
        '/security/webhook/',
        # Signed push reports from backup hosts (HMAC per connection).
        '/backup-monitoring/ingest/',
        '/security/siem/webhook/',
        # Signed, no-login unsubscribe link in customer security digests.
        '/security/digest/unsubscribe/',
        # Signature-verified payment provider webhooks (payments.webhooks).
        '/payments/webhooks/',
        # Wallboard displays: the display cookie decides, never the browser's
        # user (reports/displays.py); those views do not read request.user.
        '/reports/wallboards/display/',
    )

    # MSP-wide sections (not about one customer) gated by a role flag that
    # must hold for every customer: (prefix, read flag, write flag). Reads
    # need the first; any non-GET/HEAD/OPTIONS request also the second.
    # Fleet (64.8): vehicles, receipts and vehicle inventory belong to the MSP;
    # until this release any signed-in user reached most of /vehicles/.
    STAFF_FLAG_SECTIONS = (
        ('/vehicles/', 'vehicles_view', 'vehicles_manage'),
    )

    def __call__(self, request):
        user = getattr(request, 'user', None)
        if user is not None and user.is_authenticated:
            if (request.path.startswith(self.STAFF_ONLY_PREFIXES)
                    and not request.path.startswith(self.STAFF_ONLY_EXEMPT)):
                from django.core.exceptions import PermissionDenied
                from psa.visibility import is_msp_staff
                if not is_msp_staff(user):
                    raise PermissionDenied('This section is available to MSP staff only.')
            self._check_staff_flags(request, user)
            self._check_report_export(request, user)
            perm = self._required_perm(request.path)
            if perm is not None:
                self._check(request, user, perm, path=request.path)
        return self.get_response(request)

    # Report exports (64.8): a CSV / PDF / spreadsheet rendering of any page
    # under /reports/ (?format=...) and generated report files need
    # reports_export, at the selected customer or, with none selected,
    # for every customer. Viewing the report on screen is unchanged.
    REPORT_EXPORT_FORMATS = frozenset({'csv', 'pdf', 'xlsx', 'xls'})

    def _is_report_export(self, request):
        if not request.path.startswith('/reports/') or request.path.startswith(self.STAFF_ONLY_EXEMPT):
            return False
        if (request.GET.get('format') or '').strip().lower() in self.REPORT_EXPORT_FORMATS:
            return True
        import re
        return bool(re.match(r'^/reports/generated/\d+/download/?$', request.path))

    def _check_report_export(self, request, user):
        if not self._is_report_export(request):
            return
        from django.core.exceptions import PermissionDenied
        from accounts.permission_utils import can_export_reports
        org = getattr(request, 'current_organization', None)
        if not can_export_reports(user, org):
            from accounts.role_audit import record_denied
            record_denied(request, 'reports_export', organization=org)
            raise PermissionDenied("Your role does not include the 'reports_export' permission.")

    def _check_staff_flags(self, request, user):
        for prefix, read_perm, write_perm in self.STAFF_FLAG_SECTIONS:
            if not request.path.startswith(prefix):
                continue
            from django.core.exceptions import PermissionDenied
            from accounts.permission_utils import staff_holds_everywhere
            from accounts.role_audit import record_denied
            needed = [read_perm]
            if request.method not in ('GET', 'HEAD', 'OPTIONS'):
                needed.append(write_perm)
            for perm in needed:
                if not staff_holds_everywhere(user, perm):
                    record_denied(request, perm)
                    raise PermissionDenied(f"Your role does not include the '{perm}' permission.")
            return

    def _required_perm(self, path):
        if path.startswith(self.EXEMPT_PREFIXES):
            return None
        for prefix, perm in self.SECTIONS:
            if path.startswith(prefix):
                return perm
        return None

    # Pages that apply the record scope of the grant themselves (117.4): a
    # member limited to their own / assigned records may open these, and
    # only these, in the section; every other page of the section still
    # needs the permission for every record of the customer.
    # 117.41: the create / delete pages and the file endpoints check the record
    # (or a create capability at the customer) themselves too.
    RECORD_SCOPED_VIEWS = {
        'assets_view': frozenset({'assets:asset_list', 'assets:asset_detail', 'assets:asset_edit',
                                  'assets:asset_create', 'assets:asset_delete', 'assets:warranty_check'}),
        'docs_view': frozenset({'docs:document_list', 'docs:document_detail', 'docs:document_edit',
                                'docs:document_create', 'docs:document_upload', 'docs:document_delete',
                                # 117.41: diagrams apply the grant's record scope too.
                                'docs:diagram_list', 'docs:diagram_detail', 'docs:diagram_create',
                                'docs:diagram_edit', 'docs:diagram_save', 'docs:diagram_delete'}),
        'files_view': frozenset({'files:serve_attachment', 'files:upload_attachment',
                                 'files:delete_attachment'}),
        'vault_view': frozenset({'vault:password_list', 'vault:password_list_datatables',
                                 'vault:password_detail', 'vault:password_edit'}),
    }

    @classmethod
    def denial(cls, request, user, perm, path=None):
        """Why `user` may not open the section `perm` governs, or None if
        they may. Shared with the template context (`section_view`) so nav
        links follow the same rule as the gate. `path` (the gate passes the
        request path) limits the record-scoped allowance to the pages that
        apply record scope; navigation (no path) links the section."""
        from accounts.permission_utils import orgs_with_perm

        allowed = orgs_with_perm(user, perm)
        if allowed is None:
            return None
        org = getattr(request, 'current_organization', None)
        if not allowed:
            reason = f"Your role does not include the '{perm}' permission."
        elif org is not None and org.pk not in allowed:
            reason = f"Your role does not include the '{perm}' permission for this customer."
        else:
            return None
        if cls._record_scoped_ok(user, perm, org, path):
            return None
        return reason

    @classmethod
    def _record_scoped_ok(cls, user, perm, org, path):
        views = cls.RECORD_SCOPED_VIEWS.get(perm)
        if not views:
            return False
        if path is not None:
            from django.urls import Resolver404, resolve
            try:
                if resolve(path).view_name not in views:
                    return False
            except Resolver404:
                return False
        from accounts.scope import reachable_org_ids
        reach = reachable_org_ids(user, perm)
        if reach is None:
            return True
        return bool(reach) and (org is None or org.pk in reach)

    def _check(self, request, user, perm, path=None):
        """Raise PermissionDenied when `user` may not open the section.
        The gate passes the request path; navigation (no path) asks for the
        section as a whole."""
        from django.core.exceptions import PermissionDenied

        reason = self.denial(request, user, perm, path=path)
        if reason is not None:
            raise PermissionDenied(reason)
