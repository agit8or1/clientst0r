"""Microsoft Intune managed devices (+ Entra ID device facts) over Microsoft Graph v1.0.

One connection per customer tenant (application-only consent is granted by
each customer's administrator; see MdmConnection.consent_url).

Auth: OAuth 2.0 client credentials, `scope=https://graph.microsoft.com/.default`
at login.microsoftonline.com/{tenant}/oauth2/v2.0/token.
Read permissions (least privilege): DeviceManagementManagedDevices.Read.All;
optional Device.Read.All for Entra trust type / account state.

Inventory: GET /v1.0/deviceManagement/managedDevices ($select, @odata.nextLink).
Entra: GET /v1.0/devices joined on azureADDeviceId = deviceId.
The granted application permissions are read from the access token's `roles`
claim (the token is Microsoft's, read only to report what was granted).
"""
import base64
import json
from urllib.parse import quote

from .base import BaseMdmProvider, DeviceInfo, ProviderError, TestResult, as_dt, cap, platform_of, MAX_PAGES

GRAPH = 'https://graph.microsoft.com/v1.0'
READ_PERMS = {'DeviceManagementManagedDevices.Read.All', 'Device.Read.All'}
WRITE_PERMS = {'DeviceManagementManagedDevices.ReadWrite.All', 'DeviceManagementManagedDevices.PrivilegedOperations.All',
               'Device.ReadWrite.All', 'DeviceManagementConfiguration.ReadWrite.All',
               'DeviceManagementApps.ReadWrite.All', 'Directory.ReadWrite.All'}
SELECT = ('id,deviceName,operatingSystem,osVersion,model,manufacturer,serialNumber,enrolledDateTime,'
          'lastSyncDateTime,complianceState,isEncrypted,managedDeviceOwnerType,userPrincipalName,'
          'userDisplayName,emailAddress,deviceEnrollmentType,managementAgent,azureADDeviceId,jailBroken,'
          'enrollmentProfileName,complianceGracePeriodExpirationDateTime')
COMPLIANCE = {'compliant': 'compliant', 'noncompliant': 'noncompliant', 'ingraceperiod': 'grace',
              'conflict': 'error', 'error': 'error', 'unknown': 'unknown', 'configmanager': 'unknown'}
OWNER = {'company': 'corporate', 'personal': 'personal'}


def token_roles(access_token):
    """The `roles` claim of a Graph access token (application permissions)."""
    try:
        payload = access_token.split('.')[1]
        payload += '=' * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(payload.encode()))
        roles = data.get('roles') or []
        return sorted(str(r) for r in roles) if isinstance(roles, list) else []
    except (IndexError, ValueError, TypeError):
        return []


class IntuneProvider(BaseMdmProvider):
    kind = 'intune'
    label = 'Microsoft Graph'

    def _token(self):
        c = self.need('client_id', 'client_secret')
        tenant = (self.connection.account_ref or '').strip()
        if not tenant:
            raise ProviderError('No tenant ID configured.', 'configuration_error')
        data = self.http.token_post(
            f'https://login.microsoftonline.com/{quote(tenant, safe="")}/oauth2/v2.0/token',
            {'grant_type': 'client_credentials', 'client_id': c['client_id'], 'client_secret': c['client_secret'],
             'scope': 'https://graph.microsoft.com/.default'})
        return data['access_token']

    def _pages(self, url, token, params=None):
        headers = {'Authorization': f'Bearer {token}', 'Accept': 'application/json'}
        out, pages = [], 0
        while url and pages < MAX_PAGES:
            _, data = self.http.get(url, headers=headers, params=params)
            params = None   # nextLink already carries the query
            out.extend((data or {}).get('value') or [])
            cap(out)
            url = (data or {}).get('@odata.nextLink') or ''
            if url and not url.startswith(GRAPH + '/'):
                raise ProviderError('Microsoft Graph returned an unexpected next-page link.', 'invalid_response')
            pages += 1
        return out

    def test_connection(self):
        try:
            token = self._token()
        except ProviderError as exc:
            return TestResult(False, exc.public_message)
        roles = token_roles(token)
        headers = {'Authorization': f'Bearer {token}'}
        try:
            can_devices = self.http.probe(f'{GRAPH}/deviceManagement/managedDevices', headers, {'$top': '1'})
            can_entra = self.http.probe(f'{GRAPH}/devices', headers, {'$top': '1'})
        except ProviderError as exc:
            return TestResult(False, exc.public_message, permissions=roles)
        caps = {'inventory': can_devices, 'compliance': can_devices, 'encryption': can_devices,
                'entra_devices': can_entra, 'apps': False, 'actions': []}
        excess = sorted(set(roles) & WRITE_PERMS)
        if not can_devices:
            return TestResult(False, 'Signed in, but the app cannot read managed devices: grant '
                                     'DeviceManagementManagedDevices.Read.All and admin consent.',
                              permissions=roles, capabilities=caps, excess=excess)
        msg = 'Connected to Microsoft Graph; managed devices readable'
        msg += ', Entra ID devices readable.' if can_entra else '; Entra ID devices not readable (optional).'
        return TestResult(True, msg, version='Graph v1.0', permissions=roles, capabilities=caps, excess=excess)

    def list_devices(self):
        token = self._token()
        rows = self._pages(f'{GRAPH}/deviceManagement/managedDevices', token, {'$select': SELECT})
        entra = {}
        if 'Device.Read.All' in token_roles(token) or 'Directory.Read.All' in token_roles(token):
            try:
                for d in self._pages(f'{GRAPH}/devices', token,
                                     {'$select': 'deviceId,trustType,accountEnabled,isManaged,isCompliant'}):
                    if d.get('deviceId'):
                        entra[d['deviceId']] = d
            except ProviderError:
                entra = {}    # optional enrichment only
        return [self._device(r, entra) for r in rows if r.get('id')]

    def _device(self, r, entra):
        owner = OWNER.get((r.get('managedDeviceOwnerType') or '').lower(), 'unknown')
        state = (r.get('complianceState') or 'unknown').lower()
        extra = {'management_agent': r.get('managementAgent') or '', 'jailbroken': r.get('jailBroken') or ''}
        e = entra.get(r.get('azureADDeviceId') or '')
        if e:
            extra.update({'entra_trust_type': e.get('trustType') or '', 'entra_account_enabled': e.get('accountEnabled')})
        detail = ''
        if state == 'ingraceperiod' and r.get('complianceGracePeriodExpirationDateTime'):
            detail = f"Grace period ends {str(r['complianceGracePeriodExpirationDateTime'])[:10]}"
        return DeviceInfo(
            provider_id=str(r['id']), name=r.get('deviceName') or '', platform=platform_of(r.get('operatingSystem')),
            manufacturer=r.get('manufacturer') or '', model=r.get('model') or '',
            serial_number=r.get('serialNumber') or '', os_name=r.get('operatingSystem') or '',
            os_version=r.get('osVersion') or '', enrollment=r.get('deviceEnrollmentType') or '',
            enrolled_at=as_dt(r.get('enrolledDateTime')), last_checkin_at=as_dt(r.get('lastSyncDateTime')),
            compliance=COMPLIANCE.get(state, 'unknown'), compliance_detail=detail,
            encrypted=r.get('isEncrypted') if isinstance(r.get('isEncrypted'), bool) else None,
            policy_state=r.get('enrollmentProfileName') or '', ownership=owner,
            assigned_user_name=r.get('userDisplayName') or '',
            assigned_user_email=(r.get('userPrincipalName') or r.get('emailAddress') or '').lower(),
            apps=None, extra=extra)
