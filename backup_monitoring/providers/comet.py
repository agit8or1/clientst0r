"""Comet Backup, through the Management Console (admin) API (74.8). Read-only.

Every call is a form-encoded POST to ``/api/v1/admin/<method>`` carrying
``Username``, ``AuthType=Password`` and ``Password`` (stored sealed as
credentials["username"] / ["password"]). Use a dedicated administrator
account flagged read-only (``PreventWriteActions``, Comet 26.8.2+), limited
to the tenant(s) to monitor; an account with two-factor sign-in cannot be
used by a poller. Source: docs/plans/backup-integrations/COMET_API_NOTES.md.

Mapping (one connection per Comet Management Server; several allowed):
  * system      <- each device of each user (``list-users-full`` ->
                   UserProfileConfig.Devices); external id ``user:device``;
                   grouped by the Comet user (mapped to a customer once,
                   explicitly: BackupGroupMapping; never by name guessing)
  * job         <- each protected item (UserProfileConfig.Sources) on its
                   owner device; last success from Statistics
  * repository  <- each storage vault (UserProfileConfig.Destinations): used
                   size as the client measured it, quota when one is set
  * run         <- ``get-jobs-for-date-range`` backup jobs (classification
                   4001); 5xxx success, 6xxx running, 7001 warning, 7004
                   missed, other 7xxx failed
  * restores    <- the same job list, classification 4002: counted and the
                   latest listed under the connection's capabilities
  * recovery    <- successful backup jobs' SnapshotID in the same job list
    points         (job history: pruning is not visible to this provider)
  * server info <- ``meta/version`` and ``meta/stats`` (licensing / usage
                   counts), plus per-connection user / device / item counts

Deep links: Comet's console is a single-page application whose routes are
not part of the documented API; CONSOLE_PATHS below is the only place they
are written and must be checked against a real console before relying on it.
"""
from datetime import datetime, timedelta, timezone
from typing import List, Optional
from urllib.parse import quote

from . import _http
from .base import BaseBackupProvider, JobInfo, ProviderError, RecoveryPointInfo, RecoveryPointList, RepositoryInfo, RunInfo

LABEL = 'Comet'

CLASSIFICATION_BACKUP = 4001
CLASSIFICATION_RESTORE = 4002

# Console routes (not documented API; see the module docstring).
CONSOLE_PATHS = {
    'user': '/#/user/{user}',
    'device': '/#/user/{user}/devices',
    'item': '/#/user/{user}/protecteditems',
    'history': '/#/user/{user}/jobs',
}


def _ts(value) -> Optional[datetime]:
    try:
        v = int(value)
    except (TypeError, ValueError):
        return None
    if v <= 0:
        return None
    try:
        return datetime.fromtimestamp(v, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def job_status(code) -> str:
    """Comet JOB_STATUS -> run status ('' = not a backup outcome to record)."""
    try:
        code = int(code)
    except (TypeError, ValueError):
        return 'failed'
    if 5000 <= code < 6000:
        return 'success'
    if 6000 <= code < 7000:
        return 'running'
    if code == 7001:
        return 'warning'
    if code == 7004:
        return 'missed'
    if code == 7006:          # skipped: the previous run was still going
        return ''
    return 'failed'


STATUS_TEXT = {7000: 'Timed out', 7002: 'Error', 7003: 'Quota exceeded', 7004: 'Schedule missed',
               7005: 'Cancelled', 7007: 'Abandoned'}


def _path(kind, user):
    return CONSOLE_PATHS[kind].format(user=quote(str(user), safe=''))


class CometBackupProvider(BaseBackupProvider):
    kind = 'comet'
    label = 'Comet Backup'

    def __init__(self, connection):
        super().__init__(connection)
        self._users = None

    def _auth(self):
        creds = self.connection.get_credentials() or {}
        user, password = creds.get('username', ''), creds.get('password', '')
        if not user or not password:
            raise ProviderError('No Comet administrator user name and password configured.', 'configuration_error')
        return {'Username': user, 'AuthType': 'Password', 'Password': password}

    def _call(self, method, **params):
        path = f'/api/v1/admin/{method}'
        data = dict(self._auth(), **{k: str(v) for k, v in params.items()})
        resp = _http.request(self.connection, 'POST', path, label=LABEL, data=data,
                             headers={'Accept': 'application/json'})
        _http.check_status(resp, LABEL, path)
        body = _http.json_of(resp, LABEL)
        # Errors come back as HTTP 200 with a CometAPIResponseMessage.
        if isinstance(body, dict) and 'Status' in body and 'Message' in body and len(body) <= 3:
            if int(body.get('Status') or 0) >= 400:
                status = int(body['Status'])
                raise ProviderError(f'Comet refused {method} (status {status}).',
                                    'authentication_failure' if status in (401, 403) else 'invalid_response')
        return body

    # -- connection ----------------------------------------------------------

    def test_connection(self):
        try:
            info = self._call('meta/version') or {}
        except ProviderError as exc:
            return {'ok': False, 'message': str(exc)}
        return {'ok': True, 'message': f"Connected to Comet Server {info.get('Version', '')}".strip()}

    def users(self) -> dict:
        if self._users is None:
            data = self._call('list-users-full')
            if not isinstance(data, dict):
                raise ProviderError('Comet returned no user list.', 'invalid_response')
            self._users = data
        return self._users

    # -- inventory -----------------------------------------------------------

    def list_jobs(self) -> List[JobInfo]:
        out = []
        for username, profile in sorted(self.users().items()):
            profile = profile or {}
            devices = profile.get('Devices') or {}
            for guid, src in sorted((profile.get('Sources') or {}).items()):
                src = src or {}
                device_id = src.get('OwnerDevice') or ''
                device = devices.get(device_id) or {}
                device_name = (device.get('FriendlyName') or device_id or '').strip()
                stats = src.get('Statistics') or {}
                last_ok = stats.get('LastSuccessfulBackupJob') or {}
                desc = (src.get('Description') or src.get('Engine') or guid).strip()
                out.append(JobInfo(
                    external_id=f'{username}:{guid}', name=f'{username} / {device_name or "?"} / {desc}'[:255],
                    system_external_id=f'{username}:{device_id}' if device_id else '',
                    system_name=device_name or device_id, system_hostname=device_name,
                    system_group=username, system_console_path=_path('device', username),
                    console_path=_path('item', username),
                    schedule='Set in the Comet protected item / policy',
                    protected_bytes=_int(last_ok.get('TotalSize'))))
        return out

    def list_repositories(self) -> List[RepositoryInfo]:
        out = []
        for username, profile in sorted(self.users().items()):
            for guid, dest in sorted(((profile or {}).get('Destinations') or {}).items()):
                dest = dest or {}
                stats = dest.get('Statistics') or {}
                used = _int((stats.get('ClientProvidedSize') or {}).get('Size'))
                total = _int(dest.get('StorageLimitBytes')) if dest.get('StorageLimitEnabled') else None
                out.append(RepositoryInfo(
                    external_id=f'{username}:{guid}',
                    name=f"{username} / {(dest.get('Description') or guid).strip()}"[:255],
                    total_bytes=total, used_bytes=used))
        return out

    def _jobs(self, start, end):
        data = self._call('get-jobs-for-date-range', Start=int(start.timestamp()), End=int(end.timestamp()))
        if not isinstance(data, list):
            raise ProviderError('Comet returned no job list.', 'invalid_response')
        return data

    def list_runs(self, since: Optional[datetime] = None) -> List[RunInfo]:
        end = datetime.now(timezone.utc)
        start = since or end - timedelta(days=30)
        jobs = self._jobs(start, end)
        self._restores = [j for j in jobs if _int(j.get('Classification')) == CLASSIFICATION_RESTORE]
        self._job_list = jobs
        return self.runs_from(jobs)

    def list_recovery_points(self) -> RecoveryPointList | None:
        """Snapshots named by successful backup jobs (BackupJobDetail
        SnapshotID) in the job history this poll read. The admin API lists a
        vault's snapshots only through a live device (dispatcher), which this
        read-only provider never uses, so pruning by retention is not visible:
        the points are labelled as taken from job history. None when the
        job history was not read in this poll."""
        jobs = getattr(self, '_job_list', None)
        if jobs is None:
            return None
        points = [p for p in (_point_from_job(j) for j in jobs) if p is not None]
        return RecoveryPointList(points=points, complete=False, source='job_history')

    def runs_from(self, jobs) -> List[RunInfo]:
        out = []
        for j in jobs:
            if _int(j.get('Classification')) != CLASSIFICATION_BACKUP:
                continue
            status = job_status(j.get('Status'))
            started = _ts(j.get('StartTime'))
            if not status or started is None or not j.get('GUID') or not j.get('SourceGUID'):
                continue
            user = j.get('Username') or ''
            code = _int(j.get('Status')) or 0
            out.append(RunInfo(
                external_id=str(j['GUID']), job_external_id=f"{user}:{j['SourceGUID']}", started_at=started,
                finished_at=None if status == 'running' else _ts(j.get('EndTime')), status=status,
                bytes_processed=_int(j.get('UploadSize')),
                message=STATUS_TEXT.get(code, '') if status in ('failed', 'missed') else '',
                system_external_id=f"{user}:{j['DeviceID']}" if j.get('DeviceID') else ''))
        return out

    def server_info(self) -> dict:
        info = {'provider': 'comet', 'readable': []}
        try:
            version = self._call('meta/version') or {}
            info['version'] = str(version.get('Version', ''))[:40]
            for key in ('ServerLicenseFeaturesAll', 'LicenseValidUntil', 'ConfiguredDevices', 'ServerLicenseLimit'):
                if key in version and isinstance(version[key], (int, str)):
                    info[key] = version[key]
            info['readable'].append('server version')
        except ProviderError as exc:
            info['version_error'] = exc.public_message
        try:
            stats = self._call('meta/stats', Simple='true') or {}
            latest = stats
            if stats and all(str(k).isdigit() for k in stats):
                latest = stats[max(stats, key=lambda k: int(k))] or {}
            info['licensing'] = {k: latest[k] for k in ('Users', 'Devices', 'Buckets', 'Boosters', 'NetworkDevices')
                                 if isinstance(latest.get(k), int)}
            info['readable'].append('licensing counts')
        except ProviderError as exc:
            info['licensing_error'] = exc.public_message
        users = self._users or {}
        info['counts'] = {
            'users': len(users),
            'devices': sum(len((p or {}).get('Devices') or {}) for p in users.values()),
            'protected_items': sum(len((p or {}).get('Sources') or {}) for p in users.values()),
            'storage_vaults': sum(len((p or {}).get('Destinations') or {}) for p in users.values()),
        }
        if users:
            info['readable'] += ['users', 'devices', 'protected items', 'storage vaults', 'job history']
        restores = getattr(self, '_restores', None)
        if restores is not None:
            restores = sorted(restores, key=lambda j: _int(j.get('StartTime')) or 0, reverse=True)
            info['restores'] = {
                'count': len(restores),
                'latest': [{'user': str(j.get('Username', ''))[:120], 'status': job_status(j.get('Status')) or 'skipped',
                            'started': _iso(_ts(j.get('StartTime')))} for j in restores[:10]],
            }
        return info


def _point_from_job(j):
    """The snapshot a successful backup job produced, or None."""
    if _int(j.get('Classification')) != CLASSIFICATION_BACKUP or job_status(j.get('Status')) not in (
            'success', 'warning'):
        return None
    snap, when, user = j.get('SnapshotID'), _ts(j.get('EndTime')) or _ts(j.get('StartTime')), j.get('Username')
    if not snap or when is None or not j.get('SourceGUID'):
        return None
    return RecoveryPointInfo(
        external_id=f"{user}:{j.get('DestinationGUID') or ''}:{snap}"[:255], point_at=when,
        job_external_id=f"{user}:{j['SourceGUID']}",
        system_external_id=f"{user}:{j['DeviceID']}" if j.get('DeviceID') else '',
        label=str(snap)[:255], kind='snapshot', size_bytes=_int(j.get('TotalSize')))


def _iso(moment):
    return moment.isoformat() if moment else ''


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
