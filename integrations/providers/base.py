"""
Base provider class for PSA integrations.
All providers must implement this interface.
"""
import contextlib
import functools
import logging
import time
import requests
from urllib3.util.retry import Retry
from typing import List, Dict, Optional
from datetime import datetime, timezone as dt_timezone

from core.safe_http import (
    BlockedDestinationError, UnsafeURLError, configured_service_policy, guard_session, validate_url,
)

logger = logging.getLogger('integrations')


def utc_from_formats(text, formats):
    """A provider timestamp in UTC (aware), or None.

    The formats carry no offset: the PSA APIs that use them (Autotask and
    ConnectWise with a literal 'Z', Halo without one) send UTC. A naive value
    would be read in the install's time zone when saved (117.137).
    """
    for fmt in formats:
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=dt_timezone.utc)
        except (TypeError, ValueError):
            continue
    return None


class ProviderError(Exception):
    """Base exception for provider errors."""
    pass


class AuthenticationError(ProviderError):
    """Authentication failed."""
    pass


class RateLimitError(ProviderError):
    """Rate limit exceeded."""
    pass


# A user who clicked "Test connection" or a console link is waiting on the
# page: connect <= 5 s, read <= 10 s per request, one retry, 15 s in total
# (docs/ux/STANDALONE_REQUIREMENTS.md F1, F11). Background syncs keep the
# 30 s / 3 retries budget below.
INTERACTIVE_TIMEOUT = (5, 10)
INTERACTIVE_RETRIES = 1
INTERACTIVE_TOTAL_SECONDS = 15

# Provider methods that only run because somebody asked for them in a request
# (or as a cheap pre-check): wrapped with BaseProvider.interactive().
INTERACTIVE_METHODS = ('test_connection', 'fetch_console_url')


def _interactive_method(fn):
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        with self.interactive():
            return fn(self, *args, **kwargs)
    wrapper._interactive_wrapped = True
    return wrapper


class BaseProvider:
    """
    Base provider class with common HTTP client and interface.
    All PSA providers must inherit from this and implement the abstract methods.
    """

    _interactive_deadline = None

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        for name in INTERACTIVE_METHODS:
            fn = cls.__dict__.get(name)
            if callable(fn) and not getattr(fn, '_interactive_wrapped', False):
                setattr(cls, name, _interactive_method(fn))

    @contextlib.contextmanager
    def interactive(self, total=INTERACTIVE_TOTAL_SECONDS):
        """Short budget for a call a person is waiting on: bounded connect and
        read timeouts, at most one retry and a total deadline. Nested use
        keeps the outer deadline."""
        if self._interactive_deadline is not None:
            yield self
            return
        try:
            adapter = self.session.get_adapter(self.base_url)
            saved = adapter.max_retries
        except Exception:   # a session without adapters (a test double): budget only
            adapter = saved = None
        if adapter is not None:
            adapter.max_retries = Retry(total=INTERACTIVE_RETRIES, backoff_factor=0.5,
                                        status_forcelist=[429, 500, 502, 503, 504],
                                        allowed_methods=["HEAD", "GET", "OPTIONS"])
        self._interactive_deadline = time.monotonic() + total
        try:
            yield self
        finally:
            self._interactive_deadline = None
            if adapter is not None:
                adapter.max_retries = saved

    # Provider metadata
    provider_name = "Base Provider"
    supports_companies = True
    supports_contacts = True
    supports_tickets = True
    supports_projects = False
    supports_agreements = False
    supports_webhooks = False
    supports_ticket_notes = False

    def __init__(self, connection):
        """
        Initialize provider with PSAConnection.
        """
        self.connection = connection
        self.base_url = connection.base_url.rstrip('/')

        # Security: Validate base_url to prevent SSRF
        self._validate_base_url(self.base_url)

        self.credentials = connection.get_credentials()
        self.session = self._create_session()

    def _validate_base_url(self, url):
        """
        Validate base URL to prevent SSRF attacks.
        Raises ProviderError if URL is invalid or unsafe.

        This checks the URL text only. The authoritative check is in the
        session (core.safe_http): every connection's resolved address is
        validated at connect time, which also covers redirects and DNS that
        changes after this point.
        """
        try:
            validate_url(url, configured_service_policy())
        except UnsafeURLError as e:
            raise ProviderError(
                f"Base URL not allowed ({e}). To connect to self-hosted services on "
                f"private networks, set ALLOW_PRIVATE_IP_INTEGRATIONS=True in your .env file."
            ) from None

    def _create_session(self):
        """
        Create requests session with retry logic and timeouts.

        Connections go through the SSRF guard (core.safe_http): internal
        addresses are refused unless ALLOW_PRIVATE_IP_INTEGRATIONS is set,
        and cloud metadata endpoints are refused always.
        """
        session = requests.Session()

        # Retry strategy: 3 retries with exponential backoff
        retry_strategy = Retry(
            total=3,
            backoff_factor=1,
            status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=["HEAD", "GET", "OPTIONS"]
        )

        return guard_session(session, configured_service_policy(), max_retries=retry_strategy)

    def _timeout(self, default=30):
        """The timeout for a request made outside _make_request."""
        if self._interactive_deadline is None:
            return default
        remaining = max(self._interactive_deadline - time.monotonic(), 0.1)
        return (min(INTERACTIVE_TIMEOUT[0], remaining), min(INTERACTIVE_TIMEOUT[1], remaining))

    def _make_request(self, method, endpoint, **kwargs):
        """
        Make HTTP request with error handling and logging.
        Subclasses should call this for all API requests.
        """
        url = f"{self.base_url}/{endpoint.lstrip('/')}"

        # Set default timeout if not provided
        kwargs.setdefault('timeout', 30)
        if self._interactive_deadline is not None:
            remaining = self._interactive_deadline - time.monotonic()
            if remaining <= 0:
                logger.error(f"Interactive time budget used up for {self.provider_name}")
                raise ProviderError("Request timeout")
            connect, read = INTERACTIVE_TIMEOUT
            kwargs['timeout'] = (min(connect, remaining), min(read, remaining))

        # Add authentication headers (implemented by subclass). Caller-supplied
        # headers are applied last and win: a provider that has to post a
        # form-encoded body needs to override the Content-Type its auth headers
        # declare, and there is no auth header a caller has reason to replace.
        headers = dict(self._get_auth_headers())
        headers.update(kwargs.pop('headers', {}))
        kwargs['headers'] = headers

        try:
            logger.debug(f"{method.upper()} {url}")
            response = self.session.request(method, url, **kwargs)

            # Check for rate limiting
            if response.status_code == 429:
                logger.warning(f"Rate limit hit for {self.provider_name}")
                raise RateLimitError("Rate limit exceeded")

            # Check for auth errors
            if response.status_code == 401:
                logger.error(f"Authentication failed for {self.provider_name}")
                raise AuthenticationError("Authentication failed")

            # Raise for other HTTP errors
            response.raise_for_status()

            return response

        except requests.exceptions.Timeout:
            logger.error(f"Timeout connecting to {self.provider_name}")
            raise ProviderError(f"Request timeout")

        except BlockedDestinationError as e:
            logger.error(f"SSRF guard refused connection for {self.provider_name}: {e}")
            raise ProviderError(f"Connection refused by address policy: {e}")

        except requests.exceptions.ConnectionError as e:
            logger.error(f"Connection error to {self.provider_name}: {e}")
            raise ProviderError(f"Connection failed: {e}")

        except requests.exceptions.HTTPError as e:
            logger.error(f"HTTP error from {self.provider_name}: {e}")
            raise ProviderError(f"HTTP error: {e}")

    def _get_auth_headers(self):
        """
        Get authentication headers for requests.
        Must be implemented by subclass.
        """
        raise NotImplementedError("Subclass must implement _get_auth_headers()")

    def _paginate(self, endpoint, params=None, page_size=100):
        """
        Generic pagination helper. Override if provider uses different pagination.
        This is a simple example - subclasses should implement based on their API.
        """
        raise NotImplementedError("Subclass must implement _paginate() if using pagination")

    # Required methods - must be implemented by all providers

    def test_connection(self) -> bool:
        """
        Test connection to PSA. Returns True if successful.
        """
        raise NotImplementedError("Subclass must implement test_connection()")

    def list_companies(self, page_size=100, updated_since=None) -> List[Dict]:
        """
        List companies/clients.
        Returns list of normalized company dicts.
        """
        raise NotImplementedError("Subclass must implement list_companies()")

    def get_company(self, company_id: str) -> Dict:
        """
        Get single company by ID.
        Returns normalized company dict.
        """
        raise NotImplementedError("Subclass must implement get_company()")

    def list_contacts(self, company_id: Optional[str] = None, page_size=100, updated_since=None) -> List[Dict]:
        """
        List contacts, optionally filtered by company.
        Returns list of normalized contact dicts.
        """
        raise NotImplementedError("Subclass must implement list_contacts()")

    def list_tickets(self, company_id: Optional[str] = None, status: Optional[str] = None,
                     updated_since: Optional[datetime] = None, page_size=100) -> List[Dict]:
        """
        List tickets/service requests.
        Returns list of normalized ticket dicts.
        """
        raise NotImplementedError("Subclass must implement list_tickets()")

    def get_ticket(self, ticket_id: str) -> Dict:
        """
        Get single ticket by ID.
        Returns normalized ticket dict.
        """
        raise NotImplementedError("Subclass must implement get_ticket()")

    # Optional methods - implement if provider supports them

    def add_ticket_note(self, ticket_id: str, note: str, internal: bool = False) -> bool:
        """
        Append a note / comment to an existing ticket.

        `internal` asks for a note the end customer cannot see. A provider that
        cannot honour that distinction must not silently publish the note to the
        customer: it should leave `supports_ticket_notes` False instead.

        Returns True only when the PSA accepted the note.
        """
        if not self.supports_ticket_notes:
            raise NotImplementedError(f"{self.provider_name} does not support ticket notes")
        raise NotImplementedError("Subclass must implement add_ticket_note()")

    def list_projects(self, company_id: Optional[str] = None) -> List[Dict]:
        """
        List projects.
        """
        if not self.supports_projects:
            raise NotImplementedError(f"{self.provider_name} does not support projects")
        raise NotImplementedError("Subclass must implement list_projects()")

    def list_agreements(self, company_id: Optional[str] = None) -> List[Dict]:
        """
        List agreements/contracts.
        """
        if not self.supports_agreements:
            raise NotImplementedError(f"{self.provider_name} does not support agreements")
        raise NotImplementedError("Subclass must implement list_agreements()")

    def search(self, query: str, entity_types: List[str] = None) -> Dict[str, List[Dict]]:
        """
        Generic search across entity types.
        Returns dict with keys for each entity type containing list of results.
        """
        raise NotImplementedError("Subclass must implement search()")

    # Normalization helpers

    def normalize_company(self, raw_data: Dict) -> Dict:
        """
        Normalize company data to standard format.
        Must be implemented by subclass.
        """
        raise NotImplementedError("Subclass must implement normalize_company()")

    def normalize_contact(self, raw_data: Dict) -> Dict:
        """
        Normalize contact data to standard format.
        """
        raise NotImplementedError("Subclass must implement normalize_contact()")

    def normalize_ticket(self, raw_data: Dict) -> Dict:
        """
        Normalize ticket data to standard format.
        """
        raise NotImplementedError("Subclass must implement normalize_ticket()")

    # Utility methods

    def _parse_datetime(self, datetime_str):
        """
        Parse datetime string from provider into timezone-aware datetime.
        Handles various formats and returns None for empty/invalid values.

        Args:
            datetime_str: String datetime from provider API, or None

        Returns:
            Timezone-aware datetime object, or None if invalid/empty
        """
        from django.utils import timezone
        from dateutil import parser as date_parser

        if not datetime_str:
            return None

        # Handle already-parsed datetime objects
        if isinstance(datetime_str, datetime):
            # Make timezone-aware if naive
            if timezone.is_naive(datetime_str):
                return timezone.make_aware(datetime_str)
            return datetime_str

        # Try parsing string
        try:
            # Use dateutil parser for flexible parsing
            dt = date_parser.parse(datetime_str)

            # Make timezone-aware if naive
            if timezone.is_naive(dt):
                dt = timezone.make_aware(dt)

            return dt

        except (ValueError, TypeError, AttributeError) as e:
            logger.warning(f"Failed to parse datetime '{datetime_str}': {e}")
            return None
