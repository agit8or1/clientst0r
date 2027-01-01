from datetime import timedelta
from io import StringIO
from unittest import mock

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from assets.models import Asset, Relationship
from core.models import Organization, SystemSetting
from crypto_security import authorization as auth
from crypto_security import switches
from crypto_security.forms import AuthorizationForm
from crypto_security.models import (
    FEATURE_SWITCHES,
    CollectionAuthorization,
    CryptoSecuritySettings,
    ScopeSwitch,
)
from locations.models import Location


def turn_on(*orgs, **fields):
    row = SystemSetting.get_settings()
    row.crypto_security_enabled = True
    row.save()
    conf = CryptoSecuritySettings.get()
    for key, _label in FEATURE_SWITCHES:
        setattr(conf, key, key not in ('ai_enabled', 'standards_updates_enabled'))   # no network in tests
    for key, value in fields.items():
        setattr(conf, key, value)
    conf.save()
    for org in orgs:
        ScopeSwitch.objects.create(organization=org, enabled=True)
    return conf


class SchedulerSwitchTests(TestCase):
    def test_the_scheduled_command_does_nothing_while_the_module_is_off(self):
        turn_on(Organization.objects.create(name='Off', slug='off'))
        row = SystemSetting.get_settings()
        row.crypto_security_enabled = False
        row.save()
        out = StringIO()
        with mock.patch('crypto_security.jobs.exceptions.end_due') as ended, \
                mock.patch('crypto_security.jobs.policies.sync') as synced, \
                mock.patch('crypto_security.jobs.assess_due') as assessed:
            call_command('crypto_security_run', stdout=out)
        self.assertIn('off', out.getvalue())
        for part in (ended, synced, assessed):
            part.assert_not_called()


class AuthorizationTests(TestCase):
    def test_only_sources_that_can_deliver_are_offered(self):
        offered = {key for key, _label in AuthorizationForm(organization=self.org).fields['source'].choices}
        self.assertIn('import', offered)
        self.assertFalse(offered & {'vendor', 'manual'})

    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Alder', slug='alder')
        cls.other = Organization.objects.create(name='Birch', slug='birch')
        cls.asker = User.objects.create_user('asker', password='x')
        cls.boss = User.objects.create_user('boss', password='x')
        cls.asset = Asset.objects.create(organization=cls.org, name='fw-1', asset_type='firewall')
        cls.asset2 = Asset.objects.create(organization=cls.org, name='srv-1', asset_type='server')
        cls.foreign = Asset.objects.create(organization=cls.other, name='fw-2', asset_type='firewall')
        cls.site = Location.objects.create(organization=cls.org, name='HQ')
        Relationship.objects.create(organization=cls.org, source_type='asset', source_id=cls.asset.pk,
                                    target_type='location', target_id=cls.site.pk, relation_type='runs_on')

    def draft(self, assets=(), excluded=(), **kwargs):
        now = timezone.now()
        fields = {'organization': self.org, 'source': 'import', 'categories': ['vpn'],
                  'data_classes': ['internal'], 'justification': 'Yearly review', 'requested_by': self.asker,
                  'effective_from': now - timedelta(minutes=1), 'expires_at': now + timedelta(days=30), **kwargs}
        row = CollectionAuthorization.objects.create(**fields)
        row.assets.set(assets)
        row.excluded_assets.set(excluded)
        return row

    def approved(self, **kwargs):
        return auth.approve(self.draft(**kwargs), self.boss)

    def reason(self, asset=None, source='import', category='vpn', **kwargs):
        return auth.decide(self.org.pk, source, category, asset=asset or self.asset, **kwargs).reason

    def test_everything_is_off_on_a_new_install(self):
        self.assertFalse(SystemSetting.get_settings().crypto_security_enabled)
        conf = CryptoSecuritySettings.get()
        for key, _label in FEATURE_SWITCHES:
            self.assertFalse(getattr(conf, key), key)
            self.assertFalse(switches.feature_enabled(key), key)
        self.assertEqual(self.reason(), 'module_off')

    def test_global_switch_overrides_everything_below_it(self):
        turn_on(self.org)
        self.approved(assets=[self.asset])
        self.assertEqual(self.reason(), 'authorized')
        SystemSetting.objects.update(crypto_security_enabled=False)
        row = SystemSetting.get_settings()
        row.crypto_security_enabled = False
        row.save()
        self.assertEqual(self.reason(), 'module_off')

    def test_nothing_is_allowed_without_an_approved_current_scope(self):
        turn_on(self.org)
        self.assertEqual(self.reason(), 'not_authorized')
        self.draft(assets=[self.asset])
        self.assertEqual(self.reason(), 'not_authorized')
        row = self.approved(assets=[self.asset])
        self.assertEqual(self.reason(), 'authorized')
        self.assertEqual(self.reason(self.asset2), 'not_authorized')
        self.assertEqual(self.reason(category='email'), 'not_authorized')
        self.assertEqual(self.reason(source='manual'), 'not_authorized')
        self.assertEqual(self.reason(data_class='restricted'), 'not_authorized')
        self.assertEqual(self.reason(now=row.expires_at), 'not_authorized')
        self.assertEqual(self.reason(now=row.effective_from - timedelta(seconds=1)), 'not_authorized')

    def test_other_customer_and_invented_sources_are_refused(self):
        turn_on(self.org, self.other)
        self.approved(all_assets=True)
        self.assertEqual(self.reason(self.foreign), 'other_customer')
        self.assertFalse(auth.decide(self.other.pk, 'import', 'vpn', asset=self.foreign))
        for source in ('scan', 'nmap', '', '10.0.0.0/8'):
            self.assertEqual(self.reason(source=source), 'unknown_source_or_category')

    def test_exclusion_wins_over_every_inclusion(self):
        turn_on(self.org)
        self.approved(all_assets=True)
        self.approved(source='manual', assets=[self.asset2], excluded=[self.asset])
        self.assertEqual(self.reason(), 'excluded')
        self.assertEqual(self.reason(self.asset2), 'authorized')

    def test_new_assets_need_a_scope_that_says_so(self):
        turn_on(self.org)
        self.approved(assets=[self.asset])
        new = Asset.objects.create(organization=self.org, name='new', asset_type='server')
        self.assertEqual(self.reason(new), 'not_authorized')
        self.approved(all_assets=True)
        self.assertEqual(self.reason(new), 'authorized')

    def test_revocation_and_emergency_stop_apply_to_the_next_check(self):
        conf = turn_on(self.org)
        row = self.approved(assets=[self.asset])
        conf.suspended_at = timezone.now()
        conf.save()
        self.assertEqual(self.reason(), 'suspended')
        self.assertFalse(switches.feature_enabled('scheduled_assessments_enabled'))
        self.assertTrue(switches.feature_enabled('reports_enabled'))
        conf.suspended_at = None
        conf.save()
        self.assertEqual(self.reason(), 'authorized')
        auth.revoke(row, self.boss, 'contract ended')
        self.assertEqual(self.reason(), 'not_authorized')
        self.assertEqual([e.action for e in row.events.all()], ['approved', 'revoked'])
        self.assertEqual(row.events.first().scope['assets'], [self.asset.pk])

    def test_site_switch_and_site_scope(self):
        turn_on(self.org)
        self.approved(all_assets=True, location=self.site)
        self.assertEqual(self.reason(), 'authorized')
        self.assertEqual(self.reason(self.asset2), 'not_authorized')
        ScopeSwitch.objects.create(organization=self.org, location=self.site, enabled=False)
        self.assertEqual(self.reason(), 'site_off')

    def test_category_integration_and_customer_switches(self):
        turn_on(self.org, disabled_categories=['vpn'], integrations_enabled=False)
        self.approved(all_assets=True, categories=['vpn', 'email'])
        self.approved(all_assets=True, source='rmm', categories=['email'])
        self.assertEqual(self.reason(), 'category_off')
        self.assertEqual(self.reason(category='email'), 'authorized')
        self.assertEqual(self.reason(category='email', source='rmm'), 'integrations_off')
        ScopeSwitch.objects.update(enabled=False)
        self.assertEqual(self.reason(category='email'), 'customer_off')

    def test_two_person_approval_and_limits(self):
        turn_on(self.org, two_person_approval=True, max_authorization_days=60)
        row = self.draft(assets=[self.asset])
        with self.assertRaises(PermissionDenied):
            auth.approve(row, self.asker)
        auth.approve(row, self.boss)
        with self.assertRaises(ValidationError):
            auth.approve(row, self.boss)
        with self.assertRaises(ValidationError):
            auth.approve(self.draft(assets=[self.foreign]), self.boss)
        with self.assertRaises(ValidationError):
            auth.approve(self.draft(expires_at=timezone.now() + timedelta(days=90)), self.boss)
        with self.assertRaises(ValidationError):
            auth.approve(self.draft(categories=['everything']), self.boss)

    def test_preview_matches_the_decision(self):
        turn_on(self.org)
        row = self.approved(all_assets=True, excluded=[self.asset2])
        shown = auth.preview(row)
        self.assertEqual([list(shown['assets']), list(shown['excluded'])], [[self.asset], [self.asset2]])
        for asset in (self.asset, self.asset2):
            self.assertEqual(bool(auth.decide(self.org.pk, 'import', 'vpn', asset=asset)), asset in shown['assets'])
