"""Untrusted diagnostic text must not surface through responses, progress or audit records."""
from types import SimpleNamespace
from unittest import TestCase, mock

from requests.exceptions import HTTPError

from core.updater import UpdateService
from integrations.providers.unifi import UnifiCloudProvider, UnifiProvider
from psa_ai.services import triage_generator as triage


class PrivateFailureTests(TestCase):
    marker = 'private-diagnostic-marker'

    def test_unifi_keeps_status_without_paths_bodies_or_exception_text(self):
        client = object.__new__(UnifiProvider)
        error = HTTPError(self.marker, response=SimpleNamespace(status_code=403, text=self.marker))
        for response, expected in [(RuntimeError(self.marker), 'err'), (error, '403'),
                                   ({'httpStatusCode': 500, 'message': self.marker}, '200/500')]:
            with self.subTest(status=expected), mock.patch.object(client, '_get', side_effect=[response]), \
                    self.assertLogs('integrations.providers.unifi', 'WARNING') as logs:
                raw, status, detail = client._try_path('/' + self.marker)
                self.assertIsNone(raw)
                self.assertEqual(status, expected)
                self.assertNotIn(self.marker, repr((logs.output, detail)))
        with mock.patch.object(client, '_legacy_get', return_value={'data': [1]}):
            self.assertEqual(client._try_path('/test', use_legacy=True), ({'data': [1]}, '200', ''))

    def test_connection_failures_keep_authentication_guidance(self):
        for provider in (UnifiProvider, UnifiCloudProvider):
            client = object.__new__(provider)
            auth = HTTPError(self.marker, response=SimpleNamespace(status_code=401))
            with mock.patch.object(client, '_get', side_effect=[auth, RuntimeError(self.marker)]):
                self.assertIn('Authentication failed', client.test_connection()['error'])
                result = client.test_connection()
                self.assertFalse(result['success'])
                self.assertNotIn(self.marker, result['error'])

    def test_update_preflight_keeps_private_text_out_of_all_failure_channels(self):
        service = object.__new__(UpdateService)
        service.current_version = '1.0.0'
        for response in (RuntimeError(self.marker), {'error': self.marker}, {'target': None}):
            tracker = mock.Mock()
            with mock.patch.object(service, '_is_systemd_service', return_value=False), \
                    mock.patch.object(service, 'check_for_updates', side_effect=[response]), \
                    mock.patch('core.updater.AuditLog') as audit, mock.patch('core.upgrade.apply.run') as run:
                result = service.perform_update(progress_tracker=tracker)
                run.assert_not_called()
                self.assertFalse(result['success'])
                self.assertTrue(result['error'])
                tracker.finish.assert_called_once_with(success=False, error=result['error'])
                audit.objects.create.assert_called_once()
                self.assertEqual(audit.objects.create.call_args.kwargs['action'], 'system_update_failed')
                self.assertNotIn(self.marker, repr((result, tracker.mock_calls, audit.mock_calls)))
                if response == {'target': None}:
                    self.assertIn('Nothing newer', result['error'])

    def test_preflight_retains_local_helper_guidance_and_stops(self):
        service = object.__new__(UpdateService)
        service.current_version = '1.0.0'
        with mock.patch.object(service, '_is_systemd_service', return_value=True), \
                mock.patch.object(service, '_check_passwordless_sudo', return_value=False), \
                mock.patch('core.root_helper.bootstrap_command', return_value='sudo bash install-root-helper.sh'), \
                mock.patch('core.updater.AuditLog'), mock.patch('core.upgrade.apply.run') as run:
            result = service.perform_update()
        run.assert_not_called()
        self.assertIn('install-root-helper.sh', result['error'])
        self.assertNotIn('NOPASSWD', result['error'])

    def test_triage_failure_is_audited_without_provider_text(self):
        ticket = SimpleNamespace(organization=mock.Mock(), pk=1, subject='test')
        user = SimpleNamespace(is_superuser=True)
        settings = SimpleNamespace(psa_ai_enabled=True, psa_ai_blocked_subject_keywords='',
                                   psa_ai_per_user_rate_per_min=0, psa_ai_daily_token_limit=0,
                                   psa_ai_per_user_daily_limit=0)
        allow = mock.Mock(return_value=(False, ''))
        with mock.patch.multiple(triage, _system_setting=lambda: settings, subject_is_blocked=allow,
                                 user_rate_exceeded=allow, _triage_user_hourly_exceeded=allow,
                                 _triage_org_daily_exceeded=allow, quota_exceeded=allow,
                                 prepare_policy_call=lambda *a: (None, None),
                                 build_ticket_context=lambda *a, **kw: {'prompt_text': 'test'},
                                 _load_system_prompt=lambda: '', split_system_prompt=lambda s: s,
                                 _prompt_version=lambda: 'test'), \
                mock.patch('psa_ai.permissions.can_request_triage', return_value=True), \
                mock.patch.object(triage.policy_call, 'model_label', return_value='test'), \
                mock.patch.object(triage.policy_call, 'complete',
                                  side_effect=triage.policy_call.ProviderFailed(self.marker)), \
                mock.patch('psa_ai.models.AISuggestion') as suggestions, \
                mock.patch('audit.models.AuditLog') as audit, self.assertLogs(triage.logger, 'WARNING') as logs:
            triage.generate_triage_for_ticket(ticket, requested_by=user)
        suggestions.objects.create.assert_called_once()
        self.assertEqual(suggestions.objects.create.call_args.kwargs['review_state'], 'failed')
        audit.log.assert_called_once()
        self.assertFalse(audit.log.call_args.kwargs['success'])
        self.assertNotIn(self.marker, repr((logs.output, audit.mock_calls, suggestions.mock_calls)))
