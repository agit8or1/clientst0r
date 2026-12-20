"""152.80-152.84 Connected services widget: only configured services, compact
tiles, more kinds (integrations/dashboard_more.py).

Each install-wide kind gets a tile only when it is configured and switched
on, with a state from stored data only (unknown never green, "configured"
grey), in Global View, to those who may open its settings; switched-off and
never-configured connections have no tile; the query count does not grow with
the number of rows.
"""
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.db import connection
from django.template.loader import render_to_string
from django.test import SimpleTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core.models import SystemSetting
from integrations import dashboard_more as dm
from integrations import dashboard_services as ds
from integrations import health
from integrations.models import PSAConnection, RMMConnection
from integrations.tests_status_strip import Base, make_rmm, req
from psa.tests._base import TEST_MIDDLEWARE

NO_LLM = dict(ANTHROPIC_API_KEY='', LLM_PROVIDER='anthropic')


def extra(user, org=None):
    cache.clear()
    return {i['source'][4:]: i for i in dm.items(req(user, org))}


def tiles(user, org=None):
    cache.clear()
    ctx = ds.build_services(req(user, org), org, {'w': 24, 'h': 12, 'rows': 10}, {})
    return ctx, {t['name']: t for t in ctx['tiles']}


def settings_update(**kw):
    SystemSetting.get_settings()
    SystemSetting.objects.filter(pk=1).update(**kw)
    SystemSetting.forget_request_copy() if hasattr(SystemSetting, 'forget_request_copy') else None


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, **NO_LLM)
class ConfiguredOnlyTests(Base):
    """152.80: switched-off and never-configured connections have no tile."""

    def test_nothing_configured_nothing_shown(self):
        self.assertEqual(extra(self.superuser), {})
        self.assertEqual(ds.build_services(req(self.superuser), None, None, {})['mode'], 'empty')

    def test_switched_off_psa_is_hidden(self):
        # Production had two such rows (inactive, never synced) shown as "Off".
        PSAConnection.objects.create(organization=self.a, provider_type='connectwise_manage', name='OFF CW',
                                     base_url='https://cw.example.test', is_active=False)
        PSAConnection.objects.create(organization=None, provider_type='autotask', name='OFF AT',
                                     base_url='https://at.example.test', is_active=False)
        ctx, t = tiles(self.superuser)
        self.assertEqual(t, {})
        self.assertEqual(ctx['mode'], 'empty')

    def test_never_configured_connection_is_hidden(self):
        RMMConnection.objects.create(organization=self.a, provider_type='tactical_rmm', name='NO CREDS',
                                     base_url='https://rmm.example.test')
        RMMConnection.objects.create(organization=self.a, provider_type='tactical_rmm', name='NO HOST',
                                     base_url='')
        make_rmm(self.a, 'SET UP')
        _c, t = tiles(self.superuser)
        self.assertEqual(set(t), {'SET UP'})

    def test_credential_less_connection_that_has_synced_stays(self):
        conn = RMMConnection.objects.create(organization=self.a, provider_type='tactical_rmm', name='SYNCED',
                                            base_url='https://rmm.example.test')
        health.record_sync(conn, 'rmm', status='success')
        _c, t = tiles(self.superuser)
        self.assertEqual(t['SYNCED']['tone'], 'healthy')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, **NO_LLM)
class SettingsKindTests(Base):
    """152.81: SMTP, SMS, LDAP, Entra ID, the OPTIONAL AI provider, Snyk."""

    def test_smtp(self):
        settings_update(smtp_enabled=False, smtp_host='smtp.example.test')
        self.assertNotIn('smtp', extra(self.superuser))
        settings_update(smtp_enabled=True)
        t = extra(self.superuser)['smtp']
        self.assertEqual((t['state'], t['tone'], t['problem']), ('configured', 'unknown', False))
        self.assertIsNone(t['last_success_at'])

    def test_sms(self):
        settings_update(sms_enabled=True, sms_provider='twilio', sms_account_sid='AC1', sms_auth_token='tok',
                        sms_from_number='')
        self.assertNotIn('sms', extra(self.superuser))
        settings_update(sms_from_number='+15550100')
        self.assertEqual(extra(self.superuser)['sms']['state'], 'configured')
        settings_update(sms_provider='sinch')
        self.assertEqual(extra(self.superuser)['sms']['state'], 'partial')

    def test_ldap_and_entra(self):
        settings_update(ldap_enabled=True, ldap_server_uri='ldaps://dc.example.test', ldap_user_search_base='')
        self.assertNotIn('ldap', extra(self.superuser))
        settings_update(ldap_user_search_base='dc=example,dc=test')
        self.assertEqual(extra(self.superuser)['ldap']['state'], 'configured')
        settings_update(azure_ad_enabled=True, azure_ad_tenant_id='t', azure_ad_client_id='c',
                        azure_ad_client_secret='', azure_ad_redirect_uri='https://x.example.test/cb')
        self.assertNotIn('entra', extra(self.superuser))
        settings_update(azure_ad_client_secret='sealed')
        self.assertEqual(extra(self.superuser)['entra']['state'], 'configured')
        settings_update(azure_ad_enabled=False, ldap_enabled=False)
        self.assertEqual(set(extra(self.superuser)) & {'ldap', 'entra'}, set())

    def test_ai_provider_is_optional_ai(self):
        settings_update(psa_ai_enabled=False)
        with override_settings(ANTHROPIC_API_KEY='k-test'):
            self.assertNotIn('ai', extra(self.superuser))
            settings_update(psa_ai_enabled=True)
            t = extra(self.superuser)['ai']
        self.assertEqual(t['state'], 'configured')
        self.assertEqual(t['detail'], 'OPTIONAL AI')
        # Switched on but no provider configured: no tile.
        self.assertNotIn('ai', extra(self.superuser))

    def test_snyk(self):
        settings_update(snyk_enabled=True, snyk_api_token='')
        self.assertNotIn('snyk', extra(self.superuser))
        settings_update(snyk_api_token='sealed')
        self.assertEqual(extra(self.superuser)['snyk']['state'], 'configured')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, **NO_LLM)
class RecordKindTests(Base):
    """152.82: Office editor, OpenID Connect, website monitors, webhooks,
    off-host backups, the external audit copy, threat intelligence."""

    def test_office_editor(self):
        from office.models import EditorInstance
        inst = EditorInstance.objects.create(provider='collabora', name='Docs editor', enabled=False,
                                             browser_url='https://office.example.test',
                                             callback_base_url='https://app.example.test')
        self.assertNotIn('office', extra(self.superuser))
        EditorInstance.objects.filter(pk=inst.pk).update(enabled=True)
        self.assertEqual(extra(self.superuser)['office']['state'], 'configured')
        EditorInstance.objects.filter(pk=inst.pk).update(health_status='ok', last_check_at=timezone.now(),
                                                         detected_version='24.04')
        t = extra(self.superuser)['office']
        self.assertEqual((t['state'], t['tone']), ('ok', 'healthy'))
        self.assertIn('24.04', t['provider'])
        EditorInstance.objects.filter(pk=inst.pk).update(health_status='ok',
                                                         last_check_at=timezone.now() - timedelta(days=5))
        self.assertEqual(extra(self.superuser)['office']['state'], 'stale')
        EditorInstance.objects.filter(pk=inst.pk).update(health_status='down', health_detail='refused')
        self.assertEqual(extra(self.superuser)['office']['state'], 'failing')

    def test_oidc(self):
        from oidc_sso.models import OIDCIdentity, OIDCProvider
        p = OIDCProvider.objects.create(name='Company SSO', slug='company', issuer='https://idp.example.test',
                                        client_id='cid', enabled=False)
        self.assertNotIn('oidc', extra(self.superuser))
        OIDCProvider.objects.filter(pk=p.pk).update(enabled=True)
        self.assertEqual(extra(self.superuser)['oidc']['state'], 'configured')
        OIDCIdentity.objects.create(provider=p, issuer=p.issuer, sub='s1', user=self.admin,
                                    last_login_at=timezone.now())
        self.assertEqual(extra(self.superuser)['oidc']['state'], 'ok')

    def test_monitors(self):
        from monitoring.models import WebsiteMonitor
        WebsiteMonitor.objects.create(organization=self.a, name='Off', url='https://a.example.test',
                                      is_enabled=False)
        self.assertNotIn('monitors', extra(self.superuser))
        now = timezone.now()
        WebsiteMonitor.objects.create(organization=self.a, name='Up', url='https://b.example.test',
                                      status='active', last_checked_at=now)
        t = extra(self.superuser)['monitors']
        self.assertEqual(t['state'], 'ok')
        WebsiteMonitor.objects.create(organization=self.b, name='Down', url='https://c.example.test',
                                      status='down', last_checked_at=now)
        t = extra(self.superuser)['monitors']
        self.assertEqual((t['state'], t['tone']), ('failing', 'critical'))
        self.assertIn('1 down', t['detail'])
        settings_update(monitoring_enabled=False)
        self.assertNotIn('monitors', extra(self.superuser))

    def test_webhooks(self):
        from core.models import Webhook, WebhookDelivery
        hook = Webhook.objects.create(organization=self.a, name='Hook', url='https://hook.example.test/in',
                                      is_active=False)
        self.assertNotIn('webhooks', extra(self.superuser))
        Webhook.objects.filter(pk=hook.pk).update(is_active=True)
        self.assertEqual(extra(self.superuser)['webhooks']['state'], 'configured')
        WebhookDelivery.objects.create(webhook=hook, event_type='ticket.created', payload={}, status='success')
        self.assertEqual(extra(self.superuser)['webhooks']['state'], 'ok')
        WebhookDelivery.objects.create(webhook=hook, event_type='ticket.created', payload={}, status='failed',
                                       error_message='HTTP 500')
        t = extra(self.superuser)['webhooks']
        self.assertEqual(t['state'], 'failing')
        self.assertEqual(t['error'], 'HTTP 500')

    def test_offhost_backup_reads_stored_health(self):
        with mock.patch('core.offhost_backup.service.health', return_value={'state': 'not_configured'}):
            self.assertNotIn('offhost', extra(self.superuser))
        with mock.patch('core.offhost_backup.service.health', return_value={'state': 'disabled'}):
            self.assertNotIn('offhost', extra(self.superuser))
        with mock.patch('core.offhost_backup.service.health', return_value={'state': 'stale', 'detail': 'old'}):
            self.assertEqual(extra(self.superuser)['offhost']['state'], 'stale')

    def test_audit_copy(self):
        from audit.models import AuditShipTarget
        t = AuditShipTarget.objects.create(name='SIEM', kind=AuditShipTarget.KINDS[0][0],
                                           host='siem.example.test', enabled=False)
        self.assertNotIn('auditcopy', extra(self.superuser))
        AuditShipTarget.objects.filter(pk=t.pk).update(enabled=True)
        self.assertEqual(extra(self.superuser)['auditcopy']['state'], 'never')
        AuditShipTarget.objects.filter(pk=t.pk).update(failures=2, last_attempt_at=timezone.now(),
                                                       last_error='timed out')
        self.assertEqual(extra(self.superuser)['auditcopy']['state'], 'failing')

    def test_threat_intel_feeds(self):
        from threat_exposure.models import IntelSource
        src = IntelSource.objects.create(key='feed-x', label='Feed X', kind='vuln_catalog',
                                         url='https://feed.example.test/x.json', enabled=False)
        with mock.patch('threat_exposure.access.intel_feature_enabled', return_value=True), \
                mock.patch('threat_exposure.access.org_ids', return_value=None):
            self.assertNotIn('intel', extra(self.superuser))
            IntelSource.objects.filter(pk=src.pk).update(enabled=True)
            self.assertIn(extra(self.superuser)['intel']['state'], ('never', 'failing'))
            IntelSource.objects.filter(pk=src.pk).update(consecutive_failures=3, last_attempt_at=timezone.now())
            self.assertEqual(extra(self.superuser)['intel']['state'], 'failing')
        # Threat intelligence switched off: no tile.
        self.assertNotIn('intel', extra(self.superuser))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, **NO_LLM)
class ScopeTests(Base):
    """152.83: install-wide kinds in Global View only, per kind only to those
    who may open that service's settings; customer users never."""

    def setUp(self):
        super().setUp()
        from monitoring.models import WebsiteMonitor
        settings_update(smtp_enabled=True, smtp_host='smtp.example.test')
        WebsiteMonitor.objects.create(organization=self.a, name='Up', url='https://b.example.test',
                                      status='active', last_checked_at=timezone.now())

    def test_superuser_sees_both(self):
        self.assertEqual(set(extra(self.superuser)), {'smtp', 'monitors'})

    def test_platform_admin_sees_monitors_not_superuser_pages(self):
        self.assertEqual(set(extra(self.admin)), {'monitors'})

    def test_scoped_technician_sees_none(self):
        self.assertEqual(extra(self.only_a), {})

    def test_inside_a_customer_none(self):
        self.assertEqual(extra(self.superuser, self.a), {})

    def test_cache_is_per_user_and_view(self):
        cache.clear()
        self.assertEqual({i['source'] for i in dm.items(req(self.superuser))}, {'svc_smtp', 'svc_monitors'})
        # Without clearing: another viewer and another view are computed for themselves.
        self.assertEqual({i['source'] for i in dm.items(req(self.admin))}, {'svc_monitors'})
        self.assertEqual(dm.items(req(self.superuser, self.a)), [])
        self.assertNotEqual(dm._cache_key(req(self.superuser)), dm._cache_key(req(self.admin)))

    def test_customer_user_none(self):
        self.assertEqual(extra(self.portal_user, self.a), {})
        self.assertEqual(extra(self.portal_user), {})


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, **NO_LLM)
class CompactRenderTests(Base):
    """152.84: small tiles (icon, name, status mark), details in the
    tooltip, the accessible name and the detail line."""

    def test_compact_tiles(self):
        settings_update(smtp_enabled=True, smtp_host='smtp.example.test')
        bad = make_rmm(self.a, 'RMM BAD')
        health.record_sync(bad, 'rmm', status='error', error='Connection refused')
        ctx, t = tiles(self.superuser)
        self.assertEqual(t['Outgoing mail']['mark'], 'fa-circle-minus')
        self.assertEqual(t['RMM BAD']['mark'], 'fa-circle-xmark')
        self.assertEqual(ctx['counts']['configured'], 1)
        self.assertFalse(ctx['counts']['all_clear'])
        html = render_to_string('core/dashboard/_w_services.html', {'w': ctx})
        self.assertIn('class="svc-tiles"', html)
        self.assertIn('svc-mark', html)
        self.assertIn('data-svc-detail-out', html)
        self.assertIn('aria-label="Outgoing mail (SMTP): Configured.', html)
        self.assertIn('1 not tracked', html)
        self.assertNotIn('svc-tile--off', html)
        self.assertNotIn('svc-sub', html)
        # Problems first.
        self.assertEqual(ctx['tiles'][0]['name'], 'RMM BAD')

    def test_configured_is_not_all_clear_wording(self):
        settings_update(smtp_enabled=True, smtp_host='smtp.example.test')
        ok = make_rmm(self.a, 'RMM OK')
        health.record_sync(ok, 'rmm', status='success')
        ctx, _t = tiles(self.superuser)
        # The tracked connection is current: "no problems" speaks for it, and
        # the untracked SMTP is named as such, never as healthy.
        self.assertTrue(ctx['counts']['all_clear'])
        self.assertEqual(ctx['counts']['healthy'], 1)
        html = render_to_string('core/dashboard/_w_services.html', {'w': ctx})
        self.assertIn('1 not tracked', html)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, **NO_LLM)
class QueryBudgetTests(Base):
    """The install-wide kinds read a fixed number of queries, however many
    monitors, webhooks, deliveries, sign-in providers and editors exist."""

    def _make(self, n, tag):
        from core.models import Webhook, WebhookDelivery
        from monitoring.models import WebsiteMonitor
        from office.models import EditorInstance
        from oidc_sso.models import OIDCProvider
        for i in range(n):
            WebsiteMonitor.objects.create(organization=self.a, name=f'M{tag}{i}', url=f'https://m{tag}{i}.example.test',
                                          status='active', last_checked_at=timezone.now())
            hook = Webhook.objects.create(organization=self.a, name=f'H{tag}{i}', url=f'https://h{tag}{i}.example.test')
            WebhookDelivery.objects.create(webhook=hook, event_type='x', payload={}, status='success')
            OIDCProvider.objects.create(name=f'P{tag}{i}', slug=f'p{tag}{i}', issuer='https://idp.example.test',
                                        client_id='c', enabled=True)
            EditorInstance.objects.create(provider='collabora', name=f'E{tag}{i}', enabled=True,
                                          browser_url='https://o.example.test', callback_base_url='https://a.example.test')

    def count(self):
        cache.clear()
        with CaptureQueriesContext(connection) as q:
            out = dm.items(req(self.superuser))
        return len(q.captured_queries), out

    def test_flat(self):
        settings_update(smtp_enabled=True, smtp_host='smtp.example.test')
        self._make(1, 'a')
        few, items_few = self.count()
        self._make(6, 'b')
        many, items_many = self.count()
        self.assertGreater(len(items_many), len(items_few))   # one tile per OIDC provider / editor
        self.assertLessEqual(many, few)
        self.assertLessEqual(few, 25)
        # Cached: the next call in the same view reads nothing for these kinds.
        dm.items(req(self.superuser))
        with CaptureQueriesContext(connection) as q:
            dm.items(req(self.superuser))
        self.assertLessEqual(len(q.captured_queries), 8)


class RuleTableNoneTimesTests(SimpleTestCase):
    """The status rule tables build every status text before choosing one:
    a reader with no stored check time must still produce its tile."""

    def test_age_of_nothing_is_empty(self):
        from django.utils import timezone
        from integrations import dashboard_more
        self.assertEqual(dashboard_more._age(None, timezone.now()), '')

    def test_office_state_never_checked(self):
        from types import SimpleNamespace
        from django.utils import timezone
        from integrations import dashboard_more
        inst = SimpleNamespace(health_status='', last_check_at=None)
        self.assertEqual(dashboard_more._office_state(inst, timezone.now())[0], 'configured')
