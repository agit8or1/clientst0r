"""Setup Assistant service steps in a real browser (roadmap 96.8 – 96.12).

Drives headless Chromium against an isolated demo instance (never a
deployment) as a superuser: starts (or resumes) a Setup Assistant run on the
basic path and opens First customer, Service desk mail, Ticket queue, SLA
targets, Accounting connection and Backups and health at 1280 px and 390 px
with the checks of scripts/ux/acceptance_lib.py (HTTP 200 while signed in, no
page or console errors, no sideways scroll, no control outside the screen,
WCAG 2.2 AA text contrast). Each step must show "Where this stands"; the mail
step a mailbox whose last check failed with its fix link (one is marked
failed on the demo copy for this), and the accounting step the provider tiles.
Saves nothing through the steps.

    export DEMO_DIR=/var/tmp/clientst0r-demo-<name> DJANGO_SETTINGS_MODULE=demo_settings
    export PYTHONPATH=scripts/demo:.:<playwright site-packages>
    python manage.py runserver 127.0.0.1:8137 --insecure &
    SETUP_BASE=http://127.0.0.1:8137 python scripts/ux/setup_acceptance.py <output dir>
"""
import os
import sys

import django
os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"  # demo DB only

django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402

assert str(settings.DATABASES['default']['NAME']).startswith(os.environ['DEMO_DIR'])

from playwright.sync_api import sync_playwright  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from acceptance_lib import Run, make_session, new_page  # noqa: E402

from core import setup_assistant as sa  # noqa: E402
from psa.models import EmailIngestionConfig  # noqa: E402

BASE = os.environ.get('SETUP_BASE', 'http://127.0.0.1:8137')
OUT = sys.argv[1]
User = get_user_model()
admin = User.objects.get(username='demo.tech')
if sa.open_session() is None:
    sa.start(admin, sa.BASIC)
box = EmailIngestionConfig.objects.filter(is_active=True).order_by('pk').first()
if box is not None:
    EmailIngestionConfig.objects.filter(pk=box.pk).update(
        last_error='IMAP login failed: authentication rejected by the server')

STEPS = ('setup_customer', 'setup_mail', 'setup_queue', 'setup_sla', 'setup_accounting', 'setup_readiness')
run = Run(OUT)
key = make_session(admin, global_view=True)
with sync_playwright() as p:
    browser = p.chromium.launch()
    for width in (1280, 390):
        ctx, pg, errors = new_page(browser, BASE, key, width)
        for step in STEPS:
            run.visit(pg, errors, BASE, step, f'/core/settings/setup/{step}/', 'default', width)
            text = pg.locator('main').inner_text()
            checks = {'where_this_stands': 'Where this stands' in text}
            if step == 'setup_mail' and box is not None:
                checks['failed_mailbox'] = 'authentication rejected' in text and pg.locator(
                    f'a[href="/psa/email-configs/{box.pk}/edit/"]').count() > 0
            if step == 'setup_accounting':
                checks['provider_tiles'] = 'QuickBooks Online' in text and 'Xero' in text
            run.flow(f'{step}@{width}', {'ok': all(checks.values()), **checks})
        ctx.close()
    browser.close()
sys.exit(run.finish())
