"""Jamf Pro over the Jamf Pro API (/api), one connection per Jamf Pro server.

Auth: API Roles and Clients (OAuth client credentials, Jamf Pro 10.49+):
POST {base}/api/oauth/token. A read-only API role needs "Read Computers" and
"Read Mobile Devices"; no MDM command privilege is needed or used.

Inventory:
  computers  GET /api/v3/computers-inventory?section=GENERAL&section=HARDWARE
             &section=OPERATING_SYSTEM&section=USER_AND_LOCATION
             &section=DISK_ENCRYPTION[&section=APPLICATIONS]  (page / page-size)
  mobile     GET /api/v2/mobile-devices/detail?section=GENERAL&section=HARDWARE
             &section=USER_AND_LOCATION&section=SECURITY  (page / page-size)
Jamf Pro has no single compliance state (compliance is built from smart
groups), so compliance is "not reported by this provider". Jamf asks for at
most 5 concurrent connections; Clientst0r uses one, sequentially.
"""
from core.safe_http import OutboundPolicy, configured_service_policy

from .base import BaseMdmProvider, DeviceInfo, ProviderError, TestResult, as_dt, cap, platform_of, MAX_PAGES

PAGE = 100
COMPUTER_SECTIONS = ['GENERAL', 'HARDWARE', 'OPERATING_SYSTEM', 'USER_AND_LOCATION', 'DISK_ENCRYPTION']
MOBILE_SECTIONS = ['GENERAL', 'HARDWARE', 'USER_AND_LOCATION', 'SECURITY']


class JamfProvider(BaseMdmProvider):
    kind = 'jamf'
    label = 'Jamf Pro'
    apps_supported = True

    def _policy(self):
        base = configured_service_policy()
        if getattr(self.connection, 'allow_private_address', False):
            return OutboundPolicy(allow_lan=True, allow_local=base.allow_local, allowed_ports=None)
        return base

    def _base(self):
        base = (self.connection.base_url or '').rstrip('/')
        if not base.lower().startswith('https://'):
            raise ProviderError('An https:// Jamf Pro URL is required.', 'configuration_error')
        return base

    def _headers(self):
        c = self.need('client_id', 'client_secret')
        data = self.http.token_post(f'{self._base()}/api/oauth/token',
                                    {'grant_type': 'client_credentials', 'client_id': c['client_id'],
                                     'client_secret': c['client_secret']})
        return {'Authorization': f"Bearer {data['access_token']}", 'Accept': 'application/json'}

    def test_connection(self):
        try:
            headers = self._headers()
            base = self._base()
            _, ver = self.http.get(f'{base}/api/v1/jamf-pro-version', headers=headers, allow=(200, 403, 404))
            computers = self.http.probe(f'{base}/api/v3/computers-inventory', headers,
                                        {'section': 'GENERAL', 'page': 0, 'page-size': 1})
            mobile = self.http.probe(f'{base}/api/v2/mobile-devices/detail', headers,
                                     {'section': 'GENERAL', 'page': 0, 'page-size': 1})
            apps = computers and self.http.probe(f'{base}/api/v3/computers-inventory', headers,
                                                 {'section': 'APPLICATIONS', 'page': 0, 'page-size': 1})
        except ProviderError as exc:
            return TestResult(False, exc.public_message)
        version = (ver or {}).get('version', '') if isinstance(ver, dict) else ''
        perms = [p for p, ok in (('Read Computers', computers), ('Read Mobile Devices', mobile)) if ok]
        caps = {'inventory': computers or mobile, 'computers': computers, 'mobile_devices': mobile,
                'encryption': computers or mobile, 'compliance': False, 'apps': bool(apps), 'actions': []}
        if not (computers or mobile):
            return TestResult(False, 'Signed in, but the API role cannot read computers or mobile devices.',
                              version=version, permissions=perms, capabilities=caps)
        return TestResult(True, f'Connected to Jamf Pro {version}'.strip() + '.', version=version,
                          permissions=perms, capabilities=caps)

    def _paged(self, url, headers, sections):
        out, page = [], 0
        while page < MAX_PAGES:
            params = [('section', s) for s in sections] + [('page', page), ('page-size', PAGE)]
            _, data = self.http.get(url, headers=headers, params=params)
            results = (data or {}).get('results') or []
            out.extend(results)
            cap(out)
            total = (data or {}).get('totalCount')
            page += 1
            if len(results) < PAGE or (isinstance(total, int) and len(out) >= total):
                break
        return out

    def list_devices(self, with_apps=True):
        headers = self._headers()
        base = self._base()
        out = []
        sections = COMPUTER_SECTIONS + (['APPLICATIONS'] if with_apps else [])
        try:
            computers = self._paged(f'{base}/api/v3/computers-inventory', headers, sections)
        except ProviderError as exc:
            if exc.reason != 'permission_denied':
                raise
            computers = None
        try:
            mobiles = self._paged(f'{base}/api/v2/mobile-devices/detail', headers, MOBILE_SECTIONS)
        except ProviderError as exc:
            if exc.reason != 'permission_denied':
                raise
            mobiles = None
        if computers is None and mobiles is None:
            raise ProviderError('The API role can read neither computers nor mobile devices.', 'permission_denied')
        out += [self._computer(c, with_apps) for c in computers or [] if c.get('id')]
        out += [self._mobile(m) for m in mobiles or [] if m.get('mobileDeviceId') or m.get('id')]
        return out

    def _computer(self, c, with_apps):
        g, hw = c.get('general') or {}, c.get('hardware') or {}
        os_, user = c.get('operatingSystem') or {}, c.get('userAndLocation') or {}
        enc = c.get('diskEncryption') or {}
        fv = ((enc.get('bootPartitionEncryptionDetails') or {}).get('partitionFileVault2State') or '').upper()
        encrypted = True if fv == 'ENCRYPTED' else (False if fv in ('UNENCRYPTED', 'NOT_ENCRYPTED', 'DECRYPTED') else None)
        managed = (g.get('remoteManagement') or {}).get('managed')
        ade = g.get('enrolledViaAutomatedDeviceEnrollment')
        apps = None
        if with_apps and c.get('applications') is not None:
            apps = [{'name': a.get('name', ''), 'version': a.get('version', '')}
                    for a in (c.get('applications') or [])[:500]]
        return DeviceInfo(
            provider_id=f"computer:{c['id']}", name=g.get('name') or '', platform='macos',
            manufacturer=hw.get('make') or 'Apple', model=hw.get('model') or '',
            serial_number=hw.get('serialNumber') or '', os_name=os_.get('name') or 'macOS',
            os_version=os_.get('version') or '',
            enrollment=('Automated Device Enrollment' if ade else 'User-initiated') + ('' if managed in (None, True) else ', unmanaged'),
            enrolled_at=as_dt(g.get('lastEnrolledDate')), last_checkin_at=as_dt(g.get('lastContactTime')),
            compliance='not_reported', encrypted=encrypted,
            policy_state='Managed' if managed else ('Not managed' if managed is False else ''),
            ownership='corporate' if ade else 'unknown',
            assigned_user_name=user.get('realname') or user.get('username') or '',
            assigned_user_email=(user.get('email') or '').lower(), apps=apps,
            extra={'kind': 'computer', 'udid': c.get('udid') or ''})

    def _mobile(self, m):
        g, hw = m.get('general') or {}, m.get('hardware') or {}
        user, sec = m.get('userAndLocation') or {}, m.get('security') or {}
        dev_type = (m.get('deviceType') or g.get('deviceType') or '').lower()
        model = hw.get('model') or hw.get('modelIdentifier') or ''
        platform = 'ipados' if 'ipad' in model.lower() else ('ios' if dev_type in ('ios', '') else platform_of(dev_type))
        owner_type = (g.get('deviceOwnershipType') or '').lower()
        ownership = ('corporate' if owner_type == 'institutional'
                     else 'personal' if owner_type in ('personaldeviceprofile', 'userenrollment') else 'unknown')
        dp = sec.get('dataProtected')
        return DeviceInfo(
            provider_id=f"mobile:{m.get('mobileDeviceId') or m.get('id')}", name=g.get('displayName') or '',
            platform=platform, manufacturer='Apple', model=model, serial_number=hw.get('serialNumber') or '',
            os_name='iPadOS' if platform == 'ipados' else 'iOS', os_version=g.get('osVersion') or '',
            enrollment='Automated Device Enrollment' if g.get('enrolledViaAutomatedDeviceEnrollment') else '',
            enrolled_at=as_dt(g.get('lastEnrolledDate')), last_checkin_at=as_dt(g.get('lastInventoryUpdateDate')),
            compliance='not_reported', encrypted=dp if isinstance(dp, bool) else None,
            policy_state='Supervised' if g.get('supervised') else '', ownership=ownership,
            assigned_user_name=user.get('realName') or user.get('username') or '',
            assigned_user_email=(user.get('emailAddress') or '').lower(), apps=None,
            extra={'kind': 'mobile'})
