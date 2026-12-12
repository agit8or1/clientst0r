"""Shared fixtures of the 118.12-118.14 tests (not a test module)."""
from dataclasses import replace

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE
from threat_exposure.models import ControlAssessment, ControlDefinition
from threat_exposure.models.config import build_scoring_model
from threat_exposure.scoring import AssessmentInputs, compute
from threat_exposure.tests.test_foundation import make_tech, set_system  # noqa: F401


def engine_result(org, *, incidents=(), applicability=()):
    """Score the customer's stored control rows (a minimal adapter for tests)."""
    controls = tuple(ca.to_control_result(as_of=timezone.now()) for ca in
                     ControlAssessment.objects.filter(organization=org).select_related('control'))
    inputs = AssessmentInputs(controls=controls, incidents=tuple(incidents), applicability=tuple(applicability),
                              as_of=timezone.now())
    return compute(inputs, build_scoring_model())


def override_keys(result):
    return {o.key for o in result.overrides}


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ResilienceBase(TestCase):
    def setUp(self):
        set_system(threat_exposure_enabled=True, backup_monitoring_enabled=True)
        self.a = Organization.objects.create(name='RES-A', slug='res-a')
        self.b = Organization.objects.create(name='RES-B', slug='res-b')
        self.su = User.objects.create_superuser('res-su', 'su@example.invalid', 'pw')
        self.client = Client()
        self.client.force_login(self.su)

    def control(self, key):
        return ControlDefinition.objects.get(key=key)

    def login(self, user):
        self.client = Client()
        self.client.force_login(user)


__all__ = ['ResilienceBase', 'engine_result', 'override_keys', 'make_tech', 'set_system', 'replace']
