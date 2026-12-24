"""Number normalization and caller matching (roadmap 99.3): E.164 only, no
name or partial matching, ambiguous numbers never auto-picked."""

from assets.models import Contact
from telephony.matching import match_number, rebuild_all
from telephony.models import (
    MATCH_AMBIGUOUS,
    MATCH_CONFIRMED,
    MATCH_NONE,
    MATCH_SINGLE,
    CallRecord,
    PhoneIndex,
)
from telephony.numbers import display, to_e164

from ._helpers import TelephonyTestCase, enable, org, twilio_connection


class NumberNormalizationTests(TelephonyTestCase):
    def test_formats_normalize_to_the_same_e164(self):
        for raw in ('(312) 201-0123', '312.201.0123', '+1 312 201 0123', 'tel:+13122010123', '1-312-201-0123'):
            with self.subTest(raw):
                self.assertEqual(to_e164(raw, 'US'), '+13122010123')

    def test_region_decides_numbers_without_country_code(self):
        self.assertEqual(to_e164('020 7946 0958', 'GB'), '+442079460958')
        self.assertEqual(to_e164('+44 20 7946 0958', 'US'), '+442079460958')

    def test_invalid_partial_or_text_is_empty(self):
        for raw in ('', '123', '0123', 'call me', '3122010', 'x' * 100, '+1 312 201 01234567'):
            with self.subTest(raw):
                self.assertEqual(to_e164(raw, 'US'), '')

    def test_display(self):
        self.assertEqual(display('+13122010123'), '+1 312-201-0123')
        self.assertEqual(display(''), '')


class MatchingTests(TelephonyTestCase):
    def setUp(self):
        enable()
        twilio_connection()
        self.a, self.b = org('Match A'), org('Match B')

    def _contact(self, organization, phone, first='Pat', last='Lee'):
        return Contact.objects.create(organization=organization, first_name=first, last_name=last, phone=phone)

    def test_single_contact_match(self):
        c = self._contact(self.a, '(312) 201-0123')
        self.assertEqual(match_number('+13122010123'), (MATCH_SINGLE, [{'kind': 'contact', 'id': c.pk,
                                                                          'org': self.a.pk}], self.a.pk, c.pk))

    def test_customer_main_number_match_has_no_contact(self):
        self.a.phone = '312-201-0999'
        self.a.save()
        state, _cands, org_id, contact_id = match_number('+13122010999')
        self.assertEqual((state, org_id, contact_id), (MATCH_SINGLE, self.a.pk, None))

    def test_contact_and_own_customer_number_is_still_single(self):
        self.a.phone = '312-201-0123'
        self.a.save()
        c = self._contact(self.a, '3122010123')
        state, cands, org_id, contact_id = match_number('+13122010123')
        self.assertEqual((state, org_id, contact_id, len(cands)), (MATCH_SINGLE, self.a.pk, c.pk, 2))

    def test_two_contacts_same_number_is_ambiguous(self):
        self._contact(self.a, '3122010123')
        self._contact(self.a, '312 201 0123', first='Sam')
        state, cands, org_id, contact_id = match_number('+13122010123')
        self.assertEqual((state, org_id, contact_id, len(cands)), (MATCH_AMBIGUOUS, None, None, 2))

    def test_two_customers_same_number_is_ambiguous(self):
        self._contact(self.a, '3122010123')
        self.b.phone = '+1 312 201 0123'
        self.b.save()
        self.assertEqual(match_number('+13122010123')[0], MATCH_AMBIGUOUS)

    def test_no_name_or_partial_matching(self):
        self._contact(self.a, '3122010124', first='Unknown', last='Caller')
        self.assertEqual(match_number('+13122010123'), (MATCH_NONE, [], None, None))
        self.assertEqual(match_number(''), (MATCH_NONE, [], None, None))

    def test_inactive_customer_never_matches(self):
        self._contact(self.a, '3122010123')
        self.a.is_active = False
        self.a.save()
        self.assertEqual(match_number('+13122010123')[0], MATCH_NONE)

    def test_confirmed_match_is_not_overwritten(self):
        from telephony.matching import apply_match
        self._contact(self.a, '3122010123')
        call = CallRecord(connection=twilio_connection(name='T2'), remote_e164='+13122010123',
                          match_state=MATCH_CONFIRMED, client_org=self.b)
        apply_match(call)
        self.assertEqual((call.match_state, call.client_org_id), (MATCH_CONFIRMED, self.b.pk))


class PhoneIndexUpkeepTests(TelephonyTestCase):
    def setUp(self):
        self.a = org('Index A')

    def test_nothing_indexed_while_telephony_is_off(self):
        Contact.objects.create(organization=self.a, first_name='A', last_name='B', phone='3122010123')
        self.assertFalse(PhoneIndex.objects.exists())

    def test_rebuild_then_signals_keep_it_current(self):
        c = Contact.objects.create(organization=self.a, first_name='A', last_name='B', phone='3122010123')
        enable()
        self.assertEqual(rebuild_all(), 1)
        c.phone = '3122010456'
        c.save()
        self.assertEqual(list(PhoneIndex.objects.values_list('number_e164', flat=True)), ['+13122010456'])
        c.delete()
        self.assertFalse(PhoneIndex.objects.exists())
