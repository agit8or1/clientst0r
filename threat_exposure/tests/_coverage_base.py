"""Shared fixtures of the identity, endpoint, email and cloud tests (118.7,
118.8, 118.10, 118.11)."""
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE
from threat_exposure.coverage import engine_map
from threat_exposure.models import ControlAssessment, ControlDefinition
from threat_exposure.scoring import compute

from .test_foundation import make_tech, set_system


def control(key):
    return ControlDefinition.objects.get(key=key)


def row(org, key, **scope):
    qs = ControlAssessment.objects.filter(organization=org, control__key=key)
    if 'population' in scope:
        qs = qs.filter(scope_kind='population', population=scope['population'])
    elif 'asset' in scope:
        qs = qs.filter(scope_kind='asset', asset=scope['asset'])
    else:
        qs = qs.filter(scope_kind='customer')
    return qs.first()


def engine_control(org, key, areas=None, scope_id=None):
    """The engine's explanation of control `key` for `org` (first match, or
    the one at `scope_id`)."""
    result = compute(engine_map.build_inputs(org, areas))
    for cat in result.categories:
        for c in cat.controls:
            if c.control_id == key and (scope_id is None or c.scope_id == scope_id):
                return c, result
    return None, result


def m365(org, *, users=50, guests=0, admins=5, policies=None, when=None, active=True, status='success',
         secure_score=None, defender_alerts=None):
    from integrations.models import M365Connection
    when = when if when is not None else timezone.now() - timedelta(hours=2)
    data = {
        'users': ([{'userPrincipalName': f'user{i}@example.invalid', 'accountEnabled': True} for i in range(users)]
                  + [{'userPrincipalName': f'guest{i}_x.com#EXT#@example.invalid', 'accountEnabled': True}
                     for i in range(guests)]),
        'roles': [{'id': 'r1', 'displayName': 'Global Administrator',
                   'members': [{'userPrincipalName': f'user{i}@example.invalid'} for i in range(admins)]},
                  {'id': 'r2', 'displayName': 'Directory Readers',
                   'members': [{'userPrincipalName': 'reader@example.invalid'}]}],
        'conditional_access_policies': policies or [],
        'secure_score': secure_score or {},
        'defender_alerts': defender_alerts or [],
    }
    return M365Connection.objects.create(organization=org, name='Tenant', tenant_id='t-1', last_sync_at=when,
                                         last_sync_status=status, is_active=active, cached_data=data)


def mfa_policy(name='Require MFA', state='enabled', exclude_users=(), include_roles=(), all_users=True):
    users = {'includeUsers': ['All'] if all_users else [], 'excludeUsers': list(exclude_users)}
    if include_roles:
        users['includeRoles'] = list(include_roles)
    return {'displayName': name, 'state': state, 'conditions': {'users': users},
            'grantControls': {'builtInControls': ['mfa']}}


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CoverageBase(TestCase):
    def setUp(self):
        set_system(threat_exposure_enabled=True)
        self.a = Organization.objects.create(name='Cov-A', slug='cov-a')
        self.b = Organization.objects.create(name='Cov-B', slug='cov-b')
        self.su = User.objects.create_superuser('cov-su', 'su@example.invalid', 'pw')

    def login(self, user):
        self.client.force_login(user)
        return self.client

    def tech(self, name, role='tech_l2', orgs=None):
        return make_tech(name, role, orgs if orgs is not None else [self.a])
