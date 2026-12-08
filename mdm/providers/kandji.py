"""Kandji (Iru Endpoint Management) over its tenant API.

Base URL https://{subdomain}.api.kandji.io (US) or .api.eu.kandji.io (EU);
a tenant API token (Bearer) whose permissions are ticked per endpoint. A
read-only token needs "Device list" and "Device details" (and, for
compliance, "Device status"); no action permission is needed or used.

Inventory: GET /api/v1/devices (limit / offset). FileVault state comes from
GET /api/v1/devices/{id}/details and compliance from the library-item and
parameter results of GET /api/v1/devices/{id}/status, both read for at most
DETAIL_BUDGET devices per sync (the tenant shares 10,000 requests an hour);
devices beyond the budget keep their last values. Secrets endpoints
(FileVault key, bypass codes, unlock PIN) are never called.
"""
import re

from .base import BaseMdmProvider, DeviceInfo, ProviderError, TestResult, as_dt, cap, platform_of, MAX_PAGES

PAGE = 300
DETAIL_BUDGET = 400
SUBDOMAIN_RE = re.compile(r'^[a-z0-9][a-z0-9-]{0,62}$')
BAD_STATUS = {'FAILED', 'ERROR', 'FAIL', 'INCOMPATIBLE'}


class KandjiProvider(BaseMdmProvider):
    kind = 'kandji'
    label = 'Kandji'

    def _base(self):
        sub = (self.connection.account_ref or '').strip().lower()
        if not SUBDOMAIN_RE.match(sub):
            raise ProviderError('Enter the Kandji subdomain (letters, digits and dashes).', 'configuration_error')
        return f"https://{sub}.api.{'eu.' if self.connection.region == 'eu' else ''}kandji.io"

    def _headers(self):
        token = self.need('api_token')['api_token']
        return {'Authorization': f'Bearer {token}', 'Accept': 'application/json'}

    def test_connection(self):
        try:
            base, headers = self._base(), self._headers()
            listing = self.http.probe(f'{base}/api/v1/devices', headers, {'limit': 1})
            if not listing:
                return TestResult(False, 'The token cannot list devices: tick "Device list" for the token.',
                                  capabilities={'inventory': False})
            _, rows = self.http.get(f'{base}/api/v1/devices', headers=headers, params={'limit': 1})
            details = status = None
            if rows:
                dev = rows[0].get('device_id')
                details = self.http.probe(f'{base}/api/v1/devices/{dev}/details', headers)
                status = self.http.probe(f'{base}/api/v1/devices/{dev}/status', headers)
        except ProviderError as exc:
            return TestResult(False, exc.public_message)
        perms = ['Device list'] + (['Device details'] if details else []) + (['Device status'] if status else [])
        caps = {'inventory': True, 'encryption': bool(details), 'compliance': bool(status), 'apps': False,
                'actions': []}
        note = '' if rows else ' (no devices yet, so details and status could not be checked)'
        return TestResult(True, f'Connected to Kandji{note}.', version='API v1', permissions=perms, capabilities=caps)

    def list_devices(self):
        base, headers = self._base(), self._headers()
        rows, offset, pages = [], 0, 0
        while pages < MAX_PAGES:
            _, data = self.http.get(f'{base}/api/v1/devices', headers=headers, params={'limit': PAGE, 'offset': offset})
            data = data or []
            if not isinstance(data, list):
                raise ProviderError('Kandji returned an unexpected device list.', 'invalid_response')
            rows.extend(data)
            cap(rows)
            pages += 1
            if len(data) < PAGE:
                break
            offset += PAGE
        out, budget = [], DETAIL_BUDGET
        for r in rows:
            if not r.get('device_id') or r.get('is_removed'):
                continue
            d = self._device(r)
            if budget > 0:
                budget -= 1
                self._enrich(base, headers, d, r)
            out.append(d)
        return out

    def _enrich(self, base, headers, d, r):
        dev = r['device_id']
        try:
            if d.platform == 'macos':
                status, det = self.http.get(f'{base}/api/v1/devices/{dev}/details', headers=headers, allow=(200, 403, 404))
                fv = ((det or {}).get('filevault') or {}) if isinstance(det, dict) else {}
                if isinstance(fv.get('filevault_enabled'), bool):
                    d.encrypted = fv['filevault_enabled']
            status, st = self.http.get(f'{base}/api/v1/devices/{dev}/status', headers=headers, allow=(200, 403, 404))
            if isinstance(st, dict):
                items = (st.get('library_items') or []) + (st.get('parameters') or [])
                bad = [i.get('name') or i.get('item_name') or '' for i in items
                       if str(i.get('status') or '').upper() in BAD_STATUS]
                if items:
                    d.compliance = 'noncompliant' if bad else 'compliant'
                    d.compliance_detail = ('Failing: ' + ', '.join(b for b in bad if b)[:450]) if bad else ''
        except ProviderError as exc:
            if exc.reason in ('authentication_failure', 'rate_limited'):
                raise

    def _device(self, r):
        user = r.get('user')
        if isinstance(user, dict):
            uname, email = user.get('name') or '', (user.get('email') or '').lower()
        else:
            uname, email = str(user or ''), ''
        platform = platform_of(r.get('platform'))
        return DeviceInfo(
            provider_id=str(r['device_id']), name=r.get('device_name') or '', platform=platform,
            manufacturer='Apple', model=r.get('model') or '', serial_number=r.get('serial_number') or '',
            os_name=r.get('platform') or '', os_version=r.get('os_version') or '',
            enrollment='MDM enrolled' if r.get('mdm_enabled') else 'Agent only' if r.get('agent_installed') else '',
            enrolled_at=as_dt(r.get('first_enrollment')), last_checkin_at=as_dt(r.get('last_check_in')),
            compliance='unknown', policy_state=(f"Blueprint: {r['blueprint_name']}" if r.get('blueprint_name') else ''),
            ownership='unknown', assigned_user_name=uname, assigned_user_email=email, apps=None,
            extra={'asset_tag': r.get('asset_tag') or '', 'is_missing': bool(r.get('is_missing'))})
