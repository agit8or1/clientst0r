"""Veeam Backup & Replication, through its REST API (v12+, port 9419). Read-only.

Auth: ``POST /api/oauth2/token`` (grant_type=password) with a Veeam user
holding the *Veeam Backup Viewer* role (read-only), stored sealed as
credentials["username"] / ["password"]. Every request sends
``x-api-version``. The token lives only for the poll.

Mapping (job level; a Veeam job protects many machines and its sessions are
per job, so jobs are not split per machine and no protected systems are
created — assets stay "unknown" in coverage until mapped by another source):
  * job         <- GET /api/v1/jobs/states (name, type, last result)
  * run         <- GET /api/v1/sessions (job sessions: result Success /
                   Warning / Failed, state Working = running)
  * repository  <- GET /api/v1/backupInfrastructure/repositories/states
                   (capacityGB / usedSpaceGB)
  * recovery    <- GET /api/v1/restorePoints, tied to jobs through
    points         GET /api/v1/backups (backup id -> job id)
  * server info <- GET /api/v1/serverInfo
"""
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from django.utils.dateparse import parse_datetime

from . import _http
from .base import BaseBackupProvider, JobInfo, ProviderError, RecoveryPointInfo, RecoveryPointList, RepositoryInfo, RunInfo

LABEL = 'Veeam'
API_VERSION = '1.1-rev0'
PAGE = 200
MAX_PAGES = 25
GB = 1024 ** 3

RESULT = {'success': 'success', 'warning': 'warning', 'failed': 'failed'}


def _dt(value) -> Optional[datetime]:
    if not value:
        return None
    dt = parse_datetime(str(value)[:40])
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    if dt.year < 2000:       # Veeam reports "never" as 0001-01-01 / 1970
        return None
    return dt


def _bytes_from_gb(value):
    try:
        return int(float(value) * GB)
    except (TypeError, ValueError):
        return None


def _restore_point(p, job_of):
    when = _dt(p.get('creationTime'))
    if not p.get('id') or when is None:
        return None
    name, platform = str(p.get('name') or ''), str(p.get('platformName') or '')
    return RecoveryPointInfo(
        external_id=str(p['id']), point_at=when, job_external_id=job_of.get(str(p.get('backupId')), ''),
        label=(f'{name} ({platform})' if platform else name)[:255], kind=str(p.get('type') or 'restore point')[:30])


class VeeamBackupProvider(BaseBackupProvider):
    kind = 'veeam'
    label = 'Veeam Backup & Replication'

    def __init__(self, connection):
        super().__init__(connection)
        self._token = None

    def _login(self):
        if self._token:
            return self._token
        creds = self.connection.get_credentials() or {}
        if not creds.get('username') or not creds.get('password'):
            raise ProviderError('No Veeam user name and password configured.', 'configuration_error')
        path = '/api/oauth2/token'
        resp = _http.request(self.connection, 'POST', path, label=LABEL,
                             data={'grant_type': 'password', 'username': creds['username'],
                                   'password': creds['password']},
                             headers={'x-api-version': API_VERSION, 'Accept': 'application/json'})
        if resp.status_code == 400:
            raise ProviderError('Veeam refused the user name or password.', 'authentication_failure')
        _http.check_status(resp, LABEL, path)
        token = (_http.json_of(resp, LABEL) or {}).get('access_token')
        if not token:
            raise ProviderError('Veeam returned no access token.', 'invalid_response')
        self._token = token
        return token

    def _get(self, path, params=None):
        resp = _http.request(self.connection, 'GET', path, label=LABEL, params=params,
                             headers={'x-api-version': API_VERSION, 'Accept': 'application/json',
                                      'Authorization': f'Bearer {self._login()}'})
        _http.check_status(resp, LABEL, path)
        return _http.json_of(resp, LABEL)

    def _paged(self, path, params=None):
        return self._paged_with_end(path, params)[0]

    def _paged_with_end(self, path, params=None):
        """(items, reached_the_end): False when MAX_PAGES cut the list short."""
        out = []
        for page in range(MAX_PAGES):
            body = self._get(path, dict(params or {}, skip=page * PAGE, limit=PAGE)) or {}
            data = body.get('data')
            if not isinstance(data, list):
                raise ProviderError(f'Veeam returned no list for {path}.', 'invalid_response')
            out += data
            if len(data) < PAGE:
                return out, True
        return out, False

    def list_recovery_points(self) -> RecoveryPointList:
        """Restore points (GET /api/v1/restorePoints), each tied to its job
        through its backup (GET /api/v1/backups: backup id -> job id). Job
        level like the rest of this provider: no protected systems are made;
        the machine name is the point's label. Read-only."""
        backups, backups_done = self._paged_with_end('/api/v1/backups')
        job_of = {str(b['id']): str(b.get('jobId') or '') for b in backups if b.get('id')}
        points, points_done = self._paged_with_end('/api/v1/restorePoints',
                                                   {'orderColumn': 'CreationTime', 'orderAsc': 'false'})
        out = [rp for rp in (_restore_point(p, job_of) for p in points) if rp is not None]
        return RecoveryPointList(points=out, complete=backups_done and points_done)

    def test_connection(self):
        try:
            info = self._get('/api/v1/serverInfo') or {}
        except ProviderError as exc:
            return {'ok': False, 'message': str(exc)}
        return {'ok': True, 'message': f"Connected to {info.get('name') or 'Veeam Backup & Replication'} "
                                       f"{info.get('buildVersion', '')}".strip()}

    def list_jobs(self) -> List[JobInfo]:
        out = []
        for j in self._paged('/api/v1/jobs/states'):
            if not j.get('id'):
                continue
            out.append(JobInfo(external_id=str(j['id']), name=str(j.get('name') or j['id'])[:255],
                               schedule=f"Next run {j['nextRun']}" if j.get('nextRun') else '',
                               retention=''))
        return out

    def list_runs(self, since: Optional[datetime] = None) -> List[RunInfo]:
        since = since or datetime.now(timezone.utc) - timedelta(days=30)
        sessions = self._paged('/api/v1/sessions', {'createdAfterFilter': since.strftime('%Y-%m-%dT%H:%M:%SZ'),
                                                    'typeFilter': 'BackupJob'})
        return self.runs_from(sessions)

    @staticmethod
    def runs_from(sessions) -> List[RunInfo]:
        out = []
        for s in sessions:
            started = _dt(s.get('creationTime'))
            if not s.get('id') or not s.get('jobId') or started is None:
                continue
            state = str(s.get('state') or '')
            result = s.get('result') or {}
            if state.lower() in ('working', 'starting', 'resuming', 'postprocessing', 'waitingtape',
                                 'waitingslot', 'waitingrepository', 'idle'):
                status = 'running'
            else:
                status = RESULT.get(str(result.get('result') or '').lower(), 'failed')
                if result.get('isCanceled'):
                    status = 'failed'
            out.append(RunInfo(
                external_id=str(s['id']), job_external_id=str(s['jobId']), job_name=str(s.get('name') or ''),
                started_at=started, finished_at=None if status == 'running' else _dt(s.get('endTime')),
                status=status, message=str(result.get('message') or '')[:2000] if status != 'success' else ''))
        return out

    def list_repositories(self) -> List[RepositoryInfo]:
        out = []
        for r in self._paged('/api/v1/backupInfrastructure/repositories/states'):
            if not r.get('id'):
                continue
            out.append(RepositoryInfo(external_id=str(r['id']), name=str(r.get('name') or r['id'])[:255],
                                      total_bytes=_bytes_from_gb(r.get('capacityGB')),
                                      used_bytes=_bytes_from_gb(r.get('usedSpaceGB'))))
        return out

    def server_info(self) -> dict:
        info = {'provider': 'veeam', 'readable': ['jobs', 'job sessions', 'repositories']}
        try:
            s = self._get('/api/v1/serverInfo') or {}
            info['version'] = str(s.get('buildVersion', ''))[:40]
            info['name'] = str(s.get('name', ''))[:120]
        except ProviderError as exc:
            info['version_error'] = exc.public_message
        return info
