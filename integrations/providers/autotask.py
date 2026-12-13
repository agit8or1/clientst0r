"""
Autotask PSA Provider
Implements full integration with Autotask REST API.
"""
import logging
from typing import List, Dict, Optional
from datetime import datetime
from .base import BaseProvider, ProviderError, AuthenticationError

logger = logging.getLogger('integrations')


class AutotaskProvider(BaseProvider):
    """
    Autotask PSA provider.
    Requires credentials: username, secret (API key), integration_code
    Base URL should be the zone-specific API endpoint (e.g., webservices5.autotask.net)
    """
    provider_name = "Autotask PSA"
    supports_companies = True
    supports_contacts = True
    supports_tickets = True
    supports_ticket_notes = True
    supports_projects = True
    supports_agreements = True

    def _get_auth_headers(self):
        """
        Autotask uses API key authentication with username and secret.
        Also requires IntegrationCode for tracking.
        """
        username = self.credentials.get('username', '')
        secret = self.credentials.get('secret', '')
        integration_code = self.credentials.get('integration_code', 'ITDOCS')

        if not all([username, secret]):
            raise AuthenticationError("Missing Autotask credentials")

        return {
            'ApiIntegrationCode': integration_code,
            'UserName': username,
            'Secret': secret,
            'Content-Type': 'application/json',
        }

    def test_connection(self) -> bool:
        """
        Test connection by querying companies with limit 1.
        """
        try:
            response = self._make_request('GET', '/v1.0/Companies/query', params={'search': '{"MaxRecords":1}'})
            return response.status_code == 200
        except Exception as e:
            logger.error(f"Autotask connection test failed: {e}")
            return False

    def list_companies(self, page_size=100, updated_since=None) -> List[Dict]:
        """
        List companies from Autotask.
        Autotask uses POST with JSON query for filtering/pagination.
        """
        companies = []

        # Build filter
        filter_parts = ["isActive eq true"]
        if updated_since:
            date_str = updated_since.strftime('%Y-%m-%dT%H:%M:%S.000Z')
            filter_parts.append(f"lastModifiedDate gt {date_str}")

        query = {
            "MaxRecords": page_size,
            "filter": [{"op": "and", "items": [{"field": part.split()[0], "op": part.split()[1], "value": " ".join(part.split()[2:])} for part in filter_parts]}]
        }

        try:
            # Autotask pagination is cursor-based but simplified here
            response = self._make_request('POST', '/v1.0/Companies/query', json=query)
            data = response.json()

            items = data.get('items', [])
            for raw_company in items:
                companies.append(self.normalize_company(raw_company))

            # TODO: Handle pagination with 'pageDetails' cursor if needed

        except Exception as e:
            logger.error(f"Error fetching Autotask companies: {e}")

        return companies

    def get_company(self, company_id: str) -> Dict:
        """
        Get single company by ID.
        """
        try:
            response = self._make_request('GET', f'/v1.0/Companies/{company_id}')
            data = response.json()
            return self.normalize_company(data.get('item', {}))
        except Exception as e:
            logger.error(f"Error fetching Autotask company {company_id}: {e}")
            raise ProviderError(f"Failed to fetch company: {e}")

    def list_contacts(self, company_id: Optional[str] = None, page_size=100, updated_since=None) -> List[Dict]:
        """
        List contacts from Autotask.
        """
        contacts = []

        filter_parts = ["isActive eq 1"]
        if company_id:
            filter_parts.append(f"companyID eq {company_id}")

        if updated_since:
            date_str = updated_since.strftime('%Y-%m-%dT%H:%M:%S.000Z')
            filter_parts.append(f"lastModifiedDate gt {date_str}")

        query = {
            "MaxRecords": page_size,
            # Simplified filter structure
        }

        try:
            response = self._make_request('POST', '/v1.0/Contacts/query', json=query)
            data = response.json()

            items = data.get('items', [])
            for raw_contact in items:
                contacts.append(self.normalize_contact(raw_contact))

        except Exception as e:
            logger.error(f"Error fetching Autotask contacts: {e}")

        return contacts

    def list_tickets(self, company_id: Optional[str] = None, status: Optional[str] = None,
                     updated_since: Optional[datetime] = None, page_size=100) -> List[Dict]:
        """
        List tickets from Autotask.
        """
        tickets = []

        filter_parts = []
        if company_id:
            filter_parts.append(f"companyID eq {company_id}")

        if status:
            # Map generic status to Autotask status IDs (simplified)
            filter_parts.append(f"status eq {status}")

        if updated_since:
            date_str = updated_since.strftime('%Y-%m-%dT%H:%M:%S.000Z')
            filter_parts.append(f"lastActivityDate gt {date_str}")

        query = {
            "MaxRecords": page_size,
        }

        try:
            response = self._make_request('POST', '/v1.0/Tickets/query', json=query)
            data = response.json()

            items = data.get('items', [])
            for raw_ticket in items:
                tickets.append(self.normalize_ticket(raw_ticket))

        except Exception as e:
            logger.error(f"Error fetching Autotask tickets: {e}")

        return tickets

    def get_ticket(self, ticket_id: str) -> Dict:
        """
        Get single ticket by ID.
        """
        try:
            response = self._make_request('GET', f'/v1.0/Tickets/{ticket_id}')
            data = response.json()
            return self.normalize_ticket(data.get('item', {}))
        except Exception as e:
            logger.error(f"Error fetching Autotask ticket {ticket_id}: {e}")
            raise ProviderError(f"Failed to fetch ticket: {e}")

    def normalize_company(self, raw_data: Dict) -> Dict:
        """
        Normalize Autotask company to standard format.
        """
        address_parts = []
        if raw_data.get('address1'):
            address_parts.append(raw_data['address1'])
        if raw_data.get('address2'):
            address_parts.append(raw_data['address2'])
        if raw_data.get('city'):
            address_parts.append(raw_data['city'])
        if raw_data.get('state'):
            address_parts.append(raw_data['state'])
        if raw_data.get('postalCode'):
            address_parts.append(raw_data['postalCode'])

        return {
            'external_id': str(raw_data.get('id', '')),
            'name': raw_data.get('companyName', ''),
            'phone': raw_data.get('phone', ''),
            'website': raw_data.get('webAddress', ''),
            'address': ', '.join(address_parts),
            'raw_data': raw_data,
        }

    def normalize_contact(self, raw_data: Dict) -> Dict:
        """
        Normalize Autotask contact to standard format.
        """
        return {
            'external_id': str(raw_data.get('id', '')),
            'company_id': str(raw_data.get('companyID', '')),
            'first_name': raw_data.get('firstName', ''),
            'last_name': raw_data.get('lastName', ''),
            'email': raw_data.get('emailAddress', ''),
            'phone': raw_data.get('mobilePhone', '') or raw_data.get('phone', ''),
            'title': raw_data.get('title', ''),
            'raw_data': raw_data,
        }

    # ---- Ticket status -----------------------------------------------------
    # Autotask ticket statuses are a per-instance picklist: the values are
    # integers and each instance can rename, add or retire them. A value is
    # mapped to Clientst0r's generic status (PSATicket.STATUS_CHOICES) from,
    # in order:
    #   1. the connection's own mapping, field_mappings['ticket_status_map']
    #      ({"<value>": "<generic status>"}), which always wins;
    #   2. the labels of the instance's Tickets.status picklist
    #      (GET /v1.0/Tickets/entityInformation/fields), fetched once per
    #      provider instance and cached for an hour;
    #   3. Autotask's out-of-the-box values, used only when neither of the
    #      above knows the value.
    # Anything still unknown is `new` (an open ticket, never silently closed)
    # and is logged once per provider instance with the numeric value only.
    STATUS_MAP_KEY = 'ticket_status_map'
    UNKNOWN_STATUS = 'new'
    GENERIC_STATUSES = ('new', 'in_progress', 'waiting', 'resolved', 'closed')
    DEFAULT_STATUS_MAP = {
        '1': 'new',          # New
        '5': 'closed',       # Complete
        '7': 'waiting',      # Waiting Customer
        '8': 'in_progress',  # In Progress
    }
    STATUS_LABEL_CACHE_SECONDS = 3600
    # Checked in order; the first keyword found in the lower-cased label wins.
    _STATUS_LABEL_KEYWORDS = (
        ('complete', 'closed'), ('closed', 'closed'), ('cancel', 'closed'),
        ('resolved', 'resolved'),
        ('waiting', 'waiting'), ('on hold', 'waiting'), ('pending', 'waiting'),
        ('in progress', 'in_progress'), ('dispatched', 'in_progress'), ('escalat', 'in_progress'),
        ('assigned', 'in_progress'), ('scheduled', 'in_progress'),
        ('new', 'new'),
    )

    def _configured_status_map(self) -> Dict[str, str]:
        mappings = getattr(self.connection, 'field_mappings', None) or {}
        raw = mappings.get(self.STATUS_MAP_KEY) if isinstance(mappings, dict) else None
        if not isinstance(raw, dict):
            return {}
        return {str(k).strip(): v for k, v in raw.items()
                if isinstance(v, str) and v in self.GENERIC_STATUSES}

    @classmethod
    def status_from_label(cls, label) -> Optional[str]:
        text = str(label or '').strip().lower()
        if not text:
            return None
        for keyword, status in cls._STATUS_LABEL_KEYWORDS:
            if keyword in text:
                return status
        return None

    def _status_label_cache_key(self):
        return f'integrations:autotask:ticket_status_labels:{getattr(self.connection, "pk", None)}'

    def _fetch_status_labels(self) -> Dict[str, str]:
        """{value: label} for the instance's Tickets.status picklist; {} when
        the metadata cannot be read (the defaults then apply)."""
        try:
            response = self._make_request('GET', '/v1.0/Tickets/entityInformation/fields')
            fields = (response.json() or {}).get('fields') or []
        except Exception as exc:
            logger.warning("Autotask: ticket status picklist unavailable (%s); using defaults",
                           type(exc).__name__)
            return {}
        for field in fields:
            if isinstance(field, dict) and str(field.get('name', '')).lower() == 'status':
                return {str(v.get('value')): str(v.get('label') or '')
                        for v in (field.get('picklistValues') or [])
                        if isinstance(v, dict) and v.get('value') is not None}
        return {}

    def _status_labels(self) -> Dict[str, str]:
        if getattr(self, '_status_labels_memo', None) is None:
            from django.core.cache import cache
            key = self._status_label_cache_key()
            labels = None
            if getattr(self.connection, 'pk', None) is not None:
                labels = cache.get(key)
            if labels is None:
                labels = self._fetch_status_labels()
                if labels and getattr(self.connection, 'pk', None) is not None:
                    cache.set(key, labels, self.STATUS_LABEL_CACHE_SECONDS)
            self._status_labels_memo = labels
        return self._status_labels_memo

    def map_ticket_status(self, value) -> str:
        key = str(value if value is not None else '').strip()
        configured = self._configured_status_map()
        if key in configured:
            return configured[key]
        if key:
            from_label = self.status_from_label(self._status_labels().get(key))
            if from_label:
                return from_label
            if key in self.DEFAULT_STATUS_MAP:
                return self.DEFAULT_STATUS_MAP[key]
        logged = self.__dict__.setdefault('_unknown_statuses_logged', set())
        if key not in logged:
            logged.add(key)
            shown = key if key.isdigit() and len(key) <= 6 else 'non-numeric'
            logger.warning("Autotask connection %s: unmapped ticket status value %s; treated as '%s'. "
                           "Map it in the connection's %s.", getattr(self.connection, 'pk', None),
                           shown, self.UNKNOWN_STATUS, self.STATUS_MAP_KEY)
        return self.UNKNOWN_STATUS

    def normalize_ticket(self, raw_data: Dict) -> Dict:
        """
        Normalize Autotask ticket to standard format.
        """
        status = self.map_ticket_status(raw_data.get('status', 1))

        # Map priority (Autotask uses 1-4)
        priority_map = {
            '1': 'urgent',
            '2': 'high',
            '3': 'medium',
            '4': 'low',
        }
        at_priority = str(raw_data.get('priority', '3'))
        priority = priority_map.get(at_priority, 'medium')

        return {
            'external_id': str(raw_data.get('id', '')),
            'company_id': str(raw_data.get('companyID', '')),
            'contact_id': str(raw_data.get('contactID', '')) if raw_data.get('contactID') else None,
            'ticket_number': raw_data.get('ticketNumber', ''),
            'subject': raw_data.get('title', ''),
            'description': raw_data.get('description', ''),
            'status': status,
            'priority': priority,
            'created_at': self._parse_datetime(raw_data.get('createDate')),
            'updated_at': self._parse_datetime(raw_data.get('lastActivityDate')),
            'raw_data': raw_data,
        }

    def _parse_datetime(self, date_string: Optional[str]) -> Optional[datetime]:
        """Parse Autotask datetime string."""
        if not date_string:
            return None
        try:
            # Autotask format: 2023-01-15T10:30:00.000Z
            return datetime.strptime(date_string, '%Y-%m-%dT%H:%M:%S.%fZ')
        except Exception:
            try:
                return datetime.strptime(date_string, '%Y-%m-%dT%H:%M:%SZ')
            except Exception:
                return None

    # Autotask TicketNote picklists. `publish` decides who can read the note,
    # so the two values are named rather than inlined: 1 keeps the note inside
    # Autotask, 2 also exposes it to the client portal. If either value is ever
    # wrong for a tenant, it must be wrong in the safe direction — a note that
    # stays internal — so `internal` maps to 1 and nothing else does.
    PUBLISH_INTERNAL_ONLY = 1
    PUBLISH_ALL_INCLUDING_PORTAL = 2
    NOTE_TYPE_TASK_NOTES = 1

    def add_ticket_note(self, ticket_id: str, note: str, internal: bool = False) -> bool:
        """
        Append a note to an Autotask ticket.

        Autotask exposes ticket notes as a child collection of the ticket and
        requires a title on every note, which the body does not supply, so the
        first line of the note is reused (Autotask caps the field at 250).
        """
        if not ticket_id:
            logger.error("Autotask: cannot add a note without a ticket id")
            return False

        try:
            numeric_id = int(str(ticket_id).strip())
        except (TypeError, ValueError):
            logger.error(f"Autotask: ticket id {ticket_id!r} is not numeric")
            return False

        title = (note or '').strip().splitlines()[0] if (note or '').strip() else 'Note'

        try:
            self._make_request(
                'POST',
                f'/v1.0/Tickets/{numeric_id}/Notes',
                json={
                    'ticketID': numeric_id,
                    'title': title[:250],
                    'description': note,
                    'noteType': self.NOTE_TYPE_TASK_NOTES,
                    'publish': (
                        self.PUBLISH_INTERNAL_ONLY if internal
                        else self.PUBLISH_ALL_INCLUDING_PORTAL
                    ),
                },
            )
            logger.info(f"Autotask: added note to ticket {numeric_id}")
            return True
        except Exception as e:
            logger.error(f"Autotask: failed to add note to ticket {numeric_id}: {e}")
            return False
