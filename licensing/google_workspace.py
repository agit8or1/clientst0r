"""73.1: Google Workspace license reads (Enterprise License Manager API).

Authentication is a service account with domain-wide delegation: a JWT
signed RS256 with the account's private key (`cryptography`), for the
delegated administrator, with the read-only scope
`https://www.googleapis.com/auth/apps.licensing`, exchanged at
https://oauth2.googleapis.com/token (the token URI in the uploaded JSON is
ignored, so a key file can never point the call elsewhere).

Data: GET https://licensing.googleapis.com/apps/licensing/v1/product/
{productId}/users?customerId=<domain> (listForProduct), paged with
nextPageToken. Each item is one user holding one SKU.

Every call has a bounded timeout and a bounded page count. Errors are
raised as GoogleWorkspaceError with a message the adapter wrote (never the
response body or a key).
"""
import base64
import json
import time

import requests

TOKEN_URL = 'https://oauth2.googleapis.com/token'
LICENSING_URL = 'https://licensing.googleapis.com/apps/licensing/v1/product/{product}/users'
SCOPE = 'https://www.googleapis.com/auth/apps.licensing'
TIMEOUT = 20
MAX_PAGES = 50
PAGE_SIZE = 1000


class GoogleWorkspaceError(Exception):
    pass


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def build_assertion(service_account: dict, subject: str, now=None) -> str:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    email = service_account.get('client_email') or ''
    key_pem = service_account.get('private_key') or ''
    if not email or not key_pem:
        raise GoogleWorkspaceError('The service account JSON needs client_email and private_key.')
    try:
        key = serialization.load_pem_private_key(key_pem.encode('utf-8'), password=None)
    except (ValueError, TypeError) as exc:
        raise GoogleWorkspaceError('The service account private key cannot be read.') from exc
    iat = int(now if now is not None else time.time())
    header = {'alg': 'RS256', 'typ': 'JWT'}
    if service_account.get('private_key_id'):
        header['kid'] = service_account['private_key_id']
    claims = {'iss': email, 'sub': subject, 'scope': SCOPE, 'aud': TOKEN_URL, 'iat': iat, 'exp': iat + 3600}
    signing_input = (_b64(json.dumps(header, separators=(',', ':')).encode())
                     + '.' + _b64(json.dumps(claims, separators=(',', ':')).encode()))
    try:
        sig = key.sign(signing_input.encode('ascii'), padding.PKCS1v15(), hashes.SHA256())
    except (AttributeError, TypeError) as exc:
        raise GoogleWorkspaceError('The service account key is not an RSA key.') from exc
    return signing_input + '.' + _b64(sig)


class GoogleWorkspaceClient:
    def __init__(self, conn, session=None):
        self.conn = conn
        self.session = session or requests.Session()
        self.session.trust_env = False
        self._token = None

    def _token_value(self):
        if self._token:
            return self._token
        assertion = build_assertion(self.conn.get_service_account(), self.conn.delegated_admin)
        try:
            r = self.session.post(TOKEN_URL, data={
                'grant_type': 'urn:ietf:params:oauth:grant-type:jwt-bearer', 'assertion': assertion},
                timeout=TIMEOUT)
        except requests.RequestException as exc:
            raise GoogleWorkspaceError(f'Google token endpoint unreachable ({exc.__class__.__name__}).') from exc
        if r.status_code != 200:
            hint = ''
            try:
                err = (r.json() or {}).get('error', '')
            except ValueError:
                err = ''
            if err in ('unauthorized_client', 'access_denied'):
                hint = ' Check domain-wide delegation for the licensing scope.'
            elif err == 'invalid_grant':
                hint = ' Check the delegated administrator address and the key.'
            raise GoogleWorkspaceError(f'Google refused the service account (HTTP {r.status_code}'
                                       f'{", " + err if err else ""}).{hint}')
        try:
            self._token = r.json().get('access_token') or ''
        except ValueError:
            self._token = ''
        if not self._token:
            raise GoogleWorkspaceError('Google returned no access token.')
        return self._token

    def list_assignments(self, product_id):
        """Every assignment of `product_id` for the customer."""
        out, token = [], None
        url = LICENSING_URL.format(product=requests.utils.quote(product_id, safe=''))
        for _ in range(MAX_PAGES):
            params = {'customerId': self.conn.customer_domain, 'maxResults': PAGE_SIZE}
            if token:
                params['pageToken'] = token
            try:
                r = self.session.get(url, params=params, timeout=TIMEOUT,
                                     headers={'Authorization': f'Bearer {self._token_value()}',
                                              'Accept': 'application/json'})
            except requests.RequestException as exc:
                raise GoogleWorkspaceError(f'Google licensing API unreachable ({exc.__class__.__name__}).') from exc
            if r.status_code in (401, 403):
                raise GoogleWorkspaceError(f'Google denied the license read for {product_id} (HTTP {r.status_code}).')
            if r.status_code == 404:
                return out   # the customer has no such product
            if r.status_code != 200:
                raise GoogleWorkspaceError(f'Google licensing API returned HTTP {r.status_code} for {product_id}.')
            try:
                data = r.json()
            except ValueError as exc:
                raise GoogleWorkspaceError('Google returned a response that is not JSON.') from exc
            out.extend(data.get('items') or [])
            token = data.get('nextPageToken')
            if not token:
                return out
        raise GoogleWorkspaceError(f'More than {MAX_PAGES * PAGE_SIZE} assignments for {product_id}; '
                                   'the read was stopped.')
