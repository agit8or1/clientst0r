"""Cryptographic Security (Phase 158) data for the guide-crypto-* figures.

Turns the module on in the demo, approves one authorization per customer and
stores invented evidence through the app's own writer (crypto_security.ingest),
so every record passes the same checks as real evidence. Harbor Point is left
switched off and Cascade without evidence, to show both empty states.

Isolated demo database only. Idempotent: skips when records exist. Nothing
calls out.
"""
import os, sys
from datetime import timedelta

_ROOT = os.environ.get('DEMO_ROOT') or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _ROOT); sys.path.insert(0, os.path.join(_ROOT, 'scripts', 'demo')); os.chdir(_ROOT)
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'demo_settings')
import django; django.setup()

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone

if 'demo' not in str(settings.DATABASES['default'].get('NAME', '')).lower():
    raise SystemExit('seed_crypto.py runs only against the demo database')

from assets.models import Asset
from core.models import Organization, SystemSetting
from crypto_security import authorization, findings, vocab
from crypto_security.ingest import Fact, store
from crypto_security.models import CollectionAuthorization, CryptoRecord, CryptoSecuritySettings, ScopeSwitch

now = timezone.now()
lead = get_user_model().objects.get(username='demo.tech')

# (category, component, protocol, version, algorithm, purpose, state, confidence)
FACTS = [
    ('vpn', 'Site-to-site VPN', 'IKE', '2', 'RSA-2048', 'signature', 'configured', 'high'),
    ('vpn', 'Site-to-site VPN', 'IKE', '2', 'DH group 14', 'key_establishment', 'configured', 'high'),
    ('vpn', 'Site-to-site VPN', 'ESP', '', 'AES-256-GCM', 'bulk_encryption', 'configured', 'high'),
    ('remote_access', 'SSH administration', 'SSH', '2', 'Ed25519', 'signature', 'enabled', 'high'),
    ('remote_access', 'SSH administration', 'SSH', '2', 'mlkem768x25519-sha256', 'key_establishment', 'preferred', 'medium'),
    ('web_hosting', 'Customer portal', 'TLS', '1.3', 'X25519MLKEM768', 'key_establishment', 'observed', 'high'),
    ('web_hosting', 'Customer portal', 'TLS', '1.3', 'ECDSA P-256', 'signature', 'observed', 'high'),
    ('email', 'DKIM signing', 'DKIM', '', 'RSA-1024', 'signature', 'enabled', 'high'),
    ('backup', 'Nightly backup', '', '', 'AES-256', 'storage_encryption', 'configured', 'medium'),
    ('database', 'Accounting database', 'TLS', '1.2', '3DES', 'bulk_encryption', 'enabled', 'medium'),
    ('software', 'Legacy label printer', '', '', 'VendorCipher', 'bulk_encryption', 'enabled', 'low'),
]
PLAN = [('Northwind Logistics', FACTS), ('Ridgeline Dental Group', FACTS[2:7]), ('Cascade Manufacturing', [])]


def seed_customer(name, facts):
    org = Organization.objects.get(name=name)
    ScopeSwitch.objects.update_or_create(organization=org, site_key=0, defaults={'enabled': True, 'updated_by': lead})
    scope = CollectionAuthorization.objects.create(
        organization=org, source='import', all_assets=True, categories=[k for k, _l in vocab.COLLECTION_CATEGORIES],
        data_classes=['internal'], justification='Yearly review of encryption, agreed in the service contract.',
        document_ref='Service contract, appendix B', requested_by=lead,
        effective_from=now - timedelta(minutes=5), expires_at=now + timedelta(days=300))
    authorization.record_event(scope, 'requested', lead)
    authorization.approve(scope, lead)
    assets = list(Asset.objects.filter(organization=org).order_by('pk')[:6])
    rows = [Fact(category=c, algorithm=a, purpose=p, state=s, confidence=k, component=comp, protocol=proto,
                 protocol_version=ver, asset=assets[i % len(assets)], data_class='internal')
            for i, (c, comp, proto, ver, a, p, s, k) in enumerate(facts)]
    out = store(org, rows, source='import', source_ref='Demo inventory file')
    result = findings.refresh(org)
    print(name, 'records', out.created, 'refused', dict(out.refused), 'findings', result.created)


row = SystemSetting.get_settings()
row.crypto_security_enabled = True
row.save(update_fields=['crypto_security_enabled'])
conf = CryptoSecuritySettings.get()
conf.collection_enabled = True
conf.save()
if CryptoRecord.objects.exists():
    print('crypto demo data exists; skipped')
else:
    for customer, facts in PLAN:
        seed_customer(customer, facts)
