import copy
import json
from datetime import date
from pathlib import Path

from django.test import SimpleTestCase

from crypto_security.engine.policy import PolicyError, evaluate, load_profile
from crypto_security.engine.taxonomy import normalize

FOLDER = Path(__file__).resolve().parent.parent / 'standards'
TODAY = date(2026, 12, 31)


def read(name):
    return json.loads((FOLDER / name).read_text())


class PolicyTests(SimpleTestCase):
    def setUp(self):
        self.nist = load_profile(read('nist.json'))

    def check(self, name, purpose='signature', state='enabled', on=TODAY, **kwargs):
        return evaluate(self.nist, normalize(name), purpose, state, on, **kwargs)

    def test_every_shipped_profile_is_valid(self):
        for path in FOLDER.glob('*.json'):
            load_profile(json.loads(path.read_text()))

    def test_dates_change_the_outcome_on_the_right_day(self):
        for name, day, outcome in (('P-256', TODAY, 'deprecated'), ('P-256', date(2027, 12, 31), 'deprecated'),
                                   ('P-256', date(2028, 1, 1), 'disallowed'),
                                   ('RSA-2048', date(2028, 12, 31), 'compliant'),
                                   ('RSA-2048', date(2029, 1, 1), 'deprecated'),
                                   ('RSA-2048', date(2033, 1, 1), 'disallowed'),
                                   ('RSA-1024', TODAY, 'disallowed'), ('DSA', TODAY, 'disallowed')):
            self.assertEqual(self.check(name, on=day).outcome, outcome, (name, day))
        ahead = self.check('RSA-3072', on=date(2029, 6, 1))
        self.assertEqual((ahead.next_status, ahead.next_date, ahead.planned), ('disallowed', date(2033, 1, 1), True))

    def test_purpose_matters(self):
        self.assertEqual(self.check('SHA-1').outcome, 'disallowed')
        self.assertEqual(self.check('SHA-1', 'hash').outcome, 'deprecated')

    def test_missing_information_is_unknown_never_compliant(self):
        for result, reason in ((self.check('RSA'), 'key_size_missing'), (self.check('Something'), 'not_recognized'),
                               (self.check('bcrypt', 'password_storage'), 'no_rule'),
                               (self.check('X25519', 'key_establishment'), 'no_rule'),
                               (self.check('RSA-2048', fresh=False), 'stale_evidence'),
                               (self.check('RSA-2048', state='supported'), 'not_shown_in_use'),
                               (self.check('RSA-2048', state='vendor_attested'), 'not_shown_in_use'),
                               (self.check('RSA-2048', state='unknown'), 'not_shown_in_use')):
            self.assertEqual((result.outcome, result.reason), ('unknown', reason))
        self.assertEqual(self.check('DSA', state='removed').outcome, 'not_in_use')

    def test_a_hybrid_is_not_judged_by_its_classical_half(self):
        self.assertEqual(self.check('SecP256r1MLKEM768', 'key_establishment', on=date(2030, 1, 1)).outcome,
                         'compliant')
        self.assertEqual(self.check('P-256', 'key_establishment', on=date(2030, 1, 1)).outcome, 'disallowed')
        # Neither publication names X25519, so its hybrid is not declared acceptable either.
        self.assertEqual(self.check('X25519MLKEM768', 'key_establishment').reason, 'no_rule')

    def test_approved_post_quantum_needs_a_stated_parameter_set(self):
        self.assertEqual(self.check('ML-KEM-768', 'key_establishment').outcome, 'compliant')
        self.assertEqual(self.check('ML-DSA-65').outcome, 'compliant')
        self.assertEqual(self.check('ML-KEM', 'key_establishment').outcome, 'unknown')
        self.assertEqual(self.check('ML-KEM-768', 'key_establishment', state='supported').outcome, 'unknown')

    def test_unsafe_or_malformed_packages_are_refused(self):
        def broken(change):
            data = copy.deepcopy(read('nist.json'))
            change(data)
            with self.assertRaises(PolicyError):
                load_profile(data)
        broken(lambda d: d.update(script='import os'))
        broken(lambda d: d.update(schema=2))
        broken(lambda d: d['rules'][0].update(expression='1==1'))
        broken(lambda d: d['rules'][0]['match'].update(keys=['nope']))
        broken(lambda d: d['rules'][0]['match'].update(min_bits='2048'))
        broken(lambda d: d['rules'][0].update(source='missing'))
        broken(lambda d: d['rules'][0]['steps'].reverse())
        broken(lambda d: d['rules'].append(d['rules'][0]))
        broken(lambda d: d['sources']['nist-transitions'].update(url='http://example.org'))
        for data in (None, [], 'x', {}):
            with self.assertRaises(PolicyError):
                load_profile(data)
