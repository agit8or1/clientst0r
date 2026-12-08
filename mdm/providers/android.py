"""Android Enterprise through the Android Management API (AMAPI).

Auth: a Google Cloud service account (JSON key) with the Android Management
User role; OAuth scope https://www.googleapis.com/auth/androidmanagement via a
signed RS256 JWT assertion to https://oauth2.googleapis.com/token.

The API has a single, manage-level scope — there is no read-only scope. Read
only is therefore enforced inside Clientst0r: this provider only lists
enterprises and devices (GET), and the HTTP layer sends nothing else
(providers/base.py). A test asserts it.

A customer connection names one enterprise (account_ref = "LC0..." or
"enterprises/LC0..."). An MSP-wide connection names the Cloud project
(account_ref = project ID): its enterprises are listed and each is mapped to
a customer (MdmCustomerMapping); devices of an unmapped enterprise stay
unmapped.

Inventory: GET /v1/{enterprise}/devices (pageToken). Encryption comes from
deviceSettings (policy must enable deviceSettingsEnabled); apps from
applicationReports (applicationReportsEnabled) — company-owned devices only.
"""
import json
import time

from .base import BaseMdmProvider, DeviceInfo, ProviderError, TestResult, as_dt, cap, MAX_PAGES

TOKEN_URL = 'https://oauth2.googleapis.com/token'
API = 'https://androidmanagement.googleapis.com/v1'
SCOPE = 'https://www.googleapis.com/auth/androidmanagement'


def service_account(raw):
    try:
        data = json.loads(raw) if isinstance(raw, str) else dict(raw or {})
    except (ValueError, TypeError) as exc:
        raise ProviderError('The service account key is not valid JSON.', 'configuration_error') from exc
    if not data.get('client_email') or not data.get('private_key'):
        raise ProviderError('The service account key has no client_email or private_key.', 'configuration_error')
    return data


def assertion(sa, now=None):
    import jwt
    now = int(now or time.time())
    try:
        return jwt.encode({'iss': sa['client_email'], 'scope': SCOPE, 'aud': TOKEN_URL, 'iat': now, 'exp': now + 600},
                          sa['private_key'], algorithm='RS256',
                          headers={'kid': sa.get('private_key_id', '')} if sa.get('private_key_id') else None)
    except Exception as exc:
        raise ProviderError('The service account private key could not be used.', 'configuration_error') from exc


def enterprise_name(ref):
    ref = (ref or '').strip()
    return ref if ref.startswith('enterprises/') else f'enterprises/{ref}'


class AndroidProvider(BaseMdmProvider):
    kind = 'android'
    label = 'Android Management API'
    apps_supported = True

    def _headers(self):
        sa = service_account(self.need('service_account_json')['service_account_json'])
        data = self.http.token_post(TOKEN_URL, {'grant_type': 'urn:ietf:params:oauth:grant-type:jwt-bearer',
                                                'assertion': assertion(sa)})
        return {'Authorization': f"Bearer {data['access_token']}", 'Accept': 'application/json'}

    def _ref(self):
        ref = (self.connection.account_ref or '').strip()
        if not ref:
            raise ProviderError('Enter the enterprise ID (customer connection) or the Cloud project ID '
                                '(MSP-wide connection).', 'configuration_error')
        return ref

    def enterprises(self, headers):
        """[(name, display name)] this connection covers."""
        ref = self._ref()
        if not self.connection.is_msp_wide:
            return [(enterprise_name(ref), '')]
        out, token, pages = [], None, 0
        while pages < MAX_PAGES:
            params = {'projectId': ref, 'pageSize': 100}
            if token:
                params['pageToken'] = token
            _, data = self.http.get(f'{API}/enterprises', headers=headers, params=params)
            for e in (data or {}).get('enterprises') or []:
                if e.get('name'):
                    out.append((e['name'], e.get('enterpriseDisplayName') or ''))
            token = (data or {}).get('nextPageToken')
            pages += 1
            if not token:
                break
        return out

    def test_connection(self):
        try:
            headers = self._headers()
            ents = self.enterprises(headers)
            readable = [e for e, _ in ents if self.http.probe(f'{API}/{e}/devices', headers, {'pageSize': 1})]
        except ProviderError as exc:
            return TestResult(False, exc.public_message)
        caps = {'inventory': bool(readable), 'compliance': bool(readable), 'encryption': bool(readable),
                'apps': bool(readable), 'actions': [], 'enterprises': len(ents),
                'read_only_enforced_by_clientst0r': True}
        perms = [SCOPE + ' (manage scope: read-only enforced by Clientst0r)']
        if not readable:
            return TestResult(False, 'Signed in, but no enterprise devices are readable.', permissions=perms,
                              capabilities=caps, excess=[SCOPE])
        return TestResult(True, f'Connected; {len(readable)} enterprise(s) readable.', version='AMAPI v1',
                          permissions=perms, capabilities=caps, excess=[SCOPE])

    def list_devices(self):
        headers = self._headers()
        out = []
        for ent, label in self.enterprises(headers):
            token, pages = None, 0
            while pages < MAX_PAGES:
                params = {'pageSize': 100}
                if token:
                    params['pageToken'] = token
                _, data = self.http.get(f'{API}/{ent}/devices', headers=headers, params=params)
                for d in (data or {}).get('devices') or []:
                    if d.get('name'):
                        out.append(self._device(d, ent, label))
                cap(out)
                token = (data or {}).get('nextPageToken')
                pages += 1
                if not token:
                    break
        return out

    def _device(self, d, ent, label):
        hw, sw = d.get('hardwareInfo') or {}, d.get('softwareInfo') or {}
        ds = d.get('deviceSettings') or {}
        owner = {'COMPANY_OWNED': 'corporate', 'PERSONALLY_OWNED': 'personal'}.get(d.get('ownership') or '', 'unknown')
        compliant = d.get('policyCompliant')
        details = d.get('nonComplianceDetails') or []
        reasons = ', '.join(sorted({str(x.get('nonComplianceReason') or x.get('settingName') or '') for x in details} - {''}))
        apps = None
        if d.get('applicationReports') is not None:
            apps = [{'name': a.get('displayName') or a.get('packageName') or '', 'version': a.get('versionName') or ''}
                    for a in (d.get('applicationReports') or [])[:500]]
        brand = hw.get('brand') or hw.get('manufacturer') or ''
        return DeviceInfo(
            provider_id=d['name'], name=f"{brand} {hw.get('model') or ''}".strip() or d['name'].rsplit('/', 1)[-1],
            scope_key=ent, scope_label=label or ent, platform='android', manufacturer=hw.get('manufacturer') or brand,
            model=hw.get('model') or '', serial_number=hw.get('serialNumber') or '', os_name='Android',
            os_version=sw.get('androidVersion') or '',
            enrollment=f"{(d.get('managementMode') or '').replace('_', ' ').title()} · {(d.get('state') or '').title()}".strip(' ·'),
            enrolled_at=as_dt(d.get('enrollmentTime')),
            last_checkin_at=as_dt(d.get('lastStatusReportTime') or d.get('lastPolicySyncTime')),
            compliance='compliant' if compliant is True else ('noncompliant' if compliant is False else 'unknown'),
            compliance_detail=reasons[:500],
            encrypted=ds.get('isEncrypted') if isinstance(ds.get('isEncrypted'), bool) else None,
            policy_state=(d.get('appliedPolicyName') or d.get('policyName') or '').rsplit('/', 1)[-1],
            ownership=owner, assigned_user_name=(d.get('userName') or '').rsplit('/', 1)[-1], apps=apps,
            extra={'security_patch': sw.get('securityPatchLevel') or '',
                   'security_posture': (d.get('securityPosture') or {}).get('devicePosture') or ''})
