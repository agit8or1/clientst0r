"""
DRF authentication for the mobile API: ``Authorization: Token <key>``.

Same header format as DRF's TokenAuthentication (what the shipped mobile
app sends), but the key is looked up by its HMAC in MobileAuthToken, and
revoked / expired tokens and inactive users are rejected.
"""
from rest_framework import exceptions
from rest_framework.authentication import BaseAuthentication, get_authorization_header

from .models import MobileAuthToken


# What a customer portal user may use in the app (117.176): their session,
# tickets and the articles shared with them. Everything else is the staff
# side, which core.portal_surface.PortalUserGuardMiddleware keeps them out of
# on the web; it runs before a token is read, so the rule is applied here.
# A new endpoint is staff-only until it is listed.
PORTAL_USER_ENDPOINTS = frozenset({
    'version', 'logout', 'me', 'refresh', 'sessions', 'revoke_all',
    'dashboard', 'org_list', 'ticket_list', 'ticket_detail', 'ticket_comment', 'kb_list', 'kb_detail',
    'push_register', 'push_deregister',
})


def refuse_portal_user(request, user):
    from core.portal_surface import is_portal_user
    match = getattr(getattr(request, '_request', request), 'resolver_match', None)
    if (match.url_name if match else None) not in PORTAL_USER_ENDPOINTS and is_portal_user(user):
        raise exceptions.PermissionDenied('This is not available to customer portal accounts.')


class MobileTokenAuthentication(BaseAuthentication):
    keyword = 'Token'

    def authenticate(self, request):
        auth = get_authorization_header(request).split()
        if not auth or auth[0].lower() != self.keyword.lower().encode():
            return None
        if len(auth) != 2:
            raise exceptions.AuthenticationFailed('Invalid token header.')
        try:
            raw = auth[1].decode()
        except UnicodeError:
            raise exceptions.AuthenticationFailed('Invalid token header.')

        row = MobileAuthToken.lookup(raw)
        if row is not None:
            # 8.22: give a token from before expiry applied its expiry first.
            row.apply_ttl_if_unset()
        # One message for every failure: the response must not tell a
        # prober whether a token exists, was revoked, or has expired.
        if row is None or not row.is_active or not row.user.is_active:
            raise exceptions.AuthenticationFailed('Invalid token.')
        refuse_portal_user(request, row.user)
        try:
            row.touch()
        except Exception:
            pass
        return row.user, row

    def authenticate_header(self, request):
        return self.keyword
