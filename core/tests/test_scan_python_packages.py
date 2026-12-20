"""In-app Python dependency scanner on pip-audit 2.10 (roadmap 117.116).

pip_audit_2_10_sample.json is real pip-audit 2.10.1 output (`pip-audit --format json --progress-spinner off`,
2026-12-20, a throwaway venv holding jinja2 3.1.2 and a local package that is not on PyPI), trimmed to three
packages and two advisories with shortened descriptions.
"""
import json
import subprocess
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase

from core.management.commands import scan_python_packages as cmd_module

SAMPLE = (Path(__file__).parent / 'pip_audit_2_10_sample.json').read_text()


def _run(stdout, returncode=1, stderr=''):
    result = subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)
    with mock.patch.object(cmd_module, '_pip_audit_binary', return_value='/venv/bin/pip-audit'), \
            mock.patch.object(cmd_module.subprocess, 'run', return_value=result) as run:
        data = cmd_module.Command().run_pip_audit(timeout=5)
    return data, run


class PipAuditOutputTests(SimpleTestCase):
    def test_pip_audit_2_10_output_is_parsed(self):
        data, run = _run(SAMPLE)
        self.assertTrue(data['succeeded'], data['error'])
        self.assertEqual(run.call_args.args[0], ['/venv/bin/pip-audit', '--format', 'json',
                                                 '--progress-spinner', 'off'])
        self.assertEqual(data['total_packages'], 2)
        self.assertEqual(data['skipped_packages'], 1)
        self.assertEqual(data['vulnerable_packages'], 1)
        self.assertEqual(data['total_vulnerabilities'], 2)
        jinja = next(p for p in data['packages'] if p['name'] == 'jinja2')
        self.assertEqual(jinja['version'], '3.1.2')
        self.assertEqual([v['id'] for v in jinja['vulns']], ['PYSEC-2026-1473', 'PYSEC-2026-1474'])
        self.assertEqual(jinja['vulns'][0]['fix_versions'], ['3.1.3'])
        self.assertIn('CVE-2024-22195', jinja['vulns'][0]['aliases'])
        self.assertEqual(jinja['vulns'][0]['severity'], 'unknown')

    def test_a_package_pip_audit_skipped_is_not_counted_as_audited(self):
        data, _ = _run(SAMPLE)
        local = next(p for p in data['packages'] if p['name'] == 'clientst0r-local-only-pkg')
        self.assertIn('not found on PyPI', local['skipped'])
        self.assertEqual(local['vulns'], [])

    def test_clean_run_exit_zero(self):
        data, _ = _run(json.dumps({'dependencies': [{'name': 'nh3', 'version': '0.3.8', 'vulns': []}],
                                   'fixes': []}), returncode=0)
        self.assertTrue(data['succeeded'])
        self.assertEqual((data['total_packages'], data['vulnerable_packages'], data['skipped_packages']), (1, 0, 0))

    def test_failure_exit_code_is_a_failed_scan(self):
        data, _ = _run('', returncode=2, stderr='network down')
        self.assertFalse(data['succeeded'])
        self.assertIn('network down', data['error'])

    def test_unparseable_output_is_a_failed_scan(self):
        data, _ = _run('not json')
        self.assertFalse(data['succeeded'])
        self.assertIn('JSON parse failed', data['error'])

    def test_missing_binary_is_a_failed_scan(self):
        with mock.patch.object(cmd_module, '_pip_audit_binary', return_value=None):
            data = cmd_module.Command().run_pip_audit(timeout=5)
        self.assertFalse(data['succeeded'])


class PipAuditBinaryTests(SimpleTestCase):
    def test_prefers_the_binary_beside_the_interpreter(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / 'pip-audit'
            binary.write_text('#!/bin/sh\n')
            binary.chmod(0o755)
            with mock.patch.object(cmd_module.sys, 'executable', str(Path(tmp) / 'python')), \
                    mock.patch.object(cmd_module.shutil, 'which', return_value='/usr/bin/pip-audit'):
                self.assertEqual(cmd_module._pip_audit_binary(), str(binary))

    def test_falls_back_to_path(self):
        with mock.patch.object(cmd_module.sys, 'executable', '/nonexistent/bin/python'), \
                mock.patch.object(cmd_module.shutil, 'which', return_value='/usr/bin/pip-audit'):
            self.assertEqual(cmd_module._pip_audit_binary(), '/usr/bin/pip-audit')

    def test_application_range_is_the_2_10_line(self):
        reqs = (Path(__file__).resolve().parents[2] / 'requirements.txt').read_text()
        self.assertRegex(reqs, r'(?m)^pip-audit==2\.10\.\*')
