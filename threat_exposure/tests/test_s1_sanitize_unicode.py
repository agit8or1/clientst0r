"""Audit 2026-12-15 item 3 (Bandit B613, Trojan Source): bidirectional controls
and invisible characters in untrusted threat intelligence text, without harm to
legitimate right-to-left, CJK or joiner-dependent text. Every test string is
built from \\u escapes, so this file holds no invisible character either."""
import ast
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from threat_exposure.intel import sanitize as S

BIDI = ['\u061c', '\u200e', '\u200f', '\u202a', '\u202b', '\u202c', '\u202d', '\u202e',
        '\u2066', '\u2067', '\u2068', '\u2069']
INVISIBLE = ['\u00ad', '\u180e', '\u200b', '\u2060', '\u2061', '\u2062', '\u2063', '\u2064', '\ufeff']


class BidiControlTests(SimpleTestCase):
    def test_every_bidi_control_is_removed_from_text_and_html(self):
        for ch in BIDI:
            with self.subTest(code=f'U+{ord(ch):04X}'):
                self.assertEqual(S.to_text(f'CVE-2026-{ch}1234 in v1.2'), 'CVE-2026-1234 in v1.2')
                self.assertEqual(S.sanitize_html(f'<p>safe{ch}txt.exe</p>'), '<p>safetxt.exe</p>')

    def test_character_references_cannot_smuggle_controls(self):
        # Decoded by the tokenizer after the first pass: stripped again.
        self.assertEqual(S.to_text('invoice&#x202E;fdp.exe'), 'invoicefdp.exe')
        self.assertEqual(S.sanitize_html('<b>a&#8238;b&#x2066;c</b>'), '<b>abc</b>')

    def test_override_cannot_reorder_a_displayed_version(self):
        # RLO ... PDF would make "1.2.3 fixed" display reversed.
        self.assertEqual(S.to_text('\u202efixed 3.2.1\u202c'), 'fixed 3.2.1')

    def test_urls_with_bidi_or_invisible_characters_are_rejected(self):
        for ch in BIDI + INVISIBLE + ['\u200c', '\u200d']:
            with self.subTest(code=f'U+{ord(ch):04X}'):
                self.assertEqual(S.safe_url(f'https://exa{ch}mple.com/advisory'), '')
        self.assertEqual(S.safe_url('https://example.com/advisory'), 'https://example.com/advisory')


class ZeroWidthTests(SimpleTestCase):
    def test_zero_width_and_invisible_format_characters_are_removed(self):
        for ch in INVISIBLE:
            with self.subTest(code=f'U+{ord(ch):04X}'):
                text = S.to_text(f'CVE-2026-{ch}4321 aff{ch}ects Exa{ch}mple')
                self.assertEqual(text, 'CVE-2026-4321 affects Example')
                self.assertEqual(S.extract_cves(text), ['CVE-2026-4321'])

    def test_joiners_next_to_ascii_are_removed(self):
        for ch in ('\u200c', '\u200d'):
            with self.subTest(code=f'U+{ord(ch):04X}'):
                self.assertEqual(S.to_text(f'{ch}CVE-2026-{ch}1111{ch} v1{ch}.2'), 'CVE-2026-1111 v1.2')

    def test_joiners_between_non_ascii_letters_and_emoji_are_kept(self):
        persian = '\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645'          # mi-khaham: ZWNJ is part of the word
        family = '\U0001f468\u200d\U0001f469\u200d\U0001f467'                  # one emoji sequence
        devanagari = '\u0915\u094d\u200d\u0937'                                # half form with ZWJ
        for text in (persian, family, devanagari):
            with self.subTest(text=text):
                self.assertEqual(S.to_text(text), text)


class MultilingualTests(SimpleTestCase):
    def test_right_to_left_and_cjk_text_is_preserved(self):
        samples = [
            '\u0627\u0644\u062b\u063a\u0631\u0629 \u0627\u0644\u0623\u0645\u0646\u064a\u0629',   # Arabic
            '\u05e4\u05d2\u05d9\u05e2\u05d5\u05ea \u05d0\u05d1\u05d8\u05d7\u05d4',                  # Hebrew
            '\u8106\u5f31\u6027\u306e\u4fee\u6b63',                                                 # Japanese
            '\u6f0f\u6d1e\u4fee\u590d',                                                             # Chinese
            '\ubcf4\uc548 \ucde8\uc57d\uc810',                                                      # Korean
            '\u0423\u044f\u0437\u0432\u0438\u043c\u043e\u0441\u0442\u044c',                         # Cyrillic
        ]
        for text in samples:
            with self.subTest(text=text):
                self.assertEqual(S.to_text(text), text)
                self.assertEqual(S.sanitize_html(f'<p>{text}</p>'), f'<p>{text}</p>')

    def test_mixed_direction_text_keeps_every_letter(self):
        text = 'CVE-2026-5555 \u05ea\u05d9\u05e7\u05d5\u05df 2.0 \u0625\u0635\u062f\u0627\u0631'
        self.assertEqual(S.to_text(text), text)
        self.assertEqual(S.extract_cves(S.to_text(text)), ['CVE-2026-5555'])


class SourceHygieneTests(SimpleTestCase):
    def test_sanitize_module_has_no_literal_invisible_or_bidi_characters(self):
        path = Path(settings.BASE_DIR) / 'threat_exposure' / 'intel' / 'sanitize.py'
        source = path.read_text(encoding='utf-8')
        bad = [f'U+{ord(c):04X}' for c in source if c in ''.join(BIDI + INVISIBLE) + '\u200c\u200d']
        self.assertEqual(bad, [])
        ast.parse(source)
        self.assertTrue(source.isascii())
