"""Guard for the reviewed Pillow advisory GHSA-rr9w-vmjp-9cg9 (CVE-2026-137940,
registered in .github/security-exceptions.toml): the crash is reachable only
through PIL.ImageMath integer divide/modulo. Clientst0r never uses ImageMath;
this test fails if production code starts to, so the exception is re-reviewed.
"""
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

SKIP_DIRS = {'venv', '.venv', 'node_modules', 'staticfiles', '.git', '__pycache__'}
PATTERN = re.compile(r'\bImageMath\b')


class PillowImageMathUnusedTests(SimpleTestCase):

    def test_no_production_code_uses_imagemath(self):
        root = Path(settings.BASE_DIR)
        hits = []
        for path in root.rglob('*.py'):
            rel = path.relative_to(root)
            if rel.parts[0] in SKIP_DIRS or rel.parts[0].startswith('.') or path.name == Path(__file__).name:
                continue
            if any(p in SKIP_DIRS for p in rel.parts):
                continue
            try:
                text = path.read_text(encoding='utf-8', errors='ignore')
            except OSError:
                continue
            if PATTERN.search(text):
                hits.append(str(rel))
        self.assertEqual(hits, [], 'PIL.ImageMath is used: re-review GHSA-rr9w-vmjp-9cg9 in '
                                   '.github/security-exceptions.toml before relying on it')
