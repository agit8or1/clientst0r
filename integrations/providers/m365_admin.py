"""Microsoft Graph ADMINISTRATIVE client (109.3, 106.4).

Separate from the read client (integrations.providers.m365.M365Provider) on
purpose: it is built only from the separately configured administrative app
registration (M365Connection.admin_credentials / MdmConnection
.action_credentials), never from the read connection's credentials, and it is
only constructed by an approved proposal's or device action's execution step
(integrations.m365_tenant.proposals, mdm.device_actions) after the
permission, approval and step-up checks passed.

Application permissions the administrative registration needs (least
privilege for what Clientst0r does):
  User.ReadWrite.All                 create users, block sign-in, assign licences
  GroupMember.ReadWrite.All          add / remove group members
  User.RevokeSessions.All            revoke sign-in sessions
  MailboxSettings.Read               mailbox provisioning read-back
  DeviceManagementManagedDevices.PrivilegedOperations.All   lock / retire (Intune)
  DeviceManagementManagedDevices.Read.All                   device read-back

Every call has a bounded timeout and no automatic retry (a write is never
repeated blindly); callers look state up before writing so that a repeated
step is idempotent, and confirm each write by reading it back.
"""
from __future__ import annotations

from urllib.parse import quote

import requests

GRAPH_BASE = 'https://graph.microsoft.com/v1.0'
TOKEN_URL = 'https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/token'
TIMEOUT = 20


class AdminGraphError(Exception):
    def __init__(self, message, status=None, code=''):
        super().__init__(message)
        self.status, self.code = status, code


def _error(resp):
    """An AdminGraphError from a refused response (code and a bounded
    message; never the request)."""
    code, message = '', ''
    try:
        err = (resp.json() or {}).get('error') or {}
        code, message = str(err.get('code') or ''), str(err.get('message') or '')[:200]
    except (ValueError, AttributeError):
        pass
    text = f'HTTP {resp.status_code}' + (f': {code}' if code else '') + (f' — {message}' if message else '')
    return AdminGraphError(text, resp.status_code, code)


def _q(value):
    return quote(str(value), safe='@')


class M365AdminClient:
    """Write client for one tenant's administrative app registration."""

    def __init__(self, tenant_id: str, client_id: str, client_secret: str):
        if not (tenant_id and client_id and client_secret):
            raise AdminGraphError('The administrative app registration is not configured.')
        self.tenant_id, self.client_id, self.client_secret = tenant_id, client_id, client_secret
        self._token = None

    @classmethod
    def for_connection(cls, conn):
        """From an M365Connection's administrative registration (refused when
        it is off, missing, bound to another tenant, or the same app as the
        read connection)."""
        if not conn.admin_enabled:
            raise AdminGraphError('Administrative access is off for this connection.')
        creds = conn.get_admin_credentials() or {}
        if (creds.get('tenant_id') or '') != conn.tenant_id:
            raise AdminGraphError('The administrative registration was saved for another tenant; enter it again.')
        if creds.get('client_id') and creds.get('client_id') == (conn.get_credentials() or {}).get('client_id'):
            raise AdminGraphError('The administrative registration must be a different app from the read one.')
        return cls(conn.tenant_id, creds.get('client_id', ''), creds.get('client_secret', ''))

    # -- transport --------------------------------------------------------------
    def _get_token(self):
        if self._token:
            return self._token
        resp = requests.post(TOKEN_URL.format(tenant_id=quote(self.tenant_id, safe='')), data={
            'grant_type': 'client_credentials', 'client_id': self.client_id,
            'client_secret': self.client_secret, 'scope': 'https://graph.microsoft.com/.default'}, timeout=15)
        if resp.status_code != 200:
            raise AdminGraphError('Sign-in of the administrative app registration failed.', resp.status_code)
        self._token = resp.json()['access_token']
        return self._token

    def _call(self, method, path, body=None, params=None, ok=(200, 201, 202, 204)):
        headers = {'Authorization': f'Bearer {self._get_token()}', 'Accept': 'application/json'}
        if body is not None:
            headers['Content-Type'] = 'application/json'
        resp = requests.request(method, f'{GRAPH_BASE}{path}', headers=headers, json=body, params=params,
                                timeout=TIMEOUT, allow_redirects=False)
        if resp.status_code not in ok:
            raise _error(resp)
        if resp.status_code == 204 or not resp.content:
            return {}
        try:
            return resp.json()
        except ValueError:
            return {}

    # -- users --------------------------------------------------------------------
    USER_SELECT = 'id,userPrincipalName,displayName,accountEnabled,assignedLicenses,usageLocation,' \
                  'signInSessionsValidFromDateTime'

    def find_user(self, upn_or_id):
        """The user, or None when no user has this sign-in name / id."""
        try:
            return self._call('GET', f'/users/{_q(upn_or_id)}', params={'$select': self.USER_SELECT})
        except AdminGraphError as exc:
            if exc.status == 404:
                return None
            raise

    def create_user(self, body):
        return self._call('POST', '/users', body=body, ok=(201,))

    def set_account_enabled(self, user_id, enabled):
        self._call('PATCH', f'/users/{_q(user_id)}', body={'accountEnabled': bool(enabled)})

    def revoke_sessions(self, user_id):
        return self._call('POST', f'/users/{_q(user_id)}/revokeSignInSessions', body={})

    def assign_licenses(self, user_id, add=(), remove=()):
        body = {'addLicenses': [{'skuId': s, 'disabledPlans': []} for s in add], 'removeLicenses': list(remove)}
        return self._call('POST', f'/users/{_q(user_id)}/assignLicense', body=body)

    def member_of(self, user_id):
        """Ids of the groups the user is a direct member of (bounded paging,
        links checked to stay on Graph)."""
        from .m365 import is_graph_link
        out, path, params, pages = [], f'/users/{_q(user_id)}/memberOf', {'$select': 'id'}, 0
        while path and pages < 20:
            data = self._call('GET', path, params=params) if path.startswith('/') else self._get_link(path)
            out.extend(str(g.get('id')) for g in data.get('value') or [] if g.get('id'))
            link = data.get('@odata.nextLink') or ''
            if link and not is_graph_link(link):
                raise AdminGraphError('A paging link left graph.microsoft.com.')
            path, params, pages = link, None, pages + 1
        return out

    def _get_link(self, link):
        resp = requests.get(link, headers={'Authorization': f'Bearer {self._get_token()}',
                                           'Accept': 'application/json'}, timeout=TIMEOUT, allow_redirects=False)
        if resp.status_code != 200:
            raise AdminGraphError(f'HTTP {resp.status_code}', resp.status_code)
        return resp.json()

    def add_group_member(self, group_id, user_id):
        self._call('POST', f'/groups/{_q(group_id)}/members/$ref',
                   body={'@odata.id': f'{GRAPH_BASE}/directoryObjects/{_q(user_id)}'})

    def remove_group_member(self, group_id, user_id):
        self._call('DELETE', f'/groups/{_q(group_id)}/members/{_q(user_id)}/$ref')

    def mailbox_status(self, user_id):
        """True when the mailbox answers, False when it is not provisioned
        (yet), raising on other errors."""
        try:
            self._call('GET', f'/users/{_q(user_id)}/mailboxSettings', params={'$select': 'timeZone'})
            return True
        except AdminGraphError as exc:
            if exc.status == 404 or 'MailboxNotEnabled' in exc.code:
                return False
            raise

    # -- Intune managed devices (106.4) ------------------------------------------------
    DEVICE_ACTIONS = {'lock': 'remoteLock', 'retire': 'retire'}

    def device_action(self, device_id, action):
        name = self.DEVICE_ACTIONS[action]
        self._call('POST', f'/deviceManagement/managedDevices/{_q(device_id)}/{name}', body=None)

    def managed_device(self, device_id):
        return self._call('GET', f'/deviceManagement/managedDevices/{_q(device_id)}',
                          params={'$select': 'id,deviceName,managementState,deviceActionResults'})
