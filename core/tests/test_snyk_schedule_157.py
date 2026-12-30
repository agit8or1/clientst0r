"""157.13: automatic Snyk scans follow the Snyk page, and a failed scan never looks clean."""
import json
import os
from contextlib import contextmanager
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core import snyk_results, snyk_schedule
from core.models import ScheduledTask, SnykScan, SystemSetting
from core.tests.test_delivery_outbox import TEST_MIDDLEWARE

VULN = {'id': 'SNYK-1', 'title': 'Bad', 'severity': 'high', 'moduleName': 'pkg'}
SARIF = {'runs': [{'tool': {'driver': {'rules': [{'id': 'py/Sqli', 'shortDescription': {'text': 'SQL Injection'}}]}},
                   'results': [{'ruleId': 'py/Sqli', 'level': 'error', 'message': {'text': 'm'}, 'locations': [
                       {'physicalLocation': {'artifactLocation': {'uri': 'a.py'}, 'region': {'startLine': 3}}}]},
                       {'ruleId': 'py/Other', 'level': 'note', 'message': {'text': 'Other'}}]}]}
IAC = {'targetFile': 'main.tf', 'infrastructureAsCodeIssues': [
    {'id': 'SNYK-CC-1', 'title': 'Open', 'severity': 'medium', 'lineNumber': 7}]}


def configure(**values):
    settings = SystemSetting.get_settings()
    for name, value in {'snyk_enabled': True, 'snyk_api_token': 'snyk-test-token', **values}.items():
        setattr(settings, name, value)
    settings.save()
    return settings


def automatic(on=True):
    ScheduledTask.objects.update_or_create(task_type='security_scan', defaults={'enabled': on, 'interval_minutes': 1440})


def scan(scan_id, age, **values):
    row = SnykScan.objects.create(scan_id=scan_id, status=values.pop('status', 'completed'), **values)
    SnykScan.objects.filter(pk=row.pk).update(started_at=timezone.now() - age, completed_at=timezone.now() - age)
    return row


class ResultTests(SimpleTestCase):

    def read(self, code, answer):
        return snyk_results.read(code, answer if isinstance(answer, str) else json.dumps(answer))['vulnerabilities']

    def test_findings_of_every_scan_type_are_read(self):
        self.assertEqual(self.read(1, {'vulnerabilities': [VULN]}), [VULN])
        code = self.read(1, SARIF)
        self.assertEqual([(f['id'], f['title'], f['severity']) for f in code],
                         [('py/Sqli:a.py:3', 'SQL Injection', 'high'), ('py/Other::0', 'Other', 'low')])
        self.assertEqual([(f['id'], f['severity']) for f in self.read(1, [IAC, {'infrastructureAsCodeIssues': []}])],
                         [('SNYK-CC-1:main.tf:7', 'medium')])

    def test_clean_only_when_the_scan_finished_and_was_read(self):
        self.assertEqual(self.read(0, {'vulnerabilities': []}), [])
        for code, answer, message in (
                (2, {'ok': False, 'error': 'x'}, snyk_results.CLI_FAILED), (2, {'vulnerabilities': []}, snyk_results.CLI_FAILED),
                (3, '', snyk_results.NOTHING_TO_SCAN), (-9, '', snyk_results.CLI_FAILED), (0, '', snyk_results.UNREADABLE),
                (0, 'not json', snyk_results.UNREADABLE), (0, {'ok': True}, snyk_results.UNREADABLE),
                (0, [], snyk_results.UNREADABLE), (0, 'null', snyk_results.UNREADABLE),
                (1, {'vulnerabilities': []}, snyk_results.UNREADABLE)):
            with self.subTest(code=code, answer=answer), self.assertRaisesMessage(snyk_results.ScanFailed, message):
                self.read(code, answer)


@contextmanager
def system_snyk(result):
    """Model a system install without NVM, even on runners that have both."""
    exists = os.path.exists
    nvm = os.path.expanduser('~/.nvm/versions/node')

    def installed(path):
        if path == '/usr/local/bin/snyk':
            return True
        if path == nvm:
            return False
        return exists(path)

    with mock.patch('os.path.exists', side_effect=installed), mock.patch('subprocess.run', return_value=result) as cli:
        yield cli


class CommandTests(TestCase):

    def run_scan(self, code, answer, scan_type='open_source'):
        done = mock.Mock(returncode=code, stdout=json.dumps(answer), stderr='')
        with system_snyk(done) as cli:
            call_command('run_snyk_scan', scan_id=f'auto-{scan_type}-{SnykScan.objects.count()}', scan_type=scan_type,
                         stdout=StringIO())
        cli.assert_called_once()
        self.assertEqual(cli.call_args.args[0][0], '/usr/local/bin/snyk')
        return SnykScan.objects.order_by('-pk').first(), cli.call_args.args[0]

    def test_failed_cli_is_a_failed_scan(self):
        configure()
        with self.assertLogs('core', 'WARNING'):
            row, _ = self.run_scan(2, {'ok': False, 'error': 'boom'}, 'container')
        self.assertEqual((row.status, row.error_message), ('failed', snyk_results.CLI_FAILED))

    def test_code_findings_are_counted_and_critical_is_not_passed_to_snyk_code(self):
        configure(snyk_severity_threshold='critical')
        row, command = self.run_scan(1, SARIF, 'code')
        self.assertEqual((row.status, row.total_vulnerabilities, row.high_count, row.low_count), ('completed', 2, 1, 1))
        self.assertIn('--severity-threshold=high', command)

    def test_compared_with_the_last_scan_of_the_same_type(self):
        configure()
        scan('old', timedelta(days=2), scan_type='open_source', vulnerabilities={'vulnerabilities': [VULN]})
        scan('between', timedelta(days=1), scan_type='iac', vulnerabilities={'vulnerabilities': []})
        row, _ = self.run_scan(1, {'vulnerabilities': [VULN]})
        self.assertEqual((row.new_vulnerabilities_count, row.recurring_vulnerabilities_count), (0, 1))


class ScheduleTests(TestCase):

    def due(self):
        with mock.patch('django.core.management.call_command') as command:
            ran = snyk_schedule.run_if_due()
        self.assertEqual(command.called, ran)
        return ran

    def test_nothing_runs_until_automatic_scans_are_switched_on(self):
        configure()
        ScheduledTask.get_or_create_defaults()
        self.assertFalse(self.due())   # off by default
        automatic()
        self.assertTrue(self.due())
        for off in ({'snyk_enabled': False}, {'snyk_api_token': ''}, {'snyk_test_open_source': False},
                    {'snyk_scan_frequency': 'manual'}, {'snyk_scan_frequency': 'bogus'}):
            with self.subTest(off):
                configure(**{'snyk_test_open_source': True, 'snyk_scan_frequency': 'daily', **off})
                self.assertFalse(self.due())

    def test_frequency_counts_from_the_last_automatic_scan(self):
        automatic()
        scan('manual-1', timedelta(minutes=1))   # scans a person started don't move the schedule
        scan('auto-open_source-1', timedelta(hours=2), status='failed')
        for frequency, expected in (('hourly', True), ('daily', False), ('weekly', False)):
            configure(snyk_scan_frequency=frequency)
            self.assertEqual(self.due(), expected, frequency)
        SnykScan.objects.filter(scan_id__startswith='auto-').update(started_at=timezone.now() - timedelta(days=2))
        for frequency, expected in (('daily', True), ('weekly', False)):
            configure(snyk_scan_frequency=frequency)
            self.assertEqual(self.due(), expected, frequency)

    def test_queue_command_runs_only_the_ticked_types_once(self):
        automatic()
        configure(snyk_test_open_source=False, snyk_test_iac=True)
        done = mock.Mock(returncode=0, stdout=json.dumps({'infrastructureAsCodeIssues': []}), stderr='')
        with system_snyk(done) as cli:
            call_command('snyk_scan_queue', stdout=StringIO())
            call_command('snyk_scan_queue', stdout=StringIO())
        self.assertEqual(cli.call_count, 1)
        self.assertEqual(list(SnykScan.objects.values_list('scan_type', 'status')), [('iac', 'completed')])

    def test_scheduler_task_leaves_snyk_to_its_own_frequency(self):
        from core.management.commands.run_scheduler import Command
        with mock.patch('django.core.management.call_command') as command:
            Command().run_security_scan()
        command.assert_called_once_with('run_security_scan', os_only=True, verbosity=1)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PageTests(TestCase):

    def test_result_page_shows_code_and_infrastructure_findings(self):
        self.client.force_login(User.objects.create_superuser('snyk-result', 'sr@example.test', 'pw'))
        for scan_type, answer, shown in (('code', SARIF, 'SQL Injection'), ('iac', [IAC], '<code>main.tf</code>')):
            row = SnykScan.objects.create(scan_id=scan_type, scan_type=scan_type, status='completed',
                                          vulnerabilities=snyk_results.read(1, json.dumps(answer)))
            page = self.client.get(reverse('core:snyk_scan_detail', args=[row.pk]))
            self.assertContains(page, shown)
            self.assertNotContains(page, 'data-package=')

    def test_pages_say_what_is_planned(self):
        self.client.force_login(User.objects.create_superuser('snyk-page', 'sp@example.test', 'pw'))
        configure()
        page = reverse('core:settings_snyk')
        self.assertContains(self.client.get(page), 'Automatic scans are off')
        automatic()
        self.assertContains(self.client.get(page), 'Next automatic scan:')
        configure(snyk_scan_frequency='manual')
        self.assertContains(self.client.get(page), 'No automatic scan is planned')
        self.assertContains(self.client.get(reverse('core:security_dashboard')), 'Snyk: manual only')
