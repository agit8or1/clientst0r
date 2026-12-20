"""151.20: vault security score with deductions, password health (weak,
expired, stale, breached, reused), filters, drill-down and the links from
Customer 360, Security Settings and the customer security reports.

Real Django test client and SQLite; synthetic secrets.
"""
from datetime import timedelta

from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditLog
from vault import password_health, scoring
from vault.models import Password, PasswordBreachCheck
from vault.models_health import VaultPasswordHealthCheck
from vault.models_security import VaultLockdown
from vault.security_summary import dashboard_link
from vault.tests_dashboard import SECRET, _Base, _login, _pw

GOOD = {
    'install': True,
    'encryption': {'entries_total': 10, 'entries_v3': 10, 'entries_legacy': 0},
    'keystore': {'mode': 'ready', 'problems': [], 'active_kid': 'k1', 'kit_state': 'current'},
    'mfa': {'staff': 4, 'without_mfa': 0},
    'audit_chain': {'state': 'ok', 'first_broken_seq': None},
    'detection': {'open': 0, 'open_high': 0, 'rules_disabled': 0},
    'lockdowns': {'active': 0, 'recovery_code_configured': True, 'open_rotation_tasks': 0},
    'approvals': {'overdue_checkouts': 0},
    'rotation': {'failed': 0},
}
HEALTHY = {'total': 10, 'with_password': 10, 'weak': 0, 'expired': 0, 'stale': 0, 'host_proof': 0,
           'breach_checked': 10, 'compromised': 0,
           'reuse': {'state': 'known', 'checked': 10, 'reused': 0}}


class ScoreUnitTests(SimpleTestCase):
    def test_everything_good_is_100_with_full_coverage(self):
        r = scoring.score(GOOD, HEALTHY)
        self.assertEqual((r['score'], r['deducted'], r['coverage']), (100, 0, 100))
        self.assertEqual(r['failed'], [])

    def test_each_deduction_is_explained(self):
        bad = dict(GOOD, encryption={'entries_total': 10, 'entries_v3': 5, 'entries_legacy': 5},
                   mfa={'staff': 4, 'without_mfa': 2}, audit_chain={'state': 'broken', 'first_broken_seq': 7},
                   detection={'open': 3, 'open_high': 3, 'rules_disabled': 1})
        r = scoring.score(bad, dict(HEALTHY, weak=5))
        by_key = {c.key: c for c in r['checks']}
        self.assertEqual(by_key['encryption'].deduction, 8)        # 15 x 5/10, half up
        self.assertEqual(by_key['mfa'].deduction, 8)               # 15 x 2/4
        self.assertEqual(by_key['audit_chain'].deduction, 15)
        self.assertEqual(by_key['incidents'].deduction, 10)        # 5 each, at most 10
        self.assertEqual(by_key['detection'].deduction, 2)
        self.assertEqual(by_key['weak'].deduction, 5)
        self.assertEqual(r['score'], 100 - (8 + 8 + 15 + 10 + 2 + 5))
        for c in r['failed']:
            self.assertTrue(c.explanation)
        self.assertIn('entry 7', by_key['audit_chain'].explanation)

    def test_unknown_lowers_nothing_and_is_never_a_pass(self):
        unknown = dict(GOOD, keystore={'unknown': True}, mfa={'unknown': True})
        r = scoring.score(unknown, dict(HEALTHY, breach_checked=0, reuse={'state': 'unknown'}))
        self.assertEqual(r['score'], 100)
        keys = {c.key for c in r['unknown']}
        self.assertTrue({'keystore', 'mfa', 'compromised', 'reused'} <= keys)
        self.assertLess(r['coverage'], 100)
        self.assertFalse(any(c.state == scoring.PASS for c in r['checks'] if c.key in keys))

    def test_customer_view_leaves_install_checks_out(self):
        scoped = {k: v for k, v in GOOD.items() if k not in ('keystore', 'mfa', 'audit_chain', 'rotation')}
        scoped['install'] = False
        r = scoring.score(scoped, HEALTHY)
        states = {c.key: c.state for c in r['checks']}
        self.assertEqual(states['keystore'], scoring.OUT_OF_SCOPE)
        self.assertEqual(states['mfa'], scoring.OUT_OF_SCOPE)
        self.assertEqual(r['coverage'], 100)

    def test_legacy_mode_and_missing_kit(self):
        r = scoring.score(dict(GOOD, keystore={'mode': 'legacy', 'problems': []}), HEALTHY)
        self.assertEqual({c.key: c.deduction for c in r['failed']}, {'keystore': 10})
        r = scoring.score(dict(GOOD, keystore={'mode': 'ready', 'problems': [], 'kit_state': 'outdated'}), HEALTHY)
        self.assertEqual({c.key: c.deduction for c in r['failed']}, {'recovery_kit': 10})


class PasswordHealthTests(_Base):
    def test_counts_from_metadata_only(self):
        weak = _pw(self.a, 'Weak one')
        Password.objects.filter(pk=weak.pk).update(strength_score=20)
        old = _pw(self.a, 'Old one')
        Password.objects.filter(pk=old.pk).update(updated_at=timezone.now() - timedelta(days=400), strength_score=90)
        exp = _pw(self.a, 'Expired one', expires_at=timezone.now() - timedelta(days=1))
        Password.objects.filter(pk=exp.pk).update(strength_score=90)
        breached = _pw(self.b, 'Breached one')
        Password.objects.filter(pk=breached.pk).update(strength_score=90)
        PasswordBreachCheck.objects.create(password=breached, is_breached=True, breach_count=3)
        hp = _pw(self.b, 'High security')
        Password.objects.filter(pk=hp.pk).update(protection='host_proof', strength_score=0)
        h = password_health.health_counts(None)
        self.assertEqual((h['weak'], h['stale'], h['expired'], h['compromised'], h['host_proof']), (1, 1, 1, 1, 1))
        self.assertEqual(h['breach_checked'], 1)
        self.assertEqual(h['reuse']['state'], 'unknown')
        self.assertEqual(password_health.health_counts({self.a.pk})['compromised'], 0)
        rows, total = password_health.list_entries('weak', None)
        self.assertEqual(([r.pk for r in rows], total), ([weak.pk], 1))
        rows, _t = password_health.list_entries('compromised', {self.a.pk})
        self.assertEqual(rows, [])

    def test_reuse_check_compares_per_customer_and_stores_no_value(self):
        p1 = _pw(self.a, 'Shared 1')
        p2 = _pw(self.a, 'Shared 2')
        other = Password(organization=self.a, title='Unique', username='x')
        other.set_password('a-different-password-151-20')
        other.save()
        in_b = _pw(self.b, 'Same in B')  # same password, other customer: not reuse
        check = password_health.run_reuse_check(user=self.admin, scope_orgs=None)
        res = check.results
        self.assertEqual(res[str(self.a.pk)]['checked'], 3)
        self.assertEqual(res[str(self.a.pk)]['reused'], 2)
        self.assertEqual(res[str(self.a.pk)]['groups'], [sorted([p1.pk, p2.pk])])
        self.assertEqual(res[str(self.b.pk)]['reused'], 0)
        stored = str(VaultPasswordHealthCheck.objects.values().get(pk=check.pk))
        self.assertNotIn(SECRET, stored)
        import hashlib
        self.assertNotIn(hashlib.sha256(SECRET.encode()).hexdigest(), stored)
        self.assertTrue(AuditLog.objects.filter(extra_data__operation='vault_server_use',
                                                extra_data__job='password_reuse_check').exists())
        summary = password_health.reuse_summary(None)
        self.assertEqual((summary['state'], summary['reused'], summary['checked']), ('known', 2, 4))
        rows, total = password_health.list_entries('reused', None)
        self.assertEqual(sorted(r.pk for r in rows), sorted([p1.pk, p2.pk]))
        self.assertNotIn(in_b.pk, [r.pk for r in rows])

    def test_locked_down_customer_is_not_read_and_stays_unknown(self):
        _pw(self.a, 'A 1')
        _pw(self.b, 'B 1')
        VaultLockdown.objects.create(scope=VaultLockdown.SCOPE_CUSTOMER, organization=self.b, reason='x')
        check = password_health.run_reuse_check(user=self.admin, scope_orgs=None)
        self.assertNotIn(str(self.b.pk), check.results)
        self.assertEqual(check.refused.get('lockdown_active'), 1)
        self.assertEqual(password_health.reuse_summary(None)['state'], 'unknown')
        self.assertEqual(password_health.reuse_summary({self.a.pk})['state'], 'known')

    def test_old_check_is_unknown(self):
        _pw(self.a, 'A 1')
        check = password_health.run_reuse_check(user=self.admin, scope_orgs=None)
        VaultPasswordHealthCheck.objects.filter(pk=check.pk).update(at=timezone.now() - timedelta(days=31))
        self.assertEqual(password_health.reuse_summary(None)['state'], 'unknown')


class DashboardScoreViewTests(_Base):
    def test_score_filters_and_drill_down(self):
        weak = _pw(self.a, 'Weak entry')
        Password.objects.filter(pk=weak.pk).update(strength_score=10)
        _pw(self.b, 'Other customer entry')
        _login(self.c, self.admin, self.a)
        resp = self.c.get(self.url)
        self.assertContains(resp, 'data-section="score"')
        self.assertContains(resp, 'data-check="weak" data-state="fail"')
        self.assertContains(resp, 'data-check="reused" data-state="unknown"')
        resp = self.c.get(self.url, {'list': 'weak'})
        self.assertContains(resp, 'Weak entry')
        self.assertNotContains(resp, SECRET)
        resp = self.c.get(self.url, {'list': 'weak', 'customer': self.b.pk})
        self.assertNotContains(resp, 'Weak entry')
        self.assertContains(resp, 'Showing customer')
        resp = self.c.get(self.url, {'classification': 'critical'})
        self.assertContains(resp, 'data-check="weak" data-state="pass"')

    def test_customer_filter_outside_scope_is_ignored(self):
        viewer = self.scoped_viewer(self.a)
        weak_b = _pw(self.b, 'B weak')
        Password.objects.filter(pk=weak_b.pk).update(strength_score=10)
        _login(self.c, viewer, self.a)
        resp = self.c.get(self.url, {'customer': self.b.pk, 'list': 'weak'})
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, 'B weak')
        self.assertNotContains(resp, 'Showing customer')

    def test_reuse_check_needs_admin_and_post(self):
        _pw(self.a, 'Shared 1')
        _pw(self.a, 'Shared 2')
        url = reverse('vault:security_reuse_check')
        viewer = self.scoped_viewer(self.a)
        _login(self.c, viewer, self.a)
        self.assertNotContains(self.c.get(self.url), url)
        self.assertEqual(self.c.post(url).status_code, 403)
        self.assertFalse(VaultPasswordHealthCheck.objects.exists())
        _login(self.c, self.admin, self.a)
        self.assertEqual(self.c.get(url).status_code, 405)
        resp = self.c.post(url, follow=True)
        self.assertContains(resp, 'share a password')
        self.assertContains(resp, 'data-check="reused" data-state="fail"')
        self.assertNotContains(resp, SECRET)

    def test_links(self):
        viewer = self.scoped_viewer(self.a)
        self.assertEqual(dashboard_link(viewer, self.a), reverse('vault:security_dashboard') + f'?customer={self.a.pk}')
        self.assertIsNone(dashboard_link(viewer, self.b))
        self.assertIsNotNone(dashboard_link(self.admin, self.b))
        from vault.detection import customer_open_incidents
        self.assertEqual(customer_open_incidents(viewer, self.a)['dashboard_url'], dashboard_link(viewer, self.a))
        _login(self.c, self.admin, self.a)
        self.assertContains(self.c.get(reverse('core:settings_security')), reverse('vault:security_dashboard'))
