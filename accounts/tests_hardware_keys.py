"""
Optional hardware security keys (151.11, WP-07): attestation verification
(accounts/webauthn_attestation.py), approved authenticators, classification,
enforcement rules, exemptions (accounts/hardware_keys.py), the pages
(accounts/views_security_keys.py) and the vault policy's hardware factor.

A synthetic test CA built with `cryptography` signs synthetic attestation
certificates; a software authenticator (accounts.tests_passkeys) signs real
registration and assertion responses. Nothing under test is mocked.

Pending (cannot run here): real YubiKey / FIDO2 USB and NFC enrolment,
platform-authenticator attestation, the browser ceremony itself.
"""
import datetime
import hashlib
import json

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from accounts import hardware_keys, passkeys
from accounts import webauthn_attestation as wa
from accounts.hardware_keys import HardwareKeyError
from accounts.models import (ApprovedAuthenticator, HardwareKeyExemption, HardwareKeyRequirement,
                             HardwareKeySettings, Membership, PasskeyCredential, Role, RoleTemplate)
from accounts.tests_passkeys import (CHALLENGE, ORIGIN, RP_ID, SoftAuthenticator, _assertion_body, _challenge,
                                     _login, _post_json, cbor)
from accounts.webauthn import WebAuthnError, b64url_encode
from core.models import Organization
from vault import policy
from vault.models import Password
from vault.policy import AccessRequest, decide
from vault.tests_extension_gate import TEST_MIDDLEWARE

AAGUID = bytes.fromhex('2fc0579f811347eab116bb5a8db9202a')
AAGUID_STR = wa.format_aaguid(AAGUID)
SECRET = 'wp07-hardware-secret-value'


# --- synthetic PKI ------------------------------------------------------------------------

def _name(cn, ou=None):
    attrs = [x509.NameAttribute(NameOID.COUNTRY_NAME, 'US'), x509.NameAttribute(NameOID.ORGANIZATION_NAME, 'Test')]
    if ou:
        attrs.append(x509.NameAttribute(NameOID.ORGANIZATIONAL_UNIT_NAME, ou))
    attrs.append(x509.NameAttribute(NameOID.COMMON_NAME, cn))
    return x509.Name(attrs)


def _cert(subject, key, issuer_name, issuer_key, *, ca, path_length=None, aaguid=None, days=365, start=None,
          critical_aaguid=False):
    now = start or datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1)
    b = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer_name).public_key(key.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(now)
         .not_valid_after(now + datetime.timedelta(days=days))
         .add_extension(x509.BasicConstraints(ca=ca, path_length=path_length if ca else None), critical=True))
    if aaguid is not None:
        b = b.add_extension(x509.UnrecognizedExtension(wa.FIDO_GEN_CE_AAGUID, b'\x04\x10' + aaguid),
                            critical=critical_aaguid)
    return b.sign(issuer_key, hashes.SHA256())


class TestCA:
    def __init__(self, cn='WP07 Test Root'):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.name = _name(cn)
        self.cert = _cert(self.name, self.key, self.name, self.key, ca=True)

    @property
    def pem(self):
        return self.cert.public_bytes(serialization.Encoding.PEM).decode()

    @property
    def fingerprint(self):
        return wa.fingerprint(self.cert)

    def leaf(self, aaguid=AAGUID, **kw):
        key = ec.generate_private_key(ec.SECP256R1())
        cert = _cert(_name('WP07 key', 'Authenticator Attestation'), key, self.name, self.key, ca=False,
                     aaguid=aaguid, **kw)
        return key, cert


def _der(cert):
    return cert.public_bytes(serialization.Encoding.DER)


class HwAuthenticator(SoftAuthenticator):
    """SoftAuthenticator with an AAGUID and x5c attestations."""

    def __init__(self, aaguid=AAGUID, **kw):
        super().__init__(**kw)
        self.aaguid = aaguid

    def auth_data(self, flags=0x05, attested=False, rp_id=None, count=None, cose=None):
        import struct
        out = hashlib.sha256((rp_id or self.rp_id).encode()).digest()
        out += bytes([flags | (0x40 if attested else 0)])
        out += struct.pack('>I', self.count if count is None else count)
        if attested:
            out += self.aaguid + struct.pack('>H', len(self.cred_id)) + self.cred_id + cbor(cose or self.cose)
        return out

    def create_packed(self, challenge, leaf_key, chain, flags=0x05):
        cdj = self.client_data('webauthn.create', challenge)
        ad = self.auth_data(flags, attested=True)
        sig = leaf_key.sign(ad + hashlib.sha256(cdj).digest(), ec.ECDSA(hashes.SHA256()))
        return cdj, cbor({'fmt': 'packed', 'attStmt': {'alg': -7, 'sig': sig, 'x5c': [_der(c) for c in chain]},
                          'authData': ad})

    def create_u2f(self, challenge, leaf_key, leaf):
        cdj = self.client_data('webauthn.create', challenge)
        ad = self.auth_data(0x05, attested=True)
        data = (b'\x00' + hashlib.sha256(self.rp_id.encode()).digest() + hashlib.sha256(cdj).digest()
                + self.cred_id + b'\x04' + self.cose[-2] + self.cose[-3])
        sig = leaf_key.sign(data, ec.ECDSA(hashes.SHA256()))
        return cdj, cbor({'fmt': 'fido-u2f', 'attStmt': {'sig': sig, 'x5c': [_der(leaf)]}, 'authData': ad})


def _verify(cdj, att, roots):
    return wa.verify_security_key_registration(client_data_json=cdj, attestation_object=att, challenge=CHALLENGE,
                                               rp_id=RP_ID, origins=[ORIGIN], trust_roots_for=lambda a: roots)


# --- verifier ---------------------------------------------------------------------------------

class AttestationVerifierTests(SimpleTestCase):
    def setUp(self):
        self.ca = TestCA()

    def test_packed_chain_to_configured_root_is_verified(self):
        key, leaf = self.ca.leaf()
        auth = HwAuthenticator()
        reg = _verify(*auth.create_packed(CHALLENGE, key, [leaf]), [self.ca.cert])
        self.assertTrue(reg.attestation.verified)
        self.assertEqual(reg.attestation.root_fingerprint, self.ca.fingerprint)
        self.assertEqual(reg.aaguid, AAGUID_STR)
        self.assertTrue(reg.credential.attestation_trusted)

    def test_packed_with_intermediate(self):
        inter_key = ec.generate_private_key(ec.SECP256R1())
        inter = _cert(_name('WP07 Intermediate'), inter_key, self.ca.name, self.ca.key, ca=True, path_length=0)
        leaf_key = ec.generate_private_key(ec.SECP256R1())
        leaf = _cert(_name('WP07 key', 'Authenticator Attestation'), leaf_key, _name('WP07 Intermediate'),
                     inter_key, ca=False, aaguid=AAGUID)
        reg = _verify(*HwAuthenticator().create_packed(CHALLENGE, leaf_key, [leaf, inter]), [self.ca.cert])
        self.assertTrue(reg.attestation.verified)

    def test_wrong_root_is_not_verified(self):
        key, leaf = self.ca.leaf()
        reg = _verify(*HwAuthenticator().create_packed(CHALLENGE, key, [leaf]), [TestCA('Other root').cert])
        self.assertFalse(reg.attestation.verified)
        self.assertIn('approved root', reg.attestation.reason)
        reg = _verify(*HwAuthenticator().create_packed(CHALLENGE, key, [leaf]), [])
        self.assertFalse(reg.attestation.verified)

    def test_wrong_aaguid_extension_refused(self):
        key, leaf = self.ca.leaf(aaguid=b'\x11' * 16)
        with self.assertRaises(WebAuthnError) as ctx:
            _verify(*HwAuthenticator().create_packed(CHALLENGE, key, [leaf]), [self.ca.cert])
        self.assertEqual(ctx.exception.code, 'aaguid_mismatch')

    def test_critical_aaguid_extension_and_ca_leaf_refused(self):
        key, leaf = self.ca.leaf(critical_aaguid=True)
        with self.assertRaises(WebAuthnError):
            _verify(*HwAuthenticator().create_packed(CHALLENGE, key, [leaf]), [self.ca.cert])
        ca_key = ec.generate_private_key(ec.SECP256R1())
        ca_leaf = _cert(_name('WP07 key', 'Authenticator Attestation'), ca_key, self.ca.name, self.ca.key, ca=True,
                        aaguid=AAGUID)
        with self.assertRaises(WebAuthnError):
            _verify(*HwAuthenticator().create_packed(CHALLENGE, ca_key, [ca_leaf]), [self.ca.cert])

    def test_bad_attestation_signature_refused(self):
        key, leaf = self.ca.leaf()
        other = ec.generate_private_key(ec.SECP256R1())
        with self.assertRaises(WebAuthnError) as ctx:
            _verify(*HwAuthenticator().create_packed(CHALLENGE, other, [leaf]), [self.ca.cert])
        self.assertEqual(ctx.exception.code, 'bad_signature')

    def test_expired_certificate_not_verified(self):
        old = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=400)
        key, leaf = self.ca.leaf(start=old, days=10)
        reg = _verify(*HwAuthenticator().create_packed(CHALLENGE, key, [leaf]), [self.ca.cert])
        self.assertFalse(reg.attestation.verified)

    def test_leaf_signed_by_root_key_but_other_name_not_verified(self):
        # Same key, different issuer name: the chain does not lead to the root.
        key = ec.generate_private_key(ec.SECP256R1())
        leaf = _cert(_name('WP07 key', 'Authenticator Attestation'), key, _name('Impostor'), self.ca.key, ca=False,
                     aaguid=AAGUID)
        reg = _verify(*HwAuthenticator().create_packed(CHALLENGE, key, [leaf]), [self.ca.cert])
        self.assertFalse(reg.attestation.verified)

    def test_fido_u2f_verified(self):
        key, leaf = self.ca.leaf(aaguid=None)
        auth = HwAuthenticator(aaguid=b'\x00' * 16)
        reg = _verify(*auth.create_u2f(CHALLENGE, key, leaf), [self.ca.cert])
        self.assertTrue(reg.attestation.verified)
        self.assertEqual(reg.aaguid, wa.ZERO_AAGUID)

    def test_fido_u2f_bad_signature_refused(self):
        key, leaf = self.ca.leaf(aaguid=None)
        _, other_leaf = self.ca.leaf(aaguid=None)
        auth = HwAuthenticator(aaguid=b'\x00' * 16)
        with self.assertRaises(WebAuthnError):
            _verify(*auth.create_u2f(CHALLENGE, key, other_leaf), [self.ca.cert])

    def test_none_and_self_attestation_unverified_and_uv_required(self):
        auth = HwAuthenticator()
        reg = _verify(*auth.create(CHALLENGE), [self.ca.cert])
        self.assertEqual((reg.attestation.fmt, reg.attestation.verified), ('none', False))
        reg = _verify(*auth.create(CHALLENGE, fmt='packed'), [self.ca.cert])
        self.assertFalse(reg.attestation.verified)
        with self.assertRaises(WebAuthnError) as ctx:
            _verify(*auth.create(CHALLENGE, flags=0x01), [self.ca.cert])
        self.assertEqual(ctx.exception.code, 'user_not_verified')

    def test_trust_root_parsing(self):
        self.assertEqual(len(wa.parse_trust_roots(self.ca.pem + '\n' + TestCA('Second').pem)), 2)
        with self.assertRaises(wa.TrustRootError):
            wa.parse_trust_roots('not a certificate')
        _, leaf = self.ca.leaf()
        with self.assertRaises(wa.TrustRootError):
            wa.parse_trust_roots(leaf.public_bytes(serialization.Encoding.PEM).decode())
        self.assertEqual(wa.root_fingerprints('garbage'), set())
        self.assertEqual(wa.normalise_aaguid('2FC0579F811347EAB116BB5A8DB9202A'), AAGUID_STR)
        self.assertEqual(wa.normalise_aaguid('xyz'), '')


# --- helpers for database tests ------------------------------------------------------------

def _entry(ca, aaguid=AAGUID_STR, attestation_required=True, enabled=True):
    return ApprovedAuthenticator.objects.create(aaguid=aaguid, name='WP07 Key', trust_roots_pem=ca.pem,
                                                attestation_required=attestation_required, enabled=enabled)


def _hw_cred(user, ca, name='Key', auth=None, **kw):
    auth = auth or HwAuthenticator()
    fields = dict(user=user, name=name, confirmed=True, credential_id=b64url_encode(auth.cred_id),
                  credential_hash=passkeys.credential_hash(auth.cred_id), public_key=cbor(auth.cose), alg=-7,
                  aaguid=AAGUID_STR, attestation_format='packed', security_key=True, attestation_verified=True,
                  attestation_chain_fingerprint=ca.fingerprint, hardware_class=PasskeyCredential.HARDWARE_ATTESTED)
    fields.update(kw)
    return PasskeyCredential.objects.create(**fields)


def _set_mode(mode):
    HardwareKeySettings.objects.update_or_create(pk=1, defaults={'mode': mode})


class _DBBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='WP07 Dental', slug='wp07-dental')
        cls.other_org = Organization.objects.create(name='WP07 Logistics', slug='wp07-logistics')
        cls.full = RoleTemplate.objects.create(name='wp07 full', vault_view=True, vault_view_password=True)

    def setUp(self):
        cache.clear()
        self.ca = TestCA()

    def member(self, name, org=None, template=None):
        user = User.objects.create_user(name, f'{name}@example.test', 'pw-wp07-123')
        Membership.objects.create(user=user, organization=org or self.org, role=Role.READONLY,
                                  role_template=template or self.full, is_active=True)
        return user

    def entry_pw(self, org=None, **kw):
        p = Password.objects.create(organization=org or self.org, title='Router', username='admin', **kw)
        p.set_password(SECRET)
        p.save()
        return p


# --- classification -----------------------------------------------------------------------

class ClassificationTests(_DBBase):
    def test_attested_key_is_approved_and_rechecked_on_use(self):
        user = self.member('wp07-c1')
        entry = _entry(self.ca)
        cred = _hw_cred(user, self.ca)
        self.assertTrue(hardware_keys.is_approved_hardware(cred))
        # The root is removed from the entry: no longer approved.
        entry.trust_roots_pem = TestCA('Replacement').pem
        entry.save()
        self.assertFalse(hardware_keys.is_approved_hardware(cred))
        entry.trust_roots_pem = self.ca.pem
        entry.enabled = False
        entry.save()
        self.assertFalse(hardware_keys.is_approved_hardware(cred))

    def test_backup_eligible_or_backed_up_never_approved(self):
        user = self.member('wp07-c2')
        _entry(self.ca)
        self.assertFalse(hardware_keys.is_approved_hardware(_hw_cred(user, self.ca, backup_eligible=True)))
        self.assertFalse(hardware_keys.is_approved_hardware(_hw_cred(user, self.ca, name='K2', backup_state=True)))
        self.assertFalse(hardware_keys.is_approved_hardware(_hw_cred(user, self.ca, name='K3', clone_warning=True)))

    def test_backup_eligible_registration_not_approved(self):
        key, leaf = self.ca.leaf()
        reg = _verify(*HwAuthenticator().create_packed(CHALLENGE, key, [leaf], flags=0x05 | 0x08),
                      [self.ca.cert])
        self.assertTrue(reg.attestation.verified)
        self.assertEqual(hardware_keys.class_at_registration(reg)[0], PasskeyCredential.HARDWARE_UNVERIFIED)

    def test_non_synchronised_without_attestation_needs_manual_approval(self):
        user = self.member('wp07-c3')
        admin = User.objects.create_superuser('wp07-c3-admin', 'a@example.test', 'pw')
        cred = _hw_cred(user, self.ca, attestation_format='none', attestation_verified=False,
                        attestation_chain_fingerprint='', hardware_class=PasskeyCredential.HARDWARE_UNVERIFIED)
        self.assertFalse(hardware_keys.is_approved_hardware(cred))
        with self.assertRaises(HardwareKeyError):  # no entry for the model
            hardware_keys.manual_approve(cred, by=admin)
        entry = _entry(self.ca)
        with self.assertRaises(HardwareKeyError):  # the entry requires attestation
            hardware_keys.manual_approve(cred, by=admin)
        entry.attestation_required = False
        entry.save()
        with self.assertRaises(HardwareKeyError):  # never one's own key
            hardware_keys.manual_approve(cred, by=user)
        hardware_keys.manual_approve(cred, by=admin)
        cred.refresh_from_db()
        self.assertEqual(cred.hardware_class, PasskeyCredential.HARDWARE_MANUAL)
        self.assertTrue(hardware_keys.is_approved_hardware(cred))
        # Turning attestation back on withdraws manual approvals.
        entry.attestation_required = True
        entry.save()
        self.assertFalse(hardware_keys.is_approved_hardware(cred))

    def test_revocation_keeps_the_row_and_disables_the_key(self):
        user = self.member('wp07-c4')
        _entry(self.ca)
        cred = _hw_cred(user, self.ca)
        with self.assertRaises(HardwareKeyError):
            hardware_keys.revoke(cred, by=user, reason='')
        hardware_keys.revoke(cred, by=user, reason='lost on a train')
        cred.refresh_from_db()
        self.assertIsNotNone(cred.revoked_at)
        self.assertFalse(cred.confirmed)
        self.assertFalse(hardware_keys.is_approved_hardware(cred))
        self.assertFalse(passkeys.has_passkey(user))
        from audit.models import AuditLog
        self.assertTrue(AuditLog.objects.filter(object_type='passkey', object_id=cred.pk).exists())


# --- enforcement ---------------------------------------------------------------------------

class EnforcementTests(_DBBase):
    def request(self, user, channel='web', stamp=None):
        req = RequestFactory().post('/vault/x/')
        req.user = user
        from django.contrib.sessions.backends.db import SessionStore
        session = SessionStore()
        session.create()
        req.session = session
        if channel == 'api':
            from types import SimpleNamespace
            req.auth = SimpleNamespace(pk=1)
        if stamp is not None:
            from tech_access.protected import mark_fresh_auth
            mark_fresh_auth(req, **stamp)
        return req

    def decide(self, user, credential, channel='web', stamp=None):
        return decide(AccessRequest(user=user, request=self.request(user, channel, stamp), channel=channel,
                                    action='reveal_password', credential=credential))

    def _hw_stamp(self, cred):
        return {'via': 'passkey', 'credential_pk': cred.pk, 'hardware_class': hardware_keys.current_class(cred)}

    def test_disabled_and_optional_modes_change_nothing(self):
        user = self.member('wp07-e1')
        pw = self.entry_pw()
        HardwareKeyRequirement.objects.create(scope='user', user=user)
        for mode in ('disabled', 'optional'):
            _set_mode(mode)
            self.assertTrue(self.decide(user, pw).allowed, mode)

    def test_each_scope_enforced(self):
        _set_mode(HardwareKeySettings.MODE_ENFORCED)
        user = self.member('wp07-e2')
        pw = self.entry_pw()
        pw_other = self.entry_pw(org=self.other_org)
        Membership.objects.create(user=user, organization=self.other_org, role=Role.READONLY,
                                  role_template=self.full, is_active=True)
        cases = [
            {'scope': 'user', 'user': user},
            {'scope': 'role', 'role_template': self.full},
            {'scope': 'customer', 'organization': self.org},
            {'scope': 'classification', 'classification': 'standard'},
            {'scope': 'credential', 'password_pk': pw.pk},
        ]
        for fields in cases:
            with self.subTest(scope=fields['scope']):
                rule = HardwareKeyRequirement.objects.create(**fields)
                d = self.decide(user, pw)
                self.assertEqual((d.code, d.requirements), (policy.CODE_HARDWARE_KEY_REQUIRED, ('hardware_key',)))
                rule.delete()
                self.assertTrue(self.decide(user, pw).allowed)
        # A customer or credential rule leaves other customers' entries alone.
        HardwareKeyRequirement.objects.create(scope='customer', organization=self.org)
        HardwareKeyRequirement.objects.create(scope='credential', password_pk=pw.pk)
        self.assertTrue(self.decide(user, pw_other).allowed)
        other_user = self.member('wp07-e2b', template=RoleTemplate.objects.create(
            name='wp07 other', vault_view=True, vault_view_password=True))
        HardwareKeyRequirement.objects.filter(scope__in=('customer', 'credential')).delete()
        HardwareKeyRequirement.objects.create(scope='user', user=user)
        self.assertTrue(self.decide(other_user, pw).allowed)  # a user rule covers only that user

    def test_approved_key_step_up_satisfies_and_revocation_applies_at_once(self):
        _set_mode(HardwareKeySettings.MODE_ENFORCED)
        user = self.member('wp07-e3')
        pw = self.entry_pw()
        HardwareKeyRequirement.objects.create(scope='user', user=user)
        _entry(self.ca)
        cred = _hw_cred(user, self.ca)
        self.assertEqual(self.decide(user, pw, stamp={'via': 'password'}).code, policy.CODE_HARDWARE_KEY_REQUIRED)
        self.assertTrue(self.decide(user, pw, stamp=self._hw_stamp(cred)).allowed)
        stamp = self._hw_stamp(cred)
        hardware_keys.revoke(cred, by=user, reason='lost it')
        self.assertEqual(self.decide(user, pw, stamp=stamp).code, policy.CODE_HARDWARE_KEY_REQUIRED)

    def test_unapproved_passkey_and_forged_stamp_do_not_satisfy(self):
        _set_mode(HardwareKeySettings.MODE_ENFORCED)
        user = self.member('wp07-e4')
        intruder = self.member('wp07-e4b')
        pw = self.entry_pw()
        HardwareKeyRequirement.objects.create(scope='customer', organization=self.org)
        _entry(self.ca)
        synced = _hw_cred(user, self.ca, backup_eligible=True)
        d = self.decide(user, pw, stamp={'via': 'passkey', 'credential_pk': synced.pk,
                                         'hardware_class': 'approved_attested'})
        self.assertEqual(d.code, policy.CODE_HARDWARE_KEY_REQUIRED)
        # Another user's approved key named in one's own stamp does not count.
        theirs = _hw_cred(intruder, self.ca, name='Theirs')
        d = self.decide(user, pw, stamp={'via': 'passkey', 'credential_pk': theirs.pk,
                                         'hardware_class': 'approved_attested'})
        self.assertEqual(d.code, policy.CODE_HARDWARE_KEY_REQUIRED)

    def test_bearer_channels_cannot_satisfy(self):
        _set_mode(HardwareKeySettings.MODE_ENFORCED)
        user = self.member('wp07-e5')
        pw = self.entry_pw()
        HardwareKeyRequirement.objects.create(scope='user', user=user)
        _entry(self.ca)
        cred = _hw_cred(user, self.ca)
        d = self.decide(user, pw, channel='api', stamp=self._hw_stamp(cred))
        self.assertFalse(d.allowed)

    def test_exemption_needs_a_second_administrator(self):
        _set_mode(HardwareKeySettings.MODE_ENFORCED)
        user = self.member('wp07-e6')
        pw = self.entry_pw()
        HardwareKeyRequirement.objects.create(scope='user', user=user)
        a1 = User.objects.create_superuser('wp07-e6-a1', 'a1@example.test', 'pw')
        a2 = User.objects.create_superuser('wp07-e6-a2', 'a2@example.test', 'pw')
        with self.assertRaises(HardwareKeyError):
            hardware_keys.request_exemption(user, by=a1, reason='short', hours=4)
        with self.assertRaises(HardwareKeyError):
            hardware_keys.request_exemption(user, by=a1, reason='lost every key on a trip', hours=48)
        ex = hardware_keys.request_exemption(user, by=a1, reason='lost every key on a trip', hours=4)
        self.assertEqual(self.decide(user, pw, stamp={'via': 'password'}).code, policy.CODE_HARDWARE_KEY_REQUIRED)
        with self.assertRaises(HardwareKeyError):
            hardware_keys.approve_exemption(ex, by=a1)
        with self.assertRaises(HardwareKeyError):
            hardware_keys.approve_exemption(ex, by=user)
        hardware_keys.approve_exemption(ex, by=a2)
        self.assertTrue(self.decide(user, pw, stamp={'via': 'password'}).allowed)
        self.assertFalse(self.decide(user, pw).allowed)  # still needs the ordinary step-up
        hardware_keys.end_exemption(ex, by=a1)
        self.assertEqual(self.decide(user, pw, stamp={'via': 'password'}).code, policy.CODE_HARDWARE_KEY_REQUIRED)

    def test_single_admin_exemption_waits(self):
        from datetime import timedelta
        from vault.models_security import VaultSecuritySettings
        admin = User.objects.create_superuser('wp07-e7', 'a@example.test', 'pw')
        row = VaultSecuritySettings.get_solo()
        row.single_admin_mode = True
        row.save()
        ex = hardware_keys.request_exemption(admin, by=admin, reason='lost my only key today', hours=2)
        self.assertIn('Single-administrator', hardware_keys.approval_refusal(ex, admin))
        HardwareKeyExemption.objects.filter(pk=ex.pk).update(
            requested_at=ex.requested_at - hardware_keys.SINGLE_ADMIN_EXEMPTION_DELAY - timedelta(seconds=1))
        ex.refresh_from_db()
        hardware_keys.approve_exemption(ex, by=admin)
        self.assertTrue(hardware_keys.exempt(admin))

    def test_classification_policy_flag_and_lockout_check(self):
        from vault import classification as vc
        self.assertTrue(vc.FACTOR_AVAILABLE['hardware_key'])
        user = self.member('wp07-e8')
        pw = self.entry_pw()
        problems = vc.assignable('standard', pw) or []
        self.assertEqual(problems, [])
        probe = vc.EffectivePolicy(hardware_key_required=True)
        self.assertTrue(any('turned off' in p for p in vc.lockout_problems(probe, pw)))
        _set_mode(HardwareKeySettings.MODE_OPTIONAL)
        self.assertTrue(any('approved one' in p for p in vc.lockout_problems(probe, pw)))
        _entry(self.ca)
        _hw_cred(user, self.ca)
        self.assertEqual(vc.lockout_problems(probe, pw), [])


# --- administrator lockout and preview -------------------------------------------------------

class LockoutPreviewTests(_DBBase):
    def test_rule_locking_out_every_administrator_refused(self):
        admin = User.objects.create_superuser('wp07-l-admin', 'a@example.test', 'pw')
        member = self.member('wp07-l-member')
        rule = hardware_keys.clean_rule({'scope': 'customer', 'organization': str(self.org.pk)}, by=admin)
        locked = {u.pk for u in hardware_keys.locked_out([rule])}
        self.assertEqual(locked, {admin.pk, member.pk})
        with self.assertRaises(HardwareKeyError):
            hardware_keys.add_rule(rule, by=admin)
        self.assertFalse(HardwareKeyRequirement.objects.exists())
        _entry(self.ca)
        _hw_cred(admin, self.ca)
        hardware_keys.add_rule(rule, by=admin)
        self.assertEqual({u.pk for u in hardware_keys.locked_out([rule])}, {member.pk})
        # A user rule for someone else does not lock the administrator out.
        self.assertFalse(hardware_keys.all_administrators_locked_out(
            [HardwareKeyRequirement(scope='user', user=member)]))

    def test_mode_switch_refused_when_every_admin_locked_out(self):
        admin = User.objects.create_superuser('wp07-l2', 'a@example.test', 'pw')
        HardwareKeyRequirement.objects.create(scope='user', user=admin)
        with self.assertRaises(HardwareKeyError):
            hardware_keys.set_mode(HardwareKeySettings.MODE_ENFORCED, by=admin)
        self.assertEqual(hardware_keys.get_mode(), HardwareKeySettings.MODE_DISABLED)
        hardware_keys.set_mode(HardwareKeySettings.MODE_OPTIONAL, by=admin)
        self.assertEqual(hardware_keys.get_mode(), HardwareKeySettings.MODE_OPTIONAL)

    def test_clean_rule_validates(self):
        admin = User.objects.create_superuser('wp07-l3', 'a@example.test', 'pw')
        for data in ({'scope': 'nope'}, {'scope': 'user', 'user': '999999'}, {'scope': 'classification',
                                                                              'classification': 'secret'},
                     {'scope': 'credential', 'password_pk': '999999'}, {'scope': 'role'}):
            with self.subTest(data=data), self.assertRaises(HardwareKeyError):
                hardware_keys.clean_rule(data, by=admin)


# --- pages and ceremonies -----------------------------------------------------------------

@override_settings(WEBAUTHN_ORIGIN=ORIGIN, MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, REQUIRE_2FA=False)
class SecurityKeyPageTests(_DBBase):
    def setUp(self):
        super().setUp()
        self.user = self.member('wp07-p1')
        self.client = Client()
        _login(self.client, self.user)

    def _confirm(self, client=None, url=None):
        return (client or self.client).post(url or reverse('accounts:security_keys_mine'),
                                            {'action': 'confirm', 'password': 'pw-wp07-123'})

    def _register(self, body_fn):
        self._confirm()
        resp = self.client.post(reverse('accounts:security_key_register_options'))
        self.assertEqual(resp.status_code, 200, resp.content)
        options = resp.json()['publicKey']
        self.assertEqual(options['attestation'], 'direct')
        self.assertEqual(options['authenticatorSelection']['userVerification'], 'required')
        self.assertEqual(options['authenticatorSelection']['authenticatorAttachment'], 'cross-platform')
        return _post_json(self.client, reverse('accounts:security_key_register'), body_fn(_challenge(self.client)))

    def _body(self, auth, cdj, att):
        return {'id': b64url_encode(auth.cred_id), 'rawId': b64url_encode(auth.cred_id), 'type': 'public-key',
                'name': 'Blue key', 'response': {'clientDataJSON': b64url_encode(cdj),
                                                 'attestationObject': b64url_encode(att),
                                                 'transports': ['usb', 'nfc', 'bogus']}}

    def test_disabled_by_default_and_ordinary_passkeys_unchanged(self):
        self.assertEqual(hardware_keys.get_mode(), HardwareKeySettings.MODE_DISABLED)
        page = self.client.get(reverse('accounts:security_keys_mine'))
        self.assertContains(page, 'turned off')
        self._confirm()
        self.assertEqual(self.client.post(reverse('accounts:security_key_register_options')).status_code, 403)
        # Ordinary passkey registration still requests no attestation and works.
        self.client.post(reverse('accounts:passkey_confirm'), {'password': 'pw-wp07-123'})
        resp = self.client.post(reverse('accounts:passkey_register_options'))
        self.assertEqual(resp.json()['publicKey']['attestation'], 'none')

    def test_register_attested_key_approved(self):
        _set_mode(HardwareKeySettings.MODE_OPTIONAL)
        _entry(self.ca)
        auth = HwAuthenticator()
        key, leaf = self.ca.leaf()
        resp = self._register(lambda ch: self._body(auth, *auth.create_packed(ch, key, [leaf])))
        self.assertEqual(resp.status_code, 200, resp.content)
        cred = PasskeyCredential.objects.get(user=self.user)
        self.assertEqual(cred.hardware_class, PasskeyCredential.HARDWARE_ATTESTED)
        self.assertEqual(cred.transports, 'usb,nfc')
        self.assertTrue(cred.security_key)
        self.assertTrue(hardware_keys.has_approved_key(self.user))
        page = self.client.get(reverse('accounts:security_keys_mine'))
        self.assertContains(page, 'Approved hardware key (attestation verified)')

    def test_register_wrong_root_kept_as_unapproved_passkey(self):
        _set_mode(HardwareKeySettings.MODE_OPTIONAL)
        _entry(TestCA('Vendor root'))
        auth = HwAuthenticator()
        key, leaf = self.ca.leaf()
        resp = self._register(lambda ch: self._body(auth, *auth.create_packed(ch, key, [leaf])))
        self.assertEqual(resp.status_code, 200, resp.content)
        cred = PasskeyCredential.objects.get(user=self.user)
        self.assertEqual(cred.hardware_class, PasskeyCredential.HARDWARE_UNVERIFIED)
        self.assertFalse(hardware_keys.has_approved_key(self.user))

    def test_register_wrong_aaguid_refused(self):
        _set_mode(HardwareKeySettings.MODE_OPTIONAL)
        _entry(self.ca)
        auth = HwAuthenticator()
        key, leaf = self.ca.leaf(aaguid=b'\x22' * 16)
        resp = self._register(lambda ch: self._body(auth, *auth.create_packed(ch, key, [leaf])))
        self.assertEqual((resp.status_code, resp.json()['code']), (400, 'aaguid_mismatch'))
        self.assertFalse(PasskeyCredential.objects.filter(user=self.user).exists())

    def test_step_up_with_hardware_key_reveals_and_replay_refused(self):
        _set_mode(HardwareKeySettings.MODE_ENFORCED)
        _entry(self.ca)
        auth = HwAuthenticator()
        cred = _hw_cred(self.user, self.ca, auth=auth)
        HardwareKeyRequirement.objects.create(scope='user', user=self.user)
        pw = self.entry_pw()
        s = self.client.session
        s['current_organization_id'] = self.org.pk
        s.save()
        reveal = reverse('vault:password_reveal', args=[pw.pk])
        self._confirm()
        resp = self.client.post(reveal)
        self.assertEqual(resp.status_code, 403)
        body = resp.json()
        self.assertEqual(body['code'], policy.CODE_HARDWARE_KEY_REQUIRED)
        self.assertTrue(body['hardware_key_required'])
        self.assertIn('hardware=1', body['step_up_url'])
        self.assertNotIn(SECRET.encode(), resp.content)

        resp = self.client.post(reverse('accounts:passkey_step_up_options') + '?hardware=1')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual([c['id'] for c in resp.json()['publicKey']['allowCredentials']], [cred.credential_id])
        challenge = _challenge(self.client)
        # A second session that copied the pending challenge (captured assertion replay).
        other = Client()
        _login(other, self.user)
        s2 = other.session
        s2[passkeys.SESSION_CHALLENGE] = self.client.session[passkeys.SESSION_CHALLENGE]
        s2.save()
        step = _assertion_body(auth, challenge)
        step['password'] = 'pw-wp07-123'
        resp = _post_json(self.client, reverse('accounts:passkey_step_up_finish'), step)
        self.assertEqual(resp.status_code, 200, resp.content)
        replay = _post_json(self.client, reverse('accounts:passkey_step_up_finish'), step)
        self.assertEqual(replay.json()['code'], 'no_challenge')
        replay = _post_json(other, reverse('accounts:passkey_step_up_finish'), step)
        self.assertEqual(replay.json()['code'], 'replay')

        resp = self.client.post(reveal)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()['password'], SECRET)
        # Revoked: the next disclosure is refused.
        hardware_keys.revoke(cred, by=self.user, reason='lost it today')
        resp = self.client.post(reveal)
        self.assertEqual((resp.status_code, resp.json()['code']), (403, policy.CODE_HARDWARE_KEY_REQUIRED))

    def test_hardware_only_options_without_key(self):
        _set_mode(HardwareKeySettings.MODE_ENFORCED)
        auth = SoftAuthenticator()
        PasskeyCredential.objects.create(
            user=self.user, name='Laptop', confirmed=True, credential_id=b64url_encode(auth.cred_id),
            credential_hash=passkeys.credential_hash(auth.cred_id), public_key=cbor(auth.cose), alg=-7)
        resp = self.client.post(reverse('accounts:passkey_step_up_options') + '?hardware=1')
        self.assertEqual(resp.json()['code'], 'no_hardware_key')
        page = self.client.get(reverse('accounts:passkey_step_up') + '?hardware=1')
        self.assertContains(page, 'Register a security key')
        # Without the flag the ordinary passkey step-up is unchanged.
        self.assertEqual(self.client.post(reverse('accounts:passkey_step_up_options')).status_code, 200)

    def test_revoke_own_key_needs_fresh_identity(self):
        _entry(self.ca)
        cred = _hw_cred(self.user, self.ca)
        url = reverse('accounts:security_key_revoke', args=[cred.pk])
        self.client.post(url, {'reason': 'lost'})
        cred.refresh_from_db()
        self.assertIsNone(cred.revoked_at)
        # A passkey user confirms on the step-up page (password alone is refused); its stamp:
        self._confirm()
        cred.refresh_from_db()
        self.assertIsNone(cred.revoked_at)
        import time
        from tech_access.protected import SESSION_KEY
        session = self.client.session
        session[SESSION_KEY] = int(time.time())
        session.save()
        self.client.post(url, {'reason': 'lost'})
        cred.refresh_from_db()
        self.assertIsNotNone(cred.revoked_at)
        # Somebody else's key: 404.
        other = self.member('wp07-p1-other')
        theirs = _hw_cred(other, self.ca, name='Theirs')
        self.assertEqual(self.client.post(reverse('accounts:security_key_revoke', args=[theirs.pk]),
                                          {'reason': 'x'}).status_code, 404)


@override_settings(WEBAUTHN_ORIGIN=ORIGIN, MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, REQUIRE_2FA=False)
class SecurityKeyAdminPageTests(_DBBase):
    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_superuser('wp07-admin', 'admin@example.test', 'pw-wp07-123')
        self.client = Client()
        _login(self.client, self.admin)
        self.url = reverse('accounts:security_keys_admin')

    def _confirm(self):
        self.client.post(self.url, {'action': 'confirm', 'password': 'pw-wp07-123'})

    def test_access(self):
        member = self.member('wp07-a-member')
        c = Client()
        _login(c, member)
        self.assertEqual(c.get(self.url).status_code, 403)
        self.assertEqual(c.post(self.url, {'action': 'mode', 'mode': 'optional'}).status_code, 403)
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_changes_need_fresh_identity(self):
        self.client.post(self.url, {'action': 'mode', 'mode': 'optional'})
        self.assertEqual(hardware_keys.get_mode(), HardwareKeySettings.MODE_DISABLED)
        self._confirm()
        self.client.post(self.url, {'action': 'mode', 'mode': 'optional'})
        self.assertEqual(hardware_keys.get_mode(), HardwareKeySettings.MODE_OPTIONAL)
        from audit.models import AuditLog
        self.assertTrue(AuditLog.objects.filter(object_type='hardware_key_settings').exists())

    def test_add_authenticator_and_rule_with_preview(self):
        self._confirm()
        resp = self.client.post(self.url, {'action': 'authenticator', 'aaguid': AAGUID_STR.upper(), 'name': 'Model',
                                           'trust_roots_pem': 'garbage', 'attestation_required': 'on',
                                           'enabled': 'on'}, follow=True)
        self.assertContains(resp, 'not one or more PEM certificates')
        self.client.post(self.url, {'action': 'authenticator', 'aaguid': AAGUID_STR.upper(), 'name': 'Model',
                                    'trust_roots_pem': self.ca.pem, 'attestation_required': 'on', 'enabled': 'on'})
        self.assertTrue(ApprovedAuthenticator.objects.filter(aaguid=AAGUID_STR).exists())
        member = self.member('wp07-a-locked')
        # The preview lists who would be locked out (the admin too) and refuses to save.
        resp = self.client.post(self.url, {'action': 'rule', 'scope': 'customer', 'organization': self.org.pk})
        self.assertContains(resp, member.username)
        self.assertContains(resp, 'cannot be saved')
        self.client.post(self.url, {'action': 'rule', 'scope': 'customer', 'organization': self.org.pk,
                                    'confirmed': '1'})
        self.assertFalse(HardwareKeyRequirement.objects.exists())
        # With an approved key the administrator can add it after confirming.
        _hw_cred(self.admin, self.ca)
        resp = self.client.post(self.url, {'action': 'rule', 'scope': 'customer', 'organization': self.org.pk})
        self.assertContains(resp, member.username)
        self.assertFalse(HardwareKeyRequirement.objects.exists())
        self.client.post(self.url, {'action': 'rule', 'scope': 'customer', 'organization': self.org.pk,
                                    'confirmed': '1'})
        self.assertEqual(HardwareKeyRequirement.objects.count(), 1)
        # Switching to enforced shows the preview first.
        resp = self.client.post(self.url, {'action': 'mode', 'mode': 'enforced_by_rules'})
        self.assertContains(resp, 'Enforce the rules')
        self.assertEqual(hardware_keys.get_mode(), HardwareKeySettings.MODE_DISABLED)
        self.client.post(self.url, {'action': 'mode', 'mode': 'enforced_by_rules', 'confirmed': '1'})
        self.assertEqual(hardware_keys.get_mode(), HardwareKeySettings.MODE_ENFORCED)

    def test_manual_approve_and_revoke_from_admin_page(self):
        self._confirm()
        _entry(self.ca, attestation_required=False)
        member = self.member('wp07-a-key')
        cred = _hw_cred(member, self.ca, attestation_verified=False, attestation_chain_fingerprint='',
                        hardware_class=PasskeyCredential.HARDWARE_UNVERIFIED, attestation_format='none')
        self.client.post(self.url, {'action': 'approve_key', 'pk': cred.pk})
        cred.refresh_from_db()
        self.assertEqual(cred.hardware_class, PasskeyCredential.HARDWARE_MANUAL)
        self.assertEqual(cred.approved_by, self.admin)
        own = _hw_cred(self.admin, self.ca, name='Own', attestation_verified=False,
                       hardware_class=PasskeyCredential.HARDWARE_UNVERIFIED)
        self.client.post(self.url, {'action': 'approve_key', 'pk': own.pk})
        own.refresh_from_db()
        self.assertEqual(own.hardware_class, PasskeyCredential.HARDWARE_UNVERIFIED)
        self.client.post(self.url, {'action': 'revoke_key', 'pk': cred.pk, 'reason': 'left the company'})
        cred.refresh_from_db()
        self.assertEqual(cred.revoked_by, self.admin)
        self.assertEqual(cred.revocation_reason, 'left the company')

    def test_page_names_what_is_checked_without_certification_claims(self):
        page = self.client.get(self.url).content.decode()
        self.assertIn('What is checked', page)
        for word in ('certified', 'FIPS', 'guarantee'):
            self.assertNotIn(word, page)


class StandaloneDefaultsTests(TestCase):
    def test_default_mode_disabled_and_no_rule_applies(self):
        self.assertEqual(hardware_keys.get_mode(), HardwareKeySettings.MODE_DISABLED)
        user = User.objects.create_user('wp07-d', password='pw')
        HardwareKeyRequirement.objects.create(scope='user', user=user)
        self.assertFalse(hardware_keys.required_for(user))
        self.assertEqual(json.loads(json.dumps(HardwareKeySettings.get_solo().mode)), 'disabled')
