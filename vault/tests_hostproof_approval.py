"""Approval-gated high-security entries — roadmap 151.16 / 151.12 (`hp_fetch` approvals).

An entry that is both high-security (client-side encrypted) and approval-gated
is opened only after an "Open high-security entry" request (action `hp_fetch`,
web channel) was approved by people other than the requester. What is proved
here, with the real Django test client and database (SQLite), synthetic users,
customers and credentials and the browser's scheme reimplemented in
vault.tests_hostproof:

* happy path: request -> two approvals by other people -> one ciphertext fetch
  -> the browser decrypts; the server never held the plaintext;
* the requester cannot approve their own request (view and service);
* an expired approval, a spent approval and a second fetch are refused;
* concurrent fetches: of 20 threads on separate connections exactly one claims
  the `hp_fetch` approval; the loser of the claim inside the disclosure
  transaction gets 403 `approval_already_used`, no audit row, no ciphertext;
* the disclosure audit row is committed before the ciphertext is read, and an
  audit outage delivers nothing and leaves the approval unspent;
* cross-customer: someone from another customer can neither request nor
  approve, and an approval stops working when the entry is in another customer;
* bindings that could never be used are refused (server-side reveal of a
  high-security entry, `hp_fetch` of an ordinary entry, a non-web channel,
  break-glass).

Not covered here: a real browser run (151.23), MySQL locking.
"""
from __future__ import annotations

import threading
from datetime import timedelta
from unittest import mock

from django.db import connections, transaction
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditLog
from vault import approvals, policy_state
from vault.models import Password, VaultRevealRequest
from vault import tests_approvals as _wp08  # module import: its test classes are not collected again here
from vault.tests_extension_gate import TEST_MIDDLEWARE
from vault.tests_hostproof import SECRET, _all_text_in_database, _Base, decrypt_item

JUSTIFICATION = 'synthetic outage: firewall admin login needed'


class _GatedBase(_Base):
    """Alice protects the entry for Alice and Bob; then it needs approval from
    two people other than the requester."""

    two_person = True

    def setUp(self):
        super().setUp()
        self.enrol(self.alice)
        self.enrol(self.bob)
        self.ik, self.payload = self.protect(recipients=[self.alice, self.bob])
        overrides = {'approval_required': True}
        if self.two_person:
            overrides['approvers_required'] = 2
        Password.objects.filter(pk=self.entry.pk).update(requires_reveal_approval=True, policy_overrides=overrides)
        self.entry.refresh_from_db()
        policy_state.clear_snapshot_cache()

    def fetch(self, user):
        return self.client_for(user).post(reverse('vault:hp_fetch', args=[self.entry.pk]))

    def request_open(self, user, **data):
        body = {'justification': JUSTIFICATION, 'channel': 'web', 'action': 'hp_fetch', **data}
        return self.client_for(user).post(reverse('vault:password_request_reveal', args=[self.entry.pk]), body)

    def decide(self, user, req, decision='approve'):
        return self.client_for(user).post(reverse('vault:reveal_request_decide', args=[req.pk]),
                                          {'decision': decision})

    def approved_request(self, requester=None, **extra):
        fields = dict(password=self.entry, requester=requester or self.bob, organization_id=self.org.pk,
                      justification=JUSTIFICATION, status='approved', decided_at=timezone.now(),
                      expires_at=timezone.now() + timedelta(hours=1), channel='web', action='hp_fetch',
                      approvals_required=2 if self.two_person else 1,
                      approvals_received=2 if self.two_person else 1)
        fields.update(extra)
        return VaultRevealRequest.objects.create(**fields)

    def disclosures(self):
        return AuditLog.objects.filter(extra_data__operation='credential_disclosure', object_id=self.entry.pk)

    def assert_nothing_delivered(self, response):
        self.assertNotEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertNotIn('ciphertext', body)
        self.assertNotIn('wrapped_key', body)


class HappyPathTests(_GatedBase):
    def test_request_two_approvals_one_fetch_then_browser_decrypts(self):
        r = self.fetch(self.bob)
        self.assertEqual((r.status_code, r.json()['code']), (403, 'approval_required'))
        self.assert_nothing_delivered(r)

        r = self.request_open(self.bob)
        self.assertEqual(r.status_code, 200, r.content)
        req = VaultRevealRequest.objects.get(pk=r.json()['request_id'])
        self.assertEqual((req.action, req.channel, req.approvals_required), ('hp_fetch', 'web', 2))
        self.assertTrue(AuditLog.objects.filter(extra_data__operation='vault_reveal_requested',
                                                object_id=self.entry.pk).exists())

        self.assertEqual(self.decide(self.admin, req).status_code, 200)
        req.refresh_from_db()
        self.assertEqual(req.status, 'pending')                     # one of two
        self.assert_nothing_delivered(self.fetch(self.bob))
        self.assertEqual(self.decide(self.admin2, req).status_code, 200)
        req.refresh_from_db()
        self.assertEqual(req.status, 'approved')

        before = self.disclosures().count()
        r = self.fetch(self.bob)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertIn('no-store', r['Cache-Control'])
        got = r.json()
        ik = self.keys[self.bob.pk].open_item_key(got['wrapped_key'], self.entry.record_uuid, 1)
        self.assertEqual(decrypt_item(got, ik, self.org.pk, self.entry.record_uuid)['password'], SECRET)
        req.refresh_from_db()
        self.assertIsNotNone(req.revealed_at)
        self.assertEqual(req.consumed_channel, 'web')
        self.assertEqual(self.disclosures().count(), before + 1)
        row = self.disclosures().latest('pk')
        self.assertIn(str(req.pk), str(row.extra_data))           # the spent approval is named
        # The server never held the plaintext.
        self.assertNotIn(SECRET, _all_text_in_database())
        self.assertNotIn(SECRET, r.content.decode())

    def test_single_approver_policy_works_with_one_other_person(self):
        Password.objects.filter(pk=self.entry.pk).update(policy_overrides={'approval_required': True})
        self.entry.refresh_from_db()
        r = self.request_open(self.bob)
        req = VaultRevealRequest.objects.get(pk=r.json()['request_id'])
        self.assertEqual(req.approvals_required, 1)
        self.assertEqual(self.decide(self.admin, req).status_code, 200)
        self.assertEqual(self.fetch(self.bob).status_code, 200)

    def test_access_card_offers_only_the_high_security_binding(self):
        r = self.client_for(self.bob).get(reverse('vault:password_detail', args=[self.entry.pk]))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('value="hp_fetch"', html)
        self.assertIn('Open high-security entry', html)
        self.assertNotIn('value="reveal_password"', html)
        self.assertNotIn('value="mobile"', html)
        self.assertNotIn('password_break_glass', html)
        self.assertNotIn(reverse('vault:password_break_glass', args=[self.entry.pk]), html)


class RefusalTests(_GatedBase):
    def test_requester_cannot_approve_their_own_request(self):
        req = VaultRevealRequest.objects.get(pk=self.request_open(self.bob).json()['request_id'])
        r = self.decide(self.bob, req)
        self.assertEqual(r.status_code, 403)
        # The service refuses too, without the view.
        http = self.client_for(self.bob).get('/').wsgi_request
        with self.assertRaises(approvals.ApprovalError) as ctx:
            approvals.decide_request(http, req, approve=True)
        self.assertEqual(ctx.exception.code, 'self_approval_blocked')
        req.refresh_from_db()
        self.assertEqual((req.status, req.approvals_received), ('pending', 0))
        self.assert_nothing_delivered(self.fetch(self.bob))

    def test_expired_approval_is_refused(self):
        req = self.approved_request(expires_at=timezone.now() - timedelta(seconds=1))
        r = self.fetch(self.bob)
        self.assertEqual(r.json()['code'], 'approval_required')
        self.assert_nothing_delivered(r)
        req.refresh_from_db()
        self.assertIsNone(req.revealed_at)

    def test_approval_is_single_use(self):
        self.approved_request()
        self.assertEqual(self.fetch(self.bob).status_code, 200)
        r = self.fetch(self.bob)
        self.assertEqual(r.json()['code'], 'approval_required')
        self.assert_nothing_delivered(r)

    def test_approval_for_another_action_user_or_too_few_approvers_does_not_open_it(self):
        self.approved_request(action='reveal_password')
        self.approved_request(requester=self.alice)
        self.approved_request(approvals_required=1, approvals_received=1)
        self.assert_nothing_delivered(self.fetch(self.bob))

    def test_loser_of_the_claim_gets_nothing_and_no_audit_row(self):
        """The approval is found by decide() but a concurrent fetch spends it
        before this one's conditional UPDATE: 403, nothing recorded."""
        req = self.approved_request()
        real_find = approvals.find_usable

        def find_then_lose(*args, **kwargs):
            found = real_find(*args, **kwargs)
            if found is not None:  # the concurrent fetch commits its claim now
                VaultRevealRequest.objects.filter(pk=req.pk).update(revealed_at=timezone.now())
            return found
        before = self.disclosures().count()
        with mock.patch('vault.approvals.find_usable', side_effect=find_then_lose):
            r = self.fetch(self.bob)
        self.assertEqual((r.status_code, r.json()['code']), (403, 'approval_already_used'))
        self.assert_nothing_delivered(r)
        self.assertEqual(self.disclosures().count(), before)

    def test_unusable_bindings_are_refused(self):
        for data in ({'action': 'reveal_password'}, {'action': 'totp_code'}, {'channel': 'mobile'},
                     {'channel': 'api'}):
            with self.subTest(data=data):
                r = self.request_open(self.bob, **data)
                self.assertEqual(r.status_code, 400, r.content)
        self.assertFalse(VaultRevealRequest.objects.exists())
        # hp_fetch for an ordinary entry is refused too.
        plain = Password.objects.create(organization=self.org, title='HP plain gated', requires_reveal_approval=True)
        r = self.client_for(self.bob).post(reverse('vault:password_request_reveal', args=[plain.pk]),
                                           {'justification': JUSTIFICATION, 'action': 'hp_fetch'})
        self.assertEqual(r.status_code, 400, r.content)
        self.assertFalse(VaultRevealRequest.objects.exists())

    def test_break_glass_cannot_open_a_high_security_entry(self):
        Password.objects.filter(pk=self.entry.pk).update(policy_overrides={'approval_required': True})
        self.entry.refresh_from_db()
        http = self.client_for(self.bob).get('/').wsgi_request
        with self.assertRaises(approvals.ApprovalError):
            approvals.break_glass(http, self.entry, justification='x' * 40, action='hp_fetch')
        with self.assertRaises(approvals.ApprovalError):
            approvals.break_glass(http, self.entry, justification='x' * 40, action='reveal_password')
        r = self.client_for(self.bob).post(reverse('vault:password_break_glass', args=[self.entry.pk]),
                                           {'justification': 'x' * 40, 'action': 'hp_fetch'})
        self.assertNotEqual(r.status_code, 200)
        self.assertFalse(VaultRevealRequest.objects.filter(is_break_glass=True).exists())
        self.assert_nothing_delivered(self.fetch(self.bob))


class AuditBeforeDisclosureTests(_GatedBase):
    def test_audit_row_exists_before_the_ciphertext_is_read(self):
        self.approved_request()
        from vault import disclosure
        real_disclose = disclosure.disclose
        seen = {}

        def checking_disclose(request, password, **kwargs):
            reveal = kwargs['reveal']

            def read_after_audit():
                seen['audit_rows'] = self.disclosures().count()
                seen['approval_spent'] = VaultRevealRequest.objects.filter(
                    password=password, revealed_at__isnull=False).exists()
                return reveal()
            kwargs['reveal'] = read_after_audit
            return real_disclose(request, password, **kwargs)
        before = self.disclosures().count()
        with mock.patch('vault.disclosure.disclose', side_effect=checking_disclose):
            r = self.fetch(self.bob)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(seen, {'audit_rows': before + 1, 'approval_spent': True})

    def test_audit_outage_delivers_nothing_and_keeps_the_approval(self):
        req = self.approved_request()
        with mock.patch('audit.guard._write', side_effect=RuntimeError('audit down')):
            r = self.fetch(self.bob)
        self.assertEqual(r.status_code, 503)
        self.assert_nothing_delivered(r)
        req.refresh_from_db()
        self.assertIsNone(req.revealed_at)                  # rolled back with the audit row
        self.assertEqual(self.fetch(self.bob).status_code, 200)


class CrossCustomerTests(_GatedBase):
    def test_other_customer_can_neither_request_nor_approve(self):
        # Carol is an administrator of another customer only.
        r = self.client_for(self.carol).post(reverse('vault:password_request_reveal', args=[self.entry.pk]),
                                             {'justification': JUSTIFICATION, 'action': 'hp_fetch'})
        self.assertIn(r.status_code, (403, 404))
        self.assertFalse(VaultRevealRequest.objects.filter(requester=self.carol).exists())
        req = VaultRevealRequest.objects.get(pk=self.request_open(self.bob).json()['request_id'])
        self.assertEqual(self.decide(self.carol, req).status_code, 403)
        req.refresh_from_db()
        self.assertEqual((req.status, req.approvals_received), ('pending', 0))
        self.assert_nothing_delivered(self.client_for(self.carol).post(reverse('vault:hp_fetch',
                                                                              args=[self.entry.pk])))

    def test_approval_stops_working_when_the_entry_is_in_another_customer(self):
        self.approved_request()
        Password.objects.filter(pk=self.entry.pk).update(organization=self.other)
        policy_state.clear_snapshot_cache()
        r = self.fetch(self.bob)
        self.assert_nothing_delivered(r)


ALIAS, CONSUMERS = _wp08.ALIAS, _wp08.CONSUMERS


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ConcurrentHostProofClaimTests(_wp08.ConcurrentConsumptionTests):
    """20 threads, separate connections, one `hp_fetch` approval of a
    high-security entry, file SQLite with the production options: exactly one
    claims it, and only for `hp_fetch` on the web channel."""

    test_twenty_consumers_claim_one_approval_exactly_once = None  # run in vault.tests_approvals

    def test_twenty_fetches_claim_one_hp_fetch_approval_exactly_once(self):
        Password.objects.db_manager(ALIAS).filter(pk=self.password.pk).update(protection='host_proof')
        entry = Password.objects.db_manager(ALIAS).get(pk=self.password.pk)
        VaultRevealRequest.objects.db_manager(ALIAS).bulk_create([VaultRevealRequest(
            password=entry, requester=self.user, organization=self.org, justification='synthetic',
            status='approved', decided_at=timezone.now(), expires_at=timezone.now() + timedelta(hours=1),
            approvals_received=2, approvals_required=2, channel='web', action='hp_fetch')])
        from dataclasses import replace

        from vault.classification import DEFAULTS
        policy = replace(DEFAULTS['standard'], approval_required=True, approvers_required=2)
        # Not for another action or channel.
        for channel, action in (('web', 'reveal_password'), ('mobile', 'hp_fetch')):
            self.assertIsNone(approvals.claim(entry, self.user, channel=channel, action=action, policy=policy,
                                              using=ALIAS))
        barrier = threading.Barrier(CONSUMERS)
        results, errors = [None] * CONSUMERS, []

        def run(i):
            try:
                barrier.wait()
                with transaction.atomic(using=ALIAS):
                    results[i] = approvals.claim(entry, self.user, channel='web', action='hp_fetch',
                                                 policy=policy, using=ALIAS)
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)
            finally:
                connections[ALIAS].close()
        threads = [threading.Thread(target=run, args=(i,)) for i in range(CONSUMERS)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(120)
        self.assertEqual(errors, [])
        self.assertEqual(sum(1 for r in results if r is not None), 1)
        row = VaultRevealRequest.objects.using(ALIAS).get()
        self.assertIsNotNone(row.revealed_at)
        self.assertEqual(row.consumed_channel, 'web')



class FetchMethodAndCsrfTests(_GatedBase):
    """Audit 2026-12-16 (117.141): hp_fetch spends a single-use approval, writes
    the disclosure audit row and feeds the detection counters, so it is a POST
    with the CSRF check. As a GET a cross-site link (the session cookie is
    SameSite=Lax, sent on top-level navigations) could spend the approval."""

    def csrf_client(self, user):
        from django.middleware.csrf import _get_new_csrf_string
        from django.test import Client
        from vault.tests_hostproof import _login, _step_up
        c = Client(enforce_csrf_checks=True)
        _login(c, user, self.org)
        _step_up(c)
        token = _get_new_csrf_string()
        c.cookies['csrftoken'] = token
        return c, token

    def test_get_is_refused_and_spends_nothing(self):
        req = self.approved_request()
        before = self.disclosures().count()
        r = self.client_for(self.bob).get(reverse('vault:hp_fetch', args=[self.entry.pk]))
        self.assertEqual(r.status_code, 405)
        self.assert_nothing_delivered(r)
        req.refresh_from_db()
        self.assertIsNone(req.revealed_at)
        self.assertEqual(self.disclosures().count(), before)

    def test_post_without_csrf_token_is_refused_and_spends_nothing(self):
        req = self.approved_request()
        before = self.disclosures().count()
        c, _token = self.csrf_client(self.bob)
        r = c.post(reverse('vault:hp_fetch', args=[self.entry.pk]), '{}', content_type='application/json')
        self.assertEqual(r.status_code, 403)
        self.assert_nothing_delivered(r)
        req.refresh_from_db()
        self.assertIsNone(req.revealed_at)
        self.assertEqual(self.disclosures().count(), before)

    def test_post_with_csrf_token_opens_once(self):
        req = self.approved_request()
        c, token = self.csrf_client(self.bob)
        url = reverse('vault:hp_fetch', args=[self.entry.pk])
        r = c.post(url, '{}', content_type='application/json', HTTP_X_CSRFTOKEN=token)
        self.assertEqual(r.status_code, 200, r.content)
        got = r.json()
        ik = self.keys[self.bob.pk].open_item_key(got['wrapped_key'], self.entry.record_uuid, 1)
        self.assertEqual(decrypt_item(got, ik, self.org.pk, self.entry.record_uuid)['password'], SECRET)
        req.refresh_from_db()
        self.assertIsNotNone(req.revealed_at)
        # The approval was single use: a second POST is refused.
        self.assert_nothing_delivered(c.post(url, '{}', content_type='application/json',
                                             HTTP_X_CSRFTOKEN=token))


class FetchRateLimitTests(_GatedBase):
    """117.143 (owner decision 2026-12-16): opening a high-security entry has the
    same hard per-user limit as the server-side reveal (30 per hour, django-
    ratelimit, key 'user'), on its own counter. Only attempts the policy allows
    are counted; the refused 31st attempt is 429 with a clear message, writes an
    audit row, discloses nothing and leaves the approval unspent."""

    two_person = False

    def setUp(self):
        super().setUp()
        from django.core.cache import caches
        caches['ratelimit'].clear()
        # The gated entry stays approval-gated; an ordinary high-security entry
        # (no approval) lets one user open it repeatedly.
        self.free = Password(organization=self.org, title='HP Switch', username='sw-admin')
        self.free.set_password(SECRET)
        self.free.save()
        self.protect(self.free, recipients=[self.alice, self.bob])  # one fetch by Alice (verification)
        self.plain = Password(organization=self.org, title='Plain entry', username='plain')
        self.plain.set_password('plain-secret-143')
        self.plain.save()

    def open_free(self, client):
        return client.post(reverse('vault:hp_fetch', args=[self.free.pk]))

    def exhaust(self, client, user):
        from vault.hostproof import HP_FETCH_RATE
        limit = int(HP_FETCH_RATE.split('/')[0])
        used = 1 if user == self.alice else 0     # protect() fetched once as Alice
        for _ in range(limit - used):
            self.assertEqual(self.open_free(client).status_code, 200)

    def limited_rows(self, user):
        return AuditLog.objects.filter(action='hp_fetch_rate_limited', user=user)

    def test_limit_reached_is_429_with_message_and_audit_row(self):
        c = self.client_for(self.alice)
        self.exhaust(c, self.alice)
        before = AuditLog.objects.filter(extra_data__operation='credential_disclosure',
                                         object_id=self.free.pk).count()
        r = self.open_free(c)
        self.assertEqual(r.status_code, 429)
        self.assertEqual(r.json()['code'], 'rate_limited')
        self.assertIn('30 high-security entries per hour', r.json()['error'])
        self.assert_nothing_delivered(r)
        self.assertEqual(AuditLog.objects.filter(extra_data__operation='credential_disclosure',
                                                 object_id=self.free.pk).count(), before)
        row = self.limited_rows(self.alice).get()
        self.assertEqual((row.object_id, row.extra_data.get('operation')),
                         (self.free.pk, 'vault_hp_fetch_rate_limited'))

    def test_limited_attempt_consumes_no_approval(self):
        c = self.client_for(self.bob)
        self.exhaust(c, self.bob)
        req = self.approved_request(requester=self.bob)
        before = self.disclosures().count()   # protect() verified the entry once
        r = c.post(reverse('vault:hp_fetch', args=[self.entry.pk]))
        self.assertEqual(r.status_code, 429)
        self.assert_nothing_delivered(r)
        req.refresh_from_db()
        self.assertIsNone(req.revealed_at)
        self.assertEqual(self.disclosures().count(), before)
        self.assertEqual(self.limited_rows(self.bob).count(), 1)
        # The unspent approval still opens the entry once the hour is over.
        import time as _time
        with mock.patch('django_ratelimit.core.time') as fake_time:
            fake_time.time.return_value = _time.time() + 3601
            r = c.post(reverse('vault:hp_fetch', args=[self.entry.pk]))
        self.assertEqual(r.status_code, 200, r.content)
        req.refresh_from_db()
        self.assertIsNotNone(req.revealed_at)

    def test_refused_attempts_are_not_counted(self):
        # Without an approval the gated entry is refused (403): nothing is
        # disclosed or spent, so it does not use up the limit.
        c = self.client_for(self.bob)
        for _ in range(35):
            self.assertEqual(c.post(reverse('vault:hp_fetch', args=[self.entry.pk])).status_code, 403)
        self.assertEqual(self.open_free(c).status_code, 200)

    def test_users_are_independent(self):
        self.exhaust(self.client_for(self.alice), self.alice)
        self.assertEqual(self.open_free(self.client_for(self.alice)).status_code, 429)
        self.assertEqual(self.open_free(self.client_for(self.bob)).status_code, 200)
        self.assertFalse(self.limited_rows(self.bob).exists())

    def test_window_resets(self):
        import time as _time
        c = self.client_for(self.alice)
        self.exhaust(c, self.alice)
        self.assertEqual(self.open_free(c).status_code, 429)
        later = _time.time() + 3601
        with mock.patch('django_ratelimit.core.time') as fake_time:
            fake_time.time.return_value = later
            self.assertEqual(self.open_free(c).status_code, 200)

    def test_normal_reveal_limit_is_separate(self):
        c = self.client_for(self.alice)
        self.exhaust(c, self.alice)
        self.assertEqual(self.open_free(c).status_code, 429)
        r = c.post(reverse('vault:password_reveal', args=[self.plain.pk]))
        self.assertEqual(r.status_code, 200, r.content)
        # And the other way round: the reveal counter running out leaves the
        # high-security counter of another user untouched.
        cb = self.client_for(self.bob)
        for _ in range(30):
            cb.post(reverse('vault:password_reveal', args=[self.plain.pk]))
        self.assertIn(cb.post(reverse('vault:password_reveal', args=[self.plain.pk])).status_code, (403, 429))
        self.assertEqual(self.open_free(cb).status_code, 200)
