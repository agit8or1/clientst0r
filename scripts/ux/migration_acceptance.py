"""PSA migration acceptance pass (Batch 3, roadmap 95.1-95.7).

Drives the ITFlow migration wizard in headless Chromium against an isolated
demo instance (never a deployment) with the checks of scripts/ux/acceptance_lib.py
(HTTP 200 while signed in, no page or console errors, no sideways scroll, no
control off screen, WCAG 2.2 AA text contrast), in Default Blue (light) and
Professional Dark, at 1280 px and 390 px:

- upload the synthetic export bundle (imports/psa_fixtures.py), choose the
  client and the customer, read it in the background (the scheduler step is run
  in-process), open the plan, the mapping page (and change one mapping), mark the
  plan reviewed;
- the apply confirmation refuses without the typed word, then applies with a
  real verified backup of the demo database (manage.py upgrade_backup with
  CLIENTST0R_BACKUP_DIR under DEMO_DIR);
- the verification report: counts, totals, spot-check links that open the
  imported ticket, the not-imported list;
- the rollback confirmation page.

    export DEMO_DIR=/var/tmp/clientst0r-demo-<name> CLIENTST0R_BACKUP_DIR=$DEMO_DIR/backups
    export DJANGO_SETTINGS_MODULE=demo_settings PYTHONPATH=scripts/demo:.:<playwright site-packages>
    python manage.py upgrade_backup --reason pre-import      # the verified backup the gate needs
    python manage.py runserver 127.0.0.1:8177 --insecure &
    MIG_BASE=http://127.0.0.1:8177 python scripts/ux/migration_acceptance.py <output dir>

Creates the customer "Bluebird Dental (migration demo)" on the demo copy if
missing. Writes <output dir>/report.json and the screenshots, prints a summary
and exits 1 on any failure.
"""
import os
import sys
import tempfile

import django
os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"  # demo DB only; Playwright sync API runs a loop

django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402

assert str(settings.DATABASES['default']['NAME']).startswith(os.environ['DEMO_DIR'])

from playwright.sync_api import sync_playwright  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from acceptance_lib import LIGHT_DARK, Run, make_session, new_page, set_theme  # noqa: E402

from core.models import Organization  # noqa: E402
from imports import psa_fixtures as fx  # noqa: E402
from imports.migration.tasks import run_pending  # noqa: E402
from imports.models import MigrationPlan  # noqa: E402
from psa.models import Ticket  # noqa: E402

BASE = os.environ.get('MIG_BASE', 'http://127.0.0.1:8177')
OUT = sys.argv[1]
User = get_user_model()

ADMIN = User.objects.filter(is_superuser=True, is_active=True).order_by('pk').first()
ORG, _ = Organization.objects.get_or_create(name='Bluebird Dental (migration demo)',
                                            defaults={'slug': 'bluebird-dental-migration-demo'})


def main():
    run = Run(OUT)
    bundle = os.path.join(tempfile.mkdtemp(prefix='itflow-bundle-'), 'itflow-export.zip')
    with open(bundle, 'wb') as fh:
        fh.write(fx.build_bundle())
    key = make_session(ADMIN, global_view=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        set_theme(ADMIN, 'default')
        ctx, pg, errors = new_page(browser, BASE, key, 1280)

        run.visit(pg, errors, BASE, 'migrations-list', '/imports/rehearsals/', 'default', 1280)
        run.visit(pg, errors, BASE, 'psa-upload', '/imports/psa/new/', 'default', 1280)
        pg.set_input_files('input[name=bundle]', bundle)
        pg.fill('input[name=source_account]', 'itflow.demo.example')
        pg.get_by_role('button', name='Upload and continue').click()
        pg.wait_for_load_state('networkidle')
        plan = MigrationPlan.objects.order_by('-pk').first()
        run.flow('upload', {'ok': '/client/' in pg.url and plan.source_bundle_name == 'itflow-export.zip',
                            'url': pg.url})
        run.check_state(pg, errors, 'psa-client/default@1280', shot='psa-client-default-1280.png')
        pg.select_option('select[name=source_client]', '1')
        pg.select_option('select[name=target_organization]', str(ORG.pk))
        pg.get_by_role('button', name='Read the export and build the plan').click()
        pg.wait_for_load_state('networkidle')
        states = run_pending()
        plan.refresh_from_db()
        run.flow('stage', {'ok': plan.status == 'planned' and not plan.source_bundle, 'states': states,
                           'status': plan.status, 'error': plan.task_error})

        for theme in LIGHT_DARK:
            set_theme(ADMIN, theme)
            for width in (1280, 390):
                c2, p2, e2 = new_page(browser, BASE, key, width)
                run.visit(p2, e2, BASE, 'plan', f'/imports/rehearsals/{plan.pk}/', theme, width)
                run.visit(p2, e2, BASE, 'mapping', f'/imports/rehearsals/{plan.pk}/mapping/', theme, width)
                c2.close()
        set_theme(ADMIN, 'default')

        pg.goto(f'{BASE}/imports/rehearsals/{plan.pk}/mapping/', wait_until='networkidle')
        row = pg.locator('tr', has_text='Waiting for parts')
        row.locator('select[name=kind]').select_option('waiting-on-vendor')
        row.locator('button[type=submit]').click()
        pg.wait_for_load_state('networkidle')
        run_pending()
        plan.refresh_from_db()
        run.flow('mapping', {'ok': (plan.type_overrides.get('itflow_ticket_status') or {}).get(
            'Waiting for parts') == 'waiting-on-vendor' and plan.status == 'planned'})
        pg.goto(f'{BASE}/imports/rehearsals/{plan.pk}/items/?kind=ticket', wait_until='networkidle')
        pg.screenshot(path=os.path.join(OUT, 'plan-tickets-default-1280.png'))

        pg.goto(f'{BASE}/imports/rehearsals/{plan.pk}/', wait_until='networkidle')
        pg.get_by_role('button', name='Mark reviewed (freeze)').click()
        pg.wait_for_load_state('networkidle')
        pg.get_by_role('link', name='Apply reviewed plan').click()
        pg.wait_for_load_state('networkidle')
        run.check_state(pg, errors, 'apply-confirm/default@1280', shot='apply-confirm-default-1280.png')
        backup_ok = 'verified backup taken' in pg.content()
        pg.check('input[name=confirm_backup]')
        pg.fill('input[name=confirm_text]', 'wrong')
        resp = None
        with pg.expect_response(lambda r: r.request.method == 'POST') as info:
            pg.get_by_role('button', name='Apply', exact=True).click()
        resp = info.value
        pg.wait_for_load_state('networkidle')
        refused = resp.status == 400 and 'Type APPLY to confirm.' in pg.locator('#backup-gate').inner_text()
        errors.clear()  # the refusal is an expected 400
        pg.check('input[name=confirm_backup]')
        pg.fill('input[name=confirm_text]', 'APPLY')
        pg.get_by_role('button', name='Apply', exact=True).click()
        pg.wait_for_load_state('networkidle')
        run_pending()
        plan.refresh_from_db()
        run.flow('apply', {'ok': backup_ok and refused and plan.status == 'applied', 'backup_shown': backup_ok,
                           'refused_without_word': refused, 'status': plan.status,
                           'tickets': Ticket.objects.filter(organization=ORG).count()})

        for theme in LIGHT_DARK:
            set_theme(ADMIN, theme)
            for width in (1280, 390):
                c2, p2, e2 = new_page(browser, BASE, key, width)
                run.visit(p2, e2, BASE, 'verify', f'/imports/rehearsals/{plan.pk}/verify/', theme, width)
                if width == 1280:
                    p2.screenshot(path=os.path.join(OUT, f'verify-full-{theme}-1280.png'), full_page=True)
                c2.close()
        set_theme(ADMIN, 'default')

        pg.goto(f'{BASE}/imports/rehearsals/{plan.pk}/verify/', wait_until='networkidle')
        link = pg.locator('a[href^="/psa/t/"]').first
        href = link.get_attribute('href')
        link.click()
        pg.wait_for_load_state('networkidle')
        run.flow('spot_check_link', {'ok': pg.url.endswith(href) and 'Server fan alarm' in pg.content(),
                                     'href': href})

        errors.clear()
        pg.goto(f'{BASE}/imports/rehearsals/{plan.pk}/rollback/', wait_until='networkidle')
        run.check_state(pg, errors, 'rollback-confirm/default@1280', shot='rollback-confirm-default-1280.png')
        ctx.close()
        browser.close()
    return run.finish()


if __name__ == '__main__':
    sys.exit(main())
