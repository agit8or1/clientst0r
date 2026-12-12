"""118.10 email security: SPF, DKIM and DMARC from stored DNS discovery
results and documented records (never a live lookup), unknown when neither
answers, the e-mail profile, and the email page."""
from datetime import timedelta
from unittest import mock

from django.urls import reverse
from django.utils import timezone

from audit.models import AuditLog
from threat_exposure.coverage import refresh
from threat_exposure.models import EmailSecurityProfile

from ._coverage_base import CoverageBase, engine_control, m365, row


def _no_dns(*args, **kwargs):  # pragma: no cover - fails the test if reached
    raise AssertionError('DNS must not be queried while assessing email security')


class EmailBase(CoverageBase):
    def domain(self, name, org=None, **fields):
        from customer360.models import CustomerDomain
        return CustomerDomain.objects.create(organization=org or self.a, name=name, **fields)

    def dns(self, domain, when=None, **parsed):
        from customer360.models import DomainObservation
        base = {'exists': True, 'mx': ['mx.example.invalid'], 'spf': '', 'spf_records': [], 'dmarc': '',
                'dkim': {}}
        base.update(parsed)
        return DomainObservation.objects.create(domain=domain, source='dns', status='ok', parsed=base,
                                                observed_at=when or timezone.now() - timedelta(hours=3))


@mock.patch('customer360.domain_discovery.discover_dns', _no_dns)
class EmailPrefillTests(EmailBase):
    def test_spf_dkim_dmarc_from_stored_dns(self):
        good = self.domain('good.example')
        bad = self.domain('bad.example')
        self.dns(good, spf='v=spf1 include:spf.protection.outlook.com -all',
                 spf_records=['v=spf1 include:spf.protection.outlook.com -all'],
                 dmarc='v=DMARC1; p=none', dmarc_policy='none', dkim={'selector1': 'v=DKIM1; p=abc'})
        self.dns(bad, spf='', spf_records=[], dmarc='', dkim={'selector1': ''})
        refresh.run('email', self.a, self.su)
        spf = row(self.a, 'email-spf')
        self.assertEqual((spf.coverage_numerator, spf.coverage_denominator, spf.state), (1, 2, 'partially_implemented'))
        self.assertEqual(spf.provenance, 'integration_observed')
        self.assertEqual(spf.detail['domains'], {'good.example': True, 'bad.example': False})
        enf = row(self.a, 'email-dmarc-enforcement')
        self.assertEqual((enf.coverage_numerator, enf.state), (0, 'missing'))
        dkim = row(self.a, 'email-dkim')
        self.assertEqual((dkim.coverage_numerator, dkim.coverage_denominator), (1, 2))
        c, _r = engine_control(self.a, 'email-dmarc-enforcement', ['email'])
        self.assertEqual(c.status, 'missing')

    def test_documented_records_only_never_prove_absence(self):
        self.domain('doc.example', dmarc_record='v=DMARC1; p=reject', spf_record='')
        refresh.run('email', self.a, self.su)
        self.assertIsNone(row(self.a, 'email-spf'))           # blank documented field: unknown
        dm = row(self.a, 'email-dmarc')
        self.assertEqual((dm.state, dm.provenance, dm.evidence_source), ('enabled_unverified', 'manual', 'document'))
        self.assertEqual(row(self.a, 'email-dmarc-enforcement').coverage_numerator, 1)
        self.assertIsNone(row(self.a, 'email-dkim'))

    def test_no_domains_leaves_everything_unknown(self):
        refresh.run('email', self.a, self.su)
        self.assertIsNone(row(self.a, 'email-spf'))
        c, _r = engine_control(self.a, 'email-spf', ['email'])
        # no row: the adapter passes the control as Unknown (neither secure nor a failure)
        self.assertEqual((c.state, c.status), ('unknown', 'unknown'))

    def test_domain_without_mx_is_not_a_mail_domain(self):
        d = self.domain('web-only.example')
        self.dns(d, mx=[], spf='')
        refresh.run('email', self.a, self.su)
        self.assertIsNone(row(self.a, 'email-spf'))

    def test_stale_dns_observation_is_stale_in_the_engine(self):
        d = self.domain('old.example')
        self.dns(d, when=timezone.now() - timedelta(days=40), spf='v=spf1 -all', spf_records=['v=spf1 -all'])
        refresh.run('email', self.a, self.su)
        c, _r = engine_control(self.a, 'email-spf', ['email'])
        self.assertEqual(c.status, 'stale')

    def test_profile_prefill_fills_only_empty_fields(self):
        self.domain('acme.example', email_host='Microsoft 365', email_filtering='Mail gateway X')
        refresh.run('email', self.a, self.su)
        prof = EmailSecurityProfile.objects.get(organization=self.a)
        self.assertEqual((prof.email_provider, prof.email_security_provider), ('Microsoft 365', 'Mail gateway X'))
        prof.email_provider = 'Own server'
        prof.save()
        refresh.run('email', self.a, self.su)
        prof.refresh_from_db()
        self.assertEqual(prof.email_provider, 'Own server')

    def test_legacy_protocols_from_conditional_access(self):
        m365(self.a, policies=[{'displayName': 'Block legacy', 'state': 'enabled',
                                'conditions': {'clientAppTypes': ['exchangeActiveSync', 'other']},
                                'grantControls': {'builtInControls': ['block']}}])
        refresh.run('email', self.a, self.su)
        self.assertEqual(row(self.a, 'email-legacy-protocols-disabled').state, 'enabled_unverified')


@mock.patch('customer360.domain_discovery.discover_dns', _no_dns)
class EmailViewTests(EmailBase):
    def test_page_shows_domains_and_saves_profile(self):
        d = self.domain('page.example')
        self.dns(d, spf='v=spf1 -all', spf_records=['v=spf1 -all'])
        c = self.login(self.su)
        resp = c.get(reverse('threat_exposure:area', args=[self.a.pk, 'email']))
        self.assertContains(resp, 'page.example')
        self.assertContains(resp, 'Nothing is looked up from this page')
        resp = c.post(reverse('threat_exposure:email_profile', args=[self.a.pk]),
                      {'email_provider': 'Google Workspace', 'email_security_provider': ''})
        self.assertEqual(resp.status_code, 302)
        prof = EmailSecurityProfile.objects.get(organization=self.a)
        self.assertEqual(prof.email_provider, 'Google Workspace')
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_email_profile_saved').exists())

    def test_other_customer_domains_never_shown(self):
        self.domain('secret-b.example', org=self.b)
        tech = self.tech('cov-a-mail', 'tech_l2', [self.a])
        c = self.login(tech)
        resp = c.get(reverse('threat_exposure:area', args=[self.a.pk, 'email']))
        self.assertNotContains(resp, 'secret-b.example')
        self.assertEqual(c.post(reverse('threat_exposure:email_profile', args=[self.b.pk]),
                                {'email_provider': 'x'}).status_code, 404)
