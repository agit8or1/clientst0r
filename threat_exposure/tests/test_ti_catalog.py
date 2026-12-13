"""119.3 Normalized technology catalog and version comparison: exhaustive
version tables per scheme, range expressions (118.25 parity), backports,
normalization, CPE / package URL identifiers, the resolver (deterministic
aliases, manufacturer limits, ambiguity, fuzzy suggestions that never
confirm, batch reads), the review queue, audited edits, lifecycle and
supersedence, the curated seed, and the admin pages (switch off, permission
denied, no customer data, no outbound call)."""
from datetime import date
from unittest import mock

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import Client, SimpleTestCase, override_settings
from django.test.utils import CaptureQueriesContext

from audit.models import AuditLog
from psa.tests._base import TEST_MIDDLEWARE
from threat_exposure import intel
from threat_exposure.catalog import edits, lifecycle, normalize as N, resolver, review, seed, versions as V
from threat_exposure.models import (Manufacturer, ManufacturerAlias, PatchSupersedence, Product, ProductAlias,
                                    ProductEdition, ProductIdentifier, UnmatchedProduct)
from threat_exposure.models.catalog import VENDOR_VERSION_SCHEMES
from threat_exposure.tests.test_foundation import _Base, make_tech, set_system
from threat_exposure.tests.test_ti_foundation import settings_on

A, NA, UN = V.AFFECTED, V.NOT_AFFECTED, V.UNKNOWN


# --- pure version comparison ------------------------------------------------------------------------------------

class CompareTableTests(SimpleTestCase):
    TABLE = [
        # (scheme, vendor scheme, a, b, expected)
        ('generic', '', '1.0', '1.0.0', 0),
        ('generic', '', '2.0rc1', '2.0', -1),
        ('generic', '', '1.10', '1.9', 1),
        ('generic', '', '2.17.1', '2.17.0', 1),
        ('generic', '', 'v3', '3.0', -1),      # 118.25: 'v' is a word token
        ('dotted', '', '1.2.10', '1.2.9', 1),
        ('dotted', '', '1.2', '1.2.0.0', 0),
        ('dotted', '', '24.001.20604', '24.001.20605', -1),
        ('dotted', '', '1.2.3.4.5.6', '1.2.3.4.5.7', -1),
        ('dotted', '', '1.2a', '1.2', None),
        ('semver', '', '1.0.0-rc.1', '1.0.0', -1),
        ('semver', '', '1.0.0-alpha', '1.0.0-alpha.1', -1),
        ('semver', '', '1.0.0-alpha.1', '1.0.0-alpha.beta', -1),
        ('semver', '', '1.0.0-beta.2', '1.0.0-beta.11', -1),
        ('semver', '', '1.0.0+build.5', '1.0.0+build.9', 0),
        ('semver', '', 'v2.1', '2.1.0', 0),
        ('semver', '', '1.0.0-', '1.0.0', None),
        ('pep440', '', '1.0rc1', '1.0', -1),
        ('pep440', '', '1.0.post1', '1.0', 1),
        ('pep440', '', '2!1.0', '3.0', 1),
        ('pep440', '', 'not a version', '1.0', None),
        ('rpm', '', '1.0~rc1', '1.0', -1),
        ('rpm', '', '2:1.0', '1:9.9', 1),
        ('rpm', '', '1.2.3-4.el7', '1.2.3', 0),
        ('rpm', '', '1.2.3-4.el7', '1.2.3-10.el7', -1),
        ('rpm', '', '1.10', '1.9', 1),
        ('rpm', '', '1.0a', '1.0', 1),
        ('rpm', '', '1.1.1w', '1.1.1v', 1),
        ('rpm', '', '9.6p1', '9.6', 1),
        ('rpm', '', '1.0^git1', '1.0', 1),
        ('rpm', '', '1.0^git1', '1.0.1', -1),
        ('rpm', '', '1.0.010', '1.0.9', 1),
        ('debian', '', '1.0~rc1-1', '1.0-1', -1),
        ('debian', '', '1:1.0', '2.0', 1),
        ('debian', '', '1.2.3-1ubuntu1', '1.2.3', 1),
        ('debian', '', '1.2.3-1ubuntu1', '1.2.3-1ubuntu2', -1),
        ('debian', '', '2.4.52-1ubuntu4.6', '2.4.52-1ubuntu4.10', -1),
        ('debian', '', 'abc', '1.0', None),
        ('windows_build', '', '10.0.19045.4529', '10.0.19045.4530', -1),
        ('windows_build', '', '10.0.22631.1', '10.0.19045.9999', 1),
        ('windows_build', '', '10.0.19045', '10.0.19045.1', None),
        ('windows_build', '', '10.0', '10.0.19045.1', -1),
        ('windows_build', '', 'Windows 10', '10.0', None),
        ('vendor', 'fortios', '7.2.5 build 1517', '7.2.6', -1),
        ('vendor', 'fortios', 'v7.2.5,build1517 (GA)', '7.2.5 build 1518', -1),
        ('vendor', 'fortios', '7.2.5', '7.2.5 build 1517', 0),
        ('vendor', 'cisco_ios', '15.2(4)M7', '15.2(4)M8', -1),
        ('vendor', 'cisco_ios', '15.2(4)M7', '15.2(4)T1', None),
        ('vendor', 'cisco_ios', '15.2(4)M7', '15.1(1)T', 1),
        ('vendor', 'cisco_ios', '17.9.4a', '17.9.4', 1),
        ('vendor', 'junos', '21.4R3-S5', '21.4R3-S4', 1),
        ('vendor', 'junos', '21.4R3', '21.4R3-S1', -1),
        ('vendor', 'junos', '21.4R3', '21.4X3', None),
        ('vendor', 'panos', '10.2.4-h4', '10.2.4', 1),
        ('vendor', 'panos', '10.2.4-h4', '10.2.5', -1),
        ('vendor', 'nonexistent', '1.2', '1.10', -1),   # unknown vendor scheme falls back to generic
    ]

    def test_table(self):
        for scheme, vs, a, b, want in self.TABLE:
            with self.subTest(scheme=scheme, vendor=vs, a=a, b=b):
                self.assertEqual(V.compare(a, b, scheme, vs), want)
                if want is not None:
                    self.assertEqual(V.compare(b, a, scheme, vs), -want)

    def test_unreadable_and_oversized(self):
        for scheme in V.SCHEMES:
            with self.subTest(scheme=scheme):
                self.assertIsNone(V.parse('', scheme))
                self.assertIsNone(V.parse(None, scheme))
                self.assertIsNone(V.parse('1' * 200, scheme))

    def test_vendor_schemes_match_the_model_choices(self):
        self.assertEqual(tuple(V.VENDOR_SCHEMES), tuple(VENDOR_VERSION_SCHEMES))


class RangeTableTests(SimpleTestCase):
    TABLE = [
        # (version, ranges, kwargs, expected state)
        ('1.3', '>=1.2,<1.5', {}, A),
        ('1.5', '>=1.2,<1.5', {}, NA),
        ('1.1', '>=1.2, <1.5', {}, NA),
        ('1.9', '<1.0; =1.9', {}, A),
        ('1.9', '<1.0 || =1.9', {}, A),
        ('3', '<1.0; =1.9', {}, NA),
        ('2.4.9', '2.4', {}, A),
        ('2.5', '2.4', {}, NA),
        ('2.4.9', '2.4.*', {}, A),
        ('2.4.9', '2.4.x', {}, A),
        ('1.3', '1.2 - 1.5', {}, A),
        ('1.6', '1.2 - 1.5', {}, NA),
        ('1.5', '1.2 - 1.5', {}, A),
        ('1.3', '!=1.3', {}, NA),
        ('1.3', ['<1.0', '>=1.2,<1.4'], {}, A),
        ('anything', '*', {}, A),
        ('', '*', {}, A),
        ('', '<2', {}, UN),
        ('???', '<2', {'scheme': 'dotted'}, UN),
        ('1.0', '<2 junk ~~', {'scheme': 'dotted'}, UN),
        ('1.0', '>=', {}, UN),
        ('1.0', '<2.*', {}, UN),
        ('1.0', '', {}, UN),
        ('1.0', '', {'fixed': '1.2'}, A),
        ('1.2', '', {'fixed': '1.2'}, NA),
        ('1.0', '', {'fixed': 'x.y', 'scheme': 'dotted'}, UN),
        ('1.0', None, {}, UN),
        ('1.0', 42, {}, UN),
        # structured (AdvisoryAffected JSON / OSV)
        ('1.4', {'introduced': '1.0', 'fixed': '1.5'}, {}, A),
        ('1.5', {'introduced': '1.0', 'fixed': '1.5'}, {}, NA),
        ('0.9', {'introduced': '1.0', 'fixed': '1.5'}, {}, NA),
        ('1.5', {'introduced': '1.0', 'last_affected': '1.5'}, {}, A),
        ('1.5', {'introduced': '0', 'limit': '1.5'}, {}, NA),
        ('1.2.3', {'version': '1.2.3'}, {}, A),
        ('1.4', [{'events': [{'introduced': '0'}, {'fixed': '1.2'}, {'introduced': '1.3'}, {'fixed': '1.5'}]}], {}, A),
        ('1.25', [{'events': [{'introduced': '0'}, {'fixed': '1.2'}, {'introduced': '1.3'}, {'fixed': '1.5'}]}], {},
         NA),
        ('9.9', [{'events': [{'introduced': '0'}]}], {}, A),
        ('1.0', {'introduced': '1.0', 'bogus': '2'}, {}, UN),
        ('1.0.0-rc.1', {'introduced': '0', 'fixed': '1.0.0', 'scheme': 'semver'}, {}, A),
        ('7.2.4', {'fixed': '7.2.5', 'scheme': 'fortios'}, {}, A),
        ('1.0', {'fixed': '2', 'scheme': 'nope'}, {}, UN),
        # schemes
        ('10.0.19045.4529', '<10.0.19045.4651', {'scheme': 'windows_build'}, A),
        ('10.0.19045', '<10.0.19045.4651', {'scheme': 'windows_build'}, UN),
        ('10.0.19045.4529', '10.0.19045', {'scheme': 'windows_build'}, A),
        ('2.4.6-97.el7', '<2.4.7', {'scheme': 'rpm'}, A),
        ('15.2(4)M7', '<15.2(4)M9', {'scheme': 'vendor', 'vendor_scheme': 'cisco_ios'}, A),
        ('15.2(4)T1', '<15.2(4)M9', {'scheme': 'vendor', 'vendor_scheme': 'cisco_ios'}, UN),
        ('7.2.5 build 1517', '>=7.2.0, <7.2.6', {'scheme': 'vendor', 'vendor_scheme': 'fortios'}, A),
        ('7.2', '7.2', {'scheme': 'vendor', 'vendor_scheme': 'fortios'}, A),
        ('7.2.5', '7.2', {'scheme': 'vendor', 'vendor_scheme': 'fortios'}, A),
        ('10.2.4-h4', '<10.2.4-h5', {'scheme': 'vendor', 'vendor_scheme': 'panos'}, A),
        ('10.2.4-h4', '10.2', {'scheme': 'vendor', 'vendor_scheme': 'panos'}, A),
        ('1.2rc1', '<1.2', {'scheme': 'pep440'}, A),
        ('1.2.3-1ubuntu1', '<1.2.3', {'scheme': 'debian'}, NA),
        ('1.2.4', '1.2', {'scheme': 'debian'}, A),
        ('1.3.0', '1.2', {'scheme': 'rpm'}, NA),
    ]

    def test_table(self):
        for version, ranges, kw, want in self.TABLE:
            with self.subTest(version=version, ranges=ranges, kw=kw):
                verdict = V.evaluate(version, ranges, **kw)
                self.assertEqual(verdict.state, want, verdict.reason)
                self.assertTrue(verdict.reason)

    def test_unreadable_is_never_not_affected(self):
        for version in ('', 'n/a', 'unknown', '???', None):
            for scheme in V.SCHEMES:
                with self.subTest(version=version, scheme=scheme):
                    self.assertNotEqual(V.evaluate(version, '<9999', scheme=scheme).state, NA)

    def test_validate_ranges(self):
        V.validate_ranges('>=1.2,<1.5; =2.0')
        V.validate_ranges('*')
        V.validate_ranges('')
        V.validate_ranges([{'introduced': '1.0', 'fixed': '1.5'}])
        for bad in ('>=', '<', '<1.*', [{'fixed': '1', 'x': 2}], [{'events': [{'bogus': '1'}]}], [object()]):
            with self.subTest(bad=bad):
                with self.assertRaises(V.RangeError):
                    V.validate_ranges(bad)
        with self.assertRaises(V.RangeError):
            V.validate_ranges('<abc', scheme='dotted')

    def test_is_affected_shape(self):
        self.assertIs(V.is_affected('1.0', '<2'), True)
        self.assertIs(V.is_affected('3.0', '<2'), False)
        self.assertIsNone(V.is_affected('', '<2'))


class IntelParityTests(SimpleTestCase):
    """The generic scheme accepts every range 118.25 accepts and agrees with
    intel.version_affected on readable input."""
    CASES = [
        ('1.0', '<2', ''), ('2.0', '<2', ''), ('2.16.0', '>=2.0, <2.17.1', ''), ('2.17.1', '>=2.0, <2.17.1', ''),
        ('1.9', '>=2.0, <2.17.1; =1.9', ''), ('1.9.1', '=1.9', ''), ('1.9.1', '1.9', ''), ('1.8', '1.9', ''),
        ('2.0rc1', '<2.0', ''), ('2.0', '==2.0.0', ''), ('3', '!=3.0', ''), ('5', '*', ''), ('', '*', ''),
        ('', '<2', ''), ('1.0', '', '1.5'), ('1.5', '', '1.5'), ('1.0', '', ''), ('1.2.3', '>1.2', ''),
        ('1.2', '>=1.2', ''), ('1.2', '<=1.1.9', ''), ('2.4.6', '2.4 || 3.0', ''), ('abc', '<2', ''),
    ]

    def test_parity(self):
        for version, ranges, fixed in self.CASES:
            with self.subTest(version=version, ranges=ranges, fixed=fixed):
                self.assertEqual(V.is_affected(version, ranges, fixed=fixed),
                                 intel.version_affected(version, ranges, fixed))


class BackportTests(SimpleTestCase):
    def test_fixed_build_overrides_the_range(self):
        v = V.evaluate('2.4.6-97.el7', '<2.4.7', scheme='rpm', fixed_builds=['2.4.6-90.el7'])
        self.assertEqual(v.state, NA)
        self.assertIn('backported', v.reason)
        self.assertEqual(V.evaluate('2.4.6-80.el7', '<2.4.7', scheme='rpm', fixed_builds=['2.4.6-90.el7']).state, A)
        # A fixed build of another stream does not apply.
        self.assertEqual(V.evaluate('2.4.5-99.el7', '<2.4.7', scheme='rpm', fixed_builds=['2.4.6-90.el7']).state, A)

    def test_fixed_build_in_an_older_train(self):
        self.assertEqual(V.evaluate('7.0.14', '<7.2.5', scheme='dotted', fixed_builds=['7.0.13']).state, NA)
        self.assertEqual(V.evaluate('7.0.12', '<7.2.5', scheme='dotted', fixed_builds=['7.0.13']).state, A)
        self.assertEqual(V.evaluate('7.0.13', '*', scheme='dotted', fixed_builds=['7.0.13']).state, NA)
        self.assertEqual(V.evaluate('6.4.1', '<7.2.5', scheme='dotted', fixed_builds=['7.0.13', 'junk!']).state, A)

    def test_backporting_vendor_without_fixed_builds_is_unknown(self):
        v = V.evaluate('1.1.1k', '<1.1.1w', scheme='rpm', backports=True)
        self.assertEqual(v.state, UN)
        self.assertIn('backports', v.reason)
        self.assertEqual(V.evaluate('1.1.1w', '<1.1.1w', scheme='rpm', backports=True).state, NA)
        self.assertEqual(V.evaluate('1.1.1k-12.el8', '<1.1.1w', scheme='rpm', backports=True,
                                    fixed_builds=['1.1.1k-9.el8']).state, NA)


# --- normalization ----------------------------------------------------------------------------------------------

class NormalizeTests(SimpleTestCase):
    def test_norm_and_keys(self):
        self.assertEqual(N.norm('Microsoft® Windows Server™ 2016 (R)'), 'microsoft windows server 2016')
        self.assertEqual(N.exact_key('  Google   Chrome '), 'google chrome')
        self.assertEqual(N.manufacturer_key('Microsoft Corporation'), 'microsoft')
        self.assertEqual(N.manufacturer_key('Cisco Systems, Inc.'), 'cisco systems')
        self.assertEqual(N.manufacturer_key('The Apache Software Foundation'), 'apache software foundation')
        self.assertEqual(N.manufacturer_key('Inc'), 'inc')

    def test_extract_version(self):
        self.assertEqual(N.extract_version('Microsoft Windows NT 10.0.14393'), ('Microsoft Windows NT', '10.0.14393'))
        self.assertEqual(N.extract_version('7-Zip 23.01 (x64)')[1], '23.01')
        self.assertEqual(N.extract_version('Visual C++ 2015-2022 Redistributable (x64) - 14.38.33135')[1],
                         '14.38.33135')
        self.assertEqual(N.extract_version('Windows Server 2016'), ('Windows Server 2016', ''))

    def test_candidates_order(self):
        c = N.candidates('Microsoft Windows Server 2016 Standard (x64)', [('microsoft',)])
        self.assertEqual(c[0], 'microsoft windows server 2016 standard')
        self.assertIn('windows server 2016', c)
        self.assertLess(c.index('windows server 2016 standard'), c.index('windows server 2016'))
        c = N.candidates('Mozilla Firefox ESR', [('mozilla',)])
        self.assertLess(c.index('firefox esr'), c.index('mozilla firefox'))

    def test_identifiers(self):
        self.assertEqual(N.canonical_identifier('cpe23', 'cpe:2.3:o:Microsoft:windows_server_2016:-:*:*:*:*:*:*:*'),
                         ('cpe:2.3:o:microsoft:windows_server_2016', ''))
        self.assertEqual(N.canonical_identifier('cpe23', 'cpe:2.3:a:apache:log4j:2.14.1:*:*:*:*:*:*:*'),
                         ('cpe:2.3:a:apache:log4j', '2.14.1'))
        self.assertEqual(N.canonical_identifier('cpe23', 'cpe:/a:apache:http_server:2.4.57'),
                         ('cpe:2.3:a:apache:http_server', '2.4.57'))
        self.assertEqual(N.canonical_identifier('cpe23', 'cpe:2.3:a:*:*'), ('', ''))
        self.assertEqual(N.canonical_identifier('cpe23', 'not a cpe'), ('', ''))
        self.assertEqual(N.canonical_identifier(
            'purl', 'pkg:maven/org.apache.logging.log4j/log4j-core@2.14.1?type=jar#sub'),
            ('pkg:maven/org.apache.logging.log4j/log4j-core', '2.14.1'))
        self.assertEqual(N.canonical_identifier('purl', 'pkg:PyPI/Django@4.2'), ('pkg:pypi/django', '4.2'))
        self.assertEqual(N.canonical_identifier('purl', 'pkg:npm'), ('', ''))
        self.assertEqual(N.normalize_update_id('kb 5034441'), 'KB5034441')
        self.assertEqual(N.normalize_update_id('5034441'), 'KB5034441')
        self.assertEqual(N.normalize_update_id('RHSA-2024:1234'), 'RHSA-2024:1234')


# --- resolver and catalog (database) ----------------------------------------------------------------------------

def product(name):
    return Product.objects.get(normalized_name=N.norm(name))


class ResolverTests(_Base):
    def test_spec_example_strings_map_to_one_product_with_edition_and_build(self):
        ws16 = product('Windows Server 2016')
        cases = [('', 'Windows Server 2016', '', None, ''),
                 ('', 'Microsoft Windows Server 2016 Standard', '', 'Standard', ''),
                 ('', 'Windows Server 2016 Datacenter', '', 'Datacenter', ''),
                 ('', 'Microsoft Windows NT 10.0.14393', '', None, '10.0.14393'),
                 ('Microsoft Corporation', 'Windows Server 2016 Datacenter', '10.0.14393.6709', 'Datacenter',
                  '10.0.14393.6709')]
        for vendor, text, version, edition, want_version in cases:
            with self.subTest(text=text):
                m = resolver.resolve(vendor, text, version)
                self.assertTrue(m.deterministic, m)
                self.assertEqual(m.product, ws16)
                self.assertEqual(getattr(m.edition, 'name', None), edition)
                self.assertEqual(m.version, want_version)
                self.assertEqual(m.advisory_basis, 'exact')
                if want_version:
                    self.assertEqual(m.version_parsed.scheme, 'windows_build')

    def test_identifiers_resolve(self):
        m = resolver.resolve('', 'cpe:2.3:a:apache:log4j:2.14.1:*:*:*:*:*:*:*')
        self.assertEqual((m.product, m.basis, m.confidence, m.version), (product('Apache Log4j'), 'identifier', 100,
                                                                        '2.14.1'))
        m = resolver.resolve('', 'pkg:maven/org.apache.logging.log4j/log4j-core@2.17.0')
        self.assertEqual((m.product, m.version), (product('Apache Log4j'), '2.17.0'))
        self.assertFalse(resolver.resolve('', 'cpe:2.3:a:nobody:nothing:1.0').deterministic)

    def test_rmm_style_strings(self):
        for vendor, text, name in [('Google LLC', 'Google Chrome', 'Google Chrome'),
                                   ('Google LLC', 'Chrome', 'Google Chrome'),
                                   ('Mozilla', 'Mozilla Firefox (x64 en-US)', 'Mozilla Firefox'),
                                   ('Mozilla', 'Mozilla Firefox ESR', 'Mozilla Firefox ESR'),
                                   ('Igor Pavlov', '7-Zip 23.01 (x64)', '7-Zip'),
                                   ('', 'Veeam Backup & Replication', 'Veeam Backup & Replication'),
                                   ('Fortinet', 'FortiGate', 'FortiOS')]:
            with self.subTest(text=text):
                m = resolver.resolve(vendor, text, '')
                self.assertTrue(m.deterministic, m)
                self.assertEqual(m.product, product(name))
        self.assertEqual(resolver.resolve('Igor Pavlov', '7-Zip 23.01 (x64)').version, '23.01')

    def test_vendor_mismatch_and_one_word_aliases(self):
        # "IOS" is limited to Cisco: Apple's iOS never maps to Cisco IOS.
        self.assertFalse(resolver.resolve('Apple', 'iOS', '17.2').deterministic)
        self.assertFalse(resolver.resolve('', 'iOS', '17.2').deterministic)
        m = resolver.resolve('Cisco Systems, Inc.', 'IOS', '15.2(4)M7')
        self.assertEqual(m.product, product('Cisco IOS'))
        self.assertEqual(m.version_parsed.scheme, 'cisco_ios')
        # A product of another recognized manufacturer never matches.
        self.assertIsNone(resolver.resolve('Mozilla', 'Google Chrome').product)

    def test_unknown_vendor_lowers_confidence_but_name_alone_needs_no_vendor(self):
        m = resolver.resolve('Some Reseller GmbH', 'Windows 2019 Server')
        self.assertTrue(m.deterministic)
        self.assertLess(m.confidence, resolver.CONFIDENCE['alias_normalized'])
        self.assertIn('not in the catalog', m.reason)

    def test_unreadable_version_is_kept_unparsed(self):
        m = resolver.resolve('Fortinet', 'FortiOS', 'garbage version')
        self.assertTrue(m.deterministic)
        self.assertIsNone(m.version_parsed)
        self.assertEqual(m.version, 'garbage version')
        m = resolver.resolve('Fortinet', 'FortiOS', 'v7.2.5,build1517 (GA)')
        self.assertEqual(m.version_parsed.key, ((7, 2, 5), 1517))

    def test_fuzzy_is_a_suggestion_only(self):
        m = resolver.resolve('', 'Chrome Browser Enterprise Edition Thing')
        self.assertIsNone(m.product)
        self.assertFalse(m.deterministic)
        self.assertTrue(m.needs_review)
        if m.suggested_product is not None:
            self.assertEqual(m.basis, 'fuzzy')
            self.assertEqual(m.advisory_basis, 'fuzzy')
            self.assertLessEqual(m.confidence, resolver.CONFIDENCE['fuzzy'])
        m = resolver.resolve('', 'Totally Unknown Widget')
        self.assertEqual((m.product, m.basis, m.confidence), (None, 'unmatched', 0))

    def test_ambiguous_aliases_give_no_product(self):
        mfr = Manufacturer.objects.create(name='Acme', normalized_name='acme')
        p1 = Product.objects.create(manufacturer=mfr, name='Acme One', normalized_name='acme one')
        p2 = Product.objects.create(manufacturer=mfr, name='Acme Two', normalized_name='acme two')
        for p in (p1, p2):
            ProductAlias.objects.create(product=p, pattern='acme suite', normalized_pattern='acme suite')
        m = resolver.resolve('Acme', 'Acme Suite')
        self.assertIsNone(m.product)
        self.assertEqual(m.basis, 'ambiguous')
        self.assertEqual(set(m.candidates), {p1.pk, p2.pk})
        for a in ProductAlias.objects.filter(product=p2):   # through save(): the index stamp sees it
            a.priority = -1
            a.save()
        self.assertEqual(resolver.resolve('Acme', 'Acme Suite').product, p1)

    def test_token_alias_and_inactive_products(self):
        mfr = Manufacturer.objects.create(name='Acme', normalized_name='acme')
        p = Product.objects.create(manufacturer=mfr, name='Acme Gateway', normalized_name='acme gateway')
        ProductAlias.objects.create(product=p, pattern_kind='token', pattern='gateway appliance',
                                    normalized_pattern='appliance gateway')
        m = resolver.resolve('Acme', 'Gateway Virtual Appliance 5000')
        self.assertEqual((m.product, m.basis), (p, 'alias_token'))
        p.is_active = False
        p.save()
        self.assertIsNone(resolver.resolve('Acme', 'Gateway Virtual Appliance 5000').product)

    def test_family_ids(self):
        idx = resolver.get_index()
        ws16 = product('Windows Server 2016')
        self.assertEqual(idx.family_ids(ws16.pk), [ws16.pk, product('Windows Server').pk])

    def test_bulk_resolve_reads_the_catalog_once(self):
        resolver.invalidate()
        items = [('Microsoft', 'Windows Server 2016', '10.0.14393.1'), ('Google', 'Chrome', '120.0'),
                 {'vendor': 'Mozilla', 'product': 'Firefox', 'version': '121.0'}, ('', 'Unknown Thing', '1')] * 50
        with CaptureQueriesContext(connection) as ctx:
            out = resolver.resolve_many(items)
        self.assertEqual(len(out), 200)
        self.assertLessEqual(len(ctx.captured_queries), 7)   # stamp + six catalog reads
        with CaptureQueriesContext(connection) as ctx:
            resolver.resolve_many(items * 3)
        self.assertEqual(len(ctx.captured_queries), 1)       # index cached: the stamp only
        self.assertTrue(out[0].deterministic and out[1].deterministic and out[2].deterministic)
        self.assertFalse(out[3].deterministic)

    def test_index_refreshes_after_a_change(self):
        resolver.resolve('', 'Zzyzx Tracker')
        mfr = Manufacturer.objects.create(name='Zzyzx', normalized_name='zzyzx')
        p = Product.objects.create(manufacturer=mfr, name='Zzyzx Tracker', normalized_name='zzyzx tracker')
        self.assertEqual(resolver.resolve('', 'Zzyzx Tracker').product, p)


class ReviewQueueTests(_Base):
    def test_record_aggregates_without_customer_names(self):
        rows = [{'vendor': 'Acme Corp', 'product': 'Widget Pro 1.2 (x64)', 'kind': 'application', 'source': 'rmm',
                 'organization_id': self.a.pk},
                {'vendor': 'Acme', 'product': 'Widget Pro 1.3', 'kind': 'application', 'source': 'import',
                 'organization_id': self.b.pk},
                {'vendor': 'Acme', 'product': '   ', 'kind': 'application'}]
        with CaptureQueriesContext(connection) as ctx:
            self.assertEqual(review.record_unmatched(rows), 1)
        self.assertLessEqual(len(ctx.captured_queries), 4)
        u = UnmatchedProduct.objects.get()
        self.assertEqual((u.occurrences, u.customer_count, u.sample_sources), (2, 2, ['rmm', 'import']))
        self.assertEqual(u.normalized_key, 'acme|widget pro|application')
        self.assertNotIn(self.a.name, str(u.__dict__))
        review.record_unmatched(rows[:1] + [{'vendor': 'Acme', 'product': 'Widget Pro', 'kind': 'application',
                                             'source': f's{i}'} for i in range(20)])
        u.refresh_from_db()
        self.assertEqual(u.occurrences, 23)
        self.assertEqual(len(u.sample_sources), review.MAX_SAMPLES)
        self.assertEqual(u.customer_count, 2)

    def test_record_keeps_suggestions_only(self):
        m = resolver.resolve('', 'Google Chrom Browser')
        review.record_unmatched([{'vendor': '', 'product': 'Google Chrom Browser', 'match': m, 'source': 'rmm'}])
        u = UnmatchedProduct.objects.get()
        if m.suggested_product is not None:
            self.assertEqual(u.suggested_product, m.suggested_product)
            self.assertEqual(u.suggestion_basis, 'fuzzy')
        self.assertIsNone(u.mapped_product)
        self.assertEqual(u.status, 'open')

    def test_map_makes_it_deterministic_and_is_audited(self):
        review.record_unmatched([{'vendor': 'Google Inc.', 'product': 'GoogleChromeBeta 121.0', 'source': 'rmm'}])
        u = UnmatchedProduct.objects.get()
        self.assertFalse(resolver.resolve('Google Inc.', 'GoogleChromeBeta 121.0').deterministic)
        review.map_unmatched(u, product('Google Chrome'), self.su)
        m = resolver.resolve('Google Inc.', 'GoogleChromeBeta 122.0')
        self.assertEqual((m.product, m.version), (product('Google Chrome'), '122.0'))
        u.refresh_from_db()
        self.assertEqual((u.status, u.mapped_product, u.decided_by), ('mapped', product('Google Chrome'), self.su))
        self.assertTrue(AuditLog.objects.filter(object_type='threat_exposure.UnmatchedProduct',
                                                description__contains='mapped').exists())
        review.reopen_unmatched(u, self.su)
        review.ignore_unmatched(u, self.su)
        u.refresh_from_db()
        self.assertEqual(u.status, 'ignored')
        self.assertEqual(AuditLog.objects.filter(object_type='threat_exposure.UnmatchedProduct').count(), 3)

    def test_map_new_vendor_text_adds_a_manufacturer_alias(self):
        review.record_unmatched([{'vendor': 'Goog Holdings', 'product': 'Chrome Thing', 'source': 'rmm'}])
        review.map_unmatched(UnmatchedProduct.objects.get(), product('Google Chrome'), self.su)
        self.assertEqual(ManufacturerAlias.objects.get(normalized_alias='goog holdings').manufacturer.name, 'Google')
        self.assertEqual(resolver.resolve('Goog Holdings', 'Chrome Thing').product, product('Google Chrome'))

    def test_map_to_another_manufacturers_product_is_refused(self):
        review.record_unmatched([{'vendor': 'Mozilla', 'product': 'Weird Fox', 'source': 'rmm'}])
        with self.assertRaises(ValidationError):
            review.map_unmatched(UnmatchedProduct.objects.get(), product('Google Chrome'), self.su)


class EditTests(_Base):
    def test_alias_rules(self):
        p = product('Google Chrome')
        with self.assertRaises(ValidationError):
            edits.add_alias(p, 'chrome', 'token', self.su)        # one-word token alias (audit B7)
        with self.assertRaises(ValidationError):
            edits.add_alias(p, '  ', 'normalized', self.su)
        a = edits.add_alias(p, 'Chrome Stable Channel', 'normalized', self.su)
        self.assertEqual(a.normalized_pattern, 'chrome stable channel')
        with self.assertRaises(ValidationError):
            edits.add_alias(p, 'chrome  stable channel', 'normalized', self.su)
        t = edits.add_alias(p, 'Stable Chrome', 'token', self.su)
        self.assertEqual(t.normalized_pattern, 'chrome stable')
        self.assertEqual(resolver.resolve('Google', 'Chrome Stable Channel').product, p)
        self.assertEqual(AuditLog.objects.filter(object_type='threat_exposure.ProductAlias').count(), 2)

    def test_identifier_canonical_and_unique(self):
        p = product('Notepad++')
        i = edits.add_identifier(p, 'cpe23', 'cpe:2.3:a:Notepad-Plus-Plus:notepad\\+\\+:8.6:*:*:*:*:*:*:*', self.su)
        self.assertEqual(i.value, 'cpe:2.3:a:notepad-plus-plus:notepad\\+\\+')
        with self.assertRaises(ValidationError):
            edits.add_identifier(product('Google Chrome'), 'cpe23', 'cpe:2.3:a:notepad-plus-plus:notepad\\+\\+',
                                 self.su)
        with self.assertRaises(ValidationError):
            edits.add_identifier(p, 'purl', 'not-a-purl', self.su)
        self.assertEqual(resolver.resolve('', 'cpe:2.3:a:notepad-plus-plus:notepad\\+\\+:8.6.2').product, p)

    def test_product_rules(self):
        fam = product('Windows Server')
        fam.parent = product('Windows Server 2016')
        with self.assertRaises(ValidationError):
            edits.save_product(fam, self.su, before=edits.snapshot(fam))   # loop
        p = product('SonicOS')
        before = edits.snapshot(p)
        p.version_scheme = 'vendor'
        with self.assertRaises(ValidationError):
            edits.save_product(p, self.su, before=before)
        p.vendor_scheme = 'fortios'
        edits.save_product(p, self.su, before=before)
        entry = AuditLog.objects.filter(object_type='threat_exposure.Product').latest('pk')
        self.assertIn('version_scheme', entry.extra_data['changed_fields'])
        p.version_scheme = 'dotted'
        edits.save_product(p, self.su, before=edits.snapshot(p))
        p.refresh_from_db()
        self.assertEqual(p.vendor_scheme, '')

    def test_manufacturer_alias_and_delete(self):
        m = Manufacturer.objects.get(normalized_name='google')
        a = edits.add_manufacturer_alias(m, 'Alphabet Inc.', self.su)
        self.assertEqual(a.normalized_alias, 'alphabet')
        with self.assertRaises(ValidationError):
            edits.add_manufacturer_alias(Manufacturer.objects.get(normalized_name='mozilla'), 'Alphabet', self.su)
        self.assertEqual(resolver.resolve('Alphabet', 'Chrome').product, product('Google Chrome'))
        edits.delete_row(a, self.su)
        self.assertFalse(ManufacturerAlias.objects.filter(pk=a.pk).exists())
        self.assertTrue(AuditLog.objects.filter(action='delete', object_type='threat_exposure.ManufacturerAlias')
                        .exists())

    def test_supersedence_and_edition(self):
        p = product('Windows Server 2019')
        edits.add_supersedence(p, 'kb 5034768', '5034127', self.su)
        with self.assertRaises(ValidationError):
            edits.add_supersedence(p, 'KB1', 'KB1', self.su)
        self.assertTrue(PatchSupersedence.objects.filter(update_id='KB5034768', supersedes_id='KB5034127').exists())
        e = edits.add_edition(p, 'Standard Evaluation', self.su)
        self.assertEqual(e.normalized_name, 'standard evaluation')
        self.assertEqual(resolver.resolve('', 'Windows Server 2019 Standard Evaluation').edition, e)


class LifecycleTests(_Base):
    def test_states(self):
        p = Product(end_of_mainstream_support=date(2022, 1, 11), end_of_security_support=date(2027, 1, 12),
                    end_of_life=date(2027, 1, 12))
        self.assertEqual(lifecycle.lifecycle_state(p, date(2021, 1, 1)), 'supported')
        self.assertEqual(lifecycle.lifecycle_state(p, date(2023, 1, 1)), 'mainstream_ended')
        self.assertEqual(lifecycle.lifecycle_state(p, date(2027, 1, 12)), 'end_of_life')
        self.assertEqual(lifecycle.lifecycle_state(Product(end_of_security_support=date(2020, 1, 1)),
                                                   date(2021, 1, 1)), 'security_ended')
        self.assertEqual(lifecycle.lifecycle_state(Product(), date(2021, 1, 1)), 'unknown')
        self.assertEqual(lifecycle.lifecycle_state(product('Windows Server 2012 R2'), date(2026, 12, 1)),
                         'end_of_life')

    def test_supersedence_chain(self):
        p = product('Windows Server 2022')
        PatchSupersedence.objects.create(product=p, update_id='KB3', supersedes_id='KB2')
        PatchSupersedence.objects.create(product=None, update_id='KB2', supersedes_id='KB1')
        PatchSupersedence.objects.create(product=product('Windows 11'), update_id='KB9', supersedes_id='KB1')
        self.assertTrue(lifecycle.fix_installed('KB1', ['kb3'], product=p))
        self.assertTrue(lifecycle.fix_installed('KB2', ['KB2'], product=p))
        self.assertFalse(lifecycle.fix_installed('KB1', ['KB9'], product=p))   # another product's row
        self.assertFalse(lifecycle.fix_installed('KB3', ['KB1'], product=p))   # older never covers newer
        self.assertFalse(lifecycle.fix_installed('KB1', [], product=p))
        PatchSupersedence.objects.create(product=p, update_id='KB1', supersedes_id='KB3')   # a loop terminates
        self.assertFalse(lifecycle.fix_installed('KB4', ['KB3'], product=p))


class SeedTests(_Base):
    def test_seed_is_present_idempotent_and_keeps_edits(self):
        counts = [M.objects.count() for M in (Manufacturer, ManufacturerAlias, Product, ProductAlias,
                                               ProductIdentifier, ProductEdition)]
        self.assertGreaterEqual(counts[2], 50)
        p = product('Google Chrome')
        p.note = 'edited by an administrator'
        p.version_scheme = 'generic'
        p.save()
        seed.apply()
        self.assertEqual([M.objects.count() for M in (Manufacturer, ManufacturerAlias, Product, ProductAlias,
                                                      ProductIdentifier, ProductEdition)], counts)
        p.refresh_from_db()
        self.assertEqual((p.note, p.version_scheme), ('edited by an administrator', 'generic'))

    def test_seed_rows_are_canonical(self):
        for i in ProductIdentifier.objects.all():
            with self.subTest(identifier=i.value):
                self.assertEqual(N.canonical_identifier(i.kind, i.value)[0], i.value)
        for p in Product.objects.filter(origin='builtin'):
            with self.subTest(product=p.name):
                self.assertEqual(p.normalized_name, N.norm(p.name))
                if p.version_scheme == 'vendor':
                    self.assertIn(p.vendor_scheme, V.VENDOR_SCHEME_KEYS)
        for a in ProductAlias.objects.filter(origin='builtin'):
            with self.subTest(alias=a.normalized_pattern):
                if len(a.normalized_pattern.split()) == 1:
                    self.assertEqual(a.manufacturer_hint_id, a.product.manufacturer_id)
        self.assertTrue(product('Red Hat Enterprise Linux').backports_fixes)


# --- pages ------------------------------------------------------------------------------------------------------

def _no_network(*a, **kw):
    raise AssertionError('outbound call during a catalog request')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CatalogPageTests(_Base):
    PAGES = ('/threat-exposure/intel/catalog/', '/threat-exposure/intel/catalog/manufacturers/',
             '/threat-exposure/intel/catalog/review/', '/threat-exposure/intel/catalog/products/new/')

    def setUp(self):
        super().setUp()
        settings_on(threat_intel_enabled=True)
        for target in ('requests.sessions.Session.request', 'urllib.request.urlopen', 'socket.create_connection'):
            patcher = mock.patch(target, side_effect=_no_network)
            patcher.start()
            self.addCleanup(patcher.stop)

    def client_for(self, user):
        c = Client()
        c.force_login(user)
        return c

    def detail_pages(self):
        p = product('Windows Server 2016')
        m = p.manufacturer
        review.record_unmatched([{'vendor': 'Acme', 'product': 'Widget', 'source': 'rmm',
                                  'organization_id': self.a.pk}])
        u = UnmatchedProduct.objects.get()
        base = '/threat-exposure/intel/catalog'
        return (f'{base}/products/{p.pk}/', f'{base}/products/{p.pk}/edit/', f'{base}/manufacturers/{m.pk}/',
                f'{base}/review/{u.pk}/')

    def test_pages_render_for_a_catalog_manager(self):
        c = self.client_for(self.su)
        for url in self.PAGES + self.detail_pages():
            with self.subTest(url=url):
                self.assertEqual(c.get(url).status_code, 200)
        admin = make_tech('ti-cat-admin', role_key='security_admin')
        c = self.client_for(admin)
        self.assertEqual(c.get(self.PAGES[0]).status_code, 200)

    def test_switch_off_is_404_and_keeps_data(self):
        c = self.client_for(self.su)
        pages = self.PAGES + self.detail_pages()
        settings_on(threat_intel_enabled=False)
        for url in pages:
            with self.subTest(url=url):
                self.assertEqual(c.get(url).status_code, 404)
        self.assertTrue(UnmatchedProduct.objects.exists())
        self.assertTrue(Product.objects.exists())
        settings_on(threat_intel_enabled=True)
        set_system(threat_exposure_enabled=False)
        self.assertEqual(c.get(self.PAGES[0]).status_code, 404)

    def test_permission_denied(self):
        pages = self.PAGES + self.detail_pages()
        for user in (make_tech('ti-cat-l2', role_key='tech_l2'),                       # no threat_manage_catalog
                     make_tech('ti-cat-scoped', role_key='security_admin', orgs=[self.a])):   # not every customer
            c = self.client_for(user)
            for url in pages:
                with self.subTest(user=user.username, url=url):
                    self.assertEqual(c.get(url).status_code, 403)
            p = product('Google Chrome')
            r = c.post(f'/threat-exposure/intel/catalog/products/{p.pk}/alias/',
                       {'pattern': 'evil alias', 'pattern_kind': 'normalized'})
            self.assertEqual(r.status_code, 403)
        self.assertFalse(ProductAlias.objects.filter(normalized_pattern='evil alias').exists())

    def test_review_queue_shows_no_customer_names(self):
        c = self.client_for(self.su)
        self.detail_pages()
        body = c.get('/threat-exposure/intel/catalog/review/').content.decode()
        body = body[body.index('<caption class="visually-hidden">Unmatched'):]
        body = body[:body.index('</table>')]
        self.assertIn('Widget', body)
        self.assertNotIn(self.a.name, body)

    def test_edit_actions(self):
        c = self.client_for(self.su)
        p = product('Google Chrome')
        base = f'/threat-exposure/intel/catalog/products/{p.pk}/'
        self.assertEqual(c.post(base + 'alias/', {'pattern': 'Chrome Canary Build', 'pattern_kind': 'normalized',
                                                  'priority': '0', 'limit_to_manufacturer': 'on'}).status_code, 302)
        a = ProductAlias.objects.get(normalized_pattern='chrome canary build')
        self.assertEqual(a.manufacturer_hint, p.manufacturer)
        c.post(base + 'identifier/', {'kind': 'purl', 'value': 'pkg:generic/google-chrome@120'})
        self.assertTrue(ProductIdentifier.objects.filter(value='pkg:generic/google-chrome', product=p).exists())
        c.post(base + 'edition/', {'name': 'Enterprise'})
        c.post(base + 'supersedence/', {'update_id': 'U2', 'supersedes_id': 'U1'})
        r = c.post(base + 'remove/', {'row': 'alias', 'id': str(a.pk)})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(ProductAlias.objects.filter(pk=a.pk).exists())
        other = ProductAlias.objects.exclude(product=p).first()
        self.assertEqual(c.post(base + 'remove/', {'row': 'alias', 'id': str(other.pk)}).status_code, 404)
        self.assertEqual(c.post(base + 'remove/', {'row': 'bogus', 'id': '1'}).status_code, 404)
        # Bad input is reported, not saved.
        r = c.post(base + 'alias/', {'pattern': 'one', 'pattern_kind': 'token'}, follow=True)
        self.assertContains(r, 'at least two words')
        # Product create and edit.
        r = c.post('/threat-exposure/intel/catalog/products/new/', {
            'manufacturer': p.manufacturer_id, 'name': 'Google Drive for desktop', 'kind': 'application',
            'version_scheme': 'dotted', 'is_active': 'on'})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(Product.objects.filter(normalized_name='google drive for desktop').exists())
        self.assertGreaterEqual(AuditLog.objects.filter(object_type__startswith='threat_exposure.Product').count(), 5)
        # Version tester and resolve tester (GET, read only).
        r = c.get(base, {'version': '119.0', 'ranges': '<120', 'fixed': '', 'fixed_builds': ''})
        self.assertContains(r, 'inside the affected range')
        r = c.get('/threat-exposure/intel/catalog/', {'vendor': 'Google', 'product': 'Chrome', 'version': '1.2'})
        self.assertContains(r, 'Catalog match')

    def test_manufacturer_and_review_actions(self):
        c = self.client_for(self.su)
        r = c.post('/threat-exposure/intel/catalog/manufacturers/', {'name': 'Acme Software, Inc.', 'website': '',
                                                                    'is_active': 'on'})
        self.assertEqual(r.status_code, 302)
        m = Manufacturer.objects.get(normalized_name='acme software')
        c.post(f'/threat-exposure/intel/catalog/manufacturers/{m.pk}/alias/', {'alias': 'Acme Soft'})
        self.assertTrue(m.aliases.filter(normalized_alias='acme soft').exists())
        detail = self.detail_pages()
        u = UnmatchedProduct.objects.get()
        mfr = Manufacturer.objects.create(name='Acme', normalized_name='acme')
        target = Product.objects.create(manufacturer=mfr, name='Acme Widget', normalized_name='acme widget')
        r = c.get(detail[3], {'q': 'Acme Widget'})
        self.assertContains(r, 'Acme Widget')
        self.assertEqual(c.post(detail[3], {'action': 'map', 'product': str(target.pk)}).status_code, 302)
        u.refresh_from_db()
        self.assertEqual(u.status, 'mapped')
        self.assertEqual(resolver.resolve('Acme', 'Widget').product, target)
        c.post(detail[3], {'action': 'reopen'})
        c.post(detail[3], {'action': 'ignore'})
        u.refresh_from_db()
        self.assertEqual(u.status, 'ignored')
        self.assertEqual(c.post(detail[3], {'action': 'bogus'}).status_code, 404)
