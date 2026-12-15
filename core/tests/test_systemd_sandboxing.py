"""systemd sandboxing of the shipped service units (roadmap 117.57, docs/SYSTEMD_SANDBOXING.md).

Two tiers. Jobs that never call sudo get the full sandbox. Services that call the root helper through sudo
(gunicorn, the scheduler, the auto-update) keep only what is also safe for the helper: every sandbox setting
applies to the processes sudo starts, so NoNewPrivileges breaks sudo itself and ProtectSystem / PrivateDevices /
the kernel protections break the helper's apt upgrades and its writes to /etc and systemd units.
"""
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR)
DEPLOY = ROOT / 'deploy'

FULL = {
    'NoNewPrivileges': 'true', 'PrivateTmp': 'true', 'PrivateDevices': 'true', 'ProtectSystem': 'full',
    'ProtectKernelTunables': 'true', 'ProtectKernelModules': 'true', 'ProtectKernelLogs': 'true',
    'ProtectControlGroups': 'true', 'ProtectHostname': 'true', 'ProtectClock': 'true',
    'RestrictSUIDSGID': 'true', 'RestrictRealtime': 'true', 'RestrictNamespaces': 'true',
    'LockPersonality': 'true', 'SystemCallArchitectures': 'native', 'CapabilityBoundingSet': '',
}
SUDO_SAFE = {'PrivateTmp': 'true', 'RestrictRealtime': 'true', 'LockPersonality': 'true'}
# Settings that also bind the root helper started through sudo and would break it.
BREAK_SUDO = ('NoNewPrivileges', 'ProtectSystem', 'ProtectHome', 'PrivateDevices', 'ProtectKernelTunables',
              'ProtectKernelModules', 'RestrictSUIDSGID', 'CapabilityBoundingSet', 'SystemCallFilter')

NO_SUDO_UNITS = ('monitor', 'psa-sync', 'rmm-sync', 'accounting-sync', 'breach-scan')
SUDO_UNITS = ('gunicorn', 'scheduler', 'auto-update')
# What each no-sudo unit runs: the command module must not reach sudo or the root helper.
NO_SUDO_COMMANDS = {
    'monitor': 'monitoring/management/commands/check_websites.py',
    'psa-sync': 'integrations/management/commands/sync_psa.py',
    'rmm-sync': 'integrations/management/commands/sync_rmm.py',
    'accounting-sync': 'integrations/management/commands/accounting_sync.py',
    'breach-scan': 'vault/management/commands/check_password_breaches.py',
}


def directives(text):
    out = {}
    section = None
    for line in text.splitlines():
        s = line.strip()
        if s.startswith('['):
            section = s
        elif section == '[Service]' and s and not s.startswith('#') and '=' in s and not line[0].isspace():
            k, v = s.split('=', 1)
            out[k] = v
    return out


class SystemdSandboxTests(SimpleTestCase):
    def unit(self, name):
        return directives((DEPLOY / f'clientst0r-{name}.service').read_text())

    def test_jobs_without_sudo_get_the_full_sandbox(self):
        for name in NO_SUDO_UNITS:
            d = self.unit(name)
            for key, value in FULL.items():
                self.assertEqual(d.get(key), value, f'clientst0r-{name}.service: {key}')
            self.assertEqual(set(d['RestrictAddressFamilies'].split()), {'AF_UNIX', 'AF_INET', 'AF_INET6',
                                                                       'AF_NETLINK'})

    def test_jobs_without_sudo_really_never_call_it(self):
        for name, path in NO_SUDO_COMMANDS.items():
            text = (ROOT / path).read_text()
            self.assertIn(path.rsplit('/', 1)[1][:-3], self.unit(name)['ExecStart'])
            for word in ('sudo', 'root_helper', 'root-helper'):
                self.assertNotIn(word, text, f'{path} would fail under NoNewPrivileges')

    def test_services_that_call_sudo_keep_it_working(self):
        for name in SUDO_UNITS:
            d = self.unit(name)
            for key, value in SUDO_SAFE.items():
                self.assertEqual(d.get(key), value, f'clientst0r-{name}.service: {key}')
            for key in BREAK_SUDO:
                self.assertNotIn(key, d, f'clientst0r-{name}.service: {key} would break sudo / the root helper')

    def test_ai_gateway_worker_keeps_its_own_sandbox(self):
        d = self.unit('ai-gateway')
        self.assertEqual(d['NoNewPrivileges'], 'true')
        self.assertEqual(d['ProtectSystem'], 'full')
        self.assertEqual(d['ProtectHome'], 'read-only')

    def test_installer_writes_the_same_gunicorn_sandbox(self):
        text = (ROOT / 'install.sh').read_text()
        units = re.findall(r"clientst0r-gunicorn\.service > /dev/null << 'SVCEOF'\n(.*?)\nSVCEOF", text, re.S)
        self.assertEqual(len(units), 2)
        for unit in units:
            d = directives(unit)
            for key, value in SUDO_SAFE.items():
                self.assertEqual(d.get(key), value)
            for key in BREAK_SUDO:
                self.assertNotIn(key, d)

    def test_documented(self):
        doc = (ROOT / 'docs' / 'SYSTEMD_SANDBOXING.md').read_text()
        for name in NO_SUDO_UNITS + SUDO_UNITS:
            self.assertIn(f'clientst0r-{name}.service', doc)
