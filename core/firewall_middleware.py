"""
Firewall middleware for IP and GeoIP-based access control.
"""
from django.http import HttpResponseForbidden
from django.shortcuts import render
from django.utils.deprecation import MiddlewareMixin
import ipaddress
import logging
import re

logger = logging.getLogger(__name__)


class FirewallMiddleware(MiddlewareMixin):
    """
    Middleware to enforce IP and GeoIP firewall rules.
    """

    def process_request(self, request):
        """Check firewall rules before processing request."""
        from core.models import FirewallSettings, FirewallIPRule, FirewallCountryRule, FirewallLog

        # Get firewall settings
        settings = FirewallSettings.get_settings()

        # Which country policy applies: the staff backend's (the settings
        # above) or the customer portal's (core/portal_surface.py). Decided
        # from the resolved path and validated host only.
        from core import portal_surface
        surface = portal_surface.request_surface(request)
        request.firewall_surface = surface
        geoip_enabled, geoip_mode, geoip_surface = self.geoip_policy(settings, surface)

        # Skip if both firewalls are disabled
        if not settings.ip_firewall_enabled and not geoip_enabled:
            return None

        # Get client IP
        client_ip = self.get_client_ip(request)
        if not client_ip:
            return HttpResponseForbidden('Unable to verify client address')

        # LAN access is never blocked, as long as the private address really is
        # the client. With forwarding headers from an untrusted peer, the
        # address resolved is that peer's own (e.g. an unlisted proxy
        # container), so it must not unlock the exemption for everyone behind it.
        try:
            from core.client_ip import is_trusted_peer
            ip_obj = ipaddress.ip_address(client_ip)
            forwarded = request.META.get('HTTP_X_FORWARDED_FOR') or request.META.get('HTTP_X_REAL_IP')
            if (ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local) and (
                    not forwarded or is_trusted_peer(request)):
                return None
        except ValueError:
            pass

        # Check bypass conditions
        if self.should_bypass(request, settings):
            return None

        # Check IP firewall. Sign-in paths are exempt from the IP rules only, so
        # an admin whose address changed can still log in and fix an allowlist.
        # v3.17.598: they used to skip the country check as well, which left the
        # login and 2FA pages reachable from every blocked country.
        # Payment provider (Stripe, GoCardless) and accounting (QuickBooks
        # Online, Xero) webhooks come from the
        # providers' own servers, wherever they are, and are authenticated by
        # their signature in the view. They skip the country check and the IP
        # allowlist; an explicit IP blocklist entry still applies.
        webhook = self.is_payment_webhook(request)

        if settings.ip_firewall_enabled and not self.is_auth_path(request) and not (
                webhook and settings.ip_firewall_mode != 'blocklist'):
            ip_blocked, ip_reason = self.check_ip_firewall(client_ip, settings)
            if ip_blocked:
                return self.block_request(request, client_ip, '', '', ip_reason, settings)

        # Check GeoIP firewall
        if geoip_enabled and not webhook:
            country_blocked, country_reason, country_code, country_name = self.check_geoip_firewall(
                client_ip, settings, mode=geoip_mode, rule_surface=geoip_surface
            )
            if country_blocked:
                return self.block_request(
                    request, client_ip, country_code, country_name, country_reason, settings
                )

        return None

    def get_client_ip(self, request):
        from core.client_ip import get_client_ip
        return get_client_ip(request)

    def should_bypass(self, request, settings):
        """Check if request should bypass firewall."""
        # Bypass for staff users if enabled
        if settings.bypass_for_staff and request.user.is_authenticated and request.user.is_staff:
            return True

        # Bypass for API requests if enabled
        if settings.bypass_for_api and request.path.startswith('/api/'):
            return True

        return False

    # The staff sign-in (and its 2FA step) is /account/login/; the
    # '/accounts/login/' and '/two_factor/' entries never matched a real page,
    # so the exemption used to miss the sign-in form.
    AUTH_PREFIXES = (
        '/account/login/',
        '/logout/',
        '/accounts/login/',
        '/accounts/logout/',
        '/accounts/auth/',   # SSO: Azure/OAuth login + callback
        '/auth/login/',
        '/auth/logout/',
        '/two_factor/',
    )

    # Exact webhook endpoints only (payments/urls.py, and the QuickBooks
    # Online / Xero receivers in integrations/urls.py, 71.7), POST only.
    PAYMENT_WEBHOOK_RE = re.compile(
        r'^/(?:payments/webhooks/(?:stripe|gocardless)'
        r'|integrations/accounting/webhooks/(?:quickbooks_online|xero))/\d+/$')

    def is_payment_webhook(self, request):
        return request.method == 'POST' and bool(self.PAYMENT_WEBHOOK_RE.match(request.path))

    def is_auth_path(self, request):
        """Login, logout, SSO callbacks and 2FA."""
        return request.path.startswith(self.AUTH_PREFIXES)

    def check_ip_firewall(self, client_ip, settings):
        """
        Check if IP should be blocked based on IP firewall rules.

        Returns:
            tuple: (blocked: bool, reason: str)
        """
        from core.models import FirewallIPRule

        # Get active rules
        rules = FirewallIPRule.objects.filter(is_active=True)

        # Check if IP matches any rule
        matches_rule = False
        for rule in rules:
            if rule.matches_ip(client_ip):
                matches_rule = True
                break

        if settings.ip_firewall_mode == 'blocklist':
            # Block if IP is in blocklist
            if matches_rule:
                return True, 'ip_blocklist'
        else:  # allowlist
            # Block if IP is NOT in allowlist
            if not matches_rule:
                return True, 'ip_not_in_allowlist'

        return False, ''

    @staticmethod
    def geoip_policy(settings, surface):
        """(enabled, mode, rule surface) of the country policy for `surface`.

        The staff backend uses geoip_firewall_enabled / geoip_firewall_mode
        and the staff country list. The portal inherits exactly that unless
        portal_geoip_mode says otherwise: 'off' (no country check) or an
        allow/block list of its own, which applies whether or not the staff
        country check is switched on.
        """
        from core.models import FirewallCountryRule, FirewallSettings
        staff = (settings.geoip_firewall_enabled, settings.geoip_firewall_mode,
                 FirewallCountryRule.SURFACE_STAFF)
        if surface != FirewallCountryRule.SURFACE_PORTAL:
            return staff
        mode = getattr(settings, 'portal_geoip_mode', FirewallSettings.PORTAL_GEOIP_INHERIT)
        if mode == FirewallSettings.PORTAL_GEOIP_OFF:
            return False, '', FirewallCountryRule.SURFACE_PORTAL
        if mode in ('allowlist', 'blocklist'):
            return True, mode, FirewallCountryRule.SURFACE_PORTAL
        return staff

    def check_geoip_firewall(self, client_ip, settings, mode=None, rule_surface='staff'):
        """
        Check if country should be blocked based on GeoIP firewall rules.

        `mode` and `rule_surface` come from geoip_policy(); without them the
        staff policy applies.

        Returns:
            tuple: (blocked: bool, reason: str, country_code: str, country_name: str)
        """
        from core.models import FirewallCountryRule

        mode = mode or settings.geoip_firewall_mode

        # Lookup country for IP
        country_code, country_name = self.geoip_lookup(client_ip)

        if not country_code:
            # GeoIP lookup failed - block or allow based on configuration
            # For security, we'll block if in allowlist mode
            if mode == 'allowlist':
                return True, 'geoip_lookup_failed', '', ''
            else:
                # Allow if in blocklist mode (can't verify country)
                return False, '', '', ''

        # Get active rules
        rules = FirewallCountryRule.objects.filter(is_active=True, surface=rule_surface)
        country_codes = set(rule.country_code.upper() for rule in rules)

        # Check if country matches any rule
        matches_rule = country_code.upper() in country_codes

        if mode == 'blocklist':
            # Block if country is in blocklist
            if matches_rule:
                return True, 'country_blocklist', country_code, country_name
        else:  # allowlist
            # Block if country is NOT in allowlist
            if not matches_rule:
                return True, 'country_not_in_allowlist', country_code, country_name

        return False, '', country_code, country_name

    def geoip_lookup(self, ip_address):
        """(country code, country name) from the local DB-IP database, with a
        cached remote fallback when it is missing (v3.17.598, core/geoip_db.py)."""
        from core import geoip_db
        return geoip_db.lookup(ip_address)

    def block_request(self, request, ip_address, country_code, country_name, reason, settings):
        """Block the request and log it."""
        from core.models import FirewallLog

        # Log the blocked request if enabled
        if settings.log_blocked_requests:
            FirewallLog.objects.create(
                ip_address=ip_address,
                country_code=country_code,
                country_name=country_name,
                block_reason=reason,
                request_path=request.path,
                request_method=request.method,
                user_agent=request.META.get('HTTP_USER_AGENT', '')[:500],
                surface=getattr(request, 'firewall_surface', '') or '',
                user=request.user if request.user.is_authenticated else None
            )

        # Return 403 Forbidden response
        context = {
            'ip_address': ip_address,
            'country': country_name if country_name else 'Unknown',
            'reason': reason,
        }

        return render(request, 'firewall_blocked.html', context, status=403)
