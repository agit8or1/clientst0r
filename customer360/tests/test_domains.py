"""Customer 360 domains register (116.8) and public discovery (116.9).

Every resolver, RDAP and HTTP call is mocked: the DNS client is a fake object
(``FakeDns``), the HTTPS fetches go through a patched ``_fetch`` and the TLS
handshake is patched. Tests that exercise the real code paths with no mock run
under ``core.tests.standalone.no_network()``, so a missed mock fails at once
instead of calling out.
"""
import io
import sys
from datetime import timedelta
from unittest import mock, skipUnless

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.mail import get_connection
from django.core.management import call_command
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditLog
from core.a11y_lint import check_html, summarize
from core.models import Organization, SystemSetting
from core.safe_http import FetchError, FetchResult
from core.tests._r681_fixture import TEST_MIDDLEWARE, builtin, staff
from core.tests.standalone import no_network
from customer360 import domain_discovery as dd
from customer360 import domain_findings as dfind
from customer360.domain_names import display_name, normalize_domain, validate_web_url
from customer360.models import CustomerDomain, DomainFinding, DomainObservation

try:
    import dns.resolver  # noqa: F401
    HAVE_DNSPYTHON = True
except ImportError:
    HAVE_DNSPYTHON = False

NAME = 'acme-c360.com'
RDAP_BASE = 'https://rdap.registry.test/'
BOOTSTRAP = '{"services": [[["com", "net"], ["http://insecure.test/", "%s"]]]}' % RDAP_BASE
RDAP_JSON = '''{
  "ldhName": "ACME-C360.COM",
  "events": [{"eventAction": "registration", "eventDate": "2015-01-02T00:00:00Z"},
             {"eventAction": "expiration", "eventDate": "2030-06-01T00:00:00Z"}],
  "entities": [{"roles": ["registrar"], "handle": "999",
                "vcardArray": ["vcard", [["version", {}, "text", "4.0"], ["fn", {}, "text", "Example Registrar, Inc."]]]}],
  "nameservers": [{"ldhName": "NS1.DNSHOST.TEST"}, {"ldhName": "ns2.dnshost.test."}],
  "status": ["client transfer prohibited"],
  "secureDNS": {"delegationSigned": true},
  "notices": [{"title": "Terms of use"}]
}'''
POLICY = 'version: STSv1\nmode: enforce\nmx: mx1.mail.test\nmax_age: 86400\n'


def healthy_zone(name=NAME):
    return {
        (name, 'NS'): ['ns1.dnshost.test.', 'ns2.dnshost.test.'],
        (name, 'A'): ['203.0.113.10'],
        (name, 'MX'): ['10 mx1.mail.test.'],
        (name, 'TXT'): ['google-site-verification=abc', 'v=spf1 include:_spf.mail.test -all'],
        ('_spf.mail.test', 'TXT'): ['v=spf1 ip4:203.0.113.0/24 -all'],
        (f'_dmarc.{name}', 'TXT'): ['v=DMARC1; p=reject; rua=mailto:d@acme.test'],
        (f'_mta-sts.{name}', 'TXT'): ['v=STSv1; id=20260101'],
        (f'sel1._domainkey.{name}', 'TXT'): ['v=DKIM1; k=rsa; p=MIIB'],
        (name, 'CAA'): ['0 issue "letsencrypt.org"'],
        (name, 'DS'): ['12345 13 2 ABCDEF'],
        (name, 'DNSKEY'): ['257 3 13 KEYDATA'],
    }


class FakeDns:
    """Stands in for DnsClient. Zone values: a list of records, or one of
    'NXDOMAIN', 'SERVFAIL', 'TIMEOUT'. Unknown names answer NOERROR, empty."""

    def __init__(self, zone):
        self.zone = zone
        self.calls = []

    def query(self, name, rdtype):
        self.calls.append((name, rdtype))
        v = self.zone.get((name, rdtype), [])
        if v == 'NXDOMAIN':
            return {'records': [], 'ad': False, 'rcode': 'NXDOMAIN', 'error': None}
        if v == 'SERVFAIL':
            return {'records': None, 'ad': False, 'rcode': 'SERVFAIL', 'error': 'servfail'}
        if v == 'TIMEOUT':
            return {'records': None, 'ad': False, 'rcode': '', 'error': 'timeout'}
        return {'records': list(v), 'ad': False, 'rcode': 'NOERROR', 'error': None}


def default_http(name=NAME):
    return {
        dd.RDAP_BOOTSTRAP_URL: BOOTSTRAP,
        f'{RDAP_BASE}domain/{name}': RDAP_JSON,
        f'https://mta-sts.{name}/.well-known/mta-sts.txt': POLICY,
    }


def ok_tls(name=NAME, days=90, issuer="Let's Encrypt"):
    expires = timezone.now() + timedelta(days=days)
    return ('ok', {'host': name}, {'host': name, 'valid': True, 'issuer': issuer, 'subject': name,
                                    'expires_at': expires.isoformat(), 'issued_at': None}, '')


def locmem():
    return get_connection(backend='django.core.mail.backends.locmem.EmailBackend')


class _Fetcher:
    def __init__(self, table):
        self.table = table
        self.urls = []

    def __call__(self, url, budget, *, max_bytes, accept=None):
        self.urls.append(url)
        v = self.table.get(url)
        if isinstance(v, Exception):
            raise v
        if v is None:
            raise FetchError('Upstream returned HTTP 404')
        return FetchResult(url, 200, 'application/json', v)


def run_discovery(domain, zone=None, http=None, tls=None, budget=10, triggered_by='schedule'):
    fetcher = _Fetcher(default_http(domain.name) if http is None else http)
    with mock.patch.object(dd, '_fetch', fetcher), \
            mock.patch.object(dd, 'tls_handshake', return_value=tls or ok_tls(domain.name)), \
            no_network() as guard:
        out = dd.discover_domain(domain, budget_seconds=budget, triggered_by=triggered_by,
                                 dns_client=FakeDns(healthy_zone(domain.name) if zone is None else zone))
    assert not guard.attempts, guard.attempts
    return out


# -- normalisation ------------------------------------------------------------------------

class NormalisationTests(SimpleTestCase):

    def test_ascii_lower_case_without_trailing_dot(self):
        self.assertEqual(normalize_domain('  Example.COM. '), 'example.com')
        self.assertEqual(normalize_domain('https://WWW.Example.com/path?q=1'), 'www.example.com')

    def test_idn_becomes_punycode_and_displays_back(self):
        ascii_name = normalize_domain('bücher.de')
        self.assertEqual(ascii_name, 'xn--bcher-kva.de')
        self.assertEqual(display_name(ascii_name), 'bücher.de')

    def test_ip_addresses_refused(self):
        for value in ('192.0.2.1', '::1', '[2001:db8::1]', '0x7f.1', '2130706433', 'host.123', 'http://10.0.0.1/'):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                normalize_domain(value)

    def test_internal_names_need_explicit_permission(self):
        for value in ('fileserver', 'corp.local', 'dc01.ad.internal', 'printer.home.arpa', 'x.localhost', 'a.lan'):
            with self.subTest(value=value):
                with self.assertRaises(ValidationError):
                    normalize_domain(value)
                self.assertTrue(normalize_domain(value, allow_internal=True))

    def test_malformed_names_refused(self):
        for value in ('', 'a..b.com', '-lead.com', 'trail-.com', 'sp ace.com', 'user@x.com', 'x.com:8080',
                      '*.example.com', ('a' * 64) + '.com', '.'.join(['abcdefgh'] * 32) + '.com'):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                normalize_domain(value)

    def test_portal_urls_http_only(self):
        validate_web_url('https://portal.example.com/')
        validate_web_url('http://portal.example.com/')
        for bad in ('ftp://files.example.com/', 'javascript:alert(1)'):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                validate_web_url(bad)


class ParsingTests(SimpleTestCase):

    def test_spf_lookup_count_follows_includes_and_redirects(self):
        records = {'a.test': 'v=spf1 include:b.test mx a -all', 'b.test': 'v=spf1 exists:x.test ip4:1.2.3.4 -all',
                   'r.test': 'v=spf1 include:a.test'}
        count, partial = dd.count_spf_lookups('v=spf1 include:a.test redirect=r.test', records.get)
        # include:a(1) + [include:b(1) + [exists(1)] + mx(1) + a(1)] + redirect(1) (r.test -> a.test already seen: 1)
        self.assertEqual(count, 7)
        self.assertFalse(partial)

    def test_spf_count_is_partial_when_an_include_fails(self):
        count, partial = dd.count_spf_lookups('v=spf1 include:gone.test -all', lambda n: None)
        self.assertEqual((count, partial), (1, True))

    def test_pass_all(self):
        self.assertTrue(dd.spf_pass_all('v=spf1 include:x.test +all'))
        self.assertTrue(dd.spf_pass_all('v=spf1 all'))
        self.assertFalse(dd.spf_pass_all('v=spf1 include:x.test ~all'))
        self.assertFalse(dd.spf_pass_all('v=spf1 -all'))

    def test_rdap_parse(self):
        import json
        p = dd.parse_rdap(json.loads(RDAP_JSON))
        self.assertEqual(p['registrar'], 'Example Registrar, Inc.')
        self.assertEqual((p['registered_on'], p['expires_on']), ('2015-01-02', '2030-06-01'))
        self.assertEqual(p['nameservers'], ['ns1.dnshost.test', 'ns2.dnshost.test'])
        self.assertTrue(p['delegation_signed'])

    def test_mta_sts_policy_and_mx_patterns(self):
        p = dd.parse_mta_sts_policy('version: STSv1\nmode: testing\nmx: *.mail.test\nmx: mx.other.test\nmax_age: 600')
        self.assertEqual((p['mode'], p['max_age']), ('testing', 600))
        self.assertTrue(dd.mx_matches_policy('mx1.mail.test', p['mx']))
        self.assertFalse(dd.mx_matches_policy('a.b.mail.test', p['mx']))
        self.assertTrue(dd.mx_matches_policy('mx.other.test.', p['mx']))

    def test_budget(self):
        b = dd.Budget(0)
        with self.assertRaises(dd.BudgetExhausted):
            b.slice(3)
        self.assertLessEqual(dd.Budget(10).slice(3), 3)


# -- fixtures ------------------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DomainBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        from accounts.models import Membership
        cls.org = Organization.objects.create(name='Acme C360', slug='acme-c360')
        cls.other = Organization.objects.create(name='Bravo C360', slug='bravo-c360')
        cls.su = User.objects.create_superuser('c360_root', 'root@msp.test', 'pw')
        cls.editor = staff('c360_editor', 'org_admin')
        cls.viewer = staff('c360_viewer', 'auditor')
        cls.scoped = staff('c360_scoped', 'org_admin')
        cls.scoped.profile.client_scope = 'selected'
        cls.scoped.profile.save()
        cls.scoped.profile.scope_organizations.set([cls.other])
        cls.customer = User.objects.create_user('c360_cust', 'cust@acme.test', 'pw')
        Membership.objects.create(user=cls.customer, organization=cls.org, role='admin', is_active=True,
                                  role_template=builtin('customer_admin'))
        s = SystemSetting.get_settings()
        s.notify_on_ssl_expiry = True
        s.notify_on_domain_expiry = True
        s.ssl_expiry_warning_days = 30
        s.domain_expiry_warning_days = 30
        s.smtp_enabled = True
        s.smtp_host = 'smtp.test'
        s.smtp_port = 587
        s.smtp_username = 'mailer@msp.test'
        s.smtp_from_email = 'mailer@msp.test'
        s.site_url = 'https://psa.example.test'
        s.save()

    def setUp(self):
        from customer360.domain_findings import staff_recipients
        cache.clear()
        mail.outbox = []
        self.recipients = len(staff_recipients(self.org.pk))

    def make(self, name=NAME, org=None, **kw):
        return CustomerDomain.objects.create(organization=org or self.org, name=name, **kw)

    def login(self, user):
        self.client.force_login(user)
        s = self.client.session
        s['2fa_prompted'] = True
        s.save()
        return self.client

    def codes(self, domain):
        return set(DomainFinding.objects.filter(domain=domain, status='open').values_list('code', flat=True))

    def obs(self, domain, source):
        return DomainObservation.objects.filter(domain=domain, source=source).order_by('-observed_at', '-id').first()


# -- discovery and findings -------------------------------------------------------------------

class DiscoveryFindingTests(DomainBase):

    def test_healthy_domain_has_no_findings(self):
        d = self.make(dkim_selectors='sel1', nameservers='ns2.dnshost.test\nNS1.dnshost.test.')
        run_discovery(d)
        self.assertEqual(self.codes(d), set())
        dns = self.obs(d, 'dns')
        self.assertEqual(dns.status, 'ok')
        self.assertEqual(dns.parsed['dnssec']['state'], 'signed')
        self.assertEqual(dns.parsed['spf_lookup_count'], 1)
        self.assertEqual(self.obs(d, 'rdap').parsed['registrar'], 'Example Registrar, Inc.')
        self.assertTrue(self.obs(d, 'mta_sts').parsed['valid'])
        self.assertNotIn('notices', self.obs(d, 'rdap').raw)
        d.refresh_from_db()
        self.assertIsNotNone(d.last_discovery_ok_at)

    def test_spf_missing(self):
        z = healthy_zone()
        z[(NAME, 'TXT')] = ['google-site-verification=abc']
        d = self.make()
        run_discovery(d, z)
        self.assertIn('spf_missing', self.codes(d))

    def test_spf_pass_all(self):
        z = healthy_zone()
        z[(NAME, 'TXT')] = ['v=spf1 include:_spf.mail.test +all']
        d = self.make()
        run_discovery(d, z)
        self.assertIn('spf_pass_all', self.codes(d))
        f = DomainFinding.objects.get(domain=d, code='spf_pass_all')
        self.assertEqual(f.severity, 'critical')

    def test_spf_more_than_ten_lookups(self):
        z = healthy_zone()
        includes = ' '.join(f'include:i{n}.mail.test' for n in range(8))
        z[(NAME, 'TXT')] = [f'v=spf1 {includes} -all']
        z[('i0.mail.test', 'TXT')] = ['v=spf1 include:deep.mail.test mx a -all']
        d = self.make()
        run_discovery(d, z)
        self.assertIn('spf_too_many_lookups', self.codes(d))
        self.assertEqual(self.obs(d, 'dns').parsed['spf_lookup_count'], 11)

    def test_multiple_spf_records(self):
        z = healthy_zone()
        z[(NAME, 'TXT')] = ['v=spf1 -all', 'v=spf1 include:_spf.mail.test -all']
        d = self.make()
        run_discovery(d, z)
        self.assertIn('spf_multiple', self.codes(d))

    def test_dmarc_missing_and_none(self):
        z = healthy_zone()
        z[(f'_dmarc.{NAME}', 'TXT')] = 'NXDOMAIN'
        d = self.make()
        run_discovery(d, z)
        self.assertIn('dmarc_missing', self.codes(d))
        z[(f'_dmarc.{NAME}', 'TXT')] = ['v=DMARC1; p=none; rua=mailto:x@acme.test']
        run_discovery(d, z)
        codes = self.codes(d)
        self.assertIn('dmarc_none', codes)
        self.assertNotIn('dmarc_missing', codes)

    def test_mta_sts_record_without_policy(self):
        http = default_http()
        del http[f'https://mta-sts.{NAME}/.well-known/mta-sts.txt']
        d = self.make()
        run_discovery(d, http=http)
        self.assertIn('mta_sts_mismatch', self.codes(d))

    def test_mta_sts_mode_and_mx_mismatch(self):
        d = self.make(mta_sts_mode='testing')
        z = healthy_zone()
        z[(NAME, 'MX')] = ['10 mx1.mail.test.', '20 backup.elsewhere.test.']
        run_discovery(d, z)
        f = DomainFinding.objects.get(domain=d, code='mta_sts_mismatch')
        self.assertIn('documented testing', f.message)
        self.assertIn('backup.elsewhere.test', f.message)

    def test_mta_sts_documented_but_not_published(self):
        d = self.make(mta_sts_mode='enforce')
        z = healthy_zone()
        z[(f'_mta-sts.{NAME}', 'TXT')] = []
        run_discovery(d, z)
        self.assertIn('mta_sts_mismatch', self.codes(d))

    def test_dnssec_broken(self):
        z = healthy_zone()
        z[(NAME, 'DNSKEY')] = 'SERVFAIL'
        d = self.make()
        run_discovery(d, z)
        self.assertEqual(self.obs(d, 'dns').parsed['dnssec']['state'], 'broken')
        self.assertIn('dnssec_broken', self.codes(d))

    def test_unsigned_zone_is_not_broken(self):
        z = healthy_zone()
        z[(NAME, 'DS')] = []
        z[(NAME, 'DNSKEY')] = []
        d = self.make()
        run_discovery(d, z)
        self.assertEqual(self.obs(d, 'dns').parsed['dnssec']['state'], 'unsigned')
        self.assertNotIn('dnssec_broken', self.codes(d))

    def test_nameserver_mismatch_against_documented(self):
        d = self.make(nameservers='ns1.olddns.test\nns2.olddns.test')
        run_discovery(d)
        f = DomainFinding.objects.get(domain=d, code='ns_mismatch')
        self.assertEqual(f.detail['discovered'], ['ns1.dnshost.test', 'ns2.dnshost.test'])

    def test_missing_dkim_selector(self):
        d = self.make(dkim_selectors='sel1, sel2')
        run_discovery(d)
        f = DomainFinding.objects.get(domain=d, code='dkim_missing')
        self.assertEqual(f.detail['selectors'], ['sel2'])

    def test_nxdomain(self):
        z = {(NAME, 'NS'): 'NXDOMAIN', (NAME, 'A'): 'NXDOMAIN', (NAME, 'MX'): 'NXDOMAIN', (NAME, 'TXT'): 'NXDOMAIN'}
        d = self.make()
        run_discovery(d, z)
        self.assertEqual(self.codes(d), {'domain_not_found'})

    def test_fixed_problem_resolves(self):
        z = healthy_zone()
        z[(NAME, 'TXT')] = ['v=spf1 +all']
        d = self.make()
        run_discovery(d, z)
        self.assertIn('spf_pass_all', self.codes(d))
        run_discovery(d)
        self.assertNotIn('spf_pass_all', self.codes(d))
        self.assertEqual(DomainFinding.objects.get(domain=d, code='spf_pass_all').status, 'resolved')

    def test_stale_observations_neither_raise_nor_resolve(self):
        z = healthy_zone()
        z[(NAME, 'TXT')] = ['v=spf1 +all']
        d = self.make()
        run_discovery(d, z)
        DomainObservation.objects.filter(domain=d).update(observed_at=timezone.now() - timedelta(days=3))
        dfind.sync_findings(d)
        self.assertIn('spf_pass_all', self.codes(d))   # not resolved by an absence of data
        DomainFinding.objects.filter(domain=d).delete()
        dfind.sync_findings(d)
        self.assertEqual(self.codes(d), set())          # and nothing raised from stale data

    def test_cert_expiry_and_invalid(self):
        d = self.make()
        run_discovery(d, tls=ok_tls(days=5))
        self.assertIn('cert_expiry', self.codes(d))
        bad = ('ok', {'host': NAME}, {'host': NAME, 'valid': False, 'verify_error': 'hostname mismatch'}, '')
        run_discovery(d, tls=bad)
        self.assertIn('cert_invalid', self.codes(d))

    def test_domain_expiry_from_documented_date(self):
        d = self.make(expires_on=timezone.localdate() + timedelta(days=10))
        dfind.sync_findings(d)
        self.assertEqual(self.codes(d), {'domain_expiry'})

    def test_archived_domain_findings_resolve(self):
        d = self.make(expires_on=timezone.localdate() + timedelta(days=10))
        dfind.sync_findings(d)
        d.is_archived = True
        d.save()
        dfind.sync_findings(d)
        self.assertEqual(self.codes(d), set())

    def test_observations_are_pruned(self):
        d = self.make()
        DomainObservation.objects.bulk_create([
            DomainObservation(domain=d, source='rdap', status='ok', observed_at=timezone.now() - timedelta(hours=i))
            for i in range(dd.KEEP_OBSERVATIONS + 5)])
        run_discovery(d)
        self.assertEqual(DomainObservation.objects.filter(domain=d, source='rdap').count(), dd.KEEP_OBSERVATIONS)


# -- failures ---------------------------------------------------------------------------------

class FailureTests(DomainBase):

    def test_dns_timeouts_are_failed_not_healthy(self):
        z = {k: 'TIMEOUT' for k in healthy_zone()}
        d = self.make()
        run_discovery(d, z)
        dns = self.obs(d, 'dns')
        self.assertEqual(dns.status, 'failed')
        self.assertIn('timeout', dns.error)
        self.assertNotIn('spf', dns.parsed)
        self.assertNotIn('spf_missing', self.codes(d))

    def test_partial_failure_leaves_values_unknown(self):
        z = healthy_zone()
        z[(NAME, 'TXT')] = 'TIMEOUT'
        z[(f'_dmarc.{NAME}', 'TXT')] = 'SERVFAIL'
        d = self.make()
        run_discovery(d, z)
        dns = self.obs(d, 'dns')
        self.assertEqual(dns.status, 'ok')
        self.assertIsNone(dns.parsed['spf'])
        self.assertIsNone(dns.parsed['dmarc'])
        codes = self.codes(d)
        self.assertNotIn('spf_missing', codes)
        self.assertNotIn('dmarc_missing', codes)

    def test_rdap_failures(self):
        d = self.make()
        http = default_http()
        http[f'{RDAP_BASE}domain/{NAME}'] = FetchError('Timed out: read')
        run_discovery(d, http=http)
        rdap = self.obs(d, 'rdap')
        self.assertEqual(rdap.status, 'failed')
        self.assertIn('Timed out', rdap.error)

        cache.clear()
        http[dd.RDAP_BOOTSTRAP_URL] = FetchError('Request failed')
        run_discovery(d, http=http)
        self.assertEqual(self.obs(d, 'rdap').status, 'unavailable')

    def test_rdap_bootstrap_is_cached_and_https_only(self):
        d = self.make()
        fetcher = _Fetcher(default_http())
        with mock.patch.object(dd, '_fetch', fetcher), \
                mock.patch.object(dd, 'tls_handshake', return_value=ok_tls()):
            dd.discover_domain(d, dns_client=FakeDns(healthy_zone()))
            dd.discover_domain(d, dns_client=FakeDns(healthy_zone()))
        self.assertEqual(fetcher.urls.count(dd.RDAP_BOOTSTRAP_URL), 1)
        self.assertFalse([u for u in fetcher.urls if u.startswith('http://')])

    def test_exhausted_budget_never_calls_out(self):
        """Budget 0 with the real HTTPS and TLS code: every source is
        'unavailable' and nothing touches the network."""
        d = self.make()
        with no_network() as guard:
            dd.discover_domain(d, budget_seconds=0, dns_client=FakeDns(healthy_zone()))
        self.assertEqual(guard.attempts, [])
        self.assertEqual(self.obs(d, 'rdap').status, 'unavailable')
        self.assertIn('time budget', self.obs(d, 'rdap').error)
        self.assertEqual(self.obs(d, 'tls').status, 'unavailable')

    def test_offline_check_records_failures(self):
        """Every outbound call refused: nothing is shown as healthy. The
        resolver is a fake that times out (the socket guard does not cover
        UDP sendto, so the real resolver must not run in tests); RDAP, the
        MTA-STS policy and the TLS handshake take their real code paths."""
        d = self.make()
        with no_network() as guard:
            dd.discover_domain(d, budget_seconds=5, dns_client=FakeDns({k: 'TIMEOUT' for k in healthy_zone()}))
        self.assertTrue(guard.attempts)     # they tried, and were refused
        statuses = dict(DomainObservation.objects.filter(domain=d).values_list('source', 'status'))
        self.assertTrue(statuses)
        self.assertNotIn('ok', statuses.values())
        d.refresh_from_db()
        self.assertIsNone(d.last_discovery_ok_at)
        self.assertIsNotNone(d.last_discovery_at)

    def test_internal_name_is_never_discovered(self):
        d = self.make(name='fs.corp.local', internal_name=True)
        with no_network() as guard:
            dd.discover_domain(d)
        self.assertEqual(guard.attempts, [])
        self.assertEqual(self.obs(d, 'dns').status, 'unavailable')

    @skipUnless(HAVE_DNSPYTHON, 'dnspython not installed')
    def test_dns_retry_is_limited(self):
        import dns.exception
        client = dd.DnsClient(dd.Budget(10))
        with mock.patch.object(client.resolver, 'resolve', side_effect=dns.exception.Timeout) as resolve:
            res = client.query(NAME, 'A')
        self.assertEqual(resolve.call_count, 1 + dd.DNS_RETRIES)
        self.assertIsNone(res['records'])
        self.assertEqual(res['error'], 'timeout')
        # Each attempt's lifetime is bounded by the per-lookup timeout.
        for call in resolve.call_args_list:
            self.assertLessEqual(call.kwargs['lifetime'], dd.DNS_LOOKUP_TIMEOUT)


class LibraryMissingTests(DomainBase):

    def test_missing_resolver_library_is_recorded_not_raised(self):
        d = self.make()
        hidden = {m: None for m in ('dns', 'dns.resolver', 'dns.exception', 'dns.flags', 'dns.rdatatype')}
        with mock.patch.dict(sys.modules, hidden):
            fetcher = _Fetcher(default_http())
            with mock.patch.object(dd, '_fetch', fetcher), \
                    mock.patch.object(dd, 'tls_handshake', return_value=ok_tls()), no_network():
                dd.discover_domain(d, budget_seconds=5)
        dns_obs = self.obs(d, 'dns')
        self.assertEqual(dns_obs.status, 'unavailable')
        self.assertEqual(dns_obs.error, dd.RESOLVER_MISSING)
        self.assertEqual(self.obs(d, 'rdap').status, 'ok')     # the other sources still run
        self.assertEqual(self.codes(d), set())

    @skipUnless(not HAVE_DNSPYTHON, 'dnspython is installed in this environment')
    def test_environment_without_dnspython(self):
        with self.assertRaises(dd.LibraryMissing):
            dd.DnsClient(dd.Budget(5))


# -- alerts ------------------------------------------------------------------------------------

class AlertTests(DomainBase):

    def send(self):
        with mock.patch('core.mailer.get_smtp_connection', lambda s: locmem()):
            return dfind.notify_findings(SystemSetting.get_settings())

    def test_finding_alert_sent_once(self):
        z = healthy_zone()
        z[(NAME, 'TXT')] = ['v=spf1 +all']
        d = self.make()
        run_discovery(d, z)
        self.assertEqual(self.send()['notified'], 1)
        self.assertEqual(len(mail.outbox), self.recipients)
        self.assertIn('+all', mail.outbox[0].body)
        self.assertIn(reverse('customer360:domain_detail', args=[d.pk]), mail.outbox[0].body)
        run_discovery(d, z)
        counts = self.send()
        self.assertEqual((counts['notified'], counts['skipped']), (0, 1))
        self.assertEqual(len(mail.outbox), self.recipients)

    def test_changed_problem_alerts_again(self):
        z = healthy_zone()
        z[(NAME, 'TXT')] = ['v=spf1 ' + ' '.join(f'include:i{n}.test' for n in range(11)) + ' -all']
        d = self.make()
        run_discovery(d, z)
        self.send()
        z[(NAME, 'TXT')] = ['v=spf1 ' + ' '.join(f'include:i{n}.test' for n in range(13)) + ' -all']
        run_discovery(d, z)
        self.assertEqual(self.send()['notified'], 1)
        self.assertEqual(len(mail.outbox), 2 * self.recipients)

    def test_no_mail_without_smtp_and_retried_later(self):
        z = healthy_zone()
        z[(NAME, 'TXT')] = []
        d = self.make()
        run_discovery(d, z)
        with mock.patch('core.mailer.get_smtp_connection', lambda s: None):
            dfind.notify_findings(SystemSetting.get_settings())
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(self.send()['notified'], 1)

    def run_expiry(self, kind):
        from monitoring.expiry_notifications import check_domain_expiry, check_ssl_expiry
        fn = check_domain_expiry if kind == 'domain' else check_ssl_expiry
        with mock.patch('monitoring.expiry_notifications.get_smtp_connection', lambda s: locmem()):
            return fn(SystemSetting.get_settings())

    def test_domain_expiry_uses_existing_expiry_path_once(self):
        d = self.make(expires_on=timezone.localdate() + timedelta(days=10), registrar='Example Registrar')
        self.assertEqual(self.run_expiry('domain')['notified'], 1)
        self.assertIn(NAME, mail.outbox[0].body)
        self.assertEqual(self.run_expiry('domain')['notified'], 0)
        # Expiry goes through the existing expiry path and its recipients (customer admins included).
        from core.mailer import notification_recipients
        self.assertEqual(len(mail.outbox), len(notification_recipients(self.org.pk)))
        d.refresh_from_db()
        self.assertTrue(d.expiry_notified_key.endswith(':warning'))
        # Finding e-mails never repeat the expiry.
        dfind.sync_findings(d)
        self.assertEqual(self.send()['due'], 0)

    def test_linked_expiration_is_not_mailed_twice(self):
        from monitoring.models import Expiration
        exp = Expiration.objects.create(organization=self.org, name=NAME, expiration_type='domain',
                                        expires_at=timezone.now() + timedelta(days=10))
        self.make(expires_on=timezone.localdate() + timedelta(days=10), domain_expiration=exp)
        counts = self.run_expiry('domain')
        self.assertEqual((counts['due'], counts['notified']), (1, 1))

    def test_discovered_certificate_expiry_alerts_without_monitor(self):
        from monitoring.models import WebsiteMonitor
        d = self.make()
        run_discovery(d, tls=ok_tls(days=5))
        self.assertEqual(self.run_expiry('ssl')['notified'], 1)
        self.assertIn('TLS certificate (discovered)', mail.outbox[0].body)
        # A linked monitor that reads the certificate takes over the alert.
        m = WebsiteMonitor.objects.create(organization=self.org, name='Acme site', url=f'https://{NAME}/',
                                          ssl_enabled=True, ssl_expires_at=timezone.now() + timedelta(days=5),
                                          last_checked_at=timezone.now())
        d.website_monitors.add(m)
        due = self.run_expiry('ssl')
        self.assertEqual(due['due'], 1)          # the monitor only

    def test_scheduled_command(self):
        z = healthy_zone()
        z[(NAME, 'TXT')] = []
        d = self.make(discovery_enabled=True)
        off = self.make(name='quiet-c360.com')
        fetcher = _Fetcher(default_http())
        with mock.patch.object(dd, '_fetch', fetcher), \
                mock.patch.object(dd, 'tls_handshake', return_value=ok_tls()), \
                mock.patch.object(dd, 'DnsClient', lambda budget: FakeDns(z)), \
                mock.patch('core.mailer.get_smtp_connection', lambda s: locmem()), no_network():
            call_command('customer360_discover_domains', stdout=io.StringIO())
            call_command('customer360_discover_domains', stdout=io.StringIO())
        self.assertEqual(DomainObservation.objects.filter(domain=d, source='dns').count(), 1)  # not re-checked
        self.assertFalse(DomainObservation.objects.filter(domain=off).exists())               # opt-in only
        self.assertEqual(len(mail.outbox), self.recipients)

    def test_scheduler_task_is_registered(self):
        from core.management.commands.run_scheduler import COMMAND_TASKS
        from core.models import ScheduledTask
        self.assertEqual(COMMAND_TASKS['customer360_domain_discovery'][0], 'customer360_discover_domains')
        self.assertIn('customer360_domain_discovery', dict(ScheduledTask.TASK_TYPES))


# -- pages, documented vs discovered, permissions ---------------------------------------------------

class DocumentedDiscoveredTests(DomainBase):

    def test_discovery_never_writes_documented_values(self):
        d = self.make(registrar='Old Registrar', nameservers='ns1.olddns.test', dnssec='disabled',
                      spf_record='v=spf1 -all')
        run_discovery(d)
        d.refresh_from_db()
        self.assertEqual((d.registrar, d.nameservers, d.dnssec, d.spf_record),
                         ('Old Registrar', 'ns1.olddns.test', 'disabled', 'v=spf1 -all'))
        self.assertIsNone(d.expires_on)
        self.assertEqual(self.obs(d, 'rdap').parsed['registrar'], 'Example Registrar, Inc.')

    def test_detail_shows_both_with_timestamp_and_difference(self):
        d = self.make(registrar='Old Registrar')
        run_discovery(d)
        with no_network() as guard:
            r = self.login(self.editor).get(reverse('customer360:domain_detail', args=[d.pk]))
        self.assertEqual(guard.attempts, [])
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('Old Registrar', html)
        self.assertIn('Example Registrar, Inc.', html)
        row = html.split('data-field="registrar"', 1)[1].split('</tr>', 1)[0]
        self.assertIn('data-differs="1"', row)
        self.assertIn(timezone.localtime(self.obs(d, 'rdap').observed_at).strftime('%Y-%m-%d'), row)
        self.assertIn('Accept', row)

    def test_stale_discovered_value_marked_and_not_acceptable(self):
        d = self.make(registrar='Old Registrar')
        run_discovery(d)
        DomainObservation.objects.filter(domain=d).update(observed_at=timezone.now() - timedelta(days=5))
        c = self.login(self.editor)
        html = c.get(reverse('customer360:domain_detail', args=[d.pk])).content.decode()
        row = html.split('data-field="registrar"', 1)[1].split('</tr>', 1)[0]
        self.assertIn('data-stale="1"', row)
        self.assertNotIn('Accept', row)
        c.post(reverse('customer360:domain_accept', args=[d.pk]), {'field': 'registrar'})
        d.refresh_from_db()
        self.assertEqual(d.registrar, 'Old Registrar')

    def test_accept_copies_one_field_with_audit(self):
        d = self.make(registrar='Old Registrar', nameservers='ns1.olddns.test')
        run_discovery(d)
        c = self.login(self.editor)
        r = c.post(reverse('customer360:domain_accept', args=[d.pk]), {'field': 'registrar'})
        self.assertEqual(r.status_code, 302)
        d.refresh_from_db()
        self.assertEqual(d.registrar, 'Example Registrar, Inc.')
        self.assertEqual(d.nameservers, 'ns1.olddns.test')     # only the accepted field
        log = AuditLog.objects.filter(object_type='customer360.CustomerDomain', object_id=d.pk,
                                      description__startswith='Accepted').get()
        self.assertEqual((log.extra_data['old'], log.extra_data['new']), ('Old Registrar', 'Example Registrar, Inc.'))
        self.assertEqual(log.user, self.editor)
        self.assertEqual(log.organization, self.org)
        # Dates and nameservers too; the value comes from the observation, not the request.
        c.post(reverse('customer360:domain_accept', args=[d.pk]), {'field': 'expires_on', 'value': '1999-01-01'})
        c.post(reverse('customer360:domain_accept', args=[d.pk]), {'field': 'nameservers'})
        d.refresh_from_db()
        self.assertEqual(d.expires_on.isoformat(), '2030-06-01')
        self.assertEqual(d.nameserver_list(), ['ns1.dnshost.test', 'ns2.dnshost.test'])
        self.assertNotIn('ns_mismatch', self.codes(d))

    def test_unknown_field_refused(self):
        d = self.make()
        run_discovery(d)
        self.login(self.editor).post(reverse('customer360:domain_accept', args=[d.pk]), {'field': 'organization'})
        d.refresh_from_db()
        self.assertEqual(d.organization, self.org)

    def test_viewer_sees_but_cannot_change(self):
        d = self.make()
        run_discovery(d)
        c = self.login(self.viewer)
        html = c.get(reverse('customer360:domain_detail', args=[d.pk])).content.decode()
        self.assertNotIn(reverse('customer360:domain_accept', args=[d.pk]), html)
        self.assertNotIn(reverse('customer360:domain_check_now', args=[d.pk]), html)
        for name in ('domain_accept', 'domain_check_now', 'domain_archive'):
            self.assertEqual(c.post(reverse(f'customer360:{name}', args=[d.pk]), {'field': 'registrar'}).status_code,
                             403, name)
        self.assertEqual(c.get(reverse('customer360:domain_edit', args=[d.pk])).status_code, 403)
        self.assertEqual(c.get(reverse('customer360:domain_create', args=[self.org.pk])).status_code, 403)

    def test_check_now_is_post_bounded_and_rate_limited(self):
        d = self.make()
        c = self.login(self.editor)
        self.assertEqual(c.get(reverse('customer360:domain_check_now', args=[d.pk])).status_code, 405)
        calls = []

        def fake(domain, **kw):
            calls.append(kw)
            return []
        with mock.patch('customer360.domain_discovery.discover_domain', fake):
            c.post(reverse('customer360:domain_check_now', args=[d.pk]))
            c.post(reverse('customer360:domain_check_now', args=[d.pk]))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]['budget_seconds'], dd.CHECK_NOW_BUDGET)
        self.assertLessEqual(dd.CHECK_NOW_BUDGET, 10)
        self.assertTrue(AuditLog.objects.filter(object_id=d.pk, description__startswith='Public discovery').exists())


class PageTests(DomainBase):

    def test_create_normalises_and_audits(self):
        c = self.login(self.editor)
        r = c.post(reverse('customer360:domain_create', args=[self.org.pk]), {
            'name': 'https://Bücher-C360.com/shop', 'ownership': 'customer', 'dnssec': 'unknown',
            'auto_renew': 'true', 'registrar_portal_url': 'https://registrar.example.com/'})
        self.assertEqual(r.status_code, 302, r.content.decode()[:2000])
        d = CustomerDomain.objects.get(organization=self.org)
        self.assertEqual(d.name, normalize_domain('bücher-c360.com'))
        self.assertTrue(d.name.startswith('xn--'))
        self.assertIs(d.auto_renew, True)
        self.assertEqual(d.created_by, self.editor)
        self.assertTrue(AuditLog.objects.filter(action='create', object_id=d.pk).exists())
        # Duplicates, IPs, internal names and non-web portal links are refused.
        for data in ({'name': 'BÜCHER-c360.com'}, {'name': '192.0.2.7'}, {'name': 'files.corp.local'},
                     {'name': 'ok-c360.com', 'registrar_portal_url': 'ftp://x.example.com/'}):
            with self.subTest(data=data):
                payload = dict({'ownership': 'customer', 'dnssec': 'unknown'}, **data)
                r = c.post(reverse('customer360:domain_create', args=[self.org.pk]), payload)
                self.assertEqual(r.status_code, 200)
        self.assertEqual(CustomerDomain.objects.filter(organization=self.org).count(), 1)
        # An internal name is accepted when ticked as such.
        r = c.post(reverse('customer360:domain_create', args=[self.org.pk]),
                   {'name': 'files.corp.local', 'internal_name': 'on', 'ownership': 'customer', 'dnssec': 'unknown'})
        self.assertEqual(r.status_code, 302)

    def test_edit_archive_and_list_badges(self):
        d = self.make(expires_on=timezone.localdate() + timedelta(days=5))
        self.make(name='later-c360.com', expires_on=timezone.localdate() + timedelta(days=400))
        self.make(name='gone-c360.com', expires_on=timezone.localdate() - timedelta(days=2))
        c = self.login(self.editor)
        html = c.get(reverse('customer360:domain_list', args=[self.org.pk])).content.decode()
        for name, state in ((NAME, 'soon'), ('later-c360.com', 'ok'), ('gone-c360.com', 'expired')):
            row = html.split(f'data-domain="{name}"', 1)[1].split('</tr>', 1)[0]
            self.assertIn(f'data-expiry="{state}"', row, name)
        r = c.post(reverse('customer360:domain_edit', args=[d.pk]), {
            'name': NAME, 'ownership': 'msp', 'dnssec': 'enabled', 'registrar': 'New Reg',
            'expires_on': d.expires_on.isoformat()})
        self.assertEqual(r.status_code, 302)
        d.refresh_from_db()
        self.assertEqual((d.ownership, d.registrar), ('msp', 'New Reg'))
        log = AuditLog.objects.get(object_type='customer360.CustomerDomain', object_id=d.pk,
                                   description=f'Domain {NAME} updated')
        self.assertIn('registrar', log.extra_data['changed_fields'])
        c.post(reverse('customer360:domain_archive', args=[d.pk]), {'archive': '1'})
        d.refresh_from_db()
        self.assertTrue(d.is_archived)
        html = c.get(reverse('customer360:domain_list', args=[self.org.pk])).content.decode()
        self.assertNotIn(f'data-domain="{NAME}"', html)

    def test_credential_is_a_scoped_vault_reference(self):
        from vault.models import Password
        mine = Password.objects.create(organization=self.org, title='Registrar login', username='a',
                                       encrypted_password='x')
        theirs = Password.objects.create(organization=self.other, title='Bravo registrar', username='b',
                                         encrypted_password='x')
        c = self.login(self.su)
        base = {'name': NAME, 'ownership': 'customer', 'dnssec': 'unknown'}
        r = c.post(reverse('customer360:domain_create', args=[self.org.pk]), dict(base, credential=theirs.pk))
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('Bravo registrar', r.content.decode())
        r = c.post(reverse('customer360:domain_create', args=[self.org.pk]), dict(base, credential=mine.pk))
        self.assertEqual(r.status_code, 302)
        d = CustomerDomain.objects.get(name=NAME)
        html = c.get(reverse('customer360:domain_detail', args=[d.pk])).content.decode()
        self.assertIn(reverse('vault:password_detail', args=[mine.pk]), html)


class LinkMonitorTests(DomainBase):

    def setUp(self):
        super().setUp()
        from monitoring.models import Expiration, WebsiteMonitor
        self.d = self.make()
        self.mon = WebsiteMonitor.objects.create(
            organization=self.org, name='Acme www', url=f'https://www.{NAME}/', ssl_enabled=True,
            ssl_expires_at=timezone.now() + timedelta(days=20), ssl_issuer='Example CA',
            last_checked_at=timezone.now())
        self.unrelated = WebsiteMonitor.objects.create(organization=self.org, name='Other', url='https://other.test/')
        self.foreign = WebsiteMonitor.objects.create(organization=self.other, name='Bravo copy',
                                                     url=f'https://www.{NAME}/')
        self.exp = Expiration.objects.create(organization=self.org, name=NAME, expiration_type='domain',
                                             expires_at=timezone.now() + timedelta(days=200))
        self.cert = Expiration.objects.create(organization=self.org, name='Acme cert', expiration_type='ssl_cert',
                                              related_url=f'https://{NAME}/', expires_at=timezone.now() + timedelta(days=50))

    def test_preview_then_link(self):
        c = self.login(self.editor)
        url = reverse('customer360:domain_link_monitors', args=[self.org.pk])
        r = c.get(url)
        offered = {cand['value'] for cand in r.context['candidates']}
        self.assertEqual(offered, {f'{self.d.pk}:monitor:{self.mon.pk}',
                                   f'{self.d.pk}:domain_expiration:{self.exp.pk}',
                                   f'{self.d.pk}:certificate_expiration:{self.cert.pk}'})
        self.assertIn('Acme www', r.content.decode())
        self.assertNotIn('Bravo copy', r.content.decode())
        # Nothing linked by the preview.
        self.assertFalse(self.d.website_monitors.exists())
        values = [f'{self.d.pk}:monitor:{self.mon.pk}', f'{self.d.pk}:domain_expiration:{self.exp.pk}',
                  f'{self.d.pk}:certificate_expiration:{self.cert.pk}',
                  f'{self.d.pk}:monitor:{self.foreign.pk}']   # forged: another customer's monitor
        c.post(url, {'link': values})
        self.d.refresh_from_db()
        self.assertEqual(list(self.d.website_monitors.all()), [self.mon])
        self.assertEqual((self.d.domain_expiration, self.d.certificate_expiration), (self.exp, self.cert))
        self.assertEqual(AuditLog.objects.filter(object_id=self.d.pk, description__startswith='Linked').count(), 3)
        # Nothing copied; the detail page reads the linked records.
        self.assertEqual(self.d.registrar, '')
        html = c.get(reverse('customer360:domain_detail', args=[self.d.pk])).content.decode()
        self.assertIn('Example CA', html)
        self.assertIn('Read by the linked website monitor', html)
        self.assertIn('From the linked expiration record', html)
        # Linked records are no longer offered.
        self.assertEqual(c.get(url).context['candidates'], [])

    def test_discovery_reuses_monitor_certificate(self):
        self.d.website_monitors.add(self.mon)
        run_discovery(self.d)
        self.assertFalse(DomainObservation.objects.filter(domain=self.d, source='tls').exists())
        obs = self.obs(self.d, 'monitor')
        self.assertEqual(obs.parsed['issuer'], 'Example CA')
        self.assertEqual(obs.observed_at, self.mon.last_checked_at)


class AccessTests(DomainBase):

    def urls(self, d, org):
        return {
            'get': [reverse('customer360:domain_list', args=[org.pk]),
                    reverse('customer360:domain_create', args=[org.pk]),
                    reverse('customer360:domain_link_monitors', args=[org.pk]),
                    reverse('customer360:domain_detail', args=[d.pk]),
                    reverse('customer360:domain_edit', args=[d.pk])],
            'post': [reverse('customer360:domain_check_now', args=[d.pk]),
                     reverse('customer360:domain_accept', args=[d.pk]),
                     reverse('customer360:domain_archive', args=[d.pk])],
        }

    def test_customer_user_gets_404(self):
        d = self.make()
        c = self.login(self.customer)
        for kind, urls in self.urls(d, self.org).items():
            for url in urls:
                with self.subTest(url=url):
                    r = getattr(c, kind)(url, {'field': 'registrar'})
                    self.assertEqual(r.status_code, 404)

    def test_other_customer_gets_404_and_no_lookup(self):
        d = self.make()
        c = self.login(self.scoped)     # an administrator whose reach is Bravo only
        with mock.patch('customer360.domain_discovery.discover_domain') as discover:
            for kind, urls in self.urls(d, self.org).items():
                for url in urls:
                    with self.subTest(url=url):
                        self.assertEqual(getattr(c, kind)(url, {'field': 'registrar'}).status_code, 404)
        discover.assert_not_called()
        self.assertEqual(c.get(reverse('customer360:domain_list', args=[self.other.pk])).status_code, 200)
        # A Bravo domain id is reachable; Acme's is not, even with Bravo's org id in the URL.
        b = self.make(org=self.other)
        self.assertEqual(c.get(reverse('customer360:domain_detail', args=[b.pk])).status_code, 200)

    def test_anonymous_redirected(self):
        d = self.make()
        r = self.client.get(reverse('customer360:domain_detail', args=[d.pk]))
        self.assertEqual(r.status_code, 302)

    def test_section_context(self):
        from customer360.domains_section import section_context
        self.make(expires_on=timezone.localdate() + timedelta(days=3))
        self.make(name='fine-c360.com')
        rf = RequestFactory()
        req = rf.get('/')
        req.user = self.editor
        req.is_staff_user = True
        with no_network() as guard:
            ctx = section_context(req, self.org)['c360_domains']
        self.assertEqual(guard.attempts, [])
        self.assertTrue(ctx['visible'])
        self.assertEqual((ctx['count'], ctx['expiring']), (2, 1))
        self.assertEqual(ctx['rows'][0]['domain'].name, NAME)
        from django.template.loader import render_to_string
        html = render_to_string('customer360/_section_domains.html', {'c360_domains': ctx})
        self.assertIn(NAME, html)
        self.assertEqual(check_html(html), [])
        req.user = self.customer
        req.is_staff_user = False
        self.assertEqual(section_context(req, self.org), {'c360_domains': {'visible': False}})
        self.assertEqual(render_to_string('customer360/_section_domains.html',
                                          {'c360_domains': {'visible': False}}).strip(), '')


class A11yAndStandaloneTests(DomainBase):
    """Every page renders with no network at all and has no unlabelled
    control or unnamed link / button (core/a11y_lint.py)."""

    def test_pages(self):
        from monitoring.models import WebsiteMonitor
        d = self.make(registrar='Old Registrar', dkim_selectors='sel1 sel2', nameservers='ns9.other.test')
        WebsiteMonitor.objects.create(organization=self.org, name='Acme www', url=f'https://www.{NAME}/')
        z = healthy_zone()
        z[(NAME, 'TXT')] = ['v=spf1 +all']
        run_discovery(d, z)
        archived = self.make(name='old-c360.com', is_archived=True)
        pages = [
            reverse('customer360:domain_list', args=[self.org.pk]),
            reverse('customer360:domain_list', args=[self.org.pk]) + '?archived=1',
            reverse('customer360:domain_create', args=[self.org.pk]),
            reverse('customer360:domain_link_monitors', args=[self.org.pk]),
            reverse('customer360:domain_detail', args=[d.pk]),
            reverse('customer360:domain_detail', args=[archived.pk]),
            reverse('customer360:domain_edit', args=[d.pk]),
        ]
        problems = {}
        for user in (self.su, self.editor, self.viewer):
            c = self.login(user)
            for path in pages:
                if user is self.viewer and ('/new/' in path or '/edit/' in path or 'link-monitors' in path):
                    continue
                with no_network() as guard:
                    r = c.get(path)
                self.assertEqual(r.status_code, 200, (user.username, path))
                self.assertEqual(guard.attempts, [], path)
                found = check_html(r.content.decode())
                if found:
                    problems[f'{user.username} {path}'] = summarize(found)
        self.assertEqual(problems, {})


class FindingRecipientTests(DomainBase):
    """DNS findings are mailed to MSP staff only, never to the customer's own administrators."""

    def test_customer_admin_is_not_mailed(self):
        from core.mailer import notification_recipients
        from customer360.domain_findings import staff_recipients
        self.assertTrue(self.customer.email)
        self.assertIn(self.customer.email, notification_recipients(self.org.pk),
                      'the general expiry list still includes the customer admin')
        self.assertNotIn(self.customer.email, staff_recipients(self.org.pk))
        self.assertTrue(staff_recipients(self.org.pk), 'MSP staff (superusers) are still mailed')
