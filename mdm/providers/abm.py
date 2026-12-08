"""Apple Business Manager API (device assignment and enrollment records).

Not an MDM command channel: ABM knows which Automated Device Enrollment
devices the organization owns and which device management service each is
assigned to. It reports no OS version, check-in, compliance, encryption or
apps — those come from the customer's MDM; on the device page they show as
"not reported by this provider", never as "none".

Auth: OAuth 2 client credentials with a signed ES256 JWT client assertion
(iss = sub = client ID, kid = key ID, aud = https://account.apple.com/auth/oauth2/v2/token),
POST https://account.apple.com/auth/oauth2/token, scope business.api. The API
account should hold view permissions only.

Inventory: GET https://api-business.apple.com/v1/orgDevices (JSON:API, links.next).
"""
import time
import uuid

from .base import BaseMdmProvider, DeviceInfo, ProviderError, TestResult, as_dt, cap, platform_of, MAX_PAGES

TOKEN_URL = 'https://account.apple.com/auth/oauth2/token'
AUDIENCE = 'https://account.apple.com/auth/oauth2/v2/token'
API = 'https://api-business.apple.com/v1'


def client_assertion(client_id, key_id, private_key_pem, now=None):
    import jwt
    now = int(now or time.time())
    try:
        return jwt.encode({'iss': client_id, 'sub': client_id, 'aud': AUDIENCE, 'iat': now, 'exp': now + 600,
                           'jti': str(uuid.uuid4())}, private_key_pem, algorithm='ES256',
                          headers={'kid': key_id})
    except Exception as exc:  # malformed key: never echo it
        raise ProviderError('The Apple Business Manager private key could not be used (expected an EC P-256 '
                            'PEM key).', 'configuration_error') from exc


class AbmProvider(BaseMdmProvider):
    kind = 'abm'
    label = 'Apple Business Manager'

    def _headers(self):
        c = self.need('client_id', 'key_id', 'private_key')
        data = self.http.token_post(TOKEN_URL, {
            'grant_type': 'client_credentials', 'client_id': c['client_id'],
            'client_assertion_type': 'urn:ietf:params:oauth:client-assertion-type:jwt-bearer',
            'client_assertion': client_assertion(c['client_id'], c['key_id'], c['private_key']),
            'scope': 'business.api'})
        self._scope = data.get('scope') or 'business.api'
        return {'Authorization': f"Bearer {data['access_token']}", 'Accept': 'application/json'}

    def test_connection(self):
        try:
            headers = self._headers()
            devices = self.http.probe(f'{API}/orgDevices', headers, {'limit': 1})
            servers = self.http.probe(f'{API}/mdmServers', headers, {'limit': 1})
        except ProviderError as exc:
            return TestResult(False, exc.public_message)
        perms = [p for p, ok in (('View devices', devices), ('View device management services', servers)) if ok]
        caps = {'inventory': devices, 'assignment': devices, 'compliance': False, 'encryption': False,
                'apps': False, 'actions': []}
        if not devices:
            return TestResult(False, 'Signed in, but the API account cannot view devices.', permissions=perms,
                              capabilities=caps)
        return TestResult(True, 'Connected to Apple Business Manager; devices readable.', version='API v1',
                          permissions=[getattr(self, '_scope', 'business.api')] + perms, capabilities=caps)

    def list_devices(self):
        headers = self._headers()
        url, params, out, pages = f'{API}/orgDevices', {'limit': 1000}, [], 0
        while url and pages < MAX_PAGES:
            _, data = self.http.get(url, headers=headers, params=params)
            params = None
            for row in (data or {}).get('data') or []:
                if row.get('id'):
                    out.append(self._device(row))
            cap(out)
            url = ((data or {}).get('links') or {}).get('next') or ''
            if url and not url.startswith(API + '/'):
                raise ProviderError('Apple returned an unexpected next-page link.', 'invalid_response')
            pages += 1
        return out

    def _device(self, row):
        a = row.get('attributes') or {}
        family = a.get('productFamily') or ''
        status = (a.get('status') or '').upper()
        return DeviceInfo(
            provider_id=str(row['id']), name=a.get('deviceModel') or a.get('serialNumber') or '',
            platform=platform_of(family), manufacturer='Apple', model=a.get('deviceModel') or a.get('productType') or '',
            serial_number=a.get('serialNumber') or row.get('id') or '', os_name=family,
            enrollment=('Assigned to a device management service' if status == 'ASSIGNED'
                        else 'Not assigned to a device management service' if status == 'UNASSIGNED' else status.title()),
            enrolled_at=as_dt(a.get('addedToOrgDateTime')), last_checkin_at=None,
            compliance='not_reported', encrypted=None, ownership='corporate',
            extra={'purchase_source': a.get('purchaseSourceType') or '', 'order_number': a.get('orderNumber') or '',
                   'abm_status': status, 'updated': a.get('updatedDateTime') or ''})
