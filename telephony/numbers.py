"""Phone number normalization (roadmap 99.3).

Numbers are compared only as E.164 strings produced by ``phonenumbers``
(already a pinned dependency through django-two-factor-auth). There is no
fuzzy, partial, suffix or name matching: a number that does not parse to a
valid E.164 number matches nothing.
"""
import phonenumbers

MAX_RAW = 64


def to_e164(raw, region='US'):
    """'(555) 201-0123' -> '+15552010123'; '' when not a valid number."""
    text = (raw or '').strip()
    if not text or len(text) > MAX_RAW:
        return ''
    if text.lower().startswith('tel:'):
        text = text[4:]
    try:
        parsed = phonenumbers.parse(text, (region or 'US').upper())
    except phonenumbers.NumberParseException:
        return ''
    if not phonenumbers.is_valid_number(parsed):
        return ''
    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)


def display(e164):
    """International format for display; the input when it does not parse."""
    if not e164:
        return ''
    try:
        return phonenumbers.format_number(phonenumbers.parse(e164, None),
                                          phonenumbers.PhoneNumberFormat.INTERNATIONAL)
    except phonenumbers.NumberParseException:
        return e164
