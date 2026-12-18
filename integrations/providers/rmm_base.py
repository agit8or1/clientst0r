"""
Base provider class for RMM integrations.
All RMM providers must implement this interface.
"""
import logging
from typing import List, Dict, Optional
from datetime import datetime, timezone
from .base import BaseProvider, ProviderError, AuthenticationError, RateLimitError  # noqa: F401 -- re-exported: the RMM providers import these from rmm_base

logger = logging.getLogger('integrations')



def standard_os_type(os_name: str) -> str:
    """Map an RMM's operating-system text to windows / macos / linux / ios / android / other.

    Shared by the ConnectWise Automate and Datto RMM providers (153.51), whose
    copies were identical. Other providers keep their own mapping: their rules
    differ (empty text, extra distributions, word matching) and merging them
    would change stored values.
    """
    os_lower = (os_name or '').lower()
    if 'windows' in os_lower:
        return 'windows'
    if 'mac' in os_lower or 'darwin' in os_lower or 'os x' in os_lower:
        return 'macos'
    if 'linux' in os_lower or 'ubuntu' in os_lower or 'centos' in os_lower or 'debian' in os_lower:
        return 'linux'
    if 'ios' in os_lower:
        return 'ios'
    if 'android' in os_lower:
        return 'android'
    return 'other'


class BaseRMMProvider(BaseProvider):
    """
    Base RMM provider class extending BaseProvider.
    All RMM providers must inherit from this and implement the RMM-specific methods.
    """

    # Provider capabilities (override in subclasses)
    supports_devices = True
    supports_alerts = True
    supports_software = False
    supports_network_config = False
    supports_monitoring = True

    # RMM providers don't need PSA-specific methods
    supports_companies = False
    supports_contacts = False
    supports_tickets = False

    # Links into the vendor's web console (see providers/rmm/console.py):
    # 'static' builds the URL from synced data, 'on_demand' asks the vendor
    # API for a short-lived URL when the technician clicks, 'none' offers no
    # link (the page shows a copyable device name and ID instead).
    console_link_mode = 'none'
    # Button text for the link; blank means "Open in <provider name>".
    console_link_label = ''

    @classmethod
    def console_hosts(cls, connection):
        """Hosts a console link for this connection may point at."""
        return set()

    @classmethod
    def device_console_url(cls, connection, device):
        """A per-device console URL built from synced data, or ''."""
        return ''

    def fetch_console_url(self, device):
        """For 'on_demand' providers: ask the vendor for a console URL."""
        return ''

    # Required methods for all RMM providers

    def list_devices(self, page_size=100, updated_since=None) -> List[Dict]:
        """
        List devices/assets from RMM.

        Args:
            page_size: Maximum number of devices to return per page (default 100)
            updated_since: Optional datetime - only return devices updated after this time

        Returns:
            List of normalized device dicts with keys:
                - external_id: str
                - device_name: str
                - device_type: str (workstation, server, laptop, network, mobile, virtual, unknown)
                - manufacturer: str
                - model: str
                - serial_number: str
                - os_type: str (windows, linux, macos, ios, android, other)
                - os_version: str
                - hostname: str
                - ip_address: str
                - mac_address: str
                - is_online: bool
                - last_seen: datetime
                - raw_data: dict

        Raises:
            ProviderError: On API errors
            AuthenticationError: On auth failures
            RateLimitError: On rate limit exceeded
        """
        raise NotImplementedError("Subclass must implement list_devices()")

    def get_device(self, device_id: str) -> Dict:
        """
        Get single device by ID.

        Args:
            device_id: External device ID from RMM

        Returns:
            Normalized device dict (same format as list_devices)

        Raises:
            ProviderError: On API errors or device not found
        """
        raise NotImplementedError("Subclass must implement get_device()")

    def list_alerts(self, device_id=None, status=None, updated_since=None, page_size=100) -> List[Dict]:
        """
        List monitoring alerts.

        Args:
            device_id: Optional - filter alerts for specific device
            status: Optional - filter by status (active, resolved)
            updated_since: Optional datetime - only return alerts updated after this time
            page_size: Maximum number of alerts to return per page (default 100)

        Returns:
            List of normalized alert dicts with keys:
                - external_id: str
                - device_id: str (external device ID)
                - alert_type: str
                - message: str
                - severity: str (info, warning, error, critical)
                - status: str (active, acknowledged, resolved, closed)
                - triggered_at: datetime
                - resolved_at: datetime (optional)
                - raw_data: dict

        Raises:
            ProviderError: On API errors
        """
        raise NotImplementedError("Subclass must implement list_alerts()")

    def list_software(self, device_id: str) -> List[Dict]:
        """
        List software installed on device.

        Args:
            device_id: External device ID from RMM

        Returns:
            List of normalized software dicts with keys:
                - external_id: str (optional)
                - name: str
                - version: str
                - vendor: str
                - install_date: datetime (optional)
                - raw_data: dict

        Raises:
            ProviderError: On API errors
            NotImplementedError: If provider doesn't support software inventory
        """
        if not self.supports_software:
            raise NotImplementedError(f"{self.provider_name} does not support software inventory")
        raise NotImplementedError("Subclass must implement list_software()")

    # Normalization methods (must be implemented by subclasses)

    def normalize_device(self, raw_data: Dict) -> Dict:
        """
        Normalize device data from provider-specific format to standard format.

        Args:
            raw_data: Provider-specific device data

        Returns:
            Normalized device dict (see list_devices for format)
        """
        raise NotImplementedError("Subclass must implement normalize_device()")

    def normalize_alert(self, raw_data: Dict) -> Dict:
        """
        Normalize alert data from provider-specific format to standard format.

        Args:
            raw_data: Provider-specific alert data

        Returns:
            Normalized alert dict (see list_alerts for format)
        """
        raise NotImplementedError("Subclass must implement normalize_alert()")

    def normalize_software(self, raw_data: Dict) -> Dict:
        """
        Normalize software data from provider-specific format to standard format.

        Args:
            raw_data: Provider-specific software data

        Returns:
            Normalized software dict (see list_software for format)
        """
        raise NotImplementedError("Subclass must implement normalize_software()")

    # Helper methods

    def _parse_datetime(self, date_string: Optional[str]) -> Optional[datetime]:
        """
        Parse provider datetime string to Python datetime.
        Override in subclass if provider has non-standard format.
        Also handles Unix timestamps (integers or numeric strings).

        Args:
            date_string: ISO 8601 datetime string, Unix timestamp, or None

        Returns:
            datetime object or None
        """
        if not date_string:
            return None
        try:
            # Unix timestamps: seconds (NinjaOne) or milliseconds (Datto RMM).
            # Anything past 1e11 seconds is the year 5138, so it must be ms.
            try:
                timestamp = float(date_string)
            except (ValueError, TypeError):
                timestamp = None
            if timestamp is not None:
                if timestamp > 1e11:
                    timestamp /= 1000.0
                return datetime.fromtimestamp(timestamp, tz=timezone.utc)

            # Try ISO 8601 format with Z timezone
            parsed = datetime.fromisoformat(date_string.replace('Z', '+00:00'))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except (ValueError, AttributeError, TypeError, OverflowError, OSError):
            return None

    def _parse_location(self, location_string: Optional[str]) -> tuple[Optional[float], Optional[float]]:
        """
        Parse location string to latitude and longitude.
        Supports formats like "lat,lon" or "-32.238923,101.393939".

        Args:
            location_string: Location string from RMM (e.g., "lat,lon")

        Returns:
            Tuple of (latitude, longitude) or (None, None) if invalid
        """
        if not location_string:
            return None, None

        try:
            # Handle string format "lat,lon"
            if isinstance(location_string, str) and ',' in location_string:
                parts = location_string.strip().split(',')
                if len(parts) == 2:
                    latitude = float(parts[0].strip())
                    longitude = float(parts[1].strip())

                    # Validate ranges
                    if -90 <= latitude <= 90 and -180 <= longitude <= 180:
                        return latitude, longitude

            # Handle dict format {"lat": x, "lon": y} or {"latitude": x, "longitude": y}
            elif isinstance(location_string, dict):
                lat = location_string.get('lat') or location_string.get('latitude')
                lon = location_string.get('lon') or location_string.get('longitude')
                if lat is not None and lon is not None:
                    latitude = float(lat)
                    longitude = float(lon)
                    if -90 <= latitude <= 90 and -180 <= longitude <= 180:
                        return latitude, longitude
        except (ValueError, TypeError, AttributeError):
            pass

        return None, None

    def _paginate(self, method, endpoint, params=None, page_param='page', page_size_param='pageSize',
                  per_page=100, max_pages=None):
        """
        Helper method for paginated API calls.
        Override in subclass if provider uses different pagination scheme.

        Args:
            method: HTTP method ('GET', 'POST', etc.)
            endpoint: API endpoint path
            params: Query parameters dict
            page_param: Name of page parameter (default 'page')
            page_size_param: Name of page size parameter (default 'pageSize')
            per_page: Number of items per page (default 100)
            max_pages: Maximum number of pages to fetch (default unlimited)

        Yields:
            Individual items from paginated responses
        """
        if params is None:
            params = {}

        page = 1
        while True:
            if max_pages and page > max_pages:
                break

            params[page_param] = page
            params[page_size_param] = per_page

            response = self._make_request(method, endpoint, params=params)
            data = response.json()

            # Handle different pagination response formats
            # Override this method if provider uses different structure
            if isinstance(data, list):
                items = data
            elif isinstance(data, dict):
                # Try common pagination keys
                items = data.get('results') or data.get('data') or data.get('items') or []
            else:
                items = []

            if not items:
                break

            for item in items:
                yield item

            # Stop if we got fewer items than requested (last page)
            if len(items) < per_page:
                break

            page += 1
