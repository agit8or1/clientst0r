"""Install and upgrade rehearsals in CI (roadmap 59.6): the workflow keeps
every rehearsal the roadmap describes, and the scripts it runs exist and cover
the checks listed there."""
from __future__ import annotations

from pathlib import Path

import yaml
from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR)
WORKFLOW = ROOT / '.github' / 'workflows' / 'install-upgrade.yml'
SCRIPTS = ROOT / 'scripts' / 'upgrade_rehearsal'


class InstallUpgradeWorkflowTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.text = WORKFLOW.read_text()
        cls.wf = yaml.safe_load(cls.text)

    def test_jobs(self):
        self.assertTrue({'rehearsal', 'native-install', 'docker-fresh', 'docker-upgrade'} <= set(self.wf['jobs']))

    def test_rehearsal_matrix(self):
        matrix = self.wf['jobs']['rehearsal']['strategy']['matrix']
        self.assertEqual(set(matrix['db']), {'sqlite', 'mysql'})
        self.assertEqual(set(matrix['mode']), {'fresh', 'upgrade', 'interrupt'})

    def test_runs_on_pushes_and_schedule(self):
        triggers = self.wf.get('on', self.wf.get(True))  # YAML 1.1 reads "on" as True
        self.assertTrue({'push', 'pull_request', 'schedule'} <= set(triggers))

    def test_referenced_scripts_exist(self):
        for name in ('rehearse.sh', 'seed.py', 'verify_data.py', 'http_smoke.py', 'partial_migration.py',
                     'ci_docker_env.sh', 'ci_docker_wait.sh', 'ci_docker_checks.sh'):
            self.assertTrue((SCRIPTS / name).is_file(), name)
            if name != 'partial_migration.py':
                self.assertIn(name, self.text + (SCRIPTS / 'rehearse.sh').read_text(), name)

    def test_checks_after_each_step(self):
        rehearse = (SCRIPTS / 'rehearse.sh').read_text()
        smoke = (SCRIPTS / 'http_smoke.py').read_text()
        self.assertIn("showmigrations --plan", rehearse)            # clean migrations
        self.assertIn('partial_migration', rehearse)                # half-applied migration
        self.assertIn('--require-2fa', smoke)                       # login with 2FA
        self.assertIn('/files/serve/', smoke)                       # file serving
        self.assertIn('/reveal/', smoke)                            # vault decryption
        self.assertIn("cannot fetch org B's file", smoke)           # tenant isolation
        self.assertIn('clientst0r-scheduler', self.text)            # scheduler tick
