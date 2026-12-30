"""Headless browser check for the Security Center (docs/SECURITY_CENTER.md).

Against an isolated demo instance only (scripts/demo/demo_settings.py):

    export DEMO_DIR=/var/tmp/clientst0r-demo-<name> DJANGO_SETTINGS_MODULE=demo_settings DEMO_PORT=8137
    export PYTHONPATH=scripts/demo:.:<playwright site-packages>
    python manage.py runserver 127.0.0.1:8137 --insecure --noreload &
    python scripts/ux/security_center_acceptance.py <output directory>

The page (also with every disclosure open) in the light and the dark theme and
the redacted report, at 1280 and 390 px: status, page and console errors,
sideways overflow, controls off screen, contrast. Then, by keyboard: open an
item, record an exception, end it. Writes screenshots and report.json.
"""
import os
import sys

import django

os.environ['DJANGO_ALLOW_ASYNC_UNSAFE'] = 'true'  # demo DB only
django.setup()

from django.conf import settings
from django.contrib.auth import get_user_model

assert str(settings.DATABASES['default']['NAME']).startswith(os.environ['DEMO_DIR'])

from playwright.sync_api import sync_playwright

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from acceptance_lib import LIGHT_DARK, WIDTHS, Run, make_session, new_page, set_theme

BASE = f"http://127.0.0.1:{os.environ.get('DEMO_PORT', '8137')}"
PAGE = '/core/security/center/'
CHECK = '#check-storage_encryption'     # always unknown, so always coverable


def exception_by_keyboard(pg):
    """Returns what went wrong, or an empty list."""
    pg.focus(f'{CHECK} summary')
    pg.keyboard.press('Enter')
    pg.fill(f'{CHECK} textarea[name=reason]', 'Encrypted volumes confirmed with the hosting team')
    pg.focus(f'{CHECK} button:has-text("Record exception")')
    pg.keyboard.press('Enter')
    pg.wait_for_selector(f'{CHECK} .ui-badge:has-text("Exception until")')
    problems = [] if 'Unknown' in pg.inner_text(f'{CHECK} .sc-check__head') else ['the exception changed the result']
    pg.focus(f'{CHECK} summary')
    pg.keyboard.press('Enter')
    pg.focus(f'{CHECK} button:has-text("End exception")')
    pg.keyboard.press('Enter')
    pg.wait_for_selector(f'{CHECK} .ui-badge:has-text("Exception until")', state='detached')
    return problems


def main(out):
    os.makedirs(out, exist_ok=True)
    user, _ = get_user_model().objects.get_or_create(
        username='sample.security', defaults={'email': 'ss@example.test', 'is_superuser': True, 'is_staff': True})
    run = Run(out)
    problems = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for theme in LIGHT_DARK:
            set_theme(user, theme)
            for width in WIDTHS:
                ctx, pg, errors = new_page(browser, BASE, make_session(user, global_view=True), width)
                run.visit(pg, errors, BASE, 'security-center', PAGE, theme, width)
                pg.screenshot(path=os.path.join(out, f'page-{theme}-{width}.png'))
                pg.locator(f'{CHECK} summary').click()
                pg.locator(CHECK).screenshot(path=os.path.join(out, f'check-{theme}-{width}.png'))
                pg.goto(BASE + PAGE)
                problems += exception_by_keyboard(pg)
                pg.goto(BASE + PAGE + 'report/')
                pg.screenshot(path=os.path.join(out, f'report-{width}.png'))
                if pg.evaluate('document.documentElement.scrollWidth - window.innerWidth') > 1:
                    problems.append(f'the report scrolls sideways at {width}')
                problems += [f'{theme}@{width}: {e}' for e in errors]
                ctx.close()
        browser.close()
    code = run.finish()
    for line in problems:
        print('FAIL', line)
    return 1 if problems else code


if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))
