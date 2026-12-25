"""Shared fixtures for the telephony tests. Providers are never called: the
Twilio REST call is mocked and webhooks are signed locally."""
import hashlib
import hmac
import json
import time
from email.utils import format_datetime
from urllib.parse import urlencode

from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.http import QueryDict
from django.test import TestCase
from django.utils import timezone

from accounts.models import Membership, Role
from core.models import Organization
from telephony.adapters.twilio import compute_signature
from telephony.models import (
    PROVIDER_SIGNED,
    PROVIDER_TWILIO,
    TelephonyConnection,
    TelephonySettings,
)

TEST_MIDDLEWARE = [m for m in django_settings.MIDDLEWARE
                   if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m]

ACCOUNT = 'AC' + 'a' * 32
TOKEN = 'test-auth-token'
HOST = 'testserver'


class TelephonyTestCase(TestCase):
    """Drops the page-level "telephony on" cache after each test, so a test
    that turned telephony on never leaks into the next one."""

    def tearDown(self):
        cache.delete(TelephonySettings.PAGE_CACHE_KEY)
        super().tearDown()


def sid(n):
    return 'CA' + f'{n:032x}'


def enable(**extra):
    row = TelephonySettings.load()
    row.enabled = True
    for k, v in extra.items():
        setattr(row, k, v)
    row.save()
    return row


def twilio_connection(**extra):
    conn = TelephonyConnection(name=extra.pop('name', 'Twilio'), provider=PROVIDER_TWILIO, is_active=True,
                               caller_id_e164='+13125550100', **extra)
    conn.set_credentials({'account_sid': ACCOUNT, 'auth_token': TOKEN})
    conn.save()
    return conn


def signed_connection(secret='s3cret-for-tests', **extra):
    conn = TelephonyConnection(name=extra.pop('name', 'Bridge'), provider=PROVIDER_SIGNED, is_active=True, **extra)
    conn.set_credentials({'hmac_secret': secret})
    conn.save()
    return conn


def twilio_params(**over):
    params = {'AccountSid': ACCOUNT, 'CallSid': sid(1), 'CallStatus': 'ringing', 'Direction': 'inbound',
              'From': '+13122010123', 'To': '+13125550100', 'SequenceNumber': '0',
              'Timestamp': format_datetime(timezone.now()), 'CallbackSource': 'call-progress-events'}
    params.update(over)
    return {k: v for k, v in params.items() if v is not None}


def post_twilio(client, conn, params, query='', token=TOKEN, signature=None, **headers):
    path = f'/telephony/webhooks/{conn.pk}/' + (f'?{query}' if query else '')
    qd = QueryDict(mutable=True)
    for k, v in params.items():
        qd[k] = v
    sig = signature if signature is not None else compute_signature(token, f'http://{HOST}{path}', qd)
    return client.post(path, data=urlencode(params), content_type='application/x-www-form-urlencoded',
                       HTTP_X_TWILIO_SIGNATURE=sig, **headers)


def post_signed(client, conn, events, secret='s3cret-for-tests', ts=None, signature=None, body=None):
    body = body if body is not None else json.dumps({'v': 1, 'events': events}).encode()
    ts = str(int(time.time())) if ts is None else ts
    sig = signature if signature is not None else 'sha256=' + hmac.new(
        secret.encode(), f'{ts}.'.encode() + body, hashlib.sha256).hexdigest()
    headers = {'HTTP_X_CST0R_SIGNATURE': sig}
    if ts != '':
        headers['HTTP_X_CST0R_TIMESTAMP'] = ts
    return client.post(f'/telephony/webhooks/{conn.pk}/', data=body, content_type='application/json', **headers)


def org(name):
    return Organization.objects.create(name=name, slug=name.lower().replace(' ', '-'))


def superuser(name='tel-admin'):
    return User.objects.create_superuser(name, f'{name}@example.test', 'pw')


def scoped_tech(name, organization, role=Role.ADMIN):
    """An MSP technician reaching only `organization` (membership, no global role)."""
    from psa.tests._base import _make_msp_tech
    user = User.objects.create_user(name, f'{name}@example.test', 'pw')
    _make_msp_tech(user, explicit_role=False)
    Membership.objects.create(user=user, organization=organization, role=role)
    return user


def login(client, user, organization=None):
    client.force_login(user)
    session = client.session
    session['2fa_prompted'] = True
    if organization is not None:
        session['current_organization_id'] = organization.id
    session.save()
