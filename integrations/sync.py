"""
PSA and RMM sync engines
Handles synchronization of data from PSA and RMM systems to local database.
"""
import logging
import hashlib
import json
from datetime import timedelta
from django.utils import timezone
from django.db import transaction
from .models import (
    PSACompany, PSAContact, PSATicket,
    RMMConnection, RMMDevice, RMMAlert, RMMSoftware,
    ExternalObjectMap
)
from .providers import get_provider
from .providers.rmm import get_rmm_provider
from . import rmm_snapshots
from .rmm_association import (
    apply_customer_decision, associate, clean_external_id, customer_identity, resolve_customer, set_device_organization,
)
from audit.models import AuditLog

logger = logging.getLogger('integrations')


class SyncError(Exception):
    """Sync-specific error."""
    pass


def summarise_errors(stats):
    """Per-entity error counts as a readable sentence, or '' when there are none.

    `stats` is the per-entity {created, updated, errors} dict both sync classes
    keep.
    """
    failed = [(name, counts.get('errors', 0)) for name, counts in stats.items()
              if counts.get('errors', 0)]
    if not failed:
        return ''
    parts = [f'{count} {name}' for name, count in sorted(failed)]
    return ', '.join(parts) + ' failed to sync'


def apply_sync_outcome(connection, stats, sync_start):
    """Record how the sync actually went, and say so on the connection.

    Both sync classes catch per-record failures, count them and carry on —
    which is right, since one malformed record should not abandon the run. But
    they then wrote `last_sync_status = 'success'` unconditionally, so a sync
    in which *every* record failed reported success with an empty
    `last_error`, and the UI showed a green tick.

    That was compounded by the incremental cursor. `updated_since` is taken
    from `last_sync_at` only when the last status was 'success', so a run that
    silently "succeeded" while dropping every record moved the cursor past
    those records — and the next run asked only for things changed since. The
    dropped records were never offered again unless they changed upstream.
    Permanent data loss, reported as success.

    Recording 'partial' fixes both halves at once: the operator sees that
    something was dropped, and because the status is no longer 'success' the
    next run falls back to a full sync and re-offers the records that failed.
    """
    error_summary = summarise_errors(stats)
    connection.last_sync_at = sync_start
    connection.last_sync_status = 'partial' if error_summary else 'success'
    connection.last_error = error_summary[:500]
    connection.save()
    _record_health(connection, connection.last_sync_status, stats, error_summary, sync_start)
    return error_summary


def _health_kind(connection):
    return 'rmm' if isinstance(connection, RMMConnection) else 'psa'


def _record_health(connection, status, stats, error, when, exc=None):
    """Standard health row (integrations.health) next to the legacy fields,
    plus the monitoring health contract for RMM connections (82.7)."""
    from . import health
    counts = health.stats_counts(stats)
    health.record_sync(connection, _health_kind(connection), status=status,
                       created=counts['created'], updated=counts['updated'],
                       failed=counts['failed'], error=error,
                       update_connection=False, when=when)
    if _health_kind(connection) == 'rmm':
        _record_rmm_collection(connection, stats, error, when, exc)


def _record_rmm_collection(connection, stats, error, when, exc):
    """RMM sync as a monitoring collection. The sync runs an authenticated
    connection test before it lists anything, so an empty alert list from a
    run that got through is a verified quiet window."""
    try:
        from events import source_health as sh
        from events.source_health_store import record_collection
        from . import health
        counts = health.stats_counts(stats)
        committed = counts['created'] + counts['updated']
        open_alerts = None
        if exc is None:
            open_alerts = RMMAlert.objects.filter(connection=connection, status__in=('active', 'acknowledged'),
                                                  resolved_at__isnull=True).count()
        result = sh.CollectionResult(
            attempted_at=when, window_start=None, window_end=when,
            retrieved=committed + counts['failed'], processed=committed + counts['failed'],
            committed=committed, rejected=counts['failed'], error=exc,
            verification=sh.V_CONNECTION_TEST if exc is None else '',
            open_alerts=open_alerts,
            duration_ms=int((timezone.now() - when).total_seconds() * 1000),
            diagnostic=error or '')
        record_collection(connection, 'rmm', result, legacy_status=False)
    except Exception:
        logger.exception('could not record RMM source health for %s', connection)


def record_sync_failure(connection, exc, stats, sync_start):
    """Write a failed run: redacted `last_error` plus standard health."""
    from . import health
    error_msg = health.redact_for(connection, exc)
    connection.last_sync_at = sync_start
    connection.last_sync_status = 'error'
    connection.last_error = error_msg[:500]
    connection.save()
    _record_health(connection, 'error', stats, error_msg, sync_start, exc=exc)
    return error_msg


def fire_sync_webhook(connection, kind, status, stats=None):
    """integration.synced / integration.failed for the connection's org.

    'partial' is a completed sync that dropped records — reported as synced
    with that status. Never raises.
    """
    try:
        from core import webhook_events
        event = 'integration.failed' if status == 'error' else 'integration.synced'
        webhook_events.fire(
            event, connection.organization_id,
            webhook_events.integration_data(connection, kind, status, stats),
        )
    except Exception:
        logger.exception('integration webhook failed for %s', connection)


class PSASync:
    """
    Synchronizes data from a PSA connection to local database.
    """

    def __init__(self, connection):
        self.connection = connection
        self.provider = get_provider(connection)
        self.organization = connection.organization
        self.sync_start = timezone.now()
        self.stats = {
            'companies': {'created': 0, 'updated': 0, 'errors': 0},
            'contacts': {'created': 0, 'updated': 0, 'errors': 0},
            'tickets': {'created': 0, 'updated': 0, 'errors': 0},
            'organizations': {'created': 0, 'updated': 0, 'errors': 0},
        }

    def sync_all(self):
        """
        Sync all enabled entity types, holding the connection's sync lock.
        """
        logger.info(f"Starting sync for {self.connection}")
        if not acquire_sync_lock(self.connection):
            raise SyncAlreadyRunning(
                f"A sync of {self.connection.name} is already running; this one was not started.")
        try:
            return self._sync_all()
        finally:
            release_sync_lock(self.connection)

    def _sync_all(self):
        try:
            # Test connection first
            if not self.provider.test_connection():
                raise SyncError("Connection test failed")

            # Sync in order (companies -> contacts -> tickets)
            if self.connection.sync_companies:
                self.sync_companies()

            if self.connection.sync_contacts:
                self.sync_contacts()

            if self.connection.sync_tickets:
                self.sync_tickets()

            # Update connection status — 'partial' when records were dropped,
            # which also makes the next run a full sync so they are retried.
            error_summary = apply_sync_outcome(
                self.connection, self.stats, self.sync_start)

            AuditLog.log(
                user=None,
                action='sync',
                organization=self.organization,
                object_type='psa_connection',
                object_id=self.connection.id,
                object_repr=str(self.connection),
                description=(f"PSA sync completed with errors ({error_summary}): {self.stats}"
                             if error_summary else f"PSA sync completed: {self.stats}"),
                success=not error_summary
            )
            fire_sync_webhook(self.connection, 'psa',
                              self.connection.last_sync_status, self.stats)

            if error_summary:
                logger.warning(f"Sync completed with errors — {error_summary}: {self.stats}")
            else:
                logger.info(f"Sync completed successfully: {self.stats}")
            return self.stats

        except Exception as e:
            from .health import redact_for
            error_msg = redact_for(self.connection, e)
            logger.error(f"Sync failed for {self.connection}: {error_msg}")

            error_msg = record_sync_failure(self.connection, e, self.stats, self.sync_start)
            fire_sync_webhook(self.connection, 'psa', 'error', self.stats)

            AuditLog.log(
                user=None,
                action='sync',
                organization=self.organization,
                object_type='psa_connection',
                object_id=self.connection.id,
                object_repr=str(self.connection),
                description=f"PSA sync failed: {error_msg}",
                success=False
            )

            raise

    def sync_companies(self):
        """Sync companies from PSA."""
        logger.info(f"Syncing companies for {self.connection}")

        # Get updated_since from last successful sync
        updated_since = None
        if self.connection.last_sync_at and self.connection.last_sync_status == 'success':
            updated_since = self.connection.last_sync_at

        try:
            companies_data = self.provider.list_companies(updated_since=updated_since)

            for company_data in companies_data:
                try:
                    with transaction.atomic():
                        self._upsert_company(company_data)
                except Exception as e:
                    logger.error(f"Error syncing company {company_data.get('external_id')}: {e}")
                    self.stats['companies']['errors'] += 1

        except Exception as e:
            logger.error(f"Error listing companies: {e}")
            raise

    def sync_contacts(self):
        """Sync contacts from PSA."""
        logger.info(f"Syncing contacts for {self.connection}")

        updated_since = None
        if self.connection.last_sync_at and self.connection.last_sync_status == 'success':
            updated_since = self.connection.last_sync_at

        try:
            contacts_data = self.provider.list_contacts(updated_since=updated_since)

            for contact_data in contacts_data:
                try:
                    with transaction.atomic():
                        self._upsert_contact(contact_data)
                except Exception as e:
                    logger.error(f"Error syncing contact {contact_data.get('external_id')}: {e}")
                    self.stats['contacts']['errors'] += 1

        except Exception as e:
            logger.error(f"Error listing contacts: {e}")
            raise

    def sync_tickets(self):
        """Sync tickets from PSA."""
        logger.info(f"Syncing tickets for {self.connection}")

        updated_since = None
        if self.connection.last_sync_at and self.connection.last_sync_status == 'success':
            # Get tickets updated in last 30 days to catch status changes
            updated_since = timezone.now() - timedelta(days=30)

        try:
            tickets_data = self.provider.list_tickets(updated_since=updated_since)

            for ticket_data in tickets_data:
                try:
                    with transaction.atomic():
                        self._upsert_ticket(ticket_data)
                except Exception as e:
                    logger.error(f"Error syncing ticket {ticket_data.get('external_id')}: {e}")
                    self.stats['tickets']['errors'] += 1

        except Exception as e:
            logger.error(f"Error listing tickets: {e}")
            raise

    def _upsert_company(self, company_data):
        """Create or update company."""
        external_id = company_data['external_id']

        # Determine target organization (may import new org if enabled)
        target_org = self._determine_target_organization(company_data)

        # Check if exists
        company, created = PSACompany.objects.update_or_create(
            connection=self.connection,
            external_id=external_id,
            defaults={
                'organization': target_org,
                'name': company_data['name'],
                'phone': company_data.get('phone', ''),
                'website': company_data.get('website', ''),
                'address': company_data.get('address', ''),
                'raw_data': company_data.get('raw_data', {}),
            }
        )

        if created:
            self.stats['companies']['created'] += 1
            logger.debug(f"Created company: {company.name}")
        else:
            self.stats['companies']['updated'] += 1
            logger.debug(f"Updated company: {company.name}")

        # Update mapping
        data_hash = self._hash_data(company_data)
        ExternalObjectMap.objects.update_or_create(
            connection=self.connection,
            external_type='company',
            external_id=external_id,
            defaults={
                'organization': target_org,
                'local_type': 'psa_company',
                'local_id': company.id,
                'external_hash': data_hash,
            }
        )

        return company

    def _determine_target_organization(self, company_data):
        """
        Determine which organization this PSA company should belong to.

        If import_organizations is enabled, attempts to import/create organization
        from PSA company data. Falls back to connection organization.

        Args:
            company_data: Normalized company data from provider

        Returns:
            Organization instance
        """
        if not self.connection.import_organizations:
            # Organization import disabled - use connection's organization,
            # or for a platform connection the company's mapped customer.
            return self._fallback_organization(company_data)

        # Import/create organization for this PSA company
        try:
            from .org_import import import_organization_from_psa, find_existing_organization_by_psa_id

            # Check if organization already exists
            external_id = company_data.get('external_id', '')
            existing_org = find_existing_organization_by_psa_id(self.connection, external_id)

            # Attempt to import/create organization
            imported_org = import_organization_from_psa(self.connection, company_data)

            if imported_org:
                # Track if this was a create or update
                if existing_org:
                    if not hasattr(self.stats, 'organizations'):
                        self.stats['organizations'] = {'created': 0, 'updated': 0, 'errors': 0}
                    self.stats['organizations']['updated'] += 1
                    logger.debug(f"Updated existing organization {imported_org.name} for company {company_data.get('name')}")
                else:
                    if not hasattr(self.stats, 'organizations'):
                        self.stats['organizations'] = {'created': 0, 'updated': 0, 'errors': 0}
                    self.stats['organizations']['created'] += 1
                    logger.info(f"Created new organization {imported_org.name} for company {company_data.get('name')}")

                logger.info(f"PSA company {company_data.get('name')} mapped to organization {imported_org.name}")
                return imported_org
            else:
                # Import returned None - fallback to connection org
                logger.warning(f"Failed to import organization for company {company_data.get('name')}, using connection org")
                return self._fallback_organization(company_data)

        except Exception as e:
            logger.error(f"Error importing organization for company {company_data.get('name')}: {e}")
            if not hasattr(self.stats, 'organizations'):
                self.stats['organizations'] = {'created': 0, 'updated': 0, 'errors': 0}
            self.stats['organizations']['errors'] += 1
            # On error, fallback to connection org
            return self._fallback_organization(company_data)

    @property
    def platform_owned(self):
        return self.connection.organization_id is None

    def _fallback_organization(self, company_data):
        """The customer a company goes to when nothing was imported for it.

        A customer's own connection: that customer, as always. A platform
        connection has no customer of its own: the company keeps the
        customer it was assigned (mapping page or an earlier import), or the
        organization its mapping row names, and otherwise stays unassigned —
        never filed under some organization by default."""
        if not self.platform_owned:
            return self.organization
        from .org_import import find_existing_organization_by_psa_id
        external_id = str(company_data.get('external_id', ''))
        existing = (PSACompany.objects.filter(connection=self.connection, external_id=external_id)
                    .exclude(organization__isnull=True).select_related('organization').first())
        if existing is not None:
            return existing.organization
        mapped = find_existing_organization_by_psa_id(self.connection, external_id)
        if mapped is not None and mapped.is_active:
            return mapped
        return None

    def _row_organization(self, model, external_id, *parents):
        """Customer for a contact or ticket. A customer's own connection files
        them under that customer, as always. A platform connection files them
        with their company (or contact), else keeps what they had, else
        leaves them unassigned."""
        if not self.platform_owned:
            return self.organization
        for parent in parents:
            if parent is not None and parent.organization_id:
                return parent.organization
        existing = (model.objects.filter(connection=self.connection, external_id=external_id)
                    .exclude(organization__isnull=True).select_related('organization').first())
        return existing.organization if existing is not None else None

    def _upsert_contact(self, contact_data):
        """Create or update contact."""
        external_id = contact_data['external_id']

        # Find company if company_id provided
        company = None
        if contact_data.get('company_id'):
            try:
                company = PSACompany.objects.get(
                    connection=self.connection,
                    external_id=contact_data['company_id']
                )
            except PSACompany.DoesNotExist:
                pass

        row_org = self._row_organization(PSAContact, external_id, company)
        contact, created = PSAContact.objects.update_or_create(
            connection=self.connection,
            external_id=external_id,
            defaults={
                'organization': row_org,
                'company': company,
                'first_name': contact_data['first_name'],
                'last_name': contact_data['last_name'],
                'email': contact_data.get('email', ''),
                'phone': contact_data.get('phone', ''),
                'title': contact_data.get('title', ''),
                'raw_data': contact_data.get('raw_data', {}),
            }
        )

        if created:
            self.stats['contacts']['created'] += 1
        else:
            self.stats['contacts']['updated'] += 1

        # Update mapping
        data_hash = self._hash_data(contact_data)
        ExternalObjectMap.objects.update_or_create(
            connection=self.connection,
            external_type='contact',
            external_id=external_id,
            defaults={
                'organization': row_org,
                'local_type': 'psa_contact',
                'local_id': contact.id,
                'external_hash': data_hash,
            }
        )

        return contact

    def _upsert_ticket(self, ticket_data):
        """Create or update ticket."""
        external_id = ticket_data['external_id']

        # Find company
        company = None
        if ticket_data.get('company_id'):
            try:
                company = PSACompany.objects.get(
                    connection=self.connection,
                    external_id=ticket_data['company_id']
                )
            except PSACompany.DoesNotExist:
                pass

        # Find contact
        contact = None
        if ticket_data.get('contact_id'):
            try:
                contact = PSAContact.objects.get(
                    connection=self.connection,
                    external_id=ticket_data['contact_id']
                )
            except PSAContact.DoesNotExist:
                pass

        row_org = self._row_organization(PSATicket, external_id, company, contact)
        ticket, created = PSATicket.objects.update_or_create(
            connection=self.connection,
            external_id=external_id,
            defaults={
                'organization': row_org,
                'company': company,
                'contact': contact,
                'ticket_number': ticket_data.get('ticket_number', external_id),
                'subject': ticket_data['subject'],
                'description': ticket_data.get('description', ''),
                'status': ticket_data.get('status', 'new'),
                'priority': ticket_data.get('priority', 'medium'),
                'external_created_at': ticket_data.get('created_at'),
                'external_updated_at': ticket_data.get('updated_at'),
                'raw_data': ticket_data.get('raw_data', {}),
            }
        )

        if created:
            self.stats['tickets']['created'] += 1
        else:
            self.stats['tickets']['updated'] += 1

        # Update mapping
        data_hash = self._hash_data(ticket_data)
        ExternalObjectMap.objects.update_or_create(
            connection=self.connection,
            external_type='ticket',
            external_id=external_id,
            defaults={
                'organization': row_org,
                'local_type': 'psa_ticket',
                'local_id': ticket.id,
                'external_hash': data_hash,
            }
        )

        return ticket

    def _hash_data(self, data):
        """Generate hash of data for change detection."""
        # Use default=str to handle datetime objects and other non-JSON-serializable types
        data_str = json.dumps(data, sort_keys=True, default=str)
        return hashlib.sha256(data_str.encode()).hexdigest()


class SyncAlreadyRunning(SyncError):
    """Another worker holds this connection's sync lock."""


SYNC_LOCK_MINUTES = 30


def acquire_sync_lock(connection):
    """Take the connection's sync lock in one conditional UPDATE, so two
    processes (a manual sync and the scheduler, or a retry) can't both win.
    For an RMM or a PSA connection (153.85: PSA had none)."""
    now = timezone.now()
    from django.db.models import Q
    got = type(connection).objects.filter(pk=connection.pk).filter(
        Q(sync_lock_until__isnull=True) | Q(sync_lock_until__lt=now)
    ).update(sync_lock_until=now + timedelta(minutes=SYNC_LOCK_MINUTES))
    return bool(got)


def release_sync_lock(connection):
    type(connection).objects.filter(pk=connection.pk).update(sync_lock_until=None)
    connection.sync_lock_until = None


class RMMSync:
    """
    Synchronizes data from an RMM connection to local database.
    Handles devices, alerts, and software inventory.
    """

    def __init__(self, connection):
        self.connection = connection
        self.provider = get_rmm_provider(connection)
        self.organization = connection.organization
        self.sync_start = timezone.now()
        self.stats = {
            'devices': {'created': 0, 'updated': 0, 'mapped': 0, 'review': 0, 'unresolved': 0, 'errors': 0},
            'alerts': {'created': 0, 'updated': 0, 'errors': 0},
            'software': {'created': 0, 'updated': 0, 'deleted': 0, 'errors': 0},
            'organizations': {'created': 0, 'updated': 0, 'errors': 0},
        }
        if rmm_snapshots.collecting(connection, provider=self.provider):
            self.stats['services'] = {'collected': 0, 'errors': 0}
        self._services_done = set()

    def sync_all(self):
        """
        Sync all enabled entity types.
        """
        logger.info(f"Starting RMM sync for {self.connection}")

        if not acquire_sync_lock(self.connection):
            raise SyncAlreadyRunning(
                f"A sync of {self.connection.name} is already running; this one was not started.")
        try:
            return self._sync_all()
        finally:
            release_sync_lock(self.connection)

    def _sync_all(self):
        try:
            # Test connection first
            if not self.provider.test_connection():
                raise SyncError("RMM connection test failed")

            # Sync devices first (required for alerts and software)
            if self.connection.sync_devices:
                self.sync_devices()

            # Sync alerts
            if self.connection.sync_alerts:
                self.sync_alerts()

            # Sync software
            if self.connection.sync_software and self.provider.supports_software:
                self.sync_software()

            # Opt-in service lists, from the provider's existing device
            # route; lists past retention (or of a connection that stopped
            # collecting) are deleted either way.
            if 'services' in self.stats:
                self.sync_services()
            rmm_snapshots.purge(self.connection)

            # 116.14: Customer 360 infrastructure from the stored devices
            # (placement by RMM site, Active Directory domains). Never raises.
            if self.connection.sync_devices:
                from customer360.infra_sync import after_rmm_sync
                after_rmm_sync(self.connection)

            # Update connection status — see `apply_sync_outcome`: 'partial'
            # when records were dropped, which also makes the next run a full
            # sync so they are retried rather than skipped forever.
            error_summary = apply_sync_outcome(
                self.connection, self.stats, self.sync_start)

            AuditLog.log(
                user=None,
                action='sync',
                organization=self.organization,
                object_type='rmm_connection',
                object_id=self.connection.id,
                object_repr=str(self.connection),
                description=(f"RMM sync completed with errors ({error_summary}): {self.stats}"
                             if error_summary else f"RMM sync completed: {self.stats}"),
                success=not error_summary
            )
            fire_sync_webhook(self.connection, 'rmm',
                              self.connection.last_sync_status, self.stats)

            if error_summary:
                logger.warning(f"RMM sync completed with errors — {error_summary}: {self.stats}")
            else:
                logger.info(f"RMM sync completed successfully: {self.stats}")
            return self.stats

        except Exception as e:
            from .health import redact_for
            error_msg = redact_for(self.connection, e)
            logger.error(f"RMM sync failed for {self.connection}: {error_msg}")

            error_msg = record_sync_failure(self.connection, e, self.stats, self.sync_start)
            fire_sync_webhook(self.connection, 'rmm', 'error', self.stats)

            AuditLog.log(
                user=None,
                action='sync',
                organization=self.organization,
                object_type='rmm_connection',
                object_id=self.connection.id,
                object_repr=str(self.connection),
                description=f"RMM sync failed: {error_msg}",
                success=False
            )

            raise

    def sync_devices(self):
        """Sync devices from RMM."""
        logger.info(f"Syncing devices for {self.connection}")

        # Get updated_since from last successful sync
        updated_since = None
        if self.connection.last_sync_at and self.connection.last_sync_status == 'success':
            updated_since = self.connection.last_sync_at

        try:
            devices_data = self.provider.list_devices(updated_since=updated_since)
        except Exception as e:
            logger.error(f"Error listing devices: {e}")
            raise

        for device_data in devices_data:
            external_id = clean_external_id(device_data.get('external_id'))
            if not external_id:
                # Without the RMM's own ID there is nothing to upsert against:
                # a blank ID would merge unrelated devices into one row.
                logger.warning(f"Skipping a {self.connection} device with no ID: "
                               f"{device_data.get('device_name')!r}")
                self.stats['devices']['errors'] += 1
                continue
            device_data = dict(device_data, external_id=external_id)
            try:
                with transaction.atomic():
                    device = self._upsert_device(device_data)
                    if device.is_exposed and (self.connection.map_to_assets or device.linked_asset_id):
                        outcome = associate(device, auto_create=self.connection.map_to_assets,
                                            auto_match=self.connection.map_to_assets)
                        if outcome in ('match', 'create'):
                            self.stats['devices']['mapped'] += 1
                        elif outcome == 'review':
                            self.stats['devices']['review'] += 1
            except Exception as e:
                logger.error(f"Error syncing device {external_id}: {e}")
                self.stats['devices']['errors'] += 1

    def sync_alerts(self):
        """Sync alerts from RMM."""
        logger.info(f"Syncing alerts for {self.connection}")

        updated_since = None
        if self.connection.last_sync_at and self.connection.last_sync_status == 'success':
            # Get alerts from last 7 days to catch status changes
            updated_since = timezone.now() - timedelta(days=7)

        try:
            alerts_data = self.provider.list_alerts(updated_since=updated_since)

            for alert_data in alerts_data:
                try:
                    with transaction.atomic():
                        self._upsert_alert(alert_data)
                except Exception as e:
                    logger.error(f"Error syncing alert {alert_data.get('external_id')}: {e}")
                    self.stats['alerts']['errors'] += 1

        except Exception as e:
            if hasattr(e, 'response') and getattr(e.response, 'status_code', None) == 405:
                logger.warning(f"Alerts endpoint returned 405 for {self.connection} — this TRMM version may not support the /alerts/ endpoint. Skipping alert sync.")
            else:
                logger.error(f"Error listing alerts: {e}")
            self.stats['alerts']['errors'] += 1

    def sync_software(self):
        """Sync software inventory for all devices (online and offline)."""
        logger.info(f"Syncing software for {self.connection}")

        try:
            # Sync all devices — software inventory is valid regardless of current online status
            devices = RMMDevice.objects.filter(connection=self.connection)

            for device in devices:
                try:
                    raw = device.raw_data or {}
                    # TRMM's /software/<int:pk>/ endpoint needs the numeric DB PK, not UUID.
                    # raw_data['id'] is the numeric PK when present. Fall back to external_id
                    # (UUID) so the provider can also try UUID-based paths.
                    numeric_id = raw.get('id')
                    if self.connection.provider_type != 'tactical_rmm':
                        # Only Tactical RMM's software route takes the numeric
                        # key; every other client takes the device's own ID
                        # (and has no `uuid` argument).
                        software_data = self.provider.list_software(device.external_id)
                    else:
                        # Only use as numeric if it's actually an integer (not a UUID string)
                        if numeric_id and not str(numeric_id).replace('-', '').isalpha():
                            rmm_id = str(numeric_id)
                        else:
                            rmm_id = device.external_id
                        software_data = self.provider.list_software(rmm_id, uuid=device.external_id)
                    
                    # Track existing software IDs
                    existing_software_ids = set()
                    
                    for sw_data in software_data:
                        try:
                            sw = self._upsert_software(device, sw_data)
                            existing_software_ids.add(sw.id)
                        except Exception as e:
                            logger.error(f"Error syncing software {sw_data.get('name')} for device {device.external_id}: {e}")
                            self.stats['software']['errors'] += 1
                    
                    # Remove software that no longer exists
                    deleted_count = RMMSoftware.objects.filter(
                        device=device
                    ).exclude(
                        id__in=existing_software_ids
                    ).delete()[0]
                    
                    if deleted_count > 0:
                        self.stats['software']['deleted'] += deleted_count
                        logger.debug(f"Removed {deleted_count} software items from device {device.external_id}")
                        
                except Exception as e:
                    # Stored software is kept: a failed read is not "nothing installed".
                    logger.error(f"Error syncing software for device {device.external_id}: {e}")
                    self.stats['software']['errors'] += 1

        except Exception as e:
            logger.error(f"Error in software sync: {e}")
            raise

    def sync_services(self):
        """Keep each settled device's service list (opt-in), for the
        devices whose list didn't already come with the device payload."""
        devices = RMMDevice.objects.filter(connection=self.connection, organization__isnull=False,
                                           ownership_status=RMMDevice.OWNERSHIP_RESOLVED)
        for device in devices.exclude(pk__in=self._services_done):
            try:
                services = self.provider.list_services(device.external_id)
            except Exception as e:
                logger.error(f"Error collecting services for device {device.external_id}: {e}")
                self.stats['services']['errors'] += 1
                continue
            if services is not None:
                rmm_snapshots.store(device, 'services', services)
                self.stats['services']['collected'] += 1

    def _enrich_raw_data(self, device_data: dict) -> dict:
        """Merge provider-normalized hardware values into raw_data so the
        asset update can find them even when the original API response uses
        different/absent field names. Lists kept as snapshots (services)
        never stay in raw_data."""
        raw = dict(device_data.get('raw_data') or {})
        if getattr(self.provider, 'supports_services', False):
            services = rmm_snapshots.take_from_raw(raw, 'services')
            if services is not None:
                device_data['_services'] = rmm_snapshots.normalize_services(services)
        if device_data.get('ram_gb') is not None:
            raw['_norm_ram_gb'] = device_data['ram_gb']
        if device_data.get('storage'):
            raw['_norm_storage'] = device_data['storage']
        if device_data.get('cpu'):
            raw['_norm_cpu'] = device_data['cpu']
        return raw

    def _upsert_device(self, device_data):
        """Create or update the RMM device and settle its customer.

        The row is locked for the rest of the transaction, so a retry or an
        overlapping sync of the same device waits and then sees this one's
        result instead of deciding (and creating assets) twice.
        """
        external_id = device_data['external_id']
        device = (RMMDevice.objects.select_for_update()
                  .filter(connection=self.connection, external_id=external_id).first())
        created = device is None
        decision = resolve_customer(self.connection, device_data, device,
                                    legacy_keys=device_data.get('legacy_client_ids') or ())
        if decision.created:
            self.stats['organizations']['created'] += 1
        identity = customer_identity(device_data)

        if created:
            device = RMMDevice(connection=self.connection, external_id=external_id)
        previous_org = device.organization_id

        device.device_name = device_data.get('device_name') or device_data.get('hostname') or external_id
        device.device_type = device_data.get('device_type') or 'unknown'
        device.manufacturer = device_data.get('manufacturer') or ''
        device.model = device_data.get('model') or ''
        device.serial_number = (device_data.get('serial_number') or '').strip()
        device.os_type = device_data.get('os_type') or ''
        device.os_version = device_data.get('os_version') or ''
        device.hostname = device_data.get('hostname') or ''
        device.ip_address = device_data.get('ip_address') or None
        device.mac_address = (device_data.get('mac_address') or '')[:17]
        device.client_id = clean_external_id(device_data.get('client_id'))
        device.client_name = (device_data.get('client_name') or '').strip()
        device.site_id = clean_external_id(device_data.get('site_id'))
        device.site_name = (device_data.get('site_name') or '').strip()
        device.latitude = device_data.get('latitude')
        device.longitude = device_data.get('longitude')
        device.is_online = bool(device_data.get('is_online', False))
        device.last_seen = device_data.get('last_seen')
        device.raw_data = self._enrich_raw_data(device_data)
        device.data_refreshed_at = timezone.now()

        apply_customer_decision(device, decision, identity)
        device.save()

        if not created and device.organization_id != previous_org:
            set_device_organization(device, device.organization)
        if (device_data.get('_services') is not None and device.is_exposed
                and rmm_snapshots.collecting(self.connection, provider=self.provider)):
            rmm_snapshots.store(device, 'services', device_data['_services'])
            self._services_done.add(device.pk)
            self.stats['services']['collected'] += 1
        if created:
            self.stats['devices']['created'] += 1
        else:
            self.stats['devices']['updated'] += 1
        if decision.status != RMMDevice.OWNERSHIP_RESOLVED:
            self.stats['devices']['unresolved'] += 1
        return device

    def _upsert_alert(self, alert_data):
        """Create or update RMM alert.

        An alert is stored only when the adapter could tie it to a device of
        this connection, and it carries that device's customer (none while
        the device is unowned).
        """
        external_id = clean_external_id(alert_data.get('external_id'))
        device_external_id = clean_external_id(alert_data.get('device_id'))
        if not external_id:
            logger.warning(f"Skipping an alert with no ID on {self.connection}")
            return None
        if not device_external_id:
            logger.debug(f"Alert {external_id} has no verified device on {self.connection}, skipping")
            return None
        device = RMMDevice.objects.filter(connection=self.connection,
                                          external_id=device_external_id).first()
        if device is None:
            logger.warning(f"Device {device_external_id} not found for alert {external_id}, skipping alert")
            return None

        alert, created = RMMAlert.objects.update_or_create(
            connection=self.connection,
            external_id=external_id,
            defaults={
                'organization': device.organization,
                'device': device,
                'alert_type': alert_data.get('alert_type', ''),
                'message': alert_data.get('message', ''),
                'severity': alert_data.get('severity', 'info'),
                'status': alert_data.get('status', 'active'),
                'triggered_at': alert_data.get('triggered_at') or timezone.now(),
                'resolved_at': alert_data.get('resolved_at'),
                'raw_data': alert_data.get('raw_data', {}),
            }
        )

        if created:
            self.stats['alerts']['created'] += 1
        else:
            self.stats['alerts']['updated'] += 1
        # Optional alert → ticket policy (psa/routing/alert_policy.py). Off
        # unless an administrator turned it on for synced alerts; never
        # raises into the sync.
        try:
            from psa.routing.alert_policy import rmm_alert_synced
        except Exception:  # noqa: BLE001
            rmm_alert_synced = None
        if rmm_alert_synced is not None:
            rmm_alert_synced(alert)
        return alert

    def _upsert_software(self, device, sw_data):
        """Create or update software item for a device."""
        external_id = sw_data.get('external_id', '')
        name = sw_data['name']
        version = sw_data.get('version', '')

        # Use name+version as unique key if external_id not available
        if not external_id:
            external_id = f"{name}_{version}"

        software, created = RMMSoftware.objects.update_or_create(
            device=device,
            external_id=external_id,
            defaults={
                'organization': device.organization,
                'connection': device.connection,
                'name': name,
                'version': version,
                'vendor': sw_data.get('vendor', ''),
                'install_date': sw_data.get('install_date'),
                'raw_data': sw_data.get('raw_data', {}),
            }
        )

        if created:
            self.stats['software']['created'] += 1
        else:
            self.stats['software']['updated'] += 1

        return software

    def _hash_data(self, data):
        """Generate hash of data for change detection."""
        data_str = json.dumps(data, sort_keys=True, default=str)
        return hashlib.sha256(data_str.encode()).hexdigest()
