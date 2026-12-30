"""
Audit logging middleware - Automatically logs ALL user actions
Logs: reads (views), creates, updates, deletes, logins, API calls
"""
from django.utils.deprecation import MiddlewareMixin
from django.contrib.contenttypes.models import ContentType
import re

from .models import AuditLog

# Any field or query parameter whose name looks like a credential
# (shared_secret, access_token, client_secret, ca_bundle private keys, ...).
_SENSITIVE_KEY = re.compile(r'(?i)(password|passwd|secret|token|api_?key|credential|private|'
                            r'passphrase|auth|license_?key|secure_?notes)')

# Pages whose free-text `content` field is itself the secret: a secure note's
# message and a My Vault note. Elsewhere `content` is ordinary text.
_SECRET_CONTENT_PATHS = ('/vault/', '/core/secure-notes/')


_ALWAYS_SENSITIVE = {'password', 'password1', 'password2', 'old_password', 'new_password',
                     'secret', 'token', 'api_key', 'csrfmiddlewaretoken'}
REDACTED = '***REDACTED***'


def is_sensitive_field(key, path=''):
    """True when a form field or query parameter must never be stored or shown
    in the audit log."""
    k = (key or '').lower()
    return (k in _ALWAYS_SENSITIVE or bool(_SENSITIVE_KEY.search(k))
            or (k == 'content' and (path or '').startswith(_SECRET_CONTENT_PATHS)))


def redact_path(path):
    """A secret link's path is its bearer token."""
    if path and path.startswith('/core/secret/'):
        return '/core/secret/' + REDACTED
    return path


def redacted_extra(extra_data, path=''):
    """extra_data as it may be shown. Entries written before v3.17.779 kept
    licence keys and secure-note text; stored rows stay as they are (they are
    sealed into the audit chain), so the rule is applied again on display."""
    if not isinstance(extra_data, dict):
        return extra_data
    shown = dict(extra_data)
    for section in ('form_data', 'query_params'):
        values = shown.get(section)
        if isinstance(values, dict):
            shown[section] = {k: (REDACTED if is_sensitive_field(k, path) else v) for k, v in values.items()}
    return shown


# Set on the request when Django refused the credentials it carried.
FAILED_SIGN_IN_ATTR = '_audit_sign_in_failed'


def note_failed_sign_in(sender, request=None, **kwargs):
    """user_login_failed receiver (connected in audit.apps)."""
    if request is not None:
        setattr(request, FAILED_SIGN_IN_ATTR, True)


class AuditLoggingMiddleware(MiddlewareMixin):
    """
    Comprehensive middleware that automatically logs ALL user actions.
    Captures: view access, form submissions, API calls, authentication, etc.
    """

    # Paths to exclude from logging (static files, etc)
    EXCLUDE_PATHS = [
        '/static/',
        '/media/',
        '/favicon.ico',
        '/__debug__/',
        '/jsi18n/',
        '/admin/jsi18n/',
        # Public contract signing pages: the path carries a signing token or
        # invitation id. contracts.events writes its own audit entries.
        '/sign/',
        # Document share links: the path is the link's bearer token. docs.share
        # writes its own audit entries (without the token).
        '/shared/',
        # Secret links: the path is the link's bearer token, and the message
        # is shown once. securenotes_views writes SecureNoteAccessLog rows.
        '/core/secret/',
    ]

    # Methods that indicate data modification
    MODIFICATION_METHODS = ['POST', 'PUT', 'PATCH', 'DELETE']

    def process_request(self, request):
        """Store request start time for duration tracking."""
        import time
        request._audit_start_time = time.time()

    def process_response(self, request, response):
        """Log the request after response is generated."""
        response = self._log_response(request, response)
        # The correlation id of every audit entry this request wrote.
        from .guard import HEADER, REQUEST_ATTR
        cid = getattr(request, REQUEST_ATTR, None)
        if cid and not response.has_header(HEADER):
            response[HEADER] = cid
        return response

    def _log_response(self, request, response):
        # Skip if path is excluded
        if any(request.path.startswith(path) for path in self.EXCLUDE_PATHS):
            return response

        # Skip if user is not authenticated (except for login attempts)
        if not hasattr(request, 'user') or not request.user.is_authenticated:
            if 'login' not in request.path:
                return response

        # Determine action type based on HTTP method and path
        action = self._determine_action(request, response)
        if not action:
            return response

        # Get organization from request
        organization = self._get_organization(request)

        # Extract object information from path
        object_type, object_id, object_repr = self._extract_object_info(
            request, response, organization)

        # Get client info
        ip_address = self._get_client_ip(request)
        user_agent = request.META.get('HTTP_USER_AGENT', '')[:500]

        # Build description
        description = self._build_description(request, action, object_type)

        # Calculate request duration
        duration = None
        if hasattr(request, '_audit_start_time'):
            import time
            duration = time.time() - request._audit_start_time

        # Extra data
        extra_data = {
            'method': request.method,
            'status_code': response.status_code,
            'duration': round(duration, 3) if duration else None,
        }

        # Add query params for GET requests
        if request.method == 'GET' and request.GET:
            extra_data['query_params'] = {
                k: (REDACTED if is_sensitive_field(k, request.path) else v)
                for k, v in request.GET.lists()}

        # Add form data for POST requests (excluding passwords)
        if request.method == 'POST' and request.POST:
            form_data = {}
            for key, value in request.POST.items():
                # Don't log sensitive fields
                if is_sensitive_field(key, request.path):
                    form_data[key] = REDACTED
                else:
                    form_data[key] = value[:100]  # Limit length
            extra_data['form_data'] = form_data

        # Log the action
        try:
            user = request.user if request.user.is_authenticated else None
            AuditLog.log(
                user=user,
                action=action,
                organization=organization,
                object_type=object_type,
                object_id=object_id,
                object_repr=object_repr,
                description=description,
                ip_address=ip_address,
                user_agent=user_agent,
                path=request.path,
                extra_data=extra_data,
                success=action != 'login_failed' and 200 <= response.status_code < 400
            )
        except Exception as e:
            # An ordinary request is not undone when its audit entry fails,
            # but the failure is reported (log, administrator alert, system
            # warning). Sensitive operations write their own entry first
            # through audit.guard.require_audit and are refused instead.
            from .health import note_failure
            note_failure(e, operation=f'request {request.method}', required=False)

        return response

    def _determine_action(self, request, response):
        """Determine the action type from request method and path."""
        method = request.method
        path = request.path.lower()

        # Handle authentication
        if 'login' in path:
            if getattr(request, FAILED_SIGN_IN_ATTR, False) and method == 'POST':
                # The form is shown again with 200: the status says nothing.
                return 'login_failed'
            if response.status_code in [200, 302] and request.method == 'POST':
                return 'login'
            elif request.method == 'POST':
                return 'login_failed'
            return None
        elif 'logout' in path:
            return 'logout'

        # Handle CRUD operations
        if method == 'GET':
            # Log detail views (viewing specific objects)
            if self._is_detail_view(request):
                return 'read'
            # Don't log list views to reduce noise
            return None
        elif method == 'POST':
            if 'delete' in path or '/delete/' in path or request.POST.get('_method') == 'DELETE':
                return 'delete'
            elif '/edit/' in path or self._is_update(request):
                return 'update'
            else:
                return 'create'
        elif method in ['PUT', 'PATCH']:
            return 'update'
        elif method == 'DELETE':
            return 'delete'

        return None

    def _is_detail_view(self, request):
        """Check if this is a detail view (viewing a specific object)."""
        import re
        # Match paths like /passwords/123/, /assets/456/, /monitoring/racks/2/, etc.
        # But not /passwords/create/ or /assets/edit/
        if re.search(r'/create/?$', request.path) or re.search(r'/edit/?$', request.path):
            return False
        return bool(re.search(r'/\d+/?$', request.path))

    def _is_update(self, request):
        """Check if POST is actually an update."""
        # `request.resolver_match` is set by the URL dispatcher BEFORE the
        # view runs, but is None for paths that didn't resolve to a view
        # at all. The attribute always exists once the resolver has run,
        # so `hasattr` (which returns True for None values) was the wrong
        # gate — we hit `None.kwargs` and 500'd. Fix v3.17.195: explicit
        # None check.
        rm = getattr(request, 'resolver_match', None)
        if rm is None:
            return False
        return '/edit/' in request.path or 'pk' in rm.kwargs

    def _get_organization(self, request):
        """Get the current organization from request session."""
        from core.models import Organization
        org_id = request.session.get('current_organization_id')
        if org_id:
            # The client CurrentOrganizationMiddleware already read for this
            # session value: no second query for every audited request. A
            # value the view changed (switching clients) is read as before.
            current = getattr(request, 'current_organization', None)
            if current is not None and str(current.pk) == str(org_id):
                return current
            try:
                return Organization.objects.get(id=org_id)
            except Organization.DoesNotExist:
                pass
        return None

    def _extract_object_info(self, request, response, organization=None):
        """Extract object type, ID, and representation from request.

        The representation (the object's name) is recorded only when the
        request was answered (status below 400) and the object belongs to
        the client the entry is filed under. Otherwise the entry would carry
        a name the requester was refused: a customer administrator could
        request another customer's password, asset or client by id and read
        its title in their own audit log (v3.17.681)."""
        object_type = ''
        object_id = None
        object_repr = ''

        # Try to get from URL resolver
        if hasattr(request, 'resolver_match') and request.resolver_match:
            # Get model name from URL pattern
            url_name = request.resolver_match.url_name
            if url_name:
                # Extract model from URL name (e.g., 'password_detail' -> 'password')
                parts = url_name.split('_')
                if len(parts) > 1 and parts[-1] in ['detail', 'edit', 'delete', 'create', 'list']:
                    object_type = '_'.join(parts[:-1])
                elif len(parts) > 0:
                    object_type = parts[0]

            # Get object ID from URL kwargs
            # object_id is a signed 64-bit column: only an int in range is
            # kept. A UUID route's kwarg (int(UUID) is 128 bits), a string or
            # an out-of-range number leaves it unset rather than failing the
            # audit write.
            kwargs = request.resolver_match.kwargs
            raw = kwargs['pk'] if 'pk' in kwargs else kwargs.get('id')
            if type(raw) is int and -(2 ** 63) <= raw <= 2 ** 63 - 1:
                object_id = raw

        # Try to get object representation from context
        if object_id and object_type and getattr(response, 'status_code', 500) < 400:
            object_repr = self._get_object_repr(object_type, object_id, organization,
                                                answered=200 <= response.status_code < 300)

        return object_type, object_id, object_repr

    def _get_object_repr(self, object_type, object_id, organization=None, answered=True):
        """Get string representation of object — '' when it is not one the
        entry's client may name (see `_extract_object_info`)."""
        try:
            # Map common object types to models
            model_map = {
                'password': ('vault', 'Password'),
                'asset': ('assets', 'Asset'),
                'document': ('docs', 'Document'),
                'contact': ('assets', 'Contact'),
                'website_monitor': ('monitoring', 'WebsiteMonitor'),
                'expiration': ('monitoring', 'Expiration'),
                'rack': ('monitoring', 'Rack'),
                'rack_device': ('monitoring', 'RackDevice'),
                'subnet': ('monitoring', 'Subnet'),
                'ip_address': ('monitoring', 'IPAddress'),
                'personal_vault': ('vault', 'PersonalVault'),
                'organization': ('core', 'Organization'),
                'user': ('auth', 'User'),
            }

            model_info = model_map.get(object_type)
            if not model_info:
                return ''

            app_label, model_name = model_info
            content_type = ContentType.objects.get(app_label=app_label, model=model_name.lower())
            model_class = content_type.model_class()

            obj = model_class.objects.get(pk=object_id)
            if not self._repr_belongs(obj, organization, answered):
                return ''
            return str(obj)[:255]
        except Exception:
            return f'{object_type} #{object_id}'

    @staticmethod
    def _repr_belongs(obj, organization, answered):
        """May an audit entry filed under `organization` name `obj`?"""
        from core.models import Organization
        if isinstance(obj, Organization):
            org_id = obj.pk
        elif hasattr(obj, 'organization_id'):
            org_id = obj.organization_id
        else:
            # Not client-owned (users, personal vault): only a page that was
            # actually shown names it, never a redirect.
            return answered
        if organization is None:
            # Global view: only users who reach every client file entries
            # without one, and only they read those entries.
            return answered
        if org_id is None:
            return answered
        from core.utils import descendant_org_ids
        return org_id in descendant_org_ids(organization)

    def _build_description(self, request, action, object_type):
        """Build human-readable description of action."""
        if not request.user.is_authenticated:
            return f"Anonymous {action} attempt"

        user = request.user.username
        action_text = {
            'create': 'created',
            'read': 'viewed',
            'update': 'updated',
            'delete': 'deleted',
            'login': 'logged in',
            'logout': 'logged out',
            'login_failed': 'failed login attempt',
        }.get(action, action)

        if object_type:
            # Make object type more readable
            readable_type = object_type.replace('_', ' ').title()
            return f"{user} {action_text} {readable_type}"
        return f"{user} {action_text}"

    def _get_client_ip(self, request):
        """Client IP; X-Forwarded-For is honoured only from trusted proxies."""
        from core.client_ip import get_client_ip
        return get_client_ip(request)
