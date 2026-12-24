"""Common interface for backup providers.

A provider turns one BackupConnection into plain dataclasses; it never writes
to the database (polling.py does). Push-style providers have no server API:
their data arrives through the signed ingest endpoint, so the list_* methods
return nothing and only test_connection reports on the last accepted report.
"""
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional


class ProviderError(Exception):
    """A provider call failed (network, auth, unexpected response).

    Messages are written by the providers themselves (never exception text),
    so they are safe to show; callers read ``public_message``."""

    def __init__(self, message='The backup provider call failed.', health_reason='', retry_after=None):
        super().__init__(message)
        self.public_message = str(message)[:1000]
        # Monitoring health contract reason (events.source_health.REASON_VALUES);
        # empty = classified from the message.
        self.health_reason = health_reason
        self.retry_after = retry_after


@dataclass
class JobInfo:
    external_id: str
    name: str
    system_external_id: str = ''
    system_name: str = ''
    schedule: str = ''
    retention: str = ''
    # Optional details (74.8 / 74.9): used for asset match suggestions,
    # deep links and the separate integrity-verification state.
    system_hostname: str = ''
    system_serial: str = ''
    system_group: str = ''
    system_console_path: str = ''
    console_path: str = ''
    verification_state: str = ''          # ok / failed / '' (not reported)
    verified_at: Optional[datetime] = None
    protected_bytes: Optional[int] = None


@dataclass
class RunInfo:
    external_id: str
    job_external_id: str
    started_at: datetime
    status: str
    finished_at: Optional[datetime] = None
    bytes_processed: Optional[int] = None
    message: str = ''
    job_name: str = ''
    system_external_id: str = ''
    system_name: str = ''


@dataclass
class RepositoryInfo:
    external_id: str
    name: str
    total_bytes: Optional[int] = None
    used_bytes: Optional[int] = None
    available: bool = True
    message: str = ''


@dataclass
class ReplicationInfo:
    external_id: str
    name: str
    state: str = 'unknown'                 # ok / failed / running / unknown
    target: str = ''
    last_run_at: Optional[datetime] = None
    last_success_at: Optional[datetime] = None
    lag_seconds: Optional[int] = None
    message: str = ''


@dataclass
class RecoveryPointInfo:
    external_id: str
    point_at: datetime
    job_external_id: str = ''
    system_external_id: str = ''
    label: str = ''
    kind: str = ''
    size_bytes: int | None = None
    verification_state: str = ''           # ok / failed / '' (not reported)
    protected: bool = False


@dataclass
class RecoveryPointList:
    points: list[RecoveryPointInfo] = field(default_factory=list)
    # True when this is the provider's full current inventory (pruned points
    # are gone from it); False when it is partial or taken from job history.
    complete: bool = False
    source: str = 'inventory'              # inventory / job_history


class BaseBackupProvider:
    kind = ''
    label = ''
    push = False

    def __init__(self, connection):
        self.connection = connection

    def test_connection(self) -> dict:
        raise NotImplementedError

    def list_jobs(self) -> List[JobInfo]:
        raise NotImplementedError

    def list_runs(self, since: Optional[datetime] = None) -> List[RunInfo]:
        raise NotImplementedError

    def list_repositories(self) -> List[RepositoryInfo]:
        raise NotImplementedError

    def list_replications(self) -> List[ReplicationInfo]:
        """Replication copies; providers without them return nothing."""
        return []

    def list_recovery_points(self) -> RecoveryPointList | None:
        """Restore points / snapshots, read-only. None = this provider does
        not expose them (nothing is concluded); an empty list = none exist."""
        return None

    def server_info(self) -> dict:
        """Version, readable data and licensing counts for the connection
        page (stored in BackupConnection.capabilities). Never credentials."""
        return {}


class PushProvider(BaseBackupProvider):
    """restic / Borg / Kopia: nothing to poll."""
    push = True

    def test_connection(self):
        c = self.connection
        if c.last_ingest_at:
            return {'ok': True, 'message': f'Last report accepted {c.last_ingest_at:%Y-%m-%d %H:%M} UTC.'}
        return {'ok': False, 'message': 'No report received yet. Send one from the backup host '
                                        '(see docs/BACKUP_MONITORING.md).'}

    def list_jobs(self):
        return []

    def list_runs(self, since=None):
        return []

    def list_repositories(self):
        return []
